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
        st = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW)}
        assert (st[WEAK].state, st[DUE].state, st[MASTERED].state) == ("weak", "due", "mastered")
        # the due topic is known (3 right long ago): a review only; the mastered one is known and not due: no need;
        # the weak one is a gap
        assert recommend.known(st[DUE]) and recommend.review(st[DUE]) > 0 and recommend.gap(st[DUE]) == 0
        assert recommend.known(st[MASTERED]) and recommend.need(st[MASTERED]) == 0
        assert recommend.gap(st[WEAK]) == pytest.approx(1 - st[WEAK].mastery)
        with store.db.connect() as lconn:
            scored = recommend.score_questions(conn, lconn, lid, now=NOW)
            last = recommend.last_topics(conn, lconn, lid, recommend.REVIEW_EVERY - 1)
        recs = recommend.recommend(conn, store, lid, now=NOW, limit=10, per_lesson=lambda: Cost(amount=1.5, unit="cny"))
        top3 = recommend.recommend(conn, store, lid, now=NOW)
        top1 = recommend.recommend(conn, store, lid, now=NOW, limit=1)
    twins = {a: b for a, b in pairs} | {b: a for a, b in pairs}
    assert len(top3) == 3 and [r.question.id for r in top3] == [r.question.id for r in recs[:3]]
    assert [r.question.id for r in top1] == [recs[0].question.id]
    assert len(recs) == 10
    for r in recs:
        assert any(recommend.need(st[t]) > 0 for t, _ in tags[r.question.id] if t in st), r  # serves a need
        assert r.question.id not in recent and twins.get(r.question.id) not in recent  # nor studied in 7 days
        assert r.reasons and all(len(x) > 0 for x in r.reasons)
        assert (r.estimate is None) == (r.question.prep == "ready")
        if r.estimate is not None:
            assert r.estimate.amount == 1.5
    got = [r.question.id for r in recs]
    assert not any(twins.get(q) in got for q in got)  # one of a same pair at most
    # one of the last three lessons was on the known topic: no review is owed, so the list holds at most
    # ceil(n / 3) - 1 review picks in its first n and none leads
    assert DUE in last
    flags = {s.question_id: s.review for s in scored}
    for n in range(1, 11):
        assert sum(flags[q] for q in got[:n]) <= -(-n // 3) - 1
    assert not flags[got[0]]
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


def test_reviews_are_interleaved_at_a_bounded_share(ldb, lib):
    """Weak topics come first; a due review of a known topic leads only when none of the last three lessons was a
    review, so following the top pick gives at most one review in four lessons."""
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    by_topic = {t: [q for q, ts in tags.items() if ts[0][0] == t] for t in TOPICS}
    with ldb.connect() as conn:
        for k, q in enumerate(by_topic[DUE][:3]):  # known (3 right over 3 lessons), long ago: due
            add(conn, lid, "study", NOW - 200 * DAY + k * 3 * DAY, q, [(DUE, 1.0)])
            add(conn, lid, "check", NOW - 200 * DAY + k * 3 * DAY + 60, q, [(DUE, 1.0)], outcome="right", quality=1.0)
        for k, q in enumerate(by_topic[WEAK][:3]):  # weak, studied 10 days ago
            add(conn, lid, "study", NOW - 10 * DAY + k * 60, q, [(WEAK, 1.0)])
            add(conn, lid, "check", NOW - 10 * DAY + k * 60 + 30, q, [(WEAK, 1.0)], outcome="reveal", quality=0.0)
        stats.rebuild(conn, lid, now=NOW)
        st = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW)}
        assert recommend.known(st[DUE]) and st[DUE].state == "due" and st[WEAK].state == "weak"
        # the gap outweighs the review on score, but no review in the last three lessons: the review leads
        first = recommend.recommend(conn, store, lid, now=NOW, limit=3)
        with store.db.connect() as lconn:
            flags = {s.question_id: s.review for s in recommend.score_questions(conn, lconn, lid, now=NOW)}
        assert flags[first[0].question.id] and not any(flags[r.question.id] for r in first[1:])
        assert recommend.REVIEW_WEIGHT * st[DUE].risk < recommend.gap(st[WEAK])
        # after a lesson on the known topic, the next three lessons are learning picks
        add(conn, lid, "study", NOW + 60, first[0].question.id, tags[first[0].question.id])
        stats.rebuild(conn, lid, now=NOW + 120)
        nxt = recommend.recommend(conn, store, lid, now=NOW + 120, limit=3)
        with store.db.connect() as lconn:
            flags = {s.question_id: s.review for s in recommend.score_questions(conn, lconn, lid, now=NOW + 120)}
        assert nxt and not any(flags.get(r.question.id) for r in nxt)


def test_unassessed_topics_are_open_and_known_ones_only_reviewed(ldb, lib):
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    by_topic = {t: [q for q, ts in tags.items() if ts[0][0] == t] for t in TOPICS}
    with ldb.connect() as conn:
        for k, q in enumerate(by_topic[DUE][:3]):
            add(conn, lid, "study", NOW - (3 - k) * DAY, q, [(DUE, 1.0), (TOPICS[5], 0.4)])
            add(conn, lid, "check", NOW - (3 - k) * DAY + 60, q, [(DUE, 1.0)], outcome="right", quality=1.0)
        stats.rebuild(conn, lid, now=NOW)
        st = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW)}
        assert recommend.known(st[DUE]) and recommend.need(st[DUE]) == recommend.review(st[DUE])
        side = st[TOPICS[5]]  # met only as a light tag: no graded row, still open (× 0.6 for thin evidence)
        assert side.graded == 0 and side.state == "ok" and recommend.gap(side) == pytest.approx(
            recommend.FEW_GRADED_FACTOR)
        recs = recommend.recommend(conn, store, lid, now=NOW, limit=10)
    assert recs and all(any(t == TOPICS[5] for t, _ in tags[r.question.id]) for r in recs if st[DUE].state != "due")
    assert any("学过 3 次，还没有检查记录" in x for r in recs for x in r.reasons)


