"""Recommend the next questions (docs/V10-ARCH.md §5.4; WP10-B, targeting reworked after WP10-F's evaluation). Only
SQL and the stats; no model, no prep.

Learning first, reviews interleaved. A studied topic is **known** when its evidence says so (state ``mastered``'s
test: ≥ 3 graded rows, mastery ≥ 0.8); every other topic with evidence is still being learned, whatever its review
state — a topic the learner met but never showed they can do is an open item, not a finished one. Per topic::

    gap(t)    = 0 if known else (1 - mastery(t))        mastery None = 0; × 0.6 with fewer than 2 graded rows
    review(t) = 0.5 × risk(t) if t is due (§4.2) else 0
    need(t)   = max(gap(t), review(t))                  × 0.5 for the strongest topics of the last 2 lessons (spacing)
    score(q)  = Σ need(t) × weight(q, t)                weight: the tag's weight / the question's strongest tag
              × (1 + 0.3 if q is a near question (similar.kind = near) of a question the learner got wrong
                   + 0.2 if q's lesson is ready (opening it costs nothing))
              × max(0, 1 - 0.2 × |difficulty(q) - target|)   target 1 / 2 / 3 for mastery < 0.4 / < 0.7 / else

The bonuses and the difficulty fit scale the need instead of adding to it: they rank questions that serve a need, and
cannot make a question on a closed topic worth a lesson.

A question whose top topic is there for a review (``review(t) > gap(t)``) is a review pick. One lesson in
``REVIEW_EVERY`` (4) is retrieval practice: when none of the learner's last three lessons was on a known topic and a
review pick exists, the best one leads the list whatever its score; otherwise review picks need the score and stay
within ``ceil(n × REVIEW_SHARE) - 1`` of the first n. The rule is the same for every ``limit``, so a short list is a
prefix of a long one.

Excluded: questions with evidence in the last 7 days and their ``same`` twins; of ``same`` twins only the best one is
kept. Ties: the ready lesson first, then the lower id. A learner without any graded evidence gets nothing (cold
start). Each recommendation says why (``reasons``) and, when its lesson is not ready, what preparing it would cost
(``estimate``: the queue's per-lesson figure, V09 §6.4). The library is only read (through ``LibraryStore``)."""

from __future__ import annotations

import math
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
REVIEW_WEIGHT = 0.5
"""A due review of a known topic weighs half of a gap of the same size (§5.4)."""
REVIEW_SHARE = 1 / 3
"""At most this share of a recommendation list are review picks (rounded up)."""
REVIEW_EVERY = 4
"""One lesson in ``REVIEW_EVERY`` is a review: when none of the last ``REVIEW_EVERY - 1`` lessons was a review (its
question's strongest topic is known) and a known topic is due, the best review pick leads the list; otherwise the list
holds one review pick fewer than ``REVIEW_SHARE`` allows."""
SPACED_LESSONS, SPACED_FACTOR = 2, 0.5
"""The strongest topics of the last ``SPACED_LESSONS`` lessons count their need × ``SPACED_FACTOR`` (interleave
topics instead of blocking one; the evidence of the lesson just studied predates what it taught)."""
_PRIORITY = {"user": 3, "card": 2, "model": 1, "rule": 0}


def known(s: TopicStat) -> bool:
    """The evidence shows the learner can do it: the ``mastered`` test of §4.2, whatever the review state."""
    return s.graded >= stats.MASTERED_MIN_GRADED and s.mastery is not None and s.mastery >= stats.MASTERED_AT


def gap(s: TopicStat) -> float:
    """What is still to learn: 0 for a known topic, else 1 - mastery (none yet = 0), × 0.6 on thin evidence."""
    if known(s):
        return 0.0
    g = 1.0 - (s.mastery if s.mastery is not None else 0.0)
    return g * (FEW_GRADED_FACTOR if s.graded < stats.WEAK_MIN_GRADED else 1.0)


def review(s: TopicStat) -> float:
    """Retrieval practice for a due topic: half its forgetting risk."""
    return REVIEW_WEIGHT * (s.risk or 0.0) if s.state == "due" else 0.0


def need(s: TopicStat) -> float:
    return max(gap(s), review(s))


def target_difficulty(mastery: float | None) -> int:
    if mastery is None:
        return 2
    return 1 if mastery < 0.4 else 2 if mastery < 0.7 else 3


def difficulty_fit(difficulty: int | None, target: int) -> float:
    """``max(0, 1 - 0.2 × |difficulty - target|)`` (no difficulty = 2). Shared with the agent's ``library_questions``
    (docs/V13-ARCH.md §4.7)."""
    return max(0.0, 1.0 - DIFFICULTY_PENALTY * abs((difficulty or 2) - target))


