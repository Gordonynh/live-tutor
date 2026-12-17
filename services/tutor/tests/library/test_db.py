"""WP9-0: the library database and its migration runner (docs/V09-ARCH.md §4.1, §4.2)."""

from __future__ import annotations

import re
import sqlite3
import stat
import threading
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from tutor.library import db as dbm
from tutor.library.db import LibraryDB, MigrationError, latest_version, load_migrations, migrate

V09A_TABLES = {"papers", "source_files", "pages", "sections", "questions", "question_parts", "question_opts",
               "answers", "tags", "split_revisions", "import_batches", "import_items", "meta"}
V09B_TABLES = {"qfts", "qband", "similar", "prep_batches", "prep_jobs", "spend"}


def tables(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} - {"sqlite_sequence"}
    finally:
        conn.close()


def version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def write(folder: Path, name: str, sql: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(sql, encoding="utf-8")


@pytest.fixture
def lib(tmp_path: Path) -> LibraryDB:
    return LibraryDB(tmp_path / "data" / "library.db")


# ------------------------------------------------------------------ the shipped schema


def test_shipped_migrations_are_numbered():
    migs = load_migrations()
    assert [m.version for m in migs] == list(range(1, len(migs) + 1))
    assert migs[0].name == "init"
    assert latest_version() == migs[-1].version


def test_init_creates_the_v09a_tables(lib: LibraryDB):
    assert lib.ensure() == latest_version()
    names = tables(lib.path)
    assert V09A_TABLES <= names
    assert V09B_TABLES <= names
    with lib.connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert stat.S_IMODE(lib.path.stat().st_mode) == 0o600


def test_questions_columns_match_the_design(lib: LibraryDB):
    with lib.connect() as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(questions)")]
    assert cols == ["id", "paper_id", "ord", "label", "section_ord", "qtype", "score", "text", "qkey", "fig_hash",
                    "has_figure", "material_id", "lesson_id", "prep", "prep_reason", "answer_known", "difficulty_est",
                    "difficulty_set", "mh", "split_rev", "created_at", "updated_at", "answer_check"]


def _paper(conn: sqlite3.Connection, pid: str = "pp000000000001", sha: str | None = "s1") -> None:
    conn.execute("INSERT INTO papers (id, title, source, sha, created_at, updated_at) VALUES (?, '卷', 'upload', ?, 1, 1)",
                 (pid, sha))


def _question(conn: sqlite3.Connection, pid: str, ord_: int) -> int:
    cur = conn.execute("INSERT INTO questions (paper_id, ord, label, qtype, text, created_at, updated_at) "
                       "VALUES (?, ?, ?, 'answer', '题', 1, 1)", (pid, ord_, str(ord_ + 1)))
    return int(cur.lastrowid)


def test_deleting_a_paper_cascades(lib: LibraryDB):
    with lib.connect() as conn:
        _paper(conn)
        conn.execute("INSERT INTO source_files (sha, paper_id, ord, kind) VALUES ('f1', 'pp000000000001', 0, 'pdf')")
        conn.execute("INSERT INTO pages (paper_id, n) VALUES ('pp000000000001', 0)")
        conn.execute("INSERT INTO sections (paper_id, ord, label) VALUES ('pp000000000001', 0, '一、选择题')")
        qid = _question(conn, "pp000000000001", 0)
        conn.execute("INSERT INTO question_parts VALUES (?, 0, '1', 0, 1)", (qid,))
        conn.execute("INSERT INTO question_opts VALUES (?, 'A', '1')", (qid,))
        conn.execute("INSERT INTO answers VALUES (?, '12/5', 'key_section')", (qid,))
        conn.execute("INSERT INTO tags VALUES (?, 'math.func.mono', 'rule', 1)", (qid,))
        conn.execute("INSERT INTO split_revisions VALUES ('pp000000000001', 1, 'rule', '{}', 1)")
        conn.execute("INSERT INTO import_batches (id, created_at, updated_at) VALUES ('ib000000000001', 1, 1)")
        conn.execute("INSERT INTO import_items (batch_id, ord, kind, file_sha, paper_id) "
                     "VALUES ('ib000000000001', 0, 'pdf', 'f1', 'pp000000000001')")
    with lib.connect() as conn:
        conn.execute("DELETE FROM papers WHERE id = 'pp000000000001'")
    with lib.connect() as conn:
        for t in ("source_files", "pages", "sections", "questions", "question_parts", "question_opts", "answers",
                  "tags", "split_revisions"):
            assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t
        item = conn.execute("SELECT paper_id, state FROM import_items").fetchone()
        assert item["paper_id"] is None and item["state"] == "queued"  # the import record stays


def test_question_ids_are_never_reused(lib: LibraryDB):
    with lib.connect() as conn:
        _paper(conn)
        first = _question(conn, "pp000000000001", 0)
        last = _question(conn, "pp000000000001", 1)
        conn.execute("DELETE FROM questions WHERE id = ?", (last,))
        again = _question(conn, "pp000000000001", 1)
    assert first < last < again


def test_constraints(lib: LibraryDB):
    with lib.connect() as conn:
        _paper(conn)
        _paper(conn, "pp000000000002", sha=None)
        _paper(conn, "pp000000000003", sha=None)  # chat papers have no sha; NULLs never collide
    with pytest.raises(sqlite3.IntegrityError):
        with lib.connect() as conn:
            _paper(conn, "pp000000000004", sha="s1")
    with pytest.raises(sqlite3.IntegrityError):
        with lib.connect() as conn:
            _question(conn, "pp000000000001", 0)
            _question(conn, "pp000000000001", 0)
    with pytest.raises(sqlite3.IntegrityError):  # foreign keys are on
        with lib.connect() as conn:
            _question(conn, "pp-missing", 0)


def test_meta(lib: LibraryDB):
    assert lib.meta_get("queue_paused") is None
    assert lib.meta_get("queue_paused", "0") == "0"
    lib.meta_set("queue_paused", "1")
    lib.meta_set("queue_paused", "0")
    assert lib.meta_get("queue_paused") == "0"


def test_connect_rolls_back_on_error(lib: LibraryDB):
    with pytest.raises(RuntimeError):
        with lib.connect() as conn:
            _paper(conn)
            raise RuntimeError("boom")
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 0


def test_lazy_and_thread_safe(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    assert not lib.path.exists()  # nothing touches the disk before the first call
    errors: list[BaseException] = []

    def work(i: int) -> None:
        try:
            with lib.connect() as conn:
                conn.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (f"k{i}", str(i)))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    with lib.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM meta").fetchone()[0] == 16


# ------------------------------------------------------------------ the runner


def test_runner_is_idempotent_and_versioned(tmp_path: Path):
    mig = tmp_path / "mig"
    write(mig, "0001_a.sql", "CREATE TABLE a (x INTEGER);\nINSERT INTO a VALUES (1);\n")
    path = tmp_path / "x.db"
    assert migrate(path, mig) == 1
    assert migrate(path, mig) == 1  # nothing pending: no second insert
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM a").fetchone()[0] == 1
    conn.close()
    assert not list(tmp_path.glob("x.db.bak-v*"))  # a fresh database is not backed up

    write(mig, "0002_b.sql", "-- adds b; a ';' in a comment\nCREATE TABLE b (s TEXT DEFAULT 'a;b');\n")
    assert migrate(path, mig) == 2
    assert {"a", "b"} <= tables(path)
    assert (tmp_path / "x.db.bak-v1").exists()  # backed up before migrating an existing database
    assert tables(tmp_path / "x.db.bak-v1") == {"a"}
    assert stat.S_IMODE((tmp_path / "x.db.bak-v1").stat().st_mode) == 0o600


def test_failed_migration_leaves_the_previous_version(tmp_path: Path):
    mig = tmp_path / "mig"
    write(mig, "0001_a.sql", "CREATE TABLE a (x INTEGER);\n")
    path = tmp_path / "x.db"
    migrate(path, mig)
    write(mig, "0002_bad.sql", "CREATE TABLE b (x INTEGER);\nINSERT INTO nowhere VALUES (1);\n")
    with pytest.raises(sqlite3.OperationalError):
        migrate(path, mig)
    assert version(path) == 1
    assert "b" not in tables(path)  # the whole migration rolled back
    write(mig, "0002_bad.sql", "CREATE TABLE b (x INTEGER);\n")  # fixed: runs on the next start
    assert migrate(path, mig) == 2


def test_backups_keep_the_two_newest(tmp_path: Path):
    mig = tmp_path / "mig"
    path = tmp_path / "x.db"
    for v in range(1, 6):
        write(mig, f"{v:04d}_t{v}.sql", f"CREATE TABLE t{v} (x INTEGER);\n")
        migrate(path, mig)
    baks = sorted(p.name for p in tmp_path.glob("x.db.bak-v*"))
    assert baks == ["x.db.bak-v3", "x.db.bak-v4"]


def test_refuses_a_newer_database(tmp_path: Path):
    mig = tmp_path / "mig"
    write(mig, "0001_a.sql", "CREATE TABLE a (x INTEGER);\n")
    path = tmp_path / "x.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 7")
    conn.close()
    with pytest.raises(MigrationError, match="newer"):
        migrate(path, mig)


