"""The two chat clients against the protocol mock (tutor.testing.provider_mock) and, for endpoint
quirks the mock does not have, a small local server: effort only with metadata, parameter
fallbacks that are remembered, retries before the first streamed delta only, refusals, images,
headers, and keys that never show up in what the server logs."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from contracts import ConnectionIn, ModelOverride
from tutor.providers import ChatMsg, ChatRequest, ImagePart, ProviderError, ProviderHub, ResolvedConnection
from tutor.providers.anthropic import AnthropicChat
from tutor.providers.hub import solid_png_b64
from tutor.providers.openai_compat import OpenAICompatChat, takes_temperature
from tutor.testing import KEY

FAST = (0.0, 0.0, 0.0)


def ask(model: str, text: str = "问", **kw: Any) -> ChatRequest:
    return ChatRequest(model=model, system="你是老师", messages=(ChatMsg(role="user", text=text),), max_tokens=1024, **kw)


def a_conn(mock, **kw) -> ResolvedConnection:
    return ResolvedConnection(id="a", name="A", kind="anthropic", base_url=mock.anthropic_base, api_key=KEY, **kw)


def o_conn(base: str, key: str = KEY, **kw) -> ResolvedConnection:
    return ResolvedConnection(id="o", name="O", kind="openai", base_url=base, api_key=key, **kw)


def last(mock, suffix: str) -> dict[str, Any]:
    return [r for r in mock.cfg.log if r["path"].endswith(suffix)][-1]


# ------------------------------------------------------------------ Anthropic


async def test_anthropic_effort_only_with_metadata(provider_mock, tmp_path):
    hub = ProviderHub(tmp_path / "p.json", env={})
    view = hub.upsert(None, ConnectionIn(name="A", kind="anthropic", base_url=provider_mock.anthropic_base + "/v1",
                                         api_key=KEY))
    client = hub.chat_client(hub.connection(view.id))
    await client.chat(ask("claude-opus-5-5", effort="low"))  # not detected yet: effort unknown → not sent
    assert "output_config" not in last(provider_mock, "/v1/messages")["body"]
    await hub.detect(view.id)
    await client.chat(ask("claude-opus-5-5", effort="low"))
    assert last(provider_mock, "/v1/messages")["body"]["output_config"] == {"effort": "low"}
    provider_mock.cfg.anthropic_models[1]["effort"] = False  # haiku says no
    await hub.detect(view.id)
    await client.chat(ask("claude-haiku-5-5", effort="high"))
    body = last(provider_mock, "/v1/messages")["body"]
    assert "output_config" not in body and "thinking" not in body and "temperature" not in body


async def test_anthropic_headers_version_images_and_merged_turns(provider_mock):
    client = AnthropicChat(a_conn(provider_mock, headers={"X-Gw": "gw-secret"}, api_version="2026-10-21"),
                           retry_delays=FAST)
    req = ChatRequest(model="claude-opus-5-5", system="sys", max_tokens=1024, stop=("。",), messages=(
        ChatMsg(role="user", text="看图", images=(ImagePart(mime="image/png", data_b64=solid_png_b64()),)),
        ChatMsg(role="user", text="再说一遍"),
    ))
    res = await client.chat(req)
    assert res.text == "好。" and res.usage["prompt_tokens"] == 25
    entry = last(provider_mock, "/v1/messages")
    assert entry["auth_ok"] and entry["headers"]["anthropic-version"] == "2026-10-21"
    assert entry["headers"]["x-gw"] == "gw-secret"
    body = entry["body"]
    assert body["system"] == [{"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]
    assert body["stop_sequences"] == ["。"]
    assert len(body["messages"]) == 1  # same-role turns merged
    blocks = body["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/png"
    assert [b["text"] for b in blocks if b["type"] == "text"] == ["看图", "再说一遍"]
    assert KEY not in json.dumps(provider_mock.cfg.log)
    await client.aclose()


async def test_anthropic_stream_retries_before_first_delta_only(provider_mock):
    client = AnthropicChat(a_conn(provider_mock), retry_delays=FAST)
    provider_mock.cfg.reply = "甲乙丙丁戊己庚辛"
    provider_mock.cfg.fail = {"/v1/messages": [529]}
    assert "".join([d async for d in client.stream(ask("claude-opus-5-5"))]) == "甲乙丙丁戊己庚辛"
    n = len([r for r in provider_mock.cfg.log if r["path"].endswith("/v1/messages")])
    assert n == 2
    provider_mock.cfg.stream_error_after = 1  # error event after the first delta: no retry
    got: list[str] = []
    with pytest.raises(ProviderError) as e:
        async for d in client.stream(ask("claude-opus-5-5")):
            got.append(d)
    assert got == ["甲乙丙丁"] and e.value.code == "server"
    assert len([r for r in provider_mock.cfg.log if r["path"].endswith("/v1/messages")]) == n + 1


async def test_anthropic_stream_refusal_and_unknown_model(provider_mock):
    client = AnthropicChat(a_conn(provider_mock), retry_delays=FAST)
    provider_mock.cfg.refuse = True
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask("claude-opus-5-5"))]
    assert e.value.code == "refused"
    provider_mock.cfg.refuse = False
    with pytest.raises(ProviderError) as e:
        await client.chat(ask("claude-nonexistent"))
    assert e.value.code == "not_found"


async def test_anthropic_long_retry_after_is_not_waited_for(provider_mock):
    client = AnthropicChat(a_conn(provider_mock), retry_delays=FAST)
    provider_mock.cfg.fail = {"/v1/messages": [429]}
    provider_mock.cfg.retry_after = "120"
    t0 = time.monotonic()
    with pytest.raises(ProviderError) as e:
        await client.chat(ask("claude-opus-5-5"))
    assert e.value.code == "rate_limited" and e.value.retry_after == 120 and time.monotonic() - t0 < 5


async def test_invalid_and_unreachable_base_urls():
    bad = AnthropicChat(ResolvedConnection(id="x", name="x", kind="anthropic", base_url="not a url", api_key="k"))
    with pytest.raises(ProviderError) as e:
        await bad.chat(ask("m"))
    assert e.value.code == "invalid_url"
    down = OpenAICompatChat(o_conn("http://127.0.0.1:9/v1"), retry_delays=(0.0,))
    with pytest.raises(ProviderError) as e:
        await down.chat(ask("m"))
    assert e.value.code == "unreachable"


# ------------------------------------------------------------------ OpenAI-compatible against the mock


async def test_openai_temperature_rule_and_images(provider_mock):
    provider_mock.cfg.openai_models.append("gpt-5.2")
    client = OpenAICompatChat(o_conn(provider_mock.openai_base), retry_delays=FAST)
    await client.chat(ask("deepseek-chat"))
    assert last(provider_mock, "/chat/completions")["body"]["temperature"] == 0.3
    req = ChatRequest(model="gpt-5.2", system="", max_tokens=8, messages=(
        ChatMsg(role="user", text="颜色？", images=(ImagePart(mime="image/png", data_b64="QUJD"),)),))
    await client.chat(req)
    body = last(provider_mock, "/chat/completions")["body"]
    assert "temperature" not in body and body["messages"][0]["role"] == "user"  # no empty system message
    parts = body["messages"][0]["content"]
    assert parts[0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    assert parts[1] == {"type": "text", "text": "颜色？"}
    assert not takes_temperature("o3-mini") and not takes_temperature("kimi-k2") and takes_temperature("glm-4.6")


async def test_openai_stream_asks_usage_and_retries_before_first_delta(provider_mock):
    client = OpenAICompatChat(o_conn(provider_mock.openai_base), retry_delays=FAST)
    provider_mock.cfg.fail = {"/chat/completions": [503, 429]}
    provider_mock.cfg.reply = "所以是一百二十度。"
    assert "".join([d async for d in client.stream(ask("deepseek-chat"))]) == "所以是一百二十度。"
    body = last(provider_mock, "/chat/completions")["body"]
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}


async def test_openai_content_filter_is_refused(provider_mock):
    client = OpenAICompatChat(o_conn(provider_mock.openai_base), retry_delays=FAST)
    provider_mock.cfg.refuse = True
    with pytest.raises(ProviderError) as e:
        await client.chat(ask("deepseek-chat"))
    assert e.value.code == "refused"
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask("deepseek-chat"))]
    assert e.value.code == "refused"


async def test_openai_auth_error_carries_no_key(provider_mock):
    client = OpenAICompatChat(o_conn(provider_mock.openai_base, key="sk-wrong-but-secret-123"), retry_delays=FAST)
    with pytest.raises(ProviderError) as e:
        await client.chat(ask("deepseek-chat"))
    err = e.value
    assert err.code == "auth" and err.status == 401
    assert "sk-wrong" not in f"{err} {err.public} {err.detail}"
    assert len([r for r in provider_mock.cfg.log if r["path"].endswith("/chat/completions")]) == 1  # not retried


# ------------------------------------------------------------------ endpoint quirks (local server)


@contextmanager
def serve(app: FastAPI):
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline and thread.is_alive(), "quirk server did not start"
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/v1"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def quirk_app(bodies: list[dict[str, Any]]) -> FastAPI:
    """Rejects ``max_tokens`` (wants ``max_completion_tokens``), ``stream_options`` and ``temperature``
    the way OpenAI-compatible endpoints word it, and streams reasoning before the answer."""
    app = FastAPI()

    def bad(msg: str) -> JSONResponse:
        return JSONResponse({"error": {"message": msg, "type": "invalid_request_error", "param": None,
                                       "code": "unsupported_parameter"}}, status_code=400)

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        body = await request.json()
        bodies.append(body)
        if "max_tokens" in body:
            return bad("Unsupported parameter: 'max_tokens' is not supported with this model. "
                       "Use 'max_completion_tokens' instead.")
        if "stream_options" in body:
            return bad("Unrecognized request argument supplied: stream_options")
        if "temperature" in body:
            return bad("Unsupported value: 'temperature' does not support 0.3 with this model.")
        base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": body["model"]}
        if not body.get("stream"):
            return {"id": "c1", "object": "chat.completion", "created": 1, "model": body["model"],
                    "choices": [{"index": 0, "finish_reason": "length",
                                 "message": {"role": "assistant", "content": "截断", "reasoning_content": "想"}}]}

        async def gen():
            for delta in ({"role": "assistant", "reasoning_content": "先想一想"}, {"reasoning": "再想"},
                          {"content": "答"}, {"content": "案"}):
                yield f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]})}\n\n"
            yield f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


async def test_openai_parameter_fallbacks_are_remembered():
    bodies: list[dict[str, Any]] = []
    with serve(quirk_app(bodies)) as base:
        client = OpenAICompatChat(o_conn(base), retry_delays=FAST)
        res = await client.chat(ask("glm-4.6"))
        assert res.text == "截断" and res.finish == "length"  # reasoning_content never in the text
        assert [sorted(k for k in b if k in ("max_tokens", "max_completion_tokens", "temperature")) for b in bodies] == [
            ["max_tokens", "temperature"], ["max_completion_tokens", "temperature"], ["max_completion_tokens"]]
        bodies.clear()
        assert "".join([d async for d in client.stream(ask("glm-4.6"))]) == "答案"
        assert len(bodies) == 2 and "stream_options" in bodies[0] and "stream_options" not in bodies[1]
        assert "max_tokens" not in bodies[0] and "temperature" not in bodies[0]  # remembered
        bodies.clear()
        assert "".join([d async for d in client.stream(ask("glm-4.6"))]) == "答案"
        assert len(bodies) == 1  # stream_options remembered too
        await client.aclose()


def test_hub_chat_client_is_cached_and_rebuilt_on_change(provider_mock, tmp_path):
    hub = ProviderHub(tmp_path / "p.json", env={})
    v = hub.upsert(None, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base, api_key=KEY,
                                      models=[ModelOverride(id="deepseek-chat", caps=["chat"])]))
    c1 = hub.chat_client(hub.connection(v.id))
    assert hub.chat_client(hub.connection(v.id)) is c1
    hub.upsert(v.id, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base, api_key="other"))
    assert hub.chat_client(hub.connection(v.id)) is not c1
    assert "other" not in repr(hub.connection(v.id))
