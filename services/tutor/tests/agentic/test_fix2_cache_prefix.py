"""V13-FIX2 item 1: guided-learning turns keep a byte-stable cache prefix (docs/handoff/V13-FIX2.md).

V13-EVAL found that every mastery turn rewrote 10-13k cached tokens: the per-turn runtime snapshots (the
``mastery_status`` snapshot, the ``<learner>`` memory block, the date) rode in front of the user's words and were
dropped or replaced when the history was replayed, so the next turn's request differed from the start of the history
on. A mastery turn now keeps those snapshot messages in its replayed history exactly as they were sent, and only
appends a section again when its value changed.

The test drives the real app against the in-process Anthropic mock (plan → learn → answer) and compares the
``/v1/messages`` bodies of consecutive turns.
"""

from __future__ import annotations

import json
from copy import deepcopy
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
        cid = r.json()["id"]
        assert c.post(f"/api/settings/connections/{cid}/detect").status_code == 200
        r = c.put("/api/settings/roles", json={"assign": [
            {"role": "answerer", "binding": {"connection": cid, "model": "claude-haiku-5-5"}}]})
        assert r.status_code == 200, r.text
        yield c


def turn(c: TestClient, sid: str, text: str = "", **body: Any) -> list[dict[str, Any]]:
    with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": text, **body}) as r:
        assert r.status_code == 200, r.read()
        lines = list(r.iter_lines())
    return [json.loads(x[5:]) for x in lines if x.startswith("data:")]


def loop_requests(mock: MockServer) -> list[dict[str, Any]]:
    """The mastery loop's ``/v1/messages`` bodies so far (the system prompt says 这一步是导学)."""
    out = []
    for entry in mock.cfg.log:
        body = entry.get("body")
        if entry["path"].endswith("/v1/messages") and isinstance(body, dict) and "导学" in json.dumps(
                body.get("system"), ensure_ascii=False):
            out.append(body)
    return out


def plain(messages: list[dict[str, Any]], *, thinking: bool = True) -> list[dict[str, Any]]:
    """Messages without cache markers (their place moves with the end of the request); optionally without
    thinking blocks, which the API drops from earlier turns anyway."""
    out = deepcopy(messages)
    for m in out:
        if isinstance(m.get("content"), list):
            m["content"] = [b for b in m["content"] if thinking or b.get("type") not in ("thinking", "redacted_thinking")]
            for b in m["content"]:
                b.pop("cache_control", None)
    return out


def wire(messages: list[dict[str, Any]]) -> str:
    return json.dumps(messages, ensure_ascii=False, sort_keys=True)


def test_consecutive_guided_turns_send_the_earlier_history_byte_for_byte(app: TestClient,
                                                                         provider_mock: MockServer) -> None:
    out = app.post("/api/mastery/topics/from-library", json={"topic_id": "math.solid.line_plane"}).json()
    sid = out["session_id"]
    starts: list[int] = []

    def run(text: str = "", **body: Any) -> list[dict[str, Any]]:
        starts.append(len(loop_requests(provider_mock)))
        return turn(app, sid, text, **body)

    run(PLAN_OPENING, stage="plan")
    events = run(f"开始学「{S.M_POINT}」。", stage="learn")
    card = next(e["card"] for e in events if e["t"] == "card" and e["card"].get("kind") == "quiz")
    run(quiz={"question_id": card["question_id"], "answer": S.M_ANSWER}, stage="learn")
    run(f"再练一道「{S.M_POINT}」。", stage="learn")
    requests = loop_requests(provider_mock)
    starts.append(len(requests))
    turns = [requests[a:b] for a, b in zip(starts, starts[1:])]
    assert all(turns), [len(t) for t in turns]

    for k in range(1, len(turns)):
        before, now = turns[k - 1], turns[k][0]
        assert now["tools"] == before[0]["tools"], k
        # The plan → learn switch changes the session-mode block of the system prompt once (the tools, which lead
        # the cached prefix, stay); learn turns keep it byte-identical.
        assert (now["system"] == before[0]["system"]) == (k > 1), k
        # The earlier turn's first request (its history, snapshots and user words) is a prefix of this turn's
        # request, so the cache entry written then is read now.
        first = plain(before[0]["messages"])
        assert plain(now["messages"])[:len(first)] == first, k
        # The earlier turn's last request, too, apart from its own thinking blocks (dropped at the turn boundary,
        # as the API does for earlier turns).
        last = plain(before[-1]["messages"], thinking=False)
        got = plain(now["messages"], thinking=False)
        assert got[:len(last)] == last, k
        # Only the new user content (and the previous turn's final answer) follows.
        assert len(wire(got)) > len(wire(last))
