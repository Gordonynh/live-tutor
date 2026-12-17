"""Generated practice questions in the library (docs/V14-ARCH.md §4.5, §6.1; WP14-2).

Every practice batch that produced at least one usable question becomes one virtual paper (``papers.source = gen``,
「练习 · {主题前 16 字} · MM-DD」, ``status = ready``). Its questions go through ``LibraryStore.add_question`` like any
other (question key, MinHash, near questions, full-text row, rule tags), options into ``question_opts``; the topics the
request named are added as ``model`` tags. The key of each question (answer, explanation, ``verify``, how it is graded)
goes into ``gen_keys``: server-side data of the same rank as ``answers`` — never in ``qfts``, never in a
``QuestionSummary`` / ``QuestionDetail``, never in a lesson's material. The batch itself is a ``gen_batches`` row.

* :func:`save_batch` stores one batch; items with issues left after the repair are not stored (they count as failed).
* :func:`read_key` / :func:`keys_of`: a question's key, for graders and the guided-learning ``library_question_id``
  only (never a route, except :func:`answered_by` saying the learner has done the question).
* :func:`recent_questions` / :func:`batch_of`: the history helpers (earlier generated questions of a session or a
  learner, so a new batch can avoid them).
* :func:`near_in_library`: the library's near-duplicate of a new question text (MinHash bands, then
  ``text_similarity``), for ``agentic.practice_keys``.
* :func:`forget_learner`: a deleted learner's batches lose ``learner_id``; the questions stay (they are no personal
  data; the answers given live in the sessions and the evidence, which go with the learner).

Nothing here logs question text, answers, topics or titles: ids and counts only.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from contracts.library import SplitOption, SplitQuestion

from . import indexing, search
from .db import LibraryDB
from .store import LibraryStore

log = logging.getLogger("tutor.library")

GEN_SOURCE = "gen"
TITLE_TOPIC_CHARS = 16
UP_TYPES = ("choice", "true_false", "fill_in_blank", "short_answer", "written")
QTYPE_OF = {"choice": "choice", "true_false": "judge", "fill_in_blank": "blank", "short_answer": "answer",
            "written": "answer"}
DIFFICULTY_OF = {"easy": 1, "medium": 2, "hard": 3}
VERIFIED = ("ok", "open", "none")
GRADERS = ("choice", "judge", "model")
NEAR_LIBRARY = 0.92
HISTORY_CAP = 30
_TOPIC_ID = re.compile(r"^[a-z]+(\.[a-z0-9_]+)+$")
_SUBJECTS = ("math", "physics", "chem", "bio", "chinese", "english", "history", "geo", "politics")


def new_batch_id() -> str:
    return "gb" + uuid.uuid4().hex[:12]


def new_paper_id() -> str:
    return "pp" + uuid.uuid4().hex[:12]


def paper_title(topic: str, now: float | None = None) -> str:
    """「练习 · {主题前 16 字} · MM-DD」 (local date)."""
    t = " ".join((topic or "").split())[:TITLE_TOPIC_CHARS] or "练习题"
    day = datetime.fromtimestamp(time.time() if now is None else now).strftime("%m-%d")
    return f"练习 · {t} · {day}"


@dataclass
class GenItem:
    """One generated question as it is stored. ``options``: ``(label, text)`` pairs (choice cards; 对 / 错 for a
    true_false question); ``answer``: the option letter of a choice card, else the answer as written; ``up_type``: one of
    ``UP_TYPES``; ``issues``: what is still wrong after the repair (non-empty: not stored)."""

    text: str
    up_type: str
    answer: str
    explanation: str = ""
    options: list[tuple[str, str]] = field(default_factory=list)
    verify: str = ""
    verified: str = "none"
    grader: str = "model"
    difficulty: str = ""
    issues: list[str] = field(default_factory=list)
    ref_question_id: int | None = None


@dataclass
class GenBatch:
    """The request side of a batch. ``point_ref``: ``{path_id, point_id}`` of a guided-learning point;
    ``mimic_of``: the library ids of the reference questions; ``requested``: how many were asked for; ``failed``:
    failures that never became an item (the store adds the items with issues)."""

    mode: str = "custom"
    topic: str = ""
    topic_ids: list[str] = field(default_factory=list)
    learner_id: str | None = None
    session_id: str | None = None
    point_ref: dict[str, Any] | None = None
    mimic_of: list[int] = field(default_factory=list)
    requested: int = 0
    failed: int = 0
    prompt_sha: str = ""
    model: str = ""
    subject: str | None = None


@dataclass(frozen=True)
class SavedBatch:
    batch_id: str
    paper_id: str | None
    question_ids: list[int]
    completed: int
    failed: int


@dataclass(frozen=True)
class GenKey:
    """A ``gen_keys`` row. Server only."""

    question_id: int
    up_type: str
    answer: str
    explanation: str
    verify: str
    verified: str
    grader: str
    issues: list[str]
    ref_question_id: int | None


# ---------------------------------------------------------------- storing a batch


def _subject_of(batch: GenBatch) -> str | None:
    if batch.subject in _SUBJECTS:
        return batch.subject
    for tid in batch.topic_ids:
        head = tid.split(".", 1)[0]
        if head in _SUBJECTS:
            return head
    return None


def _known_topics(ids: Iterable[str]) -> list[str]:
    table = search.topic_table()
    return [t for t in dict.fromkeys(ids) if isinstance(t, str) and _TOPIC_ID.fullmatch(t) and t in table]


def _usable(item: GenItem) -> bool:
    return not item.issues and bool(item.text.strip()) and item.up_type in UP_TYPES


def save_batch(store: LibraryStore, batch: GenBatch, items: Sequence[GenItem], now: float | None = None) -> SavedBatch:
    """Store a batch: the ``gen_batches`` row always; the paper, its questions, options, tags and keys only when at
    least one item is usable (docs/V14-ARCH.md §6.4: a batch without a single good question makes no paper)."""
    now = time.time() if now is None else now
    bid = new_batch_id()
    good = [it for it in items if _usable(it)]
    failed = batch.failed + (len(items) - len(good))
    topics = _known_topics(batch.topic_ids)
    pid: str | None = None
    qids: list[int] = []
    if good:
        pid = new_paper_id()
        subject = _subject_of(batch)
        with store.db.connect() as conn:
            conn.execute("INSERT INTO papers (id, title, source, subject, sha, status, created_at, updated_at)"
                         " VALUES (?, ?, ?, ?, NULL, 'ready', ?, ?)",
                         (pid, paper_title(batch.topic, now), GEN_SOURCE, subject, now, now))
        try:
            for i, it in enumerate(good):
                q = SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype=QTYPE_OF[it.up_type], text=it.text.strip(),
                                  regions=[], confidence=1.0,
                                  options=[SplitOption(label=lab, text=txt) for lab, txt in it.options])
                qid = store.add_question(pid, i, q, None, 0, now=now)
                qids.append(qid)
                with store.db.connect() as conn:
                    _write_key(conn, qid, it)
                    if topics:
                        conn.executemany("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight)"
                                         " VALUES (?, ?, 'model', 1)", [(qid, t) for t in topics])
                        indexing.refresh_fts(conn, [qid])
            # the generator's difficulty as the estimate, after the last add (meta.apply estimates by position on
            # every add; a later reindex of the paper may estimate again — the user's value always wins)
            with store.db.connect() as conn:
                conn.executemany("UPDATE questions SET difficulty_est = ? WHERE id = ?",
                                 [(DIFFICULTY_OF[it.difficulty], qid) for it, qid in zip(good, qids)
                                  if it.difficulty in DIFFICULTY_OF])
        except BaseException:
            store.delete_paper(pid)  # all or nothing: a half-stored batch is no batch
            raise
    with store.db.connect() as conn:
        conn.execute(
            "INSERT INTO gen_batches (id, paper_id, learner_id, session_id, mode, topic, topic_ids_json, point_ref,"
            " mimic_of_json, requested, completed, failed, prompt_sha, model, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, pid, batch.learner_id, batch.session_id, batch.mode if batch.mode in ("custom", "mimic") else "custom",
             batch.topic or "", json.dumps(list(batch.topic_ids), ensure_ascii=False),
             json.dumps(batch.point_ref, ensure_ascii=False) if batch.point_ref else None,
             json.dumps([int(x) for x in batch.mimic_of]), max(batch.requested, len(items)), len(qids), failed,
             batch.prompt_sha or "", batch.model or "", now))
    log.info("practice batch %s stored: %d questions, %d failed", bid, len(qids), failed)
    return SavedBatch(bid, pid, qids, len(qids), failed)


def _write_key(conn: sqlite3.Connection, qid: int, it: GenItem) -> None:
    conn.execute("INSERT OR REPLACE INTO gen_keys (question_id, up_type, answer, explanation, verify, verified, grader,"
                 " issues_json, ref_question_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (qid, it.up_type, it.answer, it.explanation or "", it.verify or "",
                  it.verified if it.verified in VERIFIED else "none", it.grader if it.grader in GRADERS else "model",
                  json.dumps(list(it.issues), ensure_ascii=False), it.ref_question_id))


# ---------------------------------------------------------------- reading (server only)


def _key(r: sqlite3.Row) -> GenKey:
    try:
        issues = [str(x) for x in json.loads(r["issues_json"] or "[]")]
    except ValueError:
        issues = []
    return GenKey(question_id=int(r["question_id"]), up_type=r["up_type"], answer=r["answer"] or "",
                  explanation=r["explanation"] or "", verify=r["verify"] or "", verified=r["verified"] or "none",
                  grader=r["grader"] or "model", issues=issues, ref_question_id=r["ref_question_id"])


def read_key(db: LibraryDB, question_id: int) -> GenKey | None:
    """The key of a generated question; None for any other question. For graders and ``mastery_quiz`` only."""
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM gen_keys WHERE question_id = ?", (int(question_id),)).fetchone()
    return _key(r) if r is not None else None


def answer_text(db: LibraryDB, key: GenKey) -> str:
    """The key as a person reads it: 「C. y=2x+1」 for a choice, 「对」 / 「错」 for a true / false question, else the
    answer as written."""
    if key.up_type == "true_false":
        return {"A": "对", "B": "错"}.get(key.answer.strip().upper()[:1], key.answer)
    if key.up_type == "choice":
        letter = key.answer.strip().upper()[:1]
        with db.connect() as conn:
            r = conn.execute("SELECT text FROM question_opts WHERE question_id = ? AND label = ?",
                             (key.question_id, letter)).fetchone()
        return f"{letter}. {r[0]}" if r is not None and r[0] else key.answer
    return key.answer


def keys_of(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, GenKey]:
    out: dict[int, GenKey] = {}
    for i in range(0, len(ids), 500):
        chunk = [int(x) for x in ids[i:i + 500]]
        for r in conn.execute(f"SELECT * FROM gen_keys WHERE question_id IN ({','.join('?' * len(chunk))})", chunk):
            out[int(r["question_id"])] = _key(r)
    return out


def generated_status(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, str]:
    """``{question id: verified}`` of the generated questions among ``ids`` (``ok`` / ``open`` / ``none``); others are
    absent. A library without the v1.4 tables answers ``{}``."""
    out: dict[int, str] = {}
    try:
        for i in range(0, len(ids), 500):
            chunk = [int(x) for x in ids[i:i + 500]]
            for r in conn.execute(
                    "SELECT q.id, k.verified FROM questions q JOIN papers p ON p.id = q.paper_id"
                    " LEFT JOIN gen_keys k ON k.question_id = q.id"
                    f" WHERE p.source = ? AND q.id IN ({','.join('?' * len(chunk))})", (GEN_SOURCE, *chunk)):
                out[int(r[0])] = r[1] or "none"
    except sqlite3.OperationalError:  # no gen_keys yet (a library before migration 0006)
        return {}
    return out


def is_generated(db: LibraryDB, question_id: int) -> bool:
    with db.connect() as conn:
        r = conn.execute("SELECT p.source FROM questions q JOIN papers p ON p.id = q.paper_id WHERE q.id = ?",
                         (int(question_id),)).fetchone()
    return r is not None and r[0] == GEN_SOURCE


def batch_of(db: LibraryDB, batch_id: str) -> dict[str, Any] | None:
    """The ``gen_batches`` row with its question ids (paper order)."""
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM gen_batches WHERE id = ?", (batch_id,)).fetchone()
        if r is None:
            return None
        row = dict(r)
        row["question_ids"] = [x[0] for x in conn.execute(
            "SELECT id FROM questions WHERE paper_id = ? ORDER BY ord", (r["paper_id"],))] if r["paper_id"] else []
    return row


@dataclass(frozen=True)
class PastQuestion:
    question_id: int
    text: str
    up_type: str
    answer: str


def recent_questions(db: LibraryDB, *, session_id: str | None = None, learner_id: str | None = None,
                     limit: int = HISTORY_CAP) -> list[PastQuestion]:
    """The generated questions of a session's (else a learner's) batches, newest first, at most ``limit`` (the
    generator's 「已出的题」: answers go to the model side only)."""
    if session_id is None and learner_id is None:
        return []
    col, val = ("b.session_id", session_id) if session_id is not None else ("b.learner_id", learner_id)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT q.id, q.text, k.up_type, k.answer FROM gen_batches b JOIN questions q ON q.paper_id = b.paper_id"
            f" JOIN gen_keys k ON k.question_id = q.id WHERE {col} = ?"
            " ORDER BY b.created_at DESC, q.ord DESC LIMIT ?", (val, max(0, int(limit)))).fetchall()
    return [PastQuestion(int(r[0]), r[1] or "", r[2] or "", r[3] or "") for r in rows]


