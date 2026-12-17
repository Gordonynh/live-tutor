"""The card before a lesson (docs/V10-ARCH.md §5.2 课前卡; WP10-B): at most four lines of text made from templates over
the stats, shown (not voiced) at the top of the lesson panel. Nothing when the learner has no evidence on the
question's topics and has not studied it.

    这题考 二面角、线面角。
    你在『二面角』的检查题 3 次对 1 次。
    『线面角』掌握度 0.62（依据 2 条，还说不准）。
    6 天前学过第 17 题（同考点）。

The question is ``question_id``, else the one library question on ``lesson_id`` (none or several: no card).
Evidence of the last ``CURRENT_S`` seconds is the lesson being opened and does not count as history.

``lesson_mastery`` (v1.0 fix, §5.3): whether every graded topic of the lesson's question is ``mastered``; the page then
marks the recap stanzas of the scheme rail 「已掌握，可跳过」. The topics are the question's tags snapshotted the way
evidence is (``evidence.snapshot``), so they are the ids the stats are kept under."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from contracts.learner import LessonMastery, Primer

from . import stats
from .evidence import QuestionLookup
from .retention import DAY

MAX_TOPICS = 3
TOPIC_LINES = 2
CURRENT_S = 600.0


_TENTHS = "一二三四五六七八九"


def tenths(mastery: float) -> str:
    """A mastery in words the student reads (「掌握了六成」), never a decimal (docs/COPY-STYLE.md)."""
    n = round(max(0.0, min(1.0, mastery)) * 10)
    if n <= 0:
        return "还没掌握"
    return "都掌握了" if n >= 10 else f"掌握了{_TENTHS[n - 1]}成"


def ago(ts: float, now: float) -> str:
    days = int(max(0.0, now - ts) // DAY)
    return "今天" if days == 0 else "昨天" if days == 1 else f"{days} 天前"


def _question(store: Any, question_id: int | None, lesson_id: str | None) -> int | None:
    if question_id is not None:
        return question_id
    if not lesson_id or store is None:
        return None
    with store.db.connect() as lconn:
        rows = lconn.execute("SELECT id FROM questions WHERE lesson_id = ? LIMIT 2", (lesson_id,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def primer(conn: sqlite3.Connection, store: Any, lid: str, *, question_id: int | None = None,
           lesson_id: str | None = None, now: float | None = None) -> Primer | None:
    """``GET /primer``: the card, or None (the route answers 204). ``store``: the ``LibraryStore`` (read only)."""
    now = time.time() if now is None else now
    qid = _question(store, question_id, lesson_id)
    if qid is None or store is None:
        return None
    q = store.question_detail(qid)
    if q is None:
        return None
    stats.ensure_fresh(conn, lid, now=now)
    topics = [t.id for t in (q.topics or [])][:MAX_TOPICS]
    names = [t.name for t in (q.topics or [])][:MAX_TOPICS]
    lines: list[str] = []
    if names:
        lines.append(f"这题考 {'、'.join(names)}。")
    checks = stats.check_counts(conn, lid)
    told = 0
    for tid in topics:
        if told >= TOPIC_LINES:
            break
        s = stats.topic_stat(conn, lid, tid, now=now)
        if s is None:
            continue
        n, right = checks.get(tid, (0, 0))
        if n:
            lines.append(f"你在「{s.name}」的检查题 {n} 次对 {right} 次。")
        elif s.mastery is not None:
            done = f"才做过 {s.graded} 次，还说不准" if s.graded < stats.UNSURE_BELOW else f"做过 {s.graded} 次"
            lines.append(f"「{s.name}」{tenths(s.mastery)}（{done}）。")
        elif s.asks_30d:
            lines.append(f"「{s.name}」近 30 天问过 {s.asks_30d} 次。")
        else:
            continue
        told += 1
    before = now - CURRENT_S
    own = conn.execute("SELECT MAX(ts) FROM evidence WHERE learner_id = ? AND kind = 'study' AND question_id = ? AND "
                       "ts < ?", (lid, qid, before)).fetchone()[0]
    history = None
    if own is not None:
        history = f"{ago(own, now)}学过这道题。"
    elif topics:
        r = conn.execute(
            f"SELECT e.question_id, MAX(e.ts) AS ts FROM evidence e JOIN evidence_topic et ON et.evidence_id = e.id "
            f"WHERE e.learner_id = ? AND e.kind = 'study' AND e.question_id IS NOT NULL AND e.question_id != ? AND "
            f"e.ts < ? AND et.topic_id IN ({','.join('?' * len(topics))}) GROUP BY e.question_id ORDER BY ts DESC "
            f"LIMIT 1", (lid, qid, before, *topics)).fetchone()
        if r is not None:
            with store.db.connect() as lconn:
                lab = lconn.execute("SELECT label FROM questions WHERE id = ?", (r["question_id"],)).fetchone()
            if lab is not None and lab[0]:
                history = f"{ago(r['ts'], now)}学过第 {lab[0]} 题（同考点）。"
    if history:
        lines.append(history)
    if told == 0 and history is None:
        return None
    return Primer(lines=lines[:4])


def lesson_mastery(conn: sqlite3.Connection, store: Any, lid: str, *, question_id: int | None = None,
                   lesson_id: str | None = None, now: float | None = None) -> LessonMastery:
    """``GET /lesson-mastery``. ``store``: the ``LibraryStore`` (None: empty). Never writes but a stale rebuild."""
    now = time.time() if now is None else now
    if store is None or (question_id is None and not lesson_id):
        return LessonMastery()
    info = QuestionLookup(store.db).find(question_id=question_id, lesson_id=lesson_id)
    if info.question_id is None:
        return LessonMastery()
    topics = [t.topic_id for t in info.topics if t.weight >= stats.MASTERY_MIN_WEIGHT]
    if not topics:
        return LessonMastery(question_id=info.question_id)
    stats.ensure_fresh(conn, lid, now=now)
    mastered = [t for t in topics if (s := stats.topic_stat(conn, lid, t, now=now)) is not None and s.state == "mastered"]
    return LessonMastery(question_id=info.question_id, topics=topics, mastered=mastered,
                         all_mastered=len(mastered) == len(topics))


__all__ = ["ago", "lesson_mastery", "primer"]
