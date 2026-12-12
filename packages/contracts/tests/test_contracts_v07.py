"""v0.7 contracts (docs/V05-ARCH.md §6.7, §7, §9.3; handoff docs/handoff/V07-contracts.md): streaming speech
recognition. Up ``caps.update``, ``utter.open`` / ``utter.close`` around raw PCM16LE frames; down ``asr.partial``,
``ready.stream``, ``error.id``; ``ClientCaps.asr = "stream"``; the ``StreamSttPort`` / ``SttStream`` ports. New
fields are left out of the JSON when absent, so every v0.6 message keeps its bytes."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen
from contracts import session as s

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
HANDOFF = ROOT / "docs" / "handoff" / "V07-contracts.md"

UP = TypeAdapter(c.UpMsg)
DOWN = TypeAdapter(c.DownMsg)

CAPS = {"aec": True, "route": "local", "asr": "stream", "vad": "silero"}


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def ts_union(name: str) -> list[str]:
    ts = TS.read_text(encoding="utf-8")
    body = ts.split(f"export type {name} = ", 1)[1].split(";", 1)[0]
    return [part.strip() for part in body.split("|")]


def ts_interface(name: str) -> str:
    ts = TS.read_text(encoding="utf-8")
    return ts.split(f"export interface {name} {{", 1)[1].split("\n}", 1)[0]


# ------------------------------------------------------------------ v0.6 bytes unchanged


@pytest.mark.parametrize("raw", [
    {"t": "ready", "session": "s1", "asr": "web-speech", "tts": "none", "model": "replay"},
    {"t": "ready", "session": "s1", "asr": "openai:whisper-1", "tts": "none", "model": "replay",
     "stt": "openai:whisper-1", "tier": "general"},
    {"t": "error", "code": "asr_failed", "message": "语音识别失败，请再说一次或打字"},
    {"t": "asr.final", "id": "u1", "text": "为什么"},
    {"t": "asr.final", "text": ""},
])
def test_old_down_messages_keep_their_bytes(raw):
    msg = DOWN.validate_python(raw)
    assert msg.model_dump(mode="json") == raw
    assert json.loads(msg.model_dump_json()) == raw
    if isinstance(msg, c.Ready):
        assert msg.stream is None
    if isinstance(msg, c.ErrorMsg):
        assert msg.id is None


@pytest.mark.parametrize("asr", ["speech", "server", "none"])
def test_old_greets_still_valid(asr):
    raw = {"t": "greet", "lesson_id": "p03", "caps": {"aec": True, "route": "local", "asr": asr, "vad": "rms"}}
    assert UP.validate_python(raw).model_dump(mode="json") == raw


def test_whole_utterance_path_unchanged():
    raw = {"t": "utter", "id": "u1", "mime": "audio/wav", "rate": 16000, "ms": 2300, "bytes": 73644}
    msg = UP.validate_python(raw)
    assert isinstance(msg, c.Utter) and msg.model_dump(mode="json") == raw
    assert set(c.Utter.model_fields) == {"t", "id", "mime", "rate", "ms", "bytes"}


# ------------------------------------------------------------------ up


def test_greet_can_offer_streaming():
    msg = UP.validate_python({"t": "greet", "lesson_id": "p03", "caps": CAPS})
    assert msg.caps.asr == "stream"
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "greet", "lesson_id": "p03", "caps": {**CAPS, "asr": "realtime"}})


def test_caps_update_carries_the_whole_set():
    msg = UP.validate_python({"t": "caps.update", "caps": CAPS})
    assert isinstance(msg, c.CapsUpdate) and isinstance(msg.caps, c.ClientCaps) and msg.caps.vad == "silero"
    assert msg.model_dump(mode="json") == {"t": "caps.update", "caps": CAPS}
    with pytest.raises(ValidationError):  # not a difference: every field is required
        UP.validate_python({"t": "caps.update", "caps": {"vad": "silero"}})
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "caps.update", "caps": CAPS, "why": "silero"})


def test_utter_open():
    raw = {"t": "utter.open", "id": "u12", "rate": 16000, "pre_ms": 864}
    msg = UP.validate_python(raw)
    assert isinstance(msg, c.UtterOpen) and msg.pre_ms == 864 and msg.rate == 16000
    assert msg.model_dump(mode="json") == raw
    assert set(c.UtterOpen.model_fields) == {"t", "id", "rate", "pre_ms"}  # no audio inside JSON, no base64
    assert UP.validate_python({**raw, "pre_ms": 0}).pre_ms == 0
    assert UP.validate_python({**raw, "pre_ms": s.PRE_MS_MAX}).pre_ms == s.PRE_MS_MAX


@pytest.mark.parametrize("bad", [
    {"rate": 48000}, {"rate": 8000}, {"rate": "16000"}, {"pre_ms": -1}, {"pre_ms": s.PRE_MS_MAX + 1},
    {"mime": "audio/pcm"}, {"pcm": "AAAA"},
])
def test_utter_open_rejects(bad):
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "utter.open", "id": "u12", "rate": 16000, "pre_ms": 864, **bad})


def test_utter_open_needs_every_field():
    for drop in ("id", "rate", "pre_ms"):
        raw = {"t": "utter.open", "id": "u12", "rate": 16000, "pre_ms": 864}
        raw.pop(drop)
        with pytest.raises(ValidationError):
            UP.validate_python(raw)


@pytest.mark.parametrize("reason", ["end", "max", "abort"])
def test_utter_close(reason):
    raw = {"t": "utter.close", "id": "u12", "reason": reason}
    msg = UP.validate_python(raw)
    assert isinstance(msg, c.UtterClose) and msg.reason == reason and msg.model_dump(mode="json") == raw


@pytest.mark.parametrize("bad", [{"reason": "done"}, {"reason": None}, {"ms": 2300}])
def test_utter_close_rejects(bad):
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "utter.close", "id": "u12", "reason": "end", **bad})


# ------------------------------------------------------------------ down


def test_asr_partial():
    raw = {"t": "asr.partial", "id": "u12", "text": "为什么二面角"}
    msg = DOWN.validate_python(raw)
    assert isinstance(msg, c.AsrPartial) and msg.model_dump(mode="json") == raw
    assert DOWN.validate_python({"t": "asr.partial", "id": "u12", "text": ""}).text == ""
    with pytest.raises(ValidationError):  # always names its stream
        DOWN.validate_python({"t": "asr.partial", "text": "为什么"})


def test_ready_stream():
    raw = {"t": "ready", "session": "s1", "asr": "openai:gpt-4o-transcribe", "tts": "none", "model": "replay",
           "stt": "openai:gpt-4o-transcribe", "stream": {"asr": True, "tts": False}}
    msg = DOWN.validate_python(raw)
    assert isinstance(msg.stream, c.ReadyStream) and msg.stream.asr is True and msg.stream.tts is False
    assert msg.model_dump(mode="json") == raw
    with pytest.raises(ValidationError):  # both flags are required
        DOWN.validate_python({**raw, "stream": {"asr": True}})


def test_error_names_its_utterance():
    raw = {"t": "error", "code": "asr_unavailable", "message": "服务端没有配置流式识别", "id": "u12"}
    msg = DOWN.validate_python(raw)
    assert msg.id == "u12" and msg.model_dump(mode="json") == raw


def test_no_session_message_carries_audio_as_text():
    """PCM goes up as binary frames only: no JSON field of a session message can hold audio."""
    for stem in ("up-msg", "down-msg"):
        text = json.dumps(schema(stem))
        for key in ('"pcm"', '"audio_b64"', '"base64"', '"data"', '"chunk"'):
            assert key not in text, (stem, key)


# ------------------------------------------------------------------ constants


def test_frame_constants_agree():
    assert s.UTTER_RATE == 16000
    assert s.UTTER_FRAME_BYTES == 512 * 2  # 512 samples of 16-bit mono
    assert s.UTTER_FRAME_BYTES * 1000 // (s.UTTER_RATE * 2) == 32  # ms per frame
    assert s.UTTER_MAX_FRAME_BYTES >= s.UTTER_FRAME_BYTES and s.UTTER_MAX_FRAME_BYTES % 2 == 0
    assert s.UTTER_MAX_MS == 20_000
    assert s.UTTER_MAX_BYTES == 640_000 and s.UTTER_MAX_BYTES // s.UTTER_FRAME_BYTES == 625
    assert 27 * 32 <= s.PRE_MS_MAX  # a full pre-roll (27 frames = 864 ms) fits
    assert s.PARTIAL_GAP_MS == 150


def test_stream_cap_matches_whole_utterance_cap():
    stt = pytest.importorskip("tutor.voice.stt")
    assert s.UTTER_MAX_MS == stt.MAX_AUDIO_MS


# ------------------------------------------------------------------ generated files


def test_generated_files_are_fresh():
    assert gen.main(["--check"]) == 0


def test_ts_has_the_new_types():
    for name in ("CapsUpdate", "UtterOpen", "UtterClose", "AsrPartial", "ReadyStream"):
        assert f"export interface {name} {{" in TS.read_text(encoding="utf-8"), name
    up, down = ts_union("UpMsg"), ts_union("DownMsg")
    assert {"CapsUpdate", "UtterOpen", "UtterClose"} <= set(up)
    assert "AsrPartial" in down
    assert "  rate: 16000;" in ts_interface("UtterOpen")
    assert '  reason: "end" | "max" | "abort";' in ts_interface("UtterClose")
    assert '"stream"' in re.search(r"asr: ([^;]+);", ts_interface("ClientCaps")).group(1)
    assert "  stream?: ReadyStream | null;" in ts_interface("Ready")
    assert "  id?: string | null;" in ts_interface("ErrorMsg")


def test_ports_stay_out_of_generated_files():
    ts = TS.read_text(encoding="utf-8")
    assert "StreamSttPort" not in ts and "SttStream" not in ts


def test_schemas_accept_and_reject():
    up, down = schema("up-msg"), schema("down-msg")
    jsonschema.validate({"t": "utter.open", "id": "u1", "rate": 16000, "pre_ms": 864}, up)
    jsonschema.validate({"t": "utter.close", "id": "u1", "reason": "max"}, up)
    jsonschema.validate({"t": "caps.update", "caps": CAPS}, up)
    jsonschema.validate({"t": "asr.partial", "id": "u1", "text": "为什么"}, down)
    jsonschema.validate({"t": "ready", "session": "s", "asr": "a", "tts": "t", "model": "m",
                         "stream": {"asr": False, "tts": False}}, down)
    jsonschema.validate({"t": "error", "code": "bad_message", "message": "m", "id": "u1"}, down)
    for bad in ({"t": "utter.open", "id": "u1", "rate": 44100, "pre_ms": 0},
                {"t": "utter.open", "id": "u1", "rate": 16000, "pre_ms": -32},
                {"t": "utter.open", "id": "u1", "rate": 16000, "pre_ms": 2001},
                {"t": "utter.close", "id": "u1", "reason": "later"}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, up)


# ------------------------------------------------------------------ the handoff's examples are valid messages


def handoff_examples() -> list[dict]:
    text = HANDOFF.read_text(encoding="utf-8")
    out = []
    for block in re.findall(r"```json\n(.*?)```", text, flags=re.S):
        out += [json.loads(line) for line in block.splitlines() if line.startswith('{"t":')]
    return out


def test_handoff_examples_validate():
    examples = handoff_examples()
    seen = set()
    for raw in examples:
        adapter = UP if raw["t"] in {"greet", "caps.update", "utter.open", "utter.close"} else DOWN
        msg = adapter.validate_python(raw)
        assert msg.model_dump(mode="json") == raw, raw
        seen.add(raw["t"])
    assert {"greet", "ready", "caps.update", "utter.open", "utter.close", "asr.partial", "asr.final", "error"} <= seen


# ------------------------------------------------------------------ ports


class ScriptedStream:
    """A test stand-in for one streamed utterance: hands out a partial per 8 frames of audio (as a wire mock that
    replays preset partials by bytes received would); keeps the audio in memory only."""

    def __init__(self, script: list[str], rate: int) -> None:
        self._script, self._rate = script, rate
        self._fed = 0
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.aborted = False

    async def feed(self, pcm: bytes) -> None:
        assert len(pcm) % 2 == 0 and not self.aborted
        before = self._fed // (8 * s.UTTER_FRAME_BYTES)
        self._fed += len(pcm)
        after = self._fed // (8 * s.UTTER_FRAME_BYTES)
        for k in range(before, min(after, len(self._script))):
            await self._queue.put(self._script[k])

    async def partials(self) -> AsyncIterator[str]:
        while (text := await self._queue.get()) is not None:
            yield text

    async def close(self) -> c.SttResult:
        await self._queue.put(None)
        return c.SttResult(text=self._script[-1] if self._script else "", dur=self._fed * 1000 // (self._rate * 2),
                           language="zh")

    async def abort(self) -> None:
        if not self.aborted:
            self.aborted = True
            await self._queue.put(None)


class ScriptedPort:
    name = "scripted"

    def __init__(self, script: list[str]) -> None:
        self.script = script
        self.opened: list[tuple[int, str | None, list[str] | None]] = []

    async def open(self, rate: int = 16000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> ScriptedStream:
        self.opened.append((rate, language, hotwords))
        return ScriptedStream(self.script, rate)


class NoAbort:
    async def feed(self, pcm: bytes) -> None: ...
    def partials(self): ...
    async def close(self): ...


def test_ports_are_runtime_checkable():
    port = ScriptedPort(["为什么"])
    assert isinstance(port, c.StreamSttPort)
    assert isinstance(ScriptedStream([], 16000), c.SttStream)
    assert not isinstance(NoAbort(), c.SttStream)

    class WholeOnly:  # a v0.4 SttPort is not a streaming one
        name = "whole"

        async def transcribe(self, audio, mime, *, language="zh", words=False): ...

    assert isinstance(WholeOnly(), c.SttPort) and not isinstance(WholeOnly(), c.StreamSttPort)


def test_a_stream_through_the_port():
    async def run() -> tuple[list[str], c.SttResult, ScriptedPort]:
        port = ScriptedPort(["为什么", "为什么二面角", "为什么二面角是这个角？"])
        stream = await port.open(s.UTTER_RATE, "zh", hotwords=["二面角"])
        got: list[str] = []

        async def read() -> None:
            async for text in stream.partials():
                got.append(text)

        reader = asyncio.create_task(read())
        frame = bytes(s.UTTER_FRAME_BYTES)
        for _ in range(27 + 3):  # pre-roll, then live frames
            await stream.feed(frame)
        res = await stream.close()
        await asyncio.wait_for(reader, 1)
        await stream.abort()  # safe after close
        return got, res, port

    got, res, port = asyncio.run(run())
    assert got == ["为什么", "为什么二面角", "为什么二面角是这个角？"]  # whole text each time, not differences
    assert res.text == "为什么二面角是这个角？" and res.dur == 30 * 32
    assert port.opened == [(16000, "zh", ["二面角"])]


def test_an_aborted_stream_ends_its_partials():
    async def run() -> list[str]:
        stream = await ScriptedPort(["为"]).open()
        await stream.feed(bytes(s.UTTER_FRAME_BYTES))
        await stream.abort()
        await stream.abort()  # idempotent
        return [t async for t in stream.partials()]

    assert asyncio.run(run()) == []
