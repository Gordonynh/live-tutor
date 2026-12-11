"""v0.6 session (WP6-D, docs/V05-ARCH.md §3.3–3.4, §5.4, §7; docs/handoff/V06-A.md §3): polls, turns, joined
questions, tutor.state, notice, ASR hotwords. The judge and the brains are stubs (WP6-C / WP6-K run apart);
the lesson is p01 with four hand-made polls, since the poll compiler (WP6-B) is a separate package."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from contracts import Lesson, Poll, PollKey, PollOpt, PollValue, RoleBinding, Utt
from contracts.ports import SttResult
from contracts.session import DownMsg, Notice
from tutor.providers import ResolvedConnection
from tutor.testing import KEY
from tutor.testing.provider_mock import wav_silence
from tutor.tts import interp_times
from tutor.voice import EchoBrain, create_router
from tutor.voice import session as session_mod
from tutor.voice.session import call_judge, poll_of, stopgap_judge
from tutor.voice.stt import fix_terms, hotword_prompt, hotwords, make_stt, takes_hotwords, term_fixes

DOWN = TypeAdapter(DownMsg)
GREET = {"t": "greet", "lesson_id": "p01", "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}}
ANSWER = "二十九"  # k1 / k3 / k4 expect 29; never in a log or in a message before its poll is over


def utt(uid: str, say: str) -> Utt:
    times, dur = interp_times(say)
    return Utt(id=uid, say=say, audio=None, dur=dur, timing="interp", times=times, ops=[])


def value(exact: str, spoken: str) -> PollValue:
    return PollValue(kind="scalar", exact=exact, latex=exact, spoken=spoken)


def open_poll(pid: str, after: str) -> Poll:
    return Poll(
        id=pid, after=after, kind="open", wait_ms=30000,
        ask=[utt(f"poll.{pid}.ask.u1", "那你来算一下，第十项是多少？")],
        hint=[utt(f"poll.{pid}.hint.u1", "提示一下：把十代进通项公式。")],
        right=[utt(f"poll.{pid}.right.u1", f"对，就是{ANSWER}。").model_copy(update={"audio": "3f9c0e1d2b4a5c6d7e8f9a0b"})],
        reveal=[utt(f"poll.{pid}.reveal.u1", f"我们一起算：三乘十减一，等于{ANSWER}。")],
        key=PollKey(expect=value("29", ANSWER), slot="W.a10"),
    )


def choice_poll(pid: str, after: str) -> Poll:
    opts = {"A": value("3", "三"), "B": value("-3", "负三"), "C": value("1/3", "三分之一")}
    return Poll(
        id=pid, after=after, kind="choice", wait_ms=45000,
        ask=[utt(f"poll.{pid}.ask.u1", "哪一个是对的？")],
        hint=[utt(f"poll.{pid}.hint.u1", "再看看符号。")],
        opts=[PollOpt(letter=k, tex=v.latex, spoken=v.spoken) for k, v in opts.items()],
        right=[utt(f"poll.{pid}.right.u1", "选对了。")],
        reveal=[utt(f"poll.{pid}.reveal.u1", "正确的是 A，三。")],
        key=PollKey(expect=opts["A"], slot="W.s", letter="A", opts=opts, why={"B": "符号反了", "C": "倒过来了"}),
    )


@pytest.fixture(scope="module")
def polled(lesson) -> Lesson:
    return lesson.model_copy(update={"polls": [open_poll("k1", "b2"), choice_poll("k2", "b3"),
                                               open_poll("k3", "b4"), open_poll("k4", "b4")]})


class Verdict:
    def __init__(self, outcome, pick=None):
        self.outcome, self.pick = outcome, pick


def fake_judge(poll, text, pick):
    """WP6-C stand-in: 为什么 → question; the answer's reading or its letter → right; a letter or a number
    → wrong; anything else → unclear."""
    letters = [o.letter for o in poll.opts]
    if pick:
        return Verdict("right" if pick == poll.key.letter else "wrong", pick)
    if "为什么" in text or "怎么" in text:
        return Verdict("question")
    said = text.replace("选", "").strip()
    if said in letters:
        return Verdict("right" if said == poll.key.letter else "wrong", said)
    if said in (poll.key.expect.spoken, poll.key.expect.exact):
        return Verdict("right", poll.key.letter)
    if any(ch.isdigit() for ch in said) or said in ("三十", "二十八"):
        return Verdict("wrong")
    return Verdict("unclear")


class PollBrain(EchoBrain):
    """Echo answers; records the context of every question."""

    name = "poll-brain"

    def __init__(self, lesson, voiced: bool = False):
        super().__init__(lesson)
        self.ctxs = []
        self.texts = []
        if voiced:
            self.voice = self._voice  # the optional hook that voices the fixed unclear sentence

    async def _voice(self, u, session):
        return u.model_copy(update={"audio": "unclear-voiced", "timing": "tts"})

    async def answer(self, text, ctx):
        self.ctxs.append(ctx)
        self.texts.append(text)
        async for u in super().answer(text, ctx):
            yield u


def connect(factory, judge=fake_judge, **kw):
    app = FastAPI()
    app.include_router(create_router(factory, judge=judge, **kw))
    return TestClient(app).websocket_connect("/ws/session")


def recv(ws):
    return DOWN.validate_python(ws.receive_json())


def recv_raw(ws, seen: list[str]):
    raw = ws.receive_text()
    seen.append(raw)
    return DOWN.validate_json(raw)


def polling(ws, pid: str, group: str = "ask") -> None:
    """The player plays the poll's question (or hint), then waits on it (FIX6 #5: a poll is open only once reached)."""
    ws.send_json({"t": "pos", "stanza": "b2", "utt": f"poll.{pid}.{group}.u1", "ms": 100, "state": "playing"})
    ws.send_json({"t": "pos", "stanza": "b2", "utt": f"poll.{pid}.{group}.u1", "ms": 2100, "state": "polling"})


