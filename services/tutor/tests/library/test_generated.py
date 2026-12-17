"""WP14-2: generated practice questions in the library (docs/V14-ARCH.md §4.5, §6.1, §9.2).

A stored batch is one ``gen`` paper with its questions, options, tags and ``gen_keys``; failed items are counted and
not stored; the answer text is not in the full-text index; the exemplar index never takes a generated question; the
learner's deletion unlinks the batches and keeps the questions; ``near_in_library`` finds the library's
near-duplicates; ``GET /questions/{id}/key`` shows the answer only after the learner has a graded card of it."""

from __future__ import annotations

import json
import time
import uuid

import pytest
from contracts import LearnerCreate
from contracts.library import ImportOptions, QuestionQuery, SplitAnswer, SplitPlan, SplitQuestion
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tutor.agentic.practice_keys import KeyContext, check
from tutor.library import exemplars, generated
from tutor.library.db import LibraryDB
from tutor.library.generated import GenBatch, GenItem, save_batch
from tutor.library.store import LibraryStore
from tutor.sessions.store import SessionStore

Q1 = "已知函数 f(x)=x^2-2x+3，求 f(x) 在区间 [0,3] 上的最小值，并写出取得最小值时 x 的值。"
Q2 = "设集合 A={x | 1<x<3}，B={x | x>2}，求 A 与 B 的交集，用区间表示，并判断 2.5 是否属于交集。"
Q3 = "下列函数中，在区间 (0,+∞) 上单调递增的是哪一个？请从四个选项中选出唯一正确的一项。"


@pytest.fixture
def db(tmp_path):
    return LibraryDB(tmp_path / "library.db")  # the real migrations, 0006_generated (WP14-0) included


@pytest.fixture
def store(db):
    return LibraryStore(db)


def items() -> list[GenItem]:
    return [
        GenItem(text=Q1, up_type="short_answer", answer="2", explanation="配方 (x-1)^2+2，x=1 时取最小值 2",
                verify="1^2-2*1+3 = 2", verified="ok", grader="judge", difficulty="medium"),
        GenItem(text=Q2, up_type="fill_in_blank", answer="(2,3)", explanation="交集是 2<x<3", grader="judge",
                difficulty="easy"),
        GenItem(text=Q3, up_type="choice", answer="C", explanation="一次函数 y=2x+1 递增",
                options=[("A", "y=-x"), ("B", "y=1/x"), ("C", "y=2x+1"), ("D", "y=-x^2")], grader="choice",
                difficulty="hard"),
        GenItem(text="这一题没修好", up_type="written", answer="略", issues=["answer_fails_verify"]),
    ]


def save(store, **kw) -> generated.SavedBatch:
    batch = GenBatch(mode="custom", topic="二次函数的最值与集合的运算综合练习题", topic_ids=["math.func.mono", "nope.unknown"],
                     learner_id=kw.pop("learner_id", "lr000000000001"), session_id="s1", requested=5, failed=1,
                     prompt_sha="abc", model="mock", **kw)
    return save_batch(store, batch, items())


