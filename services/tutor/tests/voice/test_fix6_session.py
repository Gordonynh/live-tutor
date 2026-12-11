"""FIX6 (docs/handoff/FIX6.md): the session of a lesson still being prepared judges its polls (#2), and a prepared
qa branch never states the answer of a poll the student has not finished (#1)."""

from __future__ import annotations

import asyncio
import functools
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from boardscript import compile as bs_compile
from contracts import AnchorIndex, KernelResult, Lesson, LessonState
from tutor.live.chain import FALLBACK, LiveBrain, brain_factory
from tutor.prep.store import LessonStore
from tutor.voice import create_router
from tutor.voice.brain import AskContext

from .test_v06_session import ANSWER, GREET, choice_poll, fake_judge, open_poll, polling, recv, reply

ROOT = Path(__file__).resolve().parents[4]


class _Kernel:
    """The golden p03 kernel result for every scene (the p03-poll sample has p03's model layer)."""

    def __init__(self) -> None:
        self.result = KernelResult.model_validate(json.loads((ROOT / "fixtures/golden/p03.kernel.json").read_text("utf-8")))

    def evaluate(self, scene):
        return self.result


@functools.cache
def _p03poll() -> Lesson:
    """The hand-written p03-poll sample compiled (server copy: keys, right / reveal sentences)."""
    src = (ROOT / "fixtures/scripts/p03-poll.bs").read_text("utf-8")
    anchors = AnchorIndex.model_validate(json.loads((ROOT / "fixtures/golden/d3.index.json").read_text("utf-8")))
    return bs_compile(src, _Kernel(), anchors)


def _session(factory):
    app = FastAPI()
    app.include_router(create_router(factory, judge=fake_judge))
    return TestClient(app).websocket_connect("/ws/session")


def test_a_streamed_lesson_judges_its_polls_before_it_is_ready(tmp_path, lesson):
    """The store holds the server copy of what has been pushed; the session greets it while it is still being
    prepared and picks up the poll that a later push brings (acceptance 7: polls are never skipped because the
    lesson is not ready yet)."""
    store = LessonStore(tmp_path)
    lid = "lstream0000000001"
    store.publish(LessonState(id=lid, status="script"))
    first = lesson.model_copy(update={"id": lid, "stanzas": lesson.stanzas[:2], "qas": [], "polls": []})
    store.partial(lid, first)
    factory = brain_factory(store.lesson, None, tmp_path, tts=None)
    with _session(factory) as ws:
        ws.send_json({**GREET, "lesson_id": lid})
        r = recv(ws)
        assert r.t == "ready"
        # the next push: b3 and the poll after b2
        store.partial(lid, lesson.model_copy(update={"id": lid, "stanzas": lesson.stanzas[:3], "qas": [],
                                                    "polls": [open_poll("k1", "b2")]}))
        polling(ws, "k1")
        reply(ws, "k1", ANSWER)
        got = recv(ws)
        assert (got.t, got.outcome, got.play) == ("poll.result", "right", "right")
        # a later push with a choice poll: still judged
        store.partial(lid, lesson.model_copy(update={"id": lid, "stanzas": lesson.stanzas[:4], "qas": [],
                                                    "polls": [open_poll("k1", "b2"), choice_poll("k2", "b3")]}))
        polling(ws, "k2")
        reply(ws, "k2", pick="B", via="tap")
        assert recv(ws).outcome == "wrong"
    store.partial(lid, None)
    assert store.lesson(lid) is None  # the job ended without a ready lesson: nothing left in memory


def test_an_unknown_lesson_is_still_not_found(tmp_path):
    store = LessonStore(tmp_path)
    factory = brain_factory(store.lesson, None, tmp_path, tts=None)
    with _session(factory) as ws:
        ws.send_json({**GREET, "lesson_id": "lnothere00000001"})
        assert recv(ws).code == "lesson_not_found"


# ---------------------------------------------------------------- #1: prepared branches and pending polls


def _brain() -> LiveBrain:
    return LiveBrain(_p03poll(), None, None)


