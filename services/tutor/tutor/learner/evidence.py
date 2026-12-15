"""Evidence rows (layer 0; docs/V10-ARCH.md §3, §4.1, §7.1; WP10-A).

* ``to_row`` / ``from_row``: the contract ``Evidence`` ↔ an ``evidence`` row. Shared fields are columns;
  ``EvidenceCheck.outcome`` and ``EvidenceSelf.value`` go to ``outcome``, ``answer_ms`` / ``listen_ms`` to ``ms``,
  ``EvidenceAsk.words`` to ``words``; the other fields of a kind go to ``data_json`` (docs/handoff/V10-0.md §4).
* ``insert``: ``INSERT OR IGNORE`` on the idempotency key ``(learner_id, conn, kind, ref)``; ``seq`` is left to the
  trigger; ``evidence_topic`` is written only when the row went in. ``merge_play``: a reconnect's playback summary
  folded into the one already stored for the same connection key.
* ``check_quality`` / ``SELF_QUALITY``: the scores of §3.2.
* ``PlayTracker``: folds one connection's ``pos`` stream into an ``EvidencePlay`` summary (pure, no I/O).
* ``QuestionLookup``: the library question of a lesson or chat session and its topic snapshot (§3.4).
* ``stanza_kinds``: read / idea / solve / verify / recap of a lesson's stanzas (the scheme is not kept in
  ``lesson.json``, so it is read off the stanza ids and titles).

Nothing here logs a question's words or any question text.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import TypeAdapter

from contracts import Evidence, EvidencePlay, EvidenceTopic, Lesson

EVIDENCE = TypeAdapter(Evidence)
MAX_TOPICS = 5
TOPIC_PRIORITY = {"user": 3, "card": 2, "rule": 1, "model": 0}  # §3.4: user > card > rule > model
SELF_QUALITY = {"understood": 0.7, "unsure": 0.2, "known": 0.8}
GRADED = frozenset({"check", "self"})
READ_STANZA = "b0"  # the verbatim reading of the problem (prep/reading.py), skipped when lt.pref.readFirst is off

# fields that are columns (the rest of a kind's fields go to data_json)
_COLUMNS = ("id", "learner_id", "ts", "kind", "session_id", "conn", "ref", "lesson_id", "question_id", "subject",
            "stanza", "stanza_kind", "poll_id", "quality", "words")
_OUTCOME = {"check": "outcome", "self": "value"}
_MS = {"check": "answer_ms", "play": "listen_ms"}
ROW_COLUMNS = (*_COLUMNS, "topics_json", "outcome", "ms", "data_json")


def check_quality(outcome: str, tries: int) -> float | None:
    """§3.2: right at try 1 = 1.0, right later = 0.6, reveal = 0.0, timeout = 0.1, skipped = not graded."""
    if outcome == "right":
        return 1.0 if tries <= 1 else 0.6
    return {"reveal": 0.0, "timeout": 0.1}.get(outcome)


def to_row(ev: Any) -> dict[str, Any]:
    """A contract evidence object (or its dict) → the column values of its row."""
    d = ev.model_dump(mode="json") if hasattr(ev, "model_dump") else dict(ev)
    kind = d["kind"]
    row = {k: d.pop(k, None) for k in _COLUMNS}
    row["topics_json"] = json.dumps(d.pop("topics", []) or [], ensure_ascii=False)
    row["outcome"] = d.pop(_OUTCOME[kind]) if kind in _OUTCOME else None
    row["ms"] = d.pop(_MS[kind]) if kind in _MS else None
    row["data_json"] = json.dumps(d, ensure_ascii=False, sort_keys=True)
    return row


def from_row(row: sqlite3.Row | dict[str, Any]) -> Any:
    """An ``evidence`` row → the contract object (``EvidenceStudy`` … ``EvidenceSelf``)."""
    r = dict(row)
    kind = r["kind"]
    d: dict[str, Any] = json.loads(r.get("data_json") or "{}")
    for k in _COLUMNS:
        if r.get(k) is not None:
            d[k] = r[k]
    d["topics"] = json.loads(r.get("topics_json") or "[]")
    if kind in _OUTCOME and r.get("outcome") is not None:
        d[_OUTCOME[kind]] = r["outcome"]
    if kind in _MS and r.get("ms") is not None:
        d[_MS[kind]] = r["ms"]
    return EVIDENCE.validate_python(d)


def topic_ids(ev: Any) -> list[str]:
    return [t.topic_id for t in getattr(ev, "topics", [])]


def insert(conn: sqlite3.Connection, ev: Any) -> bool:
    """Write one evidence row (the caller owns the transaction). False when the idempotency key was taken."""
    row = to_row(ev)
    cols = ",".join(row)
    cur = conn.execute(f"INSERT OR IGNORE INTO evidence ({cols}) VALUES ({','.join('?' * len(row))})",
                       tuple(row.values()))
    if cur.rowcount != 1:
        return False
    conn.executemany("INSERT OR IGNORE INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                     [(ev.id, t.topic_id, t.weight) for t in ev.topics])
    return True


def merge_play(conn: sqlite3.Connection, ev: EvidencePlay) -> str | None:
    """A second playback summary under the same key (the page reconnected): fold it into the stored one with
    max / union, so replaying the same messages changes nothing. Returns the stored row's id."""
    old = conn.execute("SELECT * FROM evidence WHERE learner_id = ? AND conn IS ? AND kind = 'play' AND ref = ?",
                       (ev.learner_id, ev.conn, ev.ref)).fetchone()
    if old is None:
        return None
    prev = from_row(old)
    seen = list(dict.fromkeys([*prev.seen, *ev.seen]))
    order = {s: i for i, s in enumerate(seen)}
    furthest = max((s for s in (prev.furthest, ev.furthest) if s), key=lambda s: order.get(s, -1), default=None)
    merged = prev.model_copy(update={
        "ts": max(prev.ts, ev.ts), "seen": seen, "furthest": furthest, "finished": prev.finished or ev.finished,
        "replays": max(prev.replays, ev.replays),
        "skipped": [s for s in dict.fromkeys([*prev.skipped, *ev.skipped]) if s not in order],
        "read_skipped": None if prev.read_skipped is None and ev.read_skipped is None
        else bool(prev.read_skipped if prev.read_skipped is not None else True)
        and bool(ev.read_skipped if ev.read_skipped is not None else True),
        "rate": ev.rate if ev.rate is not None else prev.rate, "listen_ms": max(prev.listen_ms, ev.listen_ms)})
    row = to_row(merged)
    conn.execute("UPDATE evidence SET ts = ?, ms = ?, data_json = ? WHERE id = ?",
                 (row["ts"], row["ms"], row["data_json"], prev.id))
    return prev.id


