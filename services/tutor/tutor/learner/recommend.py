"""Recommend the next questions (docs/V10-ARCH.md §5.4; WP10-B). Only SQL and the stats; no model, no prep.

Candidates are library questions tagged (active tags, weight > 0, not removed by the user) with a topic the learner
needs: state ``weak``, ``maybe_weak`` or ``due``, and in the profile's subjects when the profile names some::

    need(t)  = max(1 - mastery(t), risk(t))            × 0.6 when the topic has fewer than 2 graded rows
    score(q) = Σ need(t) × weight(q, t)                 weight: the tag's weight / the question's strongest tag
             + 0.3 if q is a near question (similar.kind = near) of a question the learner got wrong
             + 0.2 if q's lesson is ready (opening it costs nothing)
             - 0.2 × |difficulty(q) - target|           target 1 / 2 / 3 for mastery < 0.4 / < 0.7 / else

Excluded: questions with evidence in the last 7 days and their ``same`` twins; of ``same`` twins only the best one is
kept. Ties: the ready lesson first, then the lower id. A learner without any graded evidence gets nothing (cold
start). Each recommendation says why (``reasons``) and, when its lesson is not ready, what preparing it would cost
(``estimate``: the queue's per-lesson figure, V09 §6.4). The library is only read (through ``LibraryStore``)."""

from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from contracts.learner import LearnerProfile, Recommendation, TopicStat
from contracts.library import Cost, QuestionSummary

from . import stats
from .retention import DAY

RECENT_S = 7 * DAY
FEW_GRADED_FACTOR = 0.6
NEAR_BONUS, READY_BONUS, DIFFICULTY_PENALTY = 0.3, 0.2, 0.2
WRONG_BELOW = 0.5
"""A graded row below this quality marks its question 「答错过」."""
NEED_STATES = ("weak", "maybe_weak", "due")
_PRIORITY = {"user": 3, "card": 2, "model": 1, "rule": 0}


def need(s: TopicStat) -> float:
    n = max(1.0 - (s.mastery if s.mastery is not None else 0.0), s.risk or 0.0)
    return n * (FEW_GRADED_FACTOR if s.graded < stats.WEAK_MIN_GRADED else 1.0)


def target_difficulty(mastery: float | None) -> int:
    if mastery is None:
        return 2
    return 1 if mastery < 0.4 else 2 if mastery < 0.7 else 3


@dataclass
class Scored:
    """A scored candidate (``score_questions``); WP10-F's evaluation reads these."""

    question_id: int
    score: float
    ready: bool
    topics: list[tuple[str, float]] = field(default_factory=list)  # (topic, need × weight), biggest first
    near_of: int | None = None  # the wrong question it is a near question of


def _active_tags(lconn: sqlite3.Connection, qids: list[int]) -> dict[int, dict[str, float]]:
    """``{question: {topic: weight}}``: rows of weight > 0 without the user's removals, the best source per topic."""
    out: dict[int, dict[str, float]] = defaultdict(dict)
    for k in range(0, len(qids), 500):
        chunk = qids[k:k + 500]
        rows = lconn.execute(f"SELECT question_id, topic_id, source, weight FROM tags WHERE question_id IN "
                             f"({','.join('?' * len(chunk))})", chunk).fetchall()
        removed = {(r[0], r[1]) for r in rows if r[2] == "user" and r[3] == 0}
        best: dict[tuple[int, str], tuple[int, float]] = {}
        for q, t, src, w in rows:
            if w <= 0 or (q, t) in removed:
                continue
            cand = (_PRIORITY.get(src, 0), float(w))
            if (q, t) not in best or cand > best[(q, t)]:
                best[(q, t)] = cand
        for (q, t), (_, w) in best.items():
            out[q][t] = w
    return out


def _in(lconn: sqlite3.Connection, sql: str, ids: list[Any], *args: Any) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = []
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        rows += lconn.execute(sql.format(marks=",".join("?" * len(chunk))), (*args, *chunk)).fetchall()
    return rows


