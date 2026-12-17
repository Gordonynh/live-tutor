"""WP13-10 (docs/V13-ARCH.md §10): the ``agent`` scenario of the provider mock against the real tutor app.

The whole tutor (``tutor.app.create_app``, a temporary data directory) talks to the in-process provider mock over HTTP
through the provider layer the settings page configures (key ``lt-mock-key``); the mock serves
``tutor.testing.scenarios_v13`` (scripted tool-call rounds chosen by trigger phrases). The browser test
``apps/web/e2e/v13-agent.spec.ts`` drives the same scenario through the page; these tests pin the server side of the
same cases: event order, what reaches the wire, the cards and their guards, mid-turn messages, cancel, the daily cap.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tutor.prep.store import lesson_id_for
from tutor.testing import KEY, MockServer
from tutor.testing import scenarios_v13 as S
from tutor.testing.agent_script import AgentScript
from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class Gate:
    """The scenario's ``sleep``: says when the mock is inside a slow round and holds it until released."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, seconds: float) -> None:
        self.entered.set()
        self.release.wait(timeout=seconds + 5)


@pytest.fixture
def gate() -> Gate:
    return Gate()


@pytest.fixture
def scenario(provider_mock: MockServer, gate: Gate) -> S.AgentScenario:
    sc = S.AgentScenario(sleep=gate)
    provider_mock.cfg.agent = provider_mock.cfg.agent_scenario = sc.script()
    return sc


def _loop_requests(mock: MockServer) -> int:
    return sum(1 for e in mock.cfg.log if e["path"].endswith(("/v1/messages", "/chat/completions"))
               and S.AGENT_MARKER in S.entries(e["body"] if isinstance(e["body"], dict) else {})[0])


@pytest.fixture
def app(tmp_path: Path, provider_mock: MockServer, scenario: S.AgentScenario):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    with TestClient(create_app(settings)) as c:
        c.mock = provider_mock  # type: ignore[attr-defined]
        yield c


def connect(c: TestClient, *, kind: str = "anthropic", model: str = "claude-haiku-5-5",
            price: dict[str, float] | None = None) -> str:
    mock: MockServer = c.mock  # type: ignore[attr-defined]
    base = mock.anthropic_base if kind == "anthropic" else mock.openai_base
    body: dict[str, Any] = {"name": f"mock {kind}", "kind": kind, "base_url": base, "api_key": KEY,
                            "preset": "custom_anthropic" if kind == "anthropic" else "custom"}
    if price is not None:
        body["models"] = [{"id": model, "price": price}]
    r = c.post("/api/settings/connections", json=body)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert c.post(f"/api/settings/connections/{cid}/detect").status_code == 200
    r = c.put("/api/settings/roles", json={"assign": [{"role": "answerer", "binding": {"connection": cid, "model": model}}]})
    assert r.status_code == 200, r.text
    return cid


def sse(lines: list[str]) -> list[dict[str, Any]]:
    return [json.loads(x[5:]) for x in lines if x.startswith("data:")]


def turn(c: TestClient, sid: str, text: str = "", **body: Any) -> tuple[list[dict[str, Any]], str]:
    """Posts a turn and reads it to the end: ``(events, raw wire)``."""
    with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": text, **body}) as r:
        assert r.status_code == 200, r.read()
        lines = list(r.iter_lines())
    return sse(lines), "\n".join(lines)


