"""WP13-5 (docs/V13-ARCH.md §4, §8, §9.2): the client adapter, the turn runtime, the session store, the SSE bridge,
the per-turn limits and the turn routes.

The model is scripted: ``tutor.testing.agent_script.FakeChatClient`` in process, and the provider mock's scripted
tool rounds through the real Anthropic / OpenAI-compatible clients (signed thinking blocks, ``reasoning_content``).
The loop's capability registry is emptied for these tests so they do not depend on the guided-learning port's state
(WP13-3); everything else is the real chat loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import AskAnswer, AskReply, Cost, TurnCreate
from tutor.agentic import limits as L
from tutor.agentic.api.turns import build_turn_router
from tutor.agentic.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from tutor.agentic.runtime.agentic.client import (ProviderOpenAIAdapter, chat_messages, set_client_factory,
                                                  tool_specs)
from tutor.agentic.session_store import AgentSessionStore
from tutor.agentic.sse import ParaGate, clean_text, encode
from tutor.agentic.turns import CAP_TEXT, ModelTarget, TurnHub
from tutor.providers.base import ChatEvent, ProviderError, ResolvedConnection
from tutor.sessions.store import SessionStore
from tutor.testing import KEY
from tutor.testing.agent_script import AgentScript, Call, FakeChatClient, Round
from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401

SECRET_Q = "求证二面角QQQ七十三"
SECRET_A = "答案是AAA四十二"
SECRET_ARG = "参数ARG九十九"
SECRET_THINK = "THINK秘密推理"


# ---------------------------------------------------------------- fixtures


class Probe(BaseTool):
    """A cheap research tool: gives the model a reason to keep exploring."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.gate: asyncio.Event | None = None  # set: each call waits for it
        self.entered = asyncio.Event()

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(name="probe", description="Look something up.",
                              parameters=[ToolParameter(name="query", type="string", description="what")])

    async def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append({k: v for k, v in kwargs.items() if k != "event_sink"})
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        return ToolResult(content=f"found {len(self.calls)}", metadata={"summary": f"{len(self.calls)} 条"})


@pytest.fixture(autouse=True)
def _loop_globals(monkeypatch):
    from tutor.agentic.agents.loop.pipeline import AgenticLoopPipeline
    from tutor.agentic.capabilities import registry
    from tutor.agentic.runtime.registry.tool_registry import get_tool_registry, reset_tool_registry
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    reset_tool_registry()
    clear_capability_overrides()
    get_prompt_manager().clear_cache()
    monkeypatch.setattr(registry, "BUILTIN_LOOP_CAPABILITY_SPECS", ())
    probe = Probe()
    get_tool_registry().register(probe)
    monkeypatch.setattr(AgenticLoopPipeline, "_compose_enabled_tools", lambda self, ctx: ["probe", "ask_user"])
    yield probe
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()


@pytest.fixture
def probe(_loop_globals) -> Probe:
    return _loop_globals


@pytest.fixture
def store(tmp_path: Path) -> AgentSessionStore:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    return AgentSessionStore(sessions)


class FakeSpend:
    def __init__(self, total: float = 0.0, cap: float = 3.0) -> None:
        self.total, self.cap, self.rows = total, cap, []

    def agent_total(self, unit: str) -> float:
        return self.total

    def agent_cap(self, unit: str) -> Cost:
        return Cost(amount=self.cap, unit=unit)  # type: ignore[arg-type]

    def add(self, scope: str, ref: str, cost: Cost) -> None:
        self.rows.append((scope, ref, cost.unit, cost.amount))


def target(client: Any, *, max_output: int | None = None) -> ModelTarget:
    return ModelTarget(client=client, model="m-1", label="fake:m-1", binding="fake", max_output=max_output)


def make_hub(store: AgentSessionStore, client: Any, **kw: Any) -> TurnHub:
    spend = kw.pop("spend", FakeSpend())
    max_output = kw.pop("max_output", None)
    return TurnHub(store, lambda role: target(client, max_output=max_output) if client else None, spend, **kw)


def chat_session(store: AgentSessionStore, mode: str = "chat", path_id: str | None = None) -> str:
    return store.sessions.create(None, None, None, "新对话", mode=mode, path_id=path_id)["id"]


async def run_turn(hub: TurnHub, sid: str, text: str = "什么是二面角") -> list[dict[str, Any]]:
    state, turn = hub.start(sid, TurnCreate(text=text))
    assert state == "started"
    await asyncio.wait_for(turn.task, 10)
    return turn.events.events


