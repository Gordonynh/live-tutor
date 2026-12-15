"""Layer 1: topic stats (docs/V10-ARCH.md §4.2; WP10-B).

One ``topic_stats`` row per learner and topic, computed deterministically from the evidence linked to the topic
(``evidence_topic``) plus the counts folded out of deleted old evidence (``base_json``, §7.2):

=================  ==========================================================================================
studied / lessons  distinct questions of ``study`` evidence / number of ``study`` rows
listen_ms          sum of ``play.ms`` (audible time)
graded             graded evidence (``check`` with a quality, ``self``) linked with weight >= 0.5
mastery            ``compute_mastery`` over those qualities in time order (None without any)
stability …        ``Retention.replay`` over the same evidence: stability, difficulty, next review (``due_at``)
risk               forgetting risk at ``now``
asks_30d           ``ask`` rows in the last 30 days;  replays_30d: ``play`` replays in the last 30 days
skips              ``check`` rows whose poll was skipped
last_ts            newest evidence of the topic
=================  ==========================================================================================

Two ways to write the table give the same rows (§9.2 item 4): ``update`` recomputes the given topics from their own
evidence (called after evidence is written or deleted), ``rebuild`` recomputes every topic of a learner from one scan.
Both evaluate the 30-day windows and the risk at ``now``; reads (``topic_stats``, ``overview``…) first rebuild a
learner whose rows are older than ``STALE_S`` (``meta['stats_at:<lid>']``), so time passing shows up as rising risk.

Verdicts (``state_of``) and every threshold live here as constants. All functions that take a ``conn`` run inside the
caller's transaction (``LearnerDB.connect()``); ``LearnerStats`` wraps them with its own connections. Nothing here
logs anything but ids and counts.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, NamedTuple

from contracts.learner import (Adjustment, LearnerOverview, LearnerPrefs, OverviewCounts, RecentStudy, TopicStat,
                               TopicStatRecord)

from .mastery import _RECENCY_WEIGHTS, compute_mastery
from .retention import DAY, RepetitionState, Retention, Review

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- constants (§4.2, §5.3)

WINDOW_S = 30 * DAY
"""The window of ``asks_30d`` and ``replays_30d``."""
MASTERY_MIN_WEIGHT = 0.5
"""Graded evidence counts for a topic only when the topic's weight on it is at least this."""
SELF_QUALITY = {"understood": 0.7, "unsure": 0.2, "known": 0.8}
"""Quality of a ``self`` row when the writer left ``quality`` empty."""
WEAK_MIN_GRADED, WEAK_BELOW = 2, 0.6
MAYBE_WEAK_ASKS, MAYBE_WEAK_RATE = 2, 1.5
"""maybe_weak (fewer than ``WEAK_MIN_GRADED`` graded rows): at least ``MAYBE_WEAK_ASKS`` asks on the topic in the last
30 days and at least ``MAYBE_WEAK_RATE`` asks per lesson on it in the same window (§4.2)."""
DUE_RISK = 0.5
MASTERED_MIN_GRADED, MASTERED_AT = 3, 0.8
UNSURE_BELOW = 3
"""Fewer graded rows than this: the page writes 「还说不准」."""
STALE_S = 3600.0
"""Reads rebuild a learner whose rows were computed longer ago than this."""
OVERVIEW_TOPICS = 5
OVERVIEW_RECENT = 5
READ_SKIP_LESSONS, READ_SKIP_MIN = 5, 3
POLL_RECENT, POLL_TIMEOUTS, POLL_FAST, POLL_FAST_MS = 10, 5, 8, 10_000
POLL_WAIT_FACTOR = 1.5
STATE_ORDER = {"weak": 0, "maybe_weak": 1, "due": 2, "ok": 3, "mastered": 4}
META_STATS_AT = "stats_at:"

_HISTORY = len(_RECENCY_WEIGHTS)  # compute_mastery only reads the newest five
_COLUMNS = ("studied", "lessons", "listen_ms", "graded", "mastery", "stability", "difficulty", "risk", "due_at",
            "asks_30d", "replays_30d", "skips", "last_ts")
_COUNTS = ("studied", "lessons", "listen_ms", "graded", "skips")
_RETENTION = Retention()


# ---------------------------------------------------------------- evidence rows

class Ev(NamedTuple):
    """One evidence row as linked to one topic."""

    seq: int
    id: str
    ts: float
    kind: str
    question_id: int | None
    lesson_id: str | None
    outcome: str | None
    quality: float | None
    ms: int | None
    replays: int
    weight: float


