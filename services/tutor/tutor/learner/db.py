"""The learner record's SQLite file ``data/learner.db`` and its numbered migrations (docs/V10-ARCH.md §0.4, §7.1).

Same rules as ``tutor.library.db``, whose helpers it reuses: migrations are ``migrations/NNNN_<name>.sql`` numbered
from 0001 without gaps; ``migrate`` runs the ones newer than ``PRAGMA user_version``, each in its own
``BEGIN IMMEDIATE`` transaction ending with the new ``user_version``; an existing file (version ≥ 1) is first copied
with ``VACUUM INTO 'learner.db.bak-v<old>'`` (two newest kept); a file newer than the code is refused. The file is
mode 600 and in WAL mode; connections have ``foreign_keys = ON`` and ``busy_timeout``.

After migrating, the default learner 「我」 is made if there is none (``meta('default_learner')``), in the same kind of
locked transaction, so two processes opening a new file still end with one default learner.

This is data about a person: nothing here logs anything but version numbers. Standard library only.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..library.db import (  # the library's runner, reused as V10-ARCH §7.1 says
    _TXN,
    KEEP_BACKUPS,
    MigrationError,
    _backup,
    _chmod600,
    _first_word,
    _statements,
    load_migrations,
    open_connection,
    user_version,
)
from .ids import is_learner_id, new_learner_id

log = logging.getLogger("tutor.learner")

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DB_NAME = "learner.db"
DEFAULT_NAME = "我"
META_DEFAULT = "default_learner"
META_SEQ = "evidence_seq"

__all__ = ["DB_NAME", "DEFAULT_NAME", "LearnerDB", "MIGRATIONS_DIR", "MigrationError", "ensure_default_learner",
           "insert_learner", "latest_version", "migrate"]


def latest_version(folder: Path = MIGRATIONS_DIR) -> int:
    migs = load_migrations(folder)
    return migs[-1].version if migs else 0


def migrate(path: Path, folder: Path = MIGRATIONS_DIR, *, keep_backups: int = KEEP_BACKUPS) -> int:
    """Bring ``learner.db`` at ``path`` (created if missing, mode 600, WAL) up to the newest migration in ``folder``.
    Returns the version afterwards. Idempotent."""
    path = Path(path)
    migs = load_migrations(folder)
    newest = migs[-1].version if migs else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = open_connection(path, autocommit=True)
    try:
        _chmod600(path)
        conn.execute("PRAGMA journal_mode = WAL")
        current = user_version(conn)
        if current > newest:
            raise MigrationError(f"{path.name} is at version {current}, newer than this code ({newest}); "
                                 f"no downgrades")
        pending = [mg for mg in migs if mg.version > current]
        if not pending:
            return current
        if current >= 1:
            _backup(conn, path, current, keep_backups)
        for mg in pending:
            stmts = list(_statements(mg.sql()))
            if any(_first_word(st) in _TXN for st in stmts):
                raise MigrationError(f"{mg.path.name}: a migration must not open or end transactions itself")
            conn.execute("BEGIN IMMEDIATE")
            try:
                if user_version(conn) >= mg.version:  # another process applied it while we waited for the lock
                    conn.execute("ROLLBACK")
                    continue
                for stmt in stmts:
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {mg.version:d}")
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            log.info("learner.db migrated to version %d", mg.version)
        _chmod600(path)
        return user_version(conn)
    finally:
        conn.close()


def insert_learner(conn: sqlite3.Connection, name: str, *, lid: str | None = None, now: float | None = None) -> str:
    """Insert a learner with default profile, prefs and settings; returns its id. The caller owns the transaction."""
    lid = lid or new_learner_id()
    ts = time.time() if now is None else now
    conn.execute("INSERT INTO learners (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)", (lid, name, ts, ts))
    return lid


def _default_in(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT l.id FROM meta m JOIN learners l ON l.id = m.value WHERE m.key = ?",
                       (META_DEFAULT,)).fetchone()
    return row[0] if row is not None else None


def ensure_default_learner(path: Path) -> str:
    """The default learner's id, made (「我」) if missing. If ``meta`` lost it but learners exist, the oldest becomes
    the default instead of making a second 「我」."""
    conn = open_connection(Path(path), autocommit=True)
    try:
        found = _default_in(conn)
        if found is not None:
            return found
        conn.execute("BEGIN IMMEDIATE")
        try:
            lid = _default_in(conn)
            if lid is None:
                row = conn.execute("SELECT id FROM learners ORDER BY created_at, id LIMIT 1").fetchone()
                lid = row[0] if row is not None else insert_learner(conn, DEFAULT_NAME)
                conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (META_DEFAULT, lid))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return lid
    finally:
        conn.close()


class LearnerDB:
    """``data/learner.db``. The first ``connect()`` migrates and makes the default learner (lazily, so importing the
    app never touches the disk).

    ``connect()`` yields a connection inside a transaction that is committed when the block ends normally and rolled
    back on an exception; the connection is always closed. Calls are serialised by a re-entrant thread lock."""

    def __init__(self, path: Path, migrations: Path = MIGRATIONS_DIR) -> None:
        self.path = Path(path)
        self.migrations = Path(migrations)
        self._lock = threading.RLock()
        self._ready = False
        self._default: str | None = None

    def ensure(self) -> int:
        """Migrate and make the default learner now (idempotent); returns the schema version."""
        with self._lock:
            version = migrate(self.path, self.migrations)
            self._default = ensure_default_learner(self.path)
            self._ready = True
            return version

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if not self._ready:
                self.ensure()
            conn = open_connection(self.path)
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    def version(self) -> int:
        with self.connect() as conn:
            return user_version(conn)

    def meta_get(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row["value"] if row is not None else default

    def meta_set(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def default_learner_id(self) -> str:
        with self._lock:
            if not self._ready:
                self.ensure()
            assert self._default is not None
            return self._default

    def resolve(self, lid: str | None) -> str:
        """The learner a request or ``greet`` means: ``lid`` when it names an existing learner, else the default
        (absent, malformed and unknown ids all fall back; V10-ARCH §3.3, §8.2)."""
        if lid and is_learner_id(lid):
            with self.connect() as conn:
                if conn.execute("SELECT 1 FROM learners WHERE id = ?", (lid,)).fetchone() is not None:
                    return lid
        return self.default_learner_id()

    def vacuum(self) -> None:
        """``VACUUM`` the file (after clearing a learner; §4.5). Runs outside any transaction."""
        with self._lock:
            if not self._ready:
                self.ensure()
            conn = open_connection(self.path, autocommit=True)
            try:
                conn.execute("VACUUM")
            finally:
                conn.close()
            _chmod600(self.path)