def test_batch_stored_as_one_gen_paper(store, db):
    saved = save(store)
    assert saved.completed == 3 and saved.failed == 2 and len(saved.question_ids) == 3
    with db.connect() as conn:
        paper = conn.execute("SELECT * FROM papers WHERE id = ?", (saved.paper_id,)).fetchone()
        assert paper["source"] == "gen" and paper["status"] == "ready" and paper["subject"] == "math"
        assert paper["title"].startswith("练习 · 二次函数的最值与集合的运算综合练 · ")  # first 16 characters
        qs = conn.execute("SELECT * FROM questions WHERE paper_id = ? ORDER BY ord", (saved.paper_id,)).fetchall()
        assert [q["qtype"] for q in qs] == ["answer", "blank", "choice"]
        assert [q["difficulty_est"] for q in qs] == [2, 1, 3]
        assert all(q["answer_known"] == 0 for q in qs)  # the printed-answer route never shows a generated key
        assert conn.execute("SELECT COUNT(*) FROM answers WHERE question_id IN (?, ?, ?)",
                            saved.question_ids).fetchone()[0] == 0
        opts = conn.execute("SELECT label, text FROM question_opts WHERE question_id = ? ORDER BY label",
                            (qs[2]["id"],)).fetchall()
        assert [(o[0], o[1]) for o in opts] == [("A", "y=-x"), ("B", "y=1/x"), ("C", "y=2x+1"), ("D", "y=-x^2")]
        for q in qs:
            tags = {(t["topic_id"], t["source"]) for t in conn.execute("SELECT * FROM tags WHERE question_id = ?",
                                                                       (q["id"],))}
            assert ("math.func.mono", "model") in tags
            assert not any(t[0] == "nope.unknown" for t in tags)
        keys = generated.keys_of(conn, saved.question_ids)
        b = conn.execute("SELECT * FROM gen_batches WHERE id = ?", (saved.batch_id,)).fetchone()
    assert set(keys) == set(saved.question_ids)
    k1 = keys[saved.question_ids[0]]
    assert (k1.up_type, k1.answer, k1.verified, k1.grader, k1.verify) == ("short_answer", "2", "ok", "judge",
                                                                         "1^2-2*1+3 = 2")
    assert keys[saved.question_ids[2]].answer == "C"
    assert b["paper_id"] == saved.paper_id and b["completed"] == 3 and b["failed"] == 2 and b["requested"] == 5
    assert json.loads(b["topic_ids_json"]) == ["math.func.mono", "nope.unknown"]
    assert generated.read_key(db, saved.question_ids[1]).answer == "(2,3)"
    assert generated.is_generated(db, saved.question_ids[0])
    assert generated.batch_of(db, saved.batch_id)["question_ids"] == saved.question_ids


def test_batch_without_a_good_question_makes_no_paper(store, db):
    bad = [GenItem(text=Q1, up_type="written", answer="x", issues=["duplicate"])]
    saved = save_batch(store, GenBatch(topic="t", requested=1), bad)
    assert saved.paper_id is None and saved.question_ids == [] and saved.failed == 1
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM papers WHERE source = 'gen'").fetchone()[0] == 0
        assert conn.execute("SELECT completed, failed FROM gen_batches WHERE id = ?",
                            (saved.batch_id,)).fetchone()[:] == (0, 1)


def test_answers_are_not_searchable(store, db):
    saved = save_batch(store, GenBatch(topic="t"), [
        GenItem(text=Q1, up_type="short_answer", answer="答案文字甲乙丙", explanation="解析文字丁戊己", grader="model")])
    assert store.search_questions(QuestionQuery(find="答案文字甲乙丙")).total == 0
    assert store.search_questions(QuestionQuery(find="解析文字丁戊己")).total == 0
    found = store.search_questions(QuestionQuery(find="最小值"))
    assert [i.id for i in found.items] == saved.question_ids


def test_summaries_carry_generated_never_the_key(store):
    saved = save(store)
    bid = store.new_batch(ImportOptions()).id
    store.create_paper("pp0000000000aa", title="卷", source="upload", sha="x" * 8, files=[], items=[], bid=bid)
    plain = store.add_question("pp0000000000aa", 0, SplitQuestion(key="q1", label="1", qtype="answer", text=Q2 + "（原卷）",
                                                                  regions=[], confidence=1.0), None, 1)
    detail = store.question_detail(saved.question_ids[0], answer=True)
    dumped = detail.model_dump_json()
    for secret in ("配方", "1^2-2*1+3"):
        assert secret not in dumped
    assert detail.answer is None
    assert detail.generated is True and detail.key_status == "ok"
    assert store.question_detail(saved.question_ids[1]).key_status == "none"
    other = store.question_detail(plain)
    assert other.generated is None and "generated" not in other.model_dump_json()


def test_exemplar_origin_never_a_generated_question(store, db):
    saved = save(store)
    gq = saved.question_ids[0]
    with db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'lsgen0001' WHERE id = ?", (gq,))
        got = exemplars.origin(conn, "lsgen0001")
    assert got is not None and got.source == exemplars.CHAT  # skipped like a chat problem
    # a bank question sharing the lesson stays the problem
    bid = store.new_batch(ImportOptions()).id
    store.create_paper("pp0000000000bb", title="卷", source="upload", sha="y" * 8, files=[], items=[], bid=bid)
    store.save_split(SplitPlan(paper_id="pp0000000000bb", rev=1, author="rule", pages=[], sections=[], questions=[]))
    bank = store.add_question("pp0000000000bb", 0, SplitQuestion(key="q1", label="1", qtype="answer", text=Q1 + "原题",
                                                                 regions=[], confidence=1.0), None, 1)
    with db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'lsgen0001' WHERE id = ?", (bank,))
        got = exemplars.origin(conn, "lsgen0001")
    assert got.source == exemplars.BANK and got.question_id == bank


