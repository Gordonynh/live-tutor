"""Server speech recognition on the session socket: utter + binary frame → asr.final (V04-ARCH §5.3)."""

from __future__ import annotations

import logging
import tempfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from contracts import RoleBinding
from contracts.ports import SttResult
from contracts.session import DownMsg
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.provider_mock import wav_silence
from tutor.voice import EchoBrain, create_router
from tutor.voice.stt import MAX_AUDIO_BYTES, make_stt

DOWN = TypeAdapter(DownMsg)
QUESTION = "为什么角BED是平面角"


def greet(asr: str = "server") -> dict:
    return {"t": "greet", "lesson_id": "p01", "caps": {"aec": True, "route": "local", "asr": asr, "vad": "rms"}}


class FakeStt:
    name = "fake:whisper-1"

    def __init__(self, reply: str | Exception = QUESTION):
        self.reply = reply
        self.calls: list[tuple[int, str, str | None, bool]] = []

    async def transcribe(self, audio, mime, *, language="zh", words=False):
        self.calls.append((len(audio), mime, language, words))
        if isinstance(self.reply, Exception):
            raise self.reply
        return SttResult(text=self.reply)


def connect(lesson, stt_factory):
    app = FastAPI()
    app.include_router(create_router(lambda lid: EchoBrain(lesson), stt=stt_factory))
    return TestClient(app).websocket_connect("/ws/session")


def recv(ws):
    return DOWN.validate_python(ws.receive_json())


def utter(ws, audio: bytes, uid: str = "u1", ms: int = 1200, declared: int | None = None) -> None:
    ws.send_json({"t": "utter", "id": uid, "mime": "audio/wav", "rate": 16000, "ms": ms,
                  "bytes": len(audio) if declared is None else declared})
    ws.send_bytes(audio)


def test_ready_names_the_recogniser(lesson):
    stt = FakeStt()
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet())
        ready = recv(ws)
        assert ready.stt == "fake:whisper-1" and ready.asr == "fake:whisper-1"
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet("speech"))
        ready = recv(ws)
        assert ready.stt == "fake:whisper-1" and ready.asr == "web-speech"
    with connect(lesson, lambda: None) as ws:
        ws.send_json(greet())
        ready = recv(ws)
        assert ready.stt is None and "stt" not in ready.model_dump(exclude_none=True)


def test_utter_then_audio_gives_asr_final_then_the_page_asks(lesson):
    stt = FakeStt()
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet())
        recv(ws)
        audio = wav_silence(1200)
        utter(ws, audio, uid="q7")
        final = recv(ws)
        assert (final.t, final.id, final.text) == ("asr.final", "q7", QUESTION)
        assert stt.calls == [(len(audio), "audio/wav", "zh", False)]
        ws.send_json({"t": "ask", "text": final.text, "via": "speech"})
        ruling = recv(ws)
        assert ruling.t == "ruling" and ruling.verdict == "commit" and ruling.text == QUESTION


def test_binary_frame_without_utter_is_refused(lesson):
    with connect(lesson, lambda: FakeStt()) as ws:
        ws.send_json(greet())
        recv(ws)
        ws.send_bytes(wav_silence(300))
        err = recv(ws)
        assert (err.t, err.code) == ("error", "bad_message")
        ws.send_json({"t": "pos", "stanza": "b1", "utt": "b1.u1", "ms": 10, "state": "playing"})
        utter(ws, wav_silence(300))  # the socket is still usable
        assert recv(ws).t == "asr.final"


def test_too_long_wrong_size_and_unavailable(lesson):
    stt = FakeStt()
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet())
        recv(ws)
        utter(ws, wav_silence(300), ms=60_000)
        assert recv(ws).code == "audio_too_long"
        utter(ws, b"\0" * 100, declared=MAX_AUDIO_BYTES + 1)
        assert recv(ws).code == "audio_too_long"
        utter(ws, wav_silence(300), declared=999)
        assert recv(ws).code == "bad_message"
        assert stt.calls == []
    with connect(lesson, lambda: None) as ws:
        ws.send_json(greet())
        recv(ws)
        utter(ws, wav_silence(300))
        assert recv(ws).code == "asr_unavailable"


def test_recogniser_failure_is_asr_failed_without_secrets(lesson):
    stt = FakeStt(ProviderError("auth", "密钥无效或已过期", status=401, detail="HTTP 401"))
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet())
        recv(ws)
        utter(ws, wav_silence(300))
        err = recv(ws)
        assert (err.code, err.message) == ("asr_failed", "密钥无效或已过期")


def test_real_adapter_against_the_mock_keeps_no_audio_and_logs_no_text(lesson, provider_mock, tmp_path,
                                                                       monkeypatch, caplog):
    """End to end on the session socket with the OpenAI-compatible adapter and the protocol mock:
    nothing lands in the temp directory, and neither the transcript nor the question is logged."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    provider_mock.cfg.transcript = QUESTION
    conn = ResolvedConnection(id="m", name="mock", kind="openai", base_url=provider_mock.openai_base, api_key=KEY)
    stt = make_stt(conn, RoleBinding(connection="m", model="gpt-4o-transcribe"))
    caplog.set_level(logging.DEBUG, logger="tutor")
    with connect(lesson, lambda: stt) as ws:
        ws.send_json(greet())
        assert recv(ws).stt == "m:gpt-4o-transcribe"
        utter(ws, wav_silence(1500))
        final = recv(ws)
        assert final.text == QUESTION
        ws.send_json({"t": "ask", "text": final.text, "via": "speech"})
        assert recv(ws).verdict == "commit"
    sent = provider_mock.cfg.log[-1]
    assert sent["path"].endswith("/audio/transcriptions") and sent["body"]["language"] == "zh"
    assert list(tmp_path.iterdir()) == []
    assert QUESTION not in caplog.text and KEY not in caplog.text