def reply(ws, pid: str, text: str | None = None, pick: str | None = None, via: str = "speech") -> None:
    msg = {"t": "reply", "poll": pid, "via": via}
    if text is not None:
        msg["text"] = text
    if pick is not None:
        msg["pick"] = pick
    ws.send_json(msg)


def started(factory, judge=fake_judge, **kw):
    ws_cm = connect(factory, judge, **kw)
    ws = ws_cm.__enter__()
    ws.send_json(GREET)
    assert recv(ws).t == "ready"
    return ws_cm, ws


# ---------------------------------------------------------------- the four acceptance sequences (§9.2 item 3)

def test_right_first_time_plays_the_right_sentences(polled, caplog):
    caplog.set_level(logging.DEBUG, logger="tutor")
    brain = PollBrain(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", ANSWER)
        res = recv(ws)
        assert (res.t, res.poll, res.outcome, res.play, res.tries) == ("poll.result", "k1", "right", "right", 0)
        assert [u.id for u in res.utts] == ["poll.k1.right.u1"] and res.utts[0].audio == "3f9c0e1d2b4a5c6d7e8f9a0b"
        reply(ws, "k1", ANSWER)  # the poll is over
        assert recv(ws).code == "poll_closed"
    assert ANSWER not in caplog.text  # (session ids are hex: a bare "29" could be one of them)
    assert "poll k1 reply (speech, 3 chars) → right" in caplog.text


def test_wrong_then_hint_then_right(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", "三十")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries, res.utts) == ("wrong", "hint", 1, None)
        polling(ws, "k1", "hint")  # the page played the hint and waits again
        reply(ws, "k1", "29", via="typed")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("right", "right", 1)
        assert [u.id for u in res.utts] == ["poll.k1.right.u1"]


def test_two_wrong_answers_reveal(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", "三十")
        assert recv(ws).play == "hint"
        reply(ws, "k1", "二十八")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("wrong", "reveal", 2)
        assert [u.id for u in res.utts] == ["poll.k1.reveal.u1"]
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})  # late countdown: ignored
        reply(ws, "k1", ANSWER)
        assert recv(ws).code == "poll_closed"


def test_timeout_hint_timeout_reveal(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})
        res = recv(ws)
        assert (res.outcome, res.play, res.tries, res.utts) == ("timeout", "hint", 1, None)
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})  # the same timeout again: ignored
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 2})
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("timeout", "reveal", 2)
        assert [u.id for u in res.utts] == ["poll.k1.reveal.u1"]


