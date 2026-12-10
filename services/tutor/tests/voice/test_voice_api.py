"""Voice settings routes (/api/settings/voices, /voice/preview, /voice/timing, /voice/transcribe)
against the provider protocol mock, with a hub stand-in that knows one connection."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import RoleBinding, TimingPreview, VoiceList
from tutor.providers import ResolvedConnection
from tutor.testing import KEY
from tutor.testing.provider_mock import wav_silence
from tutor.voice.api import build_voice_router
from tutor.voice.clips import SessionClips
from tutor.voice.stt import MAX_AUDIO_BYTES, make_stt

SAY = "二面角是一百二十度。"


class Hub:
    def __init__(self, conns: dict[str, ResolvedConnection], aligner=None):
        self.conns, self._aligner = conns, aligner

    def connection(self, cid):
        return self.conns.get(cid)

    def aligner(self):
        return self._aligner


def client(mock, aligner_model: str | None = None, key: str = KEY) -> TestClient:
    m = ResolvedConnection(id="m", name="mock", kind="openai", base_url=mock.openai_base, api_key=key)
    openai = ResolvedConnection(id="o", name="openai", kind="openai", base_url="https://api.openai.com/v1", api_key="k")
    ant = ResolvedConnection(id="a", name="a", kind="anthropic", base_url=mock.anthropic_base, api_key=KEY)
    aligner = make_stt(m, RoleBinding(connection="m", model=aligner_model)) if aligner_model else None
    app = FastAPI()
    app.include_router(build_voice_router(Hub({"m": m, "o": openai, "a": ant}, aligner), SessionClips()))  # type: ignore[arg-type]
    return TestClient(app)


def test_voice_lists(provider_mock):
    c = client(provider_mock)
    got = VoiceList.model_validate(c.get("/api/settings/voices", params={"connection": "o", "model": "tts-1"}).json())
    assert got.status == "ok" and got.scope == "static" and "alloy" in [v.id for v in got.voices]
    got = VoiceList.model_validate(c.get("/api/settings/voices", params={"connection": "m", "model": "tts-1"}).json())
    assert got.status == "unsupported" and got.voices == [] and got.message
    assert VoiceList.model_validate(c.get("/api/settings/voices", params={"connection": "a", "model": "x"}).json()).status == "unsupported"
    assert c.get("/api/settings/voices", params={"connection": "zz", "model": "x"}).status_code == 404


def test_preview_returns_audio_and_stores_nothing(provider_mock):
    c = client(provider_mock)
    r = c.post("/api/settings/voice/preview", json={"connection": "m", "model": "tts-1", "voice": "nova", "text": SAY})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.headers["cache-control"] == "no-store"
    assert r.content
    r = c.post("/api/settings/voice/preview", json={"connection": "a", "model": "claude-opus-5-5", "text": SAY})
    assert r.status_code == 400 and r.json()["code"] == "unsupported"
    assert c.post("/api/settings/voice/preview", json={"connection": "m", "model": "tts-1", "text": ""}).status_code == 422


def test_preview_auth_failure_never_shows_the_key(provider_mock):
    c = client(provider_mock, key="sk-very-secret")
    r = c.post("/api/settings/voice/preview", json={"connection": "m", "model": "tts-1", "text": SAY})
    assert r.status_code == 400 and r.json()["code"] == "auth" and "sk-very-secret" not in r.text


def test_timing_preview_interp_then_aligned(provider_mock):
    body = {"connection": "m", "model": "tts-1", "voice": "alloy", "text": SAY}
    got = TimingPreview.model_validate(client(provider_mock).post("/api/settings/voice/timing", json=body).json())
    assert got.timing == "interp" and got.words == [] and got.dur > 0 and got.message
    got = TimingPreview.model_validate(client(provider_mock, "whisper-1").post("/api/settings/voice/timing", json=body).json())
    assert got.timing == "aligned" and got.coverage >= 0.85 and got.words[0].text == "二"


def test_transcribe_upload(provider_mock):
    provider_mock.cfg.transcript = "为什么角BED是平面角"
    c = client(provider_mock)
    files = {"file": ("u.wav", wav_silence(1000), "audio/wav")}
    r = c.post("/api/settings/voice/transcribe", files=files, data={"connection": "m", "model": "whisper-1", "words": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "为什么角BED是平面角" and len(r.json()["words"]) == 9
    r = c.post("/api/settings/voice/transcribe", files=files, data={"connection": "m", "model": "gpt-4o-transcribe", "words": "true"})
    assert r.status_code == 400 and r.json()["code"] == "unsupported"
    big = {"file": ("u.wav", b"\0" * (MAX_AUDIO_BYTES + 1), "audio/wav")}
    assert c.post("/api/settings/voice/transcribe", files=big, data={"connection": "m", "model": "whisper-1"}).status_code == 413


def test_session_audio_route(provider_mock):
    clips = SessionClips()
    app = FastAPI()
    app.include_router(build_voice_router(Hub({}), clips))  # type: ignore[arg-type]
    url = clips.put("s1", "qa.live1.u1", b"ID3", "audio/mpeg")
    c = TestClient(app)
    assert c.get(url).content == b"ID3" and c.get("/api/sessions/s1/audio/nope.mp3").status_code == 404