def names(events: list[dict[str, Any]]) -> list[str]:
    return [e["t"] for e in events]


def wire(events: list[dict[str, Any]]) -> str:
    return "".join(encode(e) for e in events)


def logged(caplog) -> str:
    """What the process would log: our own loggers at every level, third-party libraries at INFO and above (their
    DEBUG output, such as an HTTP SDK echoing a request body, is off in production)."""
    return "\n".join(r.getMessage() for r in caplog.records
                     if r.name.startswith("tutor") or r.levelno >= logging.INFO)


class Gated:
    """A ``ToolChatClient`` around a ``FakeChatClient`` that stops before round ``at`` (0-based) until ``gate`` is
    set; ``hang_text``: instead, stream this text and then wait forever."""

    name = "gated"

    def __init__(self, inner: FakeChatClient, at: int, hang_text: str | None = None) -> None:
        self.inner, self.at, self.hang_text = inner, at, hang_text
        self.gate = asyncio.Event()
        self.reached = asyncio.Event()
        self.n = 0

    @property
    def calls(self):
        return self.inner.calls

    def takes_tools(self, model: str) -> bool:
        return True

    async def stream_events(self, req):
        n, self.n = self.n, self.n + 1
        if n == self.at:
            self.reached.set()
            if self.hang_text is not None:
                self.inner.calls.append(req)
                yield ChatEvent(kind="text", text=self.hang_text)
                await asyncio.Event().wait()
            await self.gate.wait()
        async for e in self.inner.stream_events(req):
            yield e

    async def aclose(self) -> None:
        return None


# ---------------------------------------------------------------- adapter


