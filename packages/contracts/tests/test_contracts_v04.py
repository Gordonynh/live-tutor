"""v0.4 contracts (docs/V04-ARCH.md §6, §5.3): settings payloads, the utter / asr.final session
messages, prep progress. Runs from the day of the design."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c

SCHEMA = Path(__file__).resolve().parents[1] / "schema"


def test_views_carry_no_secret_fields():
    for model in (c.ConnectionView, c.ProviderSettings, c.RoleState, c.DetectResult, c.TrialResult):
        names = set(model.model_fields)
        assert not names & {"api_key", "key", "token", "secret", "password"}, model


def test_connection_in_round_trip_and_mask_semantics():
    body = c.ConnectionIn(name="DeepSeek", kind="openai", base_url="https://api.deepseek.com", api_key="***",
                          models=[c.ModelOverride(id="deepseek-chat", caps=["chat"])])
    again = c.ConnectionIn.model_validate_json(body.model_dump_json())
    assert again == body
    with pytest.raises(ValidationError):
        c.ConnectionIn(name="x", kind="gemini", base_url="u")  # only two wire protocols
    with pytest.raises(ValidationError):
        c.ConnectionIn(name="x", kind="openai", base_url="u", apikey="typo")  # extra keys are errors


def test_provider_settings_validates_against_its_schema():
    view = c.ProviderSettings(
        connections=[c.ConnectionView(id="conn-1", origin="settings", name="A", kind="anthropic",
                                      base_url="https://gw.example.cn", key_set=True, key_source="settings",
                                      headers={"X-Org": "***"},
                                      models=[c.ModelInfo(id="claude-opus-5-5", caps=["chat", "vision"],
                                                          evidence="metadata", effort=True)])],
        roles=[c.RoleState(role="lesson_writer", binding=c.RoleBinding(connection="conn-1", model="claude-opus-5-5"),
                           source="auto", reason="Anthropic 首选")],
        presets=[c.Preset(id="deepseek", label="DeepSeek", kind="openai", base_url="https://api.deepseek.com")],
    )
    schema = json.loads((SCHEMA / "provider-settings.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(json.loads(view.model_dump_json()), schema)


def test_utter_and_asr_final_messages():
    up = TypeAdapter(c.UpMsg).validate_json(
        '{"t":"utter","id":"u1","mime":"audio/wav","rate":16000,"ms":2300,"bytes":73644}')
    assert isinstance(up, c.Utter)
    down = TypeAdapter(c.DownMsg).validate_json('{"t":"asr.final","text":"为什么是平面角","id":"u1"}')
    assert down.id == "u1"
    assert TypeAdapter(c.DownMsg).validate_json('{"t":"asr.final","text":""}').id is None  # v0.3 shape still valid
    caps = c.ClientCaps(aec=True, route="local", asr="server", vad="rms")
    assert caps.asr == "server"
    ready = c.Ready(t="ready", session="s", asr="web-speech", tts="none", model="replay")
    assert ready.stt is None


def test_lesson_state_progress_is_optional():
    s = c.LessonState(id="x", status="script", progress=c.PrepProgress(step="repair", attempt=2, max_attempts=3))
    assert c.LessonState.model_validate_json(s.model_dump_json()) == s
    assert c.LessonState(id="x", status="ocr").progress is None


def test_tts_result_timing_defaults_to_engine():
    r = c.TtsResult(audio=b"", dur=10, words=[])
    assert r.timing == "engine"
    assert c.SttResult(text="好").words == []


def test_every_new_root_schema_is_generated():
    for stem in ("provider-settings", "connection-in", "detect-result", "roles-update", "trial-request",
                 "trial-result", "voice-list", "voice-preview-request", "timing-preview"):
        assert (SCHEMA / f"{stem}.schema.json").is_file(), stem