@pytest.mark.parametrize("files", [
    {"0001_a.sql": "", "0003_c.sql": ""},  # gap
    {"0001_a.sql": "", "0001_b.sql": ""},  # repeat
    {"1_a.sql": ""},  # bad name
    {"0002_b.sql": ""},  # does not start at 1
])
def test_bad_migration_folders(tmp_path: Path, files: dict[str, str]):
    for name, sql in files.items():
        write(tmp_path, name, sql)
    with pytest.raises(MigrationError):
        load_migrations(tmp_path)


@pytest.mark.parametrize("sql", ["BEGIN;\nCREATE TABLE a (x INTEGER);\nCOMMIT;\n", "VACUUM;\n"])
def test_migrations_may_not_control_transactions(tmp_path: Path, sql: str):
    write(tmp_path / "mig", "0001_a.sql", sql)
    with pytest.raises(MigrationError, match="transactions"):
        migrate(tmp_path / "x.db", tmp_path / "mig")


def test_triggers_are_whole_statements(tmp_path: Path):
    mig = tmp_path / "mig"
    write(mig, "0001_a.sql", "CREATE TABLE a (x INTEGER);\nCREATE TABLE log (x INTEGER);\n"
                             "CREATE TRIGGER a_ins AFTER INSERT ON a\nBEGIN\n  INSERT INTO log VALUES (new.x);\nEND;\n")
    path = tmp_path / "x.db"
    assert migrate(path, mig) == 1
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO a VALUES (5)")
    assert conn.execute("SELECT x FROM log").fetchone()[0] == 5
    conn.close()


