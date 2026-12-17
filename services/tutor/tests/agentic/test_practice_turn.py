"""WP14-3a (docs/V14-ARCH.md §4.2, §4.3, §5.4, §6, §8.3, §9.2): the practice turn on the turn runtime.

The model is scripted (``tutor.testing.agent_script.FakeChatClient``), answering by the pipeline's fixed phrases
(「这一步是出题探索 / 出题规划 / 写一道题 / 修题 / 题目追问」). The library is a real ``library.db`` (WP14-0's
migrations), the sessions a real ``sessions.db``; grading is the real ``judging.CheckGrader``.

* SSE order: ``turn → stage(exploring) → tool → para → stage(planning) → stage(quizzing) → (progress, card)×n →
  card×n (the same messages, now with their library ids) → card{practice_set} → result → done``;
* no answer before grading: every event, every message's ``extra_json`` and the session routes are free of the
  answers, explanations and ``verify``; the answers are in ``secret_json`` and ``gen_keys``;
* answering: 0 model calls, the card carries the answer once graded, evidence with origin practice; an open answer
  goes to the ``task`` model once and writes no evidence;
* follow-up: before grading no answer in the model's context and a reply stating the answer becomes ``key_leak``;
  after grading the context has the reference answer;
* limits: over the daily cap no request; the batch's call budget and the turn's time each end the turn ``budget``
  with the questions already shown stored; logs carry no topic, question or answer text;
* the session routes: a practice session's status is ``practice`` and its default title 「练习」.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Cost, PracticeRequest, QuizReply, TurnCreate
from tutor.agentic import judging
from tutor.agentic.keyguard import KEY_LEAK_SAY
from tutor.agentic.runtime.agentic.client import set_client_factory
from tutor.agentic.session_store import AgentSessionStore
from tutor.agentic.tools.start_lesson import AgentDeps, env_factory
from tutor.agentic.turns import CAP_TEXT, ModelTarget, TurnHub
from tutor.library import generated
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore
from tutor.sessions.store import SessionStore
from tutor.testing.agent_script import AgentScript, Call, FakeChatClient, Round, events as round_events

TOPIC = "等差数列TOPIC七七"
STEM_1 = "已知等差数列 $a_3=5$，$a_7=13$，则 $S_9$ 等于多少？"
STEM_2 = "等差数列 $1, 3, 5, \\dots$ 中，第 $n$ 项除以 $7$ 的值在 $n=19$ 时是 ____。"
EXPL_1 = "SECRETEXPL一：公差为二，首项为一"
EXPL_2 = "SECRETEXPL二：第十九项是三十七"
VERIFY_1 = "9*(1+17)/2=81"
ANSWER_2 = "\\frac{37}{7}"
SECRETS = (EXPL_1, EXPL_2, VERIFY_1, ANSWER_2, "37/7")

PLAN_2 = json.dumps({"analysis": "一道选择、一道填空", "templates": [
    {"question_id": "q_1", "topic": "等差数列求和", "question_type": "choice", "difficulty": "medium"},
    {"question_id": "q_2", "topic": "等差数列通项", "question_type": "fill_in_blank", "difficulty": "easy"},
]}, ensure_ascii=False)
PLAN_OPEN = json.dumps({"analysis": "一道解答", "templates": [
    {"question_id": "q_1", "topic": "等差数列的证明", "question_type": "written", "difficulty": "hard"},
]}, ensure_ascii=False)
Q_CHOICE = json.dumps({"question_type": "choice", "question": STEM_1,
                       "options": {"A": "72", "B": "81", "C": "90", "D": "99"}, "correct_answer": "B",
                       "explanation": EXPL_1, "verify": VERIFY_1}, ensure_ascii=False)
Q_BLANK = json.dumps({"question_type": "fill_in_blank", "question": STEM_2, "correct_answer": ANSWER_2,
                      "explanation": EXPL_2}, ensure_ascii=False)
Q_OPEN = json.dumps({"question_type": "written", "question": "证明：若数列满足 $a_{n+1}-a_n=2$，则它是等差数列，并写出理由。",
                     "correct_answer": "OPENKEY由定义相邻两项之差为常数", "explanation": "OPENEXPL按定义证明"},
                    ensure_ascii=False)


class UsageFirstClient(FakeChatClient):
    """Reports a call's usage when the usage event goes out, as the real providers do (``FakeChatClient`` reports it
    after ``finish``, which a labeled step that stops reading at ``finish`` never reaches)."""

    async def stream_events(self, req: Any):
        r = self._round(req)
        for event in round_events(r, self.script, chunk=self.chunk):
            if event.kind == "usage" and req.on_usage is not None:
                req.on_usage(r.counts())
            yield event


class Model:
    """Scripted rounds by the pipeline's fixed phrases; counts the calls of each kind."""

    def __init__(self, *, plan: str = PLAN_2, questions: tuple[str, ...] = (Q_CHOICE, Q_BLANK),
                 followup: str = "先想想公差是多少。", on_question: Any = None) -> None:
        self.plan, self.questions, self.followup, self.on_question = plan, questions, followup, on_question
        self.counts: dict[str, int] = {}
        self.requests: list[Any] = []
        self.client = UsageFirstClient(AgentScript(self.answer))

    def answer(self, req: Any) -> Round:
        system = req.system or ""
        self.requests.append(req)
        if "出题探索" in system:
            kind = "explore"
        elif "出题规划" in system:
            kind = "plan"
        elif "写一道题" in system:
            kind = "question"
        elif "修题" in system:
            kind = "repair"
        elif "题目追问" in system:
            kind = "followup"
        else:
            kind = "other"
        n = self.counts[kind] = self.counts.get(kind, 0) + 1
        if kind == "explore":
            if n == 1:
                return Round(text="``TOOL``\n先查一下题库。", calls=(Call("library_questions", {"topic": "等差数列"}),))
            return Round(text="``FINISH``\n好的，这组题练等差数列，侧重求和。")
        if kind == "plan":
            return Round(text="``PLAN``\n" + self.plan)
        if kind == "question":
            if self.on_question is not None:
                self.on_question(n)
            return Round(text="``FINISH``\n" + self.questions[min(n, len(self.questions)) - 1])
        if kind == "repair":
            return Round(text="``FINISH``\n" + self.questions[0])
        if kind == "followup":
            return Round(text=self.followup)
        return Round(text="好的。")

    @property
    def calls(self) -> int:
        return sum(self.counts.values())

    def user_text(self, kind_phrase: str) -> str:
        return "\n".join(m.text for r in self.requests if kind_phrase in (r.system or "") for m in r.messages)


