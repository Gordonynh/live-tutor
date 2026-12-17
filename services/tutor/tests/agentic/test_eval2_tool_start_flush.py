"""V13-EVAL2: a round's opening sentence is shown when its tool calls start, not when their arguments end.

The real-model recheck after V13-FIX2 found Claude Haiku 5.5 following mastery_loop.v2 (「我先问你几个小问题，再帮你排大纲。」
in the first round, then ``ask_user``), yet the first paragraph came only at the end of that call, 5–6 s in: the
sentence has no blank line after it, so ``ParaGate`` held it until the round ended, i.e. until the long tool
arguments had streamed. The loop now sends a ``tool_args_started`` progress event at the round's first tool-call
delta and the turn flushes the gate there. Here the tool arguments take ``ARGS_S`` to stream after the call starts."""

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

_spec = importlib.util.spec_from_file_location("_mastery_api_fixtures_e2", Path(__file__).with_name("test_mastery_api.py"))
_api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_api)  # type: ignore[union-attr]
_seams, world, client, tutor = _api._seams, _api.world, _api.client, _api.tutor  # noqa: F811 - fixtures
API, play = _api.API, _api.play

ARGS_S = 0.5  # the tool arguments stream this long after the first tool-call delta


class SlowArgsClient(FakeChatClient):
    async def stream_events(self, req):  # type: ignore[override]
        started = False
        async for event in super().stream_events(req):
            if event.kind == "tool_call_delta" and event.args_delta and not started:
                started = True
                await asyncio.sleep(ARGS_S)
            yield event


def test_the_opening_sentence_is_shown_when_the_tool_call_starts(world, client, tutor, monkeypatch) -> None:
    slow = SlowArgsClient([Round(text="好。")])
    world.targets["answerer"] = dataclasses.replace(world.targets["answerer"], client=slow, model="claude-fake")
    tutor.answerer = slow
    out = client.post(f"{API}/from-library", json={"topic_id": "math.ineq.quad"}).json()

    stamps: list[tuple[str, float, dict[str, Any]]] = []
    emit = TurnEvents.emit

    def stamped(self, t: str, **fields: Any):
        stamps.append((t, time.monotonic(), fields))
        return emit(self, t, **fields)

    monkeypatch.setattr(TurnEvents, "emit", stamped)
    play(tutor, out["session_id"], [
        Round(text="我先看看你的进度，再排大纲。", calls=(Call("mastery_status", {}),)), Round(text="大纲排好了。")],
        TurnCreate(text="帮我把「开口方向与对称轴」排成一份学习大纲。", stage="plan"))
    monkeypatch.setattr(TurnEvents, "emit", emit)

    start = next(at for t, at, _ in stamps if t == "turn")
    paras = [(at - start, f["text"]) for t, at, f in stamps if t == "para"]
    tool_at = next(at - start for t, at, _ in stamps if t == "tool")
    assert paras[0][1] == "我先看看你的进度，再排大纲。"
    assert paras[0][0] < ARGS_S * 0.6, paras  # before the arguments finished streaming
    assert paras[0][0] < tool_at
    assert [p for _, p in paras] == ["我先看看你的进度，再排大纲。", "大纲排好了。"]  # nothing doubled or split