def test_wrong_answer_and_timeout_share_one_count(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})
        assert recv(ws).play == "hint"
        reply(ws, "k1", "三十")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("wrong", "reveal", 2)


def test_question_while_polling_is_answered_then_back_to_the_same_poll(polled):
    brain = PollBrain(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "b2.u4", "ms": 99999, "state": "playing"})
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "b2.u4", "ms": 1000, "state": "playing"})  # cut off …
        polling(ws, "k1")  # … but then the poll came: nothing to replay after the question
        reply(ws, "k1", "三十")
        assert recv(ws).play == "hint"
        polling(ws, "k1", "hint")
        reply(ws, "k1", "为什么要代十进去")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries, res.utts) == ("question", "none", 1, None)
        ruling = recv(ws)
        assert (ruling.verdict, ruling.text, ruling.turn) == ("commit", "为什么要代十进去", 1)
        live = recv(ws)
        assert live.t == "live.utt" and live.turn == 1
        end = recv(ws)
        assert (end.t, end.resume, end.turn) == ("turn.end", None, 1)
        ctx = brain.ctxs[-1]
        assert (ctx.poll, ctx.tries, ctx.state) == ("k1", 1, "polling")
        # the page goes back to polling k1 (no replay of the question); the count went on from 1
        ws.send_json({"t": "pos", "stanza": None, "utt": live.utt.id, "ms": 500, "state": "answering"})
        polling(ws, "k1", "hint")
        reply(ws, "k1", "二十八")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("wrong", "reveal", 2)


def test_ask_message_while_polling_also_returns_to_the_poll(polled):
    brain = PollBrain(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        ws.send_json({"t": "ask", "text": "第十项是什么意思", "via": "typed"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).t == "live.utt"
        assert recv(ws).resume is None
        assert brain.ctxs[-1].poll == "k1"
        # once the lesson goes on, questions are about the lesson again
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u1", "ms": 300, "state": "playing"})
        ws.send_json({"t": "ask", "text": "这一步为什么", "via": "typed"})
        assert recv(ws).turn == 2
        assert recv(ws).turn == 2
        end = recv(ws)
        assert end.resume.utt == "b3.u1" and end.turn == 2
        assert brain.ctxs[-1].poll is None


def test_two_polls_timing_out_in_a_row_stop_the_waiting(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        for pid in ("k1", "k2"):
            polling(ws, pid)
            ws.send_json({"t": "poll.timeout", "poll": pid, "n": 1})
            assert recv(ws).play == "hint"
            ws.send_json({"t": "poll.timeout", "poll": pid, "n": 2})
            assert recv(ws).play == "reveal"
        polling(ws, "k3")  # not waited for: revealed at once
        res = recv(ws)
        assert (res.poll, res.outcome, res.play, res.tries) == ("k3", "skipped", "reveal", 0)
        assert [u.id for u in res.utts] == ["poll.k3.reveal.u1"]
        polling(ws, "k3")  # reported again: nothing more
        polling(ws, "k4")
        res = recv(ws)
        assert (res.poll, res.outcome) == ("k4", "skipped")


def test_an_answered_poll_breaks_the_run_of_timeouts(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})
        recv(ws)
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 2})
        recv(ws)
        polling(ws, "k2")
        ws.send_json({"t": "poll.timeout", "poll": "k2", "n": 1})
        recv(ws)
        reply(ws, "k2", pick="A", via="tap")  # answered after a timeout
        assert recv(ws).outcome == "right"
        polling(ws, "k3")
        ws.send_json({"t": "poll.timeout", "poll": "k3", "n": 1})
        res = recv(ws)
        assert (res.poll, res.outcome) == ("k3", "timeout")  # still waited for


# ---------------------------------------------------------------- choice, unclear, odd input

