"""WP10-B: topic stats (docs/V10-ARCH.md §4.2, §9.2 item 4). Evidence rows are inserted here the way WP10-A's sink
writes them (``evidence`` + ``evidence_topic``, ``seq`` left to the trigger)."""

from __future__ import annotations

import json
import random
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tutor.learner import ids, stats
from tutor.learner.api_stats import build_stats_router, stats_router
from tutor.learner.db import LearnerDB, insert_learner
from tutor.learner.retention import DAY

NOW = 1_800_000_000.0
COLS = ("studied", "lessons", "listen_ms", "graded", "mastery", "stability", "difficulty", "risk", "due_at", "asks_30d",
        "replays_30d", "skips", "last_ts", "base_json")


def add(conn: sqlite3.Connection, lid: str, kind: str, ts: float, *, topics=(("math.a", 1.0),), qid: int | None = 1,
        lesson: str | None = "L1", cid: str | None = None, ref: str | None = None, outcome: str | None = None,
        quality: float | None = None, ms: int | None = None, data: dict | None = None,
        stanza_kind: str | None = None) -> str:
    eid = ids.new_evidence_id()
    conn.execute(
        "INSERT INTO evidence (id, learner_id, ts, kind, conn, ref, lesson_id, question_id, subject, topics_json, "
        "stanza_kind, outcome, quality, ms, data_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'math', ?, ?, ?, ?, ?, ?)",
        (eid, lid, ts, kind, cid, ref or eid, lesson, qid,
         json.dumps([{"topic_id": t, "weight": w} for t, w in topics]), stanza_kind, outcome, quality, ms,
         json.dumps(data or {})))
    conn.executemany("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                     [(eid, t, w) for t, w in topics])
    return eid


def check(conn, lid, ts, outcome="right", tries=1, **kw) -> str:
    q = {"right": 1.0 if tries == 1 else 0.6, "reveal": 0.0, "timeout": 0.1, "skipped": None}[outcome]
    return add(conn, lid, "check", ts, outcome=outcome, quality=q, **kw)


@pytest.fixture
def ldb(tmp_path: Path) -> LearnerDB:
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    return db


@pytest.fixture
def lid(ldb: LearnerDB) -> str:
    return ldb.default_learner_id()


def rows(conn, lid) -> dict[str, tuple]:
    return {r["topic_id"]: tuple(r[c] for c in COLS)
            for r in conn.execute("SELECT * FROM topic_stats WHERE learner_id = ? ORDER BY topic_id", (lid,))}


def synthetic(conn, lid, n: int, seed: int = 7) -> list[list[str]]:
    """``n`` evidence rows over a year in chunks (one lesson each), a few written late; returns the chunks' ids."""
    rnd = random.Random(seed)
    topics = [f"math.t{i:02d}" for i in range(80)]
    chunks: list[list[str]] = []
    ts = NOW - 365 * DAY
    lesson = 0
    while sum(map(len, chunks)) < n:
        lesson += 1
        ts += rnd.uniform(0.2, 1.6) * 3600 * 3
        qid = rnd.randrange(1, 400)
        tops = tuple((t, round(rnd.choice([1.0, 0.8, 0.5, 0.3]), 2)) for t in rnd.sample(topics, rnd.randint(1, 3)))
        cid = f"c{lesson}"
        late = ts - rnd.uniform(0, 5 * DAY) if rnd.random() < 0.05 else ts
        out = [add(conn, lid, "study", late, topics=tops, qid=qid, lesson=f"L{qid}", cid=cid, ref="study")]
        for k in range(rnd.choice([0, 0, 1, 2, 4])):
            out.append(add(conn, lid, "ask", late + 60 * k, topics=tops, qid=qid, lesson=f"L{qid}", cid=cid, ref=str(k),
                           stanza_kind=rnd.choice(["idea", "solve", "read"])))
        for k in range(rnd.choice([0, 0, 1, 3])):
            out.append(check(conn, lid, late + 300 + 60 * k, rnd.choice(["right", "right", "reveal", "timeout", "skipped"]),
                             tries=rnd.choice([1, 2]), topics=tops, qid=qid, cid=cid, ref=f"p{k}"))
        if rnd.random() < 0.2:
            out.append(add(conn, lid, "self", late + 900, topics=tops, qid=qid, outcome=rnd.choice(["understood", "unsure"]),
                           quality=None))
        out.append(add(conn, lid, "play", late + 1200, topics=tops, qid=qid, lesson=f"L{qid}", cid=cid, ref="play",
                       ms=rnd.randrange(60_000, 600_000), data={"replays": rnd.randint(0, 2), "finished": True,
                                                                 "rate": 1.25, "read_skipped": rnd.random() < 0.3}))
        chunks.append(out)
    return chunks


def test_incremental_equals_rebuild_on_10k_evidence_and_rebuild_is_fast(ldb: LearnerDB, lid: str):
    with ldb.connect() as conn:
        other = insert_learner(conn, "其他")
        add(conn, other, "check", NOW - DAY, outcome="right", quality=1.0, topics=(("math.t00", 1.0),))
    total = 0
    with ldb.connect() as conn:
        chunks = synthetic(conn, lid, 10_000)
        conn.execute("DELETE FROM topic_stats")
        for k in range(0, len(chunks), 10):  # a sink batch: about ten lessons' rows
            batch = [e for chunk in chunks[k:k + 10] for e in chunk]
            stats.on_written(conn, lid, batch, now=NOW)
            total += len(batch)
        assert total >= 10_000
        incremental = rows(conn, lid)
        conn.execute("DELETE FROM topic_stats WHERE learner_id = ?", (lid,))
    with ldb.connect() as conn:
        t0 = time.perf_counter()
        written = stats.rebuild(conn, lid, now=NOW)
        elapsed = time.perf_counter() - t0
        rebuilt = rows(conn, lid)
        assert conn.execute("SELECT COUNT(*) FROM topic_stats WHERE learner_id = ?", (other,)).fetchone()[0] == 0
    print(f"\nrebuild: {total} evidence, {written} topics, {elapsed:.3f} s")
    assert written == len(incremental) == 80
    assert rebuilt == incremental  # field by field, floats exactly
    assert elapsed <= 1.0
    assert any(r[COLS.index("mastery")] is not None for r in rebuilt.values())


def test_weights_below_half_are_not_graded(ldb, lid):
    with ldb.connect() as conn:
        check(conn, lid, NOW - 100, topics=(("math.a", 1.0), ("math.b", 0.3)))
        stats.rebuild(conn, lid, now=NOW)
        r = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW, fresh=False)}
    assert r["math.a"].graded == 1 and r["math.a"].mastery == 0.5
    assert r["math.b"].graded == 0 and r["math.b"].mastery is None and r["math.b"].risk is None