def test_adapter_carries_thinking_and_reasoning_back_and_sorts_tools() -> None:
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "问题"},
        {"role": "user", "content": [{"type": "text", "text": "补充"}]},
        {"role": "assistant", "content": "我查一下", "reasoning_content": "R1",
         "thinking_blocks": [{"type": "thinking", "thinking": "T1", "signature": "sig1"},
                             {"type": "redacted_thinking", "data": "D1"}],
         "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "probe", "arguments": "{\"q\":1}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "probe", "content": "found"},
        {"role": "system", "content": "[Context checkpoint]"},
    ]
    system, msgs = chat_messages(messages)
    assert system == "SYS"
    assert [m.role for m in msgs] == ["user", "assistant", "tool", "user"]
    assert msgs[0].text == "问题\n\n补充"
    a = msgs[1]
    assert a.reasoning == "R1" and a.tool_calls[0].id == "c1" and a.tool_calls[0].arguments == '{"q":1}'
    assert a.thinking[0].signature == "sig1" and a.thinking[1].redacted and a.thinking[1].data == "D1"
    assert msgs[2].tool_call_id == "c1" and msgs[3].text == "[Context checkpoint]"
    specs = tool_specs([{"type": "function", "function": {"name": n, "parameters": {"type": "object"}}}
                        for n in ("zeta", "ask_user", "probe")])
    assert [s.name for s in specs] == ["ask_user", "probe", "zeta"]


def test_adapter_keeps_tools_on_the_tool_free_finish_and_maps_finish_reasons() -> None:
    adapter = ProviderOpenAIAdapter(FakeChatClient([Round(text="x")]), model="m-1", effort="low", max_output=900)
    tools = [{"type": "function", "function": {"name": "probe", "parameters": {"type": "object"}}}]
    first = adapter.request({"messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "u"}],
                             "tools": tools, "tool_choice": "auto", "max_tokens": 1500})
    assert first.tool_choice == "auto" and first.max_tokens == 900 and first.effort == "low"
    assert first.cache_prefix == len(first.messages)
    finish = adapter.request({"messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "u"}],
                              "max_tokens": 1500})
    assert finish.tools == first.tools and finish.tool_choice == "none"

    async def chunks(round_: Round) -> list[Any]:
        a = ProviderOpenAIAdapter(FakeChatClient([round_]), model="m")
        stream = await a.chat.completions.create(messages=[{"role": "user", "content": "u"}], stream=True)
        return [c async for c in stream]

    for finish_reason, wire_reason in (("refusal", "content_filter"), ("length", "length")):
        got = asyncio.run(chunks(Round(text="半", finish=finish_reason)))
        assert got[-1].choices[0].finish_reason == wire_reason
    got = asyncio.run(chunks(Round(text="", calls=(Call("probe", {"query": "a"}, id="k1"),), pieces=3)))
    deltas = [c.choices[0].delta.tool_calls[0] for c in got if c.choices and c.choices[0].delta.tool_calls]
    assert deltas[0].id == "k1" and "".join(d.function.arguments or "" for d in deltas) == '{"query":"a"}'
    usage = next(c.usage for c in got if c.usage)
    assert usage["prompt_tokens"] == 25 and usage["prompt_tokens_details"]["cached_tokens"] == 0


# ---------------------------------------------------------------- SSE pieces


def test_paragraph_gate_and_cleaning() -> None:
    gate = ParaGate()
    assert gate.feed("第一段，") == []
    assert gate.feed("还在第一段。\n\n第二") == ["第一段，还在第一段。"]
    assert gate.feed("段$$\na=1\n\nb=2\n$$ 完\n\n```\nx\n\ny\n```\n\n尾") == ["第二段$$\na=1\n\nb=2\n$$ 完",
                                                                       "```\nx\n\ny\n```"]
    assert gate.flush() == "尾" and gate.flush() is None
    assert clean_text("a‮b\u0007c<think>想</think>d<think>未完") == "abcd<think>未完"


# ---------------------------------------------------------------- the turn


async def test_fast_path_event_order_and_storage(store) -> None:
    client = FakeChatClient([Round(text="**二面角**是两个半平面组成的图形。\n\n它的大小用平面角来量。",
                                   usage={"input_tokens": 100, "output_tokens": 30})])
    spend = FakeSpend()
    hub = make_hub(store, client, spend=spend)
    sid = chat_session(store)
    events = await run_turn(hub, sid)
    assert names(events) == ["turn", "stage", "para", "para", "stage", "result", "done"]
    assert [e["seq"] for e in events] == list(range(len(events)))
    assert events[-1]["reason"] == "end" and events[0]["mode"] == "chat"
    assert [e["index"] for e in events if e["t"] == "para"] == [0, 1]
    assert len(client.calls) == 1
    msgs = store.sessions.messages(sid)
    assert [m["kind"] for m in msgs] == ["chat", "reply"]
    assert msgs[1]["text"] == "**二面角**是两个半平面组成的图形。\n\n它的大小用平面角来量。"
    assert msgs[1]["id"] == events[-2]["message_id"] and msgs[1]["extra"]["turn_id"] == events[0]["turn_id"]
    turn = store.get_turn(events[0]["turn_id"])
    assert turn["status"] == "end" and turn["usage"]["calls"] == 1 and turn["usage"]["input_tokens"] == 100
    assert turn["usage"]["prompt"]["file"] == "agentic_chat.v3.yaml"  # V14-FIX1
    assert store.model_turn(events[0]["turn_id"])["messages"][-1]["role"] == "assistant"
    assert spend.rows and spend.rows[0][:3] == ("chat", sid, "wtok")
    assert store.sessions.get(sid)["title"] == "什么是二面角"  # the default title gave way to the first message


async def test_tool_rows_never_carry_arguments(store, probe) -> None:
    client = FakeChatClient([Round(text="我先查一下。", calls=(Call("probe", {"query": SECRET_ARG}),)),
                             Round(text="查到了。")])
    hub = make_hub(store, client)
    sid = chat_session(store)
    events = await run_turn(hub, sid)
    assert names(events) == ["turn", "stage", "para", "tool", "tool_done", "para", "stage", "result", "done"]
    tool = next(e for e in events if e["t"] == "tool")
    assert tool["name"] == "probe" and "show" not in tool
    assert next(e for e in events if e["t"] == "tool_done") == {"t": "tool_done", "seq": 4, "call_id": tool["call_id"],
                                                                 "ok": True, "summary": "1 条"}
    assert [e["round"] for e in events if e["t"] == "para"] == [0, 1]
    assert SECRET_ARG not in wire(events) and probe.calls == [{"query": SECRET_ARG}]
    reply = store.sessions.messages(sid)[1]
    assert reply["extra"]["tools"] == [{"call_id": tool["call_id"], "name": "probe", "label": "老师在准备", "ok": True,
                                        "summary": "1 条"}]
    assert SECRET_ARG not in json.dumps(reply, ensure_ascii=False)


async def test_ask_user_card_waits_and_the_turn_resumes(store) -> None:
    ask = {"questions": [{"prompt": "想先看哪一问？", "options": [{"label": "第一问"}, {"label": "第二问"}]}]}
    client = FakeChatClient([Round(text="我确认一下。", calls=(Call("ask_user", ask, id="ask-1"),)),
                             Round(text="好，讲第二问。")])
    hub = make_hub(store, client)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text="讲讲这道题"))
    for _ in range(200):
        if turn.events.events[-1]["t"] == "wait":
            break
        await asyncio.sleep(0.01)
    tail = names(turn.events.events)
    assert tail[-4:] == ["tool", "tool_done", "card", "wait"]
    card = turn.events.events[-2]
    assert card["card"]["kind"] == "ask" and card["card"]["call_id"] == "ask-1"
    assert card["card"]["questions"][0]["id"] == "q1"
    assert turn.events.events[-1]["call_id"] == "ask-1"
    with pytest.raises(Exception) as info:
        hub.reply(sid, turn.turn_id, AskReply(call_id="ask-9", answers=[AskAnswer(question_id="q1", text="x")]))
    assert getattr(info.value, "status", None) == 409
    hub.reply(sid, turn.turn_id, AskReply(call_id="ask-1", answers=[AskAnswer(question_id="q1", text="第二问")]))
    await asyncio.wait_for(turn.task, 10)
    assert turn.events.events[-1]["reason"] == "end"
    tool_msg = next(m for m in client.calls[1].messages if m.role == "tool")
    assert tool_msg.tool_call_id == "ask-1" and "第二问" in tool_msg.text
    kinds = [m["kind"] for m in store.sessions.messages(sid)]
    assert kinds == ["chat", "reply", "asku"]
    asku = store.sessions.messages(sid)[2]
    assert asku["id"] == card["message_id"] and asku["extra"]["card"]["answers"] == [{"question_id": "q1",
                                                                                     "text": "第二问"}]
    with pytest.raises(Exception) as info:
        hub.reply(sid, turn.turn_id, AskReply(text="晚了"))
    assert getattr(info.value, "status", None) == 409


