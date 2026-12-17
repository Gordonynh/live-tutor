"""WP13-2 acceptance (docs/V13-ARCH.md §9.2): the ported loop, driven by a scripted client.

Every case runs the real ``AgenticChatPipeline`` with live-tutor's own defaults (chat params from
``services.config``, the zh prompt pack, the built-in tool registry) and swaps only the model client,
through the same seam the turn runtime will use (``set_client_factory``).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from agentic_loop_fakes import Call, ScriptedChatClient, Turn, chunk, collect_events
from tutor.agentic.agents.chat.agentic_pipeline import AgenticChatPipeline
from tutor.agentic.core.context import TurnRuntimeContext, UnifiedContext
from tutor.agentic.core.stream import StreamEvent, StreamEventType
from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from tutor.agentic.runtime.agentic.client import set_client_factory
from tutor.agentic.runtime.registry.tool_registry import get_tool_registry
from tutor.agentic.runtime.stream_bus import StreamBus
from tutor.agentic.services.config import get_chat_params


class ProbeTool(BaseTool):
    """A cheap research-style tool, so the model has a reason to keep exploring."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="probe",
            description="Look something up.",
            parameters=[ToolParameter(name="query", type="string", description="what to look up")],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append({k: v for k, v in kwargs.items() if k != "event_sink"})
        return ToolResult(content=f"found {len(self.calls)}")


def _install(client: ScriptedChatClient) -> None:
    set_client_factory(lambda _config: client)


async def _run(context: UnifiedContext, *, tools: list[str] | None = None) -> list[StreamEvent]:
    pipeline = AgenticChatPipeline(language="zh")
    if tools is not None:
        pipeline._compose_enabled_tools = lambda _context: list(tools)
    bus = StreamBus()
    events, consumer = await collect_events(bus)
    await pipeline.run(context, bus)
    await asyncio.sleep(0)
    await bus.close()
    await consumer
    return events


def _result(events: list[StreamEvent]) -> StreamEvent:
    return next(e for e in reversed(events) if e.type == StreamEventType.RESULT)


def _tool_names(request: dict[str, Any]) -> list[str]:
    return [tool["function"]["name"] for tool in request.get("tools") or []]


@pytest.mark.asyncio
async def test_fast_path_is_one_call() -> None:
    client = ScriptedChatClient([Turn(text="等差数列的通项是 $a_n = a_1 + (n-1)d$。")])
    _install(client)

    events = await _run(UnifiedContext(session_id="s", user_message="等差数列通项是什么"))

    assert client.call_count == 1
    result = _result(events)
    assert result.metadata["response"] == "等差数列的通项是 $a_n = a_1 + (n-1)d$。"
    assert result.metadata["completed"] is True
    # The chat pack and the always-on tool reach the request.
    system = client.calls[0]["messages"][0]["content"]
    assert system.startswith("## general\n这一步是代理辅导。")
    assert "ask_user" in _tool_names(client.calls[0])


