"""The retention period of evidence (docs/V10-ARCH.md §7.2; WP10-A).

Evidence older than a learner's ``settings.retention_days`` (30 / 90 / 365; None = kept for ever) is deleted. Inside
the same transaction, before the delete, ``service.fold(conn, learner_id, cutoff)`` (WP10-B's ``stats.fold``) folds
the rows into ``topic_stats.base_json`` so mastery does not drop to nothing; afterwards ``on_change`` (reason
``retention``) recomputes the topics and marks the entries that cited only those rows ``orphan``. Stats, entries and
the profile never expire.

``RetentionClock`` runs ``expire`` at most once per ``every`` seconds; the evidence sink calls it when idle.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from contracts import LearnerSettings

from . import evidence as ev
from .learners import EvidenceChange

log = logging.getLogger("tutor.learner")

DAY = 86400.0
EVERY = 6 * 3600.0


def expire(service: Any, now: float | None = None) -> int:
    """Delete (after folding) every learner's expired evidence. Returns the number of rows deleted."""
    now = time.time() if now is None else now
    total = 0
    with service.db.connect() as conn:
        learners = [(r["id"], LearnerSettings.model_validate_json(r["settings_json"] or "{}"))
                    for r in conn.execute("SELECT id, settings_json FROM learners")]
    for lid, settings in learners:
        if settings.retention_days is None:
            continue
        cutoff = now - settings.retention_days * DAY
        with service.db.connect() as conn:
            rows = conn.execute("SELECT * FROM evidence WHERE learner_id = ? AND ts < ? ORDER BY ts, seq",
                                (lid, cutoff)).fetchall()
            if not rows:
                continue
            ids = [r["id"] for r in rows]
            topics = ev.topics_of(conn, ids)
            if service.fold is not None:
                service.fold(conn, lid, cutoff)
            conn.execute("DELETE FROM evidence WHERE learner_id = ? AND ts < ?", (lid, cutoff))
        total += len(ids)
        log.info("learner %s: %d evidence row(s) past %d days removed", lid, len(ids), settings.retention_days)
        service.changed(EvidenceChange(lid, deleted=tuple(ids), topics=frozenset(topics),
                                       graded=any(r["kind"] in ev.GRADED for r in rows), reason="retention"))
    return total


class RetentionClock:
    def __init__(self, service: Any, every: float = EVERY) -> None:
        self.service, self.every, self.last = service, every, 0.0

    def __call__(self) -> None:
        now = time.time()
        if now - self.last < self.every:
            return
        self.last = now
        try:
            expire(self.service, now)
        except Exception as e:  # noqa: BLE001 - tried again next time
            log.warning("learner retention failed (%s)", type(e).__name__)
