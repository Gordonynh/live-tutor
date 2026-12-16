"""``/api/learners/{lid}`` read routes of the stats (docs/V10-ARCH.md §8.1; WP10-B). Types: ``contracts.learner``.

| method | path                                             | reply                                   |
|--------|--------------------------------------------------|-----------------------------------------|
| GET    | /api/learners/{lid}/overview                     | LearnerOverview                         |
| GET    | /api/learners/{lid}/topics?subject               | TopicStat[]                             |
| GET    | /api/learners/{lid}/recommend?limit=3            | Recommendation[] (empty on cold start)  |
| GET    | /api/learners/{lid}/primer?lesson_id&question_id | Primer, or 204 when there is nothing    |
| GET    | /api/learners/{lid}/lesson-mastery?lesson_id&question_id | LessonMastery (empty lists: no marker) |

Errors (``detail = {reason, message}``): 404 ``no_learner``. All of them only read (a stale learner's stats are rebuilt
first, ``stats.ensure_fresh``).

``build_stats_router(mount)`` is the factory WP10-A's ``tutor.learner.api.mount_extras`` calls with its
``LearnerMount``; besides the router it registers the stats hooks on ``mount.service`` (``on_change``: recompute the
topics of written / deleted evidence and refresh the rule entries; ``fold``: fold expiring evidence into
``topic_stats.base_json``). ``stats_router(db, …)`` is the bare router, for tests and other wiring.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from contracts.learner import LearnerOverview, LessonMastery, Primer, Recommendation, TopicStat
from contracts.library import Cost
from fastapi import APIRouter, HTTPException, Query, Response

from . import stats
from .primer import lesson_mastery
from .primer import primer as make_primer
from .recommend import recommend as make_recommendations

log = logging.getLogger("tutor.learner")


def build_stats_router(mount: Any) -> APIRouter:
    """The factory for ``mount_extras``: ``mount.db`` (``LearnerDB``), ``mount.library`` (``LibraryService``: its
    ``store``, and its ``queue`` for the per-lesson estimate, looked up per request since the queue is attached
    later), ``mount.service`` (``LearnerService``: the hooks)."""
    lib = getattr(mount, "library", None)

    def per_lesson() -> Cost | None:
        queue = getattr(lib, "queue", None)
        if queue is None:
            return None
        try:
            return queue.spend.per_lesson()[0]
        except Exception as e:  # noqa: BLE001 - a recommendation without an estimate is still one
            log.warning("learner recommend: no estimate (%s)", type(e).__name__)
            return None

    service = getattr(mount, "service", None)
    if service is not None:
        facade = stats.LearnerStats(mount.db)
        service.on_change.append(facade.on_change)
        service.fold = facade.fold
    return stats_router(mount.db, library=getattr(lib, "store", None), per_lesson=per_lesson)


def stats_router(db: Any, *, library: Any = None, per_lesson: Callable[[], Cost | None] | None = None,
                 clock: Callable[[], float] = time.time) -> APIRouter:
    """``db``: the ``LearnerDB``; ``library``: the ``LibraryStore`` (None: recommend gives [] and primer 204);
    ``per_lesson``: the prep queue's per-lesson cost for ``Recommendation.estimate`` (None: no estimate)."""
    router = APIRouter(prefix="/api/learners")

    def known(conn: Any, lid: str) -> None:
        if conn.execute("SELECT 1 FROM learners WHERE id = ?", (lid,)).fetchone() is None:
            raise HTTPException(404, detail={"reason": "no_learner", "message": "没有这个学习者"})

    @router.get("/{lid}/overview", response_model=LearnerOverview)
    def overview(lid: str) -> LearnerOverview:
        with db.connect() as conn:
            known(conn, lid)
            return stats.overview(conn, lid, now=clock())

    @router.get("/{lid}/topics", response_model=list[TopicStat])
    def topics(lid: str, subject: str | None = None) -> list[TopicStat]:
        with db.connect() as conn:
            known(conn, lid)
            return stats.topic_stats(conn, lid, now=clock(), subject=subject)

    @router.get("/{lid}/recommend", response_model=list[Recommendation])
    def recommend(lid: str, limit: int = Query(3, ge=1, le=10)) -> list[Recommendation]:
        with db.connect() as conn:
            known(conn, lid)
            if library is None:
                return []
            return make_recommendations(conn, library, lid, now=clock(), limit=limit, per_lesson=per_lesson)

    @router.get("/{lid}/primer", response_model=Primer, responses={204: {"description": "nothing to show"}})
    def primer(lid: str, lesson_id: str | None = None, question_id: int | None = None) -> Any:
        with db.connect() as conn:
            known(conn, lid)
            card = make_primer(conn, library, lid, question_id=question_id, lesson_id=lesson_id, now=clock())
        return Response(status_code=204) if card is None else card

    @router.get("/{lid}/lesson-mastery", response_model=LessonMastery)
    def mastery(lid: str, lesson_id: str | None = None, question_id: int | None = None) -> LessonMastery:
        """v1.0 fix (§5.3): the scheme rail's 「已掌握，可跳过」 marker on the recap stanzas."""
        with db.connect() as conn:
            known(conn, lid)
            return lesson_mastery(conn, library, lid, question_id=question_id, lesson_id=lesson_id, now=clock())

    return router


__all__ = ["build_stats_router", "stats_router"]
