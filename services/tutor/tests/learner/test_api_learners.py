"""WP10-A: ``/api/learners``, ``X-Learner`` on ``/api/sessions`` and the app wiring (V10-ARCH §7.4, §8.1, §9.2 item 7)."""

from __future__ import annotations

import logging
import os
import sys
import time
import types

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from contracts import EvidenceAsk
from tutor.app import create_app
from tutor.learner.api import LearnerMount, mount_extras
from tutor.learner.ids import new_evidence_id
from tutor.prep.config import load_settings

NAME, GOAL = "小明同学", "想把立体几何的二面角学扎实"


@pytest.fixture
def app(tmp_path):
    return create_app(load_settings(data_dir=tmp_path / "data", tts="silent"), lambda: None)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def add_question(app, lesson_id: str = "lq0000000001") -> int:
    now = time.time()
    with app.state.library.db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, subject, status, created_at, updated_at) "
                     "VALUES ('pp1', 't', 'upload', 'math', 'ready', ?, ?)", (now, now))
        cur = conn.execute("INSERT INTO questions (paper_id, ord, label, lesson_id, created_at, updated_at) "
                           "VALUES ('pp1', 1, '1', ?, ?, ?)", (lesson_id, now, now))
        qid = cur.lastrowid
        conn.executemany("INSERT INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, ?, ?)",
                         [(qid, "math.solid.dihedral", "rule", 1.0), (qid, "math.solid.perp", "card", 0.5)])
    return qid


def test_learners_crud(client, app, caplog):
    caplog.set_level(logging.DEBUG)
    got = client.get("/api/learners").json()
    assert [(x["name"], x["default"]) for x in got] == [("我", True)]
    default = got[0]["id"]
    lid = client.post("/api/learners", json={"name": NAME}).json()["id"]
    r = client.patch(f"/api/learners/{lid}", json={"profile": {"goal": GOAL, "style": "brief"},
                                                    "settings": {"retention_days": None, "keep_words": False}})
    assert r.status_code == 200
    body = r.json()
    assert body["profile"]["goal"] == GOAL and body["settings"]["retention_days"] is None
    assert body["settings"]["keep_words"] is False and body["prefs"] == {k: None for k in body["prefs"]}
    assert client.delete(f"/api/learners/{default}").json()["detail"]["reason"] == "default"
    assert client.patch("/api/learners/lr000000000000", json={"name": "x"}).status_code == 404
    assert client.post("/api/learners", json={"name": ""}).status_code == 422
    assert NAME not in caplog.text and GOAL not in caplog.text
    assert oct(os.stat(app.state.learners.db.path).st_mode & 0o777) == "0o600"


def test_sessions_are_per_learner(client, app):
    store, learners = app.state.sessions, app.state.learners
    default = learners.default_id()
    lid = client.post("/api/learners", json={"name": "乙"}).json()["id"]
    mine = store.create(None, "题目一")["id"]  # before v1.0: no learner = the default learner
    theirs = store.create(None, "题目二", learner_id=lid)["id"]

    def listed(header=None):
        h = {"X-Learner": header} if header else {}
        return {s["id"] for s in client.get("/api/sessions", headers=h).json()["sessions"]}

    assert listed() == {mine} and listed(default) == {mine} and listed("garbage") == {mine}
    assert listed(lid) == {theirs}
    assert client.delete(f"/api/learners/{lid}?sessions=move").status_code == 204
    assert listed() == {mine, theirs}
    lid2 = client.post("/api/learners", json={"name": "丙"}).json()["id"]
    gone = store.create(None, "题目三", learner_id=lid2)["id"]
    client.delete(f"/api/learners/{lid2}?sessions=delete")
    assert store.get(gone) is None and listed() == {mine, theirs}


