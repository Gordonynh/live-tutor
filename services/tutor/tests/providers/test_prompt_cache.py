"""Provider prompt caching (docs/handoff/CACHE.md): where the clients put ``cache_control``, the token counts they
report, and the answer cache of ``ProviderModel`` (vision by image digest, streamed requests)."""

from __future__ import annotations

import base64
import dataclasses
from types import SimpleNamespace as NS

import pytest

from tutor.modelport import Image, ModelRequest, Msg
from tutor.modelport.provider import USAGE, ProviderModel
from tutor.providers.anthropic import AnthropicChat
from tutor.providers.base import ChatMsg, ChatRequest, ResolvedConnection
from tutor.providers.openai_compat import OpenAICompatChat
from tutor.testing.fakes import FakeChat, FakeHub

EPH = {"type": "ephemeral"}


class _Events:
    def __init__(self, events):
        self._it = iter(events)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None

    async def close(self):
        return None


class _Create:
    def __init__(self, events):
        self.events, self.calls = events, []

    async def create(self, **kw):
        self.calls.append(kw)
        return _Events(self.events)


def _repair_request(**kw) -> ChatRequest:
    return ChatRequest(model="m", system="稳定的系统提示", messages=(
        ChatMsg(role="user", text="<problem>题</problem>"), ChatMsg(role="assistant", text="第一稿"),
        ChatMsg(role="user", text="诊断：…"),
    ), **kw)


# ---------------------------------------------------------------- Anthropic


def anthropic_client(events) -> tuple[AnthropicChat, _Create]:
    chat = AnthropicChat(ResolvedConnection(id="a", name="a", kind="anthropic", base_url="https://api.anthropic.com",
                                            api_key="k"))
    create = _Create(events)
    chat._client = NS(messages=create)  # type: ignore[assignment]
    return chat, create


ANTHROPIC_EVENTS = [
    NS(type="message_start", message=NS(usage=NS(input_tokens=40, cache_read_input_tokens=5200,
                                                 cache_creation_input_tokens=900, output_tokens=1))),
    NS(type="content_block_start", content_block=NS(type="text")),
    NS(type="content_block_delta", delta=NS(type="text_delta", text="好。")),
    NS(type="message_delta", delta=NS(stop_reason="end_turn"), usage=NS(output_tokens=321)),
    NS(type="message_stop"),
]


async def test_anthropic_marks_the_system_prompt_and_the_shared_first_turn():
    chat, create = anthropic_client(ANTHROPIC_EVENTS)
    usage: dict[str, int] = {}
    out = [d async for d in chat.stream(_repair_request(cache_prefix=1, on_usage=usage.update))]
    assert out == ["好。"]
    body = create.calls[0]
    assert body["system"] == [{"type": "text", "text": "稳定的系统提示", "cache_control": EPH}]
    first, draft, fix = body["messages"]
    assert first["content"][-1]["cache_control"] == EPH  # the repair rounds of a step resend this turn
    assert all("cache_control" not in b for b in draft["content"] + fix["content"])
    assert usage == {"input_tokens": 40, "cache_read_tokens": 5200, "cache_write_tokens": 900, "output_tokens": 321}


async def test_anthropic_without_a_shared_prefix_marks_only_the_system_prompt():
    chat, create = anthropic_client(ANTHROPIC_EVENTS)
    _ = [d async for d in chat.stream(_repair_request())]
    body = create.calls[0]
    assert body["system"][0]["cache_control"] == EPH
    assert sum("cache_control" in b for m in body["messages"] for b in m["content"]) == 0


# ---------------------------------------------------------------- OpenAI-compatible / DashScope


def openai_client(conn: ResolvedConnection, chunks) -> tuple[OpenAICompatChat, _Create]:
    chat = OpenAICompatChat(conn)
    create = _Create(chunks)
    chat._client = NS(chat=NS(completions=create))  # type: ignore[assignment]
    return chat, create