@pytest.mark.asyncio
async def test_ask_user_pauses_and_the_turn_resumes_in_protocol() -> None:
    question = {"questions": [{"id": "q1", "prompt": "想先看哪一问？", "options": [{"label": "第一问"}, {"label": "第二问"}]}]}
    client = ScriptedChatClient(
        [
            Turn(text="我先确认一下。", calls=(Call("ask_user", question, id="ask-1"),)),
            Turn(text="好，我们讲第二问。"),
        ]
    )
    _install(client)
    replies: list[str] = []

    async def _wait() -> dict[str, Any]:
        replies.append("asked")
        return {"text": "", "answers": [{"questionId": "q1", "text": "第二问"}]}

    events = await _run(
        UnifiedContext(
            session_id="s",
            user_message="讲讲这道数列题",
            runtime=TurnRuntimeContext(wait_for_user_reply=_wait),
        )
    )

    assert replies == ["asked"]
    assert client.call_count == 2
    resumed = client.calls[1]["messages"]
    assistant = next(m for m in resumed if m.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"] == "ask-1"
    tool_reply = next(m for m in resumed if m.get("role") == "tool")
    assert tool_reply["tool_call_id"] == "ask-1"
    assert "第二问" in str(tool_reply["content"])
    assert _result(events).metadata["response"] == "好，我们讲第二问。"
    assert any(e.type == StreamEventType.TOOL_CALL and e.content == "ask_user" for e in events)


@pytest.mark.asyncio
async def test_round_budget_exhaustion_goes_to_a_tool_free_finish() -> None:
    params = get_chat_params()
    assert (params["max_rounds"], params["settlement_rounds"]) == (4, 0)
    probe = ProbeTool()
    get_tool_registry().register(probe)
    explore = [Turn(calls=(Call("probe", {"query": f"q{i}"}),)) for i in range(4)]
    client = ScriptedChatClient([*explore, Turn(text="根据查到的内容，答案是 3。")])
    _install(client)

    events = await _run(UnifiedContext(session_id="s", user_message="帮我查"), tools=["probe"])

    # 4 exploring rounds + 1 forced finish (§10.5).
    assert client.call_count == 5
    assert len(probe.calls) == 4
    assert all("probe" in _tool_names(call) for call in client.calls[:4])
    assert "tools" not in client.calls[4]
    assert "预算已用尽" in str(client.calls[4]["messages"][-1]["content"])
    assert _result(events).metadata["response"] == "根据查到的内容，答案是 3。"


@pytest.mark.asyncio
async def test_truncated_round_continues() -> None:
    client = ScriptedChatClient(
        [
            Turn(text="第一步：把首项代入，", finish="length"),
            Turn(text="第二步：求出公差 d = 2。"),
        ]
    )
    _install(client)

    events = await _run(UnifiedContext(session_id="s", user_message="解这道题"))

    assert client.call_count == 2
    continuation = str(client.calls[1]["messages"][-1]["content"])
    assert "token 上限" in continuation
    assert any(
        m.get("role") == "assistant" and "第一步" in str(m.get("content"))
        for m in client.calls[1]["messages"]
    )
    assert "第二步" in _result(events).metadata["response"]


@pytest.mark.asyncio
async def test_reasoning_only_rounds_get_two_levels_of_nudge() -> None:
    client = ScriptedChatClient(
        [
            Turn(reasoning="先想想通项……"),
            Turn(reasoning="还在想……"),
            Turn(text="公差是 2。"),
        ]
    )
    _install(client)

    events = await _run(UnifiedContext(session_id="s", user_message="公差是多少"))

    assert client.call_count == 3
    first = str(client.calls[1]["messages"][-1]["content"])
    second = str(client.calls[2]["messages"][-1]["content"])
    assert "只输出了内部推理" in first
    assert "不要再继续推演" in second
    assert "不要再继续推演" not in first
    assert _result(events).metadata["response"] == "公差是 2。"


@pytest.mark.asyncio
async def test_text_format_tool_calls_are_parsed_and_run() -> None:
    probe = ProbeTool()
    get_tool_registry().register(probe)
    dsml = (
        '<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="probe">'
        '<｜｜DSML｜｜parameter name="query" string="true">数列</｜｜DSML｜｜parameter>'
        "</｜｜DSML｜｜invoke></｜｜DSML｜｜tool_calls>"
    )
    client = ScriptedChatClient(
        [
            [chunk(content=dsml[i : i + 7]) for i in range(0, len(dsml), 7)] + [chunk(finish_reason="stop")],
            Turn(text="查到了。"),
        ]
    )
    _install(client)

    events = await _run(UnifiedContext(session_id="s", user_message="查一下"), tools=["probe"])

    assert probe.calls == [{"query": "数列"}]
    assert client.call_count == 2
    tool_reply = next(m for m in client.calls[1]["messages"] if m.get("role") == "tool")
    assert tool_reply["content"] == "found 1"
    streamed = "".join(e.content for e in events if e.type == StreamEventType.CONTENT)
    assert "DSML" not in streamed
    assert _result(events).metadata["response"] == "查到了。"


def test_scripted_rounds_serialise_arguments_as_json() -> None:
    call = Call("ask_user", {"questions": [{"prompt": "数列？"}]})
    assert json.loads(call.arguments) == {"questions": [{"prompt": "数列？"}]}
    assert "数列" in call.arguments
