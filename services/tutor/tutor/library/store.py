"""Reads and writes of ``data/library.db`` (docs/V09-ARCH.md §4.2; WP9-B): import batches and items, papers, their
source files, pages, sections, questions with parts, options and printed answers, split revisions, and the virtual
paper 「零散题目」 that holds the problems sent in chat.

Every value written into an enumerated column comes from a contract model (``contracts.library``), so the columns
hold the contract literals. Answers are written only to ``answers`` and read only by ``question_detail(answer=True)``.

A question's prep badge (``questions.prep``) is a cache; the lesson store is the truth. ``prep_of`` (given by the
service) turns a lesson id into ``(prep, reason)``; reads that return badges first bring the cached column of the
questions they touch up to date (``_sync_prep``), and the prep watcher (``events.PrepWatcher``) keeps it current while
a lesson is being prepared.

Nothing here logs question text, answers, titles or file names.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from contracts import AnchorIndex, LessonState
from contracts.library import (REVIEW_BELOW, ImportBatch, ImportItem, ImportOptions, PageInfo, PaperDetail, PaperList,
                               PaperMeta, PaperPatch, PaperSummary, PrepCounts, QuestionAnswer, QuestionDetail,
                               QuestionOption, QuestionPage, QuestionPart, QuestionQuery, QuestionState, QuestionSummary,
                               RasterPage, SectionInfo, SplitPlan, SplitQuestion, TopicTag)

from ..modelport.replay import problem_key
from . import indexing, search
from .db import LibraryDB
from .textsplit import excerpt

CHAT_PAPER_ID = "pp000000000000"
CHAT_PAPER_TITLE = "零散题目"
UNTITLED = "未命名试卷"
EXCERPT_CHARS = 120
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
INDEXED_PAPER_FIELDS = {"title", "subject", "year", "region", "exam", "grade"}
TERMINAL_ITEM = ("done", "partial", "duplicate", "failed", "cancelled")
RASTERED_STEPS = ("layout", "split", "crop", "store")

PrepOf = Callable[[str], tuple[str, str | None]]


def prep_from_state(state: LessonState | None) -> tuple[str, str | None]:
    """The badge of a lesson state (v0.9a has no queue: none / running / ready / failed)."""
    if state is None:
        return "none", None
    if state.status == "ready":
        return "ready", None
    if state.status == "failed":
        return "failed", state.reason
    return "running", None


def qkey_of(text: str) -> str | None:
    key = problem_key(text or "")
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else None


def paper_id_for(sha: str) -> str:
    return "pp" + sha[:12]


def group_sha(shas: Iterable[str]) -> str:
    """The sha of a photo group: of its files' sha256 sorted (docs/handoff/V09-0.md)."""
    return hashlib.sha256("\n".join(sorted(shas)).encode()).hexdigest()


def encode_cursor(values: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(values, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None, n: int) -> list[Any] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        values = json.loads(raw)
    except (ValueError, TypeError):
        raise ValueError("bad cursor") from None
    if not isinstance(values, list) or len(values) != n:
        raise ValueError("bad cursor")
    return values


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(int(limit), MAX_LIMIT))


GOLDEN_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")


def golden_page(golden_dir: Path | None, material_id: str) -> tuple[str, str] | None:
    """``(first page image name, text)`` of a golden fixture material (``d1`` … of the sample lessons, which a chat
    session opened from a sample points at): its page image is ``d1.png``, not ingest's ``pages/0.png``."""
    if golden_dir is None or not GOLDEN_ID.fullmatch(material_id):
        return None
    path = Path(golden_dir) / f"{material_id}.index.json"
    try:
        index = AnchorIndex.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not index.pages:
        return None
    return index.pages[0].img, "\n".join(ln.text for b in index.blocks for ln in b.lines)


@lru_cache(maxsize=256)
def _thumb(material_id: str | None, golden_dir: Path | None) -> str | None:
    return thumb_of(material_id, golden_dir)


def thumb_of(material_id: str | None, golden_dir: Path | None = None) -> str | None:
    if not material_id:
        return None
    golden = golden_page(golden_dir, material_id)
    if golden is not None:
        return f"/api/materials/{material_id}/{golden[0]}"
    return f"/api/materials/{material_id}/pages/0.png"


def _generated_extra(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict[str, Any]]:
    """v1.4: ``generated`` / ``key_status`` of the generated questions among ``ids`` (``gen_keys.verified``: ok /
    open / none), only the fields the contract has (none before WP14-0's contract lands). Other questions: nothing."""
    fields = [f for f in ("generated", "key_status") if f in QuestionSummary.model_fields]
    if not fields:
        return {}
    from .generated import generated_status

    out: dict[int, dict[str, Any]] = {}
    for qid, verified in generated_status(conn, ids).items():
        out[qid] = {k: v for k, v in (("generated", True), ("key_status", verified)) if k in fields}
    return out