def score_questions(conn: sqlite3.Connection, lconn: sqlite3.Connection, lid: str, *, now: float,
                    subjects: list[str] | None = None,
                    topic_stats: list[TopicStat] | None = None) -> list[Scored]:
    """Every candidate scored, best first (before the ``same`` de-duplication and the limit). ``conn``: learner.db,
    ``lconn``: library.db (read only)."""
    st = topic_stats if topic_stats is not None else stats.topic_stats(conn, lid, now=now)
    if not any(s.graded for s in st):
        return []
    subjects = subjects or []
    needs = {s.topic_id: s for s in st if s.state in NEED_STATES
             and (not subjects or s.subject is None or s.subject in subjects)}
    if not needs:
        return []
    recent = {r[0] for r in conn.execute("SELECT DISTINCT question_id FROM evidence WHERE learner_id = ? AND "
                                         "question_id IS NOT NULL AND ts >= ?", (lid, now - RECENT_S))}
    if recent:
        recent |= {r[0] for r in _in(lconn, "SELECT other_id FROM similar WHERE kind = 'same' AND question_id IN "
                                            "({marks})", sorted(recent))}
    wrong = sorted({r[0] for r in conn.execute(
        "SELECT DISTINCT question_id FROM evidence WHERE learner_id = ? AND question_id IS NOT NULL AND kind IN "
        "('check', 'self') AND quality IS NOT NULL AND quality < ?", (lid, WRONG_BELOW))})
    near_of: dict[int, int] = {}
    for r in _in(lconn, "SELECT question_id, other_id FROM similar WHERE kind = 'near' AND question_id IN ({marks}) "
                        "ORDER BY score DESC", wrong):
        near_of.setdefault(r[1], r[0])
    cand = sorted({r[0] for r in _in(lconn, "SELECT DISTINCT question_id FROM tags WHERE weight > 0 AND topic_id IN "
                                            "({marks})", sorted(needs))} - recent)
    if not cand:
        return []
    tags = _active_tags(lconn, cand)
    qrows = {r["id"]: r for r in _in(lconn, "SELECT id, lesson_id, prep, difficulty_set, difficulty_est FROM "
                                            "questions WHERE id IN ({marks})", cand)}
    out = []
    for qid in cand:
        tq, row = tags.get(qid), qrows.get(qid)
        if not tq or row is None:
            continue
        top = max(tq.values())
        parts = sorted(((t, need(needs[t]) * w / top) for t, w in tq.items() if t in needs), key=lambda p: (-p[1], p[0]))
        if not parts:
            continue
        known = [(needs[t].mastery, tq[t]) for t, _ in parts if needs[t].mastery is not None]
        mastery = sum(m * w for m, w in known) / sum(w for _, w in known) if known else None
        diff = row["difficulty_set"] if row["difficulty_set"] is not None else row["difficulty_est"]
        ready = row["prep"] == "ready" and row["lesson_id"] is not None
        score = (sum(v for _, v in parts) + (NEAR_BONUS if qid in near_of else 0.0) + (READY_BONUS if ready else 0.0)
                 - DIFFICULTY_PENALTY * abs((diff or 2) - target_difficulty(mastery)))
        out.append(Scored(qid, round(score, 6), ready, parts, near_of.get(qid)))
    out.sort(key=lambda s: (-s.score, not s.ready, s.question_id))
    return out


def _reason(s: TopicStat, checks: dict[str, tuple[int, int]], now: float) -> str:
    name = s.name
    if s.state == "due":
        days = int((now - (s.last_ts or now)) // DAY)
        return f"{days} 天没复习『{name}』" if days >= 1 else f"『{name}』该复习了"
    if s.state == "maybe_weak":
        return f"『{name}』近 30 天问了 {s.asks_30d} 次"
    n, right = checks.get(s.topic_id, (0, 0))
    if n:
        return f"『{name}』检查题 {n} 次对 {right} 次"
    return f"『{name}』掌握度 {s.mastery or 0:.2f}（依据 {s.graded} 条）"


def summary_of(store: Any, qid: int) -> QuestionSummary | None:
    detail = store.question_detail(qid)
    if detail is None:
        return None
    return QuestionSummary.model_validate(detail.model_dump(include=set(QuestionSummary.model_fields)))


def recommend(conn: sqlite3.Connection, store: Any, lid: str, *, now: float | None = None, limit: int = 3,
              subjects: list[str] | None = None, per_lesson: Callable[[], Cost] | None = None) -> list[Recommendation]:
    """``GET /recommend``. ``store``: the ``LibraryStore`` (only its ``db.connect()`` and ``question_detail`` are
    used). ``subjects`` None = the learner's profile. ``per_lesson``: the queue's per-lesson cost (``estimate``)."""
    now = time.time() if now is None else now
    if subjects is None:
        row = conn.execute("SELECT profile_json FROM learners WHERE id = ?", (lid,)).fetchone()
        try:
            subjects = list(LearnerProfile.model_validate_json(row[0] or "{}").subjects) if row is not None else []
        except ValueError:
            subjects = []
    st = stats.topic_stats(conn, lid, now=now)
    by_id = {s.topic_id: s for s in st}
    with store.db.connect() as lconn:
        scored = score_questions(conn, lconn, lid, now=now, subjects=subjects, topic_stats=st)
        if not scored:
            return []
        same: dict[int, set[int]] = defaultdict(set)
        for r in _in(lconn, "SELECT question_id, other_id FROM similar WHERE kind = 'same' AND question_id IN ({marks})",
                     [s.question_id for s in scored]):
            same[r[0]].add(r[1])
        picked: list[Scored] = []
        taken: set[int] = set()
        for s in scored:
            if s.question_id in taken:
                continue
            picked.append(s)
            taken |= {s.question_id} | same[s.question_id]
            if len(picked) >= limit:
                break
        labels = {r[0]: r[1] for r in _in(lconn, "SELECT id, label FROM questions WHERE id IN ({marks})",
                                          [s.near_of for s in picked if s.near_of is not None])}
    checks = stats.check_counts(conn, lid)
    cost = per_lesson() if per_lesson is not None else None
    out = []
    for s in picked:
        q = summary_of(store, s.question_id)
        if q is None:
            continue
        reasons = [_reason(by_id[t], checks, now) for t, _ in s.topics[:2]]
        if s.near_of is not None:
            label = labels.get(s.near_of)
            reasons.append(f"第 {label} 题的变式" if label else "做错过的题的变式")
        if not reasons:
            reasons = ["含需要复习的考点"]
        ready = q.prep == "ready"
        out.append(Recommendation(question=q, score=s.score, reasons=reasons, estimate=None if ready else cost))
    return out


__all__ = ["Scored", "need", "recommend", "score_questions", "target_difficulty"]
