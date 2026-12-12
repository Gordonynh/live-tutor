"""Unit tests of the provider layer's pure parts: URL handling, capability classification, model
merging, error mapping, the retry loop, log redaction, the preference table."""

from __future__ import annotations

import logging

import pytest

from contracts import ModelInfo, ModelOverride
from tutor.providers import ProviderError, ResolvedConnection
from tutor.providers import redact
from tutor.providers.discovery import (
    caps_from_name, classify, discovery_request, merge_models, model_services, normalize_base_url, valid_url,
)
from tutor.providers.errors import call_with_retry, from_status, map_exception, parse_retry_after
from tutor.providers.prefs import chat_rank


# ------------------------------------------------------------------ URLs


@pytest.mark.parametrize("url,ok", [
    ("https://api.deepseek.com", True), ("http://127.0.0.1:8000/v1", True), ("not a url", False),
    ("ftp://x.example/v1", False), ("https://user:pw@x.example/v1", False), ("http://x.example:abc/v1", False),
    ("", False),
])
def test_valid_url(url, ok):
    assert valid_url(url) is ok


def test_normalize_base_url_cuts_pasted_endpoints_and_anthropic_v1():
    assert normalize_base_url("anthropic", "https://gw.example/v1/") == "https://gw.example"
    assert normalize_base_url("anthropic", "https://gw.example/v1/messages") == "https://gw.example"
    assert normalize_base_url("openai", "https://api.deepseek.com/v1/chat/completions") == "https://api.deepseek.com/v1"
    assert normalize_base_url("openai", " https://x.example/v1/audio/speech ") == "https://x.example/v1"
    assert normalize_base_url("openai", "https://x.example/v1") == "https://x.example/v1"


def conn(kind="openai", base="https://x.example/v1", preset=None) -> ResolvedConnection:
    return ResolvedConnection(id="c", name="c", kind=kind, base_url=base, api_key="k", preset=preset)


def test_discovery_request_per_vendor():
    assert discovery_request(conn("anthropic", "https://gw.example"))[0] == "https://gw.example/v1/models"
    assert discovery_request(conn(base="https://api.deepseek.com"))[0] == "https://api.deepseek.com/models"
    assert discovery_request(conn(base="http://127.0.0.1:11434/v1", preset="ollama"))[0] == "http://127.0.0.1:11434/api/tags"
    url, params = discovery_request(conn(base="https://dashscope.aliyuncs.com/compatible-mode/v1", preset="dashscope"))
    assert url == "https://dashscope.aliyuncs.com/api/v1/models" and params == {"page_no": 1, "page_size": 100}
    # dashscope preset on another host (a proxy): plain OpenAI listing, never another region's catalog
    assert discovery_request(conn(base="https://proxy.example/v1", preset="dashscope"))[0] == "https://proxy.example/v1/models"


# ------------------------------------------------------------------ capabilities


@pytest.mark.parametrize("mid,caps", [
    ("cosyvoice-v2", ["tts"]), ("sambert-zhichu-v1", ["tts"]), ("speech-02-hd", ["tts"]), ("qwen-tts", ["tts"]),
    ("FunAudioLLM/CosyVoice2-0.5B", ["tts"]), ("fishaudio/fish-speech-1.5", ["tts"]),
    ("paraformer-realtime-v2", []), ("paraformer-v2", ["stt"]), ("qwen3-asr-flash", ["stt"]), ("FunAudioLLM/SenseVoiceSmall", ["stt"]),
    ("whisper-large-v3", ["stt", "stt_words"]), ("gpt-4o-mini-transcribe", ["stt"]),
    ("BAAI/bge-m3", ["embedding"]), ("text-embedding-v4", ["embedding"]), ("intfloat/e5-large", ["embedding"]),
    ("gte-rerank-v2", []), ("BAAI/bge-reranker-v2-m3", []), ("omni-moderation-latest", []),
    ("wanx2.1-t2i-turbo", ["image_gen"]), ("black-forest-labs/FLUX.1-schnell", ["image_gen"]),
    ("gpt-4o", ["chat", "vision"]), ("glm-4.5v", ["chat", "vision"]), ("Qwen/Qwen2.5-VL-72B-Instruct", ["chat", "vision"]),
    ("deepseek-reasoner", ["chat"]), ("kimi-k2-0905-preview", ["chat"]), ("qwen-max", ["chat"]),
    ("qwen2.5-72b-instruct", ["chat"]), ("glm-4-plus", ["chat"]),
])
def test_caps_from_name(mid, caps):
    assert caps_from_name(mid) == caps