# ---------------------------------------------------------------- stanza kinds

_KIND_TITLES = (("read", ("读题", "审题")), ("idea", ("思路", "分析")), ("verify", ("检验", "验证")),
                ("recap", ("小结", "总结", "回顾")), ("solve", ("求解", "计算", "证明", "解答", "第", "问")))


def stanza_kinds(lesson: Lesson) -> dict[str, str]:
    """Stanza id → scheme kind, read off the ids and titles (``b0`` and 读题 / 审题 = read …); unknown are left out."""
    out: dict[str, str] = {}
    for st in lesson.stanzas:
        if st.id == READ_STANZA:
            out[st.id] = "read"
            continue
        for kind, words in _KIND_TITLES:
            if any(w in (st.title or "") for w in words):
                out[st.id] = kind
                break
    return out


# ---------------------------------------------------------------- playback summary


@dataclass
class PlayTracker:
    """Folds the ``pos`` stream of one connection (§3.1 ``play``): stanzas reached, the furthest, finished, jumps
    back (replays), stanzas jumped over, whether the read stanza was skipped, the last rate and the audible time."""

    order: list[str]  # stanza ids in lesson order
    utts: dict[str, tuple[str, int, int]]  # lesson utt id → (stanza, index in lesson, dur ms)
    last_utt: str | None = None  # the final lesson utterance
    seen: list[str] = field(default_factory=list)
    replays: int = 0
    jumped: set[str] = field(default_factory=set)
    rate: float | None = None
    listen_ms: int = 0
    finished: bool = False
    _at: str | None = None  # stanza of the last lesson position
    _utt: str | None = None
    _ms: int = 0

    @classmethod
    def of(cls, lesson: Lesson) -> PlayTracker:
        utts: dict[str, tuple[str, int, int]] = {}
        last = None
        for st in lesson.stanzas:
            for u in st.utts:
                utts[u.id] = (st.id, len(utts), u.dur)
                last = u.id
        return cls(order=[s.id for s in lesson.stanzas], utts=utts, last_utt=last)

    def pos(self, utt: str | None, ms: int, rate: float | None = None) -> None:
        if rate is not None:
            self.rate = rate
        info = self.utts.get(utt or "")
        if info is None:  # a poll, qa or live sentence
            return
        stanza, idx, dur = info
        if utt == self._utt:
            self.listen_ms += max(0, min(ms, dur) - self._ms)
        else:
            prev = self.utts.get(self._utt or "")
            if prev is not None and idx == prev[1] + 1:  # played on into the next sentence
                self.listen_ms += max(0, prev[2] - self._ms)
            self.listen_ms += max(0, min(ms, dur))
        self._utt, self._ms = utt, max(min(ms, dur), self._ms if utt == self._utt else 0)
        si = self.order.index(stanza)
        if self._at is not None and stanza != self._at:
            ai = self.order.index(self._at)
            if si < ai:
                self.replays += 1
            elif si > ai + 1:
                self.jumped.update(self.order[ai + 1:si])
        elif self._at is None and si > 0:
            self.jumped.update(self.order[:si])
        self._at = stanza
        if stanza not in self.seen:
            self.seen.append(stanza)
        if utt == self.last_utt and ms >= dur:
            self.finished = True

    def summary(self) -> dict[str, Any]:
        """The ``EvidencePlay`` fields of this connection."""
        rank = {s: i for i, s in enumerate(self.order)}
        seen = sorted(self.seen, key=rank.__getitem__)
        return {"seen": seen, "furthest": seen[-1] if seen else None, "finished": self.finished,
                "replays": self.replays, "skipped": [s for s in self.order if s in self.jumped and s not in seen],
                "read_skipped": (READ_STANZA not in self.seen) if READ_STANZA in rank else None,
                "rate": self.rate, "listen_ms": self.listen_ms}


