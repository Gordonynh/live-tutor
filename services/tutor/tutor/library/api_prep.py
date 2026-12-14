"""``/api/library`` prep routes of v0.9b (docs/V09-ARCH.md §6, §9.1, §9.2; WP9-G): the batch queue.

    POST   /prep/estimate    PrepRequest{question_ids | paper_id, only_missing, force} → PrepEstimate
    POST   /prep             PrepRequest (+ cap) → PrepQueued
    GET    /queue            → QueueState
    PATCH  /queue            QueuePatch{paused?, concurrency?, daily_cap?} → QueueState
    POST   /queue/cancel     QueueCancel{question_ids | paper_id | batch_id} → QueueState

The events ``queue`` (``QueueState``, at most once a second; a late subscriber gets the current one first) and
``question`` (``QuestionState``) go through the library's event stream ``GET /api/library/events``. Errors: 404 unknown
paper, 422 bad input; ``detail = {reason, message}``. Writes are covered by ``LocalOnly``. Nothing here logs question
text.

``build_prep_router(lib, queue)`` is mounted next to the library router (``tutor.app``); its lifespan starts and stops
the queue, so it is included after the router that resumes the jobs of the last process.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from contracts.library import PrepEstimate, PrepQueued, PrepRequest, QueueCancel, QueuePatch, QueueState
from fastapi import APIRouter, HTTPException

from .queue import PrepQueue


def build_prep_router(lib, queue: PrepQueue) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_app):
        await queue.startup()
        try:
            yield
        finally:
            await queue.shutdown()

    router = APIRouter(prefix="/api/library", lifespan=lifespan)

    def no_paper() -> HTTPException:
        return HTTPException(404, detail={"reason": "no_paper", "message": "没有这份试卷"})

    @router.post("/prep/estimate")
    async def prep_estimate(body: PrepRequest) -> PrepEstimate:
        est = queue.estimate(body)
        if est is None:
            raise no_paper()
        return est

    @router.post("/prep")
    async def prep(body: PrepRequest) -> PrepQueued:
        out = queue.enqueue(body)
        if out is None:
            raise no_paper()
        return out

    @router.get("/queue")
    async def get_queue() -> QueueState:
        return queue.state()

    @router.patch("/queue")
    async def patch_queue(body: QueuePatch) -> QueueState:
        return queue.patch(body)

    @router.post("/queue/cancel")
    async def cancel_queue(body: QueueCancel) -> QueueState:
        if body.paper_id is not None and lib.store.paper_row(body.paper_id) is None:
            raise no_paper()
        return queue.cancel(body)

    return router
