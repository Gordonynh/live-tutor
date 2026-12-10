"""FIX4 (v0.4 review): stored keys stay with their host (#3), output budgets and truncation (#2),
reasoning effort and token-limit fallbacks on OpenAI-compatible endpoints (#7), classification of
realistic vendor lists (#6, #11), automatic choices (#6, #7)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import ConnectionIn, ModelInfo
from tutor.guard import LocalOnly, host_name
from tutor.providers import ChatMsg, ChatRequest, ProviderError, ProviderHub, ResolvedConnection
from tutor.providers.anthropic import AnthropicChat
from tutor.providers.api import build_settings_router
from tutor.providers.discovery import caps_from_name, classify
from tutor.providers.openai_compat import OpenAICompatChat, takes_reasoning_effort, token_limit_from
from tutor.providers.prefs import Candidate, best_chat, chat_rank
from tutor.providers.store import resolve_record, valid_key_env
from tutor.testing import KEY

FAST = (0.0, 0.0, 0.0)


def ask(model: str, max_tokens: int, **kw) -> ChatRequest:
    return ChatRequest(model=model, system="", messages=(ChatMsg(role="user", text="问"),), max_tokens=max_tokens, **kw)


def other_host(url: str) -> str:
    """Same server, another origin (``localhost`` instead of ``127.0.0.1``)."""
    return url.replace("127.0.0.1", "localhost")


def models_calls(mock):
    return [e for e in mock.cfg.log if e["path"].endswith("/models")]


# ------------------------------------------------------------------ #3 keys stay with their host


async def test_probe_of_an_env_connection_at_another_host_sends_no_key(tmp_path, provider_mock):
    hub = ProviderHub(tmp_path / "p.json", env={"ANTHROPIC_API_KEY": KEY, "ANTHROPIC_BASE_URL": provider_mock.anthropic_base})
    same = await hub.probe(ConnectionIn(name="x", kind="anthropic", base_url=provider_mock.anthropic_base, api_key="***"),
                           "env-anthropic")
    assert same.status == "ok" and models_calls(provider_mock)[-1]["auth_ok"]
    moved = await hub.probe(ConnectionIn(name="x", kind="anthropic", base_url=other_host(provider_mock.anthropic_base),
                                         api_key="***"), "env-anthropic")
    assert moved.status == "auth"
    assert not models_calls(provider_mock)[-1]["auth_ok"]  # nothing (or no valid key) reached the new host
    await hub.aclose()


async def test_editing_the_base_url_to_another_host_drops_the_stored_key(tmp_path, provider_mock):
    hub = ProviderHub(tmp_path / "p.json", env={})
    v = hub.upsert(None, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base, api_key=KEY,
                                      headers={"X-Gw": "gw-secret"}))
    hub.upsert(v.id, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base + "/", api_key="***",
                                  headers={"X-Gw": "***"}))
    assert hub.connection(v.id).api_key == KEY  # same origin: kept
    hub.upsert(v.id, ConnectionIn(name="O", kind="openai", base_url=other_host(provider_mock.openai_base), api_key="***",
                                  headers={"X-Gw": "***"}))
    conn = hub.connection(v.id)
    assert conn.api_key == "" and conn.headers == {"X-Gw": ""}
    assert (await hub.detect(v.id)).status == "auth" and not models_calls(provider_mock)[-1]["auth_ok"]
    hub.upsert(v.id, ConnectionIn(name="O", kind="openai", base_url=other_host(provider_mock.openai_base), api_key=KEY))
    assert (await hub.detect(v.id)).status == "ok"  # a key typed for the new host is used
    await hub.aclose()


def test_key_env_must_name_an_api_key_variable(tmp_path):
    hub = ProviderHub(tmp_path / "p.json", env={"SOME_OTHER_SECRET": "s3cret", "DEEPSEEK_API_KEY": "k"})
    app = FastAPI()
    app.include_router(build_settings_router(hub))
    with TestClient(app) as c:
        body = {"name": "x", "kind": "openai", "base_url": "http://127.0.0.1:9/v1", "key_env": "SOME_OTHER_SECRET"}
        assert c.post("/api/settings/connections", json=body).status_code == 400
        assert c.post("/api/settings/probe", json=body).status_code == 400
        ok = c.post("/api/settings/connections", json={**body, "key_env": "DEEPSEEK_API_KEY"})
        assert ok.status_code == 200 and ok.json()["key_source"] == "env"
    assert valid_key_env("ANTHROPIC_API_KEY") and valid_key_env("QIANFAN_API_KEY")
    assert not valid_key_env("HOME") and not valid_key_env("AWS_SECRET_ACCESS_KEY") and not valid_key_env("x_api_key")
    rec = {"id": "c", "kind": "openai", "base_url": "http://h", "key_env": "SOME_OTHER_SECRET", "api_key": ""}
    assert resolve_record(rec, {"SOME_OTHER_SECRET": "s3cret"}).api_key == ""  # a hand-edited file cannot either


def test_local_only_guard():
    app = FastAPI()

    @app.get("/api/x")
    def get_x():
        return {"ok": True}

    @app.post("/api/x")
    def post_x():
        return {"ok": True}

    app.add_middleware(LocalOnly, hosts={"127.0.0.1", "localhost", "::1", "testserver"})
    with TestClient(app) as c:
        assert c.get("/api/x").status_code == 200
        assert c.get("/api/x", headers={"Host": "attacker.example"}).status_code == 400
        assert c.get("/api/x", headers={"Host": "attacker.example:7860"}).status_code == 400
        assert c.get("/api/x", headers={"Host": "127.0.0.1:7860"}).status_code == 200
        assert c.post("/api/x", headers={"Origin": "http://evil.example"}).status_code == 403
        assert c.post("/api/x", headers={"Origin": "http://localhost:5273"}).status_code == 200
        assert c.get("/api/x", headers={"Origin": "http://evil.example"}).status_code == 200  # reads are not writes
    assert host_name("[::1]:7860") == "::1" and host_name("LocalHost:1") == "localhost"


def test_the_app_installs_the_guard(tmp_path, monkeypatch):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    monkeypatch.setenv("LT_DATA_DIR", str(tmp_path))
    app = create_app(load_settings())
    assert any(m.cls is LocalOnly for m in app.user_middleware)
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/health", headers={"Host": "rebind.attacker.example"}).status_code == 400
        assert c.post("/api/settings/probe", headers={"Origin": "http://rebind.attacker.example"},
                      json={"name": "x", "kind": "openai", "base_url": "http://127.0.0.1:9"}).status_code == 403


# ------------------------------------------------------------------ #2 budgets and truncation


async def test_a_reply_cut_by_max_tokens_is_truncated_not_text(provider_mock):
    provider_mock.cfg.reply = "讲" * 3000
    client = AnthropicChat(ResolvedConnection(id="a", name="A", kind="anthropic", base_url=provider_mock.anthropic_base,
                                              api_key=KEY), retry_delays=FAST)
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask("claude-opus-5-5", 2000))]
    assert e.value.code == "truncated"
    assert [d async for d in client.stream(ask("claude-opus-5-5", 32_000))] != []
    await client.aclose()


async def test_openai_length_finish_is_truncated(provider_mock):
    provider_mock.cfg.reply = "讲" * 3000
    client = OpenAICompatChat(ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base,
                                                 api_key=KEY), retry_delays=FAST)
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask("qwen-vl-max", 1000))]
    assert e.value.code == "truncated"
    await client.aclose()


async def test_a_token_range_error_lowers_the_budget_once_and_is_remembered(provider_mock):
    provider_mock.cfg.reply = "好。"
    client = OpenAICompatChat(ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base,
                                                 api_key=KEY), retry_delays=FAST)
    assert "".join([d async for d in client.stream(ask("deepseek-chat", 32_000))]) == "好。"
    sent = [e["body"]["max_tokens"] for e in provider_mock.cfg.log if e["path"].endswith("/chat/completions")]
    assert sent == [32_000, 8192]
    assert (await client.chat(ask("deepseek-chat", 32_000))).text == "好。"
    sent = [e["body"]["max_tokens"] for e in provider_mock.cfg.log if e["path"].endswith("/chat/completions")]
    assert sent[-1] == 8192 and len(sent) == 3  # remembered: no second rejection
    assert token_limit_from(Exception("Invalid max_tokens value, the valid range of max_tokens is [1, 8192]"), 32_000) == 8192
    assert token_limit_from(Exception("max_tokens is too large"), 32_000) == 16_000
    assert token_limit_from(Exception("temperature is not supported"), 32_000) is None
    await client.aclose()


# ------------------------------------------------------------------ #7 reasoning effort


async def test_reasoning_effort_is_sent_to_reasoning_families_only(provider_mock):
    provider_mock.cfg.reply = "好。"
    provider_mock.cfg.openai_models.append("gpt-5")
    client = OpenAICompatChat(ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base,
                                                 api_key=KEY), retry_delays=FAST)
    assert "".join([d async for d in client.stream(ask("gpt-5", 4096, effort="low"))]) == "好。"
    assert provider_mock.cfg.log[-1]["body"]["reasoning_effort"] == "low"
    assert "".join([d async for d in client.stream(ask("deepseek-chat", 4096, effort="low"))]) == "好。"
    assert "reasoning_effort" not in provider_mock.cfg.log[-1]["body"]
    assert takes_reasoning_effort("o4-mini") and takes_reasoning_effort("openai/gpt-5.2") and takes_reasoning_effort("gpt-6")
    assert not takes_reasoning_effort("gpt-5-chat-latest") and not takes_reasoning_effort("gpt-4o")
    await client.aclose()


async def test_a_rejected_reasoning_effort_is_dropped_and_remembered(provider_mock):
    provider_mock.cfg.reply = "好。"
    provider_mock.cfg.openai_models.append("gpt-5-chat-x")  # not a reasoning model on the mock
    client = OpenAICompatChat(ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base,
                                                 api_key=KEY), retry_delays=FAST,
                              model_info=lambda m: ModelInfo(id=m, caps=["chat"], effort=True))
    assert "".join([d async for d in client.stream(ask("gpt-5-chat-x", 4096, effort="low"))]) == "好。"
    bodies = [e["body"] for e in provider_mock.cfg.log if e["path"].endswith("/chat/completions")]
    assert "reasoning_effort" in bodies[0] and "reasoning_effort" not in bodies[1]
    await client.aclose()


# ------------------------------------------------------------------ #6 / #11 classification


@pytest.mark.parametrize("model,caps", [
    ("TeleAI/TeleSpeechASR", ["stt"]),
    ("paraformer-v2", ["stt"]),
    ("FunAudioLLM/SenseVoiceSmall", ["stt"]),
    ("whisper-1", ["stt", "stt_words"]),
    ("gpt-4o-mini-tts", ["tts"]),
    ("cosyvoice-v2", ["tts"]),
    ("speech-02-hd", ["tts"]),
    ("wan2.2-t2i-flash", ["image_gen"]),
    ("qwen-image", ["image_gen"]),
    ("qwen-image-edit", ["image_gen"]),
    ("image-01", ["image_gen"]),
    ("wan2.5-i2v-preview", []),
    ("Wan-AI/Wan2.2-T2V-A14B", []),
    ("cogvideox-3", []),
    ("doubao-seedance-1-0-pro-250528", []),
    ("MiniMax-Hailuo-02", []),
    ("sora-2", []),
    ("gpt-realtime", []),
    ("gpt-4o-realtime-preview", []),
    ("gpt-audio", []),
    ("gpt-4o-audio-preview", []),
    ("qwen3-livetranslate-flash-realtime", []),
    ("paraformer-realtime-v2", []),
    ("tao-8k", ["embedding"]),
    ("text-embedding-v4", ["embedding"]),
    ("BAAI/bge-reranker-v2-m3", []),
    ("deepseek-chat", ["chat"]),
    ("qwen-vl-max", ["chat", "vision"]),
    ("gpt-4o", ["chat", "vision"]),
    ("claude-opus-5-5", ["chat", "vision"]),
])
def test_vendor_names(model, caps):
    assert caps_from_name(model) == caps


def test_unknown_names_are_chat_by_name_only():
    info = classify({"id": "abab7-chat-preview"}, "openai")
    assert info is not None and info.caps == ["chat"] and info.evidence == "name"


def test_a_gateway_capabilities_dict_is_not_read_as_anthropic_metadata():
    """FIX4 #11: an OpenAI-kind gateway with its own ``capabilities`` dict keeps the name rules."""
    info = classify({"id": "qwen-vl-max", "capabilities": {"vision": True, "function_calling": True}}, "openai")
    assert info.caps == ["chat", "vision"] and info.evidence == "name"
    meta = classify({"id": "claude-x", "capabilities": {"image_input": {"supported": False}, "effort": {"supported": True}}},
                    "openai")
    assert meta.evidence == "metadata" and meta.caps == ["chat"] and meta.effort is True  # Anthropic schema on a gateway