def test_counts_and_windows(ldb, lid):
    with ldb.connect() as conn:
        add(conn, lid, "study", NOW - 40 * DAY, qid=1, cid="c1", ref="study")
        add(conn, lid, "study", NOW - DAY, qid=1, cid="c2", ref="study")
        add(conn, lid, "study", NOW - DAY, qid=2, cid="c3", ref="study")
        add(conn, lid, "play", NOW - 40 * DAY, ms=1000, data={"replays": 3})
        add(conn, lid, "play", NOW - DAY, ms=500, data={"replays": 1})
        add(conn, lid, "ask", NOW - 40 * DAY, ref="1")
        add(conn, lid, "ask", NOW - DAY, ref="2")
        check(conn, lid, NOW - DAY, "skipped")
        add(conn, lid, "self", NOW - 2 * DAY, outcome="known", quality=None)
        stats.rebuild(conn, lid, now=NOW)
        s = stats.topic_stats(conn, lid, now=NOW, fresh=False)[0]
    assert (s.studied, s.lessons, s.listen_ms, s.asks_30d, s.replays_30d, s.skips, s.graded) == (2, 3, 1500, 1, 1, 1, 1)
    assert s.mastery == 0.5  # one self 「我会了」 (0.8), capped at 0.5 with one graded row
    assert s.last_ts == NOW - DAY


def test_states(ldb, lid):
    def st(**kw):
        return stats.state_of({"graded": 0, "mastery": None, "asks_30d": 0, "risk": None, "due_at": None} | kw, 0,
                              now=NOW)

    assert st(graded=2, mastery=0.5) == "weak"
    # maybe_weak: >= 2 asks in 30 days and >= 1.5 asks per lesson on the topic in the same window
    asked = lambda asks, lessons, graded=1, mastery=0.5: stats.state_of(  # noqa: E731
        {"graded": graded, "mastery": mastery, "asks_30d": asks, "risk": 0, "due_at": None}, lessons, now=NOW)
    assert asked(3, 2) == "maybe_weak" and asked(2, 1) == "maybe_weak" and asked(2, 0) == "maybe_weak"
    assert asked(3, 3) == "ok"  # one ask per lesson: an ordinary pace of questions
    assert asked(1, 0) == "ok"  # one ask is not evidence
    assert asked(6, 1, graded=2, mastery=0.7) == "ok"  # with graded evidence the checks decide
    assert st(graded=3, mastery=0.9, risk=0.6) == "due"
    assert st(graded=3, mastery=0.9, risk=0.1, due_at=NOW - 1) == "due"
    assert st(graded=3, mastery=0.9, risk=0.1, due_at=NOW + 1) == "mastered"
    assert st(graded=2, mastery=0.9, risk=0.1, due_at=NOW + 1) == "ok"


