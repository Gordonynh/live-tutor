# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_api_endpoints.py, DeepTutor 1.6.15. Routes under /api/mastery/topics/{pid}
# instead of /api/mastery-paths/progress/{book_id}; topic sources, books, notebooks, reading and the websocket cut;
# added: library topics, learner scope, export / delete / reset, the scripted mastery turn.
"""WP13-7 (docs/V13-ARCH.md §3.2, §4.3, §4.5, §4.7, §9.2): the guided-learning REST routes, the seams installed for
turns, and the learner export / delete / reset of the guided-learning tables.

Each route kept from upstream has the case its upstream test had. The scripted mastery turn at the end runs the real
mastery loop through ``TurnHub`` with ``FakeChatClient``: an outline turn builds the route, a study turn poses a
value question, the answer is graded by the kernel and becomes learner evidence under library topics, and an open
answer is graded by the aux (``task``) model, charged to the ``mastery`` scope.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Cost, LearnerCreate, TurnCreate
from tutor.agentic import mastery_wiring as wiring
from tutor.agentic.api.mastery import MasteryApi, build_mastery_router
from tutor.agentic.learning import grading, seams
from tutor.agentic.learning.models import (KnowledgePoint, KnowledgeType, LearningModule, LearningProgress,
                                           PendingQuestion, QuizAttempt)
from tutor.agentic.learning.scheduler import SpacedRepetitionScheduler
from tutor.agentic.learning.service import LearningService
from tutor.agentic.learning.storage import LearningStore
from tutor.learner.db import LearnerDB
from tutor.learner.export import export_learner, import_learner
from tutor.learner.learners import LearnerService
from tutor.sessions.store import SessionStore
from tutor.testing.agent_script import FakeChatClient, Round

API = "/api/mastery/topics"


# ---------------------------------------------------------------- fixtures


class FakeSpend:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, float]] = []

    def agent_total(self, unit: str) -> float:
        return 0.0

    def agent_cap(self, unit: str) -> Cost:
        return Cost(amount=3.0, unit=unit)  # type: ignore[arg-type]

    def add(self, scope: str, ref: str, cost: Cost) -> None:
        self.rows.append((scope, ref, cost.unit, cost.amount))


@pytest.fixture(autouse=True)
def _seams():
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    def clear() -> None:
        seams.configure_learner_db(None)
        seams.set_session_store(None)
        seams.set_aux_completion(None)
        seams.set_assessment_sink(None)
        grading.set_value_judge(None)
        grading.set_quiz_verifier(None)
        reset_tool_registry()

    clear()
    get_prompt_manager().clear_cache()
    yield
    clear()


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    learners = LearnerService(LearnerDB(tmp_path / "learner.db"), sessions=sessions)
    learners.db.ensure()
    spend = FakeSpend()
    aux_rounds: list[str] = []
    aux_client = FakeChatClient(lambda req: Round(text=aux_rounds.pop(0) if aux_rounds else "{}"))
    targets: dict[str, Any] = {"task": SimpleNamespace(client=aux_client, model="t-1", price=None)}
    turns = wiring.install(learners=learners, sessions=sessions, resolve=lambda role: targets.get(role), spend=spend)
    who: dict[str, str | None] = {"lid": None}
    app = FastAPI()
    app.include_router(build_mastery_router(MasteryApi(learners, sessions, turns,
                                                       learner_of_request=lambda: who["lid"])))
    return SimpleNamespace(sessions=sessions, learners=learners, spend=spend, aux=aux_client, aux_rounds=aux_rounds,
                           targets=targets, turns=turns, who=who, client=TestClient(app), db=tmp_path / "learner.db")


@pytest.fixture
def client(world) -> TestClient:
    return world.client


def store_of(world: SimpleNamespace, lid: str | None = None) -> LearningStore:
    return LearningStore(world.db, learner_id=lid)


def _module(module_id: str = "m1", kp_id: str = "kp1") -> dict[str, Any]:
    return {"id": module_id, "name": module_id.upper(), "order": 0,
            "knowledge_points": [{"id": kp_id, "name": kp_id.upper(), "type": "notion", "module_id": module_id}]}


def built(world: SimpleNamespace, path_id: str, *modules: dict[str, Any]) -> LearningStore:
    """A path with an outline written straight through the engine (upstream used the book route for this)."""
    store = store_of(world)
    parsed = [LearningModule(**{**m, "knowledge_points": [KnowledgePoint(**kp) for kp in m["knowledge_points"]]})
              for m in (modules or (_module(),))]
    LearningService(store).replace_modules_for_path(path_id, parsed)
    return store


def create(client: TestClient, **body: Any) -> dict[str, Any]:
    body.setdefault("goal", "学会这一块")
    response = client.post(API, json=body)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- review settings


def test_path_retention_setting_persists_and_reschedules_review(world, client) -> None:
    store = store_of(world)
    progress = LearningProgress(book_id="srs-path", name="SRS path")
    progress.knowledge_types["kp1"] = KnowledgeType.NOTION
    state = SpacedRepetitionScheduler().get_initial_state(KnowledgeType.NOTION, now=time.time())
    state.last_review_at = time.time()
    state.next_review_at = state.last_review_at + 4 * 86400
    progress.repetition_states["kp1"] = state
    store.save(progress)
    old_due = state.next_review_at

    response = client.put(f"{API}/srs-path/review-settings", json={"desired_retention": 0.97})

    assert response.status_code == 200, response.text
    assert response.json()["review_settings"] == {"desired_retention": 0.97, "scope": "path"}
    reloaded = store_of(world).load("srs-path")
    assert reloaded.desired_retention == 0.97
    assert reloaded.repetition_states["kp1"].desired_retention == 0.97
    assert reloaded.repetition_states["kp1"].next_review_at < old_due
    assert client.get(f"{API}/srs-path/review-settings").json() == {"desired_retention": 0.97, "scope": "path"}


@pytest.mark.parametrize("invalid", [0.5, 1.0, "NaN"])
def test_path_retention_setting_rejects_invalid_values(world, client, invalid) -> None:
    store = store_of(world)
    store.save(LearningProgress(book_id="srs-path"))
    assert client.put(f"{API}/srs-path/review-settings", json={"desired_retention": invalid}).status_code == 422
    assert store.load("srs-path").desired_retention == 0.9


def test_path_retention_setting_requires_existing_path(client) -> None:
    assert client.put(f"{API}/missing/review-settings", json={"desired_retention": 0.92}).status_code == 404


# ---------------------------------------------------------------- topics: list, create, map


def test_list_empty_then_created_topics(client) -> None:
    assert client.get(API).json() == {"topics": []}
    topic = create(client, name="线性代数", modules=[_module()])
    listed = client.get(API).json()["topics"]
    assert [t["path_id"] for t in listed] == [topic["path_id"]]
    assert listed[0]["name"] == "线性代数" and listed[0]["map"]["counts"]["total"] == 1
    assert client.get(f"{API}/index").json()["topics"] == [
        {"path_id": topic["path_id"], "name": "线性代数", "emoji": "🧭", "topic_id": None}]


def test_topic_relations_round_trip_through_create_and_reorder_edit(client) -> None:
    created = create(client, name="Structured route", goal="Keep objective provenance", modules=[
        {"name": "Region", "knowledge_points": [
            {"client_ref": "first", "name": "First objective"},
            {"client_ref": "second", "name": "Second objective", "prerequisite_refs": ["first"]}]}])
    module = created["map"]["modules"][0]
    first, second = module["knowledge_points"]
    assert second["prerequisite_ids"] == [first["id"]]

    response = client.put(f"{API}/{created['path_id']}/map", json={"modules": [{
        "id": module["id"], "name": "Reordered region", "knowledge_points": [
            {"id": second["id"], "name": "Second objective, renamed", "type": second["type"],
             "module_id": module["id"], "prerequisite_ids": second["prerequisite_ids"]},
            {"id": first["id"], "name": first["name"], "type": first["type"], "module_id": module["id"],
             "prerequisite_ids": first["prerequisite_ids"]}]}]})

    assert response.status_code == 200, response.text
    edited = response.json()["map"]["modules"][0]["knowledge_points"]
    # a renamed objective gets a fresh identity, so earlier evidence cannot follow a changed target
    assert edited[0]["id"] != second["id"] and edited[1]["id"] == first["id"]
    assert edited[0]["name"] == "Second objective, renamed"
    assert edited[0]["prerequisite_ids"] == [first["id"]]


def test_edit_topic_map_preserves_reordered_evidence_by_entity_id(world, client) -> None:
    created = create(client, name="Stable route", goal="Keep evidence attached", modules=[
        {"id": "draft-module", "name": "Region", "knowledge_points": [
            {"id": "draft-a", "name": "First objective"}, {"id": "draft-b", "name": "Second objective"},
            {"id": "draft-c", "name": "Third objective"}]}])
    path_id = created["path_id"]
    first_id, deleted_id, third_id = [p["id"] for p in created["map"]["modules"][0]["knowledge_points"]]
    store = store_of(world)

    def add_evidence(tx) -> None:
        tx.progress.mastery_levels.update({first_id: 0.2, deleted_id: 0.6, third_id: 0.9})
        tx.progress.quiz_attempts.extend([
            QuizAttempt(question_id="deleted-evidence", knowledge_point_id=deleted_id, is_correct=True),
            QuizAttempt(question_id="third-evidence", knowledge_point_id=third_id, is_correct=False)])
        tx.touch()

    store.mutate(path_id, add_evidence)
    response = client.put(f"{API}/{path_id}/map", json={"modules": [{
        "id": created["map"]["modules"][0]["id"], "name": "Renamed region", "knowledge_points": [
            {"id": third_id, "name": "Third objective"}, {"id": first_id, "name": "First objective"}]}]})

    assert response.status_code == 200, response.text
    assert [p["id"] for p in response.json()["map"]["modules"][0]["knowledge_points"]] == [third_id, first_id]
    progress = store.load(path_id)
    assert progress.mastery_levels == {first_id: 0.2, third_id: 0.9}
    assert [a.question_id for a in progress.quiz_attempts] == ["third-evidence"]


def _legacy(world: SimpleNamespace) -> tuple[LearningModule, LearningStore]:
    module = LearningModule(id="legacy-module", name="Legacy region", order=0, knowledge_points=[
        KnowledgePoint(id=f"legacy-kp-{i}", name=f"Objective {i}", type=KnowledgeType.NOTION, module_id="legacy-module")
        for i in range(8)])
    store = store_of(world)
    return module, store


def test_edit_legacy_topic_map_preserves_all_objectives_and_evidence(world, client) -> None:
    module, store = _legacy(world)
    progress = LearningProgress(book_id="legacy-path", name="Legacy route", modules=[module])
    last_id = module.knowledge_points[-1].id
    progress.mastery_levels[last_id] = 0.9
    progress.quiz_attempts.append(QuizAttempt(question_id="legacy-evidence", knowledge_point_id=last_id,
                                              module_id=module.id, is_correct=True))
    store.save(progress)
    edited = module.model_dump(mode="json")
    edited["knowledge_points"][0]["type"] = "memory"
    edited["knowledge_points"].reverse()

    response = client.put(f"{API}/legacy-path/map", json={"modules": [edited]})

    assert response.status_code == 200, response.text
    points = store.load("legacy-path").modules[0].knowledge_points
    assert [p.id for p in points[:-1]] == [p.id for p in reversed(module.knowledge_points[1:])]
    assert points[-1].id != module.knowledge_points[0].id and points[-1].type == KnowledgeType.MEMORY
    reloaded = store.load("legacy-path")
    assert reloaded.mastery_levels[last_id] == 0.9
    assert [a.question_id for a in reloaded.quiz_attempts] == ["legacy-evidence"]


def test_edit_legacy_topic_map_cannot_add_a_ninth_objective(world, client) -> None:
    module, store = _legacy(world)
    store.save(LearningProgress(book_id="legacy-path", modules=[module]))
    edited = module.model_dump(mode="json")
    edited["knowledge_points"].append({"name": "New objective", "type": "notion"})
    assert client.put(f"{API}/legacy-path/map", json={"modules": [edited]}).status_code == 422
    assert len(store.load("legacy-path").modules[0].knowledge_points) == 8


def test_edit_topic_map_rejects_empty_region_instead_of_silently_dropping_it(client) -> None:
    created = create(client, name="Strict route", modules=[_module()])
    response = client.put(f"{API}/{created['path_id']}/map",
                          json={"modules": [{"id": "m1", "name": "Empty", "knowledge_points": []}]})
    assert response.status_code == 422
    assert "at least one waypoint" in response.json()["detail"]


def test_confirm_topic_returns_map_and_metadata(client) -> None:
    topic = create(client, name="空间角", goal="会求线面角和二面角", description="从定义到向量法", emoji="🗺️",
                   modules=[_module("draft_m0", "draft_kp0")])
    assert topic["path_id"].startswith("topic_") and topic["name"] == "空间角"
    assert topic["metadata"]["goal"] == "会求线面角和二面角" and topic["metadata"]["emoji"] == "🗺️"
    assert topic["map"]["counts"]["total"] == 1
    assert [t["path_id"] for t in client.get(API).json()["topics"]] == [topic["path_id"]]


def test_a_goal_without_a_name_is_named_by_the_task_model_or_its_opening_clause(world, client) -> None:
    world.aux_rounds.append("空间角")
    assert create(client, goal="我想把立体几何里求角的题都弄会。还有距离")["name"] == "空间角"
    world.targets.pop("task")
    assert create(client, goal="我想把立体几何里求角的题都弄会。还有距离")["name"] == "我想把立体几何里求角的题都弄会"
    assert ("mastery", "draft", "wtok", 0.0) not in world.spend.rows
    assert [r[0] for r in world.spend.rows] == ["mastery"]  # the naming call, charged to guided learning


def test_topic_atlas_excludes_archived_topics(world, client) -> None:
    active = create(client, name="Active route", modules=[_module("am", "ap")])
    archived = create(client, name="Archived route", modules=[_module("xm", "xp")])
    store = store_of(world)
    topic = store.get_topic(archived["path_id"])
    topic.metadata.status = "archived"
    store.put_topic(topic.metadata, [])
    assert [t["path_id"] for t in client.get(API).json()["topics"]] == [active["path_id"]]


def test_learner_override_advances_with_provenance(client) -> None:
    created = create(client, name="Physics", modules=[_module()])
    kp_id = created["map"]["modules"][0]["knowledge_points"][0]["id"]
    response = client.post(f"{API}/{created['path_id']}/objectives/{kp_id}/override",
                           json={"mastered": True, "remark": "以前学过"})
    assert response.status_code == 200, response.text
    waypoint = response.json()["map"]["modules"][0]["knowledge_points"][0]
    assert waypoint["status"] == "mastered" and waypoint["mastery_source"] == "learner"
    assert waypoint["override_remark"] == "以前学过"
    assert client.post(f"{API}/{created['path_id']}/objectives/nope/override",
                       json={"mastered": True}).status_code == 404


def test_draft_from_a_library_topic_without_persisting(world, client) -> None:
    world.aux_rounds.append(json.dumps({"description": "从定义到向量法", "modules": [
        {"name": "定义与作法", "objective": "能作出二面角的平面角", "knowledge_points": [
            {"name": "二面角的平面角", "type": "notion"}, {"name": "三垂线法作平面角", "type": "procedure"}]},
        {"name": "x", "knowledge_points": "bad"}]}, ensure_ascii=False))
    response = client.post(f"{API}/draft", json={"topic_id": "math.solid.dihedral"})
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["topic_id"] == "math.solid.dihedral" and draft["modules"][0]["name"] == "定义与作法"
    assert draft["discarded_module_count"] == 1
    assert client.get(API).json()["topics"] == []
    [request] = world.aux.calls
    assert "二面角" in request.messages[0].text  # the topic travels in the prompt
    assert client.post(f"{API}/draft", json={"topic_id": "math.nope"}).status_code == 404
    world.targets.pop("task")
    assert client.post(f"{API}/draft", json={"goal": "二面角"}).status_code == 503


# ---------------------------------------------------------------- the library topic tree


def test_a_path_from_a_library_topic_and_its_session(world, client) -> None:
    out = client.post(f"{API}/from-library", json={"topic_id": "math.solid.dihedral"}).json()
    topic, sid = out["topic"], out["session_id"]
    assert out["created"] and topic["name"] == "二面角" and topic["metadata"]["topic_id"] == "math.solid.dihedral"
    assert topic["metadata"]["goal"] == "学会「二面角」" and topic["map"]["counts"]["total"] == 0
    session = world.sessions.get(sid)
    assert session["mode"] == "mastery" and session["path_id"] == topic["path_id"]
    assert world.turns.seam.preferences(sid)["mastery_session_mode"] == "outline"
    again = client.post(f"{API}/from-library", json={"topic_id": "math.solid.dihedral"}).json()
    assert not again["created"] and again["topic"]["path_id"] == topic["path_id"] and again["session_id"] == sid
    assert client.get(f"{API}/by-library/math.solid.dihedral").json() == {"path_id": topic["path_id"]}
    fresh = client.post(f"{API}/from-library", json={"topic_id": "math.solid.dihedral", "fresh": True}).json()
    assert fresh["created"] and fresh["topic"]["path_id"] != topic["path_id"]
    assert client.post(f"{API}/from-library", json={"topic_id": "math.nope"}).status_code == 404
    assert client.post(f"{API}/from-library", json={"topic_id": "../x"}).status_code == 400


def test_knowledge_points_get_rule_tags_inside_the_library_topic(world, client) -> None:
    topic = create(client, topic_id="math.solid", modules=[
        {"name": "空间的角", "knowledge_points": [{"name": "二面角的平面角"}, {"name": "直线与平面所成的角"}]},
        {"name": "综合", "knowledge_points": [{"name": "读懂题意"}]}])
    tags = topic["metadata"]["rule_tags"]
    points = [kp["id"] for m in topic["map"]["modules"] for kp in m["knowledge_points"]]
    assert "math.solid.dihedral" in tags[points[0]] and "math.solid.line_plane" in tags[points[1]]
    assert tags[points[2]] == ["math.solid"]  # nothing matched inside the topic: the topic itself
    assert all(t.startswith("math.solid") for ids in tags.values() for t in ids)
    leaf = create(client, topic_id="math.solid.dihedral", modules=[_module()])
    assert list(leaf["metadata"]["rule_tags"].values()) == [["math.solid.dihedral"]]


# ---------------------------------------------------------------- sessions and modes


def test_topic_sessions_include_message_count_and_latest_preview(world, client) -> None:
    created = create(client, name="Calculus", modules=[_module()])
    sid = world.sessions.create(None, None, None, "极限", mode="mastery", path_id=created["path_id"])["id"]
    world.sessions.add_message(sid, "user", "chat", "什么是极限")
    world.sessions.add_message(sid, "tutor", "reply", "看局部的斜率。")
    store_of(world).bind_session(created["path_id"], sid)
    world.turns.seam.set_preferences(sid, {"pinned": True})

    rows = client.get(f"{API}/{created['path_id']}/sessions").json()["sessions"]

    assert rows == [{"session_id": sid, "title": "极限", "created_at": rows[0]["created_at"],
                     "updated_at": rows[0]["updated_at"], "status": "idle", "active_turn_id": "",
                     "message_count": 2, "last_message": "看局部的斜率。", "pinned": True, "archived": False,
                     "has_pending_question": False}]
    assert client.get(f"{API}/missing/sessions").status_code == 404


def test_pending_question_exposes_its_owning_session(world, client) -> None:
    created = create(client, name="Calculus", modules=[_module()])
    path_id = created["path_id"]
    kp_id = created["map"]["modules"][0]["knowledge_points"][0]["id"]
    older = world.sessions.create(None, None, None, "older", mode="mastery")["id"]
    newer = world.sessions.create(None, None, None, "newer", mode="mastery")["id"]
    store = store_of(world)
    store.bind_session(path_id, older)
    store.bind_session(path_id, newer)
    with world.sessions.connection() as conn:
        conn.execute("UPDATE sessions SET updated_at = updated_at + 5 WHERE id = ?", (newer,))
    LearningService(store).register_question(path_id, PendingQuestion(
        question_id="q1", knowledge_point_id=kp_id, module_id=created["map"]["modules"][0]["id"],
        prompt="Explain the derivative", expected_answer="rate of change"), session_id=older)

    topic = client.get(f"{API}/{path_id}").json()
    rows = client.get(f"{API}/{path_id}/sessions").json()["sessions"]

    assert topic["next"]["action"] == "answer_pending" and topic["next"]["session_id"] == older
    assert [r["session_id"] for r in rows] == [newer, older]
    assert [r["has_pending_question"] for r in rows] == [False, True]
    assert "rate of change" not in json.dumps(topic) + json.dumps(rows)


def test_the_mode_buttons_follow_the_tutors_admission_rule(world, client) -> None:
    empty = create(client, name="新路径")
    sid = world.sessions.create(None, None, None, "导学", mode="mastery", path_id=empty["path_id"])["id"]
    url = f"{API}/{empty['path_id']}/sessions/{sid}/mode"
    assert client.put(url, json={"mode": "study"}).status_code == 409  # nothing to study without an outline
    assert client.put(url, json={"mode": "learn"}).json() == {"detail": "no_outline"}
    assert client.put(url, json={"mode": "review"}).json() == {"session_id": sid, "mode": "review", "stage": "review"}
    assert client.put(url, json={"mode": "lecture"}).status_code == 422
    built_path = create(client, name="有大纲", modules=[_module()])
    assert client.put(f"{API}/{built_path['path_id']}/sessions/{sid}/mode", json={"mode": "learn"}).json() == {
        "session_id": sid, "mode": "study", "stage": "learn"}
    assert world.turns.seam.preferences(sid)["mastery_session_mode"] == "study"
    chat = world.sessions.create(None, None, None, "新对话", mode="chat")["id"]
    assert client.put(f"{API}/{built_path['path_id']}/sessions/{chat}/mode", json={"mode": "study"}).status_code == 409
    assert client.put(f"{API}/{built_path['path_id']}/sessions/s000000000000/mode",
                      json={"mode": "study"}).status_code == 404


# ---------------------------------------------------------------- progress, events, outline, reviews


def test_concurrent_mutation_of_a_tutored_path_returns_conflict(world, client) -> None:
    created = create(client, name="Busy", modules=[_module()])
    store = store_of(world)
    store.acquire_path_lease(created["path_id"], "s1", "t-running", bind_session=False)
    try:
        assert client.post(f"{API}/{created['path_id']}/redo").json() == {"detail": "path_busy"}
        assert client.patch(f"{API}/{created['path_id']}", json={"name": "x"}).status_code == 409
    finally:
        store.release_path_lease(created["path_id"], turn_id="t-running")
    assert client.post(f"{API}/{created['path_id']}/redo").status_code == 200


def test_a_lease_left_by_an_earlier_process_does_not_block(world, client, monkeypatch) -> None:
    created = create(client, name="Stale", modules=[_module()])
    store_of(world).acquire_path_lease(created["path_id"], "s1", "t-dead", bind_session=False)
    monkeypatch.setattr(wiring, "PROCESS_START", time.time() + 1)
    monkeypatch.setattr(wiring, "_stale_cleared", set())
    assert client.post(f"{API}/{created['path_id']}/redo").status_code == 200


def test_get_progress_missing_path_returns_404_without_creating(world, client) -> None:
    assert client.get(f"{API}/newbook/progress").status_code == 404
    assert store_of(world).exists("newbook") is False


def test_get_progress_starts_at_the_diagnostic_stage(world, client) -> None:
    built(world, "init_stage")
    progress = client.get(f"{API}/init_stage/progress").json()
    assert progress["current_stage"] == "diagnostic" and progress["current_module_id"] == "m1"


def test_get_progress_invalid_id_returns_400(client) -> None:
    assert client.get(f"{API}/a\\b/progress").status_code == 400


def test_get_progress_redacts_pending_answer_key(world, client) -> None:
    store = built(world, "redacted")
    progress = store.load("redacted")
    progress.pending_question = PendingQuestion(question_id="question-1", knowledge_point_id="kp1", module_id="m1",
                                                prompt="Secret answer?", expected_answer="do-not-expose")
    store.save(progress)
    response = client.get(f"{API}/redacted/progress")
    assert response.json()["pending_question"]["question_id"] == "question-1"
    assert "expected_answer" not in response.text and "do-not-expose" not in response.text


def test_events_support_incremental_revision_replay(world, client) -> None:
    built(world, "eventbook")
    revision = store_of(world).load("eventbook").version
    events = client.get(f"{API}/eventbook/events").json()["events"]
    assert [e["event_type"] for e in events] == ["path.created", "path.modules_replaced"]
    assert client.get(f"{API}/eventbook/events?after_revision={revision}").json()["events"] == []
    assert client.get(f"{API}/ghost/events").status_code == 404


def test_outline_card_shape_and_position(world, client) -> None:
    built(world, "boardbook", {"id": "m1", "name": "M1", "order": 0, "knowledge_points": [
        {"id": "kp1", "name": "KP1", "type": "notion", "module_id": "m1"},
        {"id": "kp2", "name": "KP2", "type": "procedure", "module_id": "m1"}]},
        {"id": "m2", "name": "M2", "order": 1, "knowledge_points": [
            {"id": "kp3", "name": "KP3", "type": "memory", "module_id": "m2"}]})
    data = client.get(f"{API}/boardbook/outline").json()
    assert len(data["cards"]) == 3 and len(data["modules"]) == 2
    first = data["cards"][0]
    assert first == {"id": "kp1", "name": "KP1", "type": "notion", "module_id": "m1", "module_name": "M1",
                     "status": "new", "mastery_level": 0.0, "next_review_at": None,
                     "position": {"column": 0, "row": 0}}
    assert data["cards"][2]["position"] == {"column": 1, "row": 0}
    assert data["modules"][0]["mastered"] == 0 and data["modules"][0]["total"] == 2
    assert data["path_revision"] == client.get(f"{API}/boardbook/progress").json()["version"]
    assert client.get(f"{API}/ghost/outline").status_code == 404


def test_reviews_and_due_counts(world, client) -> None:
    built(world, "srs")
    store = store_of(world)

    def make_due(tx) -> None:
        state = SpacedRepetitionScheduler().get_initial_state(KnowledgeType.NOTION, now=time.time() - 10 * 86400)
        state.last_review_at = time.time() - 10 * 86400
        state.next_review_at = time.time() - 86400
        tx.progress.repetition_states["kp1"] = state
        tx.progress.mastery_levels["kp1"] = 1.0
        tx.touch()

    store.mutate("srs", make_due)
    topic = store.get_topic("srs")
    store.put_topic(topic.metadata, [])  # a topic card: the path is in the atlas
    reviews = client.get(f"{API}/srs/reviews").json()
    assert [r["knowledge_point_id"] for r in reviews["due"]] == ["kp1"] and reviews["upcoming"] == []
    assert client.get(f"{API}/due").json() == {"total": 1, "topics": [
        {"path_id": "srs", "name": "M1", "emoji": "🧭", "due": 1}]}


# ---------------------------------------------------------------- delete, objective report, skip, rename, redo


def test_delete_success_then_404(world, client) -> None:
    built(world, "del1")
    assert client.delete(f"{API}/del1").json() == {"status": "ok"}
    assert client.delete(f"{API}/del1").status_code == 404
    assert client.delete(f"{API}/nonexistent42").status_code == 404
    assert client.delete(f"{API}/a\\b").status_code == 400


def test_report_joins_prompts_without_leaking_the_answer_key(world, client) -> None:
    store = built(world, "report1")
    service = LearningService(store)
    service.register_question("report1", PendingQuestion(question_id="q1", knowledge_point_id="kp1", module_id="m1",
                                                         prompt="2+2 等于几？", expected_answer="do-not-expose"))
    service.grade_interaction("report1", answer="4", question_id="q1")

    response = client.get(f"{API}/report1/objectives/kp1")

    objective = response.json()["objective"]
    assert objective["name"] == "KP1" and objective["gate"] == "qualitative"
    assert [a["prompt"] for a in objective["attempts"]] == ["2+2 等于几？"]
    assert objective["attempts"][0]["answer"] == "4"
    assert objective["evidence_count"] == 1 and objective["evidence"][0]["assessment_type"] == "quiz"
    assert "do-not-expose" not in response.text
    assert client.get(f"{API}/report1/objectives/nope").status_code == 404
    assert client.get(f"{API}/nosuch/objectives/kp1").status_code == 404


def _pending(world: SimpleNamespace, path_id: str) -> LearningStore:
    store = built(world, path_id)
    progress = store.load(path_id)
    progress.pending_question = PendingQuestion(question_id="question-1", knowledge_point_id="kp1", module_id="m1",
                                                prompt="Unanswerable?", expected_answer="lost")
    store.save(progress)
    return store


def test_skip_unblocks_the_next_objective_and_keeps_mastery(world, client) -> None:
    store = _pending(world, "stuck")
    progress = store.load("stuck")
    progress.mastery_levels["kp1"] = 1.0
    store.save(progress)
    assert client.get(f"{API}/stuck/outline").json()["next"]["action"] == "answer_pending"
    response = client.post(f"{API}/stuck/skip-question")
    assert response.json()["skipped"] is True
    assert store.load("stuck").pending_question is None and store.load("stuck").mastery_levels["kp1"] == 1.0
    assert client.get(f"{API}/stuck/outline").json()["next"]["action"] != "answer_pending"
    assert client.post(f"{API}/stuck/skip-question").json()["skipped"] is False
    assert client.post(f"{API}/nosuchpath/skip-question").status_code == 404


def test_rename_replaces_the_derived_name_and_is_recorded(world, client) -> None:
    built(world, "renamed")
    assert client.get(f"{API}/renamed/outline").json()["name"] == "M1"
    response = client.patch(f"{API}/renamed", json={"name": "  线性代数  "})
    assert response.json()["name"] == "线性代数"
    assert client.get(f"{API}/renamed/outline").json()["name"] == "线性代数"
    assert client.patch(f"{API}/renamed", json={"name": ""}).json()["name"] == "M1"
    renames = [e for e in client.get(f"{API}/renamed/events").json()["events"] if e["event_type"] == "path.renamed"]
    assert [e["payload"]["name"] for e in renames] == ["线性代数", ""]
    assert client.patch(f"{API}/ghost", json={"name": "x"}).status_code == 404


def test_redo_clears_progress_state_and_keeps_the_outline(world, client) -> None:
    store = built(world, "redo_clear")
    progress = store.load("redo_clear")
    progress.mastery_levels["kp1"] = 0.8
    store.save(progress)
    assert client.post(f"{API}/redo_clear/redo").status_code == 200
    data = client.get(f"{API}/redo_clear/progress").json()
    assert data["mastery_levels"] == {} and data["quiz_attempts"] == [] and data["current_stage"] == "diagnostic"
    assert len(data["modules"]) == 1 and data["current_module_id"] == "m1"
    assert client.post(f"{API}/nope42/redo").status_code == 404


@pytest.mark.parametrize("method,path", [("GET", f"{API}/a\\b"), ("DELETE", f"{API}/a\\b"),
                                         ("POST", f"{API}/foo:bar/redo"), ("GET", f"{API}/a\\b/outline"),
                                         ("POST", f"{API}/a\\b/skip-question")])
def test_evil_path_id_rejected(client, method, path) -> None:
    assert client.request(method, path).status_code == 400


def test_another_learners_path_is_not_found(world, client) -> None:
    created = create(client, name="我的", modules=[_module()])
    other = world.learners.create(LearnerCreate(name="同学")).id
    world.who["lid"] = other
    assert client.get(API).json() == {"topics": []}
    assert client.get(f"{API}/{created['path_id']}").status_code == 404
    assert client.delete(f"{API}/{created['path_id']}").status_code == 404
    world.who["lid"] = None
    assert client.get(f"{API}/{created['path_id']}").status_code == 200


# ---------------------------------------------------------------- learner export, delete, reset


def _mastery_counts(db: Path, lid: str) -> dict[str, int]:
    import sqlite3

    conn = sqlite3.connect(db)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE learner_id = ?", (lid,)).fetchone()[0]
                for t in ("mastery_paths", "mastery_topic_meta", "mastery_path_sessions", "mastery_interactions",
                          "mastery_events", "mastery_learning_evidence")}
    finally:
        conn.close()


def _learner_with_a_path(world: SimpleNamespace, client: TestClient, lid: str) -> str:
    world.who["lid"] = lid
    created = create(client, name="空间角", topic_id="math.solid", modules=[_module()])
    store = store_of(world, lid)
    sid = world.sessions.create(None, None, None, "导学", mode="mastery", path_id=created["path_id"],
                                learner_id=lid)["id"]
    store.bind_session(created["path_id"], sid)
    service = LearningService(store)
    kp = created["map"]["modules"][0]["knowledge_points"][0]["id"]
    service.register_question(created["path_id"], PendingQuestion(question_id=f"q-{lid}", knowledge_point_id=kp,
                                                                  module_id=created["map"]["modules"][0]["id"],
                                                                  prompt="题目", expected_answer="1"),
                              session_id=sid)
    service.grade_interaction(created["path_id"], answer="1", question_id=f"q-{lid}")
    world.who["lid"] = None
    return created["path_id"]


def test_deleting_a_learner_deletes_the_mastery_rows(world, client) -> None:
    lid = world.learners.create(LearnerCreate(name="要删的")).id
    keep = world.learners.default_id()
    _learner_with_a_path(world, client, lid)
    _learner_with_a_path(world, client, keep)
    counts = _mastery_counts(world.db, lid)
    assert all(counts[t] > 0 for t in counts), counts
    world.learners.delete(lid, sessions="delete")
    assert set(_mastery_counts(world.db, lid).values()) == {0}
    assert _mastery_counts(world.db, keep)["mastery_paths"] == 1


def test_clearing_memory_clears_guided_learning(world, client) -> None:
    lid = world.learners.default_id()
    _learner_with_a_path(world, client, lid)
    world.learners.reset(lid)
    assert set(_mastery_counts(world.db, lid).values()) == {0}


def test_the_export_contains_the_mastery_data_and_imports_back(world, client) -> None:
    lid = world.learners.default_id()
    path_id = _learner_with_a_path(world, client, lid)
    before = _mastery_counts(world.db, lid)
    data = export_learner(world.learners, lid)
    assert data.mastery is not None and [p["path_id"] for p in data.mastery.paths] == [path_id]
    assert data.mastery.topics[0]["topic_id"] == "math.solid" and "learner_id" not in data.mastery.paths[0]
    assert len(data.mastery.interactions) == 1 and len(data.mastery.evidence) == 1
    raw = json.loads(data.model_dump_json())
    assert raw["mastery"]["events"] and "learner_id" not in raw["mastery"]["events"][0]

    world.learners.reset(lid)
    import_learner(world.learners, type(data).model_validate(raw), lid, "replace")
    assert _mastery_counts(world.db, lid) == before
    assert store_of(world, lid).load(path_id).version == data.mastery.paths[0]["revision"]

    copy = import_learner(world.learners, type(data).model_validate(raw), None, "new")
    mine, theirs = store_of(world, lid).list_all(), store_of(world, copy.id).list_all()
    assert mine == [path_id] and len(theirs) == 1 and theirs != mine  # a path id another learner holds is minted
    assert store_of(world, copy.id).load(theirs[0]).book_id == theirs[0]
    assert _mastery_counts(world.db, copy.id)["mastery_path_sessions"] == 0  # the conversation is the first one's

    bad = json.loads(data.model_dump_json())
    bad["mastery"]["paths"][0]["extra"] = 1
    from tutor.learner.learners import LearnerError

    with pytest.raises(LearnerError):
        import_learner(world.learners, type(data).model_validate(bad), lid, "replace")


def test_a_learner_without_guided_learning_exports_the_old_shape(world) -> None:
    data = export_learner(world.learners, world.learners.default_id())
    assert data.mastery is None and "mastery" not in json.loads(data.model_dump_json())


# ---------------------------------------------------------------- the scripted mastery turn (TurnHub + FakeChatClient)


def _aux_reply(req: Any) -> Round:
    """The task model: a path name, or a verdict for every open answer it is asked about."""
    text = req.messages[-1].text if req.messages else ""
    try:
        items = json.loads(text)
    except ValueError:
        return Round(text="空间角")
    if isinstance(items, list):
        return Round(text=json.dumps({"verdicts": [
            {"question_id": item.get("question_id"), "result": "correct", "confidence": 0.9,
             "feedback": "说到了垂线和平面角。"} for item in items if isinstance(item, dict)]}, ensure_ascii=False))
    return Round(text="{}")


@pytest.fixture
def tutor(world, monkeypatch):
    from tutor.agentic import judging
    from tutor.agentic.evidence import AgentEvidence
    from tutor.agentic.runtime.agentic.client import set_client_factory
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.session_store import AgentSessionStore
    from tutor.agentic.turns import ModelTarget, TurnHub

    clear_capability_overrides()
    answerer = FakeChatClient([Round(text="好。")])
    aux = FakeChatClient(AgentScriptFn(_aux_reply))
    world.targets["answerer"] = ModelTarget(client=answerer, model="m-1", label="fake:m-1", binding="fake")
    world.targets["task"] = ModelTarget(client=aux, model="t-1", label="fake:t-1", binding="fake")
    judging.install()
    seams.set_assessment_sink(AgentEvidence(world.learners, world.sessions).assessment_sink)
    agent = AgentSessionStore(world.sessions)

    def hub() -> TurnHub:  # one per event loop (asyncio.run per turn)
        return TurnHub(agent, lambda role: world.targets.get(role), world.spend, around=world.turns.around)

    yield SimpleNamespace(hub=hub, answerer=answerer, aux=aux, agent=agent)
    set_client_factory(None)
    clear_capability_overrides()


def AgentScriptFn(fn):  # noqa: N802 - reads like the class it builds
    from tutor.testing.agent_script import AgentScript

    return AgentScript(fn)


def play(tutor: SimpleNamespace, sid: str, rounds: list[Round], body: TurnCreate) -> list[dict[str, Any]]:
    from tutor.testing.agent_script import AgentScript

    tutor.answerer.script = AgentScript(rounds)

    async def go() -> list[dict[str, Any]]:
        state, turn = tutor.hub().start(sid, body)
        assert state == "started"
        await asyncio.wait_for(turn.task, 20)
        return turn.events.events

    return asyncio.run(go())


def _cards(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["card"] for e in events if e["t"] == "card"]


def _check_rows(world: SimpleNamespace) -> list[tuple[str, str, list[str]]]:
    with world.learners.db.connect() as conn:
        rows = conn.execute("SELECT id, ref, outcome FROM evidence WHERE kind = 'check' ORDER BY seq").fetchall()
        return [(r["ref"], r["outcome"], [t[0] for t in conn.execute(
            "SELECT topic_id FROM evidence_topic WHERE evidence_id = ? ORDER BY topic_id", (r["id"],))])
            for r in rows]


def test_a_scripted_mastery_path_from_outline_to_evidence_with_library_topics(world, client, tutor) -> None:
    from tutor.testing.agent_script import Call

    out = client.post(f"{API}/from-library", json={"topic_id": "math.solid"}).json()
    sid, path_id = out["session_id"], out["topic"]["path_id"]

    # 1. outline mode: the tutor sees the topic brief and builds the route
    build = Call("mastery_build", {"path_name": "空间角", "modules": [
        {"name": "线面角", "objective": "能求直线与平面所成的角",
         "knowledge_points": [{"name": "直线与平面所成的角的定义", "type": "procedure"}]},
        {"name": "二面角", "objective": "能说清二面角的平面角",
         "knowledge_points": [{"name": "二面角的平面角", "type": "notion"}]}]})
    events = play(tutor, sid, [Round(text="先把大纲定下来。", calls=(build,)), Round(text="大纲建好了。")],
                  TurnCreate(text="带我学空间角"))
    assert [e["t"] for e in events][-1] == "done" and events[-1]["reason"] == "end"
    first = "\n".join(m.text or "" for m in tutor.answerer.calls[0].messages)
    assert "考点「立体几何」" in first and "直线与平面所成的角" in first  # the topic brief, a runtime block
    assert "考点「立体几何」" not in tutor.answerer.calls[0].system  # not in the cached prefix
    assert any(e["t"] == "tool_done" and e["ok"] for e in events)
    store = store_of(world)
    progress = store.load(path_id)
    line_kp, angle_kp = [kp.id for m in progress.modules for kp in m.knowledge_points]
    tags = store.get_topic(path_id).metadata.rule_tags
    assert "math.solid.line_plane" in tags[line_kp] and "math.solid.dihedral" in tags[angle_kp]
    assert store.get_path_lease(path_id) is None  # released with the turn

    # 2. study mode (the turn's stage is remembered): a value question with a checked key; its card has no answer
    quiz = Call("mastery_quiz", {"knowledge_point_id": line_kp, "question": "正方体 $ABCD-A_1B_1C_1D_1$ 中，"
                                 "$A_1C$ 与底面 $ABCD$ 所成角的正切值是多少？", "expected_answer": r"\frac{\sqrt2}{2}",
                                 "question_type": "short", "explanation": "对角线比。", "difficulty": "medium",
                                 "verify": r"\frac{\sqrt2}{2}=\frac{1}{\sqrt2}"})
    events = play(tutor, sid, [Round(text="来一道。", calls=(quiz,)), Round(text="不该到这里。")],
                  TurnCreate(text="开始学吧", stage="learn"))
    [card] = _cards(events)
    assert card["kind"] == "quiz" and card["question_type"] == "short" and card["verified"] is True
    assert r"\frac{\sqrt2}{2}" not in json.dumps(events, ensure_ascii=False)
    assert world.turns.seam.preferences(sid)["mastery_session_mode"] == "study"

    # 3. the answer is graded by the kernel and becomes evidence under the point's library topics
    grade = Call("mastery_grade", {"question_id": card["question_id"], "answer": "二分之根号二"})
    events = play(tutor, sid, [Round(calls=(grade,)), Round(text="对了。")],
                  TurnCreate(text="二分之根号二"))
    result = next(c for c in _cards(events) if c.get("result"))["result"]
    assert result["outcome"] == "right" and result["grader"] == "judge" and result["learner_answer"] == "二分之根号二"
    assert result["correct_body"] == r"\frac{\sqrt2}{2}" and "correct_label" not in result  # released once graded
    [(ref, outcome, topics)] = _check_rows(world)
    assert ref.startswith(f"mastery:{card['question_id']}:") and outcome == "right"
    assert topics == tags[line_kp] and "math.solid.line_plane" in topics
    assert tutor.aux.calls == []  # a value answer never reaches a model

    # 4. an open answer is graded by the aux (task) model, charged to the path, and never becomes evidence
    open_quiz = Call("mastery_quiz", {"knowledge_point_id": angle_kp, "question": "用自己的话说说二面角的平面角怎么作。",
                                      "expected_answer": "在棱上取一点，在两个面内分别作棱的垂线", "question_type": "open",
                                      "explanation": "平面角的定义。"})
    events = play(tutor, sid, [Round(calls=(open_quiz,))], TurnCreate(text="再来一道"))
    [open_card] = _cards(events)
    grade = Call("mastery_grade", {"question_id": open_card["question_id"], "answer": "在棱上取点作两条垂线"})
    events = play(tutor, sid, [Round(calls=(grade,)), Round(text="说得对。")], TurnCreate(text="在棱上取点作两条垂线"))
    result = next(c for c in _cards(events) if c.get("result"))["result"]
    assert result["grader"] == "model" and len(tutor.aux.calls) == 1
    assert ("mastery", path_id) in {(scope, ref) for scope, ref, _u, _a in world.spend.rows}
    assert len(_check_rows(world)) == 1
    assert {scope for scope, *_ in world.spend.rows} == {"mastery"}


def test_a_path_tutored_in_another_window_is_refused_without_a_model_call(world, client, tutor) -> None:
    out = client.post(f"{API}/from-library", json={"topic_id": "math.solid.dihedral"}).json()
    other = world.sessions.create(None, None, None, "导学", mode="mastery", path_id=out["topic"]["path_id"])["id"]
    store = store_of(world)
    store.acquire_path_lease(out["topic"]["path_id"], other, "t-other")
    events = play(tutor, out["session_id"], [Round(text="不该出现。")], TurnCreate(text="继续"))
    assert [e["text"] for e in events if e["t"] == "para"] == [wiring.BUSY_TEXT]
    assert tutor.answerer.calls == [] and events[-1]["reason"] == "end"
    assert store.get_path_lease(out["topic"]["path_id"]).turn_id == "t-other"  # the other turn keeps its lease


def test_the_topic_brief_carries_sub_topics_and_examples_as_data() -> None:
    brief = wiring.topic_brief("math.solid", ["正方体中求二面角的正切值", "三棱锥的体积"])
    assert brief.startswith("这条导学路径来自题库的考点「立体几何」") and "二面角、" in brief
    assert "<library_examples>\n1. 正方体中求二面角的正切值\n2. 三棱锥的体积\n</library_examples>" in brief
    assert wiring.topic_brief("math.nope", []) == ""
    assert "小考点" not in wiring.topic_brief("math.solid.dihedral", [])  # a leaf has no sub-topics


def test_chat_turns_state_whether_the_learner_has_mastery_topics(world, client, tutor) -> None:
    sid = world.sessions.create(None, None, None, "新对话", mode="chat")["id"]
    play(tutor, sid, [Round(text="好。")], TurnCreate(text="你好呀"))
    assert "mastery_open_session" not in {t.name for t in tutor.answerer.calls[-1].tools}
    create(client, name="空间角", modules=[_module()])
    play(tutor, sid, [Round(text="好。")], TurnCreate(text="我想接着学"))
    assert "mastery_open_session" in {t.name for t in tutor.answerer.calls[-1].tools}


def test_the_app_mounts_the_routes_with_the_request_learner(tmp_path) -> None:
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    app = create_app(load_settings(data_dir=tmp_path / "data", tts="silent"), lambda: None)
    with TestClient(app) as c:
        created = c.post(f"{API}/from-library", json={"topic_id": "math.seq.arith"}).json()
        assert created["created"] and created["topic"]["name"] == "等差数列"
        assert c.get(f"{API}/index").json()["topics"][0]["path_id"] == created["topic"]["path_id"]
        other = c.post("/api/learners", json={"name": "同学"}).json()["id"]
        assert c.get(API, headers={"X-Learner": other}).json() == {"topics": []}
        session = c.get(f"/api/sessions/{created['session_id']}").json()
        assert session["session"]["status"] == "mastery" and session["session"]["path_id"] == created["topic"]["path_id"]
    assert app.state.turns.around is not None and seams.get_session_store() is not None