class FakeSpend:
    def __init__(self, total: float = 0.0, cap: float = 3.0) -> None:
        self.total, self.cap, self.rows = total, cap, []

    def agent_total(self, unit: str) -> float:
        return self.total

    def agent_cap(self, unit: str, model: str | None = None) -> Cost:
        return Cost(amount=self.cap, unit=unit)  # type: ignore[arg-type]

    def add(self, scope: str, ref: str, cost: Cost) -> None:
        self.rows.append((scope, ref, cost.unit, cost.amount))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _globals():
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    reset_tool_registry()
    clear_capability_overrides()
    get_prompt_manager().clear_cache()
    yield
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    store = AgentSessionStore(sessions)
    db = LibraryDB(tmp_path / "library.db")
    library = SimpleNamespace(db=db, store=LibraryStore(db))
    return SimpleNamespace(sessions=sessions, store=store, library=library, db=db)


class Recorder:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str]] = []

    def __call__(self, session: dict[str, Any], card: dict[str, Any], secret: dict[str, Any], outcome: str) -> None:
        self.rows.append((str(card.get("question_id")), outcome))


def make_hub(world: SimpleNamespace, model: Model | None, *, aux: Any = None, record: Any = None, **kw: Any) -> TurnHub:
    spend = kw.pop("spend", FakeSpend())
    target = ModelTarget(client=model.client, model="m-1", label="fake:m-1", binding="fake") if model else None
    deps = AgentDeps(sessions=world.sessions, agent=world.store, lessons=None, library=world.library)
    grader = judging.CheckGrader(world.store, aux=aux, record=record)
    return TurnHub(world.store, lambda role: target, spend, quiz_grader=grader, tool_env=env_factory(deps), **kw)