_EV_SQL = ("SELECT e.seq, e.id, e.ts, e.kind, e.question_id, e.lesson_id, e.outcome, e.quality, e.ms, e.data_json, "
           "et.topic_id, et.weight FROM evidence e JOIN evidence_topic et ON et.evidence_id = e.id "
           "WHERE e.learner_id = ?")
_EV_BY_TOPIC_SQL = ("SELECT e.seq, e.id, e.ts, e.kind, e.question_id, e.lesson_id, e.outcome, e.quality, e.ms, "
                    "e.data_json, et.topic_id, et.weight FROM evidence_topic et CROSS JOIN evidence e "
                    "ON e.id = et.evidence_id WHERE e.learner_id = ? AND et.topic_id IN ({marks})")
"""The per-topic read of ``update``: driven by ``evidence_topic``'s topic index (not by the learner's evidence)."""


def _ev(r: sqlite3.Row) -> Ev:
    replays = 0
    if r["kind"] == "play" and r["data_json"]:
        try:
            replays = int(json.loads(r["data_json"]).get("replays") or 0)
        except (ValueError, TypeError, AttributeError):
            replays = 0
    return Ev(r["seq"] or 0, r["id"], r["ts"], r["kind"], r["question_id"], r["lesson_id"], r["outcome"], r["quality"],
              r["ms"], replays, r["weight"])


def quality_of(kind: str, outcome: str | None, quality: float | None) -> float | None:
    """The graded quality of an evidence row, or None (ungraded kinds, a skipped poll)."""
    if kind == "check":
        return quality
    if kind == "self":
        return quality if quality is not None else SELF_QUALITY.get(outcome or "")
    return None


def review_of(e: Ev, q: float) -> Review:
    if e.kind == "self":
        return Review(timestamp=e.ts, quality=q, result="correct" if q >= 0.5 else "partial",
                      assessment_type="qualitative")
    return Review(timestamp=e.ts, quality=q, result="correct" if e.outcome == "right" else "incorrect",
                  assessment_type="quiz")


# ---------------------------------------------------------------- the computation

def compute(evs: list[Ev], base: dict[str, Any], now: float) -> dict[str, Any] | None:
    """The row of one topic from its evidence (sorted by ``ts``, ``seq``) and its folded ``base``; None when there is
    nothing (no evidence, empty base)."""
    if not evs and not base:
        return None
    cutoff = now - WINDOW_S
    questions: set[int] = set()
    lessons = listen = graded = asks = replays = skips = 0
    last = base.get("last_ts")
    quals: list[float] = [float(base[f"q{i}"]) for i in range(_HISTORY) if base.get(f"q{i}") is not None]
    reviews: list[Review] = []
    for e in evs:
        last = e.ts if last is None else max(last, e.ts)
        if e.kind == "study":
            lessons += 1
            if e.question_id is not None:
                questions.add(e.question_id)
        elif e.kind == "play":
            listen += e.ms or 0
            if e.ts >= cutoff:
                replays += e.replays
        elif e.kind == "ask":
            if e.ts >= cutoff:
                asks += 1
        elif e.kind == "check" and e.outcome == "skipped":
            skips += 1
        q = quality_of(e.kind, e.outcome, e.quality)
        if q is not None and e.weight >= MASTERY_MIN_WEIGHT:
            graded += 1
            quals.append(q)
            reviews.append(review_of(e, q))
    start = base_state(base)
    state: RepetitionState | None = None
    if reviews or start is not None:
        state = _RETENTION.replay(reviews, initial_state=start) if start is not None else _RETENTION.replay(reviews)
    return {
        "studied": int(base.get("studied") or 0) + len(questions),
        "lessons": int(base.get("lessons") or 0) + lessons,
        "listen_ms": int(base.get("listen_ms") or 0) + listen,
        "graded": int(base.get("graded") or 0) + graded,
        "mastery": compute_mastery(quals) if quals else None,
        "stability": state.stability if state else None,
        "difficulty": state.difficulty if state else None,
        "risk": _RETENTION.forgetting_risk(state, now=now) if state else None,
        "due_at": state.next_review_at if state else None,
        "asks_30d": asks,
        "replays_30d": replays,
        "skips": int(base.get("skips") or 0) + skips,
        "last_ts": last,
    }


