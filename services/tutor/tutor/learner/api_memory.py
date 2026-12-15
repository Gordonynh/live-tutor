"""``/api/learners/{lid}`` routes of the memory entries and the consolidation (docs/V10-ARCH.md §8.1; WP10-C).

| method | path                                         | body / reply                                                 |
|--------|----------------------------------------------|--------------------------------------------------------------|
| GET    | /api/learners/{lid}/entries                  | MemoryEntry[] (every status; refs labelled, days_ago)        |
| POST   | /api/learners/{lid}/entries                  | EntryCreate → MemoryEntry (source user)                      |
| PATCH  | /api/learners/{lid}/entries/{mid}            | EntryPatch → MemoryEntry (text / section → source user;      |
|        |                                              | status active on an orphan = 「保留」)                        |
| DELETE | /api/learners/{lid}/entries/{mid}            | 204                                                          |
| POST   | /api/learners/{lid}/consolidate/estimate     | ConsolidateEstimate (allowed, reason, cost of one call)      |
| POST   | /api/learners/{lid}/consolidate              | ConsolidateRun (status running; poll GET …/runs)             |
| GET    | /api/learners/{lid}/runs                     | ConsolidateRun[] newest first (at most 50)                   |
| POST   | /api/learners/{lid}/runs/{rid}/cancel        | ConsolidateRun                                               |

Errors ``detail = {reason, message}``: 404 ``no_learner`` / ``no_entry`` / ``no_run``; 422 ``empty``;
``POST …/consolidate`` 409 with the reason of ``Consolidator.check`` (``running``, ``no_model``, ``paused``,
``lesson_open``, ``no_new_evidence``, ``budget``). Writes pass the app's ``LocalOnly`` check.

``build_memory_router(mount)`` is the factory ``tutor.learner.api.mount_extras`` calls: the model is a
``ProviderModel`` over ``mount.hub`` (request role ``memory`` → ``task``, answers cached in ``data/cache/model``), the
ledger is ``Spend`` on ``mount.library.db`` priced at the ``task`` model, live lessons come from ``mount.sink``; it
appends the automatic trigger to ``mount.service.on_change`` and runs ``tick`` every minute from the router's
lifespan, which also closes runs left unfinished by the last process. ``memory_router(db, consolidator)`` is the bare
router for tests.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Callable

from contracts.learner import ConsolidateEstimate, ConsolidateRun, EntryCreate, EntryPatch, MemoryEntry
from fastapi import APIRouter, HTTPException, Response

from . import entries as entries_mod
from . import runs as runs_mod
from .consolidate import MESSAGES, Consolidator, Refused, request_role, sink_lessons
from .digest import library_info
from .learners import LearnerError

log = logging.getLogger("tutor.learner")


def _err(status: int, reason: str, message: str | None = None) -> HTTPException:
    return HTTPException(status, detail={"reason": reason, "message": message or MESSAGES.get(reason, reason)})


def build_memory_router(mount: Any) -> APIRouter:
    cons = consolidator(mount)
    service = getattr(mount, "service", None)
    if service is not None:
        service.on_change.append(cons.on_change)
    return memory_router(mount.db, cons, question_info=cons.question_info, auto=True)


def consolidator(mount: Any) -> Consolidator:
    """The ``Consolidator`` of a ``LearnerMount`` (also ``python -m tutor.learner consolidate`` with a partial one):
    the model of the ``task`` role, ``Spend`` on the library's db, live lessons from the sink."""
    hub = getattr(mount, "hub", None)
    settings = getattr(mount, "settings", None)
    lib = getattr(mount, "library", None)
    role = request_role()
    port = None
    if hub is not None:
        from ..modelport.provider import ProviderModel

        data_dir = getattr(settings, "data_dir", None)
        port = ProviderModel(hub, cache_dir=(data_dir / "cache" / "model") if data_dir is not None else None)

    def model() -> Any:
        try:
            return port if port is not None and port.resolve(role) is not None else None
        except Exception:  # noqa: BLE001
            return None

    def price() -> Any:
        r = model() and port.resolve(role)
        return hub.model_price(r.connection.id, r.binding.model) if r else None

    spend = None
    if lib is not None and getattr(lib, "db", None) is not None:
        from ..library.spend import Spend

        spend = Spend(lib.db, current_price=price)
    service = getattr(mount, "service", None)
    resolve = service.resolve if service is not None else (lambda lid: lid or "")
    return Consolidator(mount.db, model=model, spend=spend, price=price,
                        lessons=sink_lessons(getattr(mount, "sink", None), resolve),
                        question_info=library_info(getattr(lib, "db", None)))