def practice_session(world: SimpleNamespace, mode: str = "practice") -> str:
    return world.sessions.create(None, None, None, "练习", mode=mode)["id"]


async def run(hub: TurnHub, sid: str, body: TurnCreate) -> list[dict[str, Any]]:
    state, turn = hub.start(sid, body)
    assert state == "started"
    await asyncio.wait_for(turn.task, 20)
    return turn.events.events


def ask_set(count: int = 2, **kw: Any) -> TurnCreate:
    return TurnCreate(practice=PracticeRequest(topic=TOPIC, count=count, **kw))


def cards(events: list[dict[str, Any]], kind: str = "practice") -> list[dict[str, Any]]:
    return [e for e in events if e["t"] == "card" and e["card"]["kind"] == kind]


def all_rows(world: SimpleNamespace, sid: str) -> list[dict[str, Any]]:
    with world.sessions.connection() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM messages WHERE session_id = ? ORDER BY id", (sid,))]


def no_secret(blob: str, secrets: tuple[str, ...] = SECRETS) -> None:
    for s in secrets:
        assert s not in blob, s


# ---------------------------------------------------------------- a set


async def test_set_streams_in_order_and_is_stored(world) -> None:
    model = Model()
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())

    seq = [e["t"] for e in events]
    assert seq[0] == "turn" and events[0]["mode"] == "practice"
    stages = [(e["stage"], e["state"]) for e in events if e["t"] == "stage"]
    assert [s for s, st in stages if st == "start"] == ["exploring", "planning", "quizzing"]
    i_explore = seq.index("stage")
    i_tool, i_para = seq.index("tool"), seq.index("para")
    i_plan = next(i for i, e in enumerate(events) if e["t"] == "stage" and e["stage"] == "planning")
    i_quiz = next(i for i, e in enumerate(events) if e["t"] == "stage" and e["stage"] == "quizzing"
                  and e["state"] == "start")
    assert i_explore < i_tool < i_para < i_plan < i_quiz
    # (progress, card) × n, then the same cards with their library ids, then the set card, result, done
    body = [e for e in events[i_quiz + 1:] if e["t"] != "stage"]
    kinds = [(e["t"], e.get("card", {}).get("kind")) for e in body]
    assert kinds == [("progress", None), ("card", "practice"), ("progress", None), ("card", "practice"),
                     ("card", "practice"), ("card", "practice"), ("card", "practice_set"), ("result", None),
                     ("done", None)]
    assert [b["label"] for b in body if b["t"] == "progress"] == ["第 1/2 题", "第 2/2 题"]
    first, second = body[1]["card"], body[3]["card"]
    assert first["question_type"] == "choice" and [o["body"] for o in first["options"]] == ["72", "81", "90", "99"]
    assert second["question_type"] == "short" and second["grader"] == "judge"
    assert (first["index"], first["total"], second["index"]) == (1, 2, 2)
    assert "library_question_id" not in first
    linked = body[4]["card"], body[5]["card"]
    assert [c["question_id"] for c in linked] == [first["question_id"], second["question_id"]]
    assert body[4]["message_id"] == body[1]["message_id"]
    assert all(isinstance(c["library_question_id"], int) for c in linked)
    set_card = body[6]["card"]
    assert set_card["completed"] == 2 and set_card["requested"] == 2 and set_card["failed"] == 0
    assert set_card["question_ids"] == [first["question_id"], second["question_id"]]
    assert set_card["set_id"] == first["set_id"] and set_card["paper_title"].startswith("练习 · ")
    assert events[-1] == {"t": "done", "seq": len(events) - 1, "reason": "end"}
    assert model.counts == {"explore": 2, "plan": 1, "question": 2}

    # the library: one gen paper, the batch row under the cards' set id, keys server-side
    with world.db.connect() as conn:
        paper = conn.execute("SELECT id, source FROM papers WHERE id = ?", (set_card["paper_id"],)).fetchone()
        batch = conn.execute("SELECT id, completed, session_id, mode FROM gen_batches").fetchall()
    assert paper["source"] == "gen"
    assert [tuple(r) for r in batch] == [(set_card["set_id"], 2, sid, "custom")]
    key = generated.read_key(world.db, linked[1]["library_question_id"])
    assert key is not None and key.answer == ANSWER_2 and key.explanation == EXPL_2
    assert generated.read_key(world.db, linked[0]["library_question_id"]).answer == "B"
    # spend went to scope practice, ref = the session
    assert {r[0] for r in hub.spend.rows} == {"practice"} and {r[1] for r in hub.spend.rows} == {sid}