# ---------------------------------------------------------------- the question and its topics


@dataclass(frozen=True)
class QuestionInfo:
    question_id: int | None = None
    subject: str | None = None
    topics: tuple[EvidenceTopic, ...] = ()
    paper_id: str | None = None
    loose: bool = False


SUBJECTS = frozenset({"math", "physics", "chem", "bio", "chinese", "english", "history", "geo", "politics", "other"})


class QuestionLookup:
    """Reads the library (``library.db``) and the chat sessions: never writes. ``library``: anything with a
    ``connect()`` context manager over ``library.db`` (``LibraryDB``); ``sessions``: a ``SessionStore``. Both
    optional (no library → no question)."""

    def __init__(self, library: Any = None, sessions: Any = None, chat_paper: str = "pp000000000000") -> None:
        self.library, self.sessions, self.chat_paper = library, sessions, chat_paper

    def chat_question(self, chat: str | None) -> int | None:
        if not chat or self.sessions is None:
            return None
        row = self.sessions.get(chat)
        return row.get("question_id") if row else None

    def find(self, *, question_id: int | None = None, lesson_id: str | None = None) -> QuestionInfo:
        """The question (given, or the only one using ``lesson_id``) with its subject and topic snapshot."""
        if self.library is None:
            return QuestionInfo(question_id=question_id)
        with self.library.connect() as conn:
            if question_id is None and lesson_id:
                rows = conn.execute("SELECT id FROM questions WHERE lesson_id = ? LIMIT 2", (lesson_id,)).fetchall()
                if len(rows) != 1:
                    return QuestionInfo()
                question_id = rows[0]["id"]
            if question_id is None:
                return QuestionInfo()
            q = conn.execute("SELECT q.paper_id, p.subject FROM questions q JOIN papers p ON p.id = q.paper_id "
                             "WHERE q.id = ?", (question_id,)).fetchone()
            if q is None:
                return QuestionInfo()
            tags = conn.execute("SELECT topic_id, source, weight FROM tags WHERE question_id = ?",
                                (question_id,)).fetchall()
        topics = snapshot(tags)
        subject = q["subject"] if q["subject"] in SUBJECTS else None
        if subject is None and topics and topics[0].topic_id.split(".")[0] in SUBJECTS:
            subject = topics[0].topic_id.split(".")[0]
        return QuestionInfo(question_id=question_id, subject=subject, topics=tuple(topics), paper_id=q["paper_id"],
                            loose=q["paper_id"] == self.chat_paper)


