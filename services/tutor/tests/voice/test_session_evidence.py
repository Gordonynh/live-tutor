"""WP10-A: the lesson session records evidence (docs/V10-ARCH.md §3, §9.2 items 1, 2, 7).

A sample lesson with a read stanza and two polls is played by a script: the read stanza skipped, 1.25×, two questions,
the first poll right at once, the second wrong twice, one jump back. Then: exactly 1 study, 2 asks (stanza and kind),
2 checks (1.0 and 0.0), 1 play (1 replay, read skipped, rate 1.25); the same messages again on a new connection add
nothing. With a failing sink, a full queue or a read-only database the session's messages are the same as without a
sink, and the hooks cost ≤ 2 ms at the 95th percentile.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import (EvidenceTopic, LearnerCreate, LearnerPatch, LearnerSettings, Lesson, Poll, PollKey, PollOpt,
                       PollValue, Stanza, Utt)
from tutor.learner.db import LearnerDB
from tutor.learner.evidence import QuestionInfo
from tutor.learner.learners import LearnerService
from tutor.learner.sink import EvidenceSink
from tutor.tts import interp_times
from tutor.voice import EchoBrain, create_router
from tutor.voice import session as session_mod

CHAT = "s0123456789ab"
WORDS = "为什么要作这条辅助线"


def utt(uid: str, say: str) -> Utt:
    times, dur = interp_times(say)
    return Utt(id=uid, say=say, audio=None, dur=dur, timing="interp", times=times, ops=[])


def val(exact: str) -> PollValue:
    return PollValue(kind="scalar", exact=exact, latex=exact, spoken=exact)


@pytest.fixture(scope="module")
def sample(lesson) -> Lesson:
    """p01 with the reading stanza b0 in front and two polls: k1 (open, after b2), k2 (choice, after b3)."""
    b0 = Stanza(id="b0", title="读题", utts=[utt("b0.u1", "我们先把题目读一遍。")])
    k1 = Poll(id="k1", after="b2", kind="open", wait_ms=30000, ask=[utt("poll.k1.ask.u1", "第十项是多少？")],
              hint=[utt("poll.k1.hint.u1", "代进通项公式。")], right=[utt("poll.k1.right.u1", "对。")],
              reveal=[utt("poll.k1.reveal.u1", "答案是那个数。")], key=PollKey(expect=val("29")))
    opts = {"A": val("3"), "B": val("-3"), "C": val("1/3")}
    k2 = Poll(id="k2", after="b3", kind="choice", wait_ms=30000, ask=[utt("poll.k2.ask.u1", "选哪个？")],
              hint=[utt("poll.k2.hint.u1", "看符号。")], opts=[PollOpt(letter=k, tex=v.latex, spoken=v.spoken)
                                                             for k, v in opts.items()],
              right=[utt("poll.k2.right.u1", "选对了。")], reveal=[utt("poll.k2.reveal.u1", "是 A。")],
              key=PollKey(expect=opts["A"], letter="A", opts=opts))
    return lesson.model_copy(update={"stanzas": [b0, *lesson.stanzas], "polls": [k1, k2]})


class Verdict:
    def __init__(self, outcome, pick=None):
        self.outcome, self.pick = outcome, pick


def judge(poll, text, pick):
    if pick:
        return Verdict("right" if pick == poll.key.letter else "wrong", pick)
    return Verdict("right" if (text or "").strip() == poll.key.expect.exact else "wrong")


class Lookup:
    """The library stand-in: the chat session's question 7 with two topics."""

    def chat_question(self, chat):
        return 7 if chat == CHAT else None

    def find(self, *, question_id=None, lesson_id=None):
        if question_id != 7:
            return QuestionInfo()
        return QuestionInfo(question_id=7, subject="math", topics=(EvidenceTopic(topic_id="math.seq.arith", weight=1),
                                                                   EvidenceTopic(topic_id="math.seq", weight=0.5)))


def pos(ws, utt_id: str, ms: int, state: str = "playing", stanza: str | None = None, rate: float | None = 1.25):
    msg = {"t": "pos", "stanza": stanza or utt_id.split(".")[0], "utt": utt_id, "ms": ms, "state": state}
    if rate is not None:
        msg["rate"] = rate
    ws.send_json(msg)