async def test_no_answer_anywhere_before_grading(world) -> None:
    hub = make_hub(world, Model())
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    no_secret(json.dumps(events, ensure_ascii=False))
    rows = all_rows(world, sid)
    no_secret(json.dumps([{k: v for k, v in r.items() if k != "secret_json"} for r in rows], ensure_ascii=False))
    secrets = [json.loads(r["secret_json"]) for r in rows if r["secret_json"]]
    assert [s["answer"] for s in secrets] == ["B", ANSWER_2]
    assert secrets[0]["verify"] == VERIFY_1 and secrets[1]["explanation"] == EXPL_2
    assert [r["kind"] for r in rows] == ["practice_req", "reply", "practice", "practice", "practice_set"]
    assert json.loads(rows[0]["extra_json"])["practice"]["topic"] == TOPIC

    # the session routes return none of it either
    from tutor.sessions.api import build_session_router

    app = FastAPI()
    app.include_router(build_session_router(world.sessions, SimpleNamespace(get=lambda _id: None)))
    with TestClient(app) as client:
        detail = client.get(f"/api/sessions/{sid}")
        listed = client.get("/api/sessions")
    assert detail.status_code == 200 and "secret_json" not in detail.text
    no_secret(detail.text + listed.text)
    assert [m["kind"] for m in detail.json()["messages"]] == ["practice_req", "reply", "practice", "practice",
                                                               "practice_set"]


async def test_answers_are_graded_by_code_with_no_model_call(world) -> None:
    model = Model()
    rec = Recorder()
    hub = make_hub(world, model, record=rec)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    first, second = [c["card"] for c in cards(events)][:2]
    before = model.calls

    graded = await run(hub, sid, TurnCreate(quiz=QuizReply(question_id=first["question_id"], answer="B")))
    assert model.calls == before
    card = cards(graded)[0]["card"]
    assert card["result"]["outcome"] == "right" and card["result"]["grader"] == "choice"
    assert card["result"]["correct_label"] == "B" and card["result"]["explanation"] == EXPL_1
    assert graded[-1]["reason"] == "end"

    graded = await run(hub, sid, TurnCreate(quiz=QuizReply(question_id=second["question_id"], answer="37/7")))
    assert model.calls == before
    result = cards(graded)[0]["card"]["result"]
    assert result["outcome"] == "right" and result["grader"] == "judge" and result["correct_body"] == ANSWER_2
    assert rec.rows == [(first["question_id"], "right"), (second["question_id"], "right")]
    # a graded card names its library question: the library may show the key now (WP14-2's answered_by)
    assert generated.answered_by(world.sessions, cards(graded)[0]["card"]["library_question_id"])


