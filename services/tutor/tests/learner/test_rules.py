"""WP10-B: rule entries (docs/V10-ARCH.md §4.3)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tutor.learner import ids, rules, stats
from tutor.learner.db import LearnerDB
from tutor.learner.retention import DAY

NOW = 1_800_000_000.0


def add(conn: sqlite3.Connection, lid: str, kind: str, ts: float, *, topics=(("math.a", 1.0),), qid: int | None = 1,
        cid: str | None = None, outcome: str | None = None, quality: float | None = None, ms: int | None = None,
        data: dict | None = None, stanza_kind: str | None = None) -> str:
    eid = ids.new_evidence_id()
    conn.execute("INSERT INTO evidence (id, learner_id, ts, kind, conn, ref, question_id, stanza_kind, outcome, quality, "
                 "ms, data_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (eid, lid, ts, kind, cid, eid, qid, stanza_kind, outcome, quality, ms, json.dumps(data or {})))
    conn.executemany("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                     [(eid, t, w) for t, w in topics])
    return eid


@pytest.fixture
def env(tmp_path: Path):
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    return db, db.default_learner_id()


def entries(conn, lid) -> dict[str, sqlite3.Row]:
    return {r["rule_key"]: r for r in conn.execute("SELECT * FROM entries WHERE learner_id = ? AND rule_key IS NOT NULL",
                                                   (lid,))}


def test_every_rule(env):
    db, lid = env
    with db.connect() as conn:
        for k in range(6):  # 6 lessons: 2 idea asks in the first 3, 1 in the rest, 1.25x, read skipped in 3, 5 timeouts
            cid = f"c{k}"
            t = NOW - (6 - k) * DAY
            add(conn, lid, "study", t, qid=k, cid=cid)
            for j in range(2 if k < 3 else 1):
                add(conn, lid, "ask", t + 10 + j, qid=k, cid=cid, stanza_kind="idea")
            add(conn, lid, "play", t + 20, qid=k, cid=cid, data={"rate": 1.25, "read_skipped": k >= 3})
            add(conn, lid, "check", t + 30, qid=k, cid=cid, outcome="timeout" if k else "reveal",
                quality=0.1 if k else 0.0)
        old = add(conn, lid, "check", NOW - 40 * DAY, outcome="right", quality=1.0)  # outside the 30-day window
        counts = rules.refresh(conn, lid, now=NOW)
        got = entries(conn, lid)
    assert counts == {"added": 6, "updated": 0, "deleted": 0}
    text = {k: (r["section"], r["text"]) for k, r in got.items()}
    assert text["checks:math.a"] == ("stuck", "『math.a』：近 30 天检查题 6 次对 0 次")
    assert text["asks:math.a"] == ("stuck", "『math.a』：近 30 天 6 节课问了 9 次")
    assert text["ask_stanza"] == ("habits", "常在思路段打断提问（近 6 节课 9 次）")
    assert text["rate"] == ("habits", "常用 1.25 倍速")
    assert text["read_skip"] == ("habits", "近 5 节课 3 次跳过读题段")
    assert text["poll_timeout"] == ("habits", "近 7 次检查题 5 次没来得及作答")
    assert all(r["source"] == "rule" and r["status"] == "active" for r in got.values())
    refs = json.loads(got["checks:math.a"]["refs_json"])
    assert len(refs) == 6 and all(r.startswith("ev:") for r in refs) and f"ev:{old}" not in refs


def test_refresh_is_in_place_and_respects_hidden_and_edited(env):
    db, lid = env
    with db.connect() as conn:
        a = [add(conn, lid, "check", NOW - DAY + i, outcome="reveal", quality=0.0) for i in range(2)]
        b = [add(conn, lid, "check", NOW - DAY + i, outcome="reveal", quality=0.0, topics=(("math.b", 1.0),))
             for i in range(2)]
        rules.refresh(conn, lid, now=NOW)
        first = entries(conn, lid)
        assert rules.refresh(conn, lid, now=NOW + 1) == {"added": 0, "updated": 0, "deleted": 0}
        assert entries(conn, lid)["checks:math.a"]["updated_at"] == NOW  # unchanged rows keep their time
        conn.execute("UPDATE entries SET status = 'hidden' WHERE rule_key = 'checks:math.a'")
        conn.execute("UPDATE entries SET source = 'user', text = '我自己写的' WHERE rule_key = 'checks:math.b'")
        add(conn, lid, "check", NOW - 10, outcome="reveal", quality=0.0)
        add(conn, lid, "check", NOW - 10, outcome="reveal", quality=0.0, topics=(("math.b", 1.0),))
        rules.refresh(conn, lid, now=NOW + 2)
        got = entries(conn, lid)
        assert got["checks:math.a"]["id"] == first["checks:math.a"]["id"]
        assert got["checks:math.a"]["status"] == "hidden" and "3 次对 0 次" in got["checks:math.a"]["text"]
        assert got["checks:math.b"]["text"] == "我自己写的"
        # the condition stops holding: the active rule row goes, the hidden one stays (it remembers the choice)
        conn.execute("DELETE FROM evidence")
        assert rules.refresh(conn, lid, now=NOW + 3) == {"added": 0, "updated": 0, "deleted": 0}
        assert set(entries(conn, lid)) == {"checks:math.a", "checks:math.b"}
        conn.execute("UPDATE entries SET status = 'active' WHERE rule_key = 'checks:math.a'")
        assert rules.refresh(conn, lid, now=NOW + 4)["deleted"] == 1
    assert a and b


def test_orphan_rule_entry_comes_back_active_with_fresh_refs(env):
    db, lid = env
    with db.connect() as conn:
        for i in range(3):
            add(conn, lid, "check", NOW - DAY + i, outcome="reveal", quality=0.0)
        rules.refresh(conn, lid, now=NOW)
        conn.execute("UPDATE entries SET status = 'orphan'")
        rules.refresh(conn, lid, now=NOW + 1)
        assert entries(conn, lid)["checks:math.a"]["status"] == "active"


def test_mark_orphans(env):
    db, lid = env
    with db.connect() as conn:
        e1 = add(conn, lid, "ask", NOW)
        e2 = add(conn, lid, "ask", NOW)

        def mk(source, refs):
            mid = ids.new_entry_id()
            conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, created_at, updated_at) "
                         "VALUES (?, ?, 'stuck', 't', ?, ?, ?, ?)", (mid, lid, source, json.dumps(refs), NOW, NOW))
            return mid

        only = mk("model", [{"kind": "ev", "id": e1}, {"kind": "topic", "id": "math.a"}])
        both = mk("model", [{"kind": "ev", "id": e1}, {"kind": "ev", "id": e2}])
        ops = mk("user", [f"ev:{e1}"])  # the op syntax is read too
        free = mk("user", [{"kind": "user"}])
        conn.execute("DELETE FROM evidence WHERE id = ?", (e1,))
        out = rules.mark_orphans(conn, lid, now=NOW + 5)
        status = {r[0]: r[1] for r in conn.execute("SELECT id, status FROM entries")}
    assert sorted(out) == sorted([only, ops])
    assert status[only] == status[ops] == "orphan" and status[both] == status[free] == "active"


def test_long_lists_cite_the_topic(env):
    db, lid = env
    with db.connect() as conn:
        for i in range(rules.MAX_REFS + 3):
            add(conn, lid, "check", NOW - DAY + i, outcome="reveal", quality=0.0)
        stats.update(conn, lid, ["math.a"], now=NOW)
        refs = json.loads(entries(conn, lid)["checks:math.a"]["refs_json"])
    assert refs == ["topic:math.a"]
