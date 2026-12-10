"""Acceptance tests of the providers builder (docs/handoff/V04-DESIGN.md §4.1). Read-only for
the builder: if a test contradicts docs/V04-ARCH.md, report it, do not edit it."""

from __future__ import annotations

import json
import stat

import pytest

from contracts import ConnectionIn, ModelOverride, RoleAssign, RoleBinding
from tutor.providers import ChatMsg, ChatRequest, ProviderError, ProviderHub
from tutor.testing import KEY


@pytest.fixture
def hub(tmp_path):
    h = ProviderHub(tmp_path / "settings" / "providers.json", env={})
    yield h


def add_anthropic(hub, mock, **kw):
    return hub.upsert(None, ConnectionIn(name="A", kind="anthropic", base_url=mock.anthropic_base, api_key=KEY, **kw))


def add_openai(hub, mock, **kw):
    return hub.upsert(None, ConnectionIn(name="O", kind="openai", base_url=mock.openai_base, api_key=KEY, **kw))


def ask(model: str, text: str = "问") -> ChatRequest:
    return ChatRequest(model=model, system="你是老师", messages=(ChatMsg(role="user", text=text),), max_tokens=1024)


# ------------------------------------------------------------------ store and secrets


def test_keys_are_stored_600_and_never_shown(hub, provider_mock, tmp_path):
    view = add_anthropic(hub, provider_mock, headers={"X-Org": "secret-org"})
    assert view.key_set and view.key_source == "settings"
    assert view.headers == {"X-Org": "***"}
    path = tmp_path / "settings" / "providers.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert KEY in path.read_text()
    dumped = hub.view().model_dump_json()
    assert KEY not in dumped and "secret-org" not in dumped


def test_masked_key_on_update_keeps_the_stored_one(hub, provider_mock):
    view = add_anthropic(hub, provider_mock)
    hub.upsert(view.id, ConnectionIn(name="A2", kind="anthropic", base_url=provider_mock.anthropic_base, api_key="***"))
    assert hub.connection(view.id).api_key == KEY
    hub.upsert(view.id, ConnectionIn(name="A2", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=""))
    assert hub.connection(view.id).api_key == ""


def test_env_connection_is_read_only_and_keyless_in_view(tmp_path, provider_mock):
    env = {"LT_LLM_KIND": "openai", "LT_LLM_BASE_URL": provider_mock.openai_base, "LT_LLM_API_KEY": KEY}
    h = ProviderHub(tmp_path / "p.json", env=env)
    conns = {c.id: c for c in h.view().connections}
    assert conns["env-llm"].origin == "env" and conns["env-llm"].key_source == "env"
    assert KEY not in h.view().model_dump_json()


# ------------------------------------------------------------------ discovery


async def test_detect_anthropic_follows_pages_and_reads_capabilities(hub, provider_mock):
    conn = add_anthropic(hub, provider_mock)
    res = await hub.detect(conn.id)
    assert res.status == "ok"
    by_id = {m.id: m for m in res.models}
    assert set(by_id) == {"claude-opus-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"}  # 2 pages
    opus = by_id["claude-opus-5-5"]
    assert {"chat", "vision"} <= set(opus.caps) and opus.evidence == "metadata" and opus.effort is True
    sent = [r for r in provider_mock.cfg.log if r["path"].endswith("/v1/models")]
    assert all(r["auth_ok"] and r["headers"].get("anthropic-version") for r in sent)


async def test_detect_openai_classifies_by_name(hub, provider_mock):
    conn = add_openai(hub, provider_mock)
    res = await hub.detect(conn.id)
    caps = {m.id: set(m.caps) for m in res.models}
    assert caps["deepseek-chat"] == {"chat"}
    assert {"chat", "vision"} <= caps["qwen-vl-max"]
    assert caps["tts-1"] == {"tts"} and caps["gpt-4o-mini-tts"] == {"tts"}
    assert caps["whisper-1"] == {"stt", "stt_words"}
    assert caps["gpt-4o-transcribe"] == {"stt"}  # json only: no word timestamps
    assert caps["text-embedding-3-small"] == {"embedding"}


@pytest.mark.parametrize("status,code", [(404, "unsupported"), (401, "auth"), (429, "rate_limited"), (500, "server")])
async def test_detect_failures_are_normalised(hub, provider_mock, status, code):
    conn = add_openai(hub, provider_mock)
    provider_mock.cfg.models_status = status if status != 401 else None
    if status == 401:
        hub.upsert(conn.id, ConnectionIn(name="O", kind="openai", base_url=provider_mock.openai_base, api_key="wrong"))
    res = await hub.detect(conn.id)
    assert res.status == code and res.models == []
    assert res.message and "wrong" not in res.message


async def test_unreachable_and_invalid_url(hub):
    c1 = hub.upsert(None, ConnectionIn(name="x", kind="openai", base_url="http://127.0.0.1:9/v1", api_key="k"))
    assert (await hub.detect(c1.id)).status == "unreachable"
    c2 = hub.upsert(None, ConnectionIn(name="y", kind="openai", base_url="not a url", api_key="k"))
    assert (await hub.detect(c2.id)).status == "invalid_url"