def test_statement_splitter():
    stmts = list(dbm._statements("-- c\nCREATE TABLE a (s TEXT DEFAULT ';');\n\n-- tail comment\n"))
    assert stmts == ["-- c\nCREATE TABLE a (s TEXT DEFAULT ';');"]
    with pytest.raises(MigrationError):
        list(dbm._statements("CREATE TABLE a (x INTEGER)"))


# ------------------------------------------------------------------ the schema speaks the contracts' values


def _enum_comments() -> dict[tuple[str, str], set[str]]:
    """``(table, column) -> values`` from the ``-- a | b | c`` comments of 0001_init.sql."""
    out: dict[tuple[str, str], set[str]] = {}
    table = ""
    for raw in (dbm.MIGRATIONS_DIR / "0001_init.sql").read_text(encoding="utf-8").splitlines():
        m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", raw)
        if m:
            table = m.group(1)
            continue
        m = re.match(r"\s+(\w+)\s.*--\s*([\w]+(?:\s*\|\s*\w+)+)\s*$", raw)
        if m:
            out[(table, m.group(1))] = {v.strip() for v in m.group(2).split("|")}
    return out


def _literal(tp) -> set[str]:
    return set(TypeAdapter(tp).json_schema()["enum"])


def test_enumerated_columns_match_the_contracts():
    import contracts as c

    want = {
        ("papers", "source"): _literal(c.PaperSource),
        ("papers", "status"): _literal(c.PaperStatus),
        ("source_files", "kind"): set(c.ImportItem.model_fields["kind"].annotation.__args__),
        ("pages", "text_source"): _literal(c.TextSource),
        ("pages", "status"): set(c.PageInfo.model_fields["status"].annotation.__args__),
        ("questions", "qtype"): _literal(c.QType),
        ("questions", "prep"): _literal(c.QuestionPrep),
        ("answers", "source"): _literal(c.AnswerSource),
        ("split_revisions", "author"): _literal(c.SplitAuthor),
        ("import_batches", "status"): _literal(c.ImportStatus),
        ("import_items", "kind"): set(c.ImportItem.model_fields["kind"].annotation.__args__),
        ("import_items", "state"): _literal(c.ImportItemState),
        ("import_items", "step"): _literal(c.ImportStep),
    }
    # Values added by later migrations (0001's comments are frozen): V14 adds `gen`.
    later = {("papers", "source"): {"gen"}, ("answers", "source"): {"gen"}}
    got = _enum_comments()
    for key, values in want.items():
        assert got.get(key) == values - later.get(key, set()), key