def test_near_in_library(store, db):
    saved = save(store)
    same = Q1.replace("[0,3]", "[0,4]")
    hit = generated.near_in_library(db, same)
    assert hit is not None and hit[0] == saved.question_ids[0] and hit[1] >= 0.92
    assert generated.near_in_library(db, same, exclude=[saved.question_ids[0]]) is None
    assert generated.near_in_library(db, "已知等差数列的首项为 3，公差为 2，求第 10 项与前 10 项的和。") is None
    # through the key check: the library's near question is a duplicate, an unrelated one is not
    ctx = KeyContext(library_near=lambda t: generated.near_in_library(db, t))
    payload = {"question": same, "correct_answer": "2", "explanation": "e"}
    assert "duplicate" in check(payload, "short_answer", ctx).issues
    payload["question"] = "已知等差数列的首项为 3，公差为 2，求第 10 项的值，并写出通项公式。"
    assert "duplicate" not in check(payload, "short_answer", ctx).issues


def test_key_check_items_store(store, db):
    ok = check({"question": Q2, "correct_answer": "(2,3)", "explanation": "e"}, "fill_in_blank")
    bad = check({"question": Q1, "correct_answer": "略", "explanation": "e"}, "fill_in_blank")
    saved = save_batch(store, GenBatch(topic="t", requested=2), [ok.item(), bad.item()])
    assert saved.completed == 1 and saved.failed == 1
    assert generated.read_key(db, saved.question_ids[0]).grader == "judge"


def test_recent_questions(store, db):
    a = save(store)
    later = save_batch(store, GenBatch(topic="t", session_id="s2"), [GenItem(text=Q2 + "又一道", up_type="written",
                                                                             answer="x")], now=time.time() + 5)
    mine = generated.recent_questions(db, session_id="s1")
    assert [p.question_id for p in mine] == list(reversed(a.question_ids))
    assert mine[0].answer == "C"
    assert [p.question_id for p in generated.recent_questions(db, learner_id="lr000000000001")] == list(
        reversed(a.question_ids))
    assert generated.recent_questions(db, session_id="s2")[0].question_id == later.question_ids[0]
    assert generated.recent_questions(db) == []


def test_deleting_the_learner_unlinks_batches(tmp_path, store, db):
    from tutor.learner.db import LearnerDB
    from tutor.learner.evidence import QuestionLookup
    from tutor.learner.learners import LearnerService

    service = LearnerService(LearnerDB(tmp_path / "learner.db"), QuestionLookup(db))
    lid = service.create(LearnerCreate(name="小明")).id
    saved = save(store, learner_id=lid)
    other = save(store, learner_id="lr0000000000ff")
    service.delete(lid)
    with db.connect() as conn:
        rows = dict(conn.execute("SELECT id, learner_id FROM gen_batches").fetchall())
        assert rows[saved.batch_id] is None and rows[other.batch_id] == "lr0000000000ff"
        assert conn.execute("SELECT COUNT(*) FROM questions WHERE paper_id = ?",
                            (saved.paper_id,)).fetchone()[0] == 3


def test_forget_learner_without_rows(db):
    assert generated.forget_learner(db, "lr000000000009") == 0


# ---------------------------------------------------------------- GET /questions/{id}/key


class _Learners:
    def __init__(self, default: str) -> None:
        self.default = default

    def resolve(self, lid):
        return lid if lid else self.default

    def default_id(self):
        return self.default


@pytest.fixture
def api(tmp_path, db, store):
    from tutor.library.api import LibraryService, build_library_router
    from tutor.prep.store import LessonStore

    sessions = SessionStore(tmp_path / "sessions.db")
    lib = LibraryService(tmp_path, LessonStore(tmp_path / "lessons"), sessions, ingest=None)
    lib.db, lib.store = db, store
    app = FastAPI()
    app.include_router(build_library_router(lib))
    app.state.learners = _Learners("lr0000000000d0")
    return TestClient(app), sessions  # no lifespan: the runner and the ingest stay off