def base_state(base: dict[str, Any]) -> RepetitionState | None:
    data = {k[3:]: v for k, v in base.items() if k.startswith("rs.")}
    return RepetitionState.load(data) if data.get("next_review_at") is not None else None


def fold_base(evs: list[Ev], base: dict[str, Any]) -> dict[str, float | None]:
    """The new ``base`` after the evidence ``evs`` (sorted) is folded into ``base`` and deleted (§7.2): counts, the
    newest five qualities (``q0``…``q4``, oldest first), the review state (``rs.<field>``) and ``last_ts``. Windowed
    counts are not kept (folded evidence is older than any window)."""
    row = compute(evs, base, now=0.0) or {}
    out: dict[str, float | None] = {k: float(row.get(k) or 0) for k in _COUNTS}
    if row.get("last_ts") is not None:
        out["last_ts"] = row["last_ts"]
    quals = [float(base[f"q{i}"]) for i in range(_HISTORY) if base.get(f"q{i}") is not None]
    reviews: list[Review] = []
    for e in evs:
        q = quality_of(e.kind, e.outcome, e.quality)
        if q is not None and e.weight >= MASTERY_MIN_WEIGHT:
            quals.append(q)
            reviews.append(review_of(e, q))
    for i, q in enumerate(quals[-_HISTORY:]):
        out[f"q{i}"] = q
    start = base_state(base)
    if reviews or start is not None:
        st = _RETENTION.replay(reviews, initial_state=start) if start is not None else _RETENTION.replay(reviews)
        out.update({f"rs.{k}": v for k, v in st.dump().items()})
    return out


def _sort(evs: list[Ev]) -> list[Ev]:
    return sorted(evs, key=lambda e: (e.ts, e.seq))


def _bases(conn: sqlite3.Connection, lid: str, topics: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    sql = "SELECT topic_id, base_json FROM topic_stats WHERE learner_id = ?"
    rows = conn.execute(sql, (lid,)).fetchall()
    want = set(topics) if topics is not None else None
    out = {}
    for r in rows:
        if want is not None and r["topic_id"] not in want:
            continue
        try:
            out[r["topic_id"]] = json.loads(r["base_json"] or "{}") or {}
        except ValueError:
            out[r["topic_id"]] = {}
    return out


def _write(conn: sqlite3.Connection, lid: str, tid: str, row: dict[str, Any] | None, base: dict[str, Any]) -> None:
    if row is None:
        conn.execute("DELETE FROM topic_stats WHERE learner_id = ? AND topic_id = ?", (lid, tid))
        return
    cols = ", ".join(_COLUMNS)
    marks = ", ".join("?" * len(_COLUMNS))
    sets = ", ".join(f"{c} = excluded.{c}" for c in _COLUMNS)
    conn.execute(f"INSERT INTO topic_stats (learner_id, topic_id, {cols}, base_json) VALUES (?, ?, {marks}, ?) "
                 f"ON CONFLICT(learner_id, topic_id) DO UPDATE SET {sets}",
                 (lid, tid, *(row[c] for c in _COLUMNS), json.dumps(base, sort_keys=True)))


# ---------------------------------------------------------------- writing

def update(conn: sqlite3.Connection, lid: str, topics: Iterable[str], *, now: float | None = None,
           rules: bool = True) -> int:
    """Recompute the rows of ``topics`` from their evidence (rows with nothing left are deleted), then refresh the
    learner's rule entries. Returns the number of topics recomputed."""
    now = time.time() if now is None else now
    topics = sorted(set(topics))
    if topics:
        bases = _bases(conn, lid, topics)
        for k in range(0, len(topics), 400):
            chunk = topics[k:k + 400]
            per: dict[str, list[Ev]] = defaultdict(list)
            for r in conn.execute(_EV_BY_TOPIC_SQL.format(marks=",".join("?" * len(chunk))), (lid, *chunk)):
                per[r["topic_id"]].append(_ev(r))
            for tid in chunk:
                base = bases.get(tid, {})
                _write(conn, lid, tid, compute(_sort(per.get(tid, [])), base, now), base)
    if rules:
        from . import rules as _rules
        _rules.refresh(conn, lid, now=now)
    return len(topics)


def rebuild(conn: sqlite3.Connection, lid: str | None = None, *, now: float | None = None, rules: bool = True) -> int:
    """Recompute every topic of ``lid`` (every learner when None) from one scan of its evidence; returns the number
    of rows written. Rows with neither evidence nor a folded base are deleted."""
    now = time.time() if now is None else now
    if lid is None:
        return sum(rebuild(conn, r[0], now=now, rules=rules)
                   for r in conn.execute("SELECT id FROM learners ORDER BY id").fetchall())
    bases = _bases(conn, lid)
    per: dict[str, list[Ev]] = defaultdict(list)
    for r in conn.execute(_EV_SQL, (lid,)):
        per[r["topic_id"]].append(_ev(r))
    written = 0
    for tid in sorted(set(per) | set(bases)):
        base = bases.get(tid, {})
        row = compute(_sort(per.get(tid, [])), base, now)
        _write(conn, lid, tid, row, base)
        written += row is not None
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (META_STATS_AT + lid, repr(now)))
    if rules:
        from . import rules as _rules
        _rules.refresh(conn, lid, now=now)
        _rules.mark_orphans(conn, lid, now=now)
    log.info("learner stats rebuilt: learner=%s topics=%d", lid, written)
    return written