async def test_open_answer_goes_to_the_task_model_and_writes_no_evidence(world) -> None:
    model = Model(plan=PLAN_OPEN, questions=(Q_OPEN,))
    seen: list[list[dict[str, Any]]] = []

    async def aux(messages: list[dict[str, Any]], max_tokens: int) -> str:
        seen.append(messages)
        return '{"result": "right", "feedback": "思路对。"}'

    rec = Recorder()
    hub = make_hub(world, model, aux=aux, record=rec)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set(count=1))
    card = cards(events)[0]["card"]
    assert card["question_type"] == "open" and card["grader"] == "model"
    before = model.calls
    graded = await run(hub, sid, TurnCreate(quiz=QuizReply(question_id=card["question_id"], answer="相邻两项差是常数")))
    assert model.calls == before and len(seen) == 1
    assert "OPENKEY" in seen[0][1]["content"]  # the task model sees the key; the page only after grading
    result = cards(graded)[0]["card"]["result"]
    assert result["grader"] == "model" and result["outcome"] == "right"
    assert rec.rows == []


async def test_plain_text_in_a_practice_session_is_the_topic(world) -> None:
    model = Model()
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, TurnCreate(text=TOPIC))
    assert len(cards(events, "practice_set")) == 1
    assert TOPIC in model.user_text("出题探索")
    assert world.sessions.get(sid)["title"] != "练习"  # the first message names the session


# ---------------------------------------------------------------- follow-up


async def test_followup_before_and_after_grading(world) -> None:
    model = Model(followup="答案是 B。\n\n先想想公差是多少。")
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    first = cards(events)[0]["card"]

    asked = await run(hub, sid, TurnCreate(text="这题从哪里入手？", followup=first["question_id"]))
    paras = [e["text"] for e in asked if e["t"] == "para"]
    assert paras == [KEY_LEAK_SAY, "先想想公差是多少。"]
    context = model.user_text("题目追问")
    assert STEM_1 in context and EXPL_1 not in context and VERIFY_1 not in context
    assert "Reference answer: (withheld until answered)" in context
    assert model.counts["followup"] == 1 and asked[-1]["reason"] == "end"
    no_secret(json.dumps(asked, ensure_ascii=False))
    stored = [r for r in all_rows(world, sid) if r["kind"] == "chat"]
    assert json.loads(stored[-1]["extra_json"])["followup"] == first["question_id"]

    await run(hub, sid, TurnCreate(quiz=QuizReply(question_id=first["question_id"], answer="A")))
    model.requests.clear()
    model.followup = "公差是 2，所以答案是 B。"
    after = await run(hub, sid, TurnCreate(text="为什么不是 A？", followup=first["question_id"]))
    assert [e["text"] for e in after if e["t"] == "para"] == ["公差是 2，所以答案是 B。"]
    context = model.user_text("题目追问")
    assert "Reference answer: B" in context and EXPL_1 in context and "Learner result: incorrect" in context


async def test_followup_on_an_unknown_card_makes_no_call(world) -> None:
    model = Model()
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, TurnCreate(text="这题怎么做", followup="gb000000000000-9"))
    assert model.calls == 0 and [e["t"] for e in events].count("para") == 1


# ---------------------------------------------------------------- limits


async def test_over_the_daily_cap_no_request(world) -> None:
    model = Model()
    hub = make_hub(world, model, spend=FakeSpend(total=5.0, cap=3.0))
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    assert model.calls == 0
    assert [e["text"] for e in events if e["t"] == "para"] == [CAP_TEXT] and events[-1]["reason"] == "cap"


async def test_batch_call_budget_ends_the_set_with_what_was_shown(world) -> None:
    model = Model()
    hub = make_hub(world, model, limits={"practice": {"calls_base": 4, "calls_per_question": 0}})
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    assert model.calls == 4 and model.counts["question"] == 1
    assert events[-1]["reason"] == "budget"
    set_card = cards(events, "practice_set")[0]["card"]
    assert set_card["completed"] == 1 and set_card["paper_id"]


async def test_turn_time_ends_the_set_with_what_was_shown(world) -> None:
    clock = Clock()

    def tick(n: int) -> None:
        clock.now += 130.0  # one question takes longer than the practice turn's 120 s

    model = Model(on_question=tick)
    hub = make_hub(world, model, clock=clock)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    assert model.counts["question"] == 1 and events[-1]["reason"] == "budget"
    assert cards(events, "practice_set")[0]["card"]["completed"] == 1
    with world.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 1