async def test_ask_user_timeout_ends_the_turn(store) -> None:
    client = FakeChatClient([Round(calls=(Call("ask_user", {"questions": [{"prompt": "哪一问？"}]}),)),
                             Round(text="不该到这里")])
    hub = make_hub(store, client, ask_wait_s=0.05)
    events = await run_turn(hub, chat_session(store))
    assert events[-1]["reason"] == "timeout" and len(client.calls) == 1


async def test_reasoning_is_carried_back_and_never_shown(store, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    client = FakeChatClient([Round(reasoning=SECRET_THINK, calls=(Call("probe", {"query": "q"}),)),
                             Round(text="好了。")])
    hub = make_hub(store, client)
    events = await run_turn(hub, chat_session(store))
    assert events[-1]["reason"] == "end"
    assistant = next(m for m in client.calls[1].messages if m.role == "assistant")
    assert assistant.reasoning == SECRET_THINK
    assert SECRET_THINK not in wire(events) and SECRET_THINK not in logged(caplog)


async def test_anthropic_signed_thinking_round_trip_through_the_mock(store, provider_mock, caplog) -> None:
    from tutor.providers.anthropic import AnthropicChat

    caplog.set_level(logging.DEBUG)
    provider_mock.cfg.agent = AgentScript([Round(reasoning=SECRET_THINK, text="我查一下。",
                                                 calls=(Call("probe", {"query": "a"}), Call("probe", {"query": "b"})),
                                                 pieces=5),
                                           Round(reasoning=SECRET_THINK, text="查完了，答案见上。")])
    conn = ResolvedConnection(id="a", name="A", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY)
    client = AnthropicChat(conn, retry_delays=())
    hub = TurnHub(store, lambda role: ModelTarget(client=client, model="claude-opus-5-5", label="a:claude-opus-5-5",
                                                  binding="a"), FakeSpend())
    events = await run_turn(hub, chat_session(store))
    assert events[-1]["reason"] == "end", events
    bodies = [e["body"] for e in provider_mock.cfg.log if e["path"].endswith("/v1/messages")]
    assert len(bodies) == 2
    last_assistant = [m for m in bodies[1]["messages"] if m["role"] == "assistant"][-1]
    assert last_assistant["content"][0]["type"] == "thinking" and last_assistant["content"][0]["signature"]
    assert [t["name"] for t in bodies[0]["tools"]] == sorted(t["name"] for t in bodies[0]["tools"])
    assert bodies[0]["tools"] == bodies[1]["tools"] and bodies[0]["system"] == bodies[1]["system"]
    assert SECRET_THINK not in wire(events) and SECRET_THINK not in logged(caplog)
    await client.aclose()


async def test_deepseek_reasoning_content_round_trip_through_the_mock(store, provider_mock) -> None:
    from tutor.providers.openai_compat import OpenAICompatChat

    provider_mock.cfg.openai_models.append("deepseek-reasoner")
    provider_mock.cfg.agent = AgentScript([Round(reasoning=SECRET_THINK, calls=(Call("probe", {"query": "a"}),)),
                                           Round(reasoning=SECRET_THINK, text="答完。")])
    conn = ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base, api_key=KEY,
                              preset="deepseek")
    client = OpenAICompatChat(conn, retry_delays=())
    hub = TurnHub(store, lambda role: ModelTarget(client=client, model="deepseek-reasoner", label="o:ds",
                                                  binding="o"), FakeSpend())
    events = await run_turn(hub, chat_session(store))
    assert events[-1]["reason"] == "end", events
    assert SECRET_THINK not in wire(events)
    await client.aclose()