def topics_of(conn: sqlite3.Connection, evidence_ids: Iterable[str]) -> set[str]:
    """Topics linked to these evidence rows (read them before deleting the rows: the links go with them)."""
    ids = list(evidence_ids)
    out: set[str] = set()
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        out |= {r[0] for r in conn.execute(
            f"SELECT DISTINCT topic_id FROM evidence_topic WHERE evidence_id IN ({','.join('?' * len(chunk))})", chunk)}
    return out


def on_written(conn: sqlite3.Connection, lid: str, evidence_ids: Iterable[str], *, now: float | None = None) -> int:
    """After evidence rows were written: recompute their topics and refresh the rule entries."""
    return update(conn, lid, topics_of(conn, evidence_ids), now=now)


def after_delete(conn: sqlite3.Connection, lid: str, topics: Iterable[str], *, now: float | None = None) -> list[str]:
    """After evidence rows were deleted (``topics`` = ``topics_of`` them, read before the delete): recompute those
    topics, refresh the rule entries and mark entries whose every cited evidence is gone ``orphan``. Returns the ids
    of the entries that became orphans."""
    from . import rules as _rules
    update(conn, lid, topics, now=now)
    return _rules.mark_orphans(conn, lid, now=now)


def fold(conn: sqlite3.Connection, lid: str, before: float) -> list[str]:
    """Retention (§7.2): fold the learner's evidence with ``ts < before`` into ``base_json`` of every topic it is
    linked to and return the ids of all evidence older than ``before``. The caller deletes them in the same
    transaction and then calls ``after_delete``."""
    ids = [r[0] for r in conn.execute("SELECT id FROM evidence WHERE learner_id = ? AND ts < ?", (lid, before))]
    fold_ids(conn, lid, ids)
    return sorted(ids)


def fold_ids(conn: sqlite3.Connection, lid: str, evidence_ids: Iterable[str]) -> int:
    """Fold exactly these evidence rows (about to be deleted) into ``base_json`` of their topics; returns the number
    of topics touched. WP10-A's retention hook (``LearnerService.fold``) calls this through ``api_stats``. Folding a
    row twice counts it twice: call it once, right before the delete."""
    ids = list(evidence_ids)
    old: dict[str, list[Ev]] = defaultdict(list)
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        for r in conn.execute(_EV_SQL + f" AND e.id IN ({','.join('?' * len(chunk))})", (lid, *chunk)):
            old[r["topic_id"]].append(_ev(r))
    bases = _bases(conn, lid, old)
    for tid, evs in old.items():
        new = fold_base(_sort(evs), bases.get(tid, {}))
        conn.execute("INSERT INTO topic_stats (learner_id, topic_id, base_json) VALUES (?, ?, ?) "
                     "ON CONFLICT(learner_id, topic_id) DO UPDATE SET base_json = excluded.base_json",
                     (lid, tid, json.dumps(new, sort_keys=True)))
    return len(old)


def ensure_fresh(conn: sqlite3.Connection, lid: str, *, now: float | None = None) -> bool:
    """Rebuild ``lid`` when its rows are older than ``STALE_S`` (or were never rebuilt); True when it did."""
    now = time.time() if now is None else now
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (META_STATS_AT + lid,)).fetchone()
    try:
        at = float(row[0]) if row is not None else None
    except ValueError:
        at = None
    if at is not None and 0 <= now - at <= STALE_S:
        return False
    rebuild(conn, lid, now=now)
    return True


# ---------------------------------------------------------------- reading

