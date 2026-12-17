"""v1.3 WP13-9: deleting a chat session detaches it from guided learning (``LearningStore.detach_session``).

- A mastery session on a built path: its membership goes, the path (and its outline) stays.
- A session that owned a scratch path (nothing built, no other session): the path goes with it.
- Another learner's session is detached in that learner's rows only.
- A broken learner db does not stop the delete (204, the session is gone).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import LearnerCreate
from tutor.agentic.learning.models import KnowledgePoint, KnowledgeType, LearningModule
from tutor.agentic.learning.service import LearningService
from tutor.agentic.learning.storage import LearningStore
from tutor.learner.db import LearnerDB
from tutor.learner.learners import LearnerService
from tutor.sessions.api import build_session_router
from tutor.sessions.store import SessionStore


class NoLessons:
    def get(self, _id):  # agent sessions need no lesson
        return None


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    learners = LearnerService(LearnerDB(tmp_path / "learner.db"), sessions=sessions)
    learners.db.ensure()
    app = FastAPI()
    app.include_router(build_session_router(sessions, NoLessons(), learners))
    return SimpleNamespace(sessions=sessions, learners=learners, db=tmp_path / "learner.db", client=TestClient(app))


def mastery_session(world: SimpleNamespace, path_id: str, learner: str | None = None) -> str:
    headers = {"X-Learner": learner} if learner else {}
    r = world.client.post("/api/sessions", json={"mode": "mastery", "path_id": path_id}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def build_path(store: LearningStore, path_id: str) -> None:
    module = LearningModule(id="m1", name="线面角", order=0, knowledge_points=[
        KnowledgePoint(id="kp1", name="线面角的定义", type=KnowledgeType.NOTION, module_id="m1")])
    LearningService(store).replace_modules_for_path(path_id, [module])


def test_deleting_a_mastery_session_drops_its_membership_and_keeps_a_built_path(world) -> None:
    store = LearningStore(world.db)
    build_path(store, "topic_built")
    sid = mastery_session(world, "topic_built")
    store.bind_session("topic_built", sid)
    assert store.list_session_ids("topic_built") == [sid]

    assert world.client.delete(f"/api/sessions/{sid}").status_code == 204
    assert world.sessions.get(sid) is None
    assert store.list_session_ids("topic_built") == []
    progress = store.load("topic_built")
    assert progress is not None and [kp.id for m in progress.modules for kp in m.knowledge_points] == ["kp1"]


def test_deleting_the_session_that_owns_a_scratch_path_deletes_the_path(world) -> None:
    store = LearningStore(world.db)
    sid = mastery_session(world, "")
    store.bind_session(sid, sid, owns_path=True)  # a scratch path named after the conversation, nothing built
    assert store.exists(sid)

    assert world.client.delete(f"/api/sessions/{sid}").status_code == 204
    assert not store.exists(sid)


def test_another_learners_session_is_detached_in_their_rows_only(world) -> None:
    other = world.learners.create(LearnerCreate(name="小明")).id
    mine, theirs = LearningStore(world.db), LearningStore(world.db, learner_id=other)
    build_path(mine, "topic_mine")
    build_path(theirs, "topic_theirs")
    my_sid = mastery_session(world, "topic_mine")
    their_sid = mastery_session(world, "topic_theirs", learner=other)
    mine.bind_session("topic_mine", my_sid)
    theirs.bind_session("topic_theirs", their_sid)

    assert world.client.delete(f"/api/sessions/{their_sid}").status_code == 204
    assert theirs.list_session_ids("topic_theirs") == []
    assert mine.list_session_ids("topic_mine") == [my_sid]


def test_a_broken_learner_db_does_not_stop_the_delete(world, monkeypatch, caplog) -> None:
    sid = mastery_session(world, "topic_x")

    def boom(self, session_id, **_kw):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(LearningStore, "detach_session", boom)
    assert world.client.delete(f"/api/sessions/{sid}").status_code == 204
    assert world.sessions.get(sid) is None
    assert any("detaching it from guided learning failed (RuntimeError)" in r.getMessage() for r in caplog.records)


def test_without_learners_the_delete_works_as_before(tmp_path) -> None:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    app = FastAPI()
    app.include_router(build_session_router(sessions, NoLessons()))
    c = TestClient(app)
    sid = c.post("/api/sessions", json={"mode": "chat"}).json()["id"]
    assert c.delete(f"/api/sessions/{sid}").status_code == 204
    assert sessions.get(sid) is None
