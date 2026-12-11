"""REST routes (MVP-ARCH §5): materials (proxied to ingest), lessons, prep events, audio.

Uploaded lessons:

- The id is a hash of the request (``store.lesson_id_for``), so the same material / text is
  prepared into the same ``data/lessons/l…`` folder every time. Asking again re-runs the pipeline
  (cheap with a warm TTS cache, and it picks up a changed script); a request for a lesson that is
  being prepared right now joins that job.
- A job leaves ``<folder>/job.json`` (its request) until it finishes. A tutor process that finds
  one when it starts runs the job again, so ``pnpm dev`` reloading the service does not strand a
  lesson that was being prepared. A job whose process died without a clean shutdown
  ``MAX_JOB_RUNS`` times is given up (``failed`` / ``internal_error``); reloads and Ctrl-C are
  clean shutdowns and do not count.
- Each new job first deletes uploaded lessons unused for ``LT_LESSON_TTL_DAYS`` (default 7, 0 = keep
  everything). Only generated ids are touched, never ``p01`` or a ``tutor-prep --id`` package.
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
from contextlib import asynccontextmanager
from typing import Callable

from contracts import LessonCreate, LessonCreated, LessonState, MaterialCreated, MaterialDetail
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse
from starlette.datastructures import UploadFile

from ..prep.config import load_settings
from ..prep.materials import SAFE_NAME, MaterialError
from ..prep.pipeline import PrepDeps, prepare
from ..prep.store import JOB_FILE, LESSON_ID, LessonStore, lesson_id_for

log = logging.getLogger("tutor.api")

HTTP_STATUS = {"material_not_found": 404, "ingest_unavailable": 502, "ingest_error": 502}
MAX_UPLOAD_BYTES = 40 * 1024 * 1024  # the same cap as ingest (ingest.app.MAX_BYTES)
FORM_OVERHEAD_BYTES = 64 * 1024  # multipart boundaries and part headers around the file
DRAIN_FACTOR = 4  # a refused upload is read (and dropped) up to this many times the cap, then cut off
MAX_JOB_RUNS = 3  # runs of one job that may end with the process dying (crash, kill -9) before it is given up


class _TooLarge(Exception):
    pass


async def read_upload(request: Request, cap: int | None = None) -> tuple[str, bytes, str | None]:
    """``(filename, content, content type)`` of the multipart ``file`` part, at most ``cap`` bytes
    (default ``MAX_UPLOAD_BYTES``).

    The body is counted while it streams in. A declared ``Content-Length`` over the cap is refused
    without parsing anything; a body without one (chunked) stops being parsed and kept the moment
    it has grown past the cap. Either way the answer is 413 and nothing is sent on to ingest. What
    is left of a refused body is read and thrown away, up to ``DRAIN_FACTOR`` times the cap, so the
    browser (and the dev proxy in front) receives the 413 instead of a reset connection."""
    cap = MAX_UPLOAD_BYTES if cap is None else cap
    limit = cap + FORM_OVERHEAD_BYTES
    seen = 0
    more = True

    async def receive():
        nonlocal seen, more
        message = await request.receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            more = bool(message.get("more_body"))
            if seen > limit:
                raise _TooLarge
        else:  # http.disconnect
            more = False
        return message

    async def refuse() -> HTTPException:
        nonlocal seen, more
        while more and seen <= DRAIN_FACTOR * limit:
            message = await request.receive()
            seen += len(message.get("body", b""))
            more = message["type"] == "http.request" and bool(message.get("more_body"))
        return HTTPException(413, detail={"reason": "too_large", "message": f"文件超过 {cap // (1024 * 1024)} MB"})

    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise await refuse()
    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=8) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise HTTPException(422, detail="multipart field `file` is required")
            content = await file.read(cap + 1)
            if len(content) > cap:
                raise _TooLarge
            return file.filename or "upload", content, file.content_type
    except _TooLarge:
        raise await refuse() from None


def public_state(state: LessonState) -> LessonState:
    """What ``GET /api/lessons/{id}`` returns (v0.5, docs/V05-ARCH.md §7.3): a ready state always names
    its tier (the lesson's own when the state does not), so the page knows whether to show the vet
    legend. v0.6 crops the poll answers here."""
    if state.status == "ready" and state.lesson is not None and state.tier is None:
        return state.model_copy(update={"tier": state.lesson.tier})
    return state


def build_router(get_deps: Callable[[], PrepDeps], store: LessonStore, *, lesson_ttl_days: float | None = None) -> APIRouter:
    """``get_deps`` is called on first use, so importing the app does not load the kernel.
    ``lesson_ttl_days``: None reads ``LT_LESSON_TTL_DAYS`` (see ``prep.config``)."""
    jobs: dict[str, asyncio.Task] = {}

    def http_error(e: MaterialError) -> HTTPException:
        return HTTPException(HTTP_STATUS.get(e.reason, 500), detail={"reason": e.reason, "message": str(e)})

    # ---------------------------------------------------------------- prep jobs

    def start(lesson_id: str, material_id: str | None, text: str | None, run: int = 1) -> None:
        """``run``: how many runs of this job did not end cleanly, counting this one until it does."""
        folder = store.dir / lesson_id

        def remember(run: int) -> None:
            request = {"material_id": material_id, "text": text, "run": run}
            (folder / JOB_FILE).write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")

        folder.mkdir(parents=True, exist_ok=True)
        remember(run)
        store.publish(LessonState(id=lesson_id, status="ocr"))
        job = asyncio.create_task(
            prepare(lesson_id, get_deps(), text=text, material_id=material_id, on_state=store.publish)
        )
        jobs[lesson_id] = job

        def done(task: asyncio.Task) -> None:
            if jobs.get(lesson_id) is task:
                del jobs[lesson_id]
            try:
                if task.cancelled():  # a clean shutdown (see lifespan): leave the request to the next process
                    remember(run - 1)  # ... and do not hold this run against the job
                else:
                    (folder / JOB_FILE).unlink(missing_ok=True)
            except OSError:  # the folder was swapped under us by a finishing write_package
                pass

        job.add_done_callback(done)

    def resume_jobs() -> None:
        """Pick up the jobs a previous process (reloaded by ``pnpm dev``, or killed) left unfinished."""
        for marker in sorted(store.dir.glob(f"*/{JOB_FILE}")):
            lesson_id = marker.parent.name
            try:
                request = json.loads(marker.read_text(encoding="utf-8"))
                material_id, text, run = request.get("material_id"), request.get("text"), int(request.get("run", 1))
            except (OSError, ValueError, TypeError, AttributeError):
                marker.unlink(missing_ok=True)
                continue
            if not LESSON_ID.fullmatch(lesson_id) or lesson_id in jobs:
                continue
            if run >= MAX_JOB_RUNS:  # it keeps dying with the process: stop, and say so
                marker.unlink(missing_ok=True)
                if not (marker.parent / "lesson.json").is_file():  # else: the earlier good package stays
                    state = LessonState(id=lesson_id, status="failed", reason="internal_error",
                                        message=f"备课任务被中断了 {run} 次，已放弃；请重新上传")
                    (marker.parent / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
                continue
            log.info("resuming prep job %s (run %d)", lesson_id, run + 1)
            start(lesson_id, material_id, text, run + 1)

    def prune(keep: set[str]) -> None:
        ttl = load_settings().lesson_ttl_days if lesson_ttl_days is None else lesson_ttl_days
        if ttl > 0:
            removed = store.prune(ttl * 86400, keep)
            if removed:
                log.info("removed %d uploaded lesson(s) unused for %g days: %s", len(removed), ttl, " ".join(removed))

    @asynccontextmanager
    async def lifespan(_app):
        resume_jobs()
        yield
        # A clean shutdown. uvicorn kills the process right after this (it re-raises SIGTERM), so
        # the jobs are cancelled here, where their ``done`` callbacks still get to run.
        running = list(jobs.values())
        for job in running:
            job.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    router = APIRouter(prefix="/api", lifespan=lifespan)

    # ---------------------------------------------------------------- materials

    @router.post("/materials")
    async def create_material(request: Request) -> MaterialCreated:
        """multipart ``file``; 413 over 40 MB."""
        filename, content, content_type = await read_upload(request)
        try:
            return await get_deps().materials.upload(filename, content, content_type)
        except MaterialError as e:
            raise http_error(e) from e

    @router.get("/materials/{material_id}")
    async def get_material(material_id: str) -> MaterialDetail:
        try:
            return await get_deps().materials.get(material_id)
        except MaterialError as e:
            raise http_error(e) from e

    @router.get("/materials/{material_id}/{name:path}")
    async def get_material_file(material_id: str, name: str) -> Response:
        try:
            content, media_type = await get_deps().materials.file(material_id, name)
        except MaterialError as e:
            raise http_error(e) from e
        return Response(content, media_type=media_type)

    # ---------------------------------------------------------------- lessons

    @router.post("/lessons")
    async def create_lesson(body: LessonCreate) -> LessonCreated:
        if not body.material_id and not (body.text and body.text.strip()):
            raise HTTPException(422, detail="material_id or text is required")
        lesson_id = lesson_id_for(body.material_id, body.text)
        if lesson_id not in jobs:  # else: the same request is being prepared, join it
            start(lesson_id, body.material_id, body.text)
            await asyncio.to_thread(prune, set(jobs))
        return LessonCreated(lesson_id=lesson_id)

    @router.get("/lessons")
    async def list_lessons() -> list[str]:
        return store.ids()

    @router.get("/lessons/{lesson_id}")
    async def get_lesson(lesson_id: str) -> LessonState:
        """v0.5: a ready lesson says its ``tier`` (general: also ``vet`` counts and ``dual``); the core
        question is ``lesson.aim``, the stanza summaries ``lesson.stanzas[].brief``."""
        state = store.get(lesson_id)
        if state is None:
            raise HTTPException(404, detail=f"no lesson {lesson_id}")
        return public_state(state)

    @router.get("/lessons/{lesson_id}/events")
    async def lesson_events(lesson_id: str) -> EventSourceResponse:
        """SSE: one unnamed event per state change, ``data`` is a LessonState; ends at ready / failed."""
        if store.get(lesson_id) is None:
            raise HTTPException(404, detail=f"no lesson {lesson_id}")

        async def stream():
            async for state in store.events(lesson_id):
                yield {"data": state.model_dump_json()}

        return EventSourceResponse(stream())

    @router.get("/lessons/{lesson_id}/audio/{name}")
    async def lesson_audio(lesson_id: str, name: str) -> FileResponse:
        folder = store.folder(lesson_id)
        path = folder / "audio" / name if folder and SAFE_NAME.fullmatch(name) else None
        if path is None or not path.is_file():
            raise HTTPException(404, detail=f"no audio {lesson_id}/{name}")
        return FileResponse(path, media_type=mimetypes.guess_type(name)[0] or "audio/mpeg")

    return router