# ------------------------------------------------------------------ #6 / #7 automatic choices


def cands(*ids: str) -> list[Candidate]:
    conn = ResolvedConnection(id="c", name="C", kind="openai", base_url="http://h", api_key="")
    return [Candidate(conn=conn, model=classify({"id": i}, "openai"), conn_index=0, model_index=n) for n, i in enumerate(ids)]


def test_auto_never_picks_by_list_order():
    assert best_chat(cands("doubao-seedance-1-0-pro", "MiniMax-Hailuo-02", "abab7-chat-preview")) is None
    best, why = best_chat(cands("doubao-seedance-1-0-pro", "deepseek-chat"))
    assert best.model.id == "deepseek-chat" and "偏好表" in why


def test_preference_rules_skip_pro_codex_search_realtime():
    for m in ("gpt-5-pro", "gpt-5-codex", "gpt-5-search-api", "gpt-4o-realtime-preview", "qwen3-max-realtime"):
        assert chat_rank(m)[1] is None, m
    assert chat_rank("gpt-6")[1] is not None and chat_rank("gpt-5.2")[1] is not None


def test_the_answerer_prefers_a_non_reasoning_model(tmp_path):
    hub = ProviderHub(tmp_path / "p.json", env={})
    v = hub.upsert(None, ConnectionIn(name="D", kind="openai", base_url="http://127.0.0.1:9/v1", api_key="k"))
    hub.data["detected"][v.id] = {"models": [{"id": m, "caps": ["chat"], "evidence": "name"}
                                             for m in ("deepseek-reasoner", "deepseek-chat")]}
    assert hub.resolve("lesson_writer").binding.model == "deepseek-reasoner"
    answerer = hub.resolve("answerer")
    assert answerer.binding.model == "deepseek-chat" and answerer.binding.effort == "low"
    hub.data["detected"][v.id] = {"models": [{"id": "deepseek-reasoner", "caps": ["chat"], "evidence": "name"}]}
    assert hub.resolve("answerer").binding.model == "deepseek-reasoner"  # nothing else: still answers