def _ask(brain: LiveBrain, text: str, **ctx) -> tuple[str, list[str]]:
    c = AskContext(session="s", lesson_id="p03-poll", via="typed", **ctx)

    async def run() -> list[str]:
        return [u.say async for u in brain.answer(text, c)]

    return brain.match(text, c), asyncio.run(run())


def test_a_branch_never_says_the_answer_of_the_poll_being_answered():
    """「零点怎么求」 while k1 (the smaller root, -1) waits: only the way in is played, not 「x 等于负一」."""
    brain = _brain()
    qa, said = _ask(brain, "零点怎么求", stanza="b2", poll="k1")
    assert qa == "q3"
    assert said and all("负一" not in s for s in said)
    # once k1 is closed the whole branch plays
    qa, said = _ask(brain, "零点怎么求", stanza="b3", closed=("k1",))
    assert any("负一" in s for s in said)


def test_a_branch_that_is_all_answer_falls_back():
    """「减区间是什么」 before k1 / k2 are over: q7's first sentence already says k1's answer: the fallback plays."""
    brain = _brain()
    qa, said = _ask(brain, "减区间是什么", stanza="b2", poll="k1")
    assert qa == FALLBACK
    assert all("负一" not in s for s in said)
    # at k2 (k1 closed) the way in plays, never 「减区间是负一到一」
    qa, said = _ask(brain, "减区间是什么", stanza="b3", poll="k2", closed=("k1",))
    assert qa == "q7" and said and all("负一到一" not in s for s in said)


def test_a_branch_before_the_poll_is_asked_is_guarded_too():
    """Asked in b1, before k1 is asked: k1 is pending (its stanza is ahead), so q3 is cut there as well."""
    _, said = _ask(_brain(), "零点怎么求", stanza="b1")
    assert all("负一" not in s for s in said)


# ---------------------------------------------------------------- #4: the page copy comes back as polls close


def test_the_page_copy_gives_a_closed_polls_labels_back_to_its_session(tmp_path):
    """``GET /api/lessons/{id}`` trims k1's -1 from the graph; with ``?session=`` of a session that has closed k1 the
    labels come back (k2's answer stays trimmed); an unknown session gets the plain copy."""
    from boardscript.poll import answer_leaks
    from tutor.api.routes import build_router

    server = _p03poll()
    lid = "p03-poll"
    (tmp_path / lid).mkdir()
    (tmp_path / lid / "lesson.json").write_text(server.model_dump_json(), encoding="utf-8")
    store = LessonStore(tmp_path)
    app = FastAPI()
    app.include_router(build_router(lambda: None, store, lesson_ttl_days=0))
    app.include_router(create_router(brain_factory(store.lesson, None, tmp_path, tts=None), judge=fake_judge))
    with TestClient(app) as client:
        def xtex(params: dict) -> str:
            got = client.get(f"/api/lessons/{lid}", params=params).json()["lesson"]
            assert answer_leaks(got, server, closed=closed_now) == []
            return got["figs"]["G"]["pts"]["A"]["xtex"]

        closed_now: tuple[str, ...] = ()
        assert xtex({}) == ""
        with client.websocket_connect("/ws/session") as ws:
            ws.send_json({**GREET, "lesson_id": lid})
            sid = recv(ws).session
            assert xtex({"session": sid}) == ""  # nothing closed yet
            last = server.stanzas[1].utts[-1]
            ws.send_json({"t": "pos", "stanza": "b2", "utt": last.id, "ms": last.dur, "state": "playing"})
            ws.send_json({"t": "pos", "stanza": "b2", "utt": "poll.k1.ask.u1", "ms": 2000, "state": "polling"})
            reply(ws, "k1", "负一")
            assert recv(ws).outcome == "right"
            closed_now = ("k1",)
            assert xtex({"session": sid}) == "-1"
            closed_now = ()
            assert xtex({"session": "nobody"}) == ""
        assert xtex({"session": sid}) == ""  # the socket closed: the session is gone