def _graded_card(sessions: SessionStore, qid: int, learner_id: str | None, result: bool = True) -> None:
    sid = uuid.uuid4().hex[:12]
    with sessions.connection() as conn:
        conn.execute("INSERT INTO sessions (id, title, created_at, updated_at, learner_id) VALUES (?, '', ?, ?, ?)",
                     (sid, time.time(), time.time(), learner_id))
    card = {"kind": "practice", "question_id": "p1", "library_question_id": qid}
    if result:
        card["result"] = {"question_id": "p1", "outcome": "wrong", "grader": "judge"}
    sessions.add_message(sid, "tutor", "quiz", "", extra_json=json.dumps({"card": card}))


def test_answer_route_after_done(api, store):
    client, sessions = api
    saved = save(store)
    qid = saved.question_ids[0]
    url = f"/api/library/questions/{qid}"
    got = client.get(url, params={"answer": 1}).json()
    assert got["answer"] is None and got["generated"] is True and got["key_status"] == "ok"
    assert "配方" not in json.dumps(got, ensure_ascii=False)
    _graded_card(sessions, qid, None, result=False)  # posed but not answered yet
    assert client.get(url, params={"answer": 1}).json()["answer"] is None
    _graded_card(sessions, qid, "lr0000000000e1")  # another learner did it
    assert client.get(url, params={"answer": 1}).json()["answer"] is None
    mine = client.get(url, params={"answer": 1}, headers={"X-Learner": "lr0000000000e1"}).json()["answer"]
    assert mine["text"] == "2" and mine["source"] == "gen" and "配方" in mine["explanation"]
    assert client.get(url, headers={"X-Learner": "lr0000000000e1"}).json()["answer"] is None  # only with answer=1
    _graded_card(sessions, qid, None)  # the default learner (sessions without a learner are theirs)
    assert client.get(url, params={"answer": 1}).json()["answer"]["text"] == "2"
    # a choice reads 「C. y=2x+1」
    _graded_card(sessions, saved.question_ids[2], None)
    got = client.get(f"/api/library/questions/{saved.question_ids[2]}", params={"answer": 1}).json()
    assert got["answer"]["text"] == "C. y=2x+1"


def test_printed_answers_unchanged(api, store):
    client, _ = api
    bid = store.new_batch(ImportOptions()).id
    store.create_paper("pp0000000000cc", title="卷", source="upload", sha="z" * 8, files=[], items=[], bid=bid)
    plain = store.add_question("pp0000000000cc", 0, SplitQuestion(
        key="q1", label="1", qtype="answer", text=Q1, regions=[], confidence=1.0,
        answer=SplitAnswer(text="最小值 2", source="inline", lines=[])), None, 1)
    got = client.get(f"/api/library/questions/{plain}", params={"answer": 1}).json()
    assert got["answer"] == {"text": "最小值 2", "source": "inline"} and "generated" not in got
    assert client.get("/api/library/questions/999999").status_code == 404


def test_generated_filters(api, store):
    client, _ = api
    saved = save(store)
    bid = store.new_batch(ImportOptions()).id
    store.create_paper("pp0000000000dd", title="卷", source="upload", sha="w" * 8, files=[], items=[], bid=bid)
    plain = store.add_question("pp0000000000dd", 0, SplitQuestion(key="q1", label="1", qtype="answer", text=Q1 + "原卷",
                                                                  regions=[], confidence=1.0), None, 1)
    got = client.get("/api/library/papers", params={"source": "gen"}).json()
    assert [p["id"] for p in got["items"]] == [saved.paper_id]
    only = client.get("/api/library/questions", params={"generated": "true"}).json()
    assert sorted(i["id"] for i in only["items"]) == sorted(saved.question_ids) and only["total"] == 3
    assert all(i["generated"] for i in only["items"])
    none = client.get("/api/library/questions", params={"generated": "false"}).json()
    assert [i["id"] for i in none["items"]] == [plain]
    found = client.get("/api/library/questions", params={"generated": "true", "find": "最小值"}).json()
    assert [i["id"] for i in found["items"]] == [saved.question_ids[0]]