def test_a_forgotten_topic_is_due_not_weak(ldb, lid):
    """Low mastery on a topic whose graded evidence once showed it known (>= 2 rows at mastery >= 0.8) is forgetting:
    ``due`` (a review), not ``weak`` (a gap). The same failures without that history are ``weak``."""
    t0 = NOW - 60 * DAY
    with ldb.connect() as conn:
        for k in range(2):
            check(conn, lid, t0 + k * DAY, topics=(("math.a", 1.0),))
        for k in range(3):
            check(conn, lid, NOW - 5 * DAY + k * 60, "reveal", topics=(("math.a", 1.0),))
            check(conn, lid, NOW - 5 * DAY + k * 60, "reveal", topics=(("math.b", 1.0),))
        stats.rebuild(conn, lid, now=NOW)
        got = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW)}
        assert got["math.a"].mastery < stats.WEAK_BELOW and got["math.b"].mastery < stats.WEAK_BELOW
        assert (got["math.a"].state, got["math.b"].state) == ("due", "weak")
        assert stats.known_before(conn, lid, ["math.a", "math.b"]) == {"math.a"}
        assert stats.topic_stat(conn, lid, "math.a", now=NOW).state == "due"
        assert [s.topic_id for s in stats.weak(conn, lid, now=NOW)] == ["math.b"]
        # the history survives the retention fold (the newest five qualities stay in base_json)
        stats.fold_ids(conn, lid, [r[0] for r in conn.execute(
            "SELECT id FROM evidence WHERE learner_id = ? AND ts < ?", (lid, t0 + 2 * DAY))])
        conn.execute("DELETE FROM evidence WHERE learner_id = ? AND ts < ?", (lid, t0 + 2 * DAY))
        stats.rebuild(conn, lid, now=NOW)
        assert stats.topic_stat(conn, lid, "math.a", now=NOW).state == "due"


def test_delete_recomputes_updates_rule_entries_and_orphans(ldb, lid):
    with ldb.connect() as conn:
        t = NOW - 3 * DAY
        keep_right = check(conn, lid, t, "right", topics=(("math.a", 1.0),))
        wrong = [check(conn, lid, t + DAY * (i + 1) / 4, "reveal", topics=(("math.a", 1.0),)) for i in range(3)]
        other = add(conn, lid, "ask", t, topics=(("math.b", 1.0),), ref="9")
        stats.rebuild(conn, lid, now=NOW)
        rule = conn.execute("SELECT * FROM entries WHERE rule_key = 'checks:math.a'").fetchone()
        assert rule["text"].endswith("检查题 4 次对 1 次") and rule["source"] == "rule"
        assert wrong[0] in rule["refs_json"]
        mk = lambda refs: conn.execute(  # noqa: E731
            "INSERT INTO entries (id, learner_id, section, text, source, refs_json, created_at, updated_at) "
            "VALUES (?, ?, 'stuck', 'x', 'model', ?, ?, ?) RETURNING id",
            (ids.new_entry_id(), lid, json.dumps(refs), NOW, NOW)).fetchone()[0]
        only = mk([{"kind": "ev", "id": wrong[0]}])
        both = mk([{"kind": "ev", "id": wrong[0]}, {"kind": "ev", "id": other}])
        before = stats.topic_stat(conn, lid, "math.a", now=NOW)

        topics = stats.topics_of(conn, [wrong[0]])
        conn.execute("DELETE FROM evidence WHERE id = ?", (wrong[0],))
        orphans = stats.after_delete(conn, lid, topics, now=NOW)

        after = stats.topic_stat(conn, lid, "math.a", now=NOW)
        rule2 = conn.execute("SELECT * FROM entries WHERE rule_key = 'checks:math.a'").fetchone()
        status = {r[0]: r[1] for r in conn.execute("SELECT id, status FROM entries")}
    assert topics == {"math.a"}
    assert (before.graded, after.graded) == (4, 3)
    assert after.mastery != before.mastery
    assert rule2["id"] == rule["id"] and rule2["text"].endswith("检查题 3 次对 1 次")
    assert wrong[0] not in rule2["refs_json"] and keep_right in rule2["refs_json"]
    assert orphans == [only] and status[only] == "orphan" and status[both] == "active"