def test_the_last_lessons_topics_are_spaced(ldb, lib):
    """The strongest topics of the last two lessons count half: practice is interleaved, not blocked."""
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    by_topic = {t: [q for q, ts in tags.items() if ts[0][0] == t and len(ts) == 1] for t in TOPICS}
    a, b, c = TOPICS[3], TOPICS[4], TOPICS[6]
    with ldb.connect() as conn:
        for t, quals, start in ((a, (0.0, 0.0), 30), (b, (0.0, 0.6), 28), (c, (1.0, 1.0), 3)):
            for k, ql in enumerate(quals):  # a: gap 1.0, b: a smaller gap, c: known, studied last
                q = by_topic[t][k]
                add(conn, lid, "study", NOW - (start - k) * DAY, q, [(t, 1.0)])
                for j in range(2 if t == c else 1):
                    add(conn, lid, "check", NOW - (start - k) * DAY + 60 * (j + 1), q, [(t, 1.0)],
                        outcome="reveal" if ql == 0 else "right", quality=ql)
        stats.rebuild(conn, lid, now=NOW)
        st = {s.topic_id: s for s in stats.topic_stats(conn, lid, now=NOW)}
        assert recommend.known(st[c]) and recommend.gap(st[a]) > recommend.gap(st[b]) > recommend.SPACED_FACTOR
        with store.db.connect() as lconn:
            before = recommend.score_questions(conn, lconn, lid, now=NOW)
        add(conn, lid, "study", NOW - DAY, by_topic[a][5], [(a, 1.0)])  # a lesson on a just now
        stats.rebuild(conn, lid, now=NOW)
        with store.db.connect() as lconn:
            after = recommend.score_questions(conn, lconn, lid, now=NOW)
    assert before[0].topics[0][0] == a and after[0].topics[0][0] == b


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
    assert any(f"「{ltags.topic_name(WEAK)}」的检查题 4 次对 1 次" in x for x in card.lines)
    assert "学过第" in card.lines[-1] and "（同考点）" in card.lines[-1]
    assert by_lesson == card
    app = FastAPI()
    app.include_router(stats_router(ldb, library=store, clock=lambda: NOW))
    client = TestClient(app)
    assert client.get(f"/api/learners/{lid}/primer", params={"question_id": target}).json()["lines"] == card.lines
    assert client.get(f"/api/learners/{lid}/primer", params={"lesson_id": "nope"}).status_code == 204


def test_lesson_mastery_for_the_scheme_rail(ldb, lib):
    """v1.0 fix (§5.3): every graded topic of the lesson's question mastered → ``all_mastered`` (the page marks the
    recap stanzas); one not mastered, a light tag only, no data, no single question → no marker."""
    store, tags, _ = lib
    lid = ldb.default_learner_id()
    only = next(q for q, ts in tags.items() if {t for t, w in ts if w >= 0.5} == {MASTERED} and q % 3 == 1)  # ready
    mixed = next(q for q, ts in tags.items() if {t for t, w in ts if w >= 0.5} == {MASTERED, WEAK})
    light = next(q for q, ts in tags.items() if all(w < 0.5 for _, w in ts))
    with store.db.connect() as lconn:
        lesson = lconn.execute("SELECT lesson_id FROM questions WHERE id = ?", (only,)).fetchone()[0]
    assert lesson
    app = FastAPI()
    app.include_router(stats_router(ldb, library=store, clock=lambda: NOW))
    client = TestClient(app)
    empty = client.get(f"/api/learners/{lid}/lesson-mastery", params={"lesson_id": lesson}).json()
    assert empty == {"question_id": only, "topics": [MASTERED], "mastered": [], "all_mastered": False}  # no data
    with ldb.connect() as conn:
        history(conn, lid, tags)
    got = client.get(f"/api/learners/{lid}/lesson-mastery", params={"lesson_id": lesson}).json()
    assert got == {"question_id": only, "topics": [MASTERED], "mastered": [MASTERED], "all_mastered": True}
    part = client.get(f"/api/learners/{lid}/lesson-mastery", params={"question_id": mixed}).json()
    assert part["mastered"] == [MASTERED] and set(part["topics"]) == {MASTERED, WEAK} and not part["all_mastered"]
    thin = client.get(f"/api/learners/{lid}/lesson-mastery", params={"question_id": light}).json()
    assert thin == {"question_id": light, "topics": [], "mastered": [], "all_mastered": False}
    for params in ({"lesson_id": "nope"}, {}):
        assert client.get(f"/api/learners/{lid}/lesson-mastery", params=params).json() == {
            "question_id": None, "topics": [], "mastered": [], "all_mastered": False}
    bare = FastAPI()
    bare.include_router(stats_router(ldb, library=None, clock=lambda: NOW))
    assert TestClient(bare).get(f"/api/learners/{lid}/lesson-mastery", params={"question_id": only}).json()[
        "all_mastered"] is False
    assert client.get("/api/learners/lr000000000000/lesson-mastery").status_code == 404
