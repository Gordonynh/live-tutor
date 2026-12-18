"""V13-UX1 (docs/handoff/V13-UX1.md): answering tools for guided learning, against the real tutor app and the mock.

The whole tutor (``create_app``, a temporary data dir) talks to the in-process provider mock; the mock answers the
mastery loop from ``tutor.testing.scenarios_v13`` (the V13-UX1 rows of its table). What is checked:

- a learn turn's ``ask_user`` is an answer form: the turn ends with it (no ``wait``), the card says ``form``;
- the form's answers start the next turn (``TurnCreate.form``): the server writes the student's message, keeps the
  answers (with their one-tap marks) on the card, and a 「不会」 makes it a teach turn: the scripted tutor first tries a
  question (the teach gate turns it away), then teaches and checks with one choice card; V13-UX2: its first check
  asks about the very example it taught, the echo guard sends it back once, and the card is the rewrite;
- the quick reply 「不会，先讲给我听」 (``intent`` teach) and a typed 「我不会」 do the same;
- a numbered list of questions written as prose leaves the reply and arrives as a form.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tutor.testing import KEY, MockServer
from tutor.testing import scenarios_v13 as S
from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

PLAN_OPENING = f"帮我把「{S.M_POINT}」排成一份学习大纲。"


@pytest.fixture
def scenario(provider_mock: MockServer) -> S.AgentScenario:
    sc = S.AgentScenario(sleep=lambda s: None)
    provider_mock.cfg.agent = provider_mock.cfg.agent_scenario = sc.script()
    return sc


@pytest.fixture
def app(tmp_path: Path, provider_mock: MockServer, scenario: S.AgentScenario):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    with TestClient(create_app(load_settings(data_dir=tmp_path / "data", tts="silent"))) as c:
        r = c.post("/api/settings/connections", json={"name": "mock", "kind": "anthropic",
                                                      "base_url": provider_mock.anthropic_base, "api_key": KEY,
                                                      "preset": "custom_anthropic"})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        assert c.post(f"/api/settings/connections/{cid}/detect").status_code == 200
        r = c.put("/api/settings/roles", json={"assign": [
            {"role": "answerer", "binding": {"connection": cid, "model": "claude-haiku-5-5"}}]})
        assert r.status_code == 200, r.text
        yield c


def turn(c: TestClient, sid: str, text: str = "", status: int = 200, **body: Any) -> list[dict[str, Any]]:
    with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": text, **body}) as r:
        assert r.status_code == status, r.read()
        if status != 200:
            return []
        lines = list(r.iter_lines())
    return [json.loads(x[5:]) for x in lines if x.startswith("data:")]


def paras(events: list[dict[str, Any]]) -> list[str]:
    return [e["text"] for e in events if e["t"] == "para"]


def cards(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["card"] for e in events if e["t"] == "card"]


def learn_path(app: TestClient, *, practised: bool = False) -> str:
    """A path planned by the scripted tutor; ``practised``: one question on the point was answered (it is no longer
    untouched, so the probe rule of one question at most no longer applies)."""
    out = app.post("/api/mastery/topics/from-library", json={"topic_id": "math.solid.line_plane"}).json()
    sid = out["session_id"]
    events = turn(app, sid, PLAN_OPENING, stage="plan")
    assert S.M_PLAN_DONE in paras(events)
    if practised:
        [quiz] = [c for c in cards(turn(app, sid, f"开始学「{S.M_POINT}」。", stage="learn")) if c["kind"] == "quiz"]
        turn(app, sid, quiz={"question_id": quiz["question_id"], "answer": S.M_ANSWER}, stage="learn")
    return sid


def thread(app: TestClient, sid: str) -> list[dict[str, Any]]:
    return app.get(f"/api/sessions/{sid}").json()["messages"]


def assert_taught_then_checked(events: list[dict[str, Any]], scenario: S.AgentScenario) -> dict[str, Any]:
    """The turn taught first (its first paragraph is the explanation, no question card before it) and checked with
    one choice card; the scripted question before teaching was turned away."""
    assert paras(events)[0] == S.M_TEACH
    first_card = next(i for i, e in enumerate(events) if e["t"] == "card")
    first_para = next(i for i, e in enumerate(events) if e["t"] == "para")
    assert first_para < first_card
    [quiz] = [c for c in cards(events) if c["kind"] == "quiz"]
    assert quiz["question_type"] == "choice" and len(quiz["options"]) == 4
    assert not any(c["kind"] == "ask" for c in cards(events))
    assert events[-1] == {**events[-1], "t": "done", "reason": "end"}
    assert scenario.seen.get("mastery:teach", 0) >= 3  # round 1 tried a question, round 2 taught, round 3 rewrote
    # V13-UX2: round 2's check asked about the very example it taught (the echo guard sent it back); the card is the
    # rewrite on a new line, and the turn's record keeps the counts
    assert scenario.seen.get("mastery:teach_retry", 0) >= 1
    assert "B_1D" in json.dumps(quiz) and "A_1C$ 在底面" not in json.dumps(quiz)
    return quiz


def test_form_then_dont_know_teaches_first_and_checks_with_a_card(app: TestClient, scenario: S.AgentScenario) -> None:
    sid = learn_path(app, practised=True)

    events = turn(app, sid, S.M_RECALL + "线面角", stage="learn")
    [form] = cards(events)
    assert form["kind"] == "ask" and form["form"] is True
    assert [q["prompt"] for q in form["questions"]] == list(S.M_RECALL_QS)
    assert not any(e["t"] == "wait" for e in events) and events[-1]["reason"] == "end"

    answers = [{"question_id": "r1", "text": "", "mark": "dont_know"}, {"question_id": "r2", "text": "0 到 90 度"}]
    events = turn(app, sid, form={"call_id": form["call_id"], "answers": answers}, stage="learn")
    assert_taught_then_checked(events, scenario)

    msgs = thread(app, sid)
    student = [m for m in msgs if m["role"] == "user"][-1]
    assert student["text"] == "我的回答：\n1. 不会\n2. 0 到 90 度"
    stored = next(m["extra"]["card"] for m in msgs if (m.get("extra") or {}).get("card", {}).get("call_id")
                  == form["call_id"])
    assert stored["answers"] == [{"question_id": "r1", "text": "不会", "mark": "dont_know"},
                                 {"question_id": "r2", "text": "0 到 90 度"}]

    # a form is answered once; an unknown one is not there
    turn(app, sid, status=409, form={"call_id": form["call_id"], "answers": answers}, stage="learn")
    turn(app, sid, status=404, form={"call_id": "nope", "answers": answers}, stage="learn")


def test_quick_reply_dont_know_teaches_first(app: TestClient, scenario: S.AgentScenario) -> None:
    sid = learn_path(app)
    events = turn(app, sid, "不会，先讲给我听", intent="teach", stage="learn")
    quiz = assert_taught_then_checked(events, scenario)
    usage = app.app.state.turns.store.get_turn(events[0]["turn_id"])["usage"]  # V13-UX2: counts, no text
    assert usage["echo"] == {"nudged": 1, "passed": 0} and usage["prompt"]["file"] == "mastery_loop.v5.yaml"
    assert "BD" not in json.dumps(quiz).replace("$BD$", "")  # no key on the card; the option itself is fine
    label = next(o["label"] for o in quiz["options"] if o["body"] == "$BD$")
    events = turn(app, sid, quiz={"question_id": quiz["question_id"], "answer": label}, stage="learn")
    result = next(c["result"] for c in cards(events) if c.get("result"))
    assert result["outcome"] == "right"
    assert [m["text"] for m in thread(app, sid) if m["role"] == "user"][1] == "不会，先讲给我听"


def test_typed_dont_know_teaches_first(app: TestClient, scenario: S.AgentScenario) -> None:
    sid = learn_path(app)
    events = turn(app, sid, "我不会", stage="learn")
    assert_taught_then_checked(events, scenario)


def test_prose_question_list_arrives_as_a_form(app: TestClient, scenario: S.AgentScenario) -> None:
    sid = learn_path(app)
    events = turn(app, sid, S.M_PROSE, stage="learn")
    text = "\n".join(paras(events))
    assert not any(q in text for q in S.M_PROSE_QS) and "1." not in text
    [form] = cards(events)
    assert form["form"] is True and [q["prompt"] for q in form["questions"]] == list(S.M_PROSE_QS)
    assert form.get("intro") == "用你自己的话回答"
    reply = [m for m in thread(app, sid) if m["kind"] == "reply"][-1]
    assert not any(q in reply["text"] for q in S.M_PROSE_QS)


def test_probe_allows_one_question_only(app: TestClient, scenario: S.AgentScenario) -> None:
    """An untouched point whose plan says test first: a two-item form is turned away (the pretest is one question)."""
    sid = learn_path(app)
    events = turn(app, sid, S.M_RECALL, stage="learn")
    assert not cards(events) and events[-1]["reason"] == "end"
    assert scenario.seen["mastery:" + S.M_RECALL] == 2  # the form, then the round after the refusal


def test_plan_mode_ask_user_still_waits(app: TestClient, scenario: S.AgentScenario) -> None:
    """Outside learn / review an ask_user card is the ordinary one: no form flag (the intake keeps working)."""
    out = app.post("/api/mastery/topics/from-library", json={"topic_id": "math.solid.line_plane"}).json()
    sid = out["session_id"]
    events = turn(app, sid, S.M_PROSE, stage="plan")
    assert not any(c.get("form") for c in cards(events))
    assert any(q in "\n".join(paras(events)) for q in S.M_PROSE_QS)