def test_choice_tap_and_spoken_letter_carry_the_pick(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k2")
        reply(ws, "k2", pick="B", via="tap")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries, res.pick) == ("wrong", "hint", 1, "B")
        reply(ws, "k2", "选A")
        res = recv(ws)
        assert (res.outcome, res.play, res.pick) == ("right", "right", "A")
        assert [u.id for u in res.utts] == ["poll.k2.right.u1"]


def test_unclear_does_not_count_and_is_voiced_once_when_the_brain_can(polled):
    with connect(lambda lid: PollBrain(polled, voiced=True)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        for text in ("我觉得应该是吧", "嗯", "  "):
            reply(ws, "k1", text)
            res = recv(ws)
            assert (res.outcome, res.play, res.tries) == ("unclear", "none", 0)
            assert [(u.id, u.say, u.audio) for u in res.utts] == [("poll.k1.unclear.u1", "你能说一下算出来的数吗？",
                                                                    "unclear-voiced")]
        reply(ws, "k1", ANSWER)
        assert recv(ws).tries == 0


def test_unclear_without_a_voice_sends_no_sentence(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", "不太确定")
        res = recv(ws)
        assert (res.outcome, res.utts) == ("unclear", None)
        reply(ws, "k1", via="tap", pick="A")  # an open poll has no options
        assert recv(ws).outcome == "unclear"


def test_unknown_poll_and_broken_judge(polled):
    def broken(poll, text, pick):
        raise ValueError(text)

    with connect(lambda lid: PollBrain(polled), judge=broken) as ws:
        ws.send_json(GREET)
        recv(ws)
        reply(ws, "k9", ANSWER)
        assert recv(ws).code == "unknown_poll"
        ws.send_json({"t": "poll.timeout", "poll": "k9", "n": 1})
        assert recv(ws).code == "unknown_poll"
        polling(ws, "k1")
        reply(ws, "k1", ANSWER)
        assert recv(ws).outcome == "unclear"  # never wrong on a failure


def test_no_answer_leaves_the_server_before_the_poll_is_over(polled, caplog):
    """§3.4: the expected value is in no message (any spelling) until the right / reveal sentences that
    close the poll; and no log line has an answer or a question."""
    caplog.set_level(logging.DEBUG, logger="tutor")
    seen: list[str] = []
    brain = PollBrain(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv_raw(ws, seen)
        polling(ws, "k1")
        reply(ws, "k1", "三十")
        recv_raw(ws, seen)
        reply(ws, "k1", "为什么是第十项")
        for _ in range(4):
            recv_raw(ws, seen)
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 2})
        last = recv_raw(ws, seen)
        assert last.play == "reveal"
    before = "\n".join(seen[:-1])
    for spelling in (ANSWER, '"29"', "W.a10", "expect", "reveal.u1", "right.u1"):
        assert spelling not in before
    assert all(json.loads(s).get("t") != "poll.result" or "key" not in s for s in seen)
    for secret in (ANSWER, "三十", "为什么是第十项"):
        assert secret not in caplog.text


def test_judge_signatures_and_verdict_shapes(polled):
    k1, k2 = polled.polls[0], polled.polls[1]

    def by_key(key, text):
        return "right" if text == key.expect.spoken else "wrong"

    async def async_judge(poll, text, pick=None):
        return {"outcome": "wrong", "pick": "C"}

    def pair(text, *, poll, pick=None, lesson=None):
        return ("question", "Z")

    def odd(poll, text, pick):
        return "maybe"

    run = asyncio.run
    assert run(call_judge(by_key, k1, ANSWER, None)) == ("right", None)
    assert run(call_judge(by_key, k1, "三十", None)) == ("wrong", None)
    assert run(call_judge(async_judge, k2, "C", None)) == ("wrong", "C")
    assert run(call_judge(pair, k2, "为什么", None)) == ("question", None)  # Z is not a letter of the poll
    assert run(call_judge(odd, k1, "x", None)) == ("unclear", None)


def test_stopgap_judge_never_guesses_wrong(polled):
    k1, k2 = polled.polls[0], polled.polls[1]
    assert stopgap_judge(k1, ANSWER, None) == ("right", None)
    assert stopgap_judge(k1, " 29。", None) == ("right", None)
    assert stopgap_judge(k1, "三十", None) == ("unclear", None)
    assert stopgap_judge(k1, "-29", None) == ("unclear", None)  # the minus stays
    assert stopgap_judge(k2, None, "B") == ("wrong", "B")
    assert stopgap_judge(k2, "a", None) == ("right", "A")
    assert stopgap_judge(k2, None, "E") == ("unclear", None)
    assert stopgap_judge(k1.model_copy(update={"key": None}), ANSWER, None) == ("unclear", None)
    assert poll_of("poll.k12.hint.u2") == "k12" and poll_of("b1.u1") is None and poll_of("poll.") is None


def test_default_judge_is_used_when_none_is_given(polled, monkeypatch):
    monkeypatch.setattr(session_mod, "load_judge", lambda: stopgap_judge)
    with connect(lambda lid: PollBrain(polled), judge=None) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", "29", via="typed")
        assert recv(ws).outcome == "right"


def test_poll_sentences_do_not_move_the_resume_point(polled):
    brain = PollBrain(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "b3.u2", "ms": 300, "state": "playing"})
        ws.send_json({"t": "pos", "stanza": "b3", "utt": "poll.k2.ask.u1", "ms": 300, "state": "playing"})
        ws.send_json({"t": "halt", "by": "button", "utt": "poll.k2.ask.u1", "ms": 400})
        ws.send_json({"t": "ask", "text": "等一下这个选项是什么", "via": "typed"})
        assert recv(ws).verdict == "commit"
        assert recv(ws).t == "live.utt"
        end = recv(ws)
        assert end.resume.utt == "b3.u2"  # the poll's sentence is not the lesson's resume point
        assert brain.ctxs[-1].poll is None  # it was not waiting yet