async def test_disconnect_and_read_on_without_duplicates_or_loss(store) -> None:
    inner = FakeChatClient([Round(text="第一段。\n\n第二段。", calls=(Call("probe", {"query": "a"}),)),
                            Round(text="第三段。\n\n第四段。")])
    client = Gated(inner, at=1)
    hub = make_hub(store, client)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text="讲讲"))
    seen: list[dict[str, Any]] = []
    reader = turn.events.subscribe(0)
    async for event in reader:
        seen.append(event)
        if event["t"] == "tool_done":
            break
    await reader.aclose()  # the page went away mid-turn
    assert not turn.events.done
    await asyncio.wait_for(client.reached.wait(), 5)
    client.gate.set()
    await asyncio.wait_for(turn.task, 10)  # the turn went on without a reader
    rest = [e async for e in turn.events.subscribe(seen[-1]["seq"] + 1)]
    allseq = [e["seq"] for e in seen + rest]
    assert allseq == list(range(len(turn.events.events)))
    paras = [e["text"] for e in seen + rest if e["t"] == "para"]
    assert paras == ["第一段。", "第二段。", "第三段。", "第四段。"]
    assert store.sessions.messages(sid)[1]["text"] == "\n\n".join(paras)
    assert store.get_turn(turn.turn_id)["status"] == "end"


async def test_cancel_cuts_and_keeps_the_text(store) -> None:
    client = Gated(FakeChatClient([Round(text="不会到这里")]), at=0, hang_text="先说一段。\n\n再说半")
    hub = make_hub(store, client)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text="讲讲"))
    await asyncio.wait_for(client.reached.wait(), 5)
    for _ in range(100):
        if any(e["t"] == "para" for e in turn.events.events):
            break
        await asyncio.sleep(0.01)
    hub.cancel(sid, turn.turn_id)
    await asyncio.wait_for(turn.task, 10)
    events = turn.events.events
    assert names(events)[-2:] == ["result", "done"] and events[-1]["reason"] == "cut"
    reply = store.sessions.messages(sid)[1]
    assert reply["text"] == "先说一段。\n\n再说半" and reply["extra"]["cut"] is True
    assert store.get_turn(turn.turn_id)["status"] == "cut"
    hub.cancel(sid, turn.turn_id)  # cancelling a finished turn is harmless


async def test_over_the_daily_cap_no_model_request(store) -> None:
    client = FakeChatClient([Round(text="不该调用")])
    hub = make_hub(store, client, spend=FakeSpend(total=3.5, cap=3.0))
    sid = chat_session(store)
    events = await run_turn(hub, sid)
    assert client.calls == []
    assert names(events) == ["turn", "para", "result", "done"] and events[-1]["reason"] == "cap"
    assert events[1]["text"] == CAP_TEXT


async def test_no_answerer_model(store) -> None:
    hub = TurnHub(store, lambda role: None, FakeSpend())
    events = await run_turn(hub, chat_session(store))
    assert names(events) == ["turn", "done"] and events[-1]["reason"] == "no_model"


