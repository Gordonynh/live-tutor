"""REST ``/api/settings/*`` over a real ProviderHub (TestClient) and the hub behaviour the routes rely
on: masking on the way in and out, read-only env connections, voided role choices, automatic
choices for vision / stt / align, background detection, trials."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import ConnectionIn, ModelOverride, ProviderSettings, RoleAssign, RoleBinding
from tutor.providers import ProviderHub
from tutor.providers.api import build_settings_router
from tutor.testing import KEY


@pytest.fixture
def env():
    return {}


@pytest.fixture
def hub(tmp_path, env):
    return ProviderHub(tmp_path / "settings" / "providers.json", env=env)


@pytest.fixture
def client(hub):
    app = FastAPI()
    app.include_router(build_settings_router(hub))
    with TestClient(app) as c:
        yield c


def form(mock, kind="openai", **kw):
    base = mock.openai_base if kind == "openai" else mock.anthropic_base
    return {"name": "O" if kind == "openai" else "A", "kind": kind, "base_url": base, "api_key": KEY, **kw}


# ------------------------------------------------------------------ REST


def test_rest_connection_lifecycle(client, provider_mock, tmp_path):
    r = client.post("/api/settings/connections", json=form(provider_mock, headers={"X-Org": "org-secret-1"}))
    assert r.status_code == 200
    view = r.json()
    cid = view["id"]
    assert cid.startswith("conn-") and view["key_set"] and view["headers"] == {"X-Org": "***"}
    assert "api_key" not in view and KEY not in r.text

    r = client.post(f"/api/settings/connections/{cid}/detect")
    assert r.status_code == 200 and r.json()["status"] == "ok" and len(r.json()["models"]) == 7

    got = client.get("/api/settings/providers")
    assert got.status_code == 200
    data = ProviderSettings.model_validate(got.json())
    assert KEY not in got.text and "org-secret-1" not in got.text
    assert [r.role for r in data.roles] == ["lesson_writer", "task", "answerer", "vision", "tts", "stt", "align"]
    assert {p.id for p in data.presets} >= {"anthropic", "openai", "deepseek", "dashscope"}
    conn = data.connections[0]
    assert conn.detected_at and {m.id for m in conn.models} >= {"deepseek-chat", "whisper-1"}

    # update with the masks: key and header kept; renamed
    body = form(provider_mock, name="改名", api_key="***", headers={"X-Org": "***"})
    r = client.put(f"/api/settings/connections/{cid}", json=body)
    assert r.status_code == 200 and r.json()["name"] == "改名" and r.json()["key_set"]
    stored = json.loads((tmp_path / "settings" / "providers.json").read_text())
    rec = stored["connections"][0]
    assert rec["api_key"] == KEY and rec["headers"] == {"X-Org": "org-secret-1"}

    assert client.put("/api/settings/connections/conn-missing", json=body).status_code == 404
    assert client.post("/api/settings/connections/conn-missing/detect").status_code == 404
    assert client.delete(f"/api/settings/connections/{cid}").status_code == 204
    assert client.delete(f"/api/settings/connections/{cid}").status_code == 404
    assert client.get("/api/settings/providers").json()["connections"] == []


def test_rest_validation_and_env_connections(provider_mock, tmp_path):
    env = {"LT_LLM_KIND": "openai", "LT_LLM_BASE_URL": provider_mock.openai_base, "LT_LLM_API_KEY": KEY}
    app = FastAPI()
    app.include_router(build_settings_router(ProviderHub(tmp_path / "p.json", env=env)))
    client = TestClient(app)
    assert client.post("/api/settings/connections", json={"name": "", "kind": "openai", "base_url": "x"}).status_code == 422
    assert client.post("/api/settings/connections", json={"name": "x", "kind": "gemini", "base_url": "x"}).status_code == 422
    assert client.put("/api/settings/connections/env-llm", json=form(provider_mock)).status_code == 409
    assert client.delete("/api/settings/connections/env-llm").status_code == 409
    r = client.post("/api/settings/connections/env-llm/detect")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    got = client.get("/api/settings/providers")
    assert KEY not in got.text
    conn = got.json()["connections"][0]
    assert conn["origin"] == "env" and conn["key_source"] == "env" and conn["models"]


def test_rest_probe_is_unsaved_and_fills_masks_from_the_edited_connection(client, provider_mock, hub, tmp_path):
    r = client.post("/api/settings/probe", json=form(provider_mock, "anthropic"))
    assert r.json()["status"] == "ok" and len(r.json()["models"]) == 3
    assert not (tmp_path / "settings" / "providers.json").exists()
    cid = client.post("/api/settings/connections", json=form(provider_mock, "anthropic")).json()["id"]
    masked = form(provider_mock, "anthropic", api_key="***")
    assert client.post("/api/settings/probe", json=masked).json()["status"] == "auth"  # nothing to fill from
    assert client.post(f"/api/settings/probe?connection={cid}", json=masked).json()["status"] == "ok"
    assert client.post("/api/settings/probe", json=form(provider_mock, base_url="ftp://x")).json()["status"] == "invalid_url"
    assert hub.view().connections[0].detected_at is None  # probe never stores


def test_rest_roles(client, provider_mock):
    cid = client.post("/api/settings/connections", json=form(provider_mock)).json()["id"]
    client.post(f"/api/settings/connections/{cid}/detect")
    ok = client.put("/api/settings/roles", json={"assign": [
        {"role": "tts", "binding": {"connection": cid, "model": "tts-1", "voice": "alloy", "speed": 1.2}},
        {"role": "answerer", "binding": {"connection": cid, "model": "deepseek-chat", "effort": "low"}}]})
    assert ok.status_code == 200
    roles = {r["role"]: r for r in ok.json()["roles"]}
    assert roles["tts"]["source"] == "settings" and roles["tts"]["binding"]["voice"] == "alloy"
    assert roles["align"]["source"] == "auto" and roles["align"]["binding"]["model"] == "whisper-1"
    assert {c["model"] for c in roles["align"]["candidates"]} == {"whisper-1"}
    bad = client.put("/api/settings/roles", json={"assign": [
        {"role": "tts", "binding": {"connection": cid, "model": "deepseek-chat"}}]})
    assert bad.status_code == 400 and "tts" in bad.json()["detail"]
    assert client.put("/api/settings/roles", json={"assign": [
        {"role": "tts", "binding": {"connection": cid, "model": "tts-1", "speed": 3}}]}).status_code == 400
    assert client.put("/api/settings/roles", json={"assign": [
        {"role": "stt", "binding": {"connection": "conn-gone", "model": "whisper-1"}}]}).status_code == 400
    cleared = client.put("/api/settings/roles", json={"assign": [{"role": "tts", "binding": None}]}).json()
    roles = {r["role"]: r for r in cleared["roles"]}
    assert roles["tts"]["source"] == "none" and roles["align"]["source"] == "none"


def test_rest_trial_chat_roles(client, provider_mock):
    provider_mock.cfg.reply = "好"
    cid = client.post("/api/settings/connections", json=form(provider_mock, "anthropic")).json()["id"]
    r = client.post(f"/api/settings/connections/{cid}/test", json={"role": "answerer", "model": "claude-opus-5-5"})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["sample"] == "好"
    body = provider_mock.cfg.log[-1]["body"]
    assert body["max_tokens"] == 256 and "system" not in body  # FIX4 #13: room for thinking
    r = client.post(f"/api/settings/connections/{cid}/test", json={"role": "vision", "model": "claude-opus-5-5"})
    assert r.json()["ok"] and provider_mock.cfg.log[-1]["body"]["messages"][0]["content"][0]["type"] == "image"
    r = client.post(f"/api/settings/connections/{cid}/test", json={"role": "answerer", "model": "claude-x"})
    assert r.json() | {"latency_ms": 0} == {"ok": False, "code": "not_found", "http_status": 404, "latency_ms": 0,
                                           "message": "连接上没有这个模型", "sample": None}
    r = client.post(f"/api/settings/connections/{cid}/test", json={"role": "tts", "model": "claude-opus-5-5"})
    assert r.json()["ok"] is False and r.json()["code"] == "unsupported"
    assert client.post("/api/settings/connections/conn-x/test", json={"role": "tts", "model": "m"}).status_code == 404


def test_rest_trial_voice_roles(client, provider_mock):
    cid = client.post("/api/settings/connections", json=form(provider_mock)).json()["id"]
    client.post(f"/api/settings/connections/{cid}/detect")
    tts = client.post(f"/api/settings/connections/{cid}/test", json={"role": "tts", "model": "tts-1", "voice": "alloy"})
    assert tts.json()["ok"], tts.json()
    stt = client.post(f"/api/settings/connections/{cid}/test", json={"role": "stt", "model": "gpt-4o-transcribe"})
    assert stt.json()["ok"] and stt.json()["sample"]
    al = client.post(f"/api/settings/connections/{cid}/test", json={"role": "align", "model": "whisper-1"})
    assert al.json()["ok"], al.json()
    no_words = client.post(f"/api/settings/connections/{cid}/test", json={"role": "align", "model": "gpt-4o-transcribe"})
    assert no_words.json()["ok"] is False


# ------------------------------------------------------------------ hub behaviour


async def test_deleted_connection_voids_the_role_choice_with_a_reason(hub, provider_mock, tmp_path):
    a = hub.upsert(None, ConnectionIn(**form(provider_mock, "anthropic")))
    o = hub.upsert(None, ConnectionIn(**form(provider_mock)))
    await hub.detect(a.id)
    await hub.detect(o.id)
    hub.assign([RoleAssign(role="lesson_writer", binding=RoleBinding(connection=o.id, model="deepseek-chat"))])
    assert hub.resolve("lesson_writer").binding.model == "deepseek-chat"
    hub.delete(o.id)
    fresh = ProviderHub(tmp_path / "settings" / "providers.json", env={})  # also: state survives a restart
    st = {r.role: r for r in fresh.view().roles}["lesson_writer"]
    assert st.source == "auto" and st.binding.model == "claude-opus-5-5" and "已不存在" in st.reason


async def test_auto_answerer_vision_stt_and_no_tts(hub, provider_mock):
    o = hub.upsert(None, ConnectionIn(**form(provider_mock)))
    await hub.detect(o.id)
    ans = hub.resolve("answerer")
    assert ans.binding.model == "deepseek-chat" and ans.binding.effort == "low" and ans.source == "auto"
    assert hub.resolve("vision").binding.model == "qwen-vl-max"  # the writer cannot read images
    assert hub.resolve("stt").binding.model == "whisper-1"
    assert hub.resolve("tts") is None and hub.resolve("align") is None
    a = hub.upsert(None, ConnectionIn(**form(provider_mock, "anthropic")))
    await hub.detect(a.id)
    assert hub.resolve("vision").binding.model == "claude-opus-5-5"  # the writer itself reads images
    # disabling a connection takes it out of the automatic choice
    hub.upsert(a.id, ConnectionIn(**form(provider_mock, "anthropic", api_key="***", enabled=False)))
    assert hub.resolve("lesson_writer").binding.model == "deepseek-chat"


async def test_env_role_with_voice_and_capability_check(tmp_path, provider_mock):
    env = {"OPENAI_API_KEY": KEY, "OPENAI_BASE_URL": provider_mock.openai_base,
           "LT_ROLE_TTS": "env-openai:gpt-4o-mini-tts:coral", "LT_ROLE_STT": "env-openai:deepseek-chat"}
    h = ProviderHub(tmp_path / "p.json", env=env)
    await h.detect("env-openai")
    tts = h.resolve("tts")
    assert tts.source == "env" and tts.binding.model == "gpt-4o-mini-tts" and tts.binding.voice == "coral"
    st = {r.role: r for r in h.view().roles}["stt"]
    assert st.source == "auto" and st.binding.model == "whisper-1" and "LT_ROLE_STT" in st.reason


async def test_first_resolve_detects_undetected_connections_in_the_background(hub, provider_mock):
    hub.upsert(None, ConnectionIn(**form(provider_mock, "anthropic")))
    assert hub.resolve("lesson_writer") is None  # nothing known yet; a detection starts
    for _ in range(100):
        await asyncio.sleep(0.02)
        if hub.resolve("lesson_writer") is not None:
            break
    assert hub.resolve("lesson_writer").binding.model == "claude-opus-5-5"
    n = len([r for r in provider_mock.cfg.log if r["path"].endswith("/v1/models")])
    hub.resolve("answerer")
    await asyncio.sleep(0.05)
    assert len([r for r in provider_mock.cfg.log if r["path"].endswith("/v1/models")]) == n  # only once
    await hub.aclose()


def test_no_connection_means_v03_behaviour(hub, tmp_path):
    assert all(hub.resolve(r) is None for r in ("lesson_writer", "answerer", "vision", "tts", "stt", "align"))
    assert hub.tts() is None and hub.stt() is None and hub.aligner() is None
    assert not (tmp_path / "settings").exists()  # nothing written by reading


def test_voice_ports_without_voice_adapters_fall_back(hub, provider_mock):
    o = hub.upsert(None, ConnectionIn(**form(provider_mock, models=[ModelOverride(id="tts-1", caps=["tts"]),
                                                                     ModelOverride(id="whisper-1")])))
    hub.assign([RoleAssign(role="tts", binding=RoleBinding(connection=o.id, model="tts-1", voice="alloy")),
                RoleAssign(role="stt", binding=RoleBinding(connection=o.id, model="whisper-1"))])
    assert hub.tts() is not None and hub.stt() is hub.stt()  # cached per binding


def test_rest_view_carries_the_stored_overrides_so_hidden_models_survive_an_edit(client, provider_mock):
    body = form(provider_mock, models=[{"id": "whisper-1", "hidden": True}, {"id": "my-chat", "caps": ["chat"]}])
    cid = client.post("/api/settings/connections", json=body).json()["id"]
    client.post(f"/api/settings/connections/{cid}/detect")
    view = next(c for c in client.get("/api/settings/providers").json()["connections"] if c["id"] == cid)
    assert {"id": "whisper-1", "caps": None, "hidden": True} in view["overrides"]
    assert "whisper-1" not in [m["id"] for m in view["models"]]
    # the page sends overrides back verbatim on an edit: the model stays hidden
    again = dict(body, name="renamed", models=view["overrides"])
    view2 = client.put(f"/api/settings/connections/{cid}", json=again).json()
    assert "whisper-1" not in [m["id"] for m in view2["models"]] and view2["name"] == "renamed"


def test_rest_trial_empty_reply_is_reported(client, provider_mock):
    """FIX4 #13: a reasoning model that spent the trial budget thinking is not reported as fine."""
    provider_mock.cfg.reply = ""
    cid = client.post("/api/settings/connections", json=form(provider_mock, "anthropic")).json()["id"]
    r = client.post(f"/api/settings/connections/{cid}/test", json={"role": "answerer", "model": "claude-opus-5-5"}).json()
    assert r["ok"] and r["sample"] is None and "没有写出回答" in r["message"]
