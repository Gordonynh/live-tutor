"""``reindex``: historical evidence relabelled with the library's current topic tags (docs/V10-ARCH.md §3.4; v1.0 fix).

Evidence snapshots its question's topics when it is written, so deleting a paper or re-tagging a question in the
library does not change history. After the tags changed (a question re-tagged by hand, the rule or card tagging run
again), ``reindex`` takes every evidence row that names a library question, computes the snapshot the sink would
write today (``evidence.QuestionLookup.find`` → ``evidence.snapshot``: weight > 0, user > card > rule > model, at
most 5) and, where it differs from the stored one, rewrites ``topics_json`` and ``subject`` and the row's
``evidence_topic`` links. Then the learner's ``topic_stats`` and rule entries are rebuilt from the evidence
(``stats.rebuild``), so the result is the same as if the evidence had been written under the new tags (§9.2 item 4:
rebuild = incremental).

Left as they are: rows without a question (no topics then or now), rows whose question is no longer in the library
(deleted paper: history is kept), and the counts that retention folded into ``topic_stats.base_json`` (their evidence
is gone, so they stay under the topics they had). Idempotent: a second run finds nothing to change and writes
nothing. One transaction per learner (the relabel and the rebuild commit together); may run while tutor is up. No
topic names, words or question text in logs or output: ids and counts only.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Iterable
from typing import Any

from contracts import EvidenceTopic

from . import stats
from .evidence import QuestionInfo, QuestionLookup

log = logging.getLogger("tutor.learner")


def _pairs(topics: Iterable[Any]) -> list[tuple[str, float]]:
    out = []
    for t in topics:
        tid, w = (t.topic_id, t.weight) if isinstance(t, EvidenceTopic) else (t["topic_id"], t["weight"])
        out.append((tid, float(w)))
    return out


def _topics_json(topics: Iterable[EvidenceTopic]) -> str:
    """The same text ``evidence.to_row`` writes for a snapshot."""
    return json.dumps([t.model_dump(mode="json") for t in topics], ensure_ascii=False)


class Relabel:
    """The current snapshot per library question (one library read per question, shared across learners)."""

    def __init__(self, lookup: QuestionLookup) -> None:
        self.lookup = lookup
        self._cache: dict[int, QuestionInfo | None] = {}

    def info(self, qid: int) -> QuestionInfo | None:
        """None when the question is not in the library (any more)."""
        if qid not in self._cache:
            got = self.lookup.find(question_id=qid)
            self._cache[qid] = got if got.question_id == qid else None
        return self._cache[qid]


def reindex_learner(conn: sqlite3.Connection, relabel: Relabel, lid: str, *, now: float | None = None) -> dict[str, int]:
    """Relabel one learner's evidence in ``conn`` (the caller's transaction) and rebuild its stats when anything
    changed. Returns counts: ``evidence`` rows looked at, ``changed``, ``missing`` (question gone), ``topics`` rows
    written by the rebuild (0 when nothing changed and no rebuild ran)."""
    now = time.time() if now is None else now
    rows = conn.execute("SELECT id, question_id, subject, topics_json FROM evidence WHERE learner_id = ? AND "
                        "question_id IS NOT NULL ORDER BY seq", (lid,)).fetchall()
    changed = missing = 0
    for r in rows:
        info = relabel.info(r["question_id"])
        if info is None:
            missing += 1
            continue
        try:
            old = _pairs(json.loads(r["topics_json"] or "[]"))
        except (ValueError, TypeError, KeyError):
            old = None
        if old == _pairs(info.topics) and r["subject"] == info.subject:
            continue
        conn.execute("UPDATE evidence SET topics_json = ?, subject = ? WHERE id = ?",
                     (_topics_json(info.topics), info.subject, r["id"]))
        conn.execute("DELETE FROM evidence_topic WHERE evidence_id = ?", (r["id"],))
        conn.executemany("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                         [(r["id"], t.topic_id, t.weight) for t in info.topics])
        changed += 1
    topics = stats.rebuild(conn, lid, now=now) if changed else 0
    return {"evidence": len(rows), "changed": changed, "missing": missing, "topics": topics}


def reindex(db: Any, library: Any, lids: Iterable[str], *, now: float | None = None) -> dict[str, float]:
    """``db``: the ``LearnerDB``; ``library``: the ``LibraryDB`` (None: nothing can be relabelled); ``lids``: the
    learners. One transaction per learner. Returns totals over them."""
    t0 = time.perf_counter()
    relabel = Relabel(QuestionLookup(library))
    total = {"learners": 0, "evidence": 0, "changed": 0, "missing": 0, "rebuilt": 0, "topics": 0}
    for lid in lids:
        total["learners"] += 1
        if library is None:
            continue
        with db.connect() as conn:
            got = reindex_learner(conn, relabel, lid, now=now)
        for k in ("evidence", "changed", "missing", "topics"):
            total[k] += got[k]
        total["rebuilt"] += got["changed"] > 0
        if got["changed"]:
            log.info("learner evidence relabelled: learner=%s changed=%d topics=%d", lid, got["changed"], got["topics"])
    total["questions"] = len(relabel._cache)
    total["seconds"] = round(time.perf_counter() - t0, 3)
    return total


__all__ = ["Relabel", "reindex", "reindex_learner"]
