"""The question library's SQLite file ``data/library.db`` and its numbered migrations (docs/V09-ARCH.md §4.1).

Migrations are ``migrations/NNNN_<name>.sql``, numbered from 0001 without gaps. ``migrate`` runs the ones newer than
the file's ``PRAGMA user_version`` in order, each in its own ``BEGIN IMMEDIATE`` transaction that ends by setting
``user_version`` to its number, so a failing migration leaves the file at the previous version and a second run (or a
second process racing the first) does nothing. Before migrating an existing database (version ≥ 1) it is copied with
``VACUUM INTO 'library.db.bak-v<old>'``; the two newest backups are kept. There are no downgrades: a file newer than
the code is refused. A migration file must not contain its own ``BEGIN`` / ``COMMIT`` (or ``VACUUM``) and uses
``--`` comments only.

Connections follow ``tutor.sessions.store``: one short-lived connection per call behind a thread lock, WAL,
``foreign_keys = ON``, ``busy_timeout``, ``sqlite3.Row`` rows, file mode 600. Standard library only. Nothing here logs
anything but version numbers.

v1.4 (docs/V14-ARCH.md §4.5; WP14-0): ``0006_generated`` adds the generated practice questions (``gen_batches``,
``gen_keys``). ``SCHEMA_VERSION`` is the version this code reads; ``LibraryDB`` refuses to work on its own migrations
folder at any other version (a missing or extra migration file).
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("tutor.library")

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DB_NAME = "library.db"
BUSY_MS = 30_000
KEEP_BACKUPS = 2
SCHEMA_VERSION = 6  # v1.4: 0006_generated; the version LibraryDB expects of its own migrations folder
_NAME = re.compile(r"(\d{4})_([a-z0-9_]+)\.sql")
_TXN = {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE", "VACUUM"}


class MigrationError(RuntimeError):
    """A migration folder or database the runner will not touch (gap in numbers, a file newer than the code, …)."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path

    def sql(self) -> str:
        return self.path.read_text(encoding="utf-8")


def load_migrations(folder: Path = MIGRATIONS_DIR) -> list[Migration]:
    """The migrations in ``folder`` by number. Every ``*.sql`` must be named ``NNNN_<name>.sql`` and the numbers must
    run 1, 2, 3 … without gaps or repeats."""
    found: list[Migration] = []
    for path in sorted(Path(folder).glob("*.sql")):
        m = _NAME.fullmatch(path.name)
        if m is None:
            raise MigrationError(f"bad migration file name: {path.name} (want NNNN_<name>.sql)")
        found.append(Migration(int(m.group(1)), m.group(2), path))
    found.sort(key=lambda mg: mg.version)
    for i, mg in enumerate(found, start=1):
        if mg.version != i:
            raise MigrationError(f"migration numbers must run 1, 2, … without gaps: found {mg.version:04d} at {i}")
    return found


def latest_version(folder: Path = MIGRATIONS_DIR) -> int:
    migs = load_migrations(folder)
    return migs[-1].version if migs else 0


def open_connection(path: Path, *, autocommit: bool = False) -> sqlite3.Connection:
    """A connection with the library's settings. ``autocommit``: no implicit transactions (the migration runner)."""
    conn = sqlite3.connect(path, timeout=BUSY_MS / 1000, isolation_level=None if autocommit else "")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
    return conn


def user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _chmod600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def backup_path(path: Path, version: int) -> Path:
    return path.with_name(f"{path.name}.bak-v{version}")


def _backup(conn: sqlite3.Connection, path: Path, version: int, keep: int) -> Path:
    target = backup_path(path, version)
    if target.exists():
        target.unlink()
    conn.execute("VACUUM INTO ?", (str(target),))
    _chmod600(target)
    olds = []
    for p in path.parent.glob(f"{path.name}.bak-v*"):
        tail = p.name.rsplit("-v", 1)[-1]
        if tail.isdigit():
            olds.append((int(tail), p))
    for _, p in sorted(olds, reverse=True)[keep:]:
        p.unlink(missing_ok=True)
    return target


def migrate(path: Path, folder: Path = MIGRATIONS_DIR, *, keep_backups: int = KEEP_BACKUPS) -> int:
    """Bring the database at ``path`` (created if missing, mode 600, WAL) up to the newest migration in ``folder``.
    Returns the version it is at afterwards. Idempotent."""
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
        if any("USING fts5" in mg.sql() for mg in pending):
            check_fts5()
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
                # executescript would commit the open transaction first; run the statements one by one instead
                for stmt in stmts:
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {mg.version:d}")
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            log.info("library.db migrated to version %d", mg.version)
        _chmod600(path)
        return user_version(conn)
    finally:
        conn.close()


FTS5_MIN_SQLITE = (3, 43, 0)  # contentless_delete


def check_fts5() -> None:
    """Fail with a plain message when the bundled SQLite cannot make the search index (FTS5 with
    ``contentless_delete``), instead of an obscure ``no such module: fts5`` in the middle of a migration."""
    have = sqlite3.sqlite_version
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE t USING fts5(x, content = '', contentless_delete = 1)")
    except sqlite3.Error as exc:
        need = ".".join(map(str, FTS5_MIN_SQLITE))
        raise MigrationError(f"this Python's SQLite {have} cannot build the question search index "
                             f"(needs FTS5 with contentless_delete, SQLite >= {need}): {exc}. "
                             "Use a Python built against a newer SQLite.") from exc
    finally:
        probe.close()


def _statements(sql: str) -> Iterator[str]:
    """Split a script into complete statements (``sqlite3.complete_statement`` decides where one ends, so ``;`` in
    strings, comments and trigger bodies is handled)."""
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmt = buf.strip()
            buf = ""
            if _has_code(stmt):
                yield stmt
    if _has_code(buf):
        raise MigrationError("migration ends with an incomplete statement")


def _first_word(stmt: str) -> str:
    for line in stmt.splitlines():
        code = line.split("--", 1)[0].strip()
        if code:
            return re.split(r"[\s;(]", code, maxsplit=1)[0].upper()
    return ""


def _has_code(text: str) -> bool:
    for line in text.splitlines():
        code = line.split("--", 1)[0].strip()
        if code and code != ";":
            return True
    return False


class LibraryDB:
    """``data/library.db``. The first ``connect()`` migrates (lazily, so importing the app never touches the disk).

    ``connect()`` yields a connection inside a transaction that is committed when the block ends normally and rolled
    back on an exception; the connection is always closed. Calls are serialised by a re-entrant thread lock (one
    process; other processes such as ``reindex`` meet SQLite's write lock and ``busy_timeout``)."""

    def __init__(self, path: Path, migrations: Path = MIGRATIONS_DIR) -> None:
        self.path = Path(path)
        self.migrations = Path(migrations)
        self._lock = threading.RLock()
        self._ready = False

    def ensure(self) -> int:
        """Migrate now (idempotent); returns the schema version."""
        with self._lock:
            version = migrate(self.path, self.migrations)
            if self.migrations.resolve() == MIGRATIONS_DIR and version != SCHEMA_VERSION:
                raise MigrationError(f"{self.path.name} is at version {version}; this code reads version "
                                     f"{SCHEMA_VERSION}")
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
