"""WP9-F: ``/api/library/topics``, ``PATCH /questions/{id}``, ``GET /questions/{id}/similar`` through the real app
(``tutor.library.api_meta``)."""

from __future__ import annotations

import pytest
from contracts.library import QuestionDetail, SimilarQuestion, SplitPlan, SplitQuestion, TopicNode
from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.library import tags


@pytest.fixture
def app(lib_settings, fake_ingest_cls, data_dir):
    return create_app(lib_settings, lambda: None, ingest=fake_ingest_cls(data_dir).client())


def seed(app, texts, title="数学"):
    store = app.state.library.store
    from contracts.library import ImportOptions

    bid = store.new_batch(ImportOptions()).id
    pid = "pp0000000000a9" if title == "数学" else "pp0000000000b9"
    store.create_paper(pid, title=title, source="upload", sha=pid, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype="answer", text=t, regions=[], confidence=1.0)
          for i, t in enumerate(texts)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, None, 1) for i, q in enumerate(qs)]
    store.finish_paper(pid)
    return ids


def test_topics_tree_with_counts(app):
    with TestClient(app) as c:
        seed(app, ["求二面角A-BC-D的大小。", "求二面角的大小。", "求函数的极值。"])
        roots = [TopicNode.model_validate(n) for n in c.get("/api/library/topics?subject=math").json()]
        assert {n.id for n in roots} >= {"math.solid", "math.deriv"}
        solid = next(n for n in roots if n.id == "math.solid")
        assert solid.count == 2 and next(ch for ch in solid.children if ch.id == "math.solid.dihedral").count == 2
        assert next(n for n in roots if n.id == "math.func").count == 0
        assert next(ch for ch in solid.children if ch.id == "math.solid.dihedral").kinds == ["solid3d"]
        allroots = c.get("/api/library/topics").json()
        assert {n["id"].split(".")[0] for n in allroots} == {"math", "physics", "chem", "bio"}
        assert c.get("/api/library/topics?subject=chinese").json() == []


def test_patch_difficulty_qtype_and_tags(app):
    with TestClient(app) as c:
        ids = seed(app, ["求二面角A-BC-D的大小。"])
        qid = ids[0]
        d = QuestionDetail.model_validate(c.get(f"/api/library/questions/{qid}").json())
        assert d.difficulty_set is False and d.topics[0].id == "math.solid.dihedral"
        r = c.patch(f"/api/library/questions/{qid}", json={"difficulty": 3, "qtype": "blank",
                                                          "tags_add": ["math.solid.dist"],
                                                          "tags_remove": ["math.solid.dihedral"]})
        assert r.status_code == 200, r.text
        d = QuestionDetail.model_validate(r.json())
        assert (d.difficulty, d.difficulty_set, d.qtype) == (3, True, "blank")
        assert [(t.id, t.source) for t in d.topics] == [("math.solid.dist", "user")]
        assert d.same == [] and d.near == []
        # unset fields stay; null clears the user's difficulty
        r = c.patch(f"/api/library/questions/{qid}", json={"difficulty": None})
        d = QuestionDetail.model_validate(r.json())
        assert d.difficulty_set is False and d.qtype == "blank" and [t.id for t in d.topics] == ["math.solid.dist"]
        # the search sees the new tag, not the removed one
        found = c.get("/api/library/questions", params={"topic": "math.solid.dist"}).json()
        assert [i["id"] for i in found["items"]] == [qid]
        assert c.get("/api/library/questions", params={"topic": "math.solid.dihedral"}).json()["items"] == []


def test_patch_errors(app):
    with TestClient(app) as c:
        (qid,) = seed(app, ["求二面角。"])
        assert c.patch("/api/library/questions/9999", json={"difficulty": 2}).status_code == 404
        assert c.patch(f"/api/library/questions/{qid}", json={"qtype": None}).status_code == 422
        assert c.patch(f"/api/library/questions/{qid}", json={"difficulty": 5}).status_code == 422
        r = c.patch(f"/api/library/questions/{qid}", json={"difficulty": 1, "tags_add": ["math.nope"]})
        assert r.status_code == 422 and r.json()["detail"]["reason"] == "unknown_topic"
        d = QuestionDetail.model_validate(c.get(f"/api/library/questions/{qid}").json())
        assert d.difficulty_set is False  # the whole patch was refused


def test_similar_list(app):
    text = "已知基因型为Aa的个体与基因型为Aa的个体杂交，求后代中基因型为aa的个体的概率是多少，并说明理由。"
    with TestClient(app) as c:
        (a,) = seed(app, [text], title="数学")
        (b,) = seed(app, [text.replace("Aa", "aa", 1)], title="生物")
        got = [SimilarQuestion.model_validate(x) for x in c.get(f"/api/library/questions/{b}/similar").json()]
        assert [(s.id, s.kind) for s in got] == [(a, "near")] and got[0].diff
        assert c.get("/api/library/questions/9999/similar").status_code == 404
        r = c.patch(f"/api/library/questions/{b}", json={"difficulty": 2})
        assert [n["id"] for n in r.json()["near"]] == [a]


def test_get_question_fills_same_and_near(app):
    text = "已知基因型为Aa的个体与基因型为Aa的个体杂交，求后代中基因型为aa的个体的概率是多少，并说明理由。"
    with TestClient(app) as c:
        (a,) = seed(app, [text], title="数学")
        (b,) = seed(app, [text.replace("Aa", "aa", 1)], title="生物")
        d = QuestionDetail.model_validate(c.get(f"/api/library/questions/{b}").json())
        assert [n.id for n in d.near] == [a] and d.same == []


def test_finish_paper_guesses_subject_from_question_text(app):
    qs = ["已知函数f(x)=x^2-2x+3，求f(x)在区间[0,3]上的最大值与最小值，并求导数f'(x)的零点。",
          "已知等差数列{a_n}的首项a_1=2，公差d=3，求通项公式并求前n项和S_n的最小值。",
          "在三角形ABC中，sinA=3/5，求cosB的值，并用正弦定理求边长之比。"]
    with TestClient(app) as c:
        seed(app, qs, title="期中练习")
        paper = c.get("/api/library/papers").json()["items"][0]
        assert paper["meta"]["subject"] == "math"


def test_probe_returns_the_questions_of_one_photo_and_stores_no_paper(app, make_photo, data_dir):
    page = {"questions": [{"label": "1", "text": "1.已知集合A={1,2}，求A的子集个数"},
                          {"label": "2", "text": "2.函数f(x)=x^2的最小值"}, {"label": "3", "text": "3.解方程"}]}
    with TestClient(app) as c:
        r = c.post("/api/library/probe", files={"file": ("a.png", make_photo(page), "image/png")})
        assert r.status_code == 200, r.text
        got = r.json()
        assert [q["label"] for q in got["questions"]] == ["1", "2", "3"] and got["pages"] == 1
        assert all(q["material_id"] and q["thumb"] == f"/api/materials/{q['material_id']}/pages/0.png"
                   for q in got["questions"])
        assert c.get("/api/library/papers").json()["items"] == []  # no paper, no batch
        assert not list((data_dir / "papers").glob("*"))
        assert c.post("/api/library/probe", files={"file": ("a.pdf", b"%PDF-1.7\n", "application/pdf")}).status_code == 422
        assert c.post("/api/library/probe", files={"file": ("a.txt", b"plain words", "text/plain")}).status_code == 422