@lru_cache(maxsize=4096)
def topic_name(tid: str) -> str:
    """Display name from the library's topic trees; the id when unknown."""
    try:
        from ..library import tags
        return tags.topic_name(tid) or tid
    except Exception:  # noqa: BLE001 - the trees are optional for the stats
        return tid


def topic_subject(tid: str) -> str | None:
    head = tid.split(".", 1)[0]
    return head if head in ("math", "physics", "chem", "bio") else None


def state_of(row: dict[str, Any] | sqlite3.Row, lessons_30d: int = 0, *, now: float, was_known: bool = False) -> str:
    """The verdict on a topic (§4.2): weak > maybe_weak > due > mastered > ok. ``lessons_30d``: ``study`` rows on the
    topic in the last 30 days (``window_lessons``), the denominator of the ask rate. ``was_known``: the topic's graded
    evidence once showed it known (``known_before``); low mastery on such a topic is forgetting — ``due``, a review —
    not ``weak``."""
    graded, mastery = row["graded"] or 0, row["mastery"]
    if graded >= WEAK_MIN_GRADED and mastery is not None and mastery < WEAK_BELOW:
        return "due" if was_known else "weak"
    asks = row["asks_30d"] or 0
    if graded < WEAK_MIN_GRADED and asks >= MAYBE_WEAK_ASKS and asks >= MAYBE_WEAK_RATE * max(1, lessons_30d):
        return "maybe_weak"
    if (row["risk"] is not None and row["risk"] >= DUE_RISK) or (row["due_at"] is not None and now >= row["due_at"]):
        return "due"
    if graded >= MASTERED_MIN_GRADED and mastery is not None and mastery >= MASTERED_AT:
        return "mastered"
    return "ok"


def _low(r: sqlite3.Row) -> bool:
    return (r["graded"] or 0) >= WEAK_MIN_GRADED and r["mastery"] is not None and r["mastery"] < WEAK_BELOW


def known_before(conn: sqlite3.Connection, lid: str, topics: Iterable[str]) -> set[str]:
    """Of ``topics``, those whose graded evidence (with the qualities folded into ``base_json``) once reached mastery
    ``MASTERED_AT`` over at least ``WEAK_MIN_GRADED`` rows: the learner showed they could do it, so a later run of
    failures is forgetting (a review), not a gap (§4.2)."""
    topics = sorted(set(topics))
    if not topics:
        return set()
    quals: dict[str, list[float]] = {}
    for r in conn.execute(f"SELECT topic_id, base_json FROM topic_stats WHERE learner_id = ? AND topic_id IN "
                          f"({','.join('?' * len(topics))})", (lid, *topics)):
        base = json.loads(r["base_json"] or "{}")
        quals[r["topic_id"]] = [float(base[f"q{i}"]) for i in range(_HISTORY) if base.get(f"q{i}") is not None]
    out = {t for t, hist in quals.items() if len(hist) >= WEAK_MIN_GRADED and compute_mastery(hist) >= MASTERED_AT}
    rows = conn.execute(_EV_BY_TOPIC_SQL.format(marks=",".join("?" * len(topics))) + " AND e.kind IN ('check', 'self')",
                        (lid, *topics)).fetchall()
    for r in sorted(rows, key=lambda r: (r["ts"], r["seq"] or 0)):
        q = quality_of(r["kind"], r["outcome"], r["quality"])
        t = r["topic_id"]
        if q is None or r["weight"] < MASTERY_MIN_WEIGHT or t in out:
            continue
        hist = quals.setdefault(t, [])
        hist.append(q)
        if len(hist) >= WEAK_MIN_GRADED and compute_mastery(hist) >= MASTERED_AT:
            out.add(t)
    return out


def window_lessons(conn: sqlite3.Connection, lid: str, *, now: float) -> dict[str, int]:
    """``study`` rows of the last 30 days, per topic (any tag weight, like ``asks_30d``)."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT et.topic_id, COUNT(*) FROM evidence e JOIN evidence_topic et ON et.evidence_id = e.id "
        "WHERE e.learner_id = ? AND e.kind = 'study' AND e.ts >= ? GROUP BY et.topic_id", (lid, now - WINDOW_S))}


def ask_questions(conn: sqlite3.Connection, lid: str, *, now: float) -> dict[str, int]:
    """Distinct questions asked about in the last 30 days, per topic."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT et.topic_id, COUNT(DISTINCT e.question_id) FROM evidence e JOIN evidence_topic et ON et.evidence_id = "
        "e.id WHERE e.learner_id = ? AND e.kind = 'ask' AND e.ts >= ? GROUP BY et.topic_id", (lid, now - WINDOW_S))}