def test_classify_anthropic_metadata_and_gateway_without_it():
    item = {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "max_input_tokens": 1000, "max_tokens": 64,
            "capabilities": {"image_input": {"supported": True}, "effort": {"supported": False}}}
    m = classify(item, "anthropic")
    assert m.caps == ["chat", "vision"] and m.evidence == "metadata" and m.effort is False
    assert m.label == "Claude Opus 5.5" and m.max_input_tokens == 1000 and m.max_output_tokens == 64
    bare = classify({"id": "glm-4.6"}, "anthropic")
    assert bare.caps == ["chat"] and bare.evidence == "name" and bare.effort is None


def test_classify_openrouter_and_dashscope_metadata():
    orr = {"id": "openai/gpt-audio", "architecture": {"input_modalities": ["text", "image"],
                                                      "output_modalities": ["text", "audio"]}}
    m = classify(orr, "openai")
    assert m.evidence == "metadata" and set(m.caps) == {"chat", "vision", "tts"}
    ds = {"model": "qwen3-asr-flash", "capabilities": ["ASR"]}
    assert classify(ds, "openai").caps == ["stt"]
    assert model_services({"capabilities": ["TG"]}) == ["llm"]


def test_classify_dashscope_native_uses_model_code_not_display_name():
    # The native catalog has a callable code in ``model`` and a display name in ``name``;
    # calling the display name ("Qwen4-Max", "决策模型") is a 404 upstream.
    for code, name in (("qwen4-max", "Qwen4-Max"), ("decision-model", "决策模型")):
        m = classify({"model": code, "name": name, "capabilities": ["TG"]}, "openai")
        assert m.id == code and m.label == name
    same = classify({"name": "llama3:latest", "model": "llama3:latest"}, "openai")
    assert same.id == "llama3:latest" and same.label is None
    assert classify({"name": "models/gemini-x"}, "openai").id == "models/gemini-x"


def test_merge_models_override_add_hide():
    detected = [ModelInfo(id="a", caps=["chat"], evidence="name"), ModelInfo(id="b", caps=["chat"], evidence="name")]
    out = merge_models(detected, [ModelOverride(id="a", caps=["chat", "vision"]), ModelOverride(id="b", hidden=True),
                                  ModelOverride(id="whisper-x"), ModelOverride(id="z", caps=["tts"])])
    by = {m.id: m for m in out}
    assert set(by) == {"a", "whisper-x", "z"}
    assert by["a"].caps == ["chat", "vision"] and by["a"].evidence == "user" and by["a"].source == "listed"
    assert by["whisper-x"].caps == ["stt", "stt_words"] and by["whisper-x"].evidence == "name"
    assert by["z"].source == "manual" and by["z"].evidence == "user"


# ------------------------------------------------------------------ errors and retries


@pytest.mark.parametrize("status,text,code", [
    (401, "", "auth"), (403, "", "forbidden"), (404, "", "not_found"), (408, "", "timeout"),
    (429, "", "rate_limited"), (429, '{"error":{"code":"insufficient_quota"}}', "quota"),
    (400, "Arrearage", "bad_request"), (429, "Arrearage: account overdue", "quota"),
    (400, "This model's maximum context length is 128000 tokens", "context_too_long"),
    (400, "temperature is not supported", "bad_request"), (413, "", "context_too_long"),
    (500, "", "server"), (529, "", "server"), (503, "", "server"), (402, "", "quota"),
])
def test_from_status(status, text, code):
    err = from_status(status, text)
    assert err.code == code and err.status == status
    assert text.lower() not in err.public.lower() or not text