# ---------------------------------------------------------------- turns, joining, tutor.state, notice

class SlowStart:
    """No sentence until released; the sentences say which text they answer."""

    name = "slow-start"

    def __init__(self, lesson):
        self.lesson = lesson
        self.texts: list[str] = []
        self.histories = []
        self.go = asyncio.Event()

    def match(self, text, ctx):
        return "q1"

    async def answer(self, text, ctx):
        self.texts.append(text)
        self.histories.append(list(ctx.history))
        if text.endswith("快一点"):
            yield utt(f"qa.q1.u{len(self.texts)}", "好的。")
            return
        await asyncio.sleep(30)
        yield utt("qa.q1.u9", "不会到这里。")


def test_turns_count_every_commit_and_mark_every_message(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        for n in (1, 2, 3):
            ws.send_json({"t": "ask", "text": f"第{n}个问题是什么", "via": "typed"})
            ruling = recv(ws)
            live = recv(ws)
            end = recv(ws)
            assert (ruling.turn, live.turn, end.turn) == (n, n, n)
        ws.send_json({"t": "ask", "text": "嗯", "via": "speech"})
        ruling = recv(ws)
        assert ruling.verdict == "resume" and ruling.turn is None and "turn" not in json.loads(ruling.model_dump_json())


def test_a_question_before_the_first_sentence_is_joined(polled, caplog):
    caplog.set_level(logging.DEBUG, logger="tutor")
    brain = SlowStart(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "为什么角BED是平面角", "via": "typed"})
        assert recv(ws).turn == 1
        ws.send_json({"t": "halt", "by": "vad", "utt": None, "ms": 0})
        ws.send_json({"t": "ask", "text": "能讲快一点", "via": "speech"})
        ruling = recv(ws)
        assert (ruling.verdict, ruling.text, ruling.turn) == ("commit", "能讲快一点", 2)
        live = recv(ws)
        assert live.turn == 2
        end = recv(ws)
        assert end.turn == 2  # turn 1 was replaced: no turn.end of its own
    assert brain.texts == ["为什么角BED是平面角", "为什么角BED是平面角；能讲快一点"]
    assert brain.histories[1] == []  # the first question is not history: it is being answered now
    assert "为什么角BED" not in caplog.text