def check_counts(conn: sqlite3.Connection, lid: str, *, since: float | None = None) -> dict[str, tuple[int, int]]:
    """``(graded checks, right)`` per topic (``since``: only rows with ``ts >= since``); for 「3 次对 1 次」."""
    sql = ("SELECT et.topic_id, COUNT(*), SUM(e.outcome = 'right') FROM evidence e JOIN evidence_topic et ON "
           "et.evidence_id = e.id WHERE e.learner_id = ? AND e.kind = 'check' AND e.quality IS NOT NULL")
    args: list[Any] = [lid]
    if since is not None:
        sql += " AND e.ts >= ?"
        args.append(since)
    return {r[0]: (r[1], r[2] or 0) for r in conn.execute(sql + " GROUP BY et.topic_id", args)}


def _stat(r: sqlite3.Row, lessons_30d: int, now: float, was_known: bool = False) -> TopicStat:
    return TopicStat(topic_id=r["topic_id"], name=topic_name(r["topic_id"]), subject=topic_subject(r["topic_id"]),
                     studied=r["studied"], lessons=r["lessons"], listen_ms=r["listen_ms"], graded=r["graded"],
                     mastery=_unit(r["mastery"]), risk=_unit(r["risk"]), due_at=r["due_at"], asks_30d=r["asks_30d"],
                     replays_30d=r["replays_30d"], skips=r["skips"], last_ts=r["last_ts"],
                     state=state_of(r, lessons_30d, now=now, was_known=was_known))


def _unit(v: float | None) -> float | None:
    return None if v is None else min(1.0, max(0.0, float(v)))


def topic_stats(conn: sqlite3.Connection, lid: str, *, now: float | None = None, subject: str | None = None,
                fresh: bool = True) -> list[TopicStat]:
    """``GET /topics``: every topic of the learner (``subject``: only that subject's), weakest first (state order,
    then newest). ``fresh``: rebuild first when stale. Topics whose rows only hold folded counts and no graded
    evidence are listed too."""
    now = time.time() if now is None else now
    if fresh:
        ensure_fresh(conn, lid, now=now)
    recent = window_lessons(conn, lid, now=now)
    rows = conn.execute("SELECT * FROM topic_stats WHERE learner_id = ?", (lid,)).fetchall()
    known = known_before(conn, lid, [r["topic_id"] for r in rows if _low(r)])
    out = [_stat(r, recent.get(r["topic_id"], 0), now, r["topic_id"] in known) for r in rows]
    if subject is not None:
        out = [s for s in out if s.subject == subject]
    out.sort(key=lambda s: (STATE_ORDER[s.state], -(s.last_ts or 0), s.topic_id))
    return out


def topic_stat(conn: sqlite3.Connection, lid: str, tid: str, *, now: float | None = None) -> TopicStat | None:
    """One topic (no freshness rebuild: the risk is the stored one); for the ``<learner>`` block and the primer."""
    now = time.time() if now is None else now
    r = conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? AND topic_id = ?", (lid, tid)).fetchone()
    if r is None:
        return None
    n = conn.execute("SELECT COUNT(*) FROM evidence e JOIN evidence_topic et ON et.evidence_id = e.id WHERE "
                     "e.learner_id = ? AND et.topic_id = ? AND e.kind = 'study' AND e.ts >= ?",
                     (lid, tid, now - WINDOW_S)).fetchone()[0]
    return _stat(r, n, now, _low(r) and tid in known_before(conn, lid, [tid]))


def weak(conn: sqlite3.Connection, lid: str, *, now: float | None = None, limit: int | None = None) -> list[TopicStat]:
    """Topics in state weak or maybe_weak, weakest first."""
    out = [s for s in topic_stats(conn, lid, now=now) if s.state in ("weak", "maybe_weak")]
    out.sort(key=lambda s: (STATE_ORDER[s.state], s.mastery if s.mastery is not None else 1.0, s.topic_id))
    return out[:limit] if limit is not None else out


def due(conn: sqlite3.Connection, lid: str, *, now: float | None = None, limit: int | None = None) -> list[TopicStat]:
    """Topics in state due, highest risk first."""
    out = [s for s in topic_stats(conn, lid, now=now) if s.state == "due"]
    out.sort(key=lambda s: (-(s.risk or 0), s.due_at or 0, s.topic_id))
    return out[:limit] if limit is not None else out


