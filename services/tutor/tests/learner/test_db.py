"""WP10-0: learner.db, its migration runner and the default learner (docs/V10-ARCH.md §7.1)."""

from __future__ import annotations

import json
import sqlite3
import stat
import threading
from pathlib import Path

import pytest

import contracts as c
from tutor.learner import ids
from tutor.learner.db import (DEFAULT_NAME, LearnerDB, MigrationError, insert_learner, latest_version, migrate)

TABLES = {"learners", "evidence", "evidence_topic", "topic_stats", "entries", "runs", "meta",
          # v1.3 (WP13-0): 0002_mastery
          "mastery_paths", "mastery_path_sessions", "mastery_interactions", "mastery_events",
          "mastery_learning_evidence", "mastery_path_leases", "mastery_topic_meta", "sqlite_sequence"}


def cols(path: Path, table: str) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    finally:
        conn.close()


@pytest.fixture
def ldb(tmp_path: Path) -> LearnerDB:
    return LearnerDB(tmp_path / "data" / "learner.db")


def add_ev(conn: sqlite3.Connection, lid: str, *, kind: str = "check", conn_id: str | None = "c1", ref: str = "k1",
           eid: str | None = None) -> str:
    eid = eid or ids.new_evidence_id()
    conn.execute("INSERT OR IGNORE INTO evidence (id, learner_id, ts, kind, conn, ref) VALUES (?, ?, ?, ?, ?, ?)",
                 (eid, lid, 1.0, kind, conn_id, ref))
    return eid


# ------------------------------------------------------------------ schema


