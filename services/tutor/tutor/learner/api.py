"""``/api/learners`` (docs/V10-ARCH.md §8.1; WP10-A): learners, evidence, export / import, reset.

    GET    /api/learners                         → Learner[]
    POST   /api/learners                         LearnerCreate → Learner
    PATCH  /api/learners/{lid}                   LearnerPatch → Learner
    DELETE /api/learners/{lid}?sessions=move|delete → 204 (not the default learner: 409)
    GET    /api/learners/{lid}/evidence?kind&topic&question&cursor&limit → EvidencePage
    POST   /api/learners/{lid}/evidence          SelfReport → Evidence (409 paused)
    DELETE /api/learners/{lid}/evidence/{eid}    → 204
    POST   /api/learners/{lid}/evidence/delete   EvidenceDelete → EvidenceDeleted
    GET    /api/learners/{lid}/export[?format=md] → LearnerExport (JSON) or Markdown
    POST   /api/learners/{lid}/import[?mode=replace|new] LearnerExport → Learner
    POST   /api/learners/{lid}/reset             {keep_profile} → Learner

Stats, recommendations and the primer (WP10-B), entries and consolidation (WP10-C) are other routers under the same
prefix, mounted by ``app.py``. Errors: ``detail = {reason, message}``. Writes pass the app's ``LocalOnly`` Origin
check. Nothing here logs names, profile text, words or question text.
"""

from __future__ import annotations

import importlib
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Response
from fastapi.responses import PlainTextResponse

from contracts import (EvidenceDelete, EvidenceDeleted, EvidenceKind, EvidencePage, Learner, LearnerCreate,
                       LearnerExport, LearnerPatch, SelfReport)
from contracts.common import Model

from .export import export_learner, import_learner, to_markdown
from .learners import LearnerError, LearnerService

log = logging.getLogger("tutor.learner")


@dataclass(frozen=True)
class LearnerMount:
    """What the router factories of the other v1.0 packages get (``mount_extras``)."""

    service: LearnerService  # learners, evidence, hooks: on_change, fold
    db: Any  # tutor.learner.db.LearnerDB (= service.db)
    library: Any = None  # tutor.library.api.LibraryService (library.db, store, queue …)
    sessions: Any = None  # tutor.sessions.SessionStore
    hub: Any = None  # tutor.providers.ProviderHub
    settings: Any = None  # tutor.prep.config.Settings
    sink: Any = None  # tutor.learner.sink.EvidenceSink


EXTRAS = (("tutor.learner.api_stats", "build_stats_router"),  # WP10-B: /overview /topics /recommend /primer
          ("tutor.learner.api_memory", "build_memory_router"))  # WP10-C: /entries /consolidate /runs


def mount_extras(app: FastAPI, mount: LearnerMount, extras: tuple[tuple[str, str], ...] = EXTRAS) -> list[str]:
    """Include ``module.factory(mount) -> APIRouter`` of every ``(module, factory)`` in ``extras`` that exists. A
    factory may also register hooks on ``mount.service`` (``on_change.append(...)``, ``fold = ...``). A module that
    is missing, fails to import or whose factory raises is skipped with a warning (its error type only), so the app
    starts either way."""
    mounted = []
    for module, factory in extras:
        try:
            mod = importlib.import_module(module)
        except ModuleNotFoundError as e:
            if e.name != module:
                log.warning("learner extra %s not mounted (%s)", module, type(e).__name__)
            continue
        except Exception as e:  # noqa: BLE001 - another package's file in progress must not stop the app
            log.warning("learner extra %s not mounted (%s)", module, type(e).__name__)
            continue
        try:
            app.include_router(getattr(mod, factory)(mount))
            mounted.append(module)
        except Exception as e:  # noqa: BLE001
            log.warning("learner extra %s not mounted (%s)", module, type(e).__name__)
    return mounted


class ResetBody(Model):
    keep_profile: bool = True


def build_learner_router(service: LearnerService, sink: Any = None) -> APIRouter:
    """``sink``: the evidence sink, flushed and stopped when the app shuts down."""

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if sink is not None:
                sink.close(2.0)

    router = APIRouter(prefix="/api/learners", lifespan=lifespan)

    def run(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except LearnerError as e:
            raise HTTPException(e.status, detail={"reason": e.reason, "message": e.message}) from None

    @router.get("", response_model=list[Learner])
    def list_learners() -> list[Learner]:
        return service.list()

    @router.post("", response_model=Learner)
    def create(body: LearnerCreate) -> Learner:
        return run(service.create, body)

    @router.patch("/{lid}", response_model=Learner)
    def patch(lid: str, body: LearnerPatch) -> Learner:
        return run(service.patch, lid, body)

    @router.delete("/{lid}", status_code=204)
    def delete(lid: str, sessions: Literal["move", "delete"] = "move") -> Response:
        run(service.delete, lid, sessions)
        return Response(status_code=204)

    @router.get("/{lid}/evidence", response_model=EvidencePage)
    def evidence(lid: str, kind: EvidenceKind | None = None, topic: str | None = None, question: int | None = None,
                 cursor: str | None = None, limit: int = 50) -> EvidencePage:
        items, nxt = run(service.evidence_page, lid, kind=kind, topic=topic, question=question, cursor=cursor,
                         limit=limit)
        return EvidencePage(items=items, next=nxt)

    @router.post("/{lid}/evidence")
    def self_report(lid: str, body: SelfReport):
        return run(service.add_self, lid, body).model_dump(mode="json")

    @router.delete("/{lid}/evidence/{eid}", status_code=204)
    def delete_one(lid: str, eid: str) -> Response:
        run(service.delete_evidence, lid, eid)
        return Response(status_code=204)

    @router.post("/{lid}/evidence/delete", response_model=EvidenceDeleted)
    def delete_where(lid: str, body: EvidenceDelete) -> EvidenceDeleted:
        return EvidenceDeleted(deleted=run(service.delete_where, lid, body))

    @router.get("/{lid}/export")
    def export(lid: str, format: Literal["json", "md"] = "json"):
        data = run(export_learner, service, lid)
        name = f"learner-{lid}.{format}"
        if format == "md":
            return PlainTextResponse(to_markdown(data), media_type="text/markdown; charset=utf-8",
                                     headers={"Content-Disposition": f'attachment; filename="{name}"'})
        return Response(data.model_dump_json(), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.post("/{lid}/import", response_model=Learner)
    def import_(lid: str, body: LearnerExport, mode: Literal["replace", "new"] = "replace") -> Learner:
        return run(import_learner, service, body, lid, mode)

    @router.post("/{lid}/reset", response_model=Learner)
    def reset(lid: str, body: ResetBody | None = None) -> Learner:
        return run(service.reset, lid, (body or ResetBody()).keep_profile)

    return router
