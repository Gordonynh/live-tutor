"""WP10-B: recommend the next questions (docs/V10-ARCH.md §5.4, §9.2 item 5) and the primer (§5.2), over a synthetic
200-question library and evidence rows inserted here the way WP10-A's sink writes them."""

from __future__ import annotations

import json
import random
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Cost
from tutor.learner import ids, recommend, stats
from tutor.learner.api_stats import stats_router
from tutor.learner.db import LearnerDB, insert_learner
from tutor.learner.primer import primer
from tutor.learner.retention import DAY
from tutor.library import tags as ltags
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore

NOW = 1_800_000_000.0
PAPER = "pp0000000000aa"
TOPICS = sorted(ltags.trees()["math"].leaves)[:10]  # real leaves: the question cards show only named topics
WEAK, DUE, MASTERED = TOPICS[:3]


def add(conn: sqlite3.Connection, lid: str, kind: str, ts: float, qid: int, topics: list[tuple[str, float]], *,
        outcome: str | None = None, quality: float | None = None) -> str:
    eid = ids.new_evidence_id()
    conn.execute("INSERT INTO evidence (id, learner_id, ts, kind, ref, lesson_id, question_id, subject, topics_json, "
                 "outcome, quality) VALUES (?, ?, ?, ?, ?, ?, ?, 'math', ?, ?, ?)",
                 (eid, lid, ts, kind, eid, f"L{qid}", qid, json.dumps([{"topic_id": t, "weight": w} for t, w in topics]),
                  outcome, quality))
    conn.executemany("INSERT INTO evidence_topic (evidence_id, topic_id, weight) VALUES (?, ?, ?)",
                     [(eid, t, w) for t, w in topics])
    return eid


@pytest.fixture
def lib(tmp_path: Path):
    """200 questions over ten topics (one or two tags each), a third with a ready lesson, some ``same`` pairs and
    ``near`` links; returns ``(store, tags {qid: [(topic, weight)]}, same pairs)``."""
    rnd = random.Random(11)
    db = LibraryDB(tmp_path / "library.db")
    tags: dict[int, list[tuple[str, float]]] = {}
    pairs: list[tuple[int, int]] = []
    with db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, subject, sha, status, created_at, updated_at) "
                     "VALUES (?, '合成卷', 'upload', 'math', 'x', 'ready', ?, ?)", (PAPER, NOW, NOW))
        for i in range(200):
            ready = i % 3 == 0
            cur = conn.execute(
                "INSERT INTO questions (paper_id, ord, label, text, lesson_id, prep, difficulty_est, created_at, "
                "updated_at) VALUES (?, ?, ?, '题', ?, ?, ?, ?, ?)",
                (PAPER, i, str(i + 1), f"les{i}" if ready else None, "ready" if ready else "none",
                 rnd.choice([1, 2, 3]), NOW, NOW))
            qid = cur.lastrowid
            tags[qid] = [(t, round(rnd.choice([0.9, 0.6, 0.4]), 2)) for t in rnd.sample(TOPICS, rnd.choice([1, 2]))]
            conn.executemany("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'rule', ?)",
                             [(qid, t, w) for t, w in tags[qid]])
        qids = sorted(tags)
        weak_qs = [q for q in qids if any(t == WEAK for t, _ in tags[q])]
        for a, b in zip(weak_qs[0:12:2], weak_qs[1:12:2]):  # six same pairs among the weak topic's questions
            pairs.append((a, b))
        for a, b in pairs + [(q, q + 1) for q in qids[100:160:7]]:
            kind = "same" if (a, b) in pairs else "near"
            conn.executemany("INSERT OR IGNORE INTO similar (question_id, other_id, kind, score) VALUES (?, ?, ?, ?)",
                             [(a, b, kind, 0.9), (b, a, kind, 0.9)])
    return LibraryStore(db), tags, pairs


@pytest.fixture
def ldb(tmp_path: Path) -> LearnerDB:
    db = LearnerDB(tmp_path / "learner.db")
    db.ensure()
    return db


