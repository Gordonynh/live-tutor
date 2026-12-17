"""Chat sessions and their messages in SQLite (``data/sessions.db``): the sidebar and the threads of the web app.

Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
Sources: ``deeptutor/services/session/sqlite_store.py`` (the sessions / messages tables, ``ON DELETE CASCADE``,
the connection wrapper that commits and always closes, ``preferences_json`` merged on update, literal
``INSTR(LOWER(..))`` search over titles and message text) and ``deeptutor/services/session/organization.py``
(pinning lives in the preferences). Changes: only sessions and messages are kept (no turns, events, notebook,
workspaces, soft delete or edit branches); a session points at one lesson; synchronous calls behind a thread lock;
lazy start; a one-time import of the lessons prepared before sessions existed.

v0.9 (docs/V09-ARCH.md §4.2, WP9-B): ``sessions.question_id`` is a soft reference to the question library
(``data/library.db``): the question a session was opened for, or the 「零散题目」 question a chat problem became.
``on_create`` (set by the app) is called for every new chat session that has a problem and no question yet, and
returns the library question id to record.

What is stored (the users are minors, so only what the feature needs): the problem text or the uploaded material's
id, the lesson id, the questions (typed, or the recognised text of spoken ones) and the tutor's answers to them, titles
and timestamps; v1.1: the static board of a live answer that drew figures (derived from the lesson, no words of the
student). Never audio. Nothing here logs message, problem or board content. Deleting a session deletes its messages.

v1.3 (docs/V13-ARCH.md §4.3, §4.5; WP13-0): sessions driven by the agent loop. ``sessions.mode`` (chat / mastery;
NULL = a lesson session as before) and ``sessions.path_id`` (the mastery path); ``messages.extra_json`` (display data
of an agent message, ``contracts.MessageExtra``: cards, tool rows, vet marks; returned as ``extra``) and
``messages.secret_json`` (expected answers of quiz / check cards: server only, never returned, never searched); the
table ``agent_turns`` (one row per turn: status, the loop's private model history ``model_turn_json`` replayed into
the next turn, the rolling ``summary``, ``usage_json`` with token counts and prompt digests; deleted with its session).
Reads and writes of the turns are ``tutor.agentic.session_store`` (WP13-5) through ``connection()``.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable

from .search import bounded_excerpt, normalize_query

log = logging.getLogger("tutor.sessions")

TITLE_CHARS = 20  # a title made from the problem text: its first characters
PICTURE_TITLE = "图片题目"  # ... or this when the problem is a photo / PDF
MAX_TITLE = 100
IMPORT_KEY = "imported_lessons"  # meta flag: the lessons prepared before sessions existed have been imported once
# v1.0 (docs/V10-ARCH.md §3.3, WP10-A): the raw ``X-Learner`` header of the request being served (set by the app's
# middleware), so a session made by another route (the library's /open) is recorded under the page's learner too
REQUEST_LEARNER: ContextVar[str | None] = ContextVar("request_learner", default=None)


def _json_loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def title_from_text(text: str | None) -> str:
    """The first ``TITLE_CHARS`` characters of the problem (whitespace folded), else 「图片题目」."""
    flat = " ".join((text or "").split())
    if not flat:
        return PICTURE_TITLE
    return flat if len(flat) <= TITLE_CHARS else flat[:TITLE_CHARS] + "…"


class SessionStore:
    """``db_path``: the SQLite file (created on first use, mode 600). ``lessons_dir``: where the prepared lessons
    are; the ready user lessons in it (generated ids ``l…``) become sessions the first time the database is made."""

    def __init__(self, db_path: Path, lessons_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.lessons_dir = Path(lessons_dir) if lessons_dir is not None else None
        self._lock = threading.RLock()
        self._ready = False
        # v0.9: (session id, lesson id, problem text, material id) -> library question id, for new chat problems
        self.on_create: Callable[[str, str | None, str | None, str | None], int | None] | None = None
        # v1.0: the learner id of a new session given none (set by the app: ``REQUEST_LEARNER`` resolved); None = NULL
        self.learner_of: Callable[[], str | None] | None = None

    # ------------------------------------------------------------------ plumbing

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # sqlite3's own context manager commits / rolls back but does not close: wrap it so every call closes
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if not self._ready:
                self._initialize()
            with self._connect() as conn:
                yield conn

    def _initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    title_set INTEGER NOT NULL DEFAULT 0,
                    lesson_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    preferences_json TEXT DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    material_id TEXT,
                    lesson_id TEXT,
                    spoken INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session_created ON messages(session_id, created_at, id);
                CREATE INDEX IF NOT EXISTS idx_sessions_updated_at ON sessions(updated_at DESC);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                """
            )
            # databases made before spoken questions were kept
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
            if "spoken" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN spoken INTEGER NOT NULL DEFAULT 0")
            # v0.9: the library question of a session (soft reference into library.db)
            scols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "question_id" not in scols:
                conn.execute("ALTER TABLE sessions ADD COLUMN question_id INTEGER")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_question ON sessions(question_id)")
            # v1.0 (docs/V10-ARCH.md §7.1, WP10-A): the learner of a session (learner.db id); NULL = the default learner
            if "learner_id" not in scols:
                conn.execute("ALTER TABLE sessions ADD COLUMN learner_id TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_learner ON sessions(learner_id, updated_at)")
            # v1.1 (docs/V11-ARCH.md §7, WP11-7): the static board of a live answer that drew figures (AnswerBoard
            # JSON, checked and size-limited by the api); NULL = none. Never searched, never logged
            if "board_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN board_json TEXT")
            # v1.3 (docs/V13-ARCH.md §4.5, WP13-0): agent sessions, agent messages and the turns' private history.
            # extra_json is display data (MessageExtra); secret_json holds expected answers and is never returned
            if "extra_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN extra_json TEXT")
            if "secret_json" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN secret_json TEXT")
            if "mode" not in scols:
                conn.execute("ALTER TABLE sessions ADD COLUMN mode TEXT")
            if "path_id" not in scols:
                conn.execute("ALTER TABLE sessions ADD COLUMN path_id TEXT")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_turns (
                    turn_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    user_message_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'running',
                    model_turn_json TEXT,
                    summary TEXT,
                    usage_json TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_turns_session ON agent_turns(session_id, created_at);
                """
            )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        self._ready = True
        with self._connect() as conn:
            done = conn.execute("SELECT value FROM meta WHERE key = ?", (IMPORT_KEY,)).fetchone()
            if done is None:
                count = self._import_lessons(conn)
                conn.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (IMPORT_KEY, str(int(time.time()))))
                if count:
                    log.info("imported %d prepared lesson(s) as sessions", count)

    def _import_lessons(self, conn: sqlite3.Connection) -> int:
        """The ready user lessons (generated ids, a ``lesson.json``) as sessions, oldest first. Samples (p01 …),
        backups (``l….bak``) and failed or unfinished preparations are left out."""
        from ..prep.store import GENERATED_ID

        if self.lessons_dir is None or not self.lessons_dir.is_dir():
            return 0
        found: list[tuple[float, str, str, str, str | None]] = []
        for path in self.lessons_dir.glob("*/lesson.json"):
            lesson_id = path.parent.name
            if not GENERATED_ID.fullmatch(lesson_id):
                continue
            try:
                lesson = json.loads(path.read_text(encoding="utf-8"))
                stamp = path.stat().st_mtime
            except (OSError, ValueError):
                continue
            material = None
            try:
                material = json.loads((path.parent / "material.json").read_text(encoding="utf-8")).get("material")
            except (OSError, ValueError, AttributeError):
                mats = lesson.get("materials") if isinstance(lesson, dict) else None
                material = next(iter(mats.values()), None) if isinstance(mats, dict) and mats else None
            text, material_id = "", None
            if isinstance(material, dict):
                if material.get("kind") == "text":
                    text = str(material.get("text") or "")
                else:
                    material_id = str(material.get("id") or "") or None
            title = str(lesson.get("title") or "").strip() if isinstance(lesson, dict) else ""
            found.append((stamp, lesson_id, title or title_from_text(text), text, material_id))
        for stamp, lesson_id, title, text, material_id in sorted(found):
            self._insert(conn, lesson_id, text, material_id, title[:MAX_TITLE], now=stamp)
        return len(found)

    def _insert(self, conn: sqlite3.Connection, lesson_id: str | None, text: str | None, material_id: str | None,
                title: str, now: float | None = None, question_id: int | None = None, title_set: bool = False,
                learner_id: str | None = None, mode: str | None = None, path_id: str | None = None) -> str:
        """A session with its problem and (when there is a lesson) its lesson card. ``title_set``: the title is kept
        over the lesson's (as after a rename). v1.3: an agent session (``mode``) has a problem message only when it
        was given a problem."""
        now = time.time() if now is None else now
        sid = "s" + uuid.uuid4().hex[:12]
        conn.execute(
            "INSERT INTO sessions (id, title, title_set, lesson_id, created_at, updated_at, preferences_json,"
            " question_id, learner_id, mode, path_id) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)",
            (sid, title, int(title_set), lesson_id, now, now, question_id, learner_id, mode, path_id),
        )
        if mode is None or text or material_id:
            conn.execute(
                "INSERT INTO messages (session_id, role, kind, content, material_id, lesson_id, created_at)"
                " VALUES (?, 'user', 'problem', ?, ?, NULL, ?)",
                (sid, text or "", material_id, now),
            )
        if lesson_id is not None:
            conn.execute(
                "INSERT INTO messages (session_id, role, kind, content, material_id, lesson_id, created_at)"
                " VALUES (?, 'tutor', 'lesson', '', NULL, ?, ?)",
                (sid, lesson_id, now),
            )
        return sid

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        prefs = _json_loads(row["preferences_json"], {})
        return {
            "id": row["id"],
            "title": row["title"],
            "title_set": bool(row["title_set"]),
            "lesson_id": row["lesson_id"],
            "pinned": bool(prefs.get("pinned")) if isinstance(prefs, dict) else False,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "question_id": row["question_id"] if "question_id" in row.keys() else None,
            "learner_id": row["learner_id"] if "learner_id" in row.keys() else None,
            "mode": row["mode"] if "mode" in row.keys() else None,
            "path_id": row["path_id"] if "path_id" in row.keys() else None,
        }

    @staticmethod
    def _message(row: sqlite3.Row) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": row["id"],
            "role": row["role"],
            "kind": row["kind"],
            "text": row["content"],
            "material_id": row["material_id"],
            "lesson_id": row["lesson_id"],
            "spoken": bool(row["spoken"]),
            "created_at": row["created_at"],
        }
        # v1.1: only a message that has a board carries the key (the others read exactly as before)
        board = _json_loads(row["board_json"], None) if "board_json" in row.keys() else None
        if isinstance(board, dict):
            out["board"] = board
        # v1.3: likewise ``extra``; ``secret_json`` is never read here (no route may return it)
        extra = _json_loads(row["extra_json"], None) if "extra_json" in row.keys() else None
        if isinstance(extra, dict):
            out["extra"] = extra
        return out

    @staticmethod
    def _order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Pinned first, then the most recently used (DeepTutor's session-organization order)."""
        return sorted(rows, key=lambda r: (not r["pinned"], -r["updated_at"], r["id"]))

    # ------------------------------------------------------------------ sessions

    def create(self, lesson_id: str | None, text: str | None = None, material_id: str | None = None,
               title: str | None = None, question_id: int | None = None,
               learner_id: str | None = None, mode: str | None = None, path_id: str | None = None) -> dict[str, Any]:
        """A new session with its problem and its lesson card. v0.9: ``question_id`` (a session opened from the
        library); without one, a session with a problem is given to ``on_create`` (the chat paper 「零散题目」).
        A failing hook never fails the session. A library session's title (「卷名 · 第 n 题」) is kept over the
        lesson's title once it is ready. v1.0: ``learner_id`` (None: ``learner_of()``, else the default learner).
        v1.3: ``mode`` / ``path_id`` of an agent session (never given to ``on_create``: its text is no problem)."""
        name = (title or "").strip()[:MAX_TITLE] or title_from_text(text)
        keep = question_id is not None and bool((title or "").strip())
        if learner_id is None and self.learner_of is not None:
            try:
                learner_id = self.learner_of()
            except Exception as e:  # noqa: BLE001 - the session goes to the default learner
                log.warning("session learner not resolved (%s)", type(e).__name__)
        with self._db() as conn:
            sid = self._insert(conn, lesson_id, text, material_id, name, question_id=question_id, title_set=keep,
                               learner_id=learner_id, mode=mode, path_id=path_id)
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        hook = self.on_create
        if mode is None and question_id is None and hook is not None and ((text and text.strip()) or material_id):
            try:
                qid = hook(sid, lesson_id, text, material_id)
            except Exception:  # noqa: BLE001 - the library is an extra; the chat session stands without it
                log.exception("library hook failed for session %s", sid)
                qid = None
            if qid is not None:
                self.set_question(sid, qid)
                row = self._get_row(sid) or row
        return self._row(row)

    def _get_row(self, session_id: str) -> sqlite3.Row | None:
        with self._db() as conn:
            return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._row(row) if row is not None else None

    def list(self, query: str | None = None, limit: int = 200, *, learner: str | None = None,
             default: bool = False) -> list[dict[str, Any]]:
        """Every session (pinned first, then by last use), or those whose title or thread text contains ``query``
        literally (case-insensitive); a match in the thread gives ``match``, a short excerpt around it. v1.0:
        ``learner`` keeps that learner's sessions only; ``default``: it is the default learner, who also owns the
        sessions without one."""
        q = normalize_query(query)
        who, wargs = "1 = 1", ()
        if learner is not None:
            who = "(s.learner_id = ? OR s.learner_id IS NULL)" if default else "s.learner_id = ?"
            wargs = (learner,)
        with self._db() as conn:
            if not q:
                rows = conn.execute(f"SELECT * FROM sessions s WHERE {who} ORDER BY updated_at DESC LIMIT ?",
                                    (*wargs, limit)).fetchall()
                return self._order([self._row(r) for r in rows])
            rows = conn.execute(
                f"""
                SELECT s.* FROM sessions s
                WHERE {who} AND (INSTR(LOWER(COALESCE(s.title, '')), LOWER(?)) > 0
                   OR EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id
                              AND INSTR(LOWER(COALESCE(m.content, '')), LOWER(?)) > 0))
                ORDER BY s.updated_at DESC LIMIT ?
                """,
                (*wargs, q, q, limit),
            ).fetchall()
            out = []
            for r in rows:
                item = self._row(r)
                if q.lower() not in (item["title"] or "").lower():
                    hit = conn.execute(
                        "SELECT content FROM messages WHERE session_id = ? AND INSTR(LOWER(content), LOWER(?)) > 0"
                        " ORDER BY created_at DESC, id DESC LIMIT 1",
                        (item["id"], q),
                    ).fetchone()
                    if hit is not None:
                        item["match"] = bounded_excerpt(hit["content"], q)
                out.append(item)
        return self._order(out)

    def patch(self, session_id: str, title: str | None = None, pinned: bool | None = None) -> dict[str, Any] | None:
        """Rename (the title is then kept over the lesson's) and / or pin. Pinning does not count as use."""
        with self._db() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                return None
            if title is not None and title.strip():
                conn.execute("UPDATE sessions SET title = ?, title_set = 1, updated_at = ? WHERE id = ?",
                             (title.strip()[:MAX_TITLE], time.time(), session_id))
            if pinned is not None:
                prefs = _json_loads(row["preferences_json"], {})
                prefs = {**(prefs if isinstance(prefs, dict) else {}), "pinned": bool(pinned)}
                conn.execute("UPDATE sessions SET preferences_json = ? WHERE id = ?",
                             (json.dumps(prefs, ensure_ascii=False), session_id))
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._row(row)

    def auto_title(self, session_id: str, title: str) -> None:
        """The lesson's title, unless the user renamed the session; not counted as use."""
        title = (title or "").strip()[:MAX_TITLE]
        if not title:
            return
        with self._db() as conn:
            conn.execute("UPDATE sessions SET title = ? WHERE id = ? AND title_set = 0 AND title != ?",
                         (title, session_id, title))

    def delete(self, session_id: str) -> bool:
        """The session and (cascade) every message of it."""
        with self._db() as conn:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cur.rowcount > 0

    def reassign_learner(self, learner_id: str, to: str | None = None, *, delete: bool = False) -> int:
        """v1.0: a learner was deleted: its sessions go to ``to`` (None = the default learner), or are deleted with
        their messages. Returns the number of sessions."""
        with self._db() as conn:
            if delete:
                ids = [r["id"] for r in conn.execute("SELECT id FROM sessions WHERE learner_id = ?", (learner_id,))]
                for sid in ids:
                    conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
                cur = conn.execute("DELETE FROM sessions WHERE learner_id = ?", (learner_id,))
            else:
                cur = conn.execute("UPDATE sessions SET learner_id = ? WHERE learner_id = ?", (to, learner_id))
        return cur.rowcount

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """v1.3: the database (initialised, under the store's lock, committed on exit) for the agent turn store
        (``agent_turns``, ``messages.extra_json`` / ``secret_json``)."""
        with self._db() as conn:
            yield conn

    def open(self) -> None:
        """Creates the database and runs the one-time import now (at startup), not on first use: the lessons found then
        are the ones made before sessions existed, not ones that appear later."""
        with self._db():
            pass

    # ------------------------------------------------------------------ v0.9: library questions

    def set_question(self, session_id: str, question_id: int | None) -> None:
        with self._db() as conn:
            conn.execute("UPDATE sessions SET question_id = ? WHERE id = ?", (question_id, session_id))

    def by_question(self, question_id: int) -> dict[str, Any] | None:
        """The most recent session opened for (or made from) this library question."""
        with self._db() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE question_id = ? ORDER BY created_at DESC, id LIMIT 1",
                               (question_id,)).fetchone()
        return self._row(row) if row is not None else None

    def clear_questions(self, question_ids: list[int]) -> int:
        """Drop the soft references to deleted questions; the sessions stay."""
        if not question_ids:
            return 0
        with self._db() as conn:
            cur = conn.execute(f"UPDATE sessions SET question_id = NULL WHERE question_id IN "
                               f"({','.join('?' * len(question_ids))})", question_ids)
        return cur.rowcount

    def set_lesson(self, session_id: str, lesson_id: str) -> None:
        """Point a session (and its lesson card, added if it had none) at another lesson. Not counted as use."""
        with self._db() as conn:
            if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                return
            conn.execute("UPDATE sessions SET lesson_id = ? WHERE id = ?", (lesson_id, session_id))
            card = conn.execute("SELECT id FROM messages WHERE session_id = ? AND kind = 'lesson'"
                                " ORDER BY created_at, id LIMIT 1", (session_id,)).fetchone()
            if card is not None:
                conn.execute("UPDATE messages SET lesson_id = ? WHERE id = ?", (lesson_id, card["id"]))
            else:
                first = conn.execute("SELECT created_at FROM messages WHERE session_id = ? ORDER BY created_at, id"
                                     " LIMIT 1", (session_id,)).fetchone()
                conn.execute("INSERT INTO messages (session_id, role, kind, content, material_id, lesson_id,"
                             " created_at) VALUES (?, 'tutor', 'lesson', '', NULL, ?, ?)",
                             (session_id, lesson_id, first["created_at"] if first is not None else time.time()))

    def problems(self) -> list[dict[str, Any]]:
        """Every session with its problem (oldest first): ``id``, ``lesson_id``, ``question_id``, ``text``,
        ``material_id``, ``created_at``. For the library's one-time import of the chat problems."""
        with self._db() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.lesson_id, s.question_id, s.created_at,
                       (SELECT m.content FROM messages m WHERE m.session_id = s.id AND m.kind = 'problem'
                        ORDER BY m.created_at, m.id LIMIT 1) AS text,
                       (SELECT m.material_id FROM messages m WHERE m.session_id = s.id AND m.kind = 'problem'
                        ORDER BY m.created_at, m.id LIMIT 1) AS material_id
                FROM sessions s ORDER BY s.created_at, s.id
                """).fetchall()
        return [dict(r) for r in rows]

    def lesson_ids(self) -> set[str]:
        """Lessons some session points at (kept by the uploaded-lesson TTL)."""
        with self._db() as conn:
            rows = conn.execute("SELECT DISTINCT lesson_id FROM sessions WHERE lesson_id IS NOT NULL").fetchall()
        return {r["lesson_id"] for r in rows}

    # ------------------------------------------------------------------ messages

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        with self._db() as conn:
            rows = conn.execute("SELECT * FROM messages WHERE session_id = ? ORDER BY created_at, id",
                                (session_id,)).fetchall()
        return [self._message(r) for r in rows]

    def add_message(self, session_id: str, role: str, kind: str, text: str, spoken: bool = False,
                    board_json: str | None = None, *, extra_json: str | None = None, secret_json: str | None = None,
                    lesson_id: str | None = None) -> dict[str, Any] | None:
        """Appends a question (typed, or ``spoken``: its recognised text) or an answer; None when there is no such
        session. Counts as use. v1.1: ``board_json``, an answer's static board (already checked by the caller).
        v1.3: an agent message's ``extra_json`` (MessageExtra), ``secret_json`` (server only) and ``lesson_id`` (a
        lesson card started from the thread)."""
        now = time.time()
        with self._db() as conn:
            if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                return None
            cur = conn.execute(
                "INSERT INTO messages (session_id, role, kind, content, material_id, lesson_id, spoken, created_at,"
                " board_json, extra_json, secret_json) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                (session_id, role, kind, text, lesson_id, int(spoken), now, board_json, extra_json, secret_json),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._message(row)
