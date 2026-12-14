"""WP9-E0: migrations 0002_search and 0003_queue (docs/V09-ARCH.md §4.5, §4.6, §6.1, §6.4)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from tutor.library import db as dbm
from tutor.library.db import LibraryDB, MigrationError, latest_version, load_migrations, migrate, user_version

NEW_TABLES = {"qfts", "qband", "similar", "prep_batches", "prep_jobs", "spend"}


def names(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def only_first(tmp_path: Path, upto: int) -> Path:
    """A migrations folder with just the first ``upto`` shipped files (what an older release shipped)."""
    folder = tmp_path / f"mig{upto}"
    folder.mkdir()
    for mg in load_migrations()[:upto]:
        shutil.copy(mg.path, folder / mg.path.name)
    return folder


def seed_question(conn: sqlite3.Connection, qid_text: str = "x") -> int:
    conn.execute("INSERT OR IGNORE INTO papers (id, source, created_at, updated_at) VALUES ('pp000000000001', 'text', 1, 1)")
    cur = conn.execute("INSERT INTO questions (paper_id, ord, text, created_at, updated_at) "
                       "VALUES ('pp000000000001', (SELECT COUNT(*) FROM questions), ?, 1, 1)", (qid_text,))
    return cur.lastrowid


def test_shipped_numbering():
    assert [(m.version, m.name) for m in load_migrations()[:3]] == [(1, "init"), (2, "search"), (3, "queue")]


def test_fresh_database(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    assert lib.ensure() == latest_version() >= 3
    assert NEW_TABLES <= names(lib.path)


def test_v09a_database_upgrades_and_keeps_its_rows(tmp_path: Path):
    path = tmp_path / "library.db"
    old = only_first(tmp_path, 1)
    assert migrate(path, old) == 1
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    qid = seed_question(conn, "二面角")
    conn.commit()
    conn.close()
    assert not (NEW_TABLES & names(path))

    assert migrate(path) == latest_version()
    assert NEW_TABLES <= names(path)
    assert (tmp_path / "library.db.bak-v1").exists()  # the pre-upgrade copy
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT text FROM questions WHERE id = ?", (qid,)).fetchone() == ("二面角",)
    conn.close()
    assert migrate(path) == latest_version()  # second run: nothing to do


def test_v09a_to_v09b_in_two_steps(tmp_path: Path):
    path = tmp_path / "library.db"
    assert migrate(path, only_first(tmp_path, 2)) == 2
    assert "qfts" in names(path) and "prep_jobs" not in names(path)
    assert migrate(path) == latest_version()
    assert "prep_jobs" in names(path)


def test_fts_table_is_contentless_with_delete(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    with lib.connect() as conn:
        # the application pre-cuts Chinese into bigrams; the tokenizer only splits on spaces
        conn.execute("INSERT INTO qfts (rowid, body, tags, src) VALUES (1, '二面 面角 求二 二面 面角 的大 大小', '立体 体几 几何', '北京 京卷 2025')")
        conn.execute("INSERT INTO qfts (rowid, body, tags, src) VALUES (2, '单调 调递 递增 区间', '', '')")
        hit = lambda q: [r[0] for r in conn.execute("SELECT rowid FROM qfts WHERE qfts MATCH ? ORDER BY rowid", (q,))]
        assert hit('"二面 面角"') == [1]  # a phrase of adjacent bigrams
        assert hit('"调递 递增"') == [2]
        assert hit("body : 单调") == [2]
        assert hit("tags : 几何") == [1]  # column filter
        assert hit('"面角 二面"') == []  # order matters
        assert hit('"x" OR 单调') == [2]
        rank = conn.execute("SELECT rowid, bm25(qfts, 3.0, 1.0, 0.5) FROM qfts WHERE qfts MATCH '二面'").fetchall()
        assert [r[0] for r in rank] == [1]
        conn.execute("DELETE FROM qfts WHERE rowid = 1")
        assert hit('"二面 面角"') == []
        assert hit("单调") == [2]
        assert conn.execute("SELECT body FROM qfts WHERE rowid = 2").fetchone()[0] is None  # contentless: no text kept


def test_fts_table_can_be_swapped_by_rename(tmp_path: Path):
    """reindex builds qfts_new and renames it over qfts."""
    lib = LibraryDB(tmp_path / "library.db")
    with lib.connect() as conn:
        conn.execute("INSERT INTO qfts (rowid, body) VALUES (1, '旧 词')")
        conn.execute("CREATE VIRTUAL TABLE qfts_new USING fts5(body, tags, src, tokenize = 'unicode61 remove_diacritics 0', "
                     "content = '', contentless_delete = 1)")
        conn.execute("INSERT INTO qfts_new (rowid, body) VALUES (1, '新 词')")
        conn.execute("DROP TABLE qfts")
        conn.execute("ALTER TABLE qfts_new RENAME TO qfts")
        assert [r[0] for r in conn.execute("SELECT rowid FROM qfts WHERE qfts MATCH '新'")] == [1]
        assert conn.execute("SELECT rowid FROM qfts WHERE qfts MATCH '旧'").fetchall() == []


def test_qband_and_similar_follow_their_questions(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    with lib.connect() as conn:
        a, b = seed_question(conn, "a"), seed_question(conn, "b")
        conn.execute("INSERT INTO qband VALUES (0, 123, ?), (0, 123, ?), (1, -5, ?)", (a, b, a))
        conn.execute("INSERT INTO similar VALUES (?, ?, 'near', 0.9, '[\"『Aa』→『aa』\"]'), (?, ?, 'near', 0.9, '[]')",
                     (a, b, b, a))
        assert conn.execute("SELECT COUNT(*) FROM similar WHERE question_id = ? AND kind = 'near'", (a,)).fetchone()[0] == 1
        cands = conn.execute("SELECT question_id FROM qband WHERE band = 0 AND bucket = 123 ORDER BY 1").fetchall()
        assert [r[0] for r in cands] == [a, b]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO similar VALUES (?, ?, 'same', 1, '[]')", (a, a))
        conn.execute("DELETE FROM questions WHERE id = ?", (a,))
        assert conn.execute("SELECT COUNT(*) FROM qband WHERE question_id = ?", (a,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM similar").fetchone()[0] == 0  # both rows touch a


def test_one_live_job_per_lesson_and_material(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    ins = "INSERT INTO prep_jobs (lesson_id, material_id, state, created_at) VALUES (?, ?, ?, 1)"
    with lib.connect() as conn:
        conn.execute(ins, ("l1", "m1", "queued"))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(ins, ("l1", "m9", "running"))  # same lesson
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(ins, ("l9", "m1", "queued"))  # same material
        conn.execute(ins, ("l2", None, "queued"))  # no material (text-only) never collides
        conn.execute(ins, (None, None, "queued"))
        conn.execute("UPDATE prep_jobs SET state = 'done' WHERE lesson_id = 'l1'")
        conn.execute(ins, ("l1", "m1", "queued"))  # a finished row does not block a redo
        assert conn.execute("INSERT INTO prep_jobs (lesson_id, state, created_at) VALUES ('l1', 'queued', 1) "
                            "ON CONFLICT DO NOTHING").rowcount == 0


def test_job_keeps_running_when_its_question_is_deleted(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    with lib.connect() as conn:
        q = seed_question(conn)
        conn.execute("INSERT INTO prep_batches (id, cap_amount, cap_unit, total, created_at) VALUES ('pb0000000000a1', 3, 'cny', 1, 1)")
        conn.execute("INSERT INTO prep_jobs (question_id, lesson_id, batch_id, created_at) VALUES (?, 'l1', 'pb0000000000a1', 1)", (q,))
        conn.execute("DELETE FROM questions WHERE id = ?", (q,))
        assert conn.execute("SELECT question_id, batch_id FROM prep_jobs").fetchone()[:] == (None, "pb0000000000a1")


def test_spend_adds_up_per_key(tmp_path: Path):
    lib = LibraryDB(tmp_path / "library.db")
    up = ("INSERT INTO spend (day, scope, ref, amount, unit) VALUES ('2026-12-14', ?, ?, ?, ?) "
          "ON CONFLICT (day, scope, ref, unit) DO UPDATE SET amount = amount + excluded.amount")
    with lib.connect() as conn:
        conn.execute(up, ("job", "7", 0.25, "cny"))
        conn.execute(up, ("job", "7", 0.5, "cny"))
        conn.execute(up, ("job", "7", 1000, "wtok"))
        conn.execute(up, ("split", "ib1", 0.1, "cny"))
        got = dict(conn.execute("SELECT unit, SUM(amount) FROM spend WHERE day = '2026-12-14' GROUP BY unit"))
        assert got == {"cny": pytest.approx(0.85), "wtok": 1000}


def test_missing_fts5_fails_clearly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class NoFts:
        def execute(self, *_a):
            raise sqlite3.OperationalError("no such module: fts5")

        def close(self):
            pass

    real = sqlite3.connect
    monkeypatch.setattr(dbm.sqlite3, "connect", lambda target, *a, **k: NoFts() if target == ":memory:" else real(target, *a, **k))
    with pytest.raises(MigrationError, match="FTS5"):
        migrate(tmp_path / "library.db")
    assert not (tmp_path / "library.db").exists() or user_version(real(tmp_path / "library.db")) == 0


def test_check_fts5_passes_here():
    dbm.check_fts5()
