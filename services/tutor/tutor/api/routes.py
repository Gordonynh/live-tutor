"""REST routes (MVP-ARCH §5): materials (proxied to ingest), lessons, prep events, audio."""

from __future__ import annotations

import asyncio
import mimetypes
import uuid
from typing import Callable

from contracts import LessonCreate, LessonCreated, LessonState, MaterialCreated, MaterialDetail
from fastapi import APIRouter, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

from ..prep.materials import SAFE_NAME, MaterialError
from ..prep.pipeline import PrepDeps, prepare
from ..prep.store import LessonStore

HTTP_STATUS = {"material_not_found": 404, "ingest_unavailable": 502, "ingest_error": 502}


def build_router(get_deps: Callable[[], PrepDeps], store: LessonStore) -> APIRouter:
    """``get_deps`` is called on first use, so importing the app does not load the kernel."""
    router = APIRouter(prefix="/api")
    jobs: set[asyncio.Task] = set()

    def http_error(e: MaterialError) -> HTTPException:
        return HTTPException(HTTP_STATUS.get(e.reason, 500), detail={"reason": e.reason, "message": str(e)})

    # ---------------------------------------------------------------- materials

    @router.post("/materials")
    async def create_material(file: UploadFile) -> MaterialCreated:
        try:
            return await get_deps().materials.upload(file.filename or "upload", await file.read(), file.content_type)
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
        lesson_id = "l" + uuid.uuid4().hex[:10]
        store.publish(LessonState(id=lesson_id, status="ocr"))
        job = asyncio.create_task(
            prepare(lesson_id, get_deps(), text=body.text, material_id=body.material_id, on_state=store.publish)
        )
        jobs.add(job)
        job.add_done_callback(jobs.discard)
        return LessonCreated(lesson_id=lesson_id)

    @router.get("/lessons")
    async def list_lessons() -> list[str]:
        return store.ids()

    @router.get("/lessons/{lesson_id}")
    async def get_lesson(lesson_id: str) -> LessonState:
        state = store.get(lesson_id)
        if state is None:
            raise HTTPException(404, detail=f"no lesson {lesson_id}")
        return state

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