def test_evidence_routes(client, app):
    learners = app.state.learners
    seen = []
    learners.on_change.append(seen.append)
    lid = learners.default_id()
    qid = add_question(app)
    r = client.post(f"/api/learners/{lid}/evidence", json={"lesson_id": "lq0000000001", "value": "unsure"})
    assert r.status_code == 200
    item = r.json()
    assert (item["kind"], item["question_id"], item["quality"], item["subject"]) == ("self", qid, 0.2, "math")
    assert [t["topic_id"] for t in item["topics"]] == ["math.solid.perp", "math.solid.dihedral"]  # card over rule
    assert seen[-1].topics == {"math.solid.dihedral", "math.solid.perp"} and seen[-1].graded
    client.post(f"/api/learners/{lid}/evidence", json={"question_id": qid, "value": "known"})
    client.post(f"/api/learners/{lid}/evidence", json={"question_id": 999, "value": "understood"})
    page = client.get(f"/api/learners/{lid}/evidence?limit=2").json()
    assert [i["value"] for i in page["items"]] == ["understood", "known"] and page["next"]
    rest = client.get(f"/api/learners/{lid}/evidence?cursor={page['next']}").json()
    assert [i["value"] for i in rest["items"]] == ["unsure"] and rest["next"] is None
    assert len(client.get(f"/api/learners/{lid}/evidence?topic=math.solid").json()["items"]) == 2
    assert client.delete(f"/api/learners/{lid}/evidence/{item['id']}").status_code == 204
    assert client.delete(f"/api/learners/{lid}/evidence/{item['id']}").status_code == 404
    assert client.post(f"/api/learners/{lid}/evidence/delete", json={"question_id": qid}).json() == {"deleted": 1}
    assert client.post(f"/api/learners/{lid}/evidence/delete", json={}).status_code == 422
    assert seen[-1].deleted and seen[-1].reason == "delete"
    assert client.post(f"/api/learners/{lid}/evidence", json={"value": "known"}).status_code == 422
    client.patch(f"/api/learners/{lid}", json={"settings": {"paused": True}})
    r = client.post(f"/api/learners/{lid}/evidence", json={"question_id": qid, "value": "known"})
    assert (r.status_code, r.json()["detail"]["reason"]) == (409, "paused")


def test_deleting_a_chat_session_forgets_its_words(client, app):
    learners, store = app.state.learners, app.state.sessions
    lid = learners.default_id()
    sid = store.create(None, "题目")["id"]
    learners.write([EvidenceAsk(kind="ask", id=new_evidence_id(), learner_id=lid, ts=1.0, session_id=sid, conn="c",
                                ref="1", turn=1, mode="typed", words="为什么这样作辅助线")])
    assert client.delete(f"/api/sessions/{sid}").status_code == 204
    item = client.get(f"/api/learners/{lid}/evidence?kind=ask").json()["items"][0]
    assert item["words"] is None


def test_mount_extras_takes_what_is_there(app, monkeypatch, caplog):
    mod = types.ModuleType("tutor.learner.fake_extra")

    def build(mount: LearnerMount) -> APIRouter:
        r = APIRouter(prefix="/api/learners")

        @r.get("/{lid}/fake")
        def fake(lid: str) -> dict:
            return {"lid": mount.service.resolve(lid)}

        return r

    mod.build_fake_router = build
    bad = types.ModuleType("tutor.learner.bad_extra")
    bad.build_bad_router = lambda mount: 1 / 0
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    monkeypatch.setitem(sys.modules, bad.__name__, bad)
    target = FastAPI()
    mount = LearnerMount(service=app.state.learners, db=app.state.learners.db)
    got = mount_extras(target, mount, ((mod.__name__, "build_fake_router"), ("tutor.learner.nope", "x"),
                                       (bad.__name__, "build_bad_router")))
    assert got == [mod.__name__] and "bad_extra not mounted (ZeroDivisionError)" in caplog.text
    lid = app.state.learners.default_id()
    assert TestClient(target).get(f"/api/learners/{lid}/fake").json() == {"lid": lid}