def until(ws, seen: list[str], t: str) -> None:
    while True:
        raw = ws.receive_text()
        seen.append(raw)
        if f'"t":"{t}"' in raw:
            return


def play_through(ws, lesson: Lesson, stanza: str) -> None:
    st = next(s for s in lesson.stanzas if s.id == stanza)
    for u in st.utts:
        pos(ws, u.id, 0)
        pos(ws, u.id, u.dur)


def script(client: TestClient, lesson: Lesson, learner: str | None = None) -> list[str]:
    """The scripted lesson; returns every message the server sent, the session id masked."""
    seen: list[str] = []
    greet = {"t": "greet", "lesson_id": "p01", "chat": CHAT,
             "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}}
    if learner:
        greet["learner"] = learner
    with client.websocket_connect("/ws/session") as ws:
        ws.send_json(greet)
        until(ws, seen, "ready")
        play_through(ws, lesson, "b1")  # b0 (the reading) skipped
        pos(ws, "b2.u1", 500)
        ws.send_json({"t": "typed", "text": WORDS})  # question 1, in b2
        until(ws, seen, "turn.end")
        play_through(ws, lesson, "b2")
        pos(ws, "poll.k1.ask.u1", 100, stanza="b2")
        pos(ws, "poll.k1.ask.u1", 1500, "polling", stanza="b2")
        ws.send_json({"t": "reply", "poll": "k1", "text": "29", "via": "typed"})  # right at once
        until(ws, seen, "poll.result")
        play_through(ws, lesson, "b3")
        pos(ws, "b3.u2", 300)
        ws.send_json({"t": "ask", "text": "这个角怎么找", "via": "speech"})  # question 2, in b3
        until(ws, seen, "turn.end")
        play_through(ws, lesson, "b2")  # back one stanza: a replay
        play_through(ws, lesson, "b3")
        pos(ws, "poll.k2.ask.u1", 100, stanza="b3")
        pos(ws, "poll.k2.ask.u1", 1500, "polling", stanza="b3")
        ws.send_json({"t": "reply", "poll": "k2", "pick": "B", "via": "typed"})
        until(ws, seen, "poll.result")
        pos(ws, "poll.k2.hint.u1", 1500, "polling", stanza="b3")
        ws.send_json({"t": "reply", "poll": "k2", "pick": "C", "via": "typed"})  # wrong twice: reveal
        until(ws, seen, "poll.result")
        play_through(ws, lesson, "b4")
    return [re.sub(r'"session":"[0-9a-f]+"', '"session":"-"', m) for m in seen]


def app_with(lesson: Lesson, sink=None) -> TestClient:
    app = FastAPI()
    app.include_router(create_router(lambda lid: EchoBrain(lesson), judge=judge, learner_sink=sink))
    return TestClient(app)


@pytest.fixture
def service(tmp_path) -> LearnerService:
    return LearnerService(LearnerDB(tmp_path / "learner.db"), Lookup())


def rows(service: LearnerService) -> list[sqlite3.Row]:
    with service.db.connect() as conn:
        return conn.execute("SELECT * FROM evidence ORDER BY seq").fetchall()


def test_a_scripted_lesson_leaves_exactly_its_evidence(sample, service, caplog):
    caplog.set_level(logging.DEBUG)
    sink = EvidenceSink(service)
    client = app_with(sample, sink)
    script(client, sample)
    assert sink.flush()
    got = rows(service)
    kinds = [r["kind"] for r in got]
    assert sorted(kinds) == ["ask", "ask", "check", "check", "play", "study"]
    lid = service.default_id()
    assert {r["learner_id"] for r in got} == {lid}
    assert {r["question_id"] for r in got} == {7} and {r["session_id"] for r in got} == {CHAT}
    asks = [r for r in got if r["kind"] == "ask"]
    assert [(r["ref"], r["stanza"], r["stanza_kind"]) for r in asks] == [("1", "b2", "solve"), ("2", "b3", "solve")]
    assert asks[0]["words"] == WORDS
    checks = {r["poll_id"]: r for r in got if r["kind"] == "check"}
    assert (checks["k1"]["outcome"], checks["k1"]["quality"]) == ("right", 1.0)
    assert (checks["k2"]["outcome"], checks["k2"]["quality"]) == ("reveal", 0.0)
    play = service.evidence_page(lid, kind="play")[0][0]
    assert (play.replays, play.read_skipped, play.rate, play.finished) == (1, True, 1.25, True)
    assert play.skipped == ["b0"] and play.furthest == "b4" and play.listen_ms > 0
    with service.db.connect() as conn:  # the topic snapshot, per row
        assert conn.execute("SELECT COUNT(*) FROM evidence_topic").fetchone()[0] == 2 * len(got)
    # the same messages again on a new connection (the page reconnected): nothing new
    script(client, sample)
    assert sink.flush()
    assert len(rows(service)) == len(got)
    assert WORDS not in caplog.text and "这个角怎么找" not in caplog.text
    assert oct(os.stat(service.db.path).st_mode & 0o777) == "0o600"


def test_words_off_and_paused(sample, service):
    sink = EvidenceSink(service, reuse_s=0)
    client = app_with(sample, sink)
    lid = service.default_id()
    service.patch(lid, LearnerPatch(settings=LearnerSettings(keep_words=False)))
    script(client, sample)
    assert sink.flush()
    assert [r["words"] for r in rows(service) if r["kind"] == "ask"] == [None, None]
    n = len(rows(service))
    service.patch(lid, LearnerPatch(settings=LearnerSettings(paused=True)))
    script(client, sample)
    assert sink.flush()
    assert len(rows(service)) == n and sink.stats["paused"] == 6


def test_the_learner_of_greet(sample, service):
    lid = service.create(LearnerCreate(name="小明")).id
    sink = EvidenceSink(service)
    script(app_with(sample, sink), sample, learner=lid)
    script(app_with(sample, sink), sample, learner="lr000000000000")  # unknown: the default learner
    assert sink.flush()
    by = {}
    for r in rows(service):
        by[r["learner_id"]] = by.get(r["learner_id"], 0) + 1
    assert by == {lid: 6, service.default_id(): 6}


# ---------------------------------------------------------------- failures never reach the lesson (§9.2 item 2)

class Broken:
    """A service whose writes fail."""

    def __init__(self, inner):
        self.inner = inner
        self.lookup = inner.lookup

    def resolve(self, lid):
        return self.inner.resolve(lid)

    def settings(self, lid):
        return self.inner.settings(lid)

    def write(self, items):
        raise sqlite3.OperationalError("disk I/O error")


def timed(monkeypatch) -> list[float]:
    spent: list[float] = []
    for name in ("_learn_study", "_learn_pos", "_learn_ask", "_learn_check", "_learn_play"):
        orig = getattr(session_mod.Session, name)

        def wrap(self, *a, _orig=orig, **k):
            t0 = time.perf_counter()
            try:
                return _orig(self, *a, **k)
            finally:
                spent.append((time.perf_counter() - t0) * 1000)

        monkeypatch.setattr(session_mod.Session, name, wrap)
    return spent


@pytest.mark.parametrize("case", ["raises", "full", "readonly"])
def test_a_failing_sink_changes_no_message(sample, service, tmp_path, monkeypatch, case, caplog):
    baseline = script(app_with(sample, None), sample)
    if case == "raises":
        sink = EvidenceSink(Broken(service))
    elif case == "full":
        sink = EvidenceSink(service, maxsize=1)
    else:
        service.db.ensure()
        os.chmod(service.db.path, 0o400)
        sink = EvidenceSink(service)
    spent = timed(monkeypatch)
    try:
        got = script(app_with(sample, sink), sample)
        sink.flush()
    finally:
        os.chmod(service.db.path, 0o600) if service.db.path.exists() else None
    assert got == baseline
    if case == "full":
        assert sink.stats["dropped"] > 0
    else:
        assert sink.stats["failed"] > 0 and "write failed" in caplog.text
    spent.sort()
    assert spent and spent[int(len(spent) * 0.95)] <= 2.0