def test_map_exception_by_class_name_and_event_type():
    class APITimeoutError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    class APIStatusError(Exception):
        def __init__(self, status, body):
            super().__init__("Error code: secret-sk-abcdefghijkl")
            self.status_code, self.body = status, body

    assert map_exception(APITimeoutError()).code == "timeout"
    assert map_exception(APIConnectionError()).code == "unreachable"
    assert map_exception(ConnectionRefusedError()).code == "unreachable"
    # an SSE error event on a 200 stream: classified by the error type
    e = map_exception(APIStatusError(200, {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}))
    assert e.code == "server" and e.transient
    e = map_exception(APIStatusError(200, {"message": "m", "type": "rate_limit_exceeded"}))
    assert e.code == "rate_limited"
    e = map_exception(APIStatusError(401, {"error": {"type": "authentication_error"}}))
    assert e.code == "auth" and "secret" not in str(e) and "secret" not in e.detail
    assert map_exception(ValueError("bad json")).code == "invalid_response"


def test_parse_retry_after():
    assert parse_retry_after("2") == 2.0 and parse_retry_after(1.5) == 1.5
    assert parse_retry_after("soon") is None and parse_retry_after(-1) is None and parse_retry_after(True) is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0


async def test_retry_loop_transient_then_ok_and_permanent_at_once():
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise from_status(503)
        return "ok"

    assert await call_with_retry(flaky, delays=(0, 0, 0)) == "ok" and len(calls) == 3
    calls.clear()

    async def denied():
        calls.append(1)
        raise from_status(401)

    with pytest.raises(ProviderError) as e:
        await call_with_retry(denied, delays=(0, 0, 0))
    assert e.value.code == "auth" and len(calls) == 1


async def test_retry_loop_gives_up_on_long_retry_after_and_after_the_schedule():
    calls = []

    async def slow_down():
        calls.append(1)
        raise from_status(429, retry_after=60)

    with pytest.raises(ProviderError):
        await call_with_retry(slow_down, delays=(0, 0, 0))
    assert len(calls) == 1
    calls.clear()

    async def always_down():
        calls.append(1)
        raise from_status(502)

    with pytest.raises(ProviderError):
        await call_with_retry(always_down, delays=(0, 0))
    assert len(calls) == 3


# ------------------------------------------------------------------ redaction


def test_redact_known_secrets_and_credential_shapes():
    redact.add_secret("my-very-own-key-123")
    assert redact.redact("key=my-very-own-key-123 ok") == "key=*** ok"
    assert "abcdefghijkl" not in redact.redact("Authorization: Bearer abcdefghijkl")
    assert "zzzzzzzz" not in redact.redact("x-api-key: zzzzzzzz")
    assert "sk-ant-api03" not in redact.redact("got sk-ant-api03-abcdefghijklmnop back")
    assert redact.redact("nothing to hide") == "nothing to hide"


def test_log_records_are_redacted(caplog):
    redact.install()
    redact.add_secret("lt-secret-for-logs")
    log = logging.getLogger("tutor.providers.test")
    with caplog.at_level(logging.INFO, logger="tutor.providers.test"):
        log.info("calling with %s", "lt-secret-for-logs")
        log.warning("header Bearer qwertyuiop1234")
        try:
            raise RuntimeError("upstream said lt-secret-for-logs")
        except RuntimeError:
            log.exception("failed")
    text = caplog.text
    assert "lt-secret-for-logs" not in text and "qwertyuiop1234" not in text
    assert "***" in text


# ------------------------------------------------------------------ preference table


def test_chat_rank_order():
    order = ["claude-opus-5-5", "claude-opus-4-1", "claude-sonnet-5-5", "claude-haiku-5-5", "deepseek-reasoner",
             "deepseek-chat", "qwen3-max", "kimi-k2-turbo", "glm-4.6", "gpt-5.2", "gpt-4o", "llama3"]
    ranks = [chat_rank(m)[0] for m in order]
    assert ranks == sorted(ranks) and len(set(ranks)) == len(ranks)
    assert chat_rank("deepseek-ai/DeepSeek-V3.2")[0] == chat_rank("deepseek-v3")[0]
