"""v0.7 server streaming recognition (docs/V05-ARCH.md §6.7, §9.3 WP7-F; docs/handoff/V07-contracts.md).

Three layers, all without keys or network:

* the recognisers against their wire-format mocks: ``OpenAIRealtimeStt`` ↔ ``provider_mock`` (WS /openai/v1/realtime),
  ``DashScopeStt.open`` ↔ ``testing/mock_dashscope.py``;
* the session's stream handling with a scripted ``StreamSttPort`` (exact control of partials and failures);
* the whole chain (session + real recogniser + mock), for acceptance 6 / 7 and the privacy check.

The audio is ``fixtures/audio/ask-tingting.wav`` (generated locally with macOS say, see its labels.json) or
synthetic tones; the mocks do not listen to it, they replay scripted transcripts by bytes received.
"""

from __future__ import annotations

import array
import asyncio
import json
import logging
import math
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Lesson, RoleBinding
from contracts.ports import SttResult, StreamSttPort, SttStream
from contracts.session import UTTER_MAX_BYTES
from tutor.live.brain import QaBrain
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.mock_dashscope import DashScopeMock, DashScopeMockConfig, Step
from tutor.tts.vendor_dashscope import DashScopeStt
from tutor.voice import create_router
from tutor.voice import session as session_mod
from tutor.voice.session import Session
from tutor.voice.stream_stt import (
    LinearResampler, OpenAIRealtimeStt, SherpaOnnxStt, realtime_url, stream_for,
)
from tutor.voice.stt import OpenAICompatStt, make_stt

ROOT = Path(__file__).resolve().parents[4]
QUESTION = "为什么角BED是平面角"  # p01 qa q1
FRAME = 1024


# ---------------------------------------------------------------- audio