async def test_provider_error_becomes_a_reason_code(store, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    client = FakeChatClient([Round(error=ProviderError("auth", "密钥不对", status=401, final=True))])
    hub = make_hub(store, client)
    events = await run_turn(hub, chat_session(store), text=SECRET_Q)
    assert names(events)[-2:] == ["error", "done"]
    assert events[-2]["code"] == "model_auth" and events[-1]["reason"] == "error"
    assert SECRET_Q not in logged(caplog)


# ---------------------------------------------------------------- limits


async def test_round_cap_settles_then_finishes_without_tools(store, probe) -> None:
    rounds = [Round(text=f"查第{i}次。", calls=(Call("probe", {"query": f"q{i}"}),)) for i in range(6)]
    client = FakeChatClient([*rounds[:5], Round(text="根据已有材料，答案是 3。")])
    hub = make_hub(store, client)
    events = await run_turn(hub, chat_session(store))
    # 3 exploring + 1 settlement round (4 = §8.2's rounds) + the forced tool-free finish = 5 calls (§10.5)
    assert len(client.calls) == 5 and len(probe.calls) == 4
    assert events[-1]["reason"] == "budget"
    assert "探索轮次预算已用尽" in client.calls[3].messages[-1].text or \
        any("探索轮次预算已用尽" in m.text for m in client.calls[3].messages)
    last = client.calls[4]
    assert last.tool_choice == "none" and last.tools == client.calls[0].tools  # same cached prefix
    assert any(e["t"] == "progress" for e in events)
    assert all(r.max_tokens == L.CHAT.output_tokens for r in client.calls)


async def test_tool_calls_beyond_the_round_cap_are_not_run(store, probe) -> None:
    calls = tuple(Call("probe", {"query": f"q{i}"}, id=f"c{i}") for i in range(5))
    client = FakeChatClient([Round(calls=calls), Round(text="好。")])
    hub = make_hub(store, client)
    events = await run_turn(hub, chat_session(store))
    assert len(probe.calls) == 3
    results = [m for m in client.calls[1].messages if m.role == "tool"]
    assert sorted(m.tool_call_id for m in results) == [f"c{i}" for i in range(5)]
    assert sum("not executed" in m.text for m in results) == 2
    assert events[-1]["reason"] == "budget"


async def test_input_token_cap_forbids_more_tools(store, probe) -> None:
    client = FakeChatClient([Round(calls=(Call("probe", {"query": "a"}),), usage={"input_tokens": 5000}),
                             Round(text="好。")])
    hub = make_hub(store, client, limits={"chat": {"input_tokens": 4000}})
    events = await run_turn(hub, chat_session(store))
    assert client.calls[0].tool_choice == "auto" and client.calls[1].tool_choice == "none"
    assert events[-1]["reason"] == "budget"


async def test_output_tokens_follow_the_limit_and_the_model_cap(store) -> None:
    client = FakeChatClient([Round(text="好。")])
    hub = make_hub(store, client, max_output=1000)
    await run_turn(hub, chat_session(store))
    assert client.calls[0].max_tokens == 1000
    client2 = FakeChatClient([Round(text="好。")])
    hub2 = make_hub(store, client2, limits={"chat": {"output_tokens": 800}})
    await run_turn(hub2, chat_session(store))
    assert client2.calls[0].max_tokens == 800


async def test_turn_time_limit(store) -> None:
    now = [0.0]
    client = Gated(FakeChatClient([Round(text="x")]), at=0, hang_text="想了很久。")
    hub = make_hub(store, client, clock=lambda: now[0], watch_s=0.01)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text="讲讲"))
    await asyncio.wait_for(client.reached.wait(), 5)
    now[0] = L.CHAT.seconds + L.CHAT.grace_s + 1
    await asyncio.wait_for(turn.task, 10)
    assert turn.events.events[-1]["reason"] == "budget"
    assert store.sessions.messages(sid)[1]["extra"]["cut"] is True


def test_limits_overrides_are_bounded() -> None:
    assert L.limits_for("mastery").rounds == 5 and L.limits_for("chat").exploring_rounds == 3
    got = L.limits_for("chat", {"chat": {"rounds": 2, "settlement": 3, "seconds": "x", "tools_per_round": 99}})
    assert (got.rounds, got.settlement, got.seconds, got.tools_per_round) == (2, 1, 60, 3)


# ---------------------------------------------------------------- history, cache, messages sent meanwhile


async def test_cache_prefix_is_byte_stable_between_turns(store, probe) -> None:
    client = FakeChatClient([Round(text="先查。", calls=(Call("probe", {"query": "a"}),)), Round(text="一。"),
                             Round(text="二。")])
    hub = make_hub(store, client)
    sid = chat_session(store)
    await run_turn(hub, sid, "第一问")
    await run_turn(hub, sid, "第二问")
    first, last_of_first, second = client.calls[0], client.calls[1], client.calls[2]
    assert second.system == first.system and second.tools == first.tools
    assert [t.name for t in first.tools] == sorted(t.name for t in first.tools)
    # turn 2 replays turn 1's protocol: its request starts with turn 1's last request
    assert second.messages[:len(last_of_first.messages)] == last_of_first.messages
    assert any(m.role == "tool" for m in second.messages)