def recent_questions(conn: sqlite3.Connection, lconn: sqlite3.Connection, lid: str, *, now: float) -> set[int]:
    """Questions with evidence of learner ``lid`` in the last ``RECENT_S`` and their ``same`` twins. Shared with the
    agent's ``library_questions`` (docs/V13-ARCH.md §4.7: studied in the last 7 days → ranked last)."""
    recent = {r[0] for r in conn.execute("SELECT DISTINCT question_id FROM evidence WHERE learner_id = ? AND "
                                         "question_id IS NOT NULL AND ts >= ?", (lid, now - RECENT_S))}
    if recent:
        recent |= {r[0] for r in _in(lconn, "SELECT other_id FROM similar WHERE kind = 'same' AND question_id IN "
                                            "({marks})", sorted(recent))}
    return recent


@dataclass
class Scored:
    """A scored candidate (``score_questions``); WP10-F's evaluation reads these."""

    question_id: int
    score: float
    ready: bool
    topics: list[tuple[str, float]] = field(default_factory=list)  # (topic, need × weight), biggest first
    near_of: int | None = None  # the wrong question it is a near question of
    review: bool = False  # its top topic is there for a review, not for a gap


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
    needs = {s.topic_id: s for s in st if need(s) > 0
             and (not subjects or s.subject is None or s.subject in subjects)}
    if not needs:
        return []
    recent = recent_questions(conn, lconn, lid, now=now)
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
    spaced = set(last_topics(conn, lconn, lid, SPACED_LESSONS))
    qrows = {r["id"]: r for r in _in(lconn, "SELECT id, lesson_id, prep, difficulty_set, difficulty_est FROM "
                                            "questions WHERE id IN ({marks})", cand)}
    out = []
    for qid in cand:
        tq, row = tags.get(qid), qrows.get(qid)
        if not tq or row is None:
            continue
        top = max(tq.values())
        parts = sorted(((t, need(needs[t]) * (SPACED_FACTOR if t in spaced else 1.0) * w / top)
                        for t, w in tq.items() if t in needs), key=lambda p: (-p[1], p[0]))
        if not parts:
            continue
        rated = [(needs[t].mastery, tq[t]) for t, _ in parts if needs[t].mastery is not None]
        mastery = sum(m * w for m, w in rated) / sum(w for _, w in rated) if rated else None
        diff = row["difficulty_set"] if row["difficulty_set"] is not None else row["difficulty_est"]
        ready = row["prep"] == "ready" and row["lesson_id"] is not None
        bonus = 1.0 + (NEAR_BONUS if qid in near_of else 0.0) + (READY_BONUS if ready else 0.0)
        fit = difficulty_fit(diff, target_difficulty(mastery))
        score = sum(v for _, v in parts) * bonus * fit
        head = needs[parts[0][0]]
        out.append(Scored(qid, round(score, 6), ready, parts, near_of.get(qid), review(head) > gap(head)))
    out.sort(key=lambda s: (-s.score, not s.ready, s.question_id))
    return out


def _reason(s: TopicStat, checks: dict[str, tuple[int, int]], now: float) -> str:
    name = s.name
    if review(s) > gap(s):
        days = int((now - (s.last_ts or now)) // DAY)
        return f"{days} 天没复习『{name}』" if days >= 1 else f"『{name}』该复习了"
    if s.state == "maybe_weak":
        return f"『{name}』近 30 天问了 {s.asks_30d} 次"
    n, right = checks.get(s.topic_id, (0, 0))
    if n:
        return f"『{name}』检查题 {n} 次对 {right} 次"
    if not s.graded:
        return f"『{name}』学过 {s.lessons} 次，还没有检查记录"
    # COPY-2: a mastery in words with the count of graded answers, never 「掌握度 0.62（依据 n 条）」
    from .primer import tenths

    return f"『{name}』{tenths(s.mastery or 0)}（做过 {s.graded} 次）"


def last_topics(conn: sqlite3.Connection, lconn: sqlite3.Connection, lid: str, n: int) -> list[str]:
    """The strongest topic of each of the learner's last ``n`` lessons (``study`` rows), newest first."""
    qids = [r[0] for r in conn.execute("SELECT question_id FROM evidence WHERE learner_id = ? AND kind = 'study' AND "
                                       "question_id IS NOT NULL ORDER BY ts DESC, seq DESC LIMIT ?", (lid, n))]
    tags = _active_tags(lconn, sorted(set(qids)))
    return [max(tags[q].items(), key=lambda kv: (kv[1], kv[0]))[0] for q in qids if tags.get(q)]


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
        owed = not any(t in by_id and known(by_id[t]) for t in last_topics(conn, lconn, lid, REVIEW_EVERY - 1))
        lead = next((s for s in scored if s.review), None) if owed else None
        if lead is not None:
            scored = [lead] + [s for s in scored if s is not lead]
        reviews = 0
        for s in scored:
            # a review pick at position n (1-based) only while reviews stay within ceil(n × REVIEW_SHARE), one fewer
            # when the last lessons already had one: the same rule for every limit, so a short list is a prefix
            cap = math.ceil((len(picked) + 1) * REVIEW_SHARE) - (0 if owed else 1)
            if s.question_id in taken or (s.review and reviews >= cap):
                continue
            reviews += s.review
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


__all__ = ["Scored", "difficulty_fit", "gap", "known", "last_topics", "need", "recent_questions", "recommend",
           "review", "score_questions", "target_difficulty"]