def test_deleting_every_row_of_a_topic_removes_it(ldb, lid):
    with ldb.connect() as conn:
        e = add(conn, lid, "self", NOW - 60, outcome="unsure", quality=0.2)
        stats.on_written(conn, lid, [e], now=NOW)
        assert [s.topic_id for s in stats.topic_stats(conn, lid, now=NOW, fresh=False)] == ["math.a"]
        topics = stats.topics_of(conn, [e])
        conn.execute("DELETE FROM evidence WHERE id = ?", (e,))
        stats.after_delete(conn, lid, topics, now=NOW)
        assert stats.topic_stats(conn, lid, now=NOW, fresh=False) == []


def test_fold_keeps_the_stats_of_deleted_old_evidence(ldb, lid):
    rnd = random.Random(3)
    with ldb.connect() as conn:
        for i in range(300):
            ts = NOW - 400 * DAY + i * 1.3 * DAY
            q = 1000 + i
            add(conn, lid, "study", ts, qid=q, cid=f"c{i}", ref="study")
            add(conn, lid, "play", ts + 600, qid=q, cid=f"c{i}", ref="play", ms=1000)
            check(conn, lid, ts + 300, rnd.choice(["right", "reveal", "timeout", "skipped"]), qid=q, cid=f"c{i}")
        stats.rebuild(conn, lid, now=NOW)
        full = rows(conn, lid)["math.a"]
        old = stats.fold(conn, lid, NOW - 365 * DAY)
        assert 0 < len(old) < 900 and len(old) % 3 == 0
        topics = stats.topics_of(conn, old)
        conn.executemany("DELETE FROM evidence WHERE id = ?", [(i,) for i in old])
        stats.after_delete(conn, lid, topics, now=NOW)
        folded = rows(conn, lid)["math.a"]
        stats.rebuild(conn, lid, now=NOW)
        again = rows(conn, lid)["math.a"]
    base = json.loads(folded[-1])
    assert base["graded"] > 0 and "rs.stability" in base and "q4" in base
    assert folded[:-1] == full[:-1]  # every value as before the delete
    assert again == folded  # and a rebuild from the folded base agrees


def test_reads_rebuild_when_stale_and_risk_rises(ldb, lid):
    clock = [NOW]
    facade = stats.LearnerStats(ldb, clock=lambda: clock[0])
    with ldb.connect() as conn:
        for k in range(3):
            check(conn, lid, NOW - DAY * (3 - k), "right", ref=f"p{k}")
    s = facade.topics(lid)[0]
    assert s.state == "mastered" and s.risk is not None and s.risk < stats.DUE_RISK
    clock[0] = NOW + 400 * DAY
    later = facade.topics(lid)[0]
    assert later.state == "due" and later.risk > s.risk
    assert facade.due(lid)[0].topic_id == "math.a" and facade.weak(lid) == []


def test_overview_and_routes(ldb, lid):
    with ldb.connect() as conn:
        for k in range(5):
            add(conn, lid, "study", NOW - k * DAY, qid=10 + k, lesson=f"L{k}", cid=f"c{k}", ref="study")
            add(conn, lid, "play", NOW - k * DAY + 60, qid=10 + k, lesson=f"L{k}", cid=f"c{k}", ref="play",
                data={"read_skipped": k < 3, "finished": k != 0})
        check(conn, lid, NOW - 100, "reveal", ref="p1")
        check(conn, lid, NOW - 50, "reveal", ref="p2")
    app = FastAPI()
    app.include_router(stats_router(ldb, clock=lambda: NOW))
    client = TestClient(app)
    ov = client.get(f"/api/learners/{lid}/overview").json()
    assert ov["counts"] == {"evidence": 12, "questions": 5, "lessons": 5, "graded": 2, "entries": 2}
    assert [w["topic_id"] for w in ov["weak"]] == ["math.a"] and ov["weak"][0]["state"] == "weak"
    assert ov["recent"][0]["lesson_id"] == "L0" and ov["recent"][0]["finished"] is False
    assert ov["recent"][1]["finished"] is True
    assert [a["key"] for a in ov["adjustments"]] == ["read_first"] and ov["adjustments"][0]["on"] is False
    assert "3 次跳过读题段" in ov["adjustments"][0]["because"]
    topics = client.get(f"/api/learners/{lid}/topics", params={"subject": "math"}).json()
    assert topics[0]["topic_id"] == "math.a" and topics[0]["graded"] == 2 and topics[0]["name"] == "math.a"
    assert client.get(f"/api/learners/{lid}/topics", params={"subject": "bio"}).json() == []
    assert client.get(f"/api/learners/{lid}/recommend").json() == []  # no library given
    assert client.get(f"/api/learners/{lid}/primer", params={"question_id": 1}).status_code == 204
    bad = client.get("/api/learners/lr000000000000/overview")
    assert bad.status_code == 404 and bad.json()["detail"]["reason"] == "no_learner"