def clip_pcm() -> bytes:
    path = ROOT / "fixtures/audio/ask-tingting.wav"
    if not path.is_file():  # generated locally with macOS say, not committed (fixtures/audio/README.md)
        pytest.skip("fixtures/audio/ask-tingting.wav missing: scripts/py python fixtures/audio/make_fixtures.py")
    with wave.open(str(path), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        return w.readframes(w.getnframes())


def tone(ms: int, hz: float = 220.0, amp: int = 8000) -> bytes:
    n = 16 * ms
    return array.array("h", (round(amp * math.sin(2 * math.pi * hz * i / 16000)) for i in range(n))).tobytes()


def frames(pcm: bytes, size: int = FRAME) -> list[bytes]:
    return [pcm[i:i + size] for i in range(0, len(pcm) - len(pcm) % size, size)]


# ---------------------------------------------------------------- recogniser layer: resampler, URL


def test_resampler_16k_to_24k_is_continuous_across_frames():
    pcm = tone(1024)  # 32 whole frames
    whole = LinearResampler(16000, 24000).push(pcm)
    r = LinearResampler(16000, 24000)
    pieces = b"".join(r.push(f) for f in frames(pcm))
    assert pieces == whole
    assert abs(len(whole) // 2 - 24576) <= 2
    same = LinearResampler(16000, 16000)
    assert same.push(pcm[:1024]) == pcm[:1024]
    # a 220 Hz tone stays a 220 Hz tone: zero crossings per second ≈ 440
    a = array.array("h")
    a.frombytes(whole)
    crossings = sum(1 for i in range(1, len(a)) if (a[i - 1] < 0) != (a[i] < 0))
    assert 440 <= crossings <= 460  # 1.024 s


def test_realtime_url():
    assert realtime_url("https://api.openai.com/v1") == "wss://api.openai.com/v1/realtime?intent=transcription"
    assert realtime_url("http://127.0.0.1:9/openai/v1/") == "ws://127.0.0.1:9/openai/v1/realtime?intent=transcription"
    assert realtime_url("wss://x.example/v1/realtime?intent=transcription&a=1").startswith("wss://x.example/v1/realtime?")
    with pytest.raises(ProviderError):
        realtime_url("")


def openai_conn(srv, key: str = KEY) -> ResolvedConnection:
    return ResolvedConnection(id="mock", name="mock", kind="openai", base_url=srv.openai_base, api_key=key)


def test_stream_for_and_ports():
    conn = ResolvedConnection(id="c", name="c", kind="openai", base_url="https://api.example/v1", api_key="x")
    rt = stream_for(OpenAICompatStt(conn, "gpt-4o-transcribe"))
    assert isinstance(rt, OpenAIRealtimeStt) and isinstance(rt, StreamSttPort)
    assert rt.name == "c:gpt-4o-transcribe+realtime"
    ds = DashScopeStt(ResolvedConnection(id="d", name="d", kind="openai", base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                                         api_key="x", preset="dashscope"), "paraformer-realtime-v2")
    assert stream_for(ds) is ds and isinstance(ds, StreamSttPort)
    assert stream_for(None) is None and stream_for(object()) is None
    assert isinstance(SherpaOnnxStt(), StreamSttPort)


async def test_sherpa_stub_refuses_with_provider_error(tmp_path):
    with pytest.raises(ProviderError) as e:
        await SherpaOnnxStt(tmp_path / "none").open()
    assert e.value.code in ("unsupported", "not_configured")


# ---------------------------------------------------------------- OpenAI-compatible realtime ↔ provider_mock


async def run_stream(stream: SttStream, pcm: bytes, pace: float = 0.0) -> tuple[list[str], SttResult]:
    seen: list[str] = []

    async def read() -> None:
        async for t in stream.partials():
            seen.append(t)

    reader = asyncio.create_task(read())
    for f in frames(pcm):
        await stream.feed(f)
        if pace:
            await asyncio.sleep(pace)
    res = await stream.close()
    await asyncio.wait_for(reader, 2)
    return seen, res


async def test_realtime_server_vad_partials_then_final(provider_mock):
    cfg = provider_mock.cfg
    cfg.transcript = QUESTION
    cfg.rt_segments = [(800, "为什么角BED"), (1600, "是平面")]
    port = OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe")
    stream = await port.open(16000, "zh", hotwords=["平面角", "二面角"])
    seen, res = await run_stream(stream, tone(2400))
    assert res.text == QUESTION and res.dur == 2400
    assert seen[0].startswith("为什") and "为什么角BED" in seen and seen[-1] == QUESTION
    row = next(e for e in cfg.log if e["path"] == "/openai/v1/realtime")
    assert row["auth_ok"] and row["query"] == {"intent": "transcription"}
    sess = row["body"]["session"]
    assert sess["type"] == "transcription"
    audio_in = sess["audio"]["input"]
    assert audio_in["format"] == {"type": "audio/pcm", "rate": 24000}
    assert audio_in["transcription"]["model"] == "gpt-4o-transcribe"
    assert audio_in["transcription"]["language"] == "zh"
    assert audio_in["transcription"]["prompt"] == "术语：平面角、二面角"
    assert audio_in["turn_detection"]["type"] == "server_vad"
    sent = sum(e.get("bytes", 0) for e in cfg.rt_log if e["type"] == "input_audio_buffer.append")
    assert abs(sent - 2400 * 48) <= 8  # 24 kHz PCM16 on the provider wire (1.5 × the 16 kHz uplink)
    kinds = [e["type"] for e in cfg.rt_log if e["dir"] == "out"]
    assert kinds[:2] == ["session.created", "session.updated"]
    assert kinds.count("input_audio_buffer.speech_stopped") == 2 and kinds.count(
        "conversation.item.input_audio_transcription.completed") == 3


async def test_realtime_manual_commit_and_empty_commit(provider_mock):
    cfg = provider_mock.cfg
    cfg.transcript = QUESTION
    port = OpenAIRealtimeStt(openai_conn(provider_mock), "whisper-1", turn_detection=None)
    seen, res = await run_stream(await port.open(), tone(640))
    assert res.text == QUESTION and seen[-1] == QUESTION
    # server VAD already committed everything: the final commit answers commit_empty, which is not a failure
    cfg.rt_log.clear()
    cfg.rt_segments = [(620, QUESTION)]  # reached by the last frame only
    port = OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe")
    seen, res = await run_stream(await port.open(), tone(640))
    assert res.text == QUESTION
    assert any(e["type"] == "error" for e in cfg.rt_log if e["dir"] == "out")


async def test_realtime_16k_server_gets_no_resampling(provider_mock):
    provider_mock.cfg.rt_rates = (16000, 24000)
    provider_mock.cfg.transcript = "好"
    port = OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe", input_rate=16000, turn_detection=None)
    _, res = await run_stream(await port.open(), tone(320))
    assert res.text == "好"
    assert sum(e.get("bytes", 0) for e in provider_mock.cfg.rt_log) == 320 * 32


@pytest.mark.parametrize("setup, code", [
    (lambda c: setattr(c, "rt_status", 503), "server"),
    (lambda c: setattr(c, "rt_rates", (8000,)), "bad_request"),
])
async def test_realtime_open_failures(provider_mock, setup, code):
    setup(provider_mock.cfg)
    with pytest.raises(ProviderError) as e:
        await OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe").open()
    assert e.value.code == code


async def test_realtime_bad_key_and_unknown_model(provider_mock):
    with pytest.raises(ProviderError) as e:
        await OpenAIRealtimeStt(openai_conn(provider_mock, "nope"), "gpt-4o-transcribe").open()
    assert e.value.code == "auth" and e.value.status == 401
    with pytest.raises(ProviderError) as e:
        await OpenAIRealtimeStt(openai_conn(provider_mock), "deepseek-chat").open()
    assert e.value.code == "not_found"


@pytest.mark.parametrize("attr, value", [("rt_error_after", 9600), ("rt_drop_after", 9600), ("rt_fail_item", True)])
async def test_realtime_error_event_drop_or_failed_item_raise(provider_mock, attr, value):
    provider_mock.cfg.transcript = QUESTION
    setattr(provider_mock.cfg, attr, value)
    stream = await OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe", turn_detection=None).open()
    with pytest.raises(ProviderError):
        await run_stream(stream, tone(1000), pace=0.002)
    await stream.abort()
    await stream.abort()  # idempotent


async def test_realtime_abort_ends_partials(provider_mock):
    stream = await OpenAIRealtimeStt(openai_conn(provider_mock), "gpt-4o-transcribe").open()
    await stream.feed(tone(64))
    await stream.abort()
    got = [t async for t in stream.partials()]
    assert got == []


# ---------------------------------------------------------------- DashScope realtime ↔ mock_dashscope


@pytest.fixture(scope="module")
def ds_server():
    srv = DashScopeMock().start()
    yield srv
    srv.stop()


@pytest.fixture
def ds(ds_server):
    ds_server.reset()
    return ds_server


def ds_stt(srv, key: str = KEY, model: str = "paraformer-realtime-v2") -> DashScopeStt:
    conn = ResolvedConnection(id="ds", name="ds", kind="openai", base_url=srv.base_url, api_key=key, preset="dashscope")
    return DashScopeStt(conn, model)


async def test_dashscope_stream_replays_partials_by_bytes(ds):
    ds.cfg.script = [Step(6400, "为什么"), Step(12800, "为什么角BED"), Step(25600, QUESTION, True)]
    stream = await ds_stt(ds).open(16000, "zh", hotwords=["平面角"])
    seen, res = await run_stream(stream, tone(1024), pace=0.001)
    assert seen == ["为什么", "为什么角BED", QUESTION] and res.text == QUESTION and res.dur == 1024
    run = next(e for e in ds.cfg.log if e.get("action") == "run-task")
    assert run["parameters"] == {"format": "pcm", "sample_rate": 16000, "language_hints": ["zh"]}
    assert run["model"] == "paraformer-realtime-v2" and run["streaming"] == "duplex"
    audio = [e["bytes"] for e in ds.cfg.log if e.get("action") == "audio"]
    assert sum(audio) == 32768 and all(b >= 3200 for b in audio[:-1])  # gathered to 100 ms
    assert [e.get("event") or e.get("action") for e in ds.cfg.log][-2:] == ["finish-task", "task-finished"]


async def test_dashscope_stream_two_sentences_and_unsettled_tail(ds):
    ds.cfg.script = [Step(3200, "第一句", True), Step(9600, "第二")]
    seen, res = await run_stream(await ds_stt(ds).open(), tone(500))
    assert seen == ["第一句", "第一句第二"] and res.text == "第一句第二"


@pytest.mark.parametrize("attr, value", [("fail_after", 6400), ("drop_after", 6400)])
async def test_dashscope_stream_error_frame_or_drop_raises(ds, attr, value):
    ds.cfg.script = [Step(3200, "为什么")]
    setattr(ds.cfg, attr, value)
    stream = await ds_stt(ds).open()
    with pytest.raises(ProviderError):
        await run_stream(stream, tone(1000), pace=0.003)
    await stream.abort()


async def test_dashscope_stream_open_failures(ds):
    with pytest.raises(ProviderError) as e:
        await ds_stt(ds, key="bad").open()
    assert e.value.code == "auth"
    ds.cfg.fail_run = "Throttling"
    with pytest.raises(ProviderError) as e:
        await ds_stt(ds).open()
    assert e.value.code == "rate_limited"
    ds.cfg.fail_run = None
    with pytest.raises(ProviderError) as e:
        await ds_stt(ds, model="paraformer-realtime-v9").open()
    assert e.value.code == "not_found"


async def test_dashscope_whole_clip_path_unchanged(ds):
    """v0.4/v0.6 ``transcribe`` (WAV) still works against the same mock."""
    from tutor.tts.wav import pcm_to_wav

    ds.cfg.script = [Step(3200, QUESTION, True)]
    res = await ds_stt(ds).transcribe(pcm_to_wav(tone(500), 16000), "audio/wav")
    assert res.text == QUESTION
    run = next(e for e in ds.cfg.log if e.get("action") == "run-task")
    assert run["parameters"]["format"] == "wav"


# ---------------------------------------------------------------- session harness


class FakeWS:
    """Drives ``Session.run`` directly: frames in through a queue, messages out into a list (with arrival time)."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.out: list[dict[str, Any]] = []
        self.at: list[float] = []

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send_text(self, text: str) -> None:
        self.out.append(json.loads(text))
        self.at.append(time.monotonic())

    def send(self, obj: dict[str, Any]) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(obj, ensure_ascii=False)})

    def binary(self, data: bytes) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "bytes": data})

    def disconnect(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})

    async def wait(self, pred, timeout: float = 4.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            for m in self.out:
                if pred(m):
                    return m
            if time.monotonic() > deadline:
                raise AssertionError(f"no such message; got {[m['t'] for m in self.out]}")
            await asyncio.sleep(0.005)

    def of(self, t: str) -> list[dict[str, Any]]:
        return [m for m in self.out if m["t"] == t]

    async def settle(self, s: float = 0.05) -> None:
        n = -1
        while n != len(self.out) or not self.inbox.empty():
            n = len(self.out)
            await asyncio.sleep(s)


def greet(asr: str = "stream", lesson: str = "p01") -> dict[str, Any]:
    return {"t": "greet", "lesson_id": lesson, "caps": {"aec": True, "route": "local", "asr": asr, "vad": "rms"}}


@pytest.fixture(scope="module")
def p01() -> Lesson:
    return Lesson.model_validate_json((ROOT / "fixtures/golden/p01.lesson.json").read_text("utf-8"))


class CountingBrain(QaBrain):
    def __init__(self, lesson: Lesson) -> None:
        super().__init__(lesson)
        self.matched: list[str] = []

    def match(self, text: str, ctx: object = None) -> str:
        self.matched.append(text)  # only the session's calls: ``answer`` below matches without counting
        return super().match(text, ctx)

    async def answer(self, text: str, ctx: object = None):
        qa_id = QaBrain.match(self, text, ctx)
        for qa in self.lesson.qas:
            if qa.id == qa_id:
                for utt in qa.utts:
                    yield utt


class FakeWhole:
    name = "fake:whisper-1"

    def __init__(self, reply: str | Exception = QUESTION) -> None:
        self.reply = reply
        self.calls: list[tuple[int, str, int]] = []

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh", words: bool = False,
                         hotwords=()) -> SttResult:
        with wave.open(__import__("io").BytesIO(audio), "rb") as w:
            self.calls.append((len(audio), mime, w.getnframes()))
        if isinstance(self.reply, Exception):
            raise self.reply
        return SttResult(text=self.reply)


class FakeStream:
    def __init__(self, port: "FakePort") -> None:
        self.port = port
        self.fed = bytearray()
        self.sent = 0
        self.q: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = self.aborted = False

    async def feed(self, pcm: bytes) -> None:
        if self.port.feed_error_at is not None and len(self.fed) + len(pcm) > self.port.feed_error_at:
            raise ProviderError("server", "语音服务暂时不可用")
        self.fed += pcm
        script = self.port.script
        while self.sent < len(script) and script[self.sent][0] <= len(self.fed):
            self.q.put_nowait(script[self.sent][1])
            self.sent += 1

    async def partials(self):
        while True:
            item = await self.q.get()
            if item is None:
                return
            yield item

    async def close(self) -> SttResult:
        self.closed = True
        self.q.put_nowait(None)
        if self.port.close_error:
            raise ProviderError("timeout", "语音服务响应超时")
        return SttResult(text=self.port.final, dur=len(self.fed) // 32)

    async def abort(self) -> None:
        self.aborted = True
        self.q.put_nowait(None)


class FakePort:
    name = "fake-stream"

    def __init__(self, script=(), final: str = QUESTION, open_error: ProviderError | None = None,
                 feed_error_at: int | None = None, close_error: bool = False) -> None:
        self.script = list(script)
        self.final = final
        self.open_error = open_error
        self.feed_error_at = feed_error_at
        self.close_error = close_error
        self.opened: list[dict[str, Any]] = []
        self.streams: list[FakeStream] = []

    async def open(self, rate: int = 16000, language: str | None = "zh", *, hotwords=None) -> FakeStream:
        self.opened.append({"rate": rate, "language": language, "hotwords": hotwords})
        if self.open_error is not None:
            raise self.open_error
        s = FakeStream(self)
        self.streams.append(s)
        return s


SCRIPT = [(2048, "为什么"), (6144, "为什么角BED"), (10240, QUESTION)]


async def start(lesson: Lesson, port: Any = None, whole: Any = None, asr: str = "stream",
                brain: Any = None) -> tuple[FakeWS, Session, asyncio.Task, Any]:
    ws = FakeWS()
    brain = brain or CountingBrain(lesson)
    s = Session(ws, lambda lid: brain, stt=(lambda: whole) if whole is not None else None,
                stream_stt=(lambda: port) if port is not None else (lambda: None))
    task = asyncio.create_task(s.run())
    ws.send(greet(asr))
    await ws.wait(lambda m: m["t"] == "ready")
    return ws, s, task, brain


async def stop(ws: FakeWS, task: asyncio.Task) -> None:
    ws.disconnect()
    await asyncio.wait_for(task, 3)


async def speak(ws: FakeWS, uid: str, pcm: bytes, pace: float = 0.0, pre_ms: int = 864, close: str | None = "end"):
    ws.send({"t": "utter.open", "id": uid, "rate": 16000, "pre_ms": pre_ms})
    for f in frames(pcm):
        ws.binary(f)
        if pace:
            await asyncio.sleep(pace)
    if close:
        ws.send({"t": "utter.close", "id": uid, "reason": close})


# ---------------------------------------------------------------- session: handshake


async def test_ready_stream_only_for_stream_pages(p01):
    port = FakePort()
    ws, _, task, _ = await start(p01, port, FakeWhole(), asr="server")
    ready = ws.of("ready")[0]
    assert "stream" not in ready and ready["asr"] == "fake:whisper-1"  # v0.6 bytes for older pages
    await stop(ws, task)
    ws, _, task, _ = await start(p01, port, FakeWhole())
    ready = ws.of("ready")[0]
    assert ready["stream"] == {"asr": True, "tts": False} and ready["asr"] == "fake:whisper-1"
    assert ready["stt"] == "fake:whisper-1"
    await stop(ws, task)
    ws, _, task, _ = await start(p01, None, FakeWhole())
    assert ws.of("ready")[0]["stream"] == {"asr": False, "tts": False}
    await stop(ws, task)


async def test_default_stream_port_is_derived_from_the_whole_engine(p01, provider_mock):
    whole = make_stt(openai_conn(provider_mock), RoleBinding(connection="mock", model="gpt-4o-transcribe"))
    ws = FakeWS()
    s = Session(ws, lambda lid: QaBrain(p01), stt=lambda: whole)
    task = asyncio.create_task(s.run())
    ws.send(greet())
    ready = await ws.wait(lambda m: m["t"] == "ready")
    assert ready["stream"]["asr"] is True and isinstance(s._stream_port, OpenAIRealtimeStt)
    await stop(ws, task)


async def test_caps_update_is_silent_and_needs_greet(p01):
    ws = FakeWS()
    s = Session(ws, lambda lid: QaBrain(p01), stream_stt=lambda: FakePort())
    task = asyncio.create_task(s.run())
    caps = {"aec": True, "route": "local", "asr": "stream", "vad": "silero"}
    ws.send({"t": "caps.update", "caps": caps})
    err = await ws.wait(lambda m: m["t"] == "error")
    assert err["code"] == "no_greet"
    ws.send(greet())
    await ws.wait(lambda m: m["t"] == "ready")
    n = len(ws.out)
    ws.send({"t": "caps.update", "caps": caps})
    await ws.settle()
    assert len(ws.out) == n and s._caps.vad == "silero"
    await stop(ws, task)


# ---------------------------------------------------------------- session: a streamed question


async def test_partials_are_throttled_then_final_then_early_match_commits(p01):
    port = FakePort(SCRIPT)
    whole = FakeWhole()
    ws, s, task, brain = await start(p01, port, whole)
    await speak(ws, "u12", tone(800), pace=0.01)
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    assert final == {"t": "asr.final", "id": "u12", "text": QUESTION}
    parts = [(m, t) for m, t in zip(ws.out, ws.at) if m["t"] == "asr.partial"]
    assert [m["text"] for m, _ in parts][-1] == QUESTION and all(m["id"] == "u12" for m, _ in parts)
    gaps = [b - a for (_, a), (_, b) in zip(parts, parts[1:])]
    assert all(g >= 0.145 for g in gaps), gaps
    assert ws.out.index(final) > ws.out.index(parts[-1][0])  # no partial after the final
    assert port.opened == [{"rate": 16000, "language": "zh", "hotwords": ["四棱锥", "棱锥", "二面角", "平面角", "垂线", "垂足",
                                                                          "余弦定理", "法向量", "向量"]}]
    assert bytes(port.streams[0].fed) == tone(800)[: 25 * FRAME] and port.streams[0].closed
    assert whole.calls == []  # the stream answered: no whole-utterance call
    assert brain.matched == [QUESTION]  # matched early, once, on the stable partial
    ws.send({"t": "ask", "text": QUESTION, "via": "speech"})
    ruling = await ws.wait(lambda m: m["t"] == "ruling")
    assert ruling["verdict"] == "commit" and ruling["qa"] == "q1"
    assert brain.matched == [QUESTION]  # the ask did not match again
    assert s.stream_stats["early"] == 1 and s.stream_stats["early_used"] == 1
    await stop(ws, task)


async def test_early_match_not_used_when_the_ask_differs_or_is_typed(p01):
    port = FakePort(SCRIPT)
    ws, s, task, brain = await start(p01, port, FakeWhole())
    await speak(ws, "u1", tone(800), pace=0.01)
    await ws.wait(lambda m: m["t"] == "asr.final")
    ws.send({"t": "typed", "text": QUESTION})
    await ws.wait(lambda m: m["t"] == "ruling")
    assert brain.matched == [QUESTION, QUESTION] and s.stream_stats["early_used"] == 0
    await ws.wait(lambda m: m["t"] == "turn.end")
    port.final = "为什么角BED是平面角呢"  # the final differs from the stable partial: the early match is dropped
    await speak(ws, "u2", tone(800), pace=0.01)
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "u2")
    assert s._early is None
    await stop(ws, task)


async def test_abort_sends_nothing_and_drops_the_audio(p01):
    port = FakePort(SCRIPT)
    ws, s, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "u13", tone(320), close="abort")
    await ws.settle()
    assert not ws.of("asr.final") and not ws.of("error")
    # the abort came before the run's task got to open the recogniser, or it aborted the open one
    assert (not port.streams or port.streams[0].aborted) and not s._runs_live and s._open_run is None
    await stop(ws, task)


async def test_cap_at_20_s_finishes_once_and_ignores_the_rest(p01):
    port = FakePort([], final="很长的一句")
    ws, s, task, _ = await start(p01, port, FakeWhole())
    pcm = bytes(FRAME) * 630
    await speak(ws, "u14", pcm, close="max")
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    await ws.settle()
    assert final["id"] == "u14" and len(ws.of("asr.final")) == 1 and not ws.of("error")
    assert len(port.streams[0].fed) == UTTER_MAX_BYTES == 625 * FRAME
    # the page's last frames went to the sink; a new stream works as usual
    await speak(ws, "u15", tone(64))
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "u15")
    assert not ws.of("error")
    await stop(ws, task)


@pytest.mark.parametrize("bad", [b"\x00" * 1023, b"\x00" * 4098, b""])
async def test_bad_frame_aborts_the_stream_with_its_id(p01, bad):
    port = FakePort(SCRIPT)
    ws, _, task, _ = await start(p01, port, FakeWhole())
    ws.send({"t": "utter.open", "id": "u3", "rate": 16000, "pre_ms": 0})
    ws.binary(tone(32))
    ws.binary(bad)
    ws.binary(tone(32))  # dropped silently
    ws.send({"t": "utter.close", "id": "u3", "reason": "end"})
    err = await ws.wait(lambda m: m["t"] == "error")
    await ws.settle()
    assert err["code"] == "bad_message" and err["id"] == "u3" and f"{len(bad)} bytes" in err["message"]
    assert len(ws.of("error")) == 1 and not ws.of("asr.final") and (not port.streams or port.streams[0].aborted)
    await stop(ws, task)


async def test_frames_up_to_4096_bytes_are_accepted(p01):
    port = FakePort([], final="好")
    ws, _, task, _ = await start(p01, port, FakeWhole())
    ws.send({"t": "utter.open", "id": "u4", "rate": 16000, "pre_ms": 0})
    for n in (2, 4096, 1000):
        ws.binary(b"\x01\x00" * (n // 2))
    ws.send({"t": "utter.close", "id": "u4", "reason": "end"})
    await ws.wait(lambda m: m["t"] == "asr.final")
    assert len(port.streams[0].fed) == 5098 and not ws.of("error")
    await stop(ws, task)


async def test_stream_refused_when_not_streaming(p01):
    ws, _, task, _ = await start(p01, None, FakeWhole())
    await speak(ws, "u5", tone(320))
    err = await ws.wait(lambda m: m["t"] == "error")
    await ws.settle()
    assert err == {"t": "error", "code": "asr_unavailable", "message": "没接语音识别，先打字提问", "id": "u5"}
    assert len(ws.of("error")) == 1  # its frames and close are dropped silently
    await stop(ws, task)


async def test_malformed_open_is_bad_message_with_id_and_its_frames_are_dropped(p01):
    ws, _, task, _ = await start(p01, FakePort(), FakeWhole())
    ws.send({"t": "utter.open", "id": "u6", "rate": 8000, "pre_ms": 0})
    for f in frames(tone(320)):
        ws.binary(f)
    await ws.settle()
    errs = ws.of("error")
    assert len(errs) == 1 and errs[0]["code"] == "bad_message" and errs[0]["id"] == "u6"
    await stop(ws, task)


async def test_new_open_replaces_an_open_stream(p01):
    port = FakePort(SCRIPT)
    ws, _, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "a", tone(128), close=None)
    await speak(ws, "b", tone(128))
    await ws.wait(lambda m: m["t"] == "asr.final")
    await ws.settle()
    assert [m["id"] for m in ws.of("asr.final")] == ["b"] and port.streams[0].aborted
    assert not any(m.get("id") == "a" for m in ws.of("asr.partial"))
    await stop(ws, task)


async def test_whole_utterance_path_still_works_and_replaces_a_stream(p01):
    from tutor.tts.wav import pcm_to_wav

    port, whole = FakePort(SCRIPT), FakeWhole()
    ws, _, task, _ = await start(p01, port, whole)
    await speak(ws, "s1", tone(128), close=None)
    wav = pcm_to_wav(tone(500), 16000)
    ws.send({"t": "utter", "id": "w1", "mime": "audio/wav", "rate": 16000, "ms": 500, "bytes": len(wav)})
    ws.binary(wav)
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    assert final["id"] == "w1" and final["text"] == QUESTION and (not port.streams or port.streams[0].aborted)
    assert len(whole.calls) == 1
    await stop(ws, task)


async def test_disconnect_aborts_the_open_stream(p01):
    port = FakePort(SCRIPT)
    ws, s, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "u7", tone(320), close=None)
    await ws.settle()
    run = s._open_run
    await stop(ws, task)
    assert port.streams[0].aborted and run is not None and len(run.pcm) == 0 and not s._runs_live


async def test_idle_stream_is_closed_as_end(p01, monkeypatch):
    monkeypatch.setattr(session_mod, "STREAM_IDLE_S", 0.2)
    port = FakePort([], final="好的")
    ws, _, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "u8", tone(128), close=None)
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    assert final["id"] == "u8" and final["text"] == "好的"
    ws.binary(tone(32))  # late frame of u8: dropped silently
    ws.send({"t": "utter.close", "id": "u8", "reason": "end"})  # ignored
    await ws.settle()
    assert not ws.of("error") and len(ws.of("asr.final")) == 1
    await stop(ws, task)


# ---------------------------------------------------------------- session: fallback to whole-utterance recognition


async def test_open_failure_falls_back_and_a_permanent_refusal_is_not_retried(p01):
    port = FakePort(open_error=ProviderError("not_found", "连接上没有这个模型或这个语音接口"))
    whole = FakeWhole()
    ws, s, task, _ = await start(p01, port, whole)
    pcm = tone(800)
    await speak(ws, "u9", pcm)
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    assert final["text"] == QUESTION
    assert whole.calls == [(44 + 25 * FRAME, "audio/wav", 25 * 512)]  # the session's own copy, as WAV
    assert [n["code"] for n in ws.of("notice")] == ["stt_degraded"]
    await speak(ws, "u10", pcm)
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "u10")
    assert len(port.opened) == 1 and len(whole.calls) == 2 and len(ws.of("notice")) == 1
    await stop(ws, task)


async def test_transient_open_failure_is_retried_next_time(p01):
    port = FakePort(open_error=ProviderError("timeout", "语音服务响应超时"))
    ws, _, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "u1", tone(128))
    await ws.wait(lambda m: m["t"] == "asr.final")
    port.open_error = None
    await speak(ws, "u2", tone(128))
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "u2")
    assert len(port.opened) == 2
    await stop(ws, task)


class HangingPort(FakePort):
    """An endpoint that accepts the socket and never says the session is ready."""

    async def open(self, rate: int = 16000, language: str | None = "zh", *, hotwords=None) -> FakeStream:
        self.opened.append({"rate": rate, "language": language, "hotwords": hotwords})
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_stalled_open_falls_back_at_close_and_two_stalls_stop_streaming(p01, monkeypatch):
    # review FIX7 item 8: a /realtime that never answers must not cost every utterance STREAM_OPEN_S
    monkeypatch.setattr(session_mod, "STREAM_STALL_S", 0.0)
    port, whole = HangingPort(), FakeWhole()
    ws, s, task, _ = await start(p01, port, whole)
    for n, uid in enumerate(["h1", "h2", "h3"]):
        t0 = time.monotonic()
        await speak(ws, uid, tone(320))
        final = await ws.wait(lambda m, uid=uid: m["t"] == "asr.final" and m["id"] == uid)
        took = time.monotonic() - t0
        assert final["text"] == QUESTION and took < 1.0, (uid, took)  # not the 8 s open timeout
        assert len(port.opened) == min(n + 1, session_mod.STREAM_STALL_MAX)
    assert s._stream_down and len(whole.calls) == 3 and [x["code"] for x in ws.of("notice")] == ["stt_degraded"]
    await stop(ws, task)


async def test_passing_open_failures_in_a_row_stop_streaming_a_success_resets_the_count(p01):
    port = FakePort(open_error=ProviderError("unreachable", "连不上语音服务"))
    ws, s, task, _ = await start(p01, port, FakeWhole())
    await speak(ws, "a1", tone(128))
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "a1")
    port.open_error = None  # recovered: the count starts again
    await speak(ws, "a2", tone(128))
    await ws.wait(lambda m: m["t"] == "asr.final" and m["id"] == "a2")
    assert s._stream_stalls == 0 and not s._stream_down
    port.open_error = ProviderError("server", "语音服务暂时不可用")
    for uid in ("a3", "a4", "a5"):
        await speak(ws, uid, tone(128))
        await ws.wait(lambda m, uid=uid: m["t"] == "asr.final" and m["id"] == uid)
    assert s._stream_down and len(port.opened) == 4  # a5 went straight to the whole-utterance path
    await stop(ws, task)


@pytest.mark.parametrize("kw", [{"feed_error_at": 4096}, {"close_error": True}])
async def test_feed_or_close_failure_falls_back_with_all_the_audio(p01, kw):
    port = FakePort(SCRIPT, **kw)
    whole = FakeWhole("从头到尾")
    ws, _, task, _ = await start(p01, port, whole)
    await speak(ws, "u11", tone(800))
    final = await ws.wait(lambda m: m["t"] == "asr.final")
    assert final["text"] == "从头到尾" and whole.calls[0][2] == 25 * 512
    assert ws.of("notice")[0]["code"] == "stt_degraded"
    await stop(ws, task)


async def test_fallback_failure_is_asr_failed_with_id(p01):
    port = FakePort(close_error=True)
    ws, _, task, _ = await start(p01, port, FakeWhole(ProviderError("server", "语音服务暂时不可用")))
    await speak(ws, "u12", tone(320))
    err = await ws.wait(lambda m: m["t"] == "error")
    assert err["code"] == "asr_failed" and err["id"] == "u12" and not ws.of("asr.final")
    await stop(ws, task)
    port = FakePort(close_error=True)
    ws, _, task, _ = await start(p01, port, None)  # no whole-utterance engine at all
    await speak(ws, "u13", tone(320))
    err = await ws.wait(lambda m: m["t"] == "error")
    assert err["code"] == "asr_failed" and err["id"] == "u13"
    await stop(ws, task)


# ---------------------------------------------------------------- acceptance 6 / 7 with the wire-format mocks


class Capture:
    """Every log record of every logger, formatted with its args, plus any bytes argument."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.binary = 0

    def __enter__(self) -> "Capture":
        self.h = logging.Handler(logging.DEBUG)
        self.h.emit = self._emit  # type: ignore[method-assign]
        root = logging.getLogger()
        self.level = root.level
        root.setLevel(logging.DEBUG)
        root.addHandler(self.h)
        return self

    def _emit(self, record: logging.LogRecord) -> None:
        args = record.args if isinstance(record.args, tuple) else (record.args,)
        self.binary += sum(1 for a in args if isinstance(a, (bytes, bytearray, memoryview)))
        self.lines.append(record.getMessage())

    def __exit__(self, *exc: Any) -> None:
        logging.getLogger().removeHandler(self.h)
        logging.getLogger().setLevel(self.level)


@pytest.fixture
def private_tmp(tmp_path, monkeypatch):
    d = tmp_path / "tmp"
    d.mkdir()
    monkeypatch.setenv("TMPDIR", str(d))
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


def assert_private(cap: Capture, tmp: Path, texts: list[str]) -> None:
    assert list(tmp.rglob("*")) == [], "nothing may be written to the temp dir"
    joined = "\n".join(cap.lines)
    for t in texts:
        assert t not in joined, f"transcript text {t!r} reached a log"
    assert cap.binary == 0
    assert not any("RIFF" in line or "\\x00\\x00" in line for line in cap.lines)


async def test_acceptance6_openai_realtime_partials_early_match_and_privacy(p01, provider_mock, private_tmp):
    cfg = provider_mock.cfg
    cfg.transcript = QUESTION
    cfg.rt_segments = [(1800, "为什么角BED"), (4200, "是平面角")]
    conn = openai_conn(provider_mock)
    whole = OpenAICompatStt(conn, "gpt-4o-transcribe")
    pcm = clip_pcm()
    with Capture() as cap:
        ws, s, task, brain = await start(p01, OpenAIRealtimeStt(conn, "gpt-4o-transcribe"), whole)
        await speak(ws, "u1", pcm, pace=0.008)
        t_close = time.monotonic()
        final = await ws.wait(lambda m: m["t"] == "asr.final")
        took = time.monotonic() - t_close
        texts = [m["text"] for m in ws.of("asr.partial")]
        assert final["text"] == QUESTION and texts and texts[-1] == QUESTION and "为什么角BED" in texts
        before = list(brain.matched)
        ws.send({"t": "ask", "text": final["text"], "via": "speech"})
        ruling = await ws.wait(lambda m: m["t"] == "ruling")
        assert ruling["qa"] == "q1" and s.stream_stats["early_used"] == 1
        assert before[-1] == QUESTION and brain.matched == before  # early on stable partials; the ask did not match
        await stop(ws, task)
    assert not any(e["path"].endswith("/audio/transcriptions") for e in cfg.log)  # no fallback
    assert took < 1.0, took
    assert_private(cap, private_tmp, [QUESTION, "为什么角BED", "是平面角"])


@pytest.mark.parametrize("attr, value", [("rt_error_after", 48_000), ("rt_drop_after", 48_000),
                                         ("rt_status", 404), ("rt_fail_item", True)])
async def test_acceptance6_openai_realtime_failure_falls_back_to_whole(p01, provider_mock, private_tmp, attr, value):
    cfg = provider_mock.cfg
    cfg.transcript = QUESTION
    setattr(cfg, attr, value)
    conn = openai_conn(provider_mock)
    with Capture() as cap:
        ws, s, task, _ = await start(p01, OpenAIRealtimeStt(conn, "gpt-4o-transcribe", turn_detection=None),
                                     OpenAICompatStt(conn, "gpt-4o-transcribe"))
        await speak(ws, "u1", clip_pcm(), pace=0.002)
        final = await ws.wait(lambda m: m["t"] == "asr.final", timeout=8)
        assert final["text"] == QUESTION and ws.of("notice")[0]["code"] == "stt_degraded"
        assert s.stream_stats["fallbacks"] == 1
        await stop(ws, task)
    calls = [e for e in cfg.log if e["path"].endswith("/audio/transcriptions")]
    assert len(calls) == 1 and calls[0]["body"]["model"] == "gpt-4o-transcribe"
    assert_private(cap, private_tmp, [QUESTION])


async def test_acceptance6_dashscope_partials_and_early_match(p01, ds, private_tmp):
    n = len(clip_pcm())
    ds.cfg.script = [Step(n // 4, "为什么"), Step(n // 2, "为什么角BED"), Step(n * 2 // 3, QUESTION, True)]
    stt = ds_stt(ds)
    with Capture() as cap:
        ws, s, task, brain = await start(p01, stt, stt)
        await speak(ws, "u1", clip_pcm(), pace=0.004)
        final = await ws.wait(lambda m: m["t"] == "asr.final")
        texts = [m["text"] for m in ws.of("asr.partial")]
        assert final["text"] == QUESTION and texts[-1] == QUESTION and texts[0] == "为什么"
        ws.send({"t": "ask", "text": QUESTION, "via": "speech"})
        ruling = await ws.wait(lambda m: m["t"] == "ruling")
        assert ruling["qa"] == "q1" and s.stream_stats["early_used"] == 1
        await stop(ws, task)
    assert sum(e["bytes"] for e in ds.cfg.log if e.get("action") == "audio") == n - n % FRAME
    assert_private(cap, private_tmp, [QUESTION, "为什么角BED"])


@pytest.mark.parametrize("attr, value", [("fail_after", 32_000), ("drop_after", 32_000), ("status", 503)])
async def test_acceptance6_dashscope_failure_falls_back_to_whole(p01, ds, private_tmp, attr, value):
    ds.cfg.script = [Step(3200, "为什么"), Step(10**9, "不会到")]
    setattr(ds.cfg, attr, value)
    stt = ds_stt(ds)
    whole = FakeWhole()

    class Port:  # the streaming side is the real DashScope client; the whole-utterance side is scripted
        name = stt.name
        open = staticmethod(stt.open)

    with Capture() as cap:
        ws, _, task, _ = await start(p01, Port(), whole)
        await speak(ws, "u1", clip_pcm(), pace=0.002)
        final = await ws.wait(lambda m: m["t"] == "asr.final", timeout=8)
        assert final["text"] == QUESTION and ws.of("notice")[0]["code"] == "stt_degraded"
        await stop(ws, task)
    n = len(clip_pcm())
    assert whole.calls == [(44 + n - n % FRAME, "audio/wav", (n - n % FRAME) // 2)]
    assert_private(cap, private_tmp, [QUESTION, "为什么"])


def test_acceptance7_router_regression_whole_utterance_and_stream(p01, provider_mock):
    """Through ``create_router`` (the app's wiring): the whole-utterance path is unchanged for a ``server`` page, and a
    ``stream`` page streams with the realtime twin of the same settings engine."""
    from tutor.tts.wav import pcm_to_wav

    provider_mock.cfg.transcript = QUESTION
    whole = make_stt(openai_conn(provider_mock), RoleBinding(connection="mock", model="gpt-4o-transcribe"))
    app = FastAPI()
    app.include_router(create_router(lambda lid: QaBrain(p01), stt=lambda: whole))
    client = TestClient(app)
    with client.websocket_connect("/ws/session") as ws:
        ws.send_json(greet("server"))
        ready = ws.receive_json()
        assert "stream" not in ready
        wav = pcm_to_wav(clip_pcm(), 16000)
        ws.send_json({"t": "utter", "id": "w1", "mime": "audio/wav", "rate": 16000, "ms": 5609, "bytes": len(wav)})
        ws.send_bytes(wav)
        assert ws.receive_json() == {"t": "asr.final", "text": QUESTION, "id": "w1"}
    with client.websocket_connect("/ws/session") as ws:
        ws.send_json(greet("stream"))
        assert ws.receive_json()["stream"] == {"asr": True, "tts": False}
        ws.send_json({"t": "utter.open", "id": "s1", "rate": 16000, "pre_ms": 864})
        for f in frames(clip_pcm()):
            ws.send_bytes(f)
        ws.send_json({"t": "utter.close", "id": "s1", "reason": "end"})
        while True:
            m = ws.receive_json()
            if m["t"] == "asr.final":
                break
            assert m["t"] == "asr.partial"
        assert m == {"t": "asr.final", "text": QUESTION, "id": "s1"}
    assert any(e["path"] == "/openai/v1/realtime" for e in provider_mock.cfg.log)


# ---------------------------------------------------------------- the mock's test hook for browser tests


def test_mock_rt_hook_scripts_the_realtime_mock_and_resets() -> None:
    """``POST /_mock/rt`` (used by apps/web/e2e/v07-stream.spec.ts) sets the realtime fields; ``{}`` resets them."""
    from tutor.testing.provider_mock import MockConfig, make_app

    cfg = MockConfig()
    client = TestClient(make_app(cfg))
    r = client.post("/_mock/rt", json={"segments": [[900, "老师，"]], "transcript": "老师，好", "error_after": 24000,
                                       "drop_after": None, "fail_item": True, "status": None, "delay_s": 0.1})
    assert r.status_code == 200
    assert cfg.rt_segments == [(900, "老师，")] and cfg.transcript == "老师，好"
    assert cfg.rt_error_after == 24000 and cfg.rt_fail_item and cfg.rt_delay_s == 0.1
    cfg.rt_log.append({"dir": "in", "type": "input_audio_buffer.append", "bytes": 4})
    assert client.get("/_mock/rt").json() == [{"dir": "in", "type": "input_audio_buffer.append", "bytes": 4}]
    assert client.post("/_mock/rt", json={"bogus": 1}).status_code == 400
    assert client.post("/_mock/rt", json={}).status_code == 200
    assert cfg.rt_segments == [] and cfg.transcript is None and cfg.rt_error_after is None and not cfg.rt_fail_item
    assert cfg.rt_log == []