def session(c: TestClient, **body: Any) -> str:
    r = c.post("/api/sessions", json={"mode": "chat", **body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def names(events: list[dict[str, Any]]) -> list[str]:
    return [e["t"] for e in events]


def paras(events: list[dict[str, Any]]) -> list[str]:
    return [e["text"] for e in events if e["t"] == "para"]


def cards(events: list[dict[str, Any]], kind: str | None = None) -> list[dict[str, Any]]:
    return [e for e in events if e["t"] == "card" and (kind is None or e["card"]["kind"] == kind)]


def done(events: list[dict[str, Any]]) -> str:
    assert events[-1]["t"] == "done"
    return events[-1]["reason"]


def messages(c: TestClient, sid: str) -> list[dict[str, Any]]:
    return c.get(f"/api/sessions/{sid}").json()["messages"]


def wait_ready(c: TestClient, lesson_id: str, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = c.get(f"/api/lessons/{lesson_id}")
        if st.status_code == 200 and st.json().get("status") == "ready":
            return
        time.sleep(0.2)
    raise AssertionError(f"lesson {lesson_id} not ready")


# ---------------------------------------------------------------- the scenario itself


def test_current_turn_reads_both_protocols() -> None:
    openai = {"messages": [
        {"role": "system", "content": f"## general\n{S.AGENT_MARKER}"},
        {"role": "user", "content": "[Runtime context: tools]\n- `ask_user` 什么是二面角\n\n第一句"},
        {"role": "assistant", "content": "好。"},
        {"role": "user", "content": S.Q_ASK},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function",
                                                              "function": {"name": "ask_user", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "学生选了：线面角"},
        {"role": "user", "content": "[The user sent this while you were working.]\n再补充"},
    ]}
    system, student, n, tools = S.current_turn(openai)
    assert S.AGENT_MARKER in system and student == S.Q_ASK and n == 1 and tools == ["学生选了：线面角"]
    first = {"messages": openai["messages"][:2]}
    assert S.current_turn(first)[1] == "第一句"  # the runtime context's tool list is not the student's text
    anthropic = {"system": [{"type": "text", "text": S.AGENT_MARKER}], "messages": [
        {"role": "user", "content": [{"type": "text", "text": S.Q_CANCEL}]},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "x"},
                                          {"type": "tool_use", "id": "t1", "name": "library_questions", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "没有找到"}]},
    ]}
    assert S.current_turn(anthropic)[1:] == (S.Q_CANCEL, 1, ["没有找到"])
    sc = S.AgentScenario(sleep=lambda s: None)
    assert sc.round({"system": "别的提示词", "messages": [{"role": "user", "content": S.Q_FAST}]}) is None
    assert sc.round({**anthropic, "tool_choice": {"type": "none"}}).calls == ()
    assert S.THINK in sc.round(openai).reasoning


def test_the_mock_registers_the_scenario_and_puts_it_back(provider_mock: MockServer, monkeypatch) -> None:
    from tutor.testing import scenarios
    from tutor.testing.scenarios import combined

    table: dict[str, Any] = {}
    S.register(table)
    assert table["agent"]["agent"] is not None and table["agent"]["problem"] is None
    monkeypatch.setitem(scenarios.SCENARIOS, "agent", table["agent"])
    reply = combined(["cube", "agent"])  # the other scenarios still answer their own requests
    assert isinstance(reply({"messages": [{"role": "user", "content": "x"}]}), str)
    script = AgentScript(S.AgentScenario(sleep=lambda s: None).round)
    provider_mock.cfg.agent = provider_mock.cfg.agent_scenario = script
    import httpx

    r = httpx.post(f"{provider_mock.url}/_mock/agent", json={"rounds": [{"text": "临时"}]})
    assert r.status_code == 200 and provider_mock.cfg.agent is not script
    r = httpx.post(f"{provider_mock.url}/_mock/agent", json={})
    assert r.status_code == 200 and provider_mock.cfg.agent is script


# ---------------------------------------------------------------- §10.1 fast path


def test_fast_answer_marks_and_no_thinking_on_the_wire(app: TestClient, caplog) -> None:
    connect(app)
    sid = session(app)
    events, wire = turn(app, sid, S.Q_FAST)
    assert names(events)[:3] == ["turn", "stage", "para"] and done(events) == "end"
    assert paras(events) == list(S.FAST_PARAS)
    marks = [m for e in events if e["t"] == "marks" for m in e["marks"]]
    assert {(m["tex"], m["state"]) for m in marks} >= {(S.FAST_OK_TEX, "ok"), (S.FAST_BAD_TEX, "bad")}
    assert next(m for m in marks if m["state"] == "bad").get("why")
    assert _loop_requests(app.mock) == 1  # type: ignore[attr-defined]
    assert "THINK-7f3a" not in wire and "THINK-7f3a" not in json.dumps(messages(app, sid), ensure_ascii=False)
    assert "THINK-7f3a" not in caplog.text and S.Q_FAST not in caplog.text