async def test_cancel_keeps_the_questions_shown(world) -> None:
    gate = asyncio.Event()
    model = Model()
    hub = make_hub(world, model)
    sid = practice_session(world)
    original = model.answer

    def answer(req: Any) -> Round:
        r = original(req)
        if model.counts.get("question") == 2:
            hub.cancel(sid, turn.turn_id)
            gate.set()
        return r

    model.client.script._fn = answer
    state, turn = hub.start(sid, ask_set())
    await asyncio.wait_for(turn.task, 20)
    events = turn.events.events
    assert events[-1]["reason"] == "cut"
    shown = {c["card"]["question_id"] for c in cards(events)}
    assert len(shown) >= 1
    with world.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == len(shown)


async def test_a_second_set_while_one_runs_is_409(world) -> None:
    from tutor.agentic.turns import TurnError

    hub = make_hub(world, Model())
    sid = practice_session(world)
    state, turn = hub.start(sid, ask_set())
    with pytest.raises(TurnError) as err:
        hub.start(sid, ask_set())
    assert err.value.status == 409
    await asyncio.wait_for(turn.task, 20)


async def test_errors_carry_reason_codes(world) -> None:
    model = Model(plan='{"analysis": "", "templates": []}')
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    assert [e["code"] for e in events if e["t"] == "error"] == ["plan_unusable"]
    assert events[-1]["reason"] == "error" and not cards(events, "practice_set")

    empty = await run(hub, practice_session(world), TurnCreate(practice=PracticeRequest(mode="mimic",
                                                                                         question_ids=[999])))
    assert [e["code"] for e in empty if e["t"] == "error"] == ["mimic_empty"]


async def test_mimic_from_stored_questions(world) -> None:
    model = Model()
    hub = make_hub(world, model)
    sid = practice_session(world)
    first = await run(hub, sid, ask_set())
    paper_id = cards(first, "practice_set")[0]["card"]["paper_id"]
    model.counts.clear()
    model.questions = (json.dumps({"question_type": "choice", "question": "已知等差数列 $a_2=4$，$a_6=12$，则 $S_7$ 等于多少？",
                                   "options": {"A": "56", "B": "63", "C": "70", "D": "77"}, "correct_answer": "A",
                                   "explanation": "公差为二。"}, ensure_ascii=False),
                       json.dumps({"question_type": "fill_in_blank", "question": "等差数列 $2, 5, 8, \\dots$ 的第 $6$ 项是 ____，请写出数值。",
                                   "correct_answer": "17", "explanation": "首项加五个公差。"}, ensure_ascii=False))
    events = await run(hub, sid, TurnCreate(practice=PracticeRequest(mode="mimic", paper_id=paper_id, count=2)))
    assert model.counts == {"question": 2}
    set_card = cards(events, "practice_set")[0]["card"]
    assert set_card["mode"] == "mimic" and set_card["completed"] == 2