# ---------------------------------------------------------------- near duplicates


def near_in_library(db: LibraryDB, text: str, *, exclude: Iterable[int] = (),
                    min_sim: float = NEAR_LIBRARY) -> tuple[int, float] | None:
    """The library question most like ``text`` with ``text_similarity >= min_sim`` (candidates: the same question
    key, then the MinHash band buckets), as ``(id, similarity)``; None without one. ``exclude``: ids not to match
    (the mimic references, compared on their own)."""
    from ..modelport.replay import text_similarity
    from . import dedup
    from .store import qkey_of

    skip = {int(x) for x in exclude}
    body = (text or "").strip()
    if not body:
        return None
    cands: dict[int, int] = {}
    with db.connect() as conn:
        key = qkey_of(body)
        if key:
            for r in conn.execute("SELECT id FROM questions WHERE qkey = ?", (key,)):
                cands[int(r[0])] = dedup.BANDS
        mh = dedup.minhash(body)
        if mh is not None:
            bands = dedup.bands_of(mh)
            where = " OR ".join("(band = ? AND bucket = ?)" for _ in bands)
            args = [v for b, k in enumerate(bands) for v in (b, k)]
            for r in conn.execute(f"SELECT question_id, COUNT(*) AS c FROM qband WHERE {where} GROUP BY question_id"
                                  " ORDER BY c DESC, question_id LIMIT ?", (*args, dedup.LSH_CANDIDATES)):
                cands.setdefault(int(r[0]), int(r[1]))
        best: tuple[int, float] | None = None
        for cid in cands:
            if cid in skip:
                continue
            row = conn.execute("SELECT text FROM questions WHERE id = ?", (cid,)).fetchone()
            if row is None or not (row[0] or "").strip():
                continue
            sim = text_similarity(body[:dedup.SIM_CHARS], row[0][:dedup.SIM_CHARS])
            if sim >= min_sim and (best is None or sim > best[1]):
                best = (cid, sim)
    return best