def test_cli_rebuild_and_stats(ldb, lid, capsys):
    from tutor.learner.cli import main
    with ldb.connect() as conn:
        check(conn, lid, time.time() - 60, "right")
    assert main(["--data-dir", str(ldb.path.parent), "rebuild"]) == 0
    out = capsys.readouterr().out
    assert "learners 1" in out and "topics 1" in out
    assert main(["--data-dir", str(ldb.path.parent), "stats", "--learner", lid]) == 0
    out = capsys.readouterr().out
    assert "graded 1" in out and "state_ok 1" in out


def test_hooks_of_the_learner_service(ldb, lid):
    """``build_stats_router(mount)`` registers ``on_change`` and ``fold`` on WP10-A's ``LearnerService``: written,
    deleted and expired evidence keep the stats, rule entries and orphans current without a rebuild."""
    from types import SimpleNamespace

    from contracts import EvidenceCheck, EvidenceTopic, LearnerSettings
    from tutor.learner.learners import LearnerService
    from tutor.learner.retention_policy import expire

    service = LearnerService(ldb)
    router = build_stats_router(SimpleNamespace(db=ldb, service=service, library=None))
    assert service.fold is not None and len(service.on_change) == 1 and router.routes
    t0 = time.time()

    def chk(k: int, outcome: str, days: float) -> EvidenceCheck:
        return EvidenceCheck(kind="check", id=ids.new_evidence_id(), learner_id=lid, ts=t0 - days * DAY, conn="c1",
                             ref=f"p{k}", question_id=1, subject="math", topics=[EvidenceTopic(topic_id="math.a",
                             weight=1.0)], poll_id=f"p{k}", poll_kind="choice", outcome=outcome, tries=1,
                             quality={"right": 1.0, "reveal": 0.0}[outcome])

    items = [chk(0, "right", 400), chk(1, "reveal", 3), chk(2, "reveal", 2), chk(3, "reveal", 1)]
    service.write(items)
    with ldb.connect() as conn:
        s = stats.topic_stat(conn, lid, "math.a")
        rule = conn.execute("SELECT text, refs_json FROM entries WHERE rule_key = 'checks:math.a'").fetchone()
        conn.execute("INSERT INTO entries (id, learner_id, section, text, source, refs_json, created_at, updated_at) "
                     "VALUES ('m_x', ?, 'stuck', 'x', 'model', ?, 0, 0)", (lid, json.dumps([f"ev:{items[1].id}"])))
    assert s is not None and s.graded == 4 and s.state == "weak"
    assert rule["text"].endswith("检查题 3 次对 0 次") and f"ev:{items[1].id}" in json.loads(rule["refs_json"])
    service.delete_evidence(lid, items[1].id)
    with ldb.connect() as conn:
        assert stats.topic_stat(conn, lid, "math.a").graded == 3
        assert conn.execute("SELECT status FROM entries WHERE id = 'm_x'").fetchone()[0] == "orphan"
        assert conn.execute("SELECT text FROM entries WHERE rule_key = 'checks:math.a'").fetchone()[0].endswith(
            "2 次对 0 次")
        before = rows(conn, lid)["math.a"]
        conn.execute("UPDATE learners SET settings_json = ? WHERE id = ?",
                     (LearnerSettings(retention_days=365).model_dump_json(), lid))
    assert expire(service, now=time.time()) == 1  # the 400-day-old row goes, folded first
    with ldb.connect() as conn:
        after = rows(conn, lid)["math.a"]
        assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 2
    assert json.loads(after[-1])["graded"] == 1.0
    assert after[COLS.index("graded")] == before[COLS.index("graded")] == 3
    assert after[COLS.index("mastery")] == before[COLS.index("mastery")]