def test_a_session_made_by_another_route_takes_the_header(tmp_path):
    """The library's /open makes its session through ``SessionStore.create`` without a learner: the X-Learner header
    of the request names it (``LearnerHeader`` → ``REQUEST_LEARNER`` → ``sessions.learner_of``)."""
    app = create_app(load_settings(data_dir=tmp_path / "data", tts="silent"), lambda: None)

    @app.post("/api/_probe")
    def probe() -> dict:
        return {"id": app.state.sessions.create(None, "题目")["id"]}

    with TestClient(app) as c:
        lid = c.post("/api/learners", json={"name": "乙"}).json()["id"]
        sid = c.post("/api/_probe", headers={"X-Learner": lid}).json()["id"]
        plain = c.post("/api/_probe").json()["id"]
        odd = c.post("/api/_probe", headers={"X-Learner": "garbage"}).json()["id"]
    store, default = app.state.sessions, app.state.learners.default_id()
    assert store.get(sid)["learner_id"] == lid
    assert store.get(plain)["learner_id"] is None and store.get(odd)["learner_id"] == default


def test_the_stats_package_is_mounted_with_its_hooks(app, client):
    """WP10-B's router and hooks when its modules import (skipped while they do not)."""
    pytest.importorskip("tutor.learner.api_stats")
    learners = app.state.learners
    lid = learners.default_id()
    assert learners.fold is not None and learners.on_change
    assert client.get(f"/api/learners/{lid}/topics").status_code == 200
    qid = add_question(app)
    client.post(f"/api/learners/{lid}/evidence", json={"question_id": qid, "value": "unsure"})
    with learners.db.connect() as conn:
        got = {r[0] for r in conn.execute("SELECT topic_id FROM topic_stats WHERE learner_id = ?", (lid,))}
    assert got == {"math.solid.dihedral", "math.solid.perp"}


def test_live_answers_get_the_learner_recall(tmp_path, monkeypatch):
    """v1.0 integration (V10-D §4): ``brain_factory`` gets a ``LearnerRecall`` whose learner comes from the sink."""
    import tutor.app as app_mod
    from tutor.learner.recall import LearnerRecall

    seen: dict = {}
    real = app_mod.brain_factory

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(app_mod, "brain_factory", spy)
    app = create_app(load_settings(data_dir=tmp_path / "data", tts="silent"), lambda: None)
    recall = seen.get("learner")
    assert isinstance(recall, LearnerRecall) and recall.db is app.state.learners.db
    sink = app.state.learner_sink
    sink.study("c9", lesson_id="p01", learner=app.state.learners.default_id(), chat=None, ts=1.0)
    assert recall.who("c9").learner == app.state.learners.default_id()
    sink.close()


def test_a_rating_on_a_shared_lesson_takes_the_question_of_the_learners_session(client, app):
    """v1.0 integration (found by learner.spec.ts on a full stack): one replay lesson used by two questions (a paper's
    and the chat's 「零散题目」) names no single question; the learner's newest session on that lesson does."""
    qid = add_question(app, "lq0000000002")
    now = time.time()
    with app.state.library.db.connect() as conn:
        other = conn.execute("INSERT INTO questions (paper_id, ord, label, lesson_id, created_at, updated_at) "
                             "VALUES ('pp1', 2, '2', 'lq0000000002', ?, ?)", (now, now)).lastrowid
    lid = app.state.learners.default_id()
    rate = lambda: client.post(f"/api/learners/{lid}/evidence", json={"lesson_id": "lq0000000002", "value": "unsure"})  # noqa: E731
    assert rate().json()["question_id"] is None  # no session: ambiguous, kept without a question
    sid = app.state.sessions.create("lq0000000002", "题", question_id=qid)["id"]
    item = rate().json()
    assert item["question_id"] == qid and [t["topic_id"] for t in item["topics"]] == ["math.solid.perp", "math.solid.dihedral"]
    app.state.sessions.set_question(sid, other)
    assert rate().json()["question_id"] == other
    other_learner = client.post("/api/learners", json={"name": "乙"}).json()["id"]
    assert client.post(f"/api/learners/{other_learner}/evidence",
                       json={"lesson_id": "lq0000000002", "value": "unsure"}).json()["question_id"] is None