OPENAI_CHUNKS = [
    NS(choices=[NS(delta=NS(content="好。"), finish_reason="stop")], usage=None),
    NS(choices=[], usage=NS(prompt_tokens=6000, completion_tokens=300,
                            prompt_tokens_details=NS(cached_tokens=5000, cache_creation_input_tokens=0))),
]
DASHSCOPE = ResolvedConnection(id="bl", name="百炼", kind="openai", preset="dashscope", api_key="k",
                               base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")


async def test_dashscope_explicit_cache_for_a_listed_model():
    chat, create = openai_client(DASHSCOPE, OPENAI_CHUNKS)
    usage: dict[str, int] = {}
    request = dataclasses.replace(_repair_request(cache_prefix=1, on_usage=usage.update), model="qwen-plus")
    _ = [d async for d in chat.stream(request)]
    system, first, draft, fix = create.calls[0]["messages"]
    assert system["content"] == [{"type": "text", "text": "稳定的系统提示", "cache_control": EPH}]
    assert first["content"][-1] == {"type": "text", "text": "<problem>题</problem>", "cache_control": EPH}
    assert draft["content"] == "第一稿" and fix["content"] == "诊断：…"
    assert usage == {"input_tokens": 1000, "cache_read_tokens": 5000, "cache_write_tokens": 0, "output_tokens": 300}


@pytest.mark.parametrize("conn,model", [
    (DASHSCOPE, "qwen-unlisted"),  # implicit cache only: same prefix, no markers
    (ResolvedConnection(id="ds", name="ds", kind="openai", base_url="https://api.deepseek.com", api_key="k"), "qwen-plus"),
])
async def test_no_explicit_markers_elsewhere(conn, model):
    chat, create = openai_client(conn, OPENAI_CHUNKS)
    req = ChatRequest(model=model, system="稳定的系统提示", cache_prefix=1,
                      messages=(ChatMsg(role="user", text="<problem>题</problem>"),))
    _ = [d async for d in chat.stream(req)]
    system, first = create.calls[0]["messages"]
    assert system == {"role": "system", "content": "稳定的系统提示"} and first["content"] == "<problem>题</problem>"


# ---------------------------------------------------------------- ProviderModel


class UsageChat(FakeChat):
    async def stream(self, req):
        async for d in super().stream(req):
            yield d
        if req.on_usage is not None:
            req.on_usage({"input_tokens": 10, "cache_read_tokens": 5000, "cache_write_tokens": 0, "output_tokens": 70})


def provider(tmp_path, reply="答。") -> tuple[ProviderModel, UsageChat]:
    chat = UsageChat(reply)
    hub = FakeHub({"lesson_writer": ("fake", "m1"), "vision": ("fake", "v1"), "answerer": ("fake", "a1")}, chat=chat)
    return ProviderModel(hub, cache_dir=tmp_path / "model"), chat


def req(role: str, n: int = 1, images=()) -> ModelRequest:
    msgs = [Msg(role="user", content="<problem>题</problem>", images=list(images))]
    if n == 3:
        msgs += [Msg(role="assistant", content="稿"), Msg(role="user", content="修")]
    return ModelRequest(role=role, system="系统", messages=msgs, prompt=f"{role}@v1")  # type: ignore[arg-type]


async def test_writing_requests_cache_through_the_first_turn(tmp_path):
    model, chat = provider(tmp_path)
    await model.complete(req("script"))
    await model.complete(req("repair", 3))
    _ = [d async for d in model.stream(req("live"))]
    assert [c.cache_prefix for c in chat.calls] == [1, 1, 0]


async def test_streamed_answers_are_cached_and_replayed(tmp_path):
    model, chat = provider(tmp_path, "stanza b1\n讲……\nstanza b2\n")
    first = "".join([d async for d in model.stream(req("script"))])
    again = "".join([d async for d in model.stream(req("script"))])
    assert first == again == "stanza b1\n讲……\nstanza b2\n" and len(chat.calls) == 1
    _ = [d async for d in model.stream(req("live"))]
    _ = [d async for d in model.stream(req("live"))]
    assert len(chat.calls) == 3  # live answers are never cached


async def test_a_photo_reading_is_cached_by_the_image_digest(tmp_path):
    model, chat = provider(tmp_path)
    png = Image(mime="image/png", data_b64=base64.b64encode(b"photo-1").decode())
    other = Image(mime="image/png", data_b64=base64.b64encode(b"photo-2").decode())
    await model.complete(req("vision", images=[png]))
    await model.complete(req("vision", images=[png]))
    assert len(chat.calls) == 1
    await model.complete(req("vision", images=[other]))
    assert len(chat.calls) == 2
    assert all(b"photo" not in p.read_bytes() for p in (tmp_path / "model").iterdir())  # never the image


async def test_usage_totals_per_prep(tmp_path):
    model, _ = provider(tmp_path)
    totals: dict[str, int] = {}
    token = USAGE.set(totals)
    try:
        await model.complete(req("script"))
        await model.complete(req("script"))  # answer cache
    finally:
        USAGE.reset(token)
    assert totals == {"calls": 1, "input_tokens": 10, "cache_read_tokens": 5000, "cache_write_tokens": 0,
                      "output_tokens": 70, "answer_cache_hits": 1}
