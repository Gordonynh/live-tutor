"""v0.8 streamed voice of live answers, server side (docs/V05-ARCH.md §5.7, §6.7, §7, §9.4 WP8-A;
docs/handoff/V08-0.md §7).

* **The rule** (§6.7, R9): no sentence reaches ``tts.stream`` before it was compiled and vetted. The answerer's
  ``compile_sentence`` is spied on, the voice engine records every ``stream`` call, and every call must come after
  the compile that produced exactly that ``Utt.say``; failed lines, model tokens and unvetted text never get there.
* **The session**: ``ready.stream.tts``, ``live.utt{stream}`` → binary frames (8-byte header) → ``live.times`` →
  ``live.sealed``; numbering, failure before / after the first audio, cancel, the lead limit, old pages.
* **The measure**: compiled sentence → first frame sent, with the real compiler and the real
  ``OpenAICompatTts`` against ``provider_mock`` (chunked ``pcm``); target ≤ 300 ms (model time not counted).

The model is ``FakeChat``; the compiler and kernel are the real ones on the p01 package. No key, no network.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import statistics
import time
from pathlib import Path
from typing import Any

import pytest

from contracts import Lesson, TtsResult, Utt
from contracts.ports import StreamTtsPort, TtsChunk, TtsWord
from contracts.session import STREAM_RATE, unpack_stream_frame
from tutor.live.answerer import STREAM_SINK, LiveAnswerer, LiveStreams, can_stream
from tutor.live.chain import NEUTRAL_FALLBACK, LiveBrain
from tutor.providers import ProviderError, ResolvedConnection
from tutor.testing import KEY
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import SilentTts
from tutor.tts.openai_compat import OpenAICompatTts
from tutor.voice import session as session_mod
from tutor.voice.brain import AskContext
from tutor.voice.clips import SessionClips
from tutor.voice.session import Session

ROOT = Path(__file__).resolve().parents[4]
MISS = "这条高为什么在三角形外面不会出现"  # matches no qa branch of p01: the model answers
GOOD = "> 它的长是{=F.be}。\n> 我们接着往下看。\n"
GOOD_SAYS = ["它的长是三分之二倍根号六。", "我们接着往下看。"]
BAD = "所以 BE 等于 7。"  # a bare number: refused by the strict rules before the compiler


# ------------------------------------------------------------------ package, engine


@pytest.fixture
def p01(tmp_path) -> tuple[Lesson, Path]:
    lesson = Lesson.model_validate_json((ROOT / "fixtures/golden/p01.lesson.json").read_text("utf-8"))
    d = tmp_path / "p01"
    d.mkdir()
    shutil.copy(ROOT / "fixtures/scripts/p01.bs", d / "script.bs")
    shutil.copy(ROOT / "fixtures/golden/p01.kernel.json", d / "kernel.json")
    (d / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    return lesson, d


def letters(say: str) -> int:
    return max(1, sum(ch.isalnum() for ch in say))


class FakeVoice:
    """A ``StreamTtsPort`` that records what it is asked to say. ``ms_per_char`` of silence per letter, in
    ``chunk_ms`` chunks, then one word per letter; ``fail_first`` fails before any audio, ``fail_at`` after that many
    PCM bytes; ``delay`` between chunks."""

    name = "fake:tts:stream"

    def __init__(self, events: list | None = None, *, ms_per_char: int = 150, chunk_ms: int = 100,
                 words: bool = True, fail_first: bool = False, fail_at: int | None = None, delay: float = 0.0) -> None:
        self.events = events if events is not None else []
        self.ms_per_char, self.chunk_ms, self.words = ms_per_char, chunk_ms, words
        self.fail_first, self.fail_at, self.delay = fail_first, fail_at, delay
        self.streamed: list[str] = []
        self.synthesized: list[str] = []
        self.closed = 0

    def stream(self, say: str):
        self.streamed.append(say)
        self.events.append(("stream", say))
        return self._gen(say)

    async def _gen(self, say: str):
        try:
            if self.fail_first:
                raise ProviderError("server", "语音服务暂时不可用")
            total = letters(say) * self.ms_per_char * STREAM_RATE // 1000 * 2
            step = self.chunk_ms * STREAM_RATE // 1000 * 2
            for off in range(0, total, step):
                if self.fail_at is not None and off >= self.fail_at:
                    raise ProviderError("unreachable", "连不上这个地址")
                if off and self.delay:
                    await asyncio.sleep(self.delay)
                yield TtsChunk(pcm=b"\x00\x00" * (min(step, total - off) // 2))
            if self.words:
                spoken = [ch for ch in say if ch.isalnum()]
                yield TtsChunk(words=[TtsWord(text=ch, t0=i * self.ms_per_char, t1=(i + 1) * self.ms_per_char)
                                      for i, ch in enumerate(spoken)])
        finally:
            self.closed += 1

    async def synthesize(self, say: str) -> TtsResult:
        self.synthesized.append(say)
        self.events.append(("synthesize", say))
        return TtsResult(audio=b"ID3" + bytes(64), mime="audio/mpeg", dur=letters(say) * self.ms_per_char, words=[])


def brain(pkg, reply, voice=None, clips: SessionClips | None = None) -> LiveBrain:
    lesson, folder = pkg
    chat = reply if isinstance(reply, FakeChat) else FakeChat(reply)
    return LiveBrain(lesson, FakeHub({"answerer": ("conn", "m")}, chat=chat, tts=voice), folder, clips or SessionClips())


def ctx() -> AskContext:
    return AskContext(session="s1", lesson_id="p01", via="typed", stanza="b4", utt="b4.u2", ms=500)


def spy_compile(monkeypatch, events: list) -> None:
    """Record ``("compiled", say)`` the moment ``compile_sentence`` returns a compiled, vetted sentence."""
    orig = LiveAnswerer.compile_sentence

    def spy(self, *a, **kw):
        utt, kept = orig(self, *a, **kw)
        events.append(("compiled", utt.say))
        return utt, kept

    monkeypatch.setattr(LiveAnswerer, "compile_sentence", spy)


def assert_compiled_first(events: list) -> None:
    compiled: list[str] = []
    for kind, say in events:
        if kind == "compiled":
            compiled.append(say)
        else:  # stream / synthesize: only a sentence compiled before this moment
            assert say in compiled or say == NEUTRAL_FALLBACK, f"{kind} of an uncompiled sentence: {say!r}"
            assert "{" not in say and not say.startswith(">") and "@" not in say


async def answer_with_sink(b: LiveBrain) -> tuple[list[Utt], LiveStreams]:
    streams = LiveStreams()
    token = STREAM_SINK.set(streams)
    try:
        got = [u async for u in b.answer(MISS, ctx())]
    finally:
        STREAM_SINK.reset(token)
    return got, streams


# ------------------------------------------------------------------ the rule: compiled + vetted before tts.stream


async def test_only_compiled_sentences_reach_tts_stream(p01, monkeypatch):
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    b = brain(p01, FakeChat(GOOD, chunk=2), voice)  # the model writes two characters at a time
    got, streams = await answer_with_sink(b)
    await streams.aclose()
    assert [u.say for u in got] == GOOD_SAYS
    assert voice.streamed == GOOD_SAYS and voice.synthesized == []  # whole sentences, compiled form (slot read)
    assert_compiled_first(events)
    assert all(u.audio is None and u.timing == "interp" and u.dur > 0 for u in got)


async def test_a_sentence_that_fails_never_reaches_a_voice(p01, monkeypatch):
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    # first sentence fine, second has a bare number (strict rules): the answer stops there, the fallback plays
    b = brain(p01, f"> 好问题，我们看图。\n> {BAD}\n> 它的长是{{=F.be}}。\n", voice)
    got, streams = await answer_with_sink(b)
    await streams.aclose()
    assert [u.say for u in got] == ["好问题，我们看图。", NEUTRAL_FALLBACK]
    assert voice.streamed == ["好问题，我们看图。"]  # neither the refused line nor anything after it
    assert all(BAD not in say and "7" not in say for _, say in events)
    assert voice.synthesized == [NEUTRAL_FALLBACK]  # the fixed neutral line is voiced whole, not streamed
    assert_compiled_first(events)


async def test_a_re_asked_answer_streams_only_its_fixed_form(p01, monkeypatch):
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    b = brain(p01, FakeChat([f"> {BAD}\n", "> 它的长是{=F.be}。\n"]), voice)
    got, streams = await answer_with_sink(b)
    await streams.aclose()
    assert [u.say for u in got] == ["它的长是三分之二倍根号六。"] and voice.streamed == ["它的长是三分之二倍根号六。"]
    assert len(b.hub.chat.calls) == 2
    assert_compiled_first(events)


async def test_a_vet_refuted_formula_never_reaches_a_voice(monkeypatch, tmp_path):
    """General tier (p08): a literal formula the vet layer refutes drops the sentence before any voice."""
    from tutor.prep.toolchain import load_toolchain
    from tutor.live.answerer import load_package

    base = Lesson.model_validate_json((ROOT / "fixtures/golden/p08.lesson.json").read_text("utf-8"))
    d = tmp_path / "p08"
    d.mkdir()
    shutil.copy(ROOT / "fixtures/scripts/p08.bs", d / "script.bs")
    (d / "lesson.json").write_text(base.model_dump_json(), encoding="utf-8")
    pkg = load_package(base, d)
    out = load_toolchain(memo=False).compile(pkg.script, {"D1": pkg.bundle}, problem_text=pkg.problem, strict=False)
    (d / "lesson.json").write_text(out.lesson.model_dump_json(), encoding="utf-8")
    (d / "kernel.json").write_text(json.dumps({k: r.model_dump(mode="json") for k, r in out.kernel.items()},
                                              ensure_ascii=False), encoding="utf-8")
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    wrong = "> @1这样算。\n@1 jot derive := $a_{10}=3\\times10-1=28$\n"
    b = LiveBrain(out.lesson, FakeHub({"answerer": ("conn", "m")}, chat=FakeChat(wrong), tts=voice), d, SessionClips())
    streams = LiveStreams()
    token = STREAM_SINK.set(streams)
    try:
        got = [u async for u in b.answer("第十项", AskContext(session="s1", lesson_id="p08", via="typed",
                                                               stanza="b3", utt="b3.u3"))]
    finally:
        STREAM_SINK.reset(token)
        await streams.aclose()
    assert voice.streamed == [] and all(u.id.startswith("qa._fallback.") for u in got)
    assert not any(kind == "compiled" for kind, _ in events)  # nothing compiled, so nothing voiced but the fallback
    assert_compiled_first(events)


async def test_without_the_sink_or_a_streaming_engine_sentences_are_voiced_whole(p01, monkeypatch):
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    got = [u async for u in brain(p01, GOOD, voice).answer(MISS, ctx())]  # no STREAM_SINK
    assert voice.streamed == [] and voice.synthesized == GOOD_SAYS and all(u.audio for u in got)
    assert_compiled_first(events)
    assert not can_stream(SilentTts()) and not can_stream(None) and can_stream(voice)
    got, streams = await answer_with_sink(brain(p01, GOOD, SilentTts()))  # a sink, but an engine that cannot stream
    await streams.aclose()
    assert [u.say for u in got] == GOOD_SAYS and all(u.audio is None for u in got)


async def test_live_streams_take_and_close(p01):
    voice = FakeVoice(delay=0.05)
    streams = LiveStreams()
    utt = Utt(id="qa.live1.u1", say="我们接着往下看。", audio=None, dur=0, timing="interp", times=[], ops=[])

    async def whole() -> Utt:
        return utt

    job = streams.open(utt, voice, whole, time.monotonic())
    assert isinstance(voice, StreamTtsPort) and streams.take("nope") is None
    assert streams.take(utt.id) is job and streams.take(utt.id) is None
    first = await job.get()
    assert first is not None and first.pcm
    await streams.aclose()
    assert voice.closed == 1


# ------------------------------------------------------------------ session harness


class FakeWS:
    """Drives ``Session.run``: frames in through a queue; text and binary frames out, in order."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.events: list[tuple[str, Any, float]] = []  # ("t", message) | ("b", frame), monotonic time

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send_text(self, text: str) -> None:
        self.events.append(("t", json.loads(text), time.monotonic()))

    async def send_bytes(self, data: bytes) -> None:
        self.events.append(("b", bytes(data), time.monotonic()))

    def send(self, obj: dict[str, Any]) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(obj, ensure_ascii=False)})

    def disconnect(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})

    @property
    def out(self) -> list[dict[str, Any]]:
        return [m for k, m, _ in self.events if k == "t"]

    @property
    def frames(self) -> list[tuple[int, int, bytes]]:
        return [unpack_stream_frame(m) for k, m, _ in self.events if k == "b"]

    def of(self, t: str) -> list[dict[str, Any]]:
        return [m for m in self.out if m["t"] == t]

    async def wait(self, pred, timeout: float = 8.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            for m in self.out:
                if pred(m):
                    return m
            if time.monotonic() > deadline:
                raise AssertionError(f"no such message; got {[m['t'] for m in self.out]}")
            await asyncio.sleep(0.005)


def greet(tts: str | None = "stream", asr: str = "speech") -> dict[str, Any]:
    caps: dict[str, Any] = {"aec": True, "route": "local", "asr": asr, "vad": "rms"}
    if tts:
        caps["tts"] = tts
    return {"t": "greet", "lesson_id": "p01", "caps": caps}


async def start(b: Any, tts: str | None = "stream", **kw) -> tuple[FakeWS, Session, asyncio.Task]:
    ws = FakeWS()
    s = Session(ws, lambda lid: b, **kw)
    task = asyncio.create_task(s.run())
    ws.send(greet(tts))
    await ws.wait(lambda m: m["t"] == "ready")
    return ws, s, task


async def stop(ws: FakeWS, task: asyncio.Task) -> None:
    ws.disconnect()
    await asyncio.wait_for(task, 5)


def sequence(ws: FakeWS) -> list[str]:
    """``ruling``, ``live.utt#<stream>``, ``bin#<stream>``, ``live.times``, ``live.sealed``, ``turn.end`` …
    (consecutive frames of one stream folded into one item)."""
    out: list[str] = []
    for kind, m, _ in ws.events:
        if kind == "b":
            item = f"bin#{unpack_stream_frame(m)[0]}"
            if not out or out[-1] != item:
                out.append(item)
        elif m["t"] == "live.utt":
            out.append(f"live.utt#{m.get('stream', '-')}")
        elif m["t"] not in ("tutor.state", "ready"):
            out.append(m["t"])
    return out


# ------------------------------------------------------------------ session: handshake


async def test_ready_says_whether_answers_are_streamed(p01):
    ws, _, task = await start(brain(p01, GOOD, FakeVoice()))
    assert ws.of("ready")[0]["stream"] == {"asr": False, "tts": True}
    await stop(ws, task)
    ws, _, task = await start(brain(p01, GOOD, SilentTts()))  # the engine cannot stream
    assert ws.of("ready")[0]["stream"] == {"asr": False, "tts": False}
    await stop(ws, task)
    ws, _, task = await start(brain(p01, GOOD, FakeVoice()), tts=None)  # a v0.7 page: v0.7 bytes
    assert "stream" not in ws.of("ready")[0]
    await stop(ws, task)
    voice = FakeVoice()
    ws, _, task = await start(brain(p01, GOOD, None), stream_tts=lambda: voice)  # given to the session directly
    assert ws.of("ready")[0]["stream"]["tts"] is True
    await stop(ws, task)


# ------------------------------------------------------------------ session: a streamed answer


async def test_a_streamed_answer_in_order(p01, monkeypatch):
    events: list = []
    spy_compile(monkeypatch, events)
    voice = FakeVoice(events)
    ws, s, task = await start(brain(p01, GOOD, voice))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    assert sequence(ws) == ["ruling", "live.utt#1", "bin#1", "live.times", "live.sealed",
                            "live.utt#2", "bin#2", "live.times", "live.sealed", "turn.end"]
    utts = ws.of("live.utt")
    assert [u["utt"]["say"] for u in utts] == GOOD_SAYS and [u["seq"] for u in utts] == [0, 1]
    assert all(u["turn"] == 1 and u["utt"]["audio"] is None and u["utt"]["timing"] == "interp" for u in utts)
    for n, u in zip((1, 2), utts):
        frames = [(s0, len(pcm) // 2) for st, s0, pcm in ws.frames if st == n]
        starts = [s0 for s0, _ in frames]
        assert starts[0] == 0 and all(b == a + k for (a, k), b in zip(frames, starts[1:]))  # no gap, no overlap
        samples = sum(k for _, k in frames)
        assert samples == letters(u["utt"]["say"]) * 150 * 24
        sealed = next(m for m in ws.of("live.sealed") if m["utt"] == u["utt"]["id"])
        assert sealed["dur"] == samples * 1000 // STREAM_RATE
        times = next(m for m in ws.of("live.times") if m["utt"] == u["utt"]["id"])["times"]
        assert times[0][2] == 0 and times[-1][3] <= sealed["dur"] and times != u["utt"]["times"]
    assert all(len(pcm) <= 48000 and len(pcm) % 2 == 0 for _, _, pcm in ws.frames)
    assert voice.streamed == GOOD_SAYS and voice.closed == 2
    assert_compiled_first(events)
    assert s.tts_stats["streams"] == 2 and s.tts_stats["sealed"] == 2 and len(s.tts_stats["first_frame_ms"]) == 2
    assert all(ms <= 300 for ms in s.tts_stats["first_frame_ms"])
    await stop(ws, task)


async def test_stream_numbers_grow_across_turns(p01):
    ws, _, task = await start(brain(p01, GOOD, FakeVoice()))
    for _ in range(2):
        n = len(ws.of("turn.end"))
        ws.send({"t": "ask", "text": MISS, "via": "typed"})
        await ws.wait(lambda m, n=n: m["t"] == "turn.end" and len(ws.of("turn.end")) > n)
    assert [u["stream"] for u in ws.of("live.utt")] == [1, 2, 3, 4]
    assert sorted({st for st, _, _ in ws.frames}) == [1, 2, 3, 4]
    await stop(ws, task)


async def test_a_stream_failing_before_its_audio_is_voiced_whole(p01):
    voice = FakeVoice(fail_first=True)
    clips = SessionClips()
    ws, s, task = await start(brain(p01, "> 它的长是{=F.be}。\n", voice, clips))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    assert sequence(ws) == ["ruling", "live.utt#-", "turn.end"] and ws.frames == []
    utt = ws.of("live.utt")[0]["utt"]
    assert utt["audio"] == f"/api/sessions/{s.id}/audio/qa.live1.u1.mp3" and "stream" not in ws.of("live.utt")[0]
    assert voice.synthesized == ["它的长是三分之二倍根号六。"] and s.tts_stats["whole"] == 1
    assert clips.get(s.id, "qa.live1.u1.mp3") is not None
    await stop(ws, task)


async def test_a_stream_failing_midway_is_sealed_early(p01):
    voice = FakeVoice(fail_at=4800 * 3, words=False)
    ws, s, task = await start(brain(p01, "> 它的长是{=F.be}。\n", voice))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    assert sequence(ws) == ["ruling", "live.utt#1", "bin#1", "live.sealed", "turn.end"]
    assert sum(len(p) for _, _, p in ws.frames) == 4800 * 3
    assert ws.of("live.sealed")[0]["dur"] == 300 and s.tts_stats["early_sealed"] == 1
    await stop(ws, task)


async def test_halt_stops_the_stream_without_sealing_it(p01):
    voice = FakeVoice(ms_per_char=400, delay=0.05)  # ~6 s of audio, a chunk every 50 ms
    ws, s, task = await start(brain(p01, GOOD, voice))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "live.utt")
    while len(ws.frames) < 3:
        await asyncio.sleep(0.01)
    ws.send({"t": "halt", "by": "button", "utt": "qa.live1.u1", "ms": 120})
    await asyncio.sleep(0.3)
    sent = len(ws.frames)
    await asyncio.sleep(0.3)
    assert len(ws.frames) == sent and sent < 20  # nothing after the halt settled
    assert ws.of("live.sealed") == [] and ws.of("live.times") == [] and len(ws.of("live.utt")) == 1
    assert voice.closed >= 1 and s.tts_stats["cancelled"] == 1
    ws.send({"t": "resume"})
    end = await ws.wait(lambda m: m["t"] == "turn.end")
    assert end["turn"] == 1
    await stop(ws, task)


async def test_a_new_question_cancels_the_streams_of_the_old_one(p01):
    voice = FakeVoice(ms_per_char=400, delay=0.05)
    ws, s, task = await start(brain(p01, GOOD, voice))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "live.utt")
    ws.send({"t": "ask", "text": MISS + "呢", "via": "typed"})
    await ws.wait(lambda m: m["t"] == "live.utt" and m["turn"] == 2)
    first = [st for st, _, _ in ws.frames if st == 1]
    assert ws.of("live.utt")[1]["stream"] == 2  # the new answer's stream; stream 1 is never sealed
    assert all(m["utt"] != "qa.live1.u1" for m in ws.of("live.sealed")) and first
    await stop(ws, task)


async def test_an_old_page_gets_whole_sentences(p01):
    voice = FakeVoice()
    ws, _, task = await start(brain(p01, GOOD, voice), tts=None)
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    assert ws.frames == [] and voice.streamed == [] and voice.synthesized == GOOD_SAYS
    assert all("stream" not in u and u["utt"]["audio"] for u in ws.of("live.utt"))
    assert sequence(ws) == ["ruling", "live.utt#-", "live.utt#-", "turn.end"]
    await stop(ws, task)


async def test_the_server_keeps_a_bounded_lead(p01, monkeypatch):
    monkeypatch.setattr(session_mod, "STREAM_LEAD_MS", 200)
    voice = FakeVoice(ms_per_char=100)  # 1.2 s of audio for the sentence, made at once
    ws, _, task = await start(brain(p01, "> 它的长是{=F.be}。\n", voice))
    ws.send({"t": "ask", "text": MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "live.sealed")
    at = [t for k, _, t in ws.events if k == "b"]
    assert at[-1] - at[0] >= 0.7  # 1.2 s of audio with a 0.2 s lead: about a second of pacing
    await stop(ws, task)


async def test_nothing_of_the_question_the_answer_or_the_audio_is_logged(p01, caplog):
    caplog.set_level(logging.DEBUG)
    ws, _, task = await start(brain(p01, "> 秘密回答在这里。\n", FakeVoice()))
    ws.send({"t": "ask", "text": "秘密问题" + MISS, "via": "typed"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    await stop(ws, task)
    text = caplog.text
    assert "秘密" not in text and "first frame" in text and "sealed" in text


# ------------------------------------------------------------------ the measure, with the real engine over HTTP


async def test_measured_compiled_sentence_to_first_frame(p01, provider_mock, capsys):
    """Real compiler, real ``OpenAICompatTts`` against the mock's chunked ``pcm`` answer, through the session. The
    clock starts when ``compile_sentence`` returns (model time excluded) and stops when the first binary frame of that
    sentence has been handed to the socket."""
    conn = ResolvedConnection(id="mock", name="mock", kind="openai", base_url=provider_mock.openai_base, api_key=KEY)
    engine = OpenAICompatTts(conn, "gpt-4o-mini-tts", "alloy")
    reply = "> 它的长是{=F.be}。\n> 我们接着往下看。\n> 再回到图上。\n"
    rows: list[int] = []
    ws, s, task = await start(brain(p01, reply, engine))
    await asyncio.to_thread(s.brain.live.warm)
    for k in range(5):
        n = len(ws.of("turn.end"))
        ws.send({"t": "ask", "text": MISS + "？" * (k + 1), "via": "typed"})
        await ws.wait(lambda m, n=n: m["t"] == "turn.end" and len(ws.of("turn.end")) > n, timeout=20)
    rows = list(s.tts_stats["first_frame_ms"])
    await stop(ws, task)
    assert len(rows) == 15 and s.tts_stats["sealed"] == 15
    with capsys.disabled():
        print(f"\n[v0.8 stream] compiled sentence → first frame sent, {len(rows)} sentences (mock pcm over HTTP): "
              f"median {statistics.median(rows):.0f} ms, max {max(rows)} ms, all {rows}")
    assert max(rows) <= 300
