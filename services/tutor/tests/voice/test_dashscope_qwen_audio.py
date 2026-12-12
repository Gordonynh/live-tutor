"""Qwen-Audio models on 百炼: TTS over the CosyVoice WebSocket, ASR Flash over HTTP, ASR streaming over WS."""

from __future__ import annotations

import asyncio
import io
import json
import wave

import httpx
import pytest

from contracts import RoleBinding
from tutor.providers import ResolvedConnection
from tutor.tts import vendor_dashscope as ds
from tutor.tts.factory import make_tts
from tutor.voice.stt import OpenAICompatStt, make_stt

CONN = ResolvedConnection(id="c1", name="百炼", kind="openai", preset="dashscope",
                          base_url="https://dashscope.aliyuncs.com/compatible-mode/v1", api_key="sk-test")


def _wav(ms: int = 500) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * (16 * ms))
    return buf.getvalue()


@pytest.mark.parametrize("model", ["qwen-audio-3.1-tts-plus", "qwen-audio-3.1-tts-flash", "qwen-audio-3.1-tts-next",
                                   "cosyvoice-v3.5-flash"])
def test_qwen_audio_tts_uses_websocket_adapter(model):
    assert isinstance(make_tts(CONN, RoleBinding(connection="c1", model=model, voice="longanhuan_v3.1")),
                      ds.DashScopeTts)


def test_asr_routing():
    def kind(model: str) -> type:
        return type(make_stt(CONN, RoleBinding(connection="c1", model=model)))
    assert kind("qwen-audio-3.1-asr-flash") is ds.DashScopeHttpStt
    assert kind("fun-asr-flash-2026-06-15") is ds.DashScopeHttpStt
    assert kind("qwen-audio-3.1-asr-flash-streaming") is ds.DashScopeStt
    assert kind("fun-asr-realtime") is ds.DashScopeStt
    assert kind("paraformer-realtime-v2") is ds.DashScopeStt
    assert kind("qwen-audio-3.1-asr-flash-filetrans") is OpenAICompatStt  # async file jobs: not supported here


def test_http_asr_url():
    assert ds.http_asr_url(CONN.base_url) == \
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


@pytest.mark.parametrize("nested", [False, True])
def test_http_stt_parses_text_and_words(monkeypatch, nested):
    sent: dict = {}
    inner = {"sentence": {"sentence_id": 1, "sentence_end": True, "begin_time": 160, "end_time": 900,
                          "text": "老师，导数", "words": [
                              {"text": "老师", "begin_time": 160, "end_time": 500, "punctuation": "，"},
                              {"text": "导数", "begin_time": 500, "end_time": 900, "punctuation": ""}]}}
    payload = {"output": {"output": inner} if nested else inner, "usage": {"duration": 1}}

    async def fake_send(do):
        req = await do()
        return req

    class FakeClient:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, headers, json):  # noqa: A002 - httpx's own name
            sent.update(url=url, headers=headers, body=json)
            return httpx.Response(200, content=__import__("json").dumps(payload).encode())

    monkeypatch.setattr(ds.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(ds, "send_with_retry", fake_send)
    res = asyncio.run(ds.DashScopeHttpStt(CONN, "qwen-audio-3.1-asr-flash").transcribe(_wav(1000), "audio/wav",
                                                                                        words=True))
    assert res.text == "老师，导数" and res.dur == 1000
    assert [(w.text, w.t0, w.t1) for w in res.words] == [("老师，", 160, 500), ("导数", 500, 900)]
    body = sent["body"]
    assert body["model"] == "qwen-audio-3.1-asr-flash"
    assert body["parameters"] == {"format": "wav", "sample_rate": "16000", "language_hints": ["zh"]}
    data = body["input"]["messages"][0]["content"][0]["input_audio"]["data"]
    assert data.startswith("data:audio/wav;base64,")
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert "sk-test" not in json.dumps(body)