def test_no_join_once_a_sentence_went_out_or_after_a_resume(polled):
    brain = SlowStart(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "为什么角BED是平面角", "via": "typed"})
        recv(ws)
        ws.send_json({"t": "resume"})  # the student lets it go
        assert recv(ws).t == "turn.end"
        ws.send_json({"t": "ask", "text": "能讲快一点", "via": "typed"})
        assert recv(ws).turn == 2
        recv(ws)
        recv(ws)
    assert brain.texts[-1] == "能讲快一点"


def test_tutor_state_thinking_speaking_idle(polled, monkeypatch):
    monkeypatch.setattr(session_mod, "THINKING_S", 0.0)

    class Late(PollBrain):
        async def answer(self, text, ctx):
            await asyncio.sleep(0.2)
            async for u in super().answer(text, ctx):
                yield u

    with connect(lambda lid: Late(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "这一步为什么", "via": "typed"})
        got = [recv(ws) for _ in range(6)]
        assert [m.t if m.t != "tutor.state" else m.state for m in got] == [
            "ruling", "thinking", "speaking", "live.utt", "idle", "turn.end"]


def test_tutor_state_is_quiet_for_an_instant_answer(polled):
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "这一步为什么", "via": "typed"})
        assert [recv(ws).t for _ in range(3)] == ["ruling", "live.utt", "turn.end"]


def test_halt_while_thinking_goes_idle(polled, monkeypatch):
    monkeypatch.setattr(session_mod, "THINKING_S", 0.0)
    brain = SlowStart(polled)
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "为什么角BED是平面角", "via": "typed"})
        assert recv(ws).t == "ruling"
        assert recv(ws).state == "thinking"
        ws.send_json({"t": "halt", "by": "button", "utt": None, "ms": 0})
        assert recv(ws).state == "idle"


def test_notices_have_fixed_texts(polled):
    class Noticing(PollBrain):
        def match(self, text, ctx):
            return "_live"

        async def answer(self, text, ctx):
            yield Notice(t="notice", code="vet_cut", text=f"学生问了：{text}")  # a careless brain
            yield utt("qa._fallback.u1", "这个问题我先记下，我们接着往下讲。")

    with connect(lambda lid: Noticing(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "秘密的问题是什么", "via": "typed"})
        got = [recv(ws) for _ in range(4)]
        assert [m.t for m in got] == ["ruling", "notice", "live.utt", "notice"]
        assert (got[1].code, got[1].text) == ("vet_cut", session_mod.NOTICE_TEXT["vet_cut"])
        assert got[3].code == "model_fallback" and "秘密" not in got[3].text
        assert recv(ws).t == "turn.end"
    assert all(len(t) <= 80 for t in session_mod.NOTICE_TEXT.values())


def test_tts_silent_notice_when_the_answer_voice_goes_down(polled):
    class Tts:
        degraded = False

        async def synthesize(self, say):  # pragma: no cover - never called
            raise AssertionError

    tts = Tts()

    class Voiced(PollBrain):
        pass

    brain = Voiced(polled)
    brain.tts = tts
    with connect(lambda lid: brain) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "ask", "text": "第一个问题是什么", "via": "typed"})
        assert [recv(ws).t for _ in range(3)] == ["ruling", "live.utt", "turn.end"]
        tts.degraded = True
        for _ in range(2):  # once per outage
            ws.send_json({"t": "ask", "text": "第二个问题是什么", "via": "typed"})
            got = [recv(ws).t for _ in range(3)]
            if "notice" in got:
                assert got == ["ruling", "live.utt", "notice"] and recv(ws).t == "turn.end"
            else:
                assert got == ["ruling", "live.utt", "turn.end"]


# ---------------------------------------------------------------- ASR hotwords

class HintedStt:
    name = "fake:hinted"

    def __init__(self, text: str | Exception):
        self.text = text
        self.hotwords = None

    async def transcribe(self, audio, mime, *, language="zh", words=False, hotwords=()):
        self.hotwords = list(hotwords)
        if isinstance(self.text, Exception):
            raise self.text
        return SttResult(text=self.text)