def history(conn, lid, tags) -> set[int]:
    """A weak topic (checks mostly revealed), a topic due for review (right long ago), a mastered one (right lately),
    and questions studied in the last 7 days (then the stats are rebuilt); returns those recent questions."""
    by_topic = {t: [q for q, ts in tags.items() if any(x == t for x, _ in ts)] for t in TOPICS}
    one = lambda t: [(t, 1.0)]  # noqa: E731
    for k, q in enumerate(by_topic[WEAK][-4:]):
        add(conn, lid, "check", NOW - 20 * DAY + k * DAY, q, one(WEAK), outcome="reveal" if k else "right",
            quality=0.0 if k else 1.0)
    for k, q in enumerate(by_topic[DUE][-3:]):
        add(conn, lid, "check", NOW - 200 * DAY + k * 3 * DAY, q, one(DUE), outcome="right", quality=1.0)
    for k, q in enumerate(by_topic[MASTERED][-4:]):
        add(conn, lid, "check", NOW - 12 * DAY + k * 3 * DAY, q, one(MASTERED), outcome="right", quality=1.0)
    recent = set(by_topic[WEAK][:6:2]) | set(by_topic[DUE][:2])  # one side of three same pairs among them
    for q in recent:
        add(conn, lid, "study", NOW - 3 * DAY, q, tags[q])
    stats.rebuild(conn, lid, now=NOW)  # what the sink's change hook does after a write
    return recent


def test_recommendations_follow_the_rules(ldb, lib):
    store, tags, pairs = lib
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        recent = history(conn, lid, tags)
        states = {s.topic_id: s.state for s in stats.topic_stats(conn, lid, now=NOW)}
        assert (states[WEAK], states[DUE], states[MASTERED]) == ("weak", "due", "mastered")
        with store.db.connect() as lconn:
            scored = recommend.score_questions(conn, lconn, lid, now=NOW)
        recs = recommend.recommend(conn, store, lid, now=NOW, limit=10, per_lesson=lambda: Cost(amount=1.5, unit="cny"))
        top3 = recommend.recommend(conn, store, lid, now=NOW)
    needy = {WEAK, DUE}
    twins = {a: b for a, b in pairs} | {b: a for a, b in pairs}
    assert len(top3) == 3 and [r.question.id for r in top3] == [r.question.id for r in recs[:3]]
    assert len(recs) == 10
    for r in recs:
        assert needy & {t for t, _ in tags[r.question.id]}, r  # every one has a weak or due topic
        assert r.question.id not in recent and twins.get(r.question.id) not in recent  # nor studied in 7 days
        assert r.reasons and all(len(x) > 0 for x in r.reasons)
        assert (r.estimate is None) == (r.question.prep == "ready")
        if r.estimate is not None:
            assert r.estimate.amount == 1.5
    got = [r.question.id for r in recs]
    assert not any(twins.get(q) in got for q in got)  # one of a same pair at most
    assert [r.score for r in recs] == sorted((r.score for r in recs), reverse=True)
    assert any("检查题 4 次对 1 次" in x for r in recs for x in r.reasons)
    assert any("没复习" in x for r in recs for x in r.reasons)
    # the scored list keeps both twins and ranks a ready lesson first among equal topic needs
    assert {s.question_id for s in scored} >= {q for p in pairs for q in p if q not in recent and twins[q] not in recent}
    for a in scored:
        for b in scored:
            if (a.topics, a.near_of) == (b.topics, b.near_of) and a.ready and not b.ready and \
                    tags[a.question_id] == tags[b.question_id]:
                assert scored.index(a) < scored.index(b) or a.score < b.score


def test_near_question_of_a_wrong_answer_gets_the_bonus_and_says_so(ldb, lib):
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    with store.db.connect() as lconn:
        a, b = lconn.execute("SELECT question_id, other_id FROM similar WHERE kind = 'near' ORDER BY question_id "
                             "LIMIT 1").fetchone()
    with ldb.connect() as conn:
        for k in range(3):
            add(conn, lid, "check", NOW - 30 * DAY + k * DAY, a, tags[a], outcome="reveal", quality=0.0)
        with store.db.connect() as lconn:
            scored = {s.question_id: s for s in recommend.score_questions(conn, lconn, lid, now=NOW)}
        recs = recommend.recommend(conn, store, lid, now=NOW, limit=200)
    assert scored[b].near_of == a
    plain = scored[b].score - recommend.NEAR_BONUS
    assert plain == pytest.approx(sum(v for _, v in scored[b].topics) + (recommend.READY_BONUS if scored[b].ready else 0)
                                  - recommend.DIFFICULTY_PENALTY * abs(
                                      (store.question_detail(b).difficulty or 2) - 1), abs=1e-5)
    rb = next(r for r in recs if r.question.id == b)
    label = store.question_detail(a).label
    assert f"第 {label} 题的变式" in rb.reasons