async def test_do_this_question_serves_the_stored_card_without_a_model(world) -> None:
    """§1.3 「做这道题」: a mimic request naming generated questions only: their stored cards, 0 calls, no answerer."""
    model = Model()
    sid = practice_session(world)
    first = await run(make_hub(world, model), sid, ask_set())
    stored = [c["card"] for c in cards(first) if "library_question_id" in c["card"]]
    blank = stored[1]

    hub = make_hub(world, None, spend=FakeSpend(total=9.0, cap=3.0))  # no answerer, over the cap: still served
    other = practice_session(world)
    events = await run(hub, other, TurnCreate(practice=PracticeRequest(
        mode="mimic", question_ids=[blank["library_question_id"]], count=1)))
    assert model.calls == 5  # only the first set's calls
    assert events[-1]["reason"] == "end" and [e["t"] for e in events].count("error") == 0
    card = cards(events)[0]["card"]
    assert card["prompt"] == STEM_2 and card["question_type"] == "short" and card["grader"] == "judge"
    assert card["library_question_id"] == blank["library_question_id"] and card["question_id"] != blank["question_id"]
    assert cards(events, "practice_set")[0]["card"]["paper_id"] == cards(first, "practice_set")[0]["card"]["paper_id"]
    no_secret(json.dumps(events, ensure_ascii=False))
    secret = json.loads([r for r in all_rows(world, other) if r["kind"] == "practice"][0]["secret_json"])
    assert secret["answer"] == ANSWER_2 and secret["explanation"] == EXPL_2

    graded = await run(hub, other, TurnCreate(quiz=QuizReply(question_id=card["question_id"], answer="37/7")))
    assert cards(graded)[0]["card"]["result"]["outcome"] == "right" and model.calls == 5

    choice = await run(hub, other, TurnCreate(practice=PracticeRequest(
        mode="mimic", question_ids=[stored[0]["library_question_id"]], count=1)))
    assert [o["body"] for o in cards(choice)[0]["card"]["options"]] == ["72", "81", "90", "99"]
    # a request naming a question that is not generated goes to the pipeline (here: no answerer)
    mixed = await run(hub, other, TurnCreate(practice=PracticeRequest(
        mode="mimic", question_ids=[stored[0]["library_question_id"], 99999], count=2)))
    assert mixed[-1]["reason"] == "no_model" and not cards(mixed)


async def test_logs_carry_no_text(world, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    model = Model(followup="先想想公差是多少。")
    hub = make_hub(world, model)
    sid = practice_session(world)
    events = await run(hub, sid, ask_set())
    first = cards(events)[0]["card"]
    await run(hub, sid, TurnCreate(text="FOLLOWUPWORDS这题怎么想", followup=first["question_id"]))
    await run(hub, sid, TurnCreate(quiz=QuizReply(question_id=first["question_id"], answer="B")))
    logs = "\n".join(r.getMessage() for r in caplog.records)
    for text in (TOPIC, "等差数列求和", STEM_1, "$S_9$", EXPL_1, VERIFY_1, ANSWER_2, "FOLLOWUPWORDS"):
        assert text not in logs, text


def test_mastery_quiz_card_keeps_its_library_question() -> None:
    from tutor.agentic.sse import card_of

    meta = {"mastery_question": {"question_id": "mq1", "prompt": "题面", "question_type": "short",
                                 "library_question_id": 42}}
    card, _ = card_of("mastery_quiz", "c1", meta)
    assert card["kind"] == "quiz" and card["library_question_id"] == 42
    meta["mastery_question"]["library_question_id"] = True
    assert "library_question_id" not in card_of("mastery_quiz", "c1", meta)[0]


# ---------------------------------------------------------------- sessions/api.py


def test_session_routes_know_practice(world) -> None:
    from tutor.sessions.api import build_session_router

    app = FastAPI()
    app.include_router(build_session_router(world.sessions, SimpleNamespace(get=lambda _id: None)))
    with TestClient(app) as client:
        made = client.post("/api/sessions", json={"mode": "practice"})
        assert made.status_code == 200
        body = made.json()
        assert body["status"] == "practice" and body["title"] == "练习"
        got = client.get(f"/api/sessions/{body['id']}").json()["session"]
        assert got["status"] == "practice"
        assert [s["status"] for s in client.get("/api/sessions").json()["sessions"]] == ["practice"]


# ---------------------------------------------------------------- limits.py


def test_practice_limits_and_overrides() -> None:
    from tutor.agentic import limits as L

    lim = L.limits_for("practice")
    assert lim.seconds == 120 and lim.input_tokens == 150_000
    batch = L.practice_batch({"practice": {"max_questions": 4, "calls_per_question": 99, "seconds": 90}})
    assert batch.max_questions == 4 and batch.calls_per_question == 3  # out of range: ignored
    assert L.limits_for("practice", {"practice": {"seconds": 90}}).seconds == 90
    budgets = L.practice_budgets(lim, L.practice_batch())
    assert budgets["batch"]["max_input_tokens"] == 150_000 and budgets["quiz_finish"]["max_tokens"] == 3000
    assert L.PracticeBatch().max_calls(5) == 19