def snapshot(tags: Iterable[Any]) -> list[EvidenceTopic]:
    """Tag rows (topic_id, source, weight) → at most 5 topics: per topic the best source; a user removal (weight 0)
    drops it; weight > 0, strongest first."""
    rows = [dict(t) for t in tags]
    removed = {r["topic_id"] for r in rows if r["source"] == "user" and r["weight"] <= 0}
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["weight"] <= 0 or r["topic_id"] in removed:
            continue
        cur = best.get(r["topic_id"])
        if cur is None or (TOPIC_PRIORITY.get(r["source"], -1), r["weight"]) > (
                TOPIC_PRIORITY.get(cur["source"], -1), cur["weight"]):
            best[r["topic_id"]] = r
    top = sorted(best.values(), key=lambda r: (-TOPIC_PRIORITY.get(r["source"], -1), -r["weight"], r["topic_id"]))
    return [EvidenceTopic(topic_id=r["topic_id"], weight=min(1.0, float(r["weight"]))) for r in top[:MAX_TOPICS]]


# ---------------------------------------------------------------- reading


def page(conn: sqlite3.Connection, lid: str, *, kind: str | None = None, topic: str | None = None,
         question: int | None = None, cursor: int | None = None, limit: int = 50) -> tuple[list[Any], int | None]:
    """Newest first (by ``seq``); ``topic`` matches the id or its subtree. Returns the items and the next cursor."""
    where, args = ["e.learner_id = ?"], [lid]
    if kind:
        where.append("e.kind = ?")
        args.append(kind)
    if question is not None:
        where.append("e.question_id = ?")
        args.append(question)
    if cursor is not None:
        where.append("e.seq < ?")
        args.append(cursor)
    if topic:
        where.append("EXISTS (SELECT 1 FROM evidence_topic t WHERE t.evidence_id = e.id "
                     "AND (t.topic_id = ? OR substr(t.topic_id, 1, ?) = ?))")
        args += [topic, len(topic) + 1, topic + "."]
    rows = conn.execute(f"SELECT e.* FROM evidence e WHERE {' AND '.join(where)} ORDER BY e.seq DESC LIMIT ?",
                        (*args, limit + 1)).fetchall()
    items = [from_row(r) for r in rows[:limit]]
    nxt = rows[limit - 1]["seq"] if len(rows) > limit else None
    return items, nxt


def topics_of(conn: sqlite3.Connection, ids: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for k in range(0, len(ids), 500):
        chunk = list(ids[k:k + 500])
        out |= {r[0] for r in conn.execute(
            f"SELECT DISTINCT topic_id FROM evidence_topic WHERE evidence_id IN ({','.join('?' * len(chunk))})",
            chunk)}
    return out
