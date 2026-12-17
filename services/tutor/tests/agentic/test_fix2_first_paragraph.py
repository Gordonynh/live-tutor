"""V13-FIX2 item 4: a plan turn shows a first paragraph after one model call, not three (docs/handoff/V13-FIX2.md §4).

V13-EVAL: plan turns went ask_user → mastery_profile → mastery_build and showed their first paragraph after 16–18 s,
because ``mastery_loop.v1.yaml`` told the tutor to leave the text empty in a tool round. ``mastery_loop.v2.yaml`` asks
for one short sentence to the learner in the first round of a turn that starts with tools. This test puts a fixed
latency in front of every model call (a slow provider) and measures when the first ``para`` event comes, for the two
shapes of the same plan turn: v1's (tools first, text at the end) and v2's (a sentence, then the same tools)."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib.util
import time
from pathlib import Path
from typing import Any

from contracts import TurnCreate
from tutor.agentic.sse import TurnEvents
from tutor.testing.agent_script import Call, FakeChatClient, Round

_spec = importlib.util.spec_from_file_location("_mastery_api_fixtures_fp", Path(__file__).with_name("test_mastery_api.py"))
_api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_api)  # type: ignore[union-attr]
_seams, world, client, tutor = _api._seams, _api.world, _api.client, _api.tutor  # noqa: F811 - fixtures
API, play = _api.API, _api.play

LATENCY_S = 0.3  # before the first event of every model call


class SlowClient(FakeChatClient):
    async def stream_events(self, req):  # type: ignore[override]
        await asyncio.sleep(LATENCY_S)
        async for event in super().stream_events(req):
            yield event


def _first_para_s(monkeypatch, tutor, sid: str, rounds: list[Round]) -> tuple[float, list[str]]:
    stamps: list[tuple[str, float]] = []
    emit = TurnEvents.emit

    def stamped(self, t: str, **fields: Any):
        stamps.append((t, time.monotonic()))
        return emit(self, t, **fields)

    monkeypatch.setattr(TurnEvents, "emit", stamped)
    events = play(tutor, sid, rounds, TurnCreate(text="帮我把「开口方向与对称轴」排成一份学习大纲。", stage="plan"))
    monkeypatch.setattr(TurnEvents, "emit", emit)
    start = next(at for t, at in stamps if t == "turn")
    first = next(at for t, at in stamps if t == "para")
    return first - start, [e["t"] for e in events]


def test_a_sentence_before_the_first_tools_shows_after_one_call(world, client, tutor, monkeypatch) -> None:
    slow = SlowClient([Round(text="好。")])
    world.targets["answerer"] = dataclasses.replace(world.targets["answerer"], client=slow, model="claude-fake")
    tutor.answerer = slow
    build = Call("mastery_build", {"path_name": "二次函数", "modules": [
        {"name": "图像", "objective": "读懂二次函数的图像",
         "knowledge_points": [{"name": "开口方向与对称轴", "type": "procedure"}]}]})

    out = client.post(f"{API}/from-library", json={"topic_id": "math.ineq.quad"}).json()
    v1, order1 = _first_para_s(monkeypatch, tutor, out["session_id"], [
        Round(calls=(Call("mastery_status", {}),)), Round(calls=(build,)), Round(text="大纲排好了。")])
    assert "第一轮" in slow.calls[0].system  # the v2 pack is the one sent

    other = client.post(API, json={"goal": "学会二次函数的图像"}).json()
    sid2 = world.sessions.create(None, None, None, "导学", mode="mastery", path_id=other["path_id"])["id"]
    v2, order2 = _first_para_s(monkeypatch, tutor, sid2, [
        Round(text="我先看看你的进度，再排大纲。", calls=(Call("mastery_status", {}),)), Round(calls=(build,)),
        Round(text="大纲排好了。")])

    print(f"\nfirst paragraph with {LATENCY_S:.1f} s per call: v1 shape {v1:.2f} s, v2 shape {v2:.2f} s")
    assert v1 >= 3 * LATENCY_S  # after the third call
    assert v2 < 1.6 * LATENCY_S  # after the first call
    assert order2.index("para") < order2.index("tool")  # the sentence comes before the first tool row
