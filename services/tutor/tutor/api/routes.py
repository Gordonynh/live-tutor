"""REST routes (MVP-ARCH §5): materials (proxied to ingest), lessons, prep events, audio.

Uploaded lessons:

- The id is a hash of the request (``store.lesson_id_for``), so the same material / text is
  prepared into the same ``data/lessons/l…`` folder every time; a request for a lesson that is
  being prepared right now joins that job.
- Lesson cache (docs/handoff/CACHE.md): asking again for a lesson that is ready and complete, made from the same
  problem (text, or material file sha256), writing prompts and models (``pipeline.lesson_key``), returns it at once
  without a model call. ``{"force": true}`` runs the pipeline again (model answers still come from the answer cache
  unless a request changed; TTS from the TTS cache).
- A job leaves ``<folder>/job.json`` (its request) until it finishes. A tutor process that finds
  one when it starts runs the job again, so ``pnpm dev`` reloading the service does not strand a
  lesson that was being prepared. A job whose process died without a clean shutdown
  ``MAX_JOB_RUNS`` times is given up (``failed`` / ``internal_error``); reloads and Ctrl-C are
  clean shutdowns and do not count.
- Each new job first deletes uploaded lessons unused for ``LT_LESSON_TTL_DAYS`` (default 7, 0 = keep
  everything). Only generated ids are touched, never ``p01`` or a ``tutor-prep --id`` package.

v0.6 (docs/V05-ARCH.md §3.4, §3.5, §5.5, §7.3):

- Jobs started here prepare a model-written lesson while it plays (``PrepDeps.stream``) and voice the other
  playback speeds (``PrepDeps.speeds``). The SSE stream ``/api/lessons/{id}/events`` carries, besides the unnamed
  ``LessonState`` events, the named events ``stanza.ready`` (``StanzaReady``) and ``notice`` (``Notice``, code
  ``prep_tail``); a subscriber that comes late gets the latest ``stanza.ready`` and the notices first.
- Every exit towards a page gives the trimmed lesson (``boardscript.poll.trim_answers``: no poll ``key``, no
  ``right`` / ``reveal`` sentences): ``GET /api/lessons/{id}``, the SSE ``LessonState.lesson`` and
  ``stanza.ready.lesson``, and ``GET /api/lessons/{id}/speed/{x}`` (the package of playback speed 1.25 / 1.5,
  404 when there is none). The server copy (``lesson.json``, the session's lesson) keeps them.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
from contextlib import asynccontextmanager
from typing import Callable

from contracts import Lesson, LessonCreate, LessonCreated, LessonState, MaterialCreated, MaterialDetail
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse
from starlette.datastructures import UploadFile

from ..prep.config import load_settings
from ..prep.materials import SAFE_NAME, MaterialError
from ..prep.pipeline import PrepDeps, speed_file
from ..prep.runner import MAX_JOB_RUNS, PrepFeed, PrepRunner, page_lesson  # noqa: F401 - re-exported (tests, tools)
from ..prep.store import LessonStore, lesson_id_for
from ..prep.tts import EXTRA_SPEEDS
from ..voice.session import closed_polls

log = logging.getLogger("tutor.api")

HTTP_STATUS = {"material_not_found": 404, "ingest_unavailable": 502, "ingest_error": 502}
MAX_UPLOAD_BYTES = 40 * 1024 * 1024  # the same cap as ingest (ingest.app.MAX_BYTES)
FORM_OVERHEAD_BYTES = 64 * 1024  # multipart boundaries and part headers around the file
DRAIN_FACTOR = 4  # a refused upload is read (and dropped) up to this many times the cap, then cut off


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
    """What ``GET /api/lessons/{id}`` and the SSE stream return (v0.5, docs/V05-ARCH.md §7.3): a ready state
    always names its tier (the lesson's own when the state does not), so the page knows whether to show the vet
    legend. v0.6: the lesson is trimmed (``page_lesson``)."""
    if state.lesson is not None:
        update: dict = {"lesson": page_lesson(state.lesson)}
        if state.status == "ready" and state.tier is None:
            update["tier"] = state.lesson.tier
        return state.model_copy(update=update)
    return state


def sse_event(kind: str, item) -> dict:
    if kind == "state":
        return {"data": public_state(item).model_dump_json()}
    return {"event": kind, "data": item.model_dump_json()}


def build_router(get_deps: Callable[[], PrepDeps], store: LessonStore, *, lesson_ttl_days: float | None = None,
                 stream: bool = True, speeds: tuple[float, ...] = EXTRA_SPEEDS,
                 keep: Callable[[], set[str]] | None = None, runner: PrepRunner | None = None) -> APIRouter:
    """``get_deps`` is called on first use, so importing the app does not load the kernel.
    ``lesson_ttl_days``: None reads ``LT_LESSON_TTL_DAYS`` (see ``prep.config``). v0.6: ``stream`` (prepare a
    model-written lesson while it plays) and ``speeds`` (playback speeds to voice besides 1) for the jobs started
    here. ``keep``: lessons the TTL must not delete (the chat sessions' lessons, docs/handoff/CHAT.md).
    v0.9b (WP9-G): ``runner`` is the app's ``PrepRunner`` (the batch queue shares it); None makes one from the other
    arguments."""
    runner = runner or PrepRunner(store, get_deps, stream=stream, speeds=speeds)
    jobs, feed = runner.jobs, runner.feed

    def http_error(e: MaterialError) -> HTTPException:
        return HTTPException(HTTP_STATUS.get(e.reason, 500), detail={"reason": e.reason, "message": str(e)})

    def prune(keep: set[str]) -> None:
        ttl = load_settings().lesson_ttl_days if lesson_ttl_days is None else lesson_ttl_days
        if ttl > 0:
            removed = store.prune(ttl * 86400, keep)
            if removed:
                log.info("removed %d uploaded lesson(s) unused for %g days: %s", len(removed), ttl, " ".join(removed))

    @asynccontextmanager
    async def lifespan(_app):
        runner.resume_jobs()
        yield
        await runner.shutdown()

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
        if lesson_id in jobs:  # the same request is being prepared: join it
            return LessonCreated(lesson_id=lesson_id)
        outcome = await runner.request(lesson_id, body.material_id, body.text, force=body.force)
        if outcome == "started":
            await asyncio.to_thread(prune, set(jobs) | (keep() if keep is not None else set()))
        return LessonCreated(lesson_id=lesson_id)

    @router.get("/lessons")
    async def list_lessons() -> list[str]:
        return store.ids()

    @router.get("/lessons/{lesson_id}")
    async def get_lesson(lesson_id: str, session: str | None = None) -> LessonState:
        """v0.5: a ready lesson says its ``tier`` (general: also ``vet`` counts and ``dual``); the core
        question is ``lesson.aim``, the stanza summaries ``lesson.stanzas[].brief``.

        FIX6 #4: ``?session=<sid>`` (the page's voice session on this lesson): the copy is trimmed only for the
        polls that session has not closed yet, so the figure labels and options a finished poll's answer was
        trimmed from come back; a lesson still being prepared returns what has been pushed so far. An unknown
        session, or one on another lesson, gets the copy every page gets."""
        state = store.get(lesson_id)
        if state is None:
            raise HTTPException(404, detail=f"no lesson {lesson_id}")
        closed = closed_polls(session, lesson_id) if session else None
        if closed is not None:
            server = store.lesson(lesson_id)
            if server is not None:
                return state.model_copy(update={"lesson": page_lesson(server, closed)})
        out = public_state(state)
        folder = store.folder(lesson_id)
        if out.status == "ready" and folder is not None:  # v0.6: which speed packages exist (§5.5)
            have = [x for x in EXTRA_SPEEDS if (folder / speed_file(x)).is_file()]
            if have:
                out = out.model_copy(update={"speeds": have})
        return out

    @router.get("/lessons/{lesson_id}/events")
    async def lesson_events(lesson_id: str) -> EventSourceResponse:
        """SSE: one unnamed event per state change, ``data`` is a LessonState; ends at ready / failed. v0.6: named
        events ``stanza.ready`` (``StanzaReady``) and ``notice`` (``Notice``) in between."""
        if store.get(lesson_id) is None:
            raise HTTPException(404, detail=f"no lesson {lesson_id}")

        async def events():
            queue, backlog = feed.subscribe(lesson_id)

            async def pump() -> None:
                try:
                    async for state in store.events(lesson_id):
                        queue.put_nowait(("state", state))
                finally:
                    queue.put_nowait(("end", None))

            task = asyncio.create_task(pump())
            try:
                for kind, item in backlog:
                    yield sse_event(kind, item)
                while True:
                    kind, item = await queue.get()
                    if kind == "end":
                        return
                    yield sse_event(kind, item)
            finally:
                task.cancel()
                feed.unsubscribe(lesson_id, queue)

        return EventSourceResponse(events())

    @router.get("/lessons/{lesson_id}/speed/{x}")
    async def lesson_speed(lesson_id: str, x: str, session: str | None = None) -> Response:
        """v0.6 (docs/V05-ARCH.md §5.5): the package of playback speed ``x`` (1.25, 1.5; 1 = the lesson itself),
        trimmed like every page copy; 404 when the lesson has no package of that speed."""
        try:
            speed = float(x)
        except ValueError:
            speed = 0.0
        folder = store.folder(lesson_id)
        lesson: Lesson | None = None
        if folder is not None and speed == 1:
            state = store.get(lesson_id)
            lesson = state.lesson if state is not None and state.status == "ready" else None
        elif folder is not None and speed in EXTRA_SPEEDS and (folder / speed_file(speed)).is_file():
            try:
                lesson = Lesson.model_validate_json((folder / speed_file(speed)).read_text(encoding="utf-8"))
            except ValueError:
                lesson = None
        if lesson is None:
            raise HTTPException(404, detail=f"no speed {x} for {lesson_id}")
        closed = (closed_polls(session, lesson_id) if session else None) or frozenset()  # FIX6 #4
        return Response(page_lesson(lesson, closed).model_dump_json(), media_type="application/json")

    @router.get("/lessons/{lesson_id}/audio/{name}")
    async def lesson_audio(lesson_id: str, name: str) -> FileResponse:
        folder = store.folder(lesson_id)
        path = folder / "audio" / name if folder and SAFE_NAME.fullmatch(name) else None
        if path is None or not path.is_file():
            raise HTTPException(404, detail=f"no audio {lesson_id}/{name}")
        return FileResponse(path, media_type=mimetypes.guess_type(name)[0] or "audio/mpeg")

    return router