def records(conn: sqlite3.Connection, lid: str) -> list[TopicStatRecord]:
    """Whole rows (with ``base``), for export."""
    out = []
    for r in conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? ORDER BY topic_id", (lid,)):
        try:
            base = json.loads(r["base_json"] or "{}")
        except ValueError:
            base = {}
        out.append(TopicStatRecord(topic_id=r["topic_id"], **{c: r[c] for c in _COLUMNS}, base=base))
    return out


@dataclass
class Habits:
    """Playback and poll habits over the newest evidence (§5.3), shared by the rule entries and the adjustments."""

    plays: int = 0                 # newest plays that know whether the read stanza was skipped (≤ READ_SKIP_LESSONS)
    read_skips: int = 0
    read_skip_ids: list[str] = field(default_factory=list)
    polls: int = 0                 # newest graded-or-skipped checks (≤ POLL_RECENT)
    timeouts: int = 0
    timeout_ids: list[str] = field(default_factory=list)
    fast: int = 0                  # answered within POLL_FAST_MS


def habits(conn: sqlite3.Connection, lid: str) -> Habits:
    h = Habits()
    for r in conn.execute("SELECT id, json_extract(data_json, '$.read_skipped') AS rs FROM evidence WHERE learner_id = "
                          "? AND kind = 'play' AND json_extract(data_json, '$.read_skipped') IS NOT NULL "
                          "ORDER BY ts DESC, seq DESC LIMIT ?", (lid, READ_SKIP_LESSONS)):
        h.plays += 1
        if r["rs"]:
            h.read_skips += 1
            h.read_skip_ids.append(r["id"])
    for r in conn.execute("SELECT id, outcome, ms FROM evidence WHERE learner_id = ? AND kind = 'check' "
                          "ORDER BY ts DESC, seq DESC LIMIT ?", (lid, POLL_RECENT)):
        h.polls += 1
        if r["outcome"] in ("timeout", "skipped"):
            h.timeouts += 1
            h.timeout_ids.append(r["id"])
        elif r["ms"] is not None and r["ms"] <= POLL_FAST_MS:
            h.fast += 1
    return h


def adjustments(conn: sqlite3.Connection, lid: str) -> list[Adjustment]:
    """Playback adjustments the habits suggest (§5.3); ``on`` = the learner's prefs already apply it."""
    row = conn.execute("SELECT prefs_json FROM learners WHERE id = ?", (lid,)).fetchone()
    try:
        prefs = LearnerPrefs.model_validate(json.loads(row[0] or "{}")) if row is not None else LearnerPrefs()
    except ValueError:
        prefs = LearnerPrefs()
    h = habits(conn, lid)
    out = []
    if h.read_skips >= READ_SKIP_MIN:
        out.append(Adjustment(key="read_first", text="以后缺省跳过读题段",
                              because=f"近 {h.plays} 节课 {h.read_skips} 次跳过读题段", on=prefs.read_first is False))
    if h.timeouts >= POLL_TIMEOUTS and h.fast < POLL_FAST:
        out.append(Adjustment(key="poll_wait", text=f"检查题的等待时间放长到 {POLL_WAIT_FACTOR:g} 倍（最多 90 秒）",
                              because=f"近 {h.polls} 次检查题 {h.timeouts} 次没来得及作答",
                              on=(prefs.poll_wait_scale or 1.0) > 1.0))
    return out