def test_init_creates_every_table(ldb: LearnerDB):
    assert ldb.ensure() == latest_version() == 2  # v1.3 (WP13-0): 0002_mastery
    conn = sqlite3.connect(ldb.path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert names == TABLES
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    assert stat.S_IMODE(ldb.path.stat().st_mode) == 0o600
    assert cols(ldb.path, "learners") == ["id", "name", "created_at", "updated_at", "profile_json", "prefs_json",
                                          "settings_json"]
    assert cols(ldb.path, "evidence") == [
        "id", "seq", "learner_id", "ts", "kind", "session_id", "conn", "ref", "lesson_id", "question_id", "subject",
        "topics_json", "stanza", "stanza_kind", "poll_id", "outcome", "quality", "ms", "data_json", "words"]
    assert cols(ldb.path, "evidence_topic") == ["evidence_id", "topic_id", "weight"]
    assert cols(ldb.path, "topic_stats") == [
        "learner_id", "topic_id", "studied", "lessons", "listen_ms", "graded", "mastery", "stability", "difficulty",
        "risk", "due_at", "asks_30d", "replays_30d", "skips", "last_ts", "base_json"]
    assert cols(ldb.path, "entries") == ["id", "learner_id", "section", "text", "source", "rule_key", "refs_json",
                                         "status", "run_id", "created_at", "updated_at"]
    assert cols(ldb.path, "runs") == ["id", "learner_id", "started_at", "finished_at", "status", "seq_from", "seq_to",
                                      "ops_json", "cost_json", "reason"]


def test_migrate_is_idempotent_and_refuses_newer_files(ldb: LearnerDB, tmp_path: Path):
    ldb.ensure()
    assert migrate(ldb.path) == 2
    assert not list(ldb.path.parent.glob("learner.db.bak-v*"))  # nothing pending: no backup
    conn = sqlite3.connect(ldb.path)
    conn.execute("PRAGMA user_version = 9")
    conn.close()
    with pytest.raises(MigrationError):
        migrate(ldb.path)


def test_a_second_migration_backs_up_and_failures_roll_back(tmp_path: Path):
    folder = tmp_path / "migs"
    folder.mkdir()
    (folder / "0001_init.sql").write_text((Path(__file__).parents[2] / "tutor" / "learner" / "migrations" /
                                           "0001_init.sql").read_text(encoding="utf-8"), encoding="utf-8")
    db = LearnerDB(tmp_path / "learner.db", folder)
    db.ensure()
    (folder / "0002_bad.sql").write_text("CREATE TABLE x (a INTEGER);\nINSERT INTO nowhere VALUES (1);\n",
                                         encoding="utf-8")
    with pytest.raises(sqlite3.OperationalError):
        migrate(db.path, folder)
    assert db.version() == 1
    conn = sqlite3.connect(db.path)
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'x'").fetchone() is None
    conn.close()
    assert (tmp_path / "learner.db.bak-v1").exists()
    assert stat.S_IMODE((tmp_path / "learner.db.bak-v1").stat().st_mode) == 0o600
    (folder / "0002_bad.sql").write_text("BEGIN;\nCREATE TABLE x (a INTEGER);\nCOMMIT;\n", encoding="utf-8")
    with pytest.raises(MigrationError):
        migrate(db.path, folder)


# ------------------------------------------------------------------ default learner


def test_default_learner_is_made_once(ldb: LearnerDB):
    lid = ldb.default_learner_id()
    assert ids.is_learner_id(lid)
    with ldb.connect() as conn:
        rows = conn.execute("SELECT id, name, profile_json, prefs_json, settings_json FROM learners").fetchall()
    assert [(r["id"], r["name"]) for r in rows] == [(lid, DEFAULT_NAME)]
    # '{}' columns read as the contract defaults
    settings = c.LearnerSettings.model_validate(json.loads(rows[0]["settings_json"]))
    assert settings.keep_words and not settings.paused
    assert ldb.meta_get("default_learner") == lid
    again = LearnerDB(ldb.path)
    assert again.default_learner_id() == lid
    with again.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM learners").fetchone()[0] == 1


def test_concurrent_first_opens_make_one_default(tmp_path: Path):
    path = tmp_path / "learner.db"
    found: list[str] = []
    threads = [threading.Thread(target=lambda: found.append(LearnerDB(path).default_learner_id())) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(found)) == 1
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM learners").fetchone()[0] == 1
    conn.close()


def test_lost_default_falls_back_to_the_oldest_learner(ldb: LearnerDB):
    first = ldb.default_learner_id()
    with ldb.connect() as conn:
        insert_learner(conn, "二", now=9e9)
        conn.execute("DELETE FROM meta WHERE key = 'default_learner'")
    assert LearnerDB(ldb.path).default_learner_id() == first


def test_resolve(ldb: LearnerDB):
    default = ldb.default_learner_id()
    with ldb.connect() as conn:
        other = insert_learner(conn, "二")
    assert ldb.resolve(other) == other
    assert ldb.resolve(None) == default
    assert ldb.resolve("lr000000000000") == default  # well-formed but unknown
    assert ldb.resolve("x'; DROP TABLE learners; --") == default


# ------------------------------------------------------------------ evidence rules


def test_evidence_seq_grows_and_is_never_reused(ldb: LearnerDB):
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        a = add_ev(conn, lid, ref="k1")
        b = add_ev(conn, lid, ref="k2")
        seqs = dict(conn.execute("SELECT id, seq FROM evidence").fetchall())
        assert (seqs[a], seqs[b]) == (1, 2)
        conn.execute("DELETE FROM evidence WHERE id = ?", (b,))
        d = add_ev(conn, lid, ref="k3")
        assert conn.execute("SELECT seq FROM evidence WHERE id = ?", (d,)).fetchone()[0] == 3
    ldb.vacuum()
    assert stat.S_IMODE(ldb.path.stat().st_mode) == 0o600
    with ldb.connect() as conn:
        assert dict(conn.execute("SELECT id, seq FROM evidence").fetchall()) == {a: 1, d: 3}
        assert add_ev(conn, lid, ref="k4") and conn.execute("SELECT MAX(seq) FROM evidence").fetchone()[0] == 4


def test_idempotency_key(ldb: LearnerDB):
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        add_ev(conn, lid, conn_id="c1", ref="k1")
        add_ev(conn, lid, conn_id="c1", ref="k1")          # a replay after reconnecting: ignored
        add_ev(conn, lid, conn_id="c2", ref="k1")          # another connection
        add_ev(conn, lid, kind="self", conn_id=None, ref="x")
        add_ev(conn, lid, kind="self", conn_id=None, ref="x")  # no conn: never collides
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 4
        assert conn.execute("SELECT MAX(seq) FROM evidence").fetchone()[0] == 4  # ignored inserts take no seq


def test_deleting_a_learner_cascades(ldb: LearnerDB):
    ldb.default_learner_id()
    with ldb.connect() as conn:
        lid = insert_learner(conn, "二")
        eid = add_ev(conn, lid)
        conn.execute("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, 't', 1)", (eid,))
        conn.execute("INSERT INTO topic_stats (learner_id, topic_id) VALUES (?, 't')", (lid,))
        conn.execute("INSERT INTO entries (id, learner_id, section, text, source, created_at, updated_at) "
                     "VALUES (?, ?, 'stuck', 'x', 'user', 1, 1)", (ids.new_entry_id(), lid))
        conn.execute("INSERT INTO runs (id, learner_id, started_at, status) VALUES (?, ?, 1, 'done')",
                     (ids.new_run_id(), lid))
        conn.execute("DELETE FROM learners WHERE id = ?", (lid,))
        for table in ("evidence", "evidence_topic", "topic_stats", "entries", "runs"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_rule_keys_are_unique_per_learner(ldb: LearnerDB):
    lid = ldb.default_learner_id()
    sql = ("INSERT INTO entries (id, learner_id, section, text, source, rule_key, created_at, updated_at) "
           "VALUES (?, ?, 'habits', 'x', ?, ?, 1, 1)")
    with ldb.connect() as conn:
        conn.execute(sql, (ids.new_entry_id(), lid, "user", None))
        conn.execute(sql, (ids.new_entry_id(), lid, "user", None))
        conn.execute(sql, (ids.new_entry_id(), lid, "rule", "rate.fast"))
    with pytest.raises(sqlite3.IntegrityError):
        with ldb.connect() as conn:
            conn.execute(sql, (ids.new_entry_id(), lid, "rule", "rate.fast"))


# ------------------------------------------------------------------ ids


def test_ids():
    assert ids.is_learner_id(ids.new_learner_id())
    assert ids.is_evidence_id(ids.new_evidence_id())
    assert ids.is_entry_id(ids.new_entry_id())
    assert ids.new_run_id().startswith("run_") and len(ids.new_run_id()) == 30
    a, b = ids.new_evidence_id(), ids.new_evidence_id()
    assert a[:10] <= b[:10]  # time-ordered prefix
    assert not ids.is_learner_id("LR0123456789AB")
