"""WP11-5: the session delivers live figures (docs/V11-ARCH.md §6.1–6.2, §7, §10.2 WP11-5).

A stub brain yields ``LiveFig`` objects between its ``Utt``s, as ``LiveAnswerer.answer`` / ``LiveBrain.answer`` will
(WP11-4). Checked: the page gets ``live.fig{turn}`` before the first ``live.utt`` in both voice paths (whole sentences
and streamed voice) and in queue order when a figure comes between two sentences; a figure is not a sentence (seq,
``_turn_sent``); after a new question or a halt no figure of the old turn goes out, also one already queued in the
speaker's outbox; ``greet.caps.draw`` reaches the brain factory (``CLIENT_CAPS``) and a brain's ``draw`` flag; the
same scripted answer with and without figures writes the same evidence rows to a temporary ``learner.db``.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from contracts import Lesson, Utt
from contracts.ports import TtsChunk
from contracts.session import STREAM_RATE, LiveFig, SolidAdd, unpack_stream_frame
from tutor.learner.db import LearnerDB
from tutor.learner.evidence import QuestionInfo
from tutor.learner.learners import LearnerService
from tutor.learner.sink import EvidenceSink
from tutor.live.answerer import STREAM_SINK
from tutor.tts import interp_times
from tutor.voice import session as session_mod
from tutor.voice.session import CLIENT_CAPS, Session

ROOT = Path(__file__).resolve().parents[4]
CHAT = "s0123456789ab"
Q1 = "为什么PC垂直于平面BDE"
Q2 = "那BE呢"


def utt(uid: str, say: str) -> Utt:
    times, dur = interp_times(say)
    return Utt(id=uid, say=say, audio=None, dur=dur, timing="interp", times=times, ops=[])


def add_fig() -> LiveFig:
    """Additions to the lesson's F (as the answerer yields them: no turn)."""
    return LiveFig(t="live.fig", name="F", add=SolidAdd(kind="solid3d", pts={"Q": (1.0, 1.0, 1.0)},
                                                         segs={"PQ": ("P", "Q")}))


def new_fig() -> LiveFig:
    """A new figure Y (the p01 solid, whole)."""
    fig = json.loads((ROOT / "fixtures/golden/p01.kernel.json").read_text("utf-8"))["fig"]
    return LiveFig.model_validate({"t": "live.fig", "name": "Y", "fig": fig})