async def test_a_message_sent_meanwhile_is_read_into_the_turn(store, probe) -> None:
    client = FakeChatClient([Round(text="查一下。", calls=(Call("probe", {"query": "a"}),)), Round(text="收到补充。"),
                             Round(text="下一回合。")])
    hub = make_hub(store, client)
    sid = chat_session(store)
    probe.gate = asyncio.Event()
    state, turn = hub.start(sid, TurnCreate(text="第一问"))
    await asyncio.wait_for(probe.entered.wait(), 5)  # the tool batch is in flight
    again, same = hub.start(sid, TurnCreate(text="对了，是第二小问"))
    assert again == "queued" and same is turn and hub.current(sid) is turn
    probe.gate.set()
    await asyncio.wait_for(turn.task, 10)
    assert "对了，是第二小问" in client.calls[1].messages[-1].text  # read before the next round
    assert hub.current(sid) is None
    await run_turn(hub, sid, "再问")
    texts = [m.text for m in client.calls[2].messages if m.role == "user"]
    assert sum("对了，是第二小问" in t for t in texts) == 1  # once, inside turn 1's protocol


async def test_a_message_after_the_last_round_starts_a_follow_up_turn(store) -> None:
    inner = FakeChatClient([Round(text="第一问的回答。"), Round(text="第二问的回答。")])
    client = Gated(inner, at=0)
    hub = make_hub(store, client)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text="第一问"))
    await asyncio.wait_for(client.reached.wait(), 5)  # the only round has started: the inbox was read already
    assert hub.start(sid, TurnCreate(text="还有第二问"))[0] == "queued"
    client.gate.set()
    await asyncio.wait_for(turn.task, 10)
    follow = hub.current(sid)
    assert follow is not None and follow is not turn
    await asyncio.wait_for(follow.task, 10)
    assert follow.events.events[0]["message_id"] == store.sessions.messages(sid)[1]["id"]
    assert follow.events.events[-1]["reason"] == "end"
    assert [m.text for m in inner.calls[1].messages if m.role == "user"][-1].endswith("还有第二问")
    assert [(m["kind"], m["text"]) for m in store.sessions.messages(sid)] == [  # in the order they happened
        ("chat", "第一问"), ("chat", "还有第二问"), ("reply", "第一问的回答。"), ("reply", "第二问的回答。")]
    assert store.sessions.messages(sid)[1]["extra"]["turn_id"] == follow.turn_id


# ---------------------------------------------------------------- privacy