def memory_router(db: Any, cons: Consolidator, *, question_info: Any = None, auto: bool = False,
                  clock: Callable[[], float] = time.time) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_app):
        try:
            with db.connect() as conn:
                runs_mod.close_unfinished(conn, clock())
        except Exception as e:  # noqa: BLE001
            log.warning("learner runs: not closed (%s)", type(e).__name__)
        ticker = asyncio.get_running_loop().create_task(cons.loop()) if auto else None
        try:
            yield
        finally:
            if ticker is not None:
                ticker.cancel()
                with contextlib.suppress(BaseException):
                    await ticker
            await cons.registry.close()

    router = APIRouter(prefix="/api/learners", lifespan=lifespan)

    def call(fn, *args, **kw):
        try:
            with db.connect() as conn:
                return fn(conn, *args, **kw)
        except LearnerError as e:
            raise _err(e.status, e.reason, e.message) from None

    def known(lid: str) -> None:
        with db.connect() as conn:
            if conn.execute("SELECT 1 FROM learners WHERE id = ?", (lid,)).fetchone() is None:
                raise _err(404, "no_learner")

    @router.get("/{lid}/entries", response_model=list[MemoryEntry])
    def list_entries(lid: str) -> list[MemoryEntry]:
        return call(entries_mod.list_entries, lid, now=clock(), question_label=_label(question_info))

    @router.post("/{lid}/entries", response_model=MemoryEntry)
    def create(lid: str, body: EntryCreate) -> MemoryEntry:
        mid = call(entries_mod.create, lid, body, now=clock())
        return call(entries_mod.get_entry, lid, mid, now=clock(), question_label=_label(question_info))

    @router.patch("/{lid}/entries/{mid}", response_model=MemoryEntry)
    def patch(lid: str, mid: str, body: EntryPatch) -> MemoryEntry:
        call(entries_mod.patch, lid, mid, body, now=clock())
        return call(entries_mod.get_entry, lid, mid, now=clock(), question_label=_label(question_info))

    @router.delete("/{lid}/entries/{mid}", status_code=204)
    def delete(lid: str, mid: str) -> Response:
        call(entries_mod.delete, lid, mid)
        return Response(status_code=204)

    @router.post("/{lid}/consolidate/estimate", response_model=ConsolidateEstimate)
    def estimate(lid: str) -> ConsolidateEstimate:
        known(lid)
        return cons.estimate(lid)

    @router.post("/{lid}/consolidate", response_model=ConsolidateRun)
    async def consolidate(lid: str) -> ConsolidateRun:
        known(lid)
        try:
            return cons.start(lid)
        except Refused as e:
            raise _err(404 if e.reason == "no_learner" else 409, e.reason) from None

    @router.get("/{lid}/runs", response_model=list[ConsolidateRun])
    def list_runs(lid: str) -> list[ConsolidateRun]:
        known(lid)
        with db.connect() as conn:
            return runs_mod.list_runs(conn, lid)

    @router.post("/{lid}/runs/{rid}/cancel", response_model=ConsolidateRun)
    async def cancel(lid: str, rid: str) -> ConsolidateRun:
        known(lid)
        run = cons.cancel(lid, rid)
        if run is None:
            raise _err(404, "no_run", "没有这次整理")
        return run

    return router


def _label(question_info: Any) -> Callable[[int], str | None] | None:
    if question_info is None:
        return None

    def label(qid: int) -> str | None:
        info = question_info(qid)
        return f"第 {info[0]} 题" if info and info[0] else None

    return label


__all__ = ["build_memory_router", "memory_router"]
