"""WebSocket session loop: greet → ask → ruling → live.utt → turn.end (§9.4)."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Utt
from contracts.session import DownMsg
from pydantic import TypeAdapter

from tutor.tts import interp_times
from tutor.voice import EchoBrain, create_router

DOWN = TypeAdapter(DownMsg)
GREET = {"t": "greet", "lesson_id": "p01",
         "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}}


def utt(uid: str, say: str) -> Utt:
    times, dur = interp_times(say)
    return Utt(id=uid, say=say, audio=None, dur=dur, timing="interp", times=times, ops=[])


class SlowBrain:
    """Second sentence never comes unless the answer is left alone."""

    name = "slow"

    def __init__(self, lesson):
        self.lesson = lesson
        self.cancelled = 0
        self.asked: list[tuple[str, str | None, str | None]] = []

    async def answer(self, text, ctx):
        self.asked.append((text, ctx.stanza, ctx.utt))
        n = len(self.asked)
        yield utt(f"qa.slow{n}.u1", "第一句。")
        if text != "快":
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        yield utt(f"qa.slow{n}.u2", "第二句。")


class BrokenBrain:
    name = "broken"

    async def answer(self, text, ctx):
        raise RuntimeError("boom")
        yield  # pragma: no cover


def connect(factory, **kw):
    app = FastAPI()
    app.include_router(create_router(factory, **kw))
    return TestClient(app).websocket_connect("/ws/session")


def recv(ws):
    """Next message, validated against the contract."""
    return DOWN.validate_python(ws.receive_json())


def test_greet_ask_commit_live_turn_end(lesson):
    with connect(lambda lid: EchoBrain(lesson), tts_name="edge-tts:zh-CN-XiaoxiaoNeural") as ws:
        ws.send_json(GREET)
        ready = recv(ws)
        assert (ready.t, ready.asr, ready.tts, ready.model) == ("ready", "web-speech", "edge-tts:zh-CN-XiaoxiaoNeural", "echo")
        assert ready.session

        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 2400, "state": "playing"})
        ws.send_json({"t": "barge.onset", "utt": "b3.u2", "ms": 2500})
        ws.send_json({"t": "halt", "by": "vad", "utt": "b3.u2", "ms": 2800})
        ws.send_json({"t": "ask", "text": "为什么角 BED 是平面角？", "via": "speech"})

        ruling = recv(ws)
        assert (ruling.t, ruling.verdict, ruling.text, ruling.qa) == ("ruling", "commit", "为什么角 BED 是平面角？", "echo")
        live = recv(ws)
        assert (live.t, live.seq) == ("live.utt", 0)
        assert live.utt.say == "你问的是：为什么角 BED 是平面角？" and live.utt.dur > 0
        end = recv(ws)
        assert end.t == "turn.end" and (end.resume.stanza, end.resume.utt) == ("b3", "b3.u2")


def test_echo_of_the_current_sentence_resumes(lesson):
    with connect(lambda lid: EchoBrain(lesson)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 5000, "state": "playing"})
        ws.send_json({"t": "halt", "by": "vad", "utt": "b3.u2", "ms": 5300})
        ws.send_json({"t": "ask", "text": "所以角bed就是这个二面角的", "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.reason, ruling.text) == ("resume", "echo", None)

        # the same words typed, or spoken after a button halt (playback was already paused), are a question
        ws.send_json({"t": "typed", "text": "所以角bed就是这个二面角的"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).t == "live.utt" and recv(ws).t == "turn.end"
        ws.send_json({"t": "halt", "by": "button", "utt": "b3.u2", "ms": 5300})
        ws.send_json({"t": "ask", "text": "所以角bed就是这个二面角的", "via": "speech"})
        assert recv(ws).verdict == "commit"


def test_echo_of_a_live_answer_resumes_and_closes_the_turn(lesson):
    brain = SlowBrain(lesson)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "b2.u3", "ms": 100, "state": "playing"})
        ws.send_json({"t": "ask", "text": "为什么呢", "via": "typed"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).utt.id == "qa.slow1.u1"
        # the player speaks a filler, then the live sentence, and the microphone picks that up;
        # neither moves the point the lesson returns to, whatever stanza the page reports with them
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "qa._filler.u1", "ms": 300, "state": "paused"})
        ws.send_json({"t": "pos", "stanza": None, "utt": "qa.slow1.u1", "ms": 300, "state": "answering"})
        ws.send_json({"t": "halt", "by": "vad", "utt": "qa.slow1.u1", "ms": 600})
        ws.send_json({"t": "ask", "text": "第一句", "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.reason) == ("resume", "echo")
        end = recv(ws)  # the cancelled answer's turn is closed, back to the lesson sentence
        assert end.t == "turn.end" and (end.resume.stanza, end.resume.utt) == ("b2", "b2.u3")
    assert brain.cancelled == 1


def test_echo_of_the_filler_resumes(lesson):
    with connect(lambda lid: EchoBrain(lesson)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": None, "utt": "qa._filler.u1", "ms": 500, "state": "answering"})
        ws.send_json({"t": "halt", "by": "vad", "utt": "qa._filler.u1", "ms": 800})
        ws.send_json({"t": "ask", "text": "我看一下", "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.reason) == ("resume", "echo")


@pytest.mark.parametrize(("text", "reason"), [("", "empty"), ("。", "empty"), ("嗯", "empty"), ("嗯嗯，啊", "noise")])
def test_empty_or_noise_resumes(lesson, text, reason):
    with connect(lambda lid: EchoBrain(lesson)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": text, "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.reason) == ("resume", reason)


def test_halt_cancels_the_answer(lesson):
    brain = SlowBrain(lesson)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b4", "utt": "b4.u1", "ms": 0, "state": "playing"})
        ws.send_json({"t": "ask", "text": "BE 怎么算", "via": "typed"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).utt.id == "qa.slow1.u1"

        ws.send_json({"t": "halt", "by": "button", "utt": "qa.slow1.u1", "ms": 200})
        ws.send_json({"t": "ask", "text": "快", "via": "typed"})  # one letter: not a question
        assert recv(ws).reason == "empty"
        assert recv(ws).t == "turn.end"  # nothing from the cancelled answer in between

        ws.send_json({"t": "ask", "text": "快", "via": "typed"})
        ws.send_json({"t": "ask", "text": "讲快一点", "via": "typed"})  # a new question replaces the answer
        assert recv(ws).reason == "empty"
        ruling = recv(ws)
        assert (ruling.verdict, ruling.text) == ("commit", "讲快一点")
        assert recv(ws).utt.id == "qa.slow2.u1"
        ws.send_json({"t": "resume"})  # the student says go on
        end = recv(ws)
        assert end.t == "turn.end" and end.resume.utt == "b4.u1"
        ws.send_json({"t": "resume"})  # nothing open: no second turn.end
        ws.send_json({"t": "pos", "stanza": "b4", "utt": "b4.u1", "ms": 0, "state": "playing"})
        ws.send_json({"t": "ask", "text": "bad", "via": "nope"})
        assert recv(ws).code == "bad_message"
    assert brain.cancelled == 2
    assert brain.asked == [("BE 怎么算", "b4", "b4.u1"), ("讲快一点", "b4", "b4.u1")]


def ask_and_end(ws, text="为什么角BED是平面角"):
    """Typed question → the resume point of its turn.end."""
    ws.send_json({"t": "ask", "text": text, "via": "typed"})
    assert recv(ws).verdict == "commit"
    assert recv(ws).t == "live.utt"
    end = recv(ws)
    assert end.t == "turn.end"
    return end.resume


def test_resume_only_when_a_sentence_was_cut_off(lesson):
    """Review defect 5: a question after the last sentence (or between two) must not replay it."""
    asked = []

    class Recorder(EchoBrain):
        async def answer(self, text, ctx):
            asked.append((ctx.stanza, ctx.utt))
            async for u in super().answer(text, ctx):
                yield u

    brain = Recorder(lesson)
    last = lesson.stanzas[-1].utts[-1]
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)

        # the lesson is over: the player rests at the full length of the last utterance
        ws.send_json({"t": "pos", "stanza": "b4", "utt": last.id, "ms": last.dur, "state": "paused"})
        assert ask_and_end(ws) is None

        # between two sentences, still playing
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u1", "ms": 2000, "state": "playing"})
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u1", "ms": lesson.stanzas[2].utts[0].dur, "state": "playing"})
        ws.send_json({"t": "halt", "by": "button", "utt": "b3.u1", "ms": lesson.stanzas[2].utts[0].dur})
        assert ask_and_end(ws) is None

        # inside a sentence; the page pauses (and says so) before it asks
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 2400, "state": "playing"})
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 2600, "state": "paused"})
        ws.send_json({"t": "halt", "by": "button", "utt": "b3.u2", "ms": 2600})
        resume = ask_and_end(ws)
        assert (resume.stanza, resume.utt) == ("b3", "b3.u2")

        # the answer's own positions change nothing; a second question returns to the same sentence
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "qa.echo.u3", "ms": 900, "state": "answering"})
        ws.send_json({"t": "pos", "stanza": "b3", "utt": None, "ms": 0, "state": "paused"})
        assert ask_and_end(ws).utt == "b3.u2"

        # over again, then the student drags back into the lesson while paused
        ws.send_json({"t": "pos", "stanza": "b4", "utt": last.id, "ms": last.dur, "state": "paused"})
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "b2.u1", "ms": 0, "state": "paused"})
        assert ask_and_end(ws).utt == "b2.u1"
    # the brain is always told which sentence the question is about, cut off or not
    assert asked == [
        ("b4", last.id), ("b3", "b3.u1"), ("b3", "b3.u2"), ("b3", "b3.u2"), ("b2", "b2.u1"),
    ]


def test_resume_without_a_lesson_is_left_to_the_page():
    """No lesson, no utterance lengths: the reported sentence is offered and the page decides."""
    with connect(lambda lid: EchoBrain()) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b9", "utt": "b9.u1", "ms": 99999, "state": "paused"})
        resume = ask_and_end(ws)
        assert (resume.stanza, resume.utt) == ("b9", "b9.u1")


def test_errors_keep_the_socket_usable(lesson):
    def factory(lesson_id):
        if lesson_id != "p01":
            raise KeyError(lesson_id)
        return BrokenBrain()

    with connect(factory) as ws:
        ws.send_json({"t": "pos", "stanza": None, "utt": None, "ms": 0, "state": "paused"})
        assert recv(ws).code == "no_greet"
        ws.send_text("not json")
        assert recv(ws).code == "bad_message"
        ws.send_json({**GREET, "lesson_id": "nope"})
        assert recv(ws).code == "lesson_not_found"
        ws.send_json({**GREET, "caps": {**GREET["caps"], "asr": "none"}})
        ready = recv(ws)
        assert (ready.t, ready.asr, ready.tts, ready.model) == ("ready", "none", "none", "broken")
        ws.send_json(GREET)
        assert recv(ws).code == "already_started"

        ws.send_json({"t": "ask", "text": "为什么", "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.qa) == ("commit", None)
        assert recv(ws).code == "brain_failed"
        end = recv(ws)
        assert end.t == "turn.end" and end.resume is None


def test_async_factory(lesson):
    async def factory(lesson_id):
        return EchoBrain(lesson)

    with connect(factory) as ws:
        ws.send_json(GREET)
        assert recv(ws).t == "ready"


def test_disconnect_in_the_middle_of_an_answer(lesson):
    brain = SlowBrain(lesson)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "为什么", "via": "typed"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).t == "live.utt"
    assert brain.cancelled == 1


def test_closing_the_socket_drops_the_sessions_answer_audio(lesson):
    """FIX4 #12: live answer clips live only as long as the session's socket."""
    from tutor.voice.clips import SessionClips

    clips = SessionClips()
    with connect(lambda lid: EchoBrain(lesson), on_close=clips.drop) as ws:
        ws.send_json(GREET)
        sid = recv(ws).session
        clips.put(sid, "qa.live1.u1", b"ID3" + b"\0" * 100, "audio/mpeg")
        clips.put("other", "qa.live1.u1", b"ID3" + b"\0" * 100, "audio/mpeg")
        assert clips.get(sid, "qa.live1.u1.mp3")
    assert clips.get(sid, "qa.live1.u1.mp3") is None
    assert clips.get("other", "qa.live1.u1.mp3") is not None