def overview(conn: sqlite3.Connection, lid: str, *, now: float | None = None) -> LearnerOverview:
    """``GET /overview``: counts, weak and due topics (≤ 5 each), recent lessons, adjustments."""
    now = time.time() if now is None else now
    stats = topic_stats(conn, lid, now=now)
    c = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT CASE WHEN kind = 'study' THEN question_id END), SUM(kind = 'study'), "
        "SUM(kind IN ('check', 'self') AND (quality IS NOT NULL OR kind = 'self')) FROM evidence WHERE learner_id = ?",
        (lid,)).fetchone()
    entries = conn.execute("SELECT COUNT(*) FROM entries WHERE learner_id = ? AND status = 'active'", (lid,)).fetchone()[0]
    counts = OverviewCounts(evidence=c[0] or 0, questions=c[1] or 0, lessons=c[2] or 0, graded=c[3] or 0,
                            entries=entries or 0)
    recent = [RecentStudy(question_id=r["question_id"], lesson_id=r["lesson_id"], ts=r["ts"], finished=bool(r["fin"]))
              for r in conn.execute(
                  "SELECT s.lesson_id, s.question_id, MAX(s.ts) AS ts, EXISTS (SELECT 1 FROM evidence p WHERE "
                  "p.learner_id = s.learner_id AND p.kind = 'play' AND p.lesson_id = s.lesson_id AND "
                  "json_extract(p.data_json, '$.finished')) AS fin FROM evidence s WHERE s.learner_id = ? AND "
                  "s.kind = 'study' GROUP BY COALESCE(s.lesson_id, s.id) ORDER BY ts DESC LIMIT ?",
                  (lid, OVERVIEW_RECENT))]
    return LearnerOverview(counts=counts,
                           weak=sorted([s for s in stats if s.state in ("weak", "maybe_weak")],
                                       key=lambda s: (STATE_ORDER[s.state], s.mastery if s.mastery is not None else 1.0,
                                                      s.topic_id))[:OVERVIEW_TOPICS],
                           due=sorted([s for s in stats if s.state == "due"],
                                      key=lambda s: (-(s.risk or 0), s.topic_id))[:OVERVIEW_TOPICS],
                           recent=recent, adjustments=adjustments(conn, lid))


# ---------------------------------------------------------------- facade

class LearnerStats:
    """The functions above with their own connections (``LearnerDB.connect()``) and a clock. Import-safe without
    FastAPI; WP10-D (``recall``) and WP10-F (evaluation) use it."""

    def __init__(self, db: Any, *, clock: Callable[[], float] = time.time) -> None:
        self.db, self.clock = db, clock

    # hooks of WP10-A's ``LearnerService`` (registered by ``api_stats.build_stats_router``)

    def on_change(self, change: Any) -> None:
        """``LearnerService.on_change``: evidence was added or deleted (``EvidenceChange``). Added → its topics are
        recomputed and the rule entries refreshed; deleted (one row, by question / time, retention) → the same, and
        entries left without any cited evidence become ``orphan``. ``reset`` (the tables are already empty) and
        ``import`` (stats rows come whole from the file; a read rebuilds them when stale) change nothing."""
        if change.reason in ("reset", "import"):
            return
        with self.db.connect() as conn:
            if change.deleted:
                after_delete(conn, change.learner_id, change.topics, now=self.clock())
            else:
                update(conn, change.learner_id, change.topics, now=self.clock())

    def fold(self, conn: sqlite3.Connection, lid: str, before: float | Iterable[Any]) -> None:
        """``LearnerService.fold``: inside the retention transaction, before the learner's evidence with
        ``ts < before`` is deleted (``stats.fold``). Also takes the evidence rows themselves (anything with ``["id"]``)."""
        if isinstance(before, (int, float)):
            fold(conn, lid, float(before))
        else:
            fold_ids(conn, lid, [r["id"] for r in before])

    def update(self, lid: str, topics: Iterable[str]) -> int:
        with self.db.connect() as conn:
            return update(conn, lid, topics, now=self.clock())

    def on_written(self, lid: str, evidence_ids: Iterable[str]) -> int:
        with self.db.connect() as conn:
            return on_written(conn, lid, evidence_ids, now=self.clock())

    def rebuild(self, lid: str | None = None) -> int:
        with self.db.connect() as conn:
            return rebuild(conn, lid, now=self.clock())

    def topics(self, lid: str, subject: str | None = None) -> list[TopicStat]:
        with self.db.connect() as conn:
            return topic_stats(conn, lid, now=self.clock(), subject=subject)

    def topic(self, lid: str, tid: str) -> TopicStat | None:
        with self.db.connect() as conn:
            return topic_stat(conn, lid, tid, now=self.clock())

    def weak(self, lid: str, limit: int | None = None) -> list[TopicStat]:
        with self.db.connect() as conn:
            return weak(conn, lid, now=self.clock(), limit=limit)

    def due(self, lid: str, limit: int | None = None) -> list[TopicStat]:
        with self.db.connect() as conn:
            return due(conn, lid, now=self.clock(), limit=limit)

    def overview(self, lid: str) -> LearnerOverview:
        with self.db.connect() as conn:
            return overview(conn, lid, now=self.clock())


__all__ = ["LearnerStats", "after_delete", "check_counts", "compute", "due", "ensure_fresh", "fold", "fold_base", "fold_ids",
           "on_written", "overview", "rebuild", "records", "state_of", "topic_stat", "topic_stats", "topics_of",
           "update", "weak"]