# ---------------------------------------------------------------- the learner's side


def answered_by(sessions: Any, question_id: int, learner_id: str | None = None, *, default: bool = False) -> bool:
    """Has the learner done this library question: a graded card (``extra.card.result``) that names it as
    ``library_question_id`` in one of the learner's sessions (``default``: the default learner, who also owns the
    sessions without one). ``learner_id`` None: any session. ``sessions``: ``SessionStore``."""
    if sessions is None:
        return False
    who, args = "", []
    if learner_id is not None:
        who = " AND (s.learner_id = ? OR s.learner_id IS NULL)" if default else " AND s.learner_id = ?"
        args = [learner_id]
    try:
        with sessions.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages m JOIN sessions s ON s.id = m.session_id"
                " WHERE m.extra_json LIKE '%library_question_id%'"
                " AND json_extract(m.extra_json, '$.card.library_question_id') = ?"
                " AND json_extract(m.extra_json, '$.card.result') IS NOT NULL" + who + " LIMIT 1",
                (int(question_id), *args)).fetchone()
    except sqlite3.Error as exc:
        log.info("answered lookup failed (%s)", type(exc).__name__)
        return False
    return row is not None


def forget_learner(db: LibraryDB, learner_id: str) -> int:
    """A deleted learner: ``gen_batches.learner_id`` set to NULL; the questions stay. Returns the rows changed."""
    with db.connect() as conn:
        cur = conn.execute("UPDATE gen_batches SET learner_id = NULL WHERE learner_id = ?", (learner_id,))
        n = cur.rowcount
    if n:
        log.info("practice batches of a deleted learner unlinked: %d", n)
    return n