def utter(ws, audio: bytes, uid: str = "u1") -> None:
    ws.send_json({"t": "utter", "id": uid, "mime": "audio/wav", "rate": 16000, "ms": 1200, "bytes": len(audio)})
    ws.send_bytes(audio)


@pytest.fixture(scope="module")
def p03(lesson) -> Lesson:
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    return Lesson.model_validate_json((root / "fixtures/golden/p03.lesson.json").read_text("utf-8"))


def test_hotwords_come_from_the_lesson_never_from_an_answer(polled, p03):
    words = hotwords(p03)
    assert {"导数", "单调区间", "极值", "定义域"} <= set(words) and len(words) <= 40
    assert hotwords(polled)[:3] == ["四棱锥", "棱锥", "二面角"]
    term = polled.polls[0].model_copy(update={"key": PollKey(expect=value("x", "二面角"))})
    assert "二面角" not in hotwords(polled.model_copy(update={"polls": [term]}))  # an answer is never a hotword
    assert hotword_prompt(["导数", "极值"]) == "术语：导数、极值" and hotword_prompt([]) == ""
    assert len(hotword_prompt(["单调区间"] * 100)) <= 180


def test_term_fixes_apply_only_where_the_lesson_lacks_the_misheard_word(polled, p03):
    fixes = term_fixes(p03)
    assert ("倒数", "导数") in fixes
    assert fix_terms("这个倒数为什么是零", fixes) == "这个导数为什么是零"
    assert ("倒函数", "导函数") not in fixes  # p03 says 导数, never 导函数
    assert ("倒数", "导数") not in term_fixes(polled)  # p01 has no 导数: 倒数 stays what it is
    reciprocal = p03.model_copy(update={"title": p03.title + "（倒数）"})
    assert ("倒数", "导数") not in term_fixes(reciprocal)


def test_session_passes_hotwords_and_fixes_the_transcript(p03):
    stt = HintedStt("为什么倒数等于零")
    with connect(lambda lid: EchoBrain(p03), stt=lambda: stt) as ws:
        ws.send_json({**GREET, "caps": {**GREET["caps"], "asr": "server"}})
        recv(ws)
        utter(ws, wav_silence(800))
        final = recv(ws)
        assert final.text == "为什么导数等于零"
        assert "导数" in stt.hotwords
        ws.send_json({"t": "ask", "text": "倒数为什么是负的", "via": "speech"})  # Web Speech text too
        assert recv(ws).text == "导数为什么是负的"
        assert [recv(ws).t for _ in range(2)] == ["live.utt", "turn.end"]
        ws.send_json({"t": "ask", "text": "倒数为什么是负的", "via": "typed"})  # typed text is the student's own
        assert recv(ws).text == "倒数为什么是负的"
    assert takes_hotwords(stt) and not takes_hotwords(object())


def test_failing_recogniser_notices_once(p03):
    from tutor.providers import ProviderError

    stt = HintedStt(ProviderError("timeout", "识别超时", status=None, detail="t"))
    with connect(lambda lid: EchoBrain(p03), stt=lambda: stt) as ws:
        ws.send_json({**GREET, "caps": {**GREET["caps"], "asr": "server"}})
        recv(ws)
        utter(ws, wav_silence(300))
        assert recv(ws).code == "asr_failed"
        got = recv(ws)
        assert (got.t, got.code) == ("notice", "stt_degraded")
        utter(ws, wav_silence(300), uid="u2")
        assert recv(ws).code == "asr_failed"
        ws.send_json({"t": "ask", "text": "导数是什么意思", "via": "typed"})
        assert recv(ws).t == "ruling"  # no second notice in between


def test_openai_recogniser_sends_the_hotwords_as_prompt(p03, provider_mock):
    provider_mock.cfg.transcript = "导数为什么是零"
    conn = ResolvedConnection(id="m", name="mock", kind="openai", base_url=provider_mock.openai_base, api_key=KEY)
    stt = make_stt(conn, RoleBinding(connection="m", model="whisper-1"))
    assert takes_hotwords(stt)
    res = asyncio.run(stt.transcribe(wav_silence(800), "audio/wav", hotwords=hotwords(p03)))
    assert res.text == "导数为什么是零"
    sent = provider_mock.cfg.log[-1]["body"]
    assert sent["prompt"].startswith("术语：") and "导数" in sent["prompt"]
    asyncio.run(stt.transcribe(wav_silence(800), "audio/wav"))
    assert "prompt" not in provider_mock.cfg.log[-1]["body"]