async def test_manual_models_when_listing_is_unsupported(hub, provider_mock):
    provider_mock.cfg.models_status = 404
    conn = add_openai(hub, provider_mock, models=[ModelOverride(id="deepseek-chat", caps=["chat"])])
    await hub.detect(conn.id)
    view = next(c for c in hub.view().connections if c.id == conn.id)
    assert [(m.id, m.source, m.evidence) for m in view.models] == [("deepseek-chat", "manual", "user")]


# ------------------------------------------------------------------ roles


async def test_role_precedence_settings_env_auto(tmp_path, provider_mock):
    env = {"LT_ROLE_ANSWERER": "env-llm:deepseek-chat", "LT_LLM_KIND": "openai",
           "LT_LLM_BASE_URL": provider_mock.openai_base, "LT_LLM_API_KEY": KEY}
    h = ProviderHub(tmp_path / "p.json", env=env)
    a = add_anthropic(h, provider_mock)
    await h.detect(a.id)
    await h.detect("env-llm")
    lw = h.resolve("lesson_writer")
    assert lw.source == "auto" and lw.binding.model == "claude-opus-5-5"
    ans = h.resolve("answerer")
    assert ans.source == "env" and ans.binding.model == "deepseek-chat"
    h.assign([RoleAssign(role="answerer", binding=RoleBinding(connection=a.id, model="claude-haiku-5-5"))])
    ans = h.resolve("answerer")
    assert ans.source == "settings" and ans.binding.model == "claude-haiku-5-5"
    h.assign([RoleAssign(role="answerer", binding=None)])
    assert h.resolve("answerer").source == "env"
    assert h.resolve("tts") is None  # auto never picks a paid speech model (docs/V04-ARCH.md §2.4)
    roles = {r.role: r for r in h.view().roles}
    assert roles["lesson_writer"].source == "auto" and roles["lesson_writer"].reason


async def test_binding_to_a_model_without_the_capability_is_rejected(hub, provider_mock):
    conn = add_openai(hub, provider_mock)
    await hub.detect(conn.id)
    with pytest.raises(ValueError):
        hub.assign([RoleAssign(role="align", binding=RoleBinding(connection=conn.id, model="gpt-4o-transcribe"))])


# ------------------------------------------------------------------ chat clients


async def test_anthropic_chat_and_stream(hub, provider_mock):
    conn = add_anthropic(hub, provider_mock)
    client = hub.chat_client(hub.connection(conn.id))
    provider_mock.cfg.reply = "因为它们都垂直于棱。"
    res = await client.chat(ask("claude-opus-5-5"))
    assert res.text == "因为它们都垂直于棱。" and res.finish == "stop"
    body = provider_mock.cfg.log[-1]["body"]
    assert body["system"] and "temperature" not in body
    parts = [d async for d in client.stream(ask("claude-opus-5-5"))]
    assert len(parts) > 1 and "".join(parts) == "因为它们都垂直于棱。"


async def test_openai_chat_and_stream(hub, provider_mock):
    conn = add_openai(hub, provider_mock)
    client = hub.chat_client(hub.connection(conn.id))
    provider_mock.cfg.reply = "所以是一百二十度。"
    assert (await client.chat(ask("deepseek-chat"))).text == "所以是一百二十度。"
    assert "".join([d async for d in client.stream(ask("deepseek-chat"))]) == "所以是一百二十度。"
    assert provider_mock.cfg.log[-1]["body"]["messages"][0] == {"role": "system", "content": "你是老师"}


@pytest.mark.parametrize("kind", ["anthropic", "openai"])
async def test_transient_errors_are_retried_and_auth_is_not(hub, provider_mock, kind):
    conn = add_anthropic(hub, provider_mock) if kind == "anthropic" else add_openai(hub, provider_mock)
    model = "claude-opus-5-5" if kind == "anthropic" else "deepseek-chat"
    client = hub.chat_client(hub.connection(conn.id))
    path = "/v1/messages" if kind == "anthropic" else "/chat/completions"
    provider_mock.cfg.fail = {path: [429, 503]}
    assert (await client.chat(ask(model))).text == "好。"
    hub.upsert(conn.id, ConnectionIn(name="x", kind=kind, base_url=getattr(provider_mock, f"{kind}_base"), api_key="bad"))
    client = hub.chat_client(hub.connection(conn.id))
    with pytest.raises(ProviderError) as e:
        await client.chat(ask(model))
    assert e.value.code == "auth" and "bad" not in str(e.value)


async def test_stream_error_event_and_refusal(hub, provider_mock):
    conn = add_anthropic(hub, provider_mock)
    client = hub.chat_client(hub.connection(conn.id))
    provider_mock.cfg.reply = "一二三四五六七八九十"
    provider_mock.cfg.stream_error_after = 1
    with pytest.raises(ProviderError) as e:
        _ = [d async for d in client.stream(ask("claude-opus-5-5"))]
    assert e.value.code in ("server", "rate_limited")
    provider_mock.reset()
    provider_mock.cfg.refuse = True
    with pytest.raises(ProviderError) as e:
        await client.chat(ask("claude-opus-5-5"))
    assert e.value.code == "refused"


def test_settings_file_is_plain_json_with_a_version(hub, provider_mock, tmp_path):
    add_openai(hub, provider_mock)
    data = json.loads((tmp_path / "settings" / "providers.json").read_text())
    assert data["version"] == 1 and isinstance(data["connections"], list)
