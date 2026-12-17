"""v1.3 tool calling in the provider layer (docs/V13-ARCH.md §4.1, §9.2 WP13-1): ``ChatRequest.tools`` /
``tool_choice``, the tool fields of ``ChatMsg``, ``stream_events`` on both clients against the protocol mock's
scripted rounds (``tutor.testing.agent_script``), and requests without tools byte for byte as before."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from contracts import ModelInfo
from tutor.providers.anthropic import AnthropicChat, convert_messages as a_convert
from tutor.providers.base import (
    ChatEvent, ChatMsg, ChatRequest, ImagePart, ProviderError, ResolvedConnection, ThinkingBlock, ToolCall,
    ToolChatClient, ToolSpec,
)
from tutor.providers.discovery import takes_tools
from tutor.providers.openai_compat import OpenAICompatChat, _CallIndex, convert_messages as o_convert, tool_call_id
from tutor.testing import KEY
from tutor.testing.agent_script import (
    AgentScript, Call, FakeChatClient, Round, events, openai_chunks, round_from, script_from, split,
)

NONE = ()
TOOLS = (
    ToolSpec("ask_user", "问学生一个问题", {"type": "object", "properties": {"question": {"type": "string"}},
                                          "required": ["question"]}),
    ToolSpec("read_memory", "读学习记录", {"type": "object", "properties": {"query": {"type": "string"}}}),
)
ARGS_1 = {"question": "你想先看第一问还是第二问？", "options": ["第一问", "第二问"]}
ARGS_2 = {"query": "等比数列 求和 错因"}
TWO_CALLS = Round(text="我先确认一下。", calls=(Call("ask_user", ARGS_1), Call("read_memory", ARGS_2)), pieces=5,
                  usage={"input_tokens": 40, "cache_read_tokens": 1200, "cache_write_tokens": 300, "output_tokens": 77})


def a_client(mock, **kw) -> AnthropicChat:
    conn = ResolvedConnection(id="a", name="A", kind="anthropic", base_url=mock.anthropic_base, api_key=KEY)
    return AnthropicChat(conn, retry_delays=(), **kw)


def o_client(mock, preset: str | None = None, **kw) -> OpenAICompatChat:
    conn = ResolvedConnection(id="o", name="O", kind="openai", base_url=mock.openai_base, api_key=KEY, preset=preset)
    return OpenAICompatChat(conn, retry_delays=(), **kw)


def ask(model: str, messages: tuple[ChatMsg, ...] | None = None, **kw: Any) -> ChatRequest:
    return ChatRequest(model=model, system="你是老师", max_tokens=4096,
                       messages=messages or (ChatMsg(role="user", text="讲讲这道题"),), **kw)


def bodies(mock, suffix: str) -> list[dict[str, Any]]:
    return [e["body"] for e in mock.cfg.log if e["path"].endswith(suffix)]


async def collect(client, req: ChatRequest) -> list[ChatEvent]:
    return [e async for e in client.stream_events(req)]


def assemble(evs: list[ChatEvent]) -> dict[str, Any]:
    """What an adapter rebuilds from the events: text, calls by index (id / name assigned, arguments appended)."""
    calls: dict[int, dict[str, str]] = {}
    out: dict[str, Any] = {"text": "", "reasoning": "", "thinking": [], "usage": None, "finish": None, "pieces": {}}
    for e in evs:
        assert out["finish"] is None, "nothing after finish"
        if e.kind == "text":
            out["text"] += e.text
        elif e.kind == "reasoning":
            out["reasoning"] += e.text
        elif e.kind == "thinking":
            out["thinking"].append(e.block)
        elif e.kind == "tool_call_delta":
            c = calls.setdefault(e.index, {"id": "", "name": "", "arguments": ""})
            c["id"] = e.id or c["id"]
            c["name"] = e.name or c["name"]
            c["arguments"] += e.args_delta
            if e.args_delta:
                out["pieces"][e.index] = out["pieces"].get(e.index, 0) + 1
        elif e.kind == "usage":
            out["usage"] = e.usage
        elif e.kind == "finish":
            out["finish"] = e.reason
    out["calls"] = [calls[i] for i in sorted(calls)]
    assert sorted(calls) == list(range(len(calls))), "dense call indices"
    return out


def reply_turn(got: dict[str, Any]) -> ChatMsg:
    return ChatMsg(role="assistant", text=got["text"], thinking=tuple(got["thinking"]), reasoning=got["reasoning"],
                   tool_calls=tuple(ToolCall(c["id"], c["name"], c["arguments"]) for c in got["calls"]))


# ------------------------------------------------------------------ requests without tools: byte for byte as before

PNG = "iVBORw0KGgo="


def _cases() -> dict[str, dict[str, Any]]:
    multi = (ChatMsg(role="user", text="第一问"), ChatMsg(role="assistant", text="答"), ChatMsg(role="user", text="第二问"),
             ChatMsg(role="user", text="补充", images=(ImagePart(mime="image/png", data_b64=PNG),)))
    return {
        "plain": dict(system="你是老师", messages=(ChatMsg(role="user", text="问"),), max_tokens=1024),
        "multi": dict(system="S", messages=multi, max_tokens=2000, cache_prefix=2, stop=("##",), effort="low"),
        "nosys": dict(system="", messages=(ChatMsg(role="user", text=""),), max_tokens=10),
    }


# Request bodies recorded with the clients as they were before WP13-1 (commit a32409d), the same cases, through
# the SDKs' own HTTP clients (scratch script, then pasted here).
RECORDED: dict[str, str] = {
    'a/multi/chat':
        "{\"max_tokens\":2000,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"第一问\"}]},{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"答\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"第二问\"},{\"type\":\"image\",\"source\":{\"type\":\"base64\",\"media_type\":\"image/png\",\"data\":\"iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"model\":\"claude-opus-5-5\",\"output_config\":{\"effort\":\"low\"},\"stop_sequences\":[\"##\"],\"system\":[{\"type\":\"text\",\"text\":\"S\",\"cache_control\":{\"type\":\"ephemeral\"}}]}",
    'a/multi/stream':
        "{\"max_tokens\":2000,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"第一问\"}]},{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"答\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"第二问\"},{\"type\":\"image\",\"source\":{\"type\":\"base64\",\"media_type\":\"image/png\",\"data\":\"iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"model\":\"claude-opus-5-5\",\"output_config\":{\"effort\":\"low\"},\"stop_sequences\":[\"##\"],\"stream\":true,\"system\":[{\"type\":\"text\",\"text\":\"S\",\"cache_control\":{\"type\":\"ephemeral\"}}]}",
    'a/nosys/chat':
        "{\"max_tokens\":10,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"(empty)\"}]}],\"model\":\"claude-opus-5-5\"}",
    'a/nosys/stream':
        "{\"max_tokens\":10,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"(empty)\"}]}],\"model\":\"claude-opus-5-5\",\"stream\":true}",
    'a/plain/chat':
        "{\"max_tokens\":1024,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"问\"}]}],\"model\":\"claude-opus-5-5\",\"system\":[{\"type\":\"text\",\"text\":\"你是老师\",\"cache_control\":{\"type\":\"ephemeral\"}}]}",
    'a/plain/stream':
        "{\"max_tokens\":1024,\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"问\"}]}],\"model\":\"claude-opus-5-5\",\"stream\":true,\"system\":[{\"type\":\"text\",\"text\":\"你是老师\",\"cache_control\":{\"type\":\"ephemeral\"}}]}",
    'dash/multi/chat':
        "{\"model\":\"qwen-plus\",\"messages\":[{\"role\":\"system\",\"content\":[{\"type\":\"text\",\"text\":\"S\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"答\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"stop\":[\"##\"],\"temperature\":0.3}",
    'dash/multi/stream':
        "{\"model\":\"qwen-plus\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":[{\"type\":\"text\",\"text\":\"S\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"答\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"stop\":[\"##\"],\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'dash/nosys/chat':
        "{\"model\":\"qwen-plus\",\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10,\"temperature\":0.3}",
    'dash/nosys/stream':
        "{\"model\":\"qwen-plus\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10,\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'dash/plain/chat':
        "{\"model\":\"qwen-plus\",\"messages\":[{\"role\":\"system\",\"content\":[{\"type\":\"text\",\"text\":\"你是老师\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024,\"temperature\":0.3}",
    'dash/plain/stream':
        "{\"model\":\"qwen-plus\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":[{\"type\":\"text\",\"text\":\"你是老师\",\"cache_control\":{\"type\":\"ephemeral\"}}]},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024,\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'o/multi/chat':
        "{\"model\":\"deepseek-chat\",\"messages\":[{\"role\":\"system\",\"content\":\"S\"},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":\"答\"},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"reasoning_effort\":\"low\",\"stop\":[\"##\"],\"temperature\":0.3}",
    'o/multi/stream':
        "{\"model\":\"deepseek-chat\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":\"S\"},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":\"答\"},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"reasoning_effort\":\"low\",\"stop\":[\"##\"],\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'o/nosys/chat':
        "{\"model\":\"deepseek-chat\",\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10,\"temperature\":0.3}",
    'o/nosys/stream':
        "{\"model\":\"deepseek-chat\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10,\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'o/plain/chat':
        "{\"model\":\"deepseek-chat\",\"messages\":[{\"role\":\"system\",\"content\":\"你是老师\"},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024,\"temperature\":0.3}",
    'o/plain/stream':
        "{\"model\":\"deepseek-chat\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":\"你是老师\"},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024,\"stream_options\":{\"include_usage\":true},\"temperature\":0.3}",
    'ogpt/multi/chat':
        "{\"model\":\"gpt-5\",\"messages\":[{\"role\":\"system\",\"content\":\"S\"},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":\"答\"},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"reasoning_effort\":\"low\",\"stop\":[\"##\"]}",
    'ogpt/multi/stream':
        "{\"model\":\"gpt-5\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":\"S\"},{\"role\":\"user\",\"content\":\"第一问\"},{\"role\":\"assistant\",\"content\":\"答\"},{\"role\":\"user\",\"content\":\"第二问\"},{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,iVBORw0KGgo=\"}},{\"type\":\"text\",\"text\":\"补充\"}]}],\"max_tokens\":2000,\"reasoning_effort\":\"low\",\"stop\":[\"##\"],\"stream_options\":{\"include_usage\":true}}",
    'ogpt/nosys/chat':
        "{\"model\":\"gpt-5\",\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10}",
    'ogpt/nosys/stream':
        "{\"model\":\"gpt-5\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"(empty)\"}],\"max_tokens\":10,\"stream_options\":{\"include_usage\":true}}",
    'ogpt/plain/chat':
        "{\"model\":\"gpt-5\",\"messages\":[{\"role\":\"system\",\"content\":\"你是老师\"},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024}",
    'ogpt/plain/stream':
        "{\"model\":\"gpt-5\",\"stream\":true,\"messages\":[{\"role\":\"system\",\"content\":\"你是老师\"},{\"role\":\"user\",\"content\":\"问\"}],\"max_tokens\":1024,\"stream_options\":{\"include_usage\":true}}",
}


def _capture(client, sink: list[str]) -> None:
    async def hook(request: httpx.Request) -> None:
        sink.append(request.content.decode("utf-8"))

    client._client._client.event_hooks["request"] = [hook]


@pytest.mark.parametrize("target", ["a", "o", "ogpt", "dash"])
async def test_requests_without_tools_are_byte_identical(provider_mock, target):
    info = lambda m: ModelInfo(id=m, caps=["chat"], effort=True)  # noqa: E731
    make, model = {
        "a": (lambda: a_client(provider_mock, model_info=info), "claude-opus-5-5"),
        "o": (lambda: o_client(provider_mock, model_info=info), "deepseek-chat"),
        "ogpt": (lambda: o_client(provider_mock), "gpt-5"),
        "dash": (lambda: o_client(provider_mock, preset="dashscope"), "qwen-plus"),
    }[target]
    for name, kw in _cases().items():
        for mode in ("chat", "stream", "stream_events"):
            client, sink = make(), []
            _capture(client, sink)
            req = ChatRequest(model=model, **kw)
            try:
                if mode == "chat":
                    await client.chat(req)
                elif mode == "stream":
                    async for _ in client.stream(req):
                        pass
                else:
                    async for _ in client.stream_events(req):
                        pass
            except ProviderError:
                pass  # gpt-5 / qwen-plus are not on the mock: the 404 comes after the body went out
            key = f"{target}/{name}/{'chat' if mode == 'chat' else 'stream'}"
            assert sink[0] == RECORDED[key], f"{key} via {mode}"
            await client.aclose()


# ------------------------------------------------------------------ streamed tool calls, both protocols


async def test_anthropic_stream_events_reassemble_parallel_calls(provider_mock):
    provider_mock.cfg.agent = AgentScript([TWO_CALLS])
    seen: list[dict[str, int]] = []
    client = a_client(provider_mock)
    got = assemble(await collect(client, ask("claude-opus-5-5", tools=TOOLS, on_usage=seen.append)))
    assert got["text"] == "我先确认一下。"
    assert [c["name"] for c in got["calls"]] == ["ask_user", "read_memory"]
    assert [json.loads(c["arguments"]) for c in got["calls"]] == [ARGS_1, ARGS_2]
    assert all(c["id"].startswith("toolu_") for c in got["calls"]) and got["calls"][0]["id"] != got["calls"][1]["id"]
    assert got["pieces"] == {0: 5, 1: 5}  # the arguments arrived in five input_json_delta pieces each
    assert got["finish"] == "tool_calls"
    assert len(got["thinking"]) == 1 and got["thinking"][0].signature  # Opus 5.5 thinks: a signed block to replay
    assert got["usage"] == {"input_tokens": 40, "cache_read_tokens": 1200, "cache_write_tokens": 300, "output_tokens": 77}
    assert seen == [got["usage"]]
    body = bodies(provider_mock, "/v1/messages")[-1]
    assert [t["name"] for t in body["tools"]] == ["ask_user", "read_memory"]
    assert body["tools"][0]["input_schema"] == TOOLS[0].parameters
    assert "cache_control" not in body["tools"][0] and body["tools"][1]["cache_control"] == {"type": "ephemeral"}
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in body  # None: the endpoint's default (auto)
    await client.aclose()


@pytest.mark.parametrize("interleave", [False, True])
async def test_openai_stream_events_reassemble_parallel_calls(provider_mock, interleave):
    provider_mock.cfg.agent = AgentScript([Round(text=TWO_CALLS.text, calls=TWO_CALLS.calls, pieces=5,
                                                 usage=TWO_CALLS.usage, interleave=interleave)])
    seen: list[dict[str, int]] = []
    client = o_client(provider_mock)
    got = assemble(await collect(client, ask("deepseek-chat", tools=TOOLS, on_usage=seen.append)))
    assert got["text"] == "我先确认一下。"
    assert [(c["name"], json.loads(c["arguments"])) for c in got["calls"]] == [("ask_user", ARGS_1), ("read_memory", ARGS_2)]
    assert got["pieces"] == {0: 5, 1: 5}
    assert got["finish"] == "tool_calls"
    assert got["usage"] == {"input_tokens": 40, "cache_read_tokens": 1200, "cache_write_tokens": 300, "output_tokens": 77}
    assert seen == [got["usage"]]
    body = bodies(provider_mock, "/chat/completions")[-1]
    assert body["tools"][0] == {"type": "function", "function": {"name": "ask_user", "description": "问学生一个问题",
                                                                 "parameters": TOOLS[0].parameters}}
    assert body["tool_choice"] == "auto" and body["stream_options"] == {"include_usage": True}
    await client.aclose()


def test_scripted_chunks_really_split_the_arguments():
    payloads = openai_chunks(TWO_CALLS, model="m", cid="c", created=0)
    pieces = [d["choices"][0]["delta"]["tool_calls"][0] for d in payloads
              if d["choices"] and "tool_calls" in d["choices"][0]["delta"]]
    assert len(pieces) == 12 and pieces[0]["id"] and pieces[0]["function"] == {"name": "ask_user", "arguments": ""}
    assert "".join(p["function"]["arguments"] for p in pieces if p["index"] == 0) == Call("x", ARGS_1).arguments
    assert split("abcdefg", 5) == ["ab", "cd", "e", "f", "g"] and split("ab", 5) == ["a", "b"] and split("", 3) == [""]


def test_gateway_that_sends_every_call_at_index_zero():
    idx = _CallIndex()
    tc = lambda **kw: SimpleNamespace(index=kw.pop("index", 0), id=kw.pop("id", None),  # noqa: E731
                                      function=SimpleNamespace(name=kw.pop("name", None), arguments=kw.pop("args", None)))
    evs = [idx.event(tc(id="a1", name="ask_user", args='{"q":')), idx.event(tc(args='"x"}')),
           idx.event(tc(id="b2", name="read_memory", args="{}")), idx.event(tc(id="b2", args=""))]
    assert [(e.index, e.id, e.name, e.args_delta) for e in evs] == [
        (0, "a1", "ask_user", '{"q":'), (0, None, None, '"x"}'), (1, "b2", "read_memory", "{}"), (1, "b2", None, "")]
    late = _CallIndex()  # arguments before the id: the id is assigned to the same call when it comes
    assert [late.event(tc(index=None, args="{")).index, late.event(tc(index=None, id="z", name="n")).index] == [0, 0]


# ------------------------------------------------------------------ tool results round trip


async def test_anthropic_tool_result_round_trip_with_thinking_replay(provider_mock):
    provider_mock.cfg.agent = AgentScript([TWO_CALLS, Round(text="好，先讲第一问。")])
    client = a_client(provider_mock)
    first = ask("claude-opus-5-5", tools=TOOLS)
    got = assemble(await collect(client, first))
    results = (ChatMsg(role="tool", text="第一问", tool_call_id=got["calls"][0]["id"]),
               ChatMsg(role="tool", text="（没有记录）", tool_call_id=got["calls"][1]["id"]))
    second = ask("claude-opus-5-5", messages=(*first.messages, reply_turn(got), *results), tools=TOOLS)
    again = assemble(await collect(client, second))
    assert again["text"] == "好，先讲第一问。" and again["calls"] == [] and again["finish"] == "stop"
    turns = bodies(provider_mock, "/v1/messages")[-1]["messages"]
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert [b["type"] for b in turns[1]["content"]] == ["thinking", "text", "tool_use", "tool_use"]
    assert turns[1]["content"][2]["input"] == ARGS_1
    assert turns[2]["content"] == [
        {"type": "tool_result", "tool_use_id": got["calls"][0]["id"], "content": "第一问"},
        {"type": "tool_result", "tool_use_id": got["calls"][1]["id"], "content": "（没有记录）"}]
    # the mock checks what the API checks: without the thinking block the continuation is refused
    bare = ask("claude-opus-5-5", tools=TOOLS, messages=(
        *first.messages, ChatMsg(role="assistant", text="", tool_calls=reply_turn(got).tool_calls), *results))
    with pytest.raises(ProviderError) as exc:
        await collect(client, bare)
    assert exc.value.code == "bad_request"
    await client.aclose()


async def test_openai_tool_result_round_trip(provider_mock):
    provider_mock.cfg.agent = AgentScript([TWO_CALLS, Round(text="好。")])
    client = o_client(provider_mock)
    first = ask("deepseek-chat", tools=TOOLS)
    got = assemble(await collect(client, first))
    results = tuple(ChatMsg(role="tool", text=f"结果{i}", tool_call_id=c["id"]) for i, c in enumerate(got["calls"]))
    again = assemble(await collect(client, ask("deepseek-chat", messages=(*first.messages, reply_turn(got), *results),
                                               tools=TOOLS)))
    assert again["text"] == "好。" and again["finish"] == "stop"
    turns = bodies(provider_mock, "/chat/completions")[-1]["messages"]
    assert [t["role"] for t in turns] == ["system", "user", "assistant", "tool", "tool"]
    ids = [tool_call_id(c["id"]) for c in got["calls"]]
    assert turns[2] == {"role": "assistant", "content": "我先确认一下。", "tool_calls": [
        {"id": ids[0], "type": "function", "function": {"name": "ask_user", "arguments": got["calls"][0]["arguments"]}},
        {"id": ids[1], "type": "function", "function": {"name": "read_memory", "arguments": got["calls"][1]["arguments"]}}]}
    assert [(t["tool_call_id"], t["content"]) for t in turns[3:]] == [(ids[0], "结果0"), (ids[1], "结果1")]
    assert all(len(i) == 9 and i.isalnum() for i in ids)
    await client.aclose()


async def test_openai_thinking_model_gets_its_reasoning_back(provider_mock):
    provider_mock.cfg.agent = AgentScript([Round(calls=(Call("read_memory", ARGS_2),)), Round(text="讲完了。")])
    provider_mock.cfg.openai_models.append("deepseek-reasoner")
    client = o_client(provider_mock)
    first = ask("deepseek-reasoner", tools=TOOLS)
    got = assemble(await collect(client, first))
    assert got["reasoning"] and got["text"] == "" and got["finish"] == "tool_calls"
    result = ChatMsg(role="tool", text="无", tool_call_id=got["calls"][0]["id"])
    done = assemble(await collect(client, ask("deepseek-reasoner", tools=TOOLS,
                                              messages=(*first.messages, reply_turn(got), result))))
    assert done["text"] == "讲完了。"
    turn = bodies(provider_mock, "/chat/completions")[-1]["messages"][2]
    assert turn["content"] is None and turn["reasoning_content"] == got["reasoning"]
    without = ChatMsg(role="assistant", text="", tool_calls=reply_turn(got).tool_calls)
    with pytest.raises(ProviderError):  # DeepSeek refuses a thinking turn without its reasoning
        await collect(client, ask("deepseek-reasoner", tools=TOOLS, messages=(*first.messages, without, result)))
    await client.aclose()


def test_message_conversion_shapes():
    msgs = (ChatMsg(role="user", text="问"),
            ChatMsg(role="assistant", text="", tool_calls=(ToolCall("toolu_1", "ask_user", '{"question": "哪问"'),),
                    thinking=(ThinkingBlock(redacted=True, data="xx"),)),
            ChatMsg(role="tool", text="", tool_call_id="toolu_1"),
            ChatMsg(role="user", text="接着讲"))
    a = a_convert(msgs, cache_through=3)
    assert a[1]["content"][0] == {"type": "redacted_thinking", "data": "xx"}
    use = a[1]["content"][1]  # broken JSON: repaired when json-repair is installed, else an empty object
    assert (use["type"], use["id"], use["name"]) == ("tool_use", "toolu_1", "ask_user")
    assert use["input"] in ({}, {"question": "哪问"})
    assert a[2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "(empty)", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "接着讲"}]}
    o = o_convert("S", msgs)
    assert o[2] == {"role": "assistant", "content": None, "tool_calls": [
        {"id": tool_call_id("toolu_1"), "type": "function", "function": {"name": "ask_user", "arguments": '{"question": "哪问"'}}]}
    assert o[3] == {"role": "tool", "tool_call_id": tool_call_id("toolu_1"), "content": "(empty)"}
    assert tool_call_id("abc123XYZ") == "abc123XYZ"


# ------------------------------------------------------------------ tool_choice, capability, finish reasons


async def test_anthropic_forced_choice_with_thinking_falls_back_to_auto(provider_mock):
    provider_mock.cfg.agent = AgentScript([Round(calls=(Call("ask_user", {"question": "?"}),))])
    client = a_client(provider_mock)
    got = assemble(await collect(client, ask("claude-opus-5-5", tools=TOOLS, tool_choice="ask_user")))
    assert got["calls"][0]["name"] == "ask_user"
    sent = [b.get("tool_choice") for b in bodies(provider_mock, "/v1/messages")]
    assert sent == [{"type": "tool", "name": "ask_user"}, {"type": "auto"}]
    await collect(client, ask("claude-opus-5-5", tools=TOOLS, tool_choice="required"))  # remembered: no failed call
    assert [b.get("tool_choice") for b in bodies(provider_mock, "/v1/messages")][2:] == [{"type": "auto"}]
    provider_mock.cfg.anthropic_models[1]["thinking"] = False  # a model without thinking takes a forced choice
    await collect(client, ask("claude-haiku-5-5", tools=TOOLS, tool_choice="required"))
    await collect(client, ask("claude-haiku-5-5", tools=TOOLS, tool_choice="none"))
    assert [b.get("tool_choice") for b in bodies(provider_mock, "/v1/messages")][3:] == [{"type": "any"}, {"type": "none"}]
    await client.aclose()


async def test_openai_named_choice_refused_becomes_required(provider_mock):
    provider_mock.cfg.agent = AgentScript([Round(calls=(Call("ask_user", {"question": "?"}),))])
    provider_mock.cfg.openai_models.append("deepseek-reasoner")
    client = o_client(provider_mock)
    await collect(client, ask("deepseek-reasoner", tools=TOOLS, tool_choice="ask_user"))
    await collect(client, ask("deepseek-reasoner", tools=TOOLS, tool_choice="ask_user"))
    await collect(client, ask("deepseek-chat", tools=TOOLS, tool_choice="ask_user"))
    assert [b["tool_choice"] for b in bodies(provider_mock, "/chat/completions")] == [
        {"type": "function", "function": {"name": "ask_user"}}, "required", "required",
        {"type": "function", "function": {"name": "ask_user"}}]
    await client.aclose()


async def test_models_without_tools_get_no_tools(provider_mock):
    provider_mock.cfg.reply = "只能说话。"
    for preset in ("ollama", "vllm"):
        client = o_client(provider_mock, preset=preset)
        assert client.takes_tools("deepseek-chat") is False
        got = assemble(await collect(client, ask("deepseek-chat", tools=TOOLS, tool_choice="required")))
        assert got["text"] == "只能说话。" and got["finish"] == "stop"
        body = bodies(provider_mock, "/chat/completions")[-1]
        assert "tools" not in body and "tool_choice" not in body
        await client.aclose()
    assert isinstance(o_client(provider_mock), ToolChatClient) and isinstance(a_client(provider_mock), ToolChatClient)
    assert takes_tools("openai", "deepseek", "deepseek-chat") and takes_tools("openai", None, "qwen-max")
    assert takes_tools("anthropic", "custom_anthropic", "glm-5.1")
    assert not takes_tools("openai", "openai", "o1-mini") and not takes_tools("openai", "openai", "whisper-1")
    assert not takes_tools("openai", "openai", "tts-1", ModelInfo(id="tts-1", caps=["tts"]))
    assert takes_tools("openai", "dashscope", "qwen-vl-max", ModelInfo(id="qwen-vl-max", caps=["chat", "vision"]))


@pytest.mark.parametrize("kind", ["a", "o"])
async def test_length_and_refusal_are_finish_reasons_not_errors(provider_mock, kind):
    provider_mock.cfg.agent = AgentScript([Round(text="写到一半", finish="length"), Round(finish="refusal")])
    client = a_client(provider_mock) if kind == "a" else o_client(provider_mock)
    model = "claude-opus-5-5" if kind == "a" else "deepseek-chat"
    cut = assemble(await collect(client, ask(model, tools=TOOLS)))
    assert (cut["text"], cut["finish"]) == ("写到一半", "length")
    assert assemble(await collect(client, ask(model, tools=TOOLS)))["finish"] == "refusal"
    with pytest.raises(ProviderError) as exc:  # the text-only stream keeps its contract
        async for _ in client.stream(ask(model)):
            pass
    assert exc.value.code == "refused"
    await client.aclose()


@pytest.mark.parametrize("kind", ["a", "o"])
async def test_chat_returns_tool_calls(provider_mock, kind):
    provider_mock.cfg.agent = AgentScript([TWO_CALLS])
    client = a_client(provider_mock) if kind == "a" else o_client(provider_mock)
    seen: list[dict[str, int]] = []
    result = await client.chat(ask("claude-opus-5-5" if kind == "a" else "deepseek-chat", tools=TOOLS,
                                   on_usage=seen.append))
    assert result.finish == "tool_calls" and result.text == "我先确认一下。"
    assert [(c.name, json.loads(c.arguments)) for c in result.tool_calls] == [("ask_user", ARGS_1), ("read_memory", ARGS_2)]
    assert seen[0]["cache_read_tokens"] == 1200 and seen[0]["cache_write_tokens"] == 300
    await client.aclose()


async def test_mid_stream_error_raises_and_retries_happen_before_the_first_event(provider_mock):
    provider_mock.cfg.fail["/v1/messages"] = [529]
    provider_mock.cfg.agent = AgentScript([Round(text="好")])
    conn = ResolvedConnection(id="a", name="A", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY)
    client = AnthropicChat(conn, retry_delays=(0.0,))
    assert assemble(await collect(client, ask("claude-opus-5-5", tools=TOOLS)))["text"] == "好"
    assert len(bodies(provider_mock, "/v1/messages")) == 2
    await client.aclose()


# ------------------------------------------------------------------ the script format and the in-process client


async def test_fake_chat_client_plays_the_script():
    script = script_from([
        {"text": "查一下", "calls": [{"name": "read_memory", "args": {"query": "x"}}], "pieces": 3,
         "usage": {"cache_read_tokens": 9}},
        {"text": "完", "finish": "stop"},
    ])
    client = FakeChatClient(script)
    seen: list[dict[str, int]] = []
    got = assemble([e async for e in client.stream_events(ask("m", tools=TOOLS, on_usage=seen.append))])
    assert got["calls"] == [{"id": "call_0001", "name": "read_memory", "arguments": '{"query":"x"}'}]
    assert got["pieces"] == {0: 3} and got["finish"] == "tool_calls" and seen[0]["cache_read_tokens"] == 9
    result = await client.chat(ask("m"))
    assert (result.text, result.finish, result.tool_calls) == ("完", "stop", ())
    assert [d async for d in client.stream(ask("m"))] == ["完"]  # the last round repeats
    assert len(client.calls) == 3 and client.calls[0].tools == TOOLS
    assert isinstance(client, ToolChatClient) and FakeChatClient([Round()], tools_ok=False).takes_tools("m") is False
    boom = FakeChatClient([Round(error=ProviderError("rate_limited", "x"))])
    with pytest.raises(ProviderError):
        await boom.chat(ask("m"))
    by_request = FakeChatClient(AgentScript(lambda req: Round(text=str(len(req.messages)))))
    assert (await by_request.chat(ask("m"))).text == "1"
    with pytest.raises(ValueError):
        round_from({"text": "x", "tool": []})
    assert [e.kind for e in events(Round(text="ab", reasoning="r"))] == ["reasoning", "text", "usage", "finish"]


async def test_mock_agent_endpoint(provider_mock):
    url = provider_mock.url + "/_mock/agent"
    async with httpx.AsyncClient() as http:
        assert (await http.post(url, json={"rounds": [{"text": "嗨", "calls": [{"name": "ask_user", "args": {}}]}]})).json() \
            == {"ok": True, "served": 0}
        client = o_client(provider_mock)
        got = assemble(await collect(client, ask("deepseek-chat", tools=TOOLS)))
        assert got["text"] == "嗨" and got["calls"][0]["name"] == "ask_user"
        assert (await http.post(url, json={})).json() == {"ok": True, "served": 1}
        assert provider_mock.cfg.agent is None
        assert (await http.post(url, json={"rounds": [{"finish": "nope"}]})).status_code == 400
        await client.aclose()
