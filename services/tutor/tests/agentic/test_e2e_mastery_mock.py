"""V13-FIX1 (docs/V13-ARCH.md §10 item 7): the ``agent`` scenario's guided-learning rounds against the real tutor app.

The whole tutor (``create_app``, a temporary data dir) talks to the in-process provider mock over HTTP; the mock answers
the mastery loop (system prompt 「这一步是导学」) from ``tutor.testing.scenarios_v13``. The browser test
``apps/web/e2e/v13-learn.spec.ts`` drives the same rounds through the page: a library topic → plan (``mastery_build``) →
learn (``mastery_quiz``, verified, no key on the wire) → 「二分之根号二」 graded by the kernel → after the engine's three
right answers the point is mastered.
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

PLAN_OPENING = f"帮我把「{S.M_POINT}」排成一份学习大纲。"  # what the page sends (agent/mode.ts)
KEY_FORMS = (S.M_KEY, "\\frac{\\sqrt2}{2}", "√2/2")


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
        base = provider_mock.anthropic_base
        r = c.post("/api/settings/connections", json={"name": "mock", "kind": "anthropic", "base_url": base,
                                                      "api_key": KEY, "preset": "custom_anthropic"})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        assert c.post(f"/api/settings/connections/{cid}/detect").status_code == 200
        r = c.put("/api/settings/roles", json={"assign": [
            {"role": "answerer", "binding": {"connection": cid, "model": "claude-haiku-5-5"}}]})
        assert r.status_code == 200, r.text
        yield c


def turn(c: TestClient, sid: str, text: str = "", **body: Any) -> tuple[list[dict[str, Any]], str]:
    with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": text, **body}) as r:
        assert r.status_code == 200, r.read()
        lines = list(r.iter_lines())
    return [json.loads(x[5:]) for x in lines if x.startswith("data:")], "\n".join(lines)


def paras(events: list[dict[str, Any]]) -> list[str]:
    return [e["text"] for e in events if e["t"] == "para"]


def cards(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["card"] for e in events if e["t"] == "card"]


def point_of(c: TestClient, pid: str) -> dict[str, Any]:
    outline = c.get(f"/api/mastery/topics/{pid}/outline").json()
    return next(kp for kp in outline["cards"] if kp["name"] == S.M_POINT)


def test_plan_learn_answer_until_the_point_is_mastered(app: TestClient, scenario: S.AgentScenario) -> None:
    out = app.post("/api/mastery/topics/from-library", json={"topic_id": "math.solid.line_plane"}).json()
    sid, pid = out["session_id"], out["topic"]["path_id"]

    events, wire = turn(app, sid, PLAN_OPENING, stage="plan")
    assert S.M_PLAN_DONE in paras(events) and events[-1]["t"] == "done"
    assert "THINK" not in wire
    assert point_of(app, pid)["status"] != "mastered"

    for k in range(3):
        message = f"开始学「{S.M_POINT}」。" if k == 0 else f"再练一道「{S.M_POINT}」。"
        events, wire = turn(app, sid, message, stage="learn")
        [card] = [x for x in cards(events) if x.get("kind") == "quiz"]
        assert card["verified"] is True and card["question_type"] == "short"
        assert not any(f in wire for f in KEY_FORMS) and "THINK" not in wire

        events, wire = turn(app, sid, quiz={"question_id": card["question_id"], "answer": S.M_ANSWER}, stage="learn")
        result = next(x["result"] for x in cards(events) if x.get("result"))
        assert result["outcome"] == "right" and result["grader"] == "judge", result
        assert "THINK" not in wire
        status = point_of(app, pid)["status"]
        assert (status == "mastered") == (k == 2), (k, status)
    assert scenario.seen["mastery:quiz"] == 3