async def test_logs_hold_no_question_answer_or_tool_text(store, probe, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    ask = {"questions": [{"prompt": SECRET_Q + "？", "options": [{"label": "甲"}]}]}
    client = FakeChatClient([Round(text="查。", calls=(Call("probe", {"query": SECRET_ARG}),)),
                             Round(calls=(Call("ask_user", ask, id="k"),)),
                             Round(reasoning=SECRET_THINK, text=SECRET_A)])
    hub = make_hub(store, client)
    sid = chat_session(store)
    state, turn = hub.start(sid, TurnCreate(text=SECRET_Q))
    for _ in range(300):
        if turn.reply_future is not None:
            break
        await asyncio.sleep(0.01)
    hub.reply(sid, turn.turn_id, AskReply(answers=[AskAnswer(question_id="q1", text=SECRET_A + "选甲")]))
    await asyncio.wait_for(turn.task, 10)
    assert turn.events.events[-1]["reason"] == "end"
    for secret in (SECRET_Q, SECRET_A, SECRET_ARG, SECRET_THINK):
        assert secret not in logged(caplog), secret
    assert "turn " in logged(caplog)  # ids and reason codes are logged


# ---------------------------------------------------------------- routes


def _app(store: AgentSessionStore, hub: TurnHub) -> FastAPI:
    from tutor.prep.store import LessonStore
    from tutor.sessions.api import build_session_router

    app = FastAPI()
    app.include_router(build_session_router(store.sessions, LessonStore(Path(store.sessions.db_path).parent / "l")))
    app.include_router(build_turn_router(hub))
    return app


def _sse(lines: list[str]) -> list[tuple[str, dict[str, Any]]]:
    out, name = [], ""
    for line in lines:
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            out.append((name, json.loads(line[6:])))
    return out


def test_turn_routes_stream_resume_reply_cancel(store) -> None:
    client = FakeChatClient([Round(text="第一段。\n\n第二段。")])
    hub = make_hub(store, client, keep_s=600)
    app = _app(store, hub)
    with TestClient(app) as c:
        created = c.post("/api/sessions", json={"mode": "chat"})
        assert created.status_code == 200, created.text
        session = created.json()
        assert session["status"] == "chat" and session["lesson_id"] is None and session["title"] == "新对话"
        sid = session["id"]
        with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": "什么是二面角"}) as r:
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
            got = _sse(list(r.iter_lines()))
        assert [n for n, _ in got] == ["turn", "stage", "para", "para", "stage", "result", "done"]
        assert all(n == e["t"] for n, e in got)
        tid = got[0][1]["turn_id"]
        with c.stream("GET", f"/api/sessions/{sid}/turns/{tid}/events?from=3") as r:
            again = _sse(list(r.iter_lines()))
        assert [e["seq"] for _, e in again] == list(range(3, len(got)))
        assert c.get(f"/api/sessions/{sid}/turns/t000000000000/events").status_code == 404
        assert c.post("/api/sessions/s000000000000/turns", json={"text": "x"}).status_code == 404
        assert c.post(f"/api/sessions/{sid}/turns", json={"text": " "}).status_code == 400
        assert c.post(f"/api/sessions/{sid}/turns/{tid}/reply", json={"text": "x"}).status_code == 409
        assert c.post(f"/api/sessions/{sid}/turns/{tid}/cancel").status_code == 204
        detail = c.get(f"/api/sessions/{sid}").json()
        assert [m["kind"] for m in detail["messages"]] == ["chat", "reply"]
        assert "secret" not in json.dumps(detail)
        hub.keep_s = 0
        assert c.get(f"/api/sessions/{sid}/turns/{tid}/events").status_code == 410


def test_session_api_v13_fixes(store) -> None:
    hub = make_hub(store, None)
    app = _app(store, hub)
    with TestClient(app) as c:
        m = c.post("/api/sessions", json={"mode": "mastery", "path_id": "path-1"}).json()
        assert m["status"] == "mastery" and m["path_id"] == "path-1" and m["title"] == "导学"
        listed = c.get("/api/sessions").json()["sessions"]
        assert {s["status"] for s in listed} == {"mastery"}
        assert c.post("/api/sessions", json={"mode": "chat", "lesson_id": "l0000000000000"}).status_code == 404
        assert c.post("/api/sessions", json={}).status_code == 422
        sid = c.post("/api/sessions", json={"mode": "chat", "text": "等差数列"}).json()["id"]
        good = store.add_reply(sid, "t111111111111", "好的")
        bad = store.sessions.add_message(sid, "tutor", "reply", "看得见的字", extra_json='{"card": {"kind": "nope"}}')
        detail = c.get(f"/api/sessions/{sid}")
        assert detail.status_code == 200
        msgs = {x["id"]: x for x in detail.json()["messages"]}
        assert msgs[bad["id"]]["text"] == "看得见的字" and "extra" not in msgs[bad["id"]]
        assert msgs[good["id"]]["extra"] == {"turn_id": "t111111111111"}


async def test_a_turn_left_running_by_an_earlier_process_is_closed(store) -> None:
    sid = chat_session(store)
    msg = store.add_user(sid, "旧问题", "t222222222222")
    store.begin_turn(sid, "t222222222222", msg["id"])
    hub = make_hub(store, FakeChatClient([Round(text="好。")]))
    assert store.get_turn("t222222222222")["status"] == "running"  # building the hub touches nothing
    await run_turn(hub, sid, "新问题")
    assert store.get_turn("t222222222222")["status"] == "cut"


def test_a_short_answer_matching_the_key_word_for_word_is_graded_by_the_judge_not_by_option() -> None:
    """WP13-11 (real-model eval): upstream grades a short answer equal to the stored key with its ``rule`` grader,
    which the card showed as ``choice`` (graded by option letter). Only a choice question is graded by option."""
    from tutor.agentic.sse import grade_result

    grade = {"question_id": "q1", "result": {"result": "correct", "grader": "rule", "learner_answer": "a_n=3n"}}
    assert grade_result(grade, "short")["grader"] == "judge"
    assert grade_result(grade, "choice")["grader"] == "choice"
    assert grade_result(grade)["grader"] == "choice"  # no card type known: as before
    assert grade_result({"question_id": "q1", "result": {"result": "correct", "grader": "kernel"}}, "short")["grader"] \
        == "judge"
