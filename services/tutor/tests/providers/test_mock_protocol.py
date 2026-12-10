"""The provider mock speaks the documented wire protocols (docs/V04-ARCH.md §8.1). These run from the
day of the design with plain httpx, so a builder can trust the mock before writing a client."""

from __future__ import annotations

import json

import httpx
import pytest

from tutor.testing import KEY
from tutor.testing.provider_mock import mp3_silence, wav_ms, wav_silence
from tutor.tts.mp3 import mp3_duration_ms

A_HEADERS = {"x-api-key": KEY, "anthropic-version": "2023-06-01"}
O_HEADERS = {"Authorization": f"Bearer {KEY}"}


def sse_events(text: str) -> list[tuple[str | None, str]]:
    out = []
    for block in text.strip().split("\n\n"):
        name, data = None, ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
        out.append((name, data))
    return out


# ------------------------------------------------------------------ Anthropic


def test_anthropic_models_paginate(provider_mock):
    base = provider_mock.anthropic_base
    ids, after = [], None
    for _ in range(5):
        params = {"after_id": after} if after else {}
        page = httpx.get(f"{base}/v1/models", headers=A_HEADERS, params=params).json()
        ids += [m["id"] for m in page["data"]]
        assert all(m["type"] == "model" and "capabilities" in m for m in page["data"])
        if not page["has_more"]:
            break
        after = page["last_id"]
    assert ids == ["claude-opus-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]
    assert page["data"][0]["capabilities"]["image_input"] == {"supported": True}


def test_anthropic_auth_error_shape(provider_mock):
    r = httpx.get(f"{provider_mock.anthropic_base}/v1/models", headers={"x-api-key": "wrong"})
    assert r.status_code == 401
    assert r.json() == {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    assert provider_mock.cfg.log[-1]["auth_ok"] is False
    assert "x-api-key" not in provider_mock.cfg.log[-1]["headers"]  # the key is never recorded


def test_anthropic_message_plain(provider_mock):
    provider_mock.cfg.reply = "因为二面角的平面角是 BED。"
    body = {"model": "claude-opus-5-5", "max_tokens": 1000, "system": "你是老师",
            "messages": [{"role": "user", "content": "为什么"}]}
    r = httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body).json()
    assert r["type"] == "message" and r["stop_reason"] == "end_turn"
    # Opus 5.5 always thinks; display "omitted" leaves the thinking text empty (FIX4 #8)
    assert r["content"][0]["type"] == "thinking" and r["content"][0]["thinking"] == ""
    assert r["content"][1:] == [{"type": "text", "text": "因为二面角的平面角是 BED。"}]
    assert r["usage"]["output_tokens"] > len("因为二面角的平面角是 BED。")  # thinking tokens are counted
    assert provider_mock.cfg.log[-1]["body"]["system"] == "你是老师"


def test_anthropic_message_stream_event_order(provider_mock):
    provider_mock.cfg.reply = "一二三四五六七"
    body = {"model": "claude-opus-5-5", "max_tokens": 1000, "stream": True,
            "messages": [{"role": "user", "content": "x"}]}
    with httpx.stream("POST", f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = sse_events(r.read().decode())
    names = [n for n, _ in events]
    assert names[:3] == ["message_start", "content_block_start", "ping"]
    assert json.loads(events[1][1])["content_block"]["type"] == "thinking"  # FIX4 #8: thinking block first
    assert any(json.loads(d)["delta"]["type"] == "signature_delta" for n, d in events if n == "content_block_delta")
    assert names[-3:] == ["content_block_stop", "message_delta", "message_stop"]
    for name, data in events:
        assert json.loads(data)["type"] == name
    text = "".join(json.loads(d)["delta"].get("text", "") for n, d in events if n == "content_block_delta")
    assert text == "一二三四五六七"
    assert json.loads(events[-2][1])["delta"]["stop_reason"] == "end_turn"


def test_anthropic_thinking_counts_toward_max_tokens(provider_mock):
    """FIX4 #8: a reply that does not fit after the thinking stops with stop_reason max_tokens."""
    provider_mock.cfg.reply = "讲" * 500
    body = {"model": "claude-opus-5-5", "max_tokens": 400, "output_config": {"effort": "high"},
            "messages": [{"role": "user", "content": "x"}]}
    r = httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body).json()
    assert r["stop_reason"] == "max_tokens" and r["usage"]["output_tokens"] <= 400
    assert all(b["type"] != "text" for b in r["content"])  # effort high thinks past the whole budget
    body["max_tokens"] = 128_001
    assert httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body).status_code == 400
    body.update(max_tokens=1000, thinking={"type": "disabled"})
    assert httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body).status_code == 400


def test_anthropic_models_capabilities_tree(provider_mock):
    r = httpx.get(f"{provider_mock.anthropic_base}/v1/models", headers=A_HEADERS, params={"limit": 1}).json()
    caps = r["data"][0]["capabilities"]
    assert caps["thinking"]["types"]["adaptive"]["supported"] is True
    assert caps["thinking"]["types"]["enabled"]["supported"] is False
    assert caps["effort"]["supported"] and caps["effort"]["max"]["supported"]
    assert caps["image_input"] == {"supported": True}