def test_with_the_real_judge_when_it_is_there(polled):
    """WP6-C's ``tutor.live.judge`` (loaded by default): spoken numbers, a question, a pass, a tap."""
    pytest.importorskip("tutor.live.judge")
    with connect(lambda lid: PollBrain(polled), judge=None) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k1", "为什么要代十")
        assert recv(ws).outcome == "question"
        assert [recv(ws).t for _ in range(3)] == ["ruling", "live.utt", "turn.end"]
        polling(ws, "k1")
        reply(ws, "k1", "不知道")
        res = recv(ws)
        assert (res.outcome, res.play, res.tries) == ("wrong", "hint", 1)
        reply(ws, "k1", "a十等于二十九")
        res = recv(ws)
        assert (res.outcome, res.play) == ("right", "right")
        polling(ws, "k2")
        reply(ws, "k2", "选C")
        res = recv(ws)
        assert (res.outcome, res.pick) == ("wrong", "C")
        reply(ws, "k2", pick="A", via="tap")
        res = recv(ws)
        assert (res.outcome, res.pick, res.tries) == ("right", "A", 1)


# ---------------------------------------------------------------- FIX6 #5: no poll is answered before it is reached


def test_a_poll_not_reached_reveals_nothing(polled):
    """Right after greet, with no position (or only a fake ``polling`` for a later poll), replies and timeouts are
    refused: two wrong picks or two timeouts would otherwise hand out the reveal before the question is asked."""
    seen: list[str] = []
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv_raw(ws, seen)
        reply(ws, "k2", pick="B", via="tap")
        assert recv_raw(ws, seen).code == "poll_not_open"
        reply(ws, "k2", pick="C", via="tap")
        assert recv_raw(ws, seen).code == "poll_not_open"
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 1})
        assert recv_raw(ws, seen).code == "poll_not_open"
        ws.send_json({"t": "poll.timeout", "poll": "k1", "n": 2})
        assert recv_raw(ws, seen).code == "poll_not_open"
        # a fake "polling" for a later poll, its question never played and its stanza never reached
        ws.send_json({"t": "pos", "stanza": "b4", "utt": "poll.k3.ask.u1", "ms": 2100, "state": "polling"})
        reply(ws, "k3", "三十")
        assert recv_raw(ws, seen).code == "poll_not_open"
        reply(ws, "k3", "二十八")
        assert recv_raw(ws, seen).code == "poll_not_open"
    assert not any('"poll.result"' in m for m in seen)
    assert not any(ANSWER in m or "正确的是" in m for m in seen)


def test_a_poll_opens_once_its_stanza_has_been_heard(polled, lesson):
    """The player reports the last sentence of the ``after`` stanza, then waits: the poll is open."""
    last = next(st for st in lesson.stanzas if st.id == "b2").utts[-1]
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        ws.send_json({"t": "pos", "stanza": "b2", "utt": last.id, "ms": last.dur, "state": "playing"})
        ws.send_json({"t": "pos", "stanza": "b2", "utt": "poll.k1.ask.u1", "ms": 2100, "state": "polling"})
        reply(ws, "k1", ANSWER)
        r = recv(ws)
        assert (r.t, r.outcome, r.play) == ("poll.result", "right", "right")


def test_only_the_poll_being_waited_on_takes_replies(polled):
    """k1 waits: a reply for k2 (not reached) is refused, k1 still works."""
    with connect(lambda lid: PollBrain(polled)) as ws:
        ws.send_json(GREET)
        recv(ws)
        polling(ws, "k1")
        reply(ws, "k2", pick="A", via="tap")
        assert recv(ws).code == "poll_not_open"
        reply(ws, "k1", ANSWER)
        assert recv(ws).outcome == "right"