class LibraryStore:
    def __init__(self, db: LibraryDB, prep_of: PrepOf | None = None, golden_dir: Path | None = None) -> None:
        self.db = db
        self.prep_of = prep_of
        self.golden_dir = golden_dir  # fixtures/golden: the sample materials' page names (``thumb``)

    # ================================================================== import batches and items

    def new_batch(self, options: ImportOptions) -> ImportBatch:
        bid = "ib" + uuid.uuid4().hex[:12]
        now = time.time()
        with self.db.connect() as conn:
            conn.execute("INSERT INTO import_batches (id, status, options_json, created_at, updated_at)"
                         " VALUES (?, 'open', ?, ?, ?)", (bid, options.model_dump_json(), now, now))
        batch = self.batch(bid)
        assert batch is not None
        return batch

    def batch(self, bid: str) -> ImportBatch | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM import_batches WHERE id = ?", (bid,)).fetchone()
            if row is None:
                return None
            items = conn.execute("SELECT * FROM import_items WHERE batch_id = ? ORDER BY ord", (bid,)).fetchall()
        return ImportBatch(id=row["id"], status=row["status"],
                           options=ImportOptions.model_validate_json(row["options_json"] or "{}"),
                           items=[self._item(r) for r in items], created_at=row["created_at"],
                           updated_at=row["updated_at"])

    @staticmethod
    def _item(r: sqlite3.Row) -> ImportItem:
        return ImportItem(batch_id=r["batch_id"], ord=r["ord"], kind=r["kind"], name=r["name"], bytes=r["bytes"],
                          group=r["group_key"], file_sha=r["file_sha"], paper_id=r["paper_id"], state=r["state"],
                          pages_done=r["pages_done"], pages_total=r["pages_total"], questions=r["questions"],
                          reason=r["reason"], duplicate_of=r["duplicate_of"])

    def item(self, bid: str, ord_: int) -> ImportItem | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM import_items WHERE batch_id = ? AND ord = ?", (bid, ord_)).fetchone()
        return self._item(r) if r is not None else None

    def item_step(self, bid: str, ord_: int) -> str | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT step FROM import_items WHERE batch_id = ? AND ord = ?", (bid, ord_)).fetchone()
        return r["step"] if r is not None else None

    def set_batch(self, bid: str, status: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE import_batches SET status = ?, updated_at = ? WHERE id = ?", (status, time.time(), bid))

    def batches(self, status: str) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id FROM import_batches WHERE status = ? ORDER BY created_at, id",
                                (status,)).fetchall()
        return [r["id"] for r in rows]

    def add_item(self, bid: str, kind: str, name: str, nbytes: int, group: str | None, sha: str) -> ImportItem:
        """A new item of an open batch. A file already in the library is a ``duplicate`` of its paper at once; a file
        uploaded twice into this batch is a ``duplicate`` whose paper is filled in once the first copy has one."""
        with self.db.connect() as conn:
            nxt = conn.execute("SELECT COALESCE(MAX(ord) + 1, 0) FROM import_items WHERE batch_id = ?",
                               (bid,)).fetchone()[0]
            state, dup = "queued", None
            known = self._paper_of_file(conn, sha)
            if known is not None:
                state, dup = "duplicate", known
            elif conn.execute("SELECT 1 FROM import_items WHERE batch_id = ? AND file_sha = ? AND state != 'duplicate'",
                              (bid, sha)).fetchone() is not None:
                state = "duplicate"
            conn.execute(
                "INSERT INTO import_items (batch_id, ord, kind, name, bytes, group_key, file_sha, state, duplicate_of)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (bid, nxt, kind, name, nbytes, group, sha, state, dup))
            conn.execute("UPDATE import_batches SET updated_at = ? WHERE id = ?", (time.time(), bid))
            r = conn.execute("SELECT * FROM import_items WHERE batch_id = ? AND ord = ?", (bid, nxt)).fetchone()
        return self._item(r)

    def update_item(self, bid: str, ord_: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE import_items SET {cols} WHERE batch_id = ? AND ord = ?",
                         (*fields.values(), bid, ord_))
            conn.execute("UPDATE import_batches SET updated_at = ? WHERE id = ?", (time.time(), bid))

    def cancel_batch(self, bid: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE import_batches SET status = 'cancelled', updated_at = ? WHERE id = ?",
                         (time.time(), bid))
            conn.execute(f"UPDATE import_items SET state = 'cancelled' WHERE batch_id = ? AND state NOT IN "
                         f"({','.join('?' * len(TERMINAL_ITEM))})", (bid, *TERMINAL_ITEM))

    def resolve_duplicates(self, bid: str) -> None:
        """Fill ``duplicate_of`` of the in-batch duplicates whose first copy now has a paper."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT ord, file_sha FROM import_items WHERE batch_id = ? AND state = 'duplicate'"
                                " AND duplicate_of IS NULL", (bid,)).fetchall()
            for r in rows:
                pid = self._paper_of_file(conn, r["file_sha"])
                if pid is not None:
                    conn.execute("UPDATE import_items SET duplicate_of = ? WHERE batch_id = ? AND ord = ?",
                                 (pid, bid, r["ord"]))

    @staticmethod
    def _paper_of_file(conn: sqlite3.Connection, sha: str) -> str | None:
        r = conn.execute("SELECT paper_id FROM source_files WHERE sha = ?", (sha,)).fetchone()
        if r is not None:
            return r["paper_id"]
        r = conn.execute("SELECT id FROM papers WHERE sha = ?", (sha,)).fetchone()
        return r["id"] if r is not None else None

    def paper_of_file(self, sha: str) -> str | None:
        with self.db.connect() as conn:
            return self._paper_of_file(conn, sha)

    # ================================================================== papers being imported

    def create_paper(self, pid: str, *, title: str, source: str, sha: str | None,
                     files: list[tuple[str, int, str, str, int]], items: list[int], bid: str) -> None:
        """A paper in ``importing`` with its source files ``(sha, ord, kind, name, bytes)``; the batch items ``items``
        now point at it. One transaction, so a restart sees either all of it or none."""
        now = time.time()
        with self.db.connect() as conn:
            conn.execute("INSERT INTO papers (id, title, source, sha, status, created_at, updated_at)"
                         " VALUES (?, ?, ?, ?, 'importing', ?, ?)", (pid, title, source, sha, now, now))
            for fsha, ord_, kind, name, nbytes in files:
                conn.execute("INSERT INTO source_files (sha, paper_id, ord, kind, name, bytes) VALUES (?, ?, ?, ?, ?, ?)",
                             (fsha, pid, ord_, kind, name, nbytes))
            for o in items:
                conn.execute("UPDATE import_items SET paper_id = ? WHERE batch_id = ? AND ord = ?", (pid, bid, o))

    def paper_row(self, pid: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
        return dict(r) if r is not None else None

    def set_paper(self, pid: str, **fields: Any) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE papers SET {cols} WHERE id = ?", (*fields.values(), pid))
            if fields.keys() & INDEXED_PAPER_FIELDS:  # the search index carries the paper's title, year, exam, subject
                ids = [r[0] for r in conn.execute("SELECT id FROM questions WHERE paper_id = ?", (pid,))]
                indexing.after_questions_changed(conn, ids)

    def source_files(self, pid: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM source_files WHERE paper_id = ? ORDER BY ord", (pid,)).fetchall()
        return [dict(r) for r in rows]

    def add_pages(self, pid: str, file_sha: str, pages: list[RasterPage], bid: str, ord_: int,
                  reason: str | None = None) -> None:
        """The rasterised pages of one file and the item's step moved on, in one transaction (a restart either redoes
        the whole file or none of it, so page numbers never shift)."""
        with self.db.connect() as conn:
            for p in pages:
                conn.execute(
                    "INSERT OR REPLACE INTO pages (paper_id, n, file_sha, file_page, w, h, status, reason)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, p.n, file_sha, p.file_page, p.w, p.h, "failed" if p.reason else "pending", p.reason))
            count = conn.execute("SELECT COUNT(*) FROM pages WHERE paper_id = ?", (pid,)).fetchone()[0]
            conn.execute("UPDATE papers SET page_count = ?, updated_at = ? WHERE id = ?", (count, time.time(), pid))
            done = sum(1 for p in pages if p.reason)
            conn.execute("UPDATE import_items SET step = 'layout', pages_total = ?, pages_done = ?, reason = ?"
                         " WHERE batch_id = ? AND ord = ?", (len(pages), done, reason, bid, ord_))

    def pages(self, pid: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM pages WHERE paper_id = ? ORDER BY n", (pid,)).fetchall()
        return [dict(r) for r in rows]

    def set_page(self, pid: str, n: int, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE pages SET {cols} WHERE paper_id = ? AND n = ?", (*fields.values(), pid, n))
            conn.execute("UPDATE papers SET updated_at = ? WHERE id = ?", (time.time(), pid))

    def save_split(self, plan: SplitPlan) -> None:
        """A split revision: the plan, the sections, the pages' split confidence and ``papers.split_rev``."""
        now = time.time()
        with self.db.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO split_revisions (paper_id, rev, author, plan_json, created_at)"
                         " VALUES (?, ?, ?, ?, ?)", (plan.paper_id, plan.rev, plan.author, plan.model_dump_json(), now))
            conn.execute("DELETE FROM sections WHERE paper_id = ?", (plan.paper_id,))
            for s in plan.sections:
                conn.execute("INSERT INTO sections (paper_id, ord, label, qtype, score_each) VALUES (?, ?, ?, ?, ?)",
                             (plan.paper_id, s.ord, s.label, s.qtype, s.score_each))
            for p in plan.pages:
                conn.execute("UPDATE pages SET confidence = ? WHERE paper_id = ? AND n = ?",
                             (p.confidence, plan.paper_id, p.n))
            conn.execute("UPDATE papers SET split_rev = ?, updated_at = ? WHERE id = ?",
                         (plan.rev, now, plan.paper_id))

    def split(self, pid: str) -> SplitPlan | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT plan_json FROM split_revisions WHERE paper_id = ? AND rev ="
                             " (SELECT split_rev FROM papers WHERE id = ?)", (pid, pid)).fetchone()
        return SplitPlan.model_validate_json(r["plan_json"]) if r is not None else None

    def question_ords(self, pid: str) -> set[int]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT ord FROM questions WHERE paper_id = ?", (pid,)).fetchall()
        return {r["ord"] for r in rows}

    def add_question(self, pid: str, ord_: int, q: SplitQuestion, material_id: str | None, split_rev: int,
                     *, lesson_id: str | None = None, prep: str = "none", fig_hash: str | None = None,
                     now: float | None = None) -> int:
        """One question of a split (or of the chat paper) with its parts, options and printed answer."""
        now = time.time() if now is None else now
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO questions (paper_id, ord, label, section_ord, qtype, score, text, qkey, has_figure,"
                " fig_hash, material_id, lesson_id, prep, answer_known, split_rev, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, ord_, q.label, q.section, q.qtype, q.score, q.text, qkey_of(q.text), int(bool(q.figures)), fig_hash,
                 material_id, lesson_id, prep, int(q.answer is not None), split_rev, now, now))
            qid = int(cur.lastrowid)
            for i, part in enumerate(q.parts):
                conn.execute("INSERT INTO question_parts (question_id, ord, label, c0, c1) VALUES (?, ?, ?, ?, ?)",
                             (qid, i, part.label, part.c0, part.c1))
            for opt in q.options:
                conn.execute("INSERT OR REPLACE INTO question_opts (question_id, label, text) VALUES (?, ?, ?)",
                             (qid, opt.label, opt.text))
            if q.answer is not None:
                conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, ?, ?)",
                             (qid, q.answer.text, q.answer.source))
            conn.execute("UPDATE papers SET updated_at = ? WHERE id = ?", (now, pid))
            indexing.after_questions_changed(conn, [qid])
        return qid

    def finish_paper(self, pid: str, *, failed_items: bool = False) -> str:
        """Decide the status of a paper whose import has ended (§3.1; ``PaperStatus``) and write it."""
        with self.db.connect() as conn:
            paper = conn.execute("SELECT source FROM papers WHERE id = ?", (pid,)).fetchone()
            pages = conn.execute("SELECT status, confidence FROM pages WHERE paper_id = ?", (pid,)).fetchall()
            nq = conn.execute("SELECT COUNT(*) FROM questions WHERE paper_id = ?", (pid,)).fetchone()[0]
            uncut = conn.execute("SELECT COUNT(*) FROM questions WHERE paper_id = ? AND material_id IS NULL",
                                 (pid,)).fetchone()[0]
        uploaded = paper is not None and paper["source"] == "upload"
        done = [p for p in pages if p["status"] == "done"]
        if nq == 0 and (not done if uploaded else True):
            status = "failed"
        elif any(p["status"] == "failed" for p in pages) or (uploaded and uncut) or failed_items:
            status = "partial"
        elif nq == 0 or any(p["confidence"] is not None and p["confidence"] < REVIEW_BELOW for p in done):
            status = "review"
        else:
            status = "ready"
        self.set_paper(pid, status=status)
        # The paper is no longer ``importing``: subject guessing from question text (meta) waits for this.
        with self.db.connect() as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM questions WHERE paper_id = ?", (pid,))]
            indexing.after_questions_changed(conn, ids)
        return status

    def delete_paper(self, pid: str) -> list[int] | None:
        """The paper and (cascade) everything of it; the ids its questions had (for the sessions' soft references).
        None when there is no such paper."""
        with self.db.connect() as conn:
            if conn.execute("SELECT 1 FROM papers WHERE id = ?", (pid,)).fetchone() is None:
                return None
            ids = [r["id"] for r in conn.execute("SELECT id FROM questions WHERE paper_id = ?", (pid,)).fetchall()]
            conn.execute("DELETE FROM papers WHERE id = ?", (pid,))
            indexing.after_questions_changed(conn, ids)
        return ids

    # ================================================================== prep badges

    def _sync_prep(self, conn: sqlite3.Connection, rows: Iterable[sqlite3.Row | dict]) -> dict[int, tuple[str, str | None]]:
        """Live badges of the questions in ``rows`` (``id``, ``lesson_id``, ``prep``, ``prep_reason``); writes the
        ones that changed back to the cached column."""
        out: dict[int, tuple[str, str | None]] = {}
        for r in rows:
            prep, reason = r["prep"], r["prep_reason"]
            if r["lesson_id"] and self.prep_of is not None:
                try:
                    prep, reason = self.prep_of(r["lesson_id"])
                except Exception:  # noqa: BLE001 - an unreadable lesson: keep the cached badge
                    pass
                if (prep, reason) != (r["prep"], r["prep_reason"]):
                    conn.execute("UPDATE questions SET prep = ?, prep_reason = ? WHERE id = ?", (prep, reason, r["id"]))
            out[r["id"]] = (prep, reason)
        return out

    def set_prep(self, lesson_id: str, prep: str, reason: str | None) -> list[tuple[int, str]]:
        """Badge of every question on ``lesson_id``; returns ``(question id, paper id)`` of those that changed."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id, paper_id FROM questions WHERE lesson_id = ? AND"
                                " (prep != ? OR COALESCE(prep_reason, '') != COALESCE(?, ''))",
                                (lesson_id, prep, reason)).fetchall()
            if rows:
                conn.execute("UPDATE questions SET prep = ?, prep_reason = ?, updated_at = ? WHERE lesson_id = ?",
                             (prep, reason, time.time(), lesson_id))
        return [(r["id"], r["paper_id"]) for r in rows]

    def running_lessons(self) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT DISTINCT lesson_id FROM questions WHERE lesson_id IS NOT NULL"
                                " AND prep IN ('running', 'queued')").fetchall()
        return [r["lesson_id"] for r in rows]

    def lesson_ids(self) -> set[str]:
        """Lessons some question points at: kept by the uploaded-lesson TTL (§4.2 清理)."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT DISTINCT lesson_id FROM questions WHERE lesson_id IS NOT NULL").fetchall()
        return {r["lesson_id"] for r in rows}

    def link(self, qid: int, lesson_id: str) -> QuestionState | None:
        prep, reason = self.prep_of(lesson_id) if self.prep_of is not None else ("none", None)
        with self.db.connect() as conn:
            row = conn.execute("SELECT paper_id, answer_check FROM questions WHERE id = ?", (qid,)).fetchone()
            if row is None:
                return None
            now = time.time()
            conn.execute("UPDATE questions SET lesson_id = ?, prep = ?, prep_reason = ?, updated_at = ? WHERE id = ?",
                         (lesson_id, prep, reason, now, qid))
            conn.execute("UPDATE papers SET updated_at = ? WHERE id = ?", (now, row["paper_id"]))
        return QuestionState(id=qid, prep=prep, lesson_id=lesson_id, reason=reason, answer_check=row["answer_check"])

    def question_state(self, qid: int) -> QuestionState | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT id, lesson_id, prep, prep_reason, answer_check FROM questions WHERE id = ?",
                             (qid,)).fetchone()
            if r is None:
                return None
            prep, reason = self._sync_prep(conn, [r])[qid]
        return QuestionState(id=qid, prep=prep, lesson_id=r["lesson_id"], reason=reason, answer_check=r["answer_check"])

    def answer_checks(self, qids: Iterable[int]) -> dict[int, str | None]:
        """``questions.answer_check`` of ``qids`` (v0.9c, §5.3): a ``question`` event is a snapshot, so every builder
        of a ``QuestionState`` carries the row's current value (missing ids are left out)."""
        ids = list(dict.fromkeys(qids))
        if not ids:
            return {}
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT id, answer_check FROM questions WHERE id IN ({','.join('?' * len(ids))})",
                                ids).fetchall()
        return {r["id"]: r["answer_check"] for r in rows}

    # ================================================================== papers: views

    def _counts(self, conn: sqlite3.Connection, pids: list[str]) -> dict[str, PrepCounts]:
        if not pids:
            return {}
        marks = ",".join("?" * len(pids))
        linked = conn.execute(f"SELECT id, lesson_id, prep, prep_reason FROM questions WHERE paper_id IN ({marks})"
                              " AND lesson_id IS NOT NULL", pids).fetchall()
        self._sync_prep(conn, linked)
        out = {pid: PrepCounts() for pid in pids}
        for r in conn.execute(f"SELECT paper_id, prep, COUNT(*) AS n FROM questions WHERE paper_id IN ({marks})"
                              " GROUP BY paper_id, prep", pids).fetchall():
            c = out[r["paper_id"]]
            key = "queued" if r["prep"] in ("queued", "paused") else r["prep"]
            if key in PrepCounts.model_fields:
                setattr(c, key, getattr(c, key) + r["n"])
        return out

    def _summaries(self, conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[PaperSummary]:
        pids = [r["id"] for r in rows]
        counts = self._counts(conn, pids)
        stats: dict[str, dict[str, int]] = {pid: {"done": 0, "review": 0, "q": 0} for pid in pids}
        if pids:
            marks = ",".join("?" * len(pids))
            for r in conn.execute(
                    f"SELECT paper_id, SUM(status != 'pending') AS done,"
                    f" SUM(status = 'done' AND confidence IS NOT NULL AND confidence < ?) AS review"
                    f" FROM pages WHERE paper_id IN ({marks}) GROUP BY paper_id", (REVIEW_BELOW, *pids)).fetchall():
                stats[r["paper_id"]].update(done=r["done"] or 0, review=r["review"] or 0)
            for r in conn.execute(f"SELECT paper_id, COUNT(*) AS n FROM questions WHERE paper_id IN ({marks})"
                                  " GROUP BY paper_id", pids).fetchall():
                stats[r["paper_id"]]["q"] = r["n"]
        out = []
        for r in rows:
            s = stats[r["id"]]
            out.append(PaperSummary(
                id=r["id"], title=r["title"] or UNTITLED, title_set=bool(r["title_set"]), source=r["source"],
                meta=PaperMeta(subject=r["subject"], year=r["year"], region=r["region"], exam=r["exam"],
                               grade=r["grade"]),
                status=r["status"], page_count=r["page_count"], pages_done=s["done"], review_pages=s["review"],
                question_count=s["q"], counts=counts[r["id"]], split_rev=r["split_rev"], created_at=r["created_at"],
                updated_at=r["updated_at"]))
        return out

    def paper_summary(self, pid: str) -> PaperSummary | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
            return self._summaries(conn, [r])[0] if r is not None else None

    def list_papers(self, *, cursor: str | None = None, limit: int | None = None, subject: str | None = None,
                    year: int | None = None, exam: str | None = None, status: str | None = None,
                    source: str | None = None) -> PaperList:
        """Newest first by ``updated_at``; keyset cursor ``(updated_at, id)``."""
        n = clamp_limit(limit)
        where, params = [], []
        for col, val in (("subject", subject), ("year", year), ("exam", exam), ("status", status), ("source", source)):
            if val is not None:
                where.append(f"{col} = ?")
                params.append(val)
        after = decode_cursor(cursor, 2)
        if after is not None:
            where.append("(updated_at < ? OR (updated_at = ? AND id > ?))")
            params += [after[0], after[0], after[1]]
        sql = "SELECT * FROM papers" + (" WHERE " + " AND ".join(where) if where else "") + \
              " ORDER BY updated_at DESC, id LIMIT ?"
        with self.db.connect() as conn:
            rows = conn.execute(sql, (*params, n + 1)).fetchall()
            items = self._summaries(conn, rows[:n])
        nxt = encode_cursor([rows[n - 1]["updated_at"], rows[n - 1]["id"]]) if len(rows) > n else None
        return PaperList(items=items, next_cursor=nxt)

    def paper_detail(self, pid: str) -> PaperDetail | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
            if r is None:
                return None
            summary = self._summaries(conn, [r])[0]
            sections = [SectionInfo(ord=s["ord"], label=s["label"], qtype=s["qtype"], score_each=s["score_each"])
                        for s in conn.execute("SELECT * FROM sections WHERE paper_id = ? ORDER BY ord", (pid,))]
            pages = [PageInfo(n=p["n"], w=p["w"], h=p["h"], status=p["status"], reason=p["reason"],
                              text_source=p["text_source"], confidence=p["confidence"])
                     for p in conn.execute("SELECT * FROM pages WHERE paper_id = ? ORDER BY n", (pid,))]
            qrows = conn.execute("SELECT * FROM questions WHERE paper_id = ? ORDER BY ord", (pid,)).fetchall()
            questions = self._question_summaries(conn, qrows)
        return PaperDetail(paper=summary, sections=sections, pages=pages, questions=questions)

    def patch_paper(self, pid: str, patch: PaperPatch) -> PaperSummary | None:
        fields: dict[str, Any] = {}
        for name in patch.model_fields_set:
            value = getattr(patch, name)
            if name == "title":
                if value is None:
                    raise ValueError("title cannot be cleared")
                fields["title"], fields["title_set"] = value.strip() or UNTITLED, 1
            else:
                fields[name] = value
        if self.paper_row(pid) is None:
            return None
        if fields:
            self.set_paper(pid, **fields)
        return self.paper_summary(pid)

    # ================================================================== questions: views

    def _question_summaries(self, conn: sqlite3.Connection, rows: list[sqlite3.Row],
                            *, paper_names: bool = False) -> list[QuestionSummary]:
        if not rows:
            return []
        badges = self._sync_prep(conn, rows)
        ids = [r["id"] for r in rows]
        marks = ",".join("?" * len(ids))
        options: dict[int, list[QuestionOption]] = {}
        for o in conn.execute(f"SELECT * FROM question_opts WHERE question_id IN ({marks}) ORDER BY question_id, label",
                              ids):
            options.setdefault(o["question_id"], []).append(QuestionOption(label=o["label"], text=o["text"]))
        similar = {r[0]: r[1] for r in conn.execute(
            f"SELECT question_id, COUNT(*) FROM similar WHERE kind = 'near' AND question_id IN ({marks}) "
            "GROUP BY question_id", ids)}
        topics: dict[int, list[TopicTag]] = {}
        for r in conn.execute(
                f"SELECT t.question_id, t.topic_id, t.source FROM tags t WHERE t.question_id IN ({marks}) AND t.weight > 0 "
                "AND NOT EXISTS (SELECT 1 FROM tags u WHERE u.question_id = t.question_id AND u.topic_id = t.topic_id "
                "AND u.source = 'user' AND u.weight = 0) ORDER BY t.question_id, t.weight DESC, t.topic_id", ids):
            lst = topics.setdefault(r[0], [])
            if all(x.id != r[1] for x in lst):
                lst.append(TopicTag(id=r[1], name=search.topic_name(r[1]), source=r[2]))
        gen = _generated_extra(conn, ids)  # v1.4 (V14-ARCH §4.5): 「生成」 badge and 「答案已核对」, never the key
        titles: dict[str, str] = {}
        if paper_names:
            pids = list({r["paper_id"] for r in rows})
            titles = {r[0]: r[1] for r in conn.execute(
                f"SELECT id, title FROM papers WHERE id IN ({','.join('?' * len(pids))})", pids)}
        out = []
        for r in rows:
            set_ = r["difficulty_set"]
            est = r["difficulty_est"]
            out.append(self._summary(
                r, badges[r["id"]], options.get(r["id"], []), similar=similar.get(r["id"], 0),
                topics=topics.get(r["id"], []), difficulty=set_ if set_ is not None else est,
                difficulty_set=set_ is not None, **gen.get(r["id"], {}),
                **({"paper_name": titles.get(r["paper_id"]) or UNTITLED} if paper_names else {})))
        return out

    def _summary(self, r: sqlite3.Row, badge: tuple[str, str | None], options: list[QuestionOption],
                 cls: type[QuestionSummary] = QuestionSummary, **extra: Any) -> Any:
        return cls(id=r["id"], paper_id=r["paper_id"], ord=r["ord"], label=r["label"], section_ord=r["section_ord"],
                   qtype=r["qtype"], score=r["score"],
                   excerpt=excerpt(r["text"] or "", EXCERPT_CHARS, has_options=bool(options)), options=options,
                   has_figure=bool(r["has_figure"]), answer_known=bool(r["answer_known"]),
                   material_id=r["material_id"], thumb=_thumb(r["material_id"], self.golden_dir),
                   lesson_id=r["lesson_id"], prep=badge[0], prep_reason=badge[1],
                   answer_check=r["answer_check"] if "answer_check" in r.keys() else None, **extra)

    def list_questions(self, *, paper: str | None = None, prep: str | None = None, cursor: str | None = None,
                       limit: int | None = None, **filters: Any) -> QuestionPage:
        """Paper order (``paper_id``, ``ord``), keyset cursor on it; ``total`` counts every match. The v0.9a call;
        ``search_questions`` takes the whole ``QuestionQuery``."""
        return self.search_questions(QuestionQuery(paper=paper, prep=prep, cursor=cursor, sort="paper",
                                                   limit=clamp_limit(limit), **filters))

    def search_questions(self, q: QuestionQuery) -> QuestionPage:
        """``GET /questions`` (§4.5, §9.1): the filters, the full-text ``find`` and the paging of ``QuestionQuery``.
        Raises ``ValueError`` on a bad cursor."""
        with self.db.connect() as conn:
            if q.prep is not None:  # the filter reads the cached column: bring every linked one up to date first
                self._sync_prep(conn, conn.execute(
                    "SELECT id, lesson_id, prep, prep_reason FROM questions WHERE lesson_id IS NOT NULL"
                    + (" AND paper_id = ?" if q.paper else ""), (q.paper,) if q.paper else ()).fetchall())
            found = search.run(conn, q)
            rows = []
            if found.ids:
                got = {r["id"]: r for r in conn.execute(
                    f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(found.ids))})", found.ids)}
                rows = [got[i] for i in found.ids if i in got]
            items = self._question_summaries(conn, rows, paper_names=q.paper is None)
            if found.pieces:
                for r, item in zip(rows, items):
                    item.excerpt, item.hl = search.excerpt_and_hl(r["text"] or "", found.pieces,
                                                                  has_options=bool(item.options))
        return QuestionPage(items=items, next_cursor=found.next_cursor, total=found.total, mode=found.mode,
                            capped=found.capped, pieces=[p.text for p in found.pieces] if found.pieces else None)

    def question_row(self, qid: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT q.*, p.title AS paper_title FROM questions q JOIN papers p ON p.id = q.paper_id"
                             " WHERE q.id = ?", (qid,)).fetchone()
        return dict(r) if r is not None else None

    def question_detail(self, qid: int, *, answer: bool = False, session_id: str | None = None) -> QuestionDetail | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT q.*, p.title AS paper_title FROM questions q JOIN papers p ON p.id = q.paper_id"
                             " WHERE q.id = ?", (qid,)).fetchone()
            if r is None:
                return None
            summary = self._question_summaries(conn, [r])[0]
            parts = [QuestionPart(label=p["label"], c0=p["c0"], c1=p["c1"]) for p in
                     conn.execute("SELECT * FROM question_parts WHERE question_id = ? ORDER BY ord", (qid,))]
            ans = None
            if answer:
                a = conn.execute("SELECT text, source FROM answers WHERE question_id = ?", (qid,)).fetchone()
                ans = QuestionAnswer(text=a["text"], source=a["source"]) if a is not None else None
        return QuestionDetail(**summary.model_dump(), paper_title=r["paper_title"] or UNTITLED, text=r["text"] or "",
                              parts=parts, session_id=session_id, answer=ans)

    def set_question_text(self, qid: int, text: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE questions SET text = ?, qkey = ?, updated_at = ? WHERE id = ?",
                         (text, qkey_of(text), time.time(), qid))
            indexing.after_questions_changed(conn, [qid])

    def question_ids(self) -> set[int]:
        with self.db.connect() as conn:
            return {r["id"] for r in conn.execute("SELECT id FROM questions").fetchall()}

    # ================================================================== the chat paper 「零散题目」

    def chat_question(self, text: str | None, material_id: str | None, lesson_id: str | None,
                      now: float | None = None) -> int:
        """A problem sent in chat, as the next question of 「零散题目」 (made on first use)."""
        now = time.time() if now is None else now
        with self.db.connect() as conn:
            if conn.execute("SELECT 1 FROM papers WHERE id = ?", (CHAT_PAPER_ID,)).fetchone() is None:
                conn.execute("INSERT INTO papers (id, title, source, sha, status, created_at, updated_at)"
                             " VALUES (?, ?, 'chat', NULL, 'ready', ?, ?)", (CHAT_PAPER_ID, CHAT_PAPER_TITLE, now, now))
            nxt = conn.execute("SELECT COALESCE(MAX(ord) + 1, 0) FROM questions WHERE paper_id = ?",
                               (CHAT_PAPER_ID,)).fetchone()[0]
        text = (text or "").strip()
        q = SplitQuestion(key=f"q{nxt + 1}", label=str(nxt + 1), qtype="other", text=text, regions=[], confidence=1.0)
        prep, reason = ("none", None)
        if lesson_id and self.prep_of is not None:
            try:
                prep, reason = self.prep_of(lesson_id)
            except Exception:  # noqa: BLE001
                prep, reason = "none", None
        qid = self.add_question(CHAT_PAPER_ID, nxt, q, material_id, 0, lesson_id=lesson_id, prep=prep, now=now)
        if reason:
            with self.db.connect() as conn:
                conn.execute("UPDATE questions SET prep_reason = ? WHERE id = ?", (reason, qid))
        return qid

    def chat_questions_without_text(self) -> list[tuple[int, str]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id, material_id FROM questions WHERE paper_id = ? AND text = ''"
                                " AND material_id IS NOT NULL", (CHAT_PAPER_ID,)).fetchall()
        return [(r["id"], r["material_id"]) for r in rows]