def test_anthropic_stream_error_event_and_injected_429(provider_mock):
    provider_mock.cfg.reply = "一二三四五六七八九"
    provider_mock.cfg.stream_error_after = 1
    body = {"model": "claude-opus-5-5", "max_tokens": 1000, "stream": True, "messages": [{"role": "user", "content": "x"}]}
    with httpx.stream("POST", f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body) as r:
        events = sse_events(r.read().decode())
    assert events[-1][0] == "error"
    assert json.loads(events[-1][1])["error"]["type"] == "overloaded_error"

    provider_mock.cfg.fail = {"/v1/messages": [429]}
    r = httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body)
    assert r.status_code == 429 and r.headers["retry-after"] == "0"
    assert r.json()["error"]["type"] == "rate_limit_error"


def test_anthropic_rejects_temperature_on_opus_5_5(provider_mock):
    body = {"model": "claude-opus-5-5", "max_tokens": 10, "temperature": 0.2, "messages": [{"role": "user", "content": "x"}]}
    r = httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS, json=body)
    assert r.status_code == 400


# ------------------------------------------------------------------ OpenAI-compatible


def test_openai_models_and_auth(provider_mock):
    r = httpx.get(f"{provider_mock.openai_base}/models", headers=O_HEADERS).json()
    assert r["object"] == "list"
    assert "whisper-1" in [m["id"] for m in r["data"]]
    bad = httpx.get(f"{provider_mock.openai_base}/models", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_api_key"


def test_openai_chat_stream_ends_with_done(provider_mock):
    provider_mock.cfg.reply = "所以是一百二十度。"
    body = {"model": "deepseek-chat", "stream": True, "stream_options": {"include_usage": True},
            "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]}
    with httpx.stream("POST", f"{provider_mock.openai_base}/chat/completions", headers=O_HEADERS, json=body) as r:
        lines = [ln for ln in r.read().decode().splitlines() if ln.startswith("data:")]
    assert lines[-1] == "data: [DONE]"
    chunks = [json.loads(ln[5:]) for ln in lines[:-1]]
    assert all(c["object"] == "chat.completion.chunk" for c in chunks)
    text = "".join((c["choices"][0]["delta"].get("content") or "") for c in chunks if c["choices"])
    assert text == "所以是一百二十度。"
    assert [c["choices"][0]["finish_reason"] for c in chunks if c["choices"]][-1] == "stop"
    assert chunks[-1]["choices"] == [] and chunks[-1]["usage"]["total_tokens"] > 0


def test_openai_unknown_model_is_404(provider_mock):
    body = {"model": "nope", "messages": [{"role": "user", "content": "q"}]}
    r = httpx.post(f"{provider_mock.openai_base}/chat/completions", headers=O_HEADERS, json=body)
    assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"


def test_speech_then_word_timestamps_round_trip(provider_mock):
    say = "先看题目。BE等于三分之二"
    r = httpx.post(f"{provider_mock.openai_base}/audio/speech", headers=O_HEADERS,
                   json={"model": "tts-1", "input": say, "voice": "alloy", "response_format": "wav"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    ms = wav_ms(r.content)
    assert ms == 12 * 180
    files = {"file": ("a.wav", r.content, "audio/wav")}
    data = {"model": "whisper-1", "response_format": "verbose_json", "timestamp_granularities[]": "word"}
    t = httpx.post(f"{provider_mock.openai_base}/audio/transcriptions", headers=O_HEADERS, files=files, data=data).json()
    assert t["text"] == say
    assert [w["word"] for w in t["words"]][:3] == ["先", "看", "题"]
    assert "BE" in [w["word"] for w in t["words"]]
    starts = [w["start"] for w in t["words"]]
    assert starts == sorted(starts) and t["words"][-1]["end"] == pytest.approx(ms / 1000, abs=0.01)
    assert provider_mock.cfg.log[-1]["body"]["timestamp_granularities[]"] == "word"


def test_json_only_transcription_models_refuse_verbose_json(provider_mock):
    files = {"file": ("a.wav", wav_silence(500), "audio/wav")}
    data = {"model": "gpt-4o-transcribe", "response_format": "verbose_json"}
    r = httpx.post(f"{provider_mock.openai_base}/audio/transcriptions", headers=O_HEADERS, files=files, data=data)
    assert r.status_code == 400
    provider_mock.cfg.transcript = "为什么是平面角"
    data = {"model": "gpt-4o-transcribe", "response_format": "json"}
    files = {"file": ("a.wav", wav_silence(500), "audio/wav")}
    r = httpx.post(f"{provider_mock.openai_base}/audio/transcriptions", headers=O_HEADERS, files=files, data=data)
    assert r.json() == {"text": "为什么是平面角"}


def test_mp3_speech_has_a_readable_duration(provider_mock):
    r = httpx.post(f"{provider_mock.openai_base}/audio/speech", headers=O_HEADERS,
                   json={"model": "tts-1", "input": "一二三四五", "voice": "alloy"})
    assert r.headers["content-type"] == "audio/mpeg"
    assert abs(mp3_duration_ms(r.content) - 5 * 180) < 30
    assert mp3_duration_ms(mp3_silence(1000)) == pytest.approx(1000, abs=30)