class Voice:
    """A ``StreamTtsPort``: ``wait`` s before the first chunk, then ``ms_per_char`` of silence per letter in 100 ms
    chunks (``delay`` s apart), no word boundaries."""

    name = "fake:tts:stream"

    def __init__(self, *, wait: float = 0.05, ms_per_char: int = 60, delay: float = 0.0) -> None:
        self.wait, self.ms_per_char, self.delay = wait, ms_per_char, delay
        self.streamed: list[str] = []

    def stream(self, say: str):
        self.streamed.append(say)
        return self._gen(say)

    async def _gen(self, say: str):
        await asyncio.sleep(self.wait)
        total = max(1, sum(ch.isalnum() for ch in say)) * self.ms_per_char * STREAM_RATE // 1000 * 2
        step = 100 * STREAM_RATE // 1000 * 2
        for off in range(0, total, step):
            if off and self.delay:
                await asyncio.sleep(self.delay)
            yield TtsChunk(pcm=b"\x00\x00" * (min(step, total - off) // 2))


class StubBrain:
    """Answers every question with ``script(text)``: a list of ``Utt`` / ``LiveFig`` / ``asyncio.Event`` (waited
    for) / float (seconds to sleep). With ``figs=False`` the figures are left out (the same answer without drawing). When the session set
    ``STREAM_SINK`` and there is a voice, each sentence is opened as a stream before it is yielded (as the answerer
    does). ``turn`` numbers the answers, so sentence ids differ between turns."""

    name = "stub"

    def __init__(self, lesson: Lesson, script, *, figs: bool = True, voice: Voice | None = None) -> None:
        self.lesson = lesson
        self.script = script
        self.figs = figs
        self.stream_tts = voice
        self.turn = 0

    async def answer(self, text: str, ctx: Any):
        self.turn += 1
        n = 0
        for item in self.script(text):
            if isinstance(item, asyncio.Event):
                await item.wait()
                continue
            if isinstance(item, float):
                await asyncio.sleep(item)
                continue
            if isinstance(item, LiveFig):
                if self.figs:
                    yield item
                continue
            n += 1
            u = item.model_copy(update={"id": f"qa.live{self.turn}.u{n}"})
            streams = STREAM_SINK.get()
            if streams is not None and self.stream_tts is not None:
                async def whole(u: Utt = u) -> Utt:
                    return u

                streams.open(u, self.stream_tts, whole, time.monotonic())
            yield u


def three(text: str) -> list:
    """``LiveFig, Utt, Utt`` (§10.2 WP11-5)."""
    return [add_fig(), utt("x", "我们在图上连接PQ。"), utt("x", "所以PC垂直于平面BDE。")]


def between(text: str) -> list:
    """``Utt, LiveFig, Utt``: the figure goes out after the first sentence and before the second."""
    return [utt("x", "先看这个三角形。"), new_fig(), utt("x", "另画一张图来看。")]


# ------------------------------------------------------------------ harness (as test_v08_stream)


class FakeWS:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.events: list[tuple[str, Any]] = []

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        return await self.inbox.get()

    async def send_text(self, text: str) -> None:
        self.events.append(("t", json.loads(text)))

    async def send_bytes(self, data: bytes) -> None:
        self.events.append(("b", bytes(data)))

    def send(self, obj: dict[str, Any]) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(obj, ensure_ascii=False)})

    def disconnect(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect"})

    @property
    def out(self) -> list[dict[str, Any]]:
        return [m for k, m in self.events if k == "t"]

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


def greet(*, tts: str | None = None, draw: bool | None = None) -> dict[str, Any]:
    caps: dict[str, Any] = {"aec": True, "route": "local", "asr": "speech", "vad": "rms"}
    if tts:
        caps["tts"] = tts
    if draw is not None:
        caps["draw"] = draw
    return {"t": "greet", "lesson_id": "p01", "chat": CHAT, "caps": caps}


async def start(factory, *, tts: str | None = None, draw: bool | None = True,
                **kw) -> tuple[FakeWS, Session, asyncio.Task]:
    ws = FakeWS()
    s = Session(ws, factory, **kw)
    task = asyncio.create_task(s.run())
    ws.send(greet(tts=tts, draw=draw))
    await ws.wait(lambda m: m["t"] in ("ready", "error"))
    return ws, s, task


async def stop(ws: FakeWS, task: asyncio.Task) -> None:
    ws.disconnect()
    await asyncio.wait_for(task, 5)


async def ask(ws: FakeWS, text: str) -> None:
    n = len(ws.of("turn.end"))
    ws.send({"t": "typed", "text": text})
    await ws.wait(lambda m: m["t"] == "turn.end" and len(ws.of("turn.end")) > n)


def sequence(ws: FakeWS) -> list[str]:
    """``ruling``, ``live.fig:<name>``, ``live.utt#<stream>``, ``bin#<stream>``, ``live.sealed``, ``turn.end`` …"""
    out: list[str] = []
    for kind, m in ws.events:
        if kind == "b":
            item = f"bin#{unpack_stream_frame(m)[0]}"
            if not out or out[-1] != item:
                out.append(item)
        elif m["t"] == "live.utt":
            out.append(f"live.utt#{m.get('stream', '-')}")
        elif m["t"] == "live.fig":
            out.append(f"live.fig:{m['name']}")
        elif m["t"] not in ("tutor.state", "ready"):
            out.append(m["t"])
    return out


# ------------------------------------------------------------------ order: both voice paths


async def test_whole_sentences_get_the_figure_first(lesson):
    b = StubBrain(lesson, three)
    ws, s, task = await start(lambda lid: b)
    await ask(ws, Q1)
    assert sequence(ws) == ["ruling", "live.fig:F", "live.utt#-", "live.utt#-", "turn.end"]
    fig = ws.of("live.fig")[0]
    assert fig == {"t": "live.fig", "turn": 1, "name": "F",
                   "add": {"kind": "solid3d", "pts": {"Q": [1.0, 1.0, 1.0]}, "segs": {"PQ": ["P", "Q"]}}}
    assert [u["seq"] for u in ws.of("live.utt")] == [0, 1]  # the figure takes no seq
    assert s._turn_sent == 2  # ... and is not counted as a sentence
    await stop(ws, task)


async def test_a_figure_is_not_a_sentence_for_the_state(lesson, monkeypatch):
    monkeypatch.setattr(session_mod, "THINKING_S", 0.02)
    b = StubBrain(lesson, lambda text: [add_fig(), 0.15, utt("x", "连接PQ。")])
    ws, _, task = await start(lambda lid: b)
    await ask(ws, Q1)
    got = [m["t"] if m["t"] != "tutor.state" else m["state"] for m in ws.out if m["t"] not in ("ready", "ruling")]
    assert got == ["live.fig", "thinking", "speaking", "live.utt", "idle", "turn.end"]
    await stop(ws, task)


async def test_streamed_voice_gets_the_figure_first(lesson):
    voice = Voice(wait=0.08)
    b = StubBrain(lesson, three, voice=voice)
    ws, s, task = await start(lambda lid: b, tts="stream")
    assert ws.of("ready")[0]["stream"]["tts"] is True
    await ask(ws, Q1)
    assert sequence(ws) == ["ruling", "live.fig:F", "live.utt#1", "bin#1", "live.sealed",
                            "live.utt#2", "bin#2", "live.sealed", "turn.end"]
    assert ws.of("live.fig")[0]["turn"] == 1 and [u["seq"] for u in ws.of("live.utt")] == [0, 1]
    assert s._turn_sent == 2 and len(voice.streamed) == 2 and s.tts_stats["streams"] == 2
    await stop(ws, task)


async def test_a_figure_between_sentences_keeps_its_place(lesson):
    b = StubBrain(lesson, between)
    ws, _, task = await start(lambda lid: b)
    await ask(ws, Q1)
    assert sequence(ws) == ["ruling", "live.utt#-", "live.fig:Y", "live.utt#-", "turn.end"]
    fig = ws.of("live.fig")[0]
    assert fig["turn"] == 1 and fig["fig"]["kind"] == "solid3d" and "add" not in fig
    await stop(ws, task)
    b = StubBrain(lesson, between, voice=Voice())
    ws, _, task = await start(lambda lid: b, tts="stream")
    await ask(ws, Q1)
    assert sequence(ws) == ["ruling", "live.utt#1", "bin#1", "live.sealed", "live.fig:Y",
                            "live.utt#2", "bin#2", "live.sealed", "turn.end"]
    await stop(ws, task)


async def test_turns_are_stamped_per_answer(lesson):
    b = StubBrain(lesson, three, voice=Voice(wait=0.01))
    ws, _, task = await start(lambda lid: b, tts="stream")
    await ask(ws, Q1)
    await ask(ws, Q2)
    assert [f["turn"] for f in ws.of("live.fig")] == [1, 2]
    await stop(ws, task)


# ------------------------------------------------------------------ stale turns


async def test_no_figure_of_an_old_turn_after_a_new_question(lesson):
    gate = asyncio.Event()

    def script(text: str) -> list:
        if text == Q1:  # one sentence, then waits; its figure would come after
            return [utt("x", "先看这个三角形。"), gate, add_fig(), utt("x", "连接PQ。")]
        return three(text)

    b = StubBrain(lesson, script)
    ws, _, task = await start(lambda lid: b)
    ws.send({"t": "typed", "text": Q1})
    await ws.wait(lambda m: m["t"] == "live.utt")
    await ask(ws, Q2)
    gate.set()
    await asyncio.sleep(0.1)
    assert [f["turn"] for f in ws.of("live.fig")] == [2]
    utt2 = next(i for i, m in enumerate(ws.out) if m["t"] == "ruling" and m["turn"] == 2)
    assert all(m.get("turn") != 1 for m in ws.out[utt2:] if m["t"] in ("live.fig", "live.utt"))
    await stop(ws, task)


def long_first(text: str) -> list:
    """A long first sentence (streamed slowly), then a figure that waits in the outbox, then a sentence."""
    if text == Q1:
        return [utt("x", "我们先把这个四棱锥的每一条棱都看一遍再说。"), add_fig(), utt("x", "连接PQ。")]
    return three(text)


async def test_a_queued_figure_is_dropped_by_a_new_question(lesson):
    voice = Voice(wait=0.0, ms_per_char=400, delay=0.05)  # ~8 s of audio, a chunk every 50 ms
    b = StubBrain(lesson, long_first, voice=voice)
    ws, _, task = await start(lambda lid: b, tts="stream")
    ws.send({"t": "typed", "text": Q1})
    await ws.wait(lambda m: m["t"] == "live.utt")
    await asyncio.sleep(0.1)  # the figure is in the outbox behind the sentence being spoken
    ws.send({"t": "typed", "text": Q2})
    await ws.wait(lambda m: m["t"] == "live.fig" and m["turn"] == 2)
    await asyncio.sleep(0.1)
    assert [f["turn"] for f in ws.of("live.fig")] == [2]
    await stop(ws, task)


async def test_a_queued_figure_is_dropped_by_a_halt(lesson):
    voice = Voice(wait=0.0, ms_per_char=400, delay=0.05)
    b = StubBrain(lesson, long_first, voice=voice)
    ws, s, task = await start(lambda lid: b, tts="stream")
    ws.send({"t": "typed", "text": Q1})
    await ws.wait(lambda m: m["t"] == "live.utt")
    await asyncio.sleep(0.1)
    ws.send({"t": "halt", "by": "button", "utt": "qa.live1.u1", "ms": 120})
    await asyncio.sleep(0.4)
    assert ws.of("live.fig") == [] and len(ws.of("live.utt")) == 1
    ws.send({"t": "resume"})
    await ws.wait(lambda m: m["t"] == "turn.end")
    assert ws.of("live.fig") == []
    await stop(ws, task)


async def test_send_fig_drops_a_stale_turn(lesson):
    ws = FakeWS()
    s = Session(ws, lambda lid: StubBrain(lesson, three))
    s.turn = 2
    await s._send_fig(add_fig().model_copy(update={"turn": 2}), 2)  # no answer task: cancelled / settled
    s._task = asyncio.create_task(asyncio.sleep(0))
    await s._send_fig(add_fig().model_copy(update={"turn": 1}), 1)  # an older turn
    assert ws.out == []
    await s._send_fig(add_fig().model_copy(update={"turn": 2}), 2)
    assert [m["turn"] for m in ws.of("live.fig")] == [2] and s._turn_sent == 0
    await s._task


# ------------------------------------------------------------------ caps.draw reaches the brain


class DrawBrain(StubBrain):
    """A brain with a ``draw`` flag (WP11-4 may give ``LiveBrain`` one)."""

    def __init__(self, lesson: Lesson) -> None:
        super().__init__(lesson, three)
        self.draw = False


async def test_caps_draw_reaches_the_factory_and_the_brain(lesson):
    seen: list[Any] = []

    def sync_factory(lid: str) -> DrawBrain:
        seen.append(CLIENT_CAPS.get())
        return DrawBrain(lesson)

    async def async_factory(lid: str) -> DrawBrain:
        await asyncio.sleep(0)
        seen.append(CLIENT_CAPS.get())
        return DrawBrain(lesson)

    for factory in (sync_factory, async_factory):
        for draw, want in ((True, True), (False, False), (None, False)):
            seen.clear()
            ws, s, task = await start(factory, draw=draw)
            assert seen[0] is not None and seen[0].draw is want and s.brain.draw is want
            await stop(ws, task)
    assert CLIENT_CAPS.get() is None  # only while the factory runs


async def test_a_brain_without_a_draw_flag_is_left_alone(lesson):
    b = StubBrain(lesson, three)
    ws, s, task = await start(lambda lid: b, draw=True)
    assert not hasattr(b, "draw") and ws.of("ready")
    await stop(ws, task)

    class Fixed(StubBrain):
        draw = property(lambda self: False)  # read-only: the brain decides

    ws, s, task = await start(lambda lid: Fixed(lesson, three), draw=True)
    assert ws.of("ready") and s.brain.draw is False
    await stop(ws, task)


# ------------------------------------------------------------------ learner evidence is the same (§7)


class Lookup:
    def chat_question(self, chat):
        return 7 if chat == CHAT else None

    def find(self, *, question_id=None, lesson_id=None):
        return QuestionInfo()


VOLATILE = {"seq", "id", "conn", "learner_id"}  # made per row, per connection, per database


async def evidence(lesson: Lesson, db: Path, *, figs: bool, tts: str | None) -> list[dict[str, Any]]:
    service = LearnerService(LearnerDB(db), Lookup())
    sink = EvidenceSink(service)
    b = StubBrain(lesson, three, figs=figs, voice=Voice(wait=0.01) if tts else None)
    ws, _, task = await start(lambda lid: b, tts=tts, draw=figs, learner_sink=sink)
    st = lesson.stanzas[1]
    for u in st.utts:
        ws.send({"t": "pos", "stanza": st.id, "utt": u.id, "ms": 0, "state": "playing", "rate": 1.0})
        ws.send({"t": "pos", "stanza": st.id, "utt": u.id, "ms": u.dur, "state": "playing", "rate": 1.0})
    await ask(ws, Q1)
    ws.send({"t": "ask", "text": Q2, "via": "speech"})
    n = len(ws.of("turn.end"))
    await ws.wait(lambda m: m["t"] == "turn.end" and len(ws.of("turn.end")) > n)
    await stop(ws, task)
    assert sink.flush()
    assert len(ws.of("live.fig")) == (2 if figs else 0)
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        got = conn.execute("SELECT * FROM evidence ORDER BY seq").fetchall()
    return [{k: r[k] for k in r.keys() if k not in VOLATILE} for r in got]


async def test_drawing_leaves_the_same_evidence(lesson, tmp_path, monkeypatch):
    monkeypatch.setattr(session_mod.time, "time", lambda: 1_765_800_000.0)  # the ts column, fixed for both runs
    for tts in (None, "stream"):
        plain = await evidence(lesson, tmp_path / f"plain-{tts}" / "learner.db", figs=False, tts=tts)
        drawn = await evidence(lesson, tmp_path / f"drawn-{tts}" / "learner.db", figs=True, tts=tts)
        assert sorted(r["kind"] for r in plain) == ["ask", "ask", "play", "study"]
        assert [r["words"] for r in plain if r["kind"] == "ask"] == [Q1, Q2]
        assert drawn == plain