def test_ready_lesson_breaks_ties(ldb, tmp_path):
    db = LibraryDB(tmp_path / "lib2.db")
    with db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, subject, sha, status, created_at, updated_at) "
                     "VALUES (?, '卷', 'upload', 'math', 'y', 'ready', ?, ?)", (PAPER, NOW, NOW))
        for i, ready in enumerate([False, True, False]):
            q = conn.execute("INSERT INTO questions (paper_id, ord, label, text, lesson_id, prep, difficulty_est, "
                             "created_at, updated_at) VALUES (?, ?, ?, '题', ?, ?, 1, ?, ?)",
                             (PAPER, i, str(i + 1), "les" if ready else None, "ready" if ready else "none", NOW, NOW)
                             ).lastrowid
            conn.execute("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'rule', 0.9)", (q, WEAK))
    store = LibraryStore(db)
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        for k in range(3):
            add(conn, lid, "check", NOW - 30 * DAY + k * DAY, 99, [(WEAK, 1.0)], outcome="reveal", quality=0.0)
        recs = recommend.recommend(conn, store, lid, now=NOW)
        with db.connect() as lconn:
            scored = recommend.score_questions(conn, lconn, lid, now=NOW)
    assert [r.question.label for r in recs] == ["2", "1", "3"]
    assert scored[0].score - scored[1].score == pytest.approx(recommend.READY_BONUS)
    assert scored[1].score == scored[2].score and scored[1].question_id < scored[2].question_id


def test_cold_start_subjects_and_the_route(ldb, lib):
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        assert recommend.recommend(conn, store, lid, now=NOW) == []  # no evidence at all
        q = next(iter(tags))
        add(conn, lid, "study", NOW - 30 * DAY, q, tags[q])
        add(conn, lid, "ask", NOW - 30 * DAY, q, tags[q])
        assert recommend.recommend(conn, store, lid, now=NOW) == []  # evidence, but nothing graded
        history(conn, lid, tags)
        assert recommend.recommend(conn, store, lid, now=NOW, subjects=["physics"]) == []
        assert len(recommend.recommend(conn, store, lid, now=NOW, subjects=["math"])) == 3
        other = insert_learner(conn, "二号")
        conn.execute("UPDATE learners SET profile_json = ? WHERE id = ?", (json.dumps({"subjects": ["physics"]}), other))
        history(conn, other, tags)
        assert recommend.recommend(conn, store, other, now=NOW) == []  # the profile's subjects
    app = FastAPI()
    app.include_router(stats_router(ldb, library=store, clock=lambda: NOW))
    client = TestClient(app)
    got = client.get(f"/api/learners/{lid}/recommend", params={"limit": 2})
    assert got.status_code == 200 and len(got.json()) == 2 and got.json()[0]["reasons"]
    assert got.json()[0]["estimate"] is None  # no queue: no estimate
    assert client.get(f"/api/learners/{other}/recommend").json() == []


def test_primer(ldb, lib):
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    with ldb.connect() as conn:
        target = [q for q, ts in tags.items() if ts[0][0] == WEAK][-1]
        assert primer(conn, store, lid, question_id=target, now=NOW) is None  # no evidence: no card
        assert target not in history(conn, lid, tags)
        before = next(q for q, ts in tags.items() if any(t == WEAK for t, _ in ts) and q != target)
        add(conn, lid, "study", NOW - 6 * DAY, before, tags[before])
        add(conn, lid, "study", NOW - 60, target, tags[target])  # the lesson being opened: not history
        stats.rebuild(conn, lid, now=NOW)
        card = primer(conn, store, lid, question_id=target, now=NOW)
        with store.db.connect() as lconn:
            lesson = lconn.execute("SELECT lesson_id FROM questions WHERE id = ?", (target,)).fetchone()[0]
        by_lesson = primer(conn, store, lid, lesson_id=lesson, now=NOW) if lesson else card
    assert card is not None and 2 <= len(card.lines) <= 4
    assert card.lines[0].startswith("这题考 ")
    assert any(f"『{ltags.topic_name(WEAK)}』的检查题 4 次对 1 次" in x for x in card.lines)
    assert "学过第" in card.lines[-1] and "（同考点）" in card.lines[-1]
    assert by_lesson == card
    app = FastAPI()
    app.include_router(stats_router(ldb, library=store, clock=lambda: NOW))
    client = TestClient(app)
    assert client.get(f"/api/learners/{lid}/primer", params={"question_id": target}).json()["lines"] == card.lines
    assert client.get(f"/api/learners/{lid}/primer", params={"lesson_id": "nope"}).status_code == 204