# ---------------------------------------------------------------- check question, graded by code


def test_check_question_is_graded_without_a_model(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, wire = turn(app, sid, S.Q_CHECK)
    (card,) = cards(events, "check")
    assert card["card"]["verified"] is True and card["card"]["question_type"] == "short"
    assert "sqrt" not in wire and S.CHECK_EXPLAIN not in wire  # the answer is not on the wire before grading
    before = _loop_requests(app.mock)  # type: ignore[attr-defined]
    graded, _ = turn(app, sid, "", quiz={"question_id": card["card"]["question_id"], "answer": "√2/2"})
    assert _loop_requests(app.mock) == before  # type: ignore[attr-defined]
    (result,) = cards(graded, "check")
    assert result["card"]["result"]["outcome"] == "right" and done(graded) == "end"
    assert "secret" not in json.dumps(messages(app, sid))


# ---------------------------------------------------------------- ask_user


def test_ask_user_waits_and_the_same_turn_continues(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    got: dict[str, Any] = {}

    def read() -> None:
        got["events"], got["wire"] = turn(app, sid, S.Q_ASK)

    t = threading.Thread(target=read)
    t.start()
    deadline = time.monotonic() + 10
    current = None
    while time.monotonic() < deadline:
        r = app.get(f"/api/sessions/{sid}/turns/current")
        if r.status_code == 200:
            current = r.json()
            ask = [m for m in messages(app, sid) if m["kind"] == "asku"]
            if ask:
                break
        time.sleep(0.1)
    assert current is not None
    r = app.post(f"/api/sessions/{sid}/turns/{current['turn_id']}/reply", json={"text": "线面角"})
    assert r.status_code == 204, r.text
    t.join(timeout=20)
    events = got["events"]
    assert "card" in names(events) and "wait" in names(events) and done(events) == "end"
    assert paras(events)[-1] == S.ASK_DONE.format(pick="线面角")
    assert len({e.get("turn_id") for e in events if e["t"] == "turn"}) == 1


# ---------------------------------------------------------------- lesson offers


def test_offer_uses_the_students_own_words_then_starts_and_the_next_turn_sees_the_lesson(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, wire = turn(app, sid, S.P01_TEXT)
    (offer,) = cards(events, "offer")
    assert offer["card"]["excerpt"] == S.P01_TEXT and "边长为 3" not in wire and "PA=5" not in wire
    r = app.post(f"/api/sessions/{sid}/lessons", json={"offer": offer["message_id"]})
    assert r.status_code == 200, r.text
    lesson_id = lesson_id_for(None, S.P01_TEXT)
    assert r.json()["lesson_id"] == lesson_id
    wait_ready(app, lesson_id)
    again = app.post(f"/api/sessions/{sid}/lessons", json={"offer": offer["message_id"]})
    assert again.json()["id"] == r.json()["id"]  # idempotent
    events, _ = turn(app, sid, S.Q_LESSON)
    assert paras(events) == [S.LESSON_SEEN]


def test_a_rewritten_problem_is_ignored(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, wire = turn(app, sid, S.REWRITE_TEXT)
    (offer,) = cards(events, "offer")
    assert offer["card"]["excerpt"] == S.REWRITE_TEXT and "a_1=5" not in wire


def test_dismissed_offer_cools_down_and_explicit_words_start_directly(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, _ = turn(app, sid, S.P01_TEXT)
    (offer,) = cards(events, "offer")
    r = app.post(f"/api/sessions/{sid}/offers/{offer['message_id']}/dismiss")
    assert r.status_code == 200 and r.json()["card"]["state"] == "dismissed"
    events, _ = turn(app, sid, S.P01_TEXT)
    assert not cards(events) and any(e["t"] == "tool_done" and e["summary"] == "先不提" for e in events)
    # another session: an offer, then 「讲成一节课」 starts the lesson at once (no second offer)
    sid2 = session(app)
    turn(app, sid2, S.P01_TEXT)
    events, _ = turn(app, sid2, "就用这道题" + S.Q_DIRECT)
    (lesson,) = cards(events, "lesson")
    assert lesson["card"]["lesson_id"] == lesson_id_for(None, S.P01_TEXT) and not cards(events, "offer")


def test_lesson_route_detail_codes(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    assert app.post(f"/api/sessions/{sid}/lessons", json={"offer": 999}).json()["detail"] == "no_offer"
    assert app.post(f"/api/sessions/{sid}/offers/999/dismiss").json()["detail"] == "no_offer"


# ---------------------------------------------------------------- limits, mid-turn messages, cancel, cap


def test_round_cap_settles_and_finishes(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, _ = turn(app, sid, S.Q_BUDGET)
    assert done(events) == "budget"
    assert _loop_requests(app.mock) == 5  # type: ignore[attr-defined]  # 3 exploring + settlement + forced finish
    assert paras(events)[-1] == S.BUDGET_FINAL


def test_a_message_during_the_last_round_starts_a_follow_up_turn(app: TestClient, gate: Gate) -> None:
    connect(app, kind="openai", model="deepseek-chat")
    sid = session(app)
    got: dict[str, Any] = {}
    t = threading.Thread(target=lambda: got.update(first=turn(app, sid, S.Q_SLOW)[0]))
    t.start()
    assert gate.entered.wait(10)
    r = app.post(f"/api/sessions/{sid}/turns", json={"text": S.Q_FOLLOW})
    assert r.status_code == 202 and r.json()["queued"] is True
    gate.release.set()
    t.join(timeout=20)
    assert paras(got["first"]) == [S.SLOW_TEXT] and done(got["first"]) == "end"
    deadline = time.monotonic() + 10
    follow = None
    while time.monotonic() < deadline and follow is None:
        cur = app.get(f"/api/sessions/{sid}/turns/current")
        if cur.status_code == 200:
            follow = cur.json()["turn_id"]
        elif any(m["kind"] == "reply" and m["text"] == S.FOLLOW_TEXT for m in messages(app, sid)):
            break
        time.sleep(0.05)
    if follow is not None:
        with app.stream("GET", f"/api/sessions/{sid}/turns/{follow}/events?from=0") as rr:
            assert S.FOLLOW_TEXT in paras(sse(list(rr.iter_lines())))
    assert [m["text"] for m in messages(app, sid) if m["kind"] == "reply"] == [S.SLOW_TEXT, S.FOLLOW_TEXT]


def test_cancel_keeps_the_text_so_far(app: TestClient, gate: Gate) -> None:
    connect(app)
    sid = session(app)
    got: dict[str, Any] = {}
    t = threading.Thread(target=lambda: got.update(events=turn(app, sid, S.Q_CANCEL)[0]))
    t.start()
    assert gate.entered.wait(10)
    tid = app.get(f"/api/sessions/{sid}/turns/current").json()["turn_id"]
    assert app.post(f"/api/sessions/{sid}/turns/{tid}/cancel").status_code == 204
    t.join(timeout=20)
    gate.release.set()
    assert done(got["events"]) == "cut" and paras(got["events"]) == [S.CANCEL_FIRST]
    (reply,) = [m for m in messages(app, sid) if m["kind"] == "reply"]
    assert reply["extra"]["cut"] is True and S.CANCEL_SECOND not in reply["text"]


def test_the_daily_cap_refuses_the_next_turn_without_a_model_call(app: TestClient) -> None:
    connect(app, price={"input": 1.0, "output": 1.0})  # cny: 5 million input tokens = 5 yuan > the 3 yuan cap
    sid = session(app)
    events, _ = turn(app, sid, S.Q_BURN)
    assert paras(events) == [S.BURN_TEXT]
    before = _loop_requests(app.mock)  # type: ignore[attr-defined]
    events, _ = turn(app, sid, S.Q_FAST)
    from tutor.agentic.turns import CAP_TEXT

    assert done(events) == "cap" and CAP_TEXT in paras(events)
    assert _loop_requests(app.mock) == before  # type: ignore[attr-defined]
