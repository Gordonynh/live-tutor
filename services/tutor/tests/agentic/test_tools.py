"""WP13-6 (docs/V13-ARCH.md §3.3, §4.7, §5, §9.2): the project's own tools (``start_lesson``, ``library_questions``,
``check_question``), the route that turns an offer card into a lesson, the offer cooldown, and the routing rule
shared with the web page.

The model is scripted (``FakeChatClient``) and runs the real chat loop with the real tool registry; the prep runner
is a fake that records what it was asked to prepare (no lesson is written by a model)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts import Cost, ImportOptions, QuizReply, SplitQuestion, TurnCreate
from tutor.agentic import judging
from tutor.agentic.api.lessons import build_lesson_router
from tutor.agentic.session_store import AgentSessionStore
from tutor.agentic.tools.library_questions import resolve_topic, search
from tutor.agentic.tools.start_lesson import (SESSION_DAILY_NEW, AgentDeps, LessonStarter, Plan, Refused, ToolEnv,
                                              env_factory, practice_problem_ok, route_of)
from tutor.agentic.turns import ModelTarget, TurnHub
from tutor.library import exemplars, indexing
from tutor.library.db import LibraryDB
from tutor.library.legacy import PRACTICE_PAPER_ID, practice_question
from tutor.library.store import LibraryStore, prep_from_state
from tutor.prep.config import repo_root
from tutor.prep.store import LessonStore, lesson_id_for
from tutor.sessions.store import SessionStore
from tutor.testing.agent_script import Call, FakeChatClient, Round

ROOT = repo_root()
GOLDEN = ROOT / "fixtures" / "golden"
ROUTE_CASES = json.loads((ROOT / "fixtures" / "agent" / "route_cases.json").read_text(encoding="utf-8"))["cases"]
PROBLEM = "已知等差数列 a_1=2，公差 3，求 a_10，为什么这样求"
OTHER = "已知等比数列首项为 1，公比为 2，求前 5 项的和"


# ---------------------------------------------------------------- the shared routing rule


def test_route_cases_are_enough() -> None:
    assert len(ROUTE_CASES) >= 60
    assert {c["route"] for c in ROUTE_CASES} == {"lesson", "chat"}


@pytest.mark.parametrize("case", ROUTE_CASES, ids=[c["remark"] for c in ROUTE_CASES])
def test_route_of_agrees_with_the_shared_cases(case: dict[str, str]) -> None:
    assert route_of(case["text"]) == case["route"]


# ---------------------------------------------------------------- fixtures


class FakeRunner:
    def __init__(self, lessons: LessonStore) -> None:
        self.lessons, self.jobs, self.calls = lessons, {}, []
        self.cached: set[str] = set()

    async def request(self, lesson_id: str, material_id: str | None, text: str | None, *, force: bool = False):
        self.calls.append((lesson_id, material_id, text, force))
        if lesson_id in self.cached:
            ready(self.lessons, lesson_id)
            return "cached"
        self.jobs[lesson_id] = object()
        return "started"


class PrepSpend:
    def __init__(self, total: float = 0.0, cap: float = 5.0) -> None:
        self.total, self.cap = total, cap

    def day_total(self) -> float:
        return self.total

    def daily_cap(self) -> Cost:
        return Cost(amount=self.cap, unit="cny")


class AgentSpend:
    def agent_total(self, unit: str) -> float:
        return 0.0

    def agent_cap(self, unit: str) -> Cost:
        return Cost(amount=3.0, unit=unit)  # type: ignore[arg-type]

    def add(self, scope: str, ref: str, cost: Cost) -> None:
        pass


def ready(lessons: LessonStore, lesson_id: str) -> None:
    folder = lessons.dir / lesson_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lesson.json").write_text((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"), encoding="utf-8")


@pytest.fixture(autouse=True)
def _loop_globals(monkeypatch):
    from tutor.agentic.capabilities import registry
    from tutor.agentic.runtime.agentic.client import set_client_factory
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.services.llm.capabilities import clear_capability_overrides
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    reset_tool_registry()
    clear_capability_overrides()
    get_prompt_manager().clear_cache()
    monkeypatch.setattr(registry, "BUILTIN_LOOP_CAPABILITY_SPECS", ())
    monkeypatch.setattr(indexing, "STEPS", ())
    yield
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    agent = AgentSessionStore(sessions)
    lessons = LessonStore(tmp_path / "lessons")
    store = LibraryStore(LibraryDB(tmp_path / "library.db"), prep_of=lambda lid: prep_from_state(lessons.get(lid)))
    library = SimpleNamespace(store=store, db=store.db, queue=None)
    recorded: list[tuple[str, str | None, str | None]] = []

    def on_create(sid: str, lesson_id: str | None, text: str | None, material_id: str | None) -> int:
        recorded.append((sid, lesson_id, text))
        return store.chat_question(text, material_id, lesson_id)

    sessions.on_create = on_create
    runner = FakeRunner(lessons)
    spend = PrepSpend()
    deps = AgentDeps(sessions=sessions, agent=agent, lessons=lessons, runner=runner, spend=spend, library=library)
    return SimpleNamespace(sessions=sessions, agent=agent, lessons=lessons, store=store, runner=runner, spend=spend,
                           deps=deps, recorded=recorded)


def new_session(world: SimpleNamespace) -> str:
    return world.sessions.create(None, None, None, "新对话", mode="chat")["id"]


def hub_for(world: SimpleNamespace, client: Any, **kw: Any) -> TurnHub:
    target = ModelTarget(client=client, model="m-1", label="fake:m-1", binding="fake")
    return TurnHub(world.agent, lambda role: target, AgentSpend(), tool_env=env_factory(world.deps), **kw)


async def run(hub: TurnHub, sid: str, body: TurnCreate) -> list[dict[str, Any]]:
    state, turn = hub.start(sid, body)
    assert state == "started"
    await asyncio.wait_for(turn.task, 10)
    return turn.events.events


def turn(world: SimpleNamespace, sid: str, text: str, *calls: Call, client_rounds: list[Round] | None = None,
         **kw: Any) -> list[dict[str, Any]]:
    rounds = client_rounds or [Round(text="我看看。", calls=calls), Round(text="好。")]
    client = FakeChatClient(rounds)
    return asyncio.run(run(hub_for(world, client, **kw), sid, TurnCreate(text=text)))


def cards(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["card"] for e in events if e["t"] == "card"]


def tool_done(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e["t"] == "tool_done"]


def secrets(world: SimpleNamespace, sid: str) -> dict[int, Any]:
    with world.sessions.connection() as conn:
        rows = conn.execute("SELECT id, secret_json FROM messages WHERE session_id = ?", (sid,)).fetchall()
    return {r["id"]: json.loads(r["secret_json"]) for r in rows if r["secret_json"]}


def env_of(world: SimpleNamespace, sid: str, text: str = "", mid: int | None = None) -> ToolEnv:
    return ToolEnv(deps=world.deps, session_id=sid, turn_id="t0", user_text=text, user_message_id=mid,
                   session=world.sessions.get(sid))


# ---------------------------------------------------------------- start_lesson: the problem is the student's


def test_a_rewritten_problem_is_ignored_the_original_message_is_used(world) -> None:
    sid = new_session(world)
    rewritten = "已知等差数列 a_1=3，公差 2，求 a_10"
    events = turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message", "problem": rewritten}))
    [card] = cards(events)
    user = next(m for m in world.sessions.messages(sid) if m["kind"] == "chat")
    assert card["kind"] == "offer" and card["source"] == "user_message"
    assert card["message_id"] == user["id"] and card["excerpt"] == PROBLEM
    assert rewritten not in json.dumps(world.sessions.messages(sid), ensure_ascii=False)
    assert world.runner.calls == []  # an offer prepares nothing
    assert [e["t"] for e in events][-1] == "done"
    assert not any(e["t"] == "para" and e["text"] == "好。" for e in events)  # the offer ended the turn


def test_a_message_that_is_not_a_problem_is_refused(world) -> None:
    sid = new_session(world)
    events = turn(world, sid, "什么是二面角", Call("start_lesson", {"source": "user_message"}))
    assert cards(events) == [] and tool_done(events)[0]["ok"] is False


def test_only_the_students_own_messages(world) -> None:
    sid = new_session(world)
    reply = world.agent.add_reply(sid, "t0", PROBLEM)  # a tutor message with a problem in it
    with pytest.raises(Refused) as e:
        LessonStarter(world.deps).plan_user_message(env_of(world, sid), reply["id"])
    assert e.value.code == "no_message"


# ---------------------------------------------------------------- consent


def test_start_words_start_the_lesson_at_once(world) -> None:
    sid = new_session(world)
    text = PROBLEM + "，给我讲讲这道题"
    events = turn(world, sid, text, Call("start_lesson", {"source": "user_message"}))
    [card] = cards(events)
    lid = lesson_id_for(None, text)
    assert card == {"kind": "lesson", "lesson_id": lid, "prepared": False}
    assert world.runner.calls == [(lid, None, text, False)]
    assert world.sessions.get(sid)["lesson_id"] == lid
    assert world.recorded == [(sid, lid, text)]  # into 「零散题目」
    lesson_msgs = [m for m in world.sessions.messages(sid) if m["kind"] == "lesson"]
    assert [m["lesson_id"] for m in lesson_msgs] == [lid]


def test_without_start_words_an_offer(world) -> None:
    sid = new_session(world)
    events = turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message", "reason": "一步步算更清楚"}))
    assert cards(events)[0]["kind"] == "offer" and cards(events)[0]["reason"] == "一步步算更清楚"
    assert world.runner.calls == []


# ---------------------------------------------------------------- caps


def _plan(world: SimpleNamespace, text: str) -> Plan:
    lid = lesson_id_for(None, text)
    return Plan("user_message", lid, text=text, prepared=LessonStarter(world.deps).ready(lid))


def test_the_prep_daily_cap(world) -> None:
    sid = new_session(world)
    starter = LessonStarter(world.deps)
    world.spend.total = 9.0
    with pytest.raises(Refused) as e:
        starter.guard(sid, _plan(world, PROBLEM))
    assert e.value.code == "cap" and e.value.status == 429
    ready(world.lessons, lesson_id_for(None, OTHER))
    starter.guard(sid, _plan(world, OTHER))  # a ready lesson costs nothing: allowed over the cap


def test_three_new_lessons_per_session_and_day(world) -> None:
    sid = new_session(world)
    starter = LessonStarter(world.deps)
    for i in range(SESSION_DAILY_NEW):
        lid = f"l{i:010d}"
        world.agent.add_card(sid, {"kind": "lesson", "lesson_id": lid, "prepared": False}, "t0")
        ready(world.lessons, lid)  # done preparing: only the count stops the next one
    with pytest.raises(Refused) as e:
        starter.guard(sid, _plan(world, PROBLEM))
    assert e.value.code == "session_cap"
    ready(world.lessons, lesson_id_for(None, OTHER))
    starter.guard(sid, _plan(world, OTHER))


def test_one_lesson_preparing_per_session(world) -> None:
    sid = new_session(world)
    starter = LessonStarter(world.deps)
    first = asyncio.run(starter.start(sid, _plan(world, PROBLEM)))[0]
    world.agent.add_card(sid, first, "t0")
    with pytest.raises(Refused) as e:
        starter.guard(sid, _plan(world, OTHER))
    assert e.value.code == "preparing"
    del world.runner.jobs[first["lesson_id"]]
    ready(world.lessons, first["lesson_id"])
    starter.guard(sid, _plan(world, OTHER))


def test_the_same_problem_reuses_the_sessions_lesson(world) -> None:
    sid = new_session(world)
    starter = LessonStarter(world.deps)
    turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message"}))  # an offer
    mid = next(m["id"] for m in world.sessions.messages(sid) if m["kind"] == "chat")
    plan = starter.plan_user_message(env_of(world, sid), mid)
    card, reused = asyncio.run(starter.start(sid, plan))
    world.agent.add_card(sid, card, "t0")
    again, reused2 = asyncio.run(starter.start(sid, starter.plan_user_message(env_of(world, sid), mid)))
    assert (reused, reused2) == (False, True) and again["lesson_id"] == card["lesson_id"]
    assert len(world.runner.calls) == 1
    events = turn(world, sid, "这题再讲一遍", Call("start_lesson", {"source": "user_message", "message_id": mid}))
    assert cards(events) == [] and tool_done(events)[0]["summary"] == "已经有这节课"
    assert len(world.runner.calls) == 1


def test_a_cached_lesson_is_free(world) -> None:
    sid = new_session(world)
    world.runner.cached.add(lesson_id_for(None, PROBLEM))
    card, _ = asyncio.run(LessonStarter(world.deps).start(sid, _plan(world, PROBLEM)))
    assert card["prepared"] is True


# ---------------------------------------------------------------- practice problems


def _library_question(world: SimpleNamespace, text: str, *, n: int = 1, lesson_id: str | None = None) -> int:
    pid = f"pp{n + 10:012x}"
    bid = world.store.new_batch(ImportOptions()).id
    world.store.create_paper(pid, title="期中卷", source="upload", sha=f"{n:064x}", files=[], items=[], bid=bid)
    world.store.set_paper(pid, status="ready", subject="math")
    q = SplitQuestion(key=f"q{n}", label=str(n), qtype="answer", text=text, regions=[], confidence=1.0)
    qid = world.store.add_question(pid, n - 1, q, None, 1, lesson_id=lesson_id)
    return qid


def test_practice_problem_rules() -> None:
    assert practice_problem_ok("求 1+1") == "practice_length"
    assert practice_problem_ok("在等差数列中，首项为二，公差为三，第十项和前十项的和都很好算。" * 2) == "practice_no_ask"
    assert practice_problem_ok("已知等差数列首项为 123456，公差为 3，求第 10 项的值以及前 10 项的和。") == "practice_numbers"
    assert practice_problem_ok("已知等差数列首项为 2，公差为 3，求第 10 项的值以及前 10 项的和。") is None


def test_a_practice_problem_already_in_the_library_is_swapped(world) -> None:
    text = "已知等差数列首项为 2，公差为 3，求第 10 项的值以及前 10 项的和，并说明理由。"
    qid = _library_question(world, text)
    from tutor.library import dedup

    with world.store.db.connect() as conn:  # the library's near-duplicate index for that question
        dedup._index(conn, conn.execute("SELECT id, text, qkey, fig_hash, has_figure, lesson_id, prep FROM questions"
                                        " WHERE id = ?", (qid,)).fetchone(), None)
    sid = new_session(world)
    plan = LessonStarter(world.deps).plan_practice(env_of(world, sid), text + " ")
    assert (plan.source, plan.question_id) == ("library", qid)


def test_a_practice_problem_off_the_sessions_topics_is_refused(world) -> None:
    sid = new_session(world)
    starter = LessonStarter(world.deps)
    text = "已知等差数列首项为 2，公差为 3，求第 10 项的值以及前 10 项的和。"
    env = env_of(world, sid)
    plan = starter.plan_practice(env, text)  # no topics in the session yet: the rule tags only must exist
    assert plan.source == "practice"
    starter.session_topics = lambda e: {"math.solid.dihedral"}  # type: ignore[method-assign]
    with pytest.raises(Refused) as e:
        starter.plan_practice(env, text)
    assert e.value.code == "practice_topic"


def test_practice_questions_never_become_exemplars(world) -> None:
    lid = "l00000000aa"
    qid = practice_question(world.store, "已知等差数列首项为 2，公差为 3，求第 10 项。", lid)
    with world.store.db.connect() as conn:
        paper = conn.execute("SELECT paper_id FROM questions WHERE id = ?", (qid,)).fetchone()[0]
        assert paper == PRACTICE_PAPER_ID
        assert exemplars.origin(conn, lid).source == exemplars.CHAT


# ---------------------------------------------------------------- the lesson route and the cooldown


@pytest.fixture
def client(world) -> TestClient:
    app = FastAPI()
    app.include_router(build_lesson_router(world.deps))
    return TestClient(app)


def _offer(world: SimpleNamespace, sid: str) -> int:
    events = turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message"}))
    return next(e["message_id"] for e in events if e["t"] == "card")


def test_an_offer_becomes_a_lesson(world, client) -> None:
    sid = new_session(world)
    offer = _offer(world, sid)
    res = client.post(f"/api/sessions/{sid}/lessons", json={"offer": offer})
    assert res.status_code == 200, res.text
    body = res.json()
    lid = lesson_id_for(None, PROBLEM)
    assert body["kind"] == "lesson" and body["lesson_id"] == lid
    assert body["extra"]["card"] == {"kind": "lesson", "lesson_id": lid, "prepared": False}
    assert world.sessions.get(sid)["lesson_id"] == lid and world.runner.calls == [(lid, None, PROBLEM, False)]
    offer_card = next(m for m in world.sessions.messages(sid) if m["id"] == offer)["extra"]["card"]
    assert offer_card["state"] == "taken" and offer_card["lesson_id"] == lid
    again = client.post(f"/api/sessions/{sid}/lessons", json={"offer": offer})
    assert again.json()["id"] == body["id"] and len(world.runner.calls) == 1  # idempotent
    assert "secret" not in json.dumps(body)


def test_the_route_refuses(world, client) -> None:
    sid = new_session(world)
    offer = _offer(world, sid)
    assert client.post(f"/api/sessions/{sid}/lessons", json={"offer": offer + 99}).status_code == 404
    assert client.post("/api/sessions/s000000000000/lessons", json={"offer": offer}).status_code == 404
    world.spend.total = 99.0
    res = client.post(f"/api/sessions/{sid}/lessons", json={"offer": offer})
    assert (res.status_code, res.json()["detail"]) == (429, "cap")


def test_a_library_offer_prepares_the_library_question(world, client) -> None:
    qid = _library_question(world, OTHER)
    sid = new_session(world)
    events = turn(world, sid, "出一道题练练", Call("start_lesson", {"source": "library", "question_id": qid}))
    [card] = cards(events)
    assert card["source"] == "library" and card["question_id"] == qid and card["title"] == "期中卷 · 第 1 题"
    res = client.post(f"/api/sessions/{sid}/lessons", json={"offer": events[[e["t"] for e in events].index("card")]
                                                             ["message_id"]})
    assert res.status_code == 200 and world.runner.calls == [(lesson_id_for(None, OTHER), None, OTHER, False)]


def test_a_dismissed_offer_cools_down_for_three_turns(world, client) -> None:
    sid = new_session(world)
    offer = _offer(world, sid)
    res = client.post(f"/api/sessions/{sid}/offers/{offer}/dismiss")
    assert res.status_code == 200 and res.json()["card"]["state"] == "dismissed"
    assert "dismissed_at" in secrets(world, sid)[offer]
    for _ in range(3):
        events = turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message"}))
        assert cards(events) == [] and tool_done(events)[0]["summary"] == "先不提"
    events = turn(world, sid, PROBLEM, Call("start_lesson", {"source": "user_message"}))
    assert cards(events)[0]["kind"] == "offer"
    assert client.post(f"/api/sessions/{sid}/offers/99999/dismiss").status_code == 404


# ---------------------------------------------------------------- library_questions


def test_library_questions_ranks_ready_first_and_shows_no_answers(world) -> None:
    lid = "l0000000abc"
    ready(world.lessons, lid)
    plain = _library_question(world, "如图，正方体中求二面角 A-BD-C 的正切值。" + "说明" * 150, n=1)
    prepared = _library_question(world, "如图，在四棱锥中求二面角 P-BC-A 的大小。", n=2, lesson_id=lid)
    with world.store.db.connect() as conn:
        conn.execute("UPDATE questions SET prep = 'ready' WHERE id = ?", (prepared,))
        conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, '答案是根号二', 'inline')", (plain,))
    hits = search(world.deps, query="二面角", topic=None, learner=None)
    assert [h["id"] for h in hits] == [prepared, plain] and hits[0]["ready"] and not hits[1]["ready"]
    assert len(hits[1]["excerpt"]) == 200
    sid = new_session(world)
    events = turn(world, sid, "出一道二面角的题", Call("library_questions", {"query": "二面角"}))
    tool = next(e for e in events if e["t"] == "tool")
    assert tool["label"] == "查题库 · 二面角" and tool["show"] == {"query": "二面角"}
    assert tool_done(events)[0]["summary"] == "2 道，1 道已备好课"
    assert "根号二" not in json.dumps(world.agent.model_turn(events[0]["turn_id"]), ensure_ascii=False)


def test_topics_by_name_or_alias() -> None:
    assert resolve_topic("math.set.ops") == "math.set.ops"
    assert resolve_topic("交集") == "math.set.ops"
    assert resolve_topic("不存在的考点名字") is None


# ---------------------------------------------------------------- check_question


def test_a_check_question_is_posed_without_its_answer_and_graded_without_a_model(world) -> None:
    sid = new_session(world)
    call = Call("check_question", {"prompt": "$\\frac12+\\frac16$ 等于多少？", "question_type": "short",
                                   "answer": "\\frac23", "verify": "\\frac12+\\frac16=\\frac23",
                                   "explanation": "通分后相加。"})
    events = turn(world, sid, "我懂了", call)
    [card] = cards(events)
    assert card["kind"] == "check" and card["grader"] == "judge" and card["verified"] is True
    wire = json.dumps(events, ensure_ascii=False)
    assert "\\\\frac23" not in wire and "通分后相加" not in wire
    mid = next(e["message_id"] for e in events if e["t"] == "card")
    assert secrets(world, sid)[mid]["answer"] == "\\frac23"
    recorded: list[Any] = []
    client = FakeChatClient([Round(text="不该被调用。")])
    hub = hub_for(world, client, quiz_grader=judging.CheckGrader(world.agent, record=lambda *a: recorded.append(a)))
    graded = asyncio.run(run(hub, sid, TurnCreate(quiz=QuizReply(question_id=card["question_id"],
                                                                 answer="三分之二"))))
    assert [e["t"] for e in graded] == ["turn", "card", "done"] and client.calls == []
    result = cards(graded)[0]["result"]
    assert result["outcome"] == "right" and result["grader"] == "judge" and result["correct_body"] == "\\frac23"
    assert [r[3] for r in recorded] == ["right"]
    stored = next(m for m in world.sessions.messages(sid) if m["id"] == mid)["extra"]["card"]
    assert stored["result"]["outcome"] == "right"


def test_a_check_question_with_a_wrong_key_is_refused(world) -> None:
    sid = new_session(world)
    events = turn(world, sid, "我懂了", Call("check_question", {"prompt": "求值", "question_type": "short",
                                                              "answer": "\\frac25",
                                                              "verify": "\\frac12+\\frac13=\\frac25"}))
    assert cards(events) == [] and tool_done(events)[0]["ok"] is False


def test_a_choice_check_question(world) -> None:
    sid = new_session(world)
    events = turn(world, sid, "我懂了", Call("check_question", {"prompt": "哪个是奇函数", "question_type": "choice",
                                                              "options": ["y=x^2", "y=x^3", "y=|x|"],
                                                              "answer": "B"}))
    [card] = cards(events)
    assert [o["label"] for o in card["options"]] == ["A", "B", "C"] and card["grader"] == "choice"
    hub = hub_for(world, FakeChatClient([Round(text="x")]), quiz_grader=judging.CheckGrader(world.agent))
    graded = asyncio.run(run(hub, sid, TurnCreate(quiz=QuizReply(question_id=card["question_id"], answer="A"))))
    result = cards(graded)[0]["result"]
    assert (result["outcome"], result["correct_label"], result["correct_body"]) == ("wrong", "B", "y=x^3")


# ---------------------------------------------------------------- the hooks in a turn


def test_marks_follow_the_paragraph_in_a_turn(world) -> None:
    from tutor.agentic.vetmarks import VetMarker

    sid = new_session(world)
    rounds = [Round(text="通分以后 $\\frac12+\\frac13=\\frac56$。\n\n而 $\\frac12+\\frac13=\\frac25$ 是错的。")]
    events = turn(world, sid, "1/2+1/3 等于多少", client_rounds=rounds, vet=VetMarker(world.lessons))
    marks = [m for e in events if e["t"] == "marks" for m in e["marks"]]
    assert sorted((m["para"], m["state"]) for m in marks) == [(0, "ok"), (1, "bad")]
    reply = next(m for m in world.sessions.messages(sid) if m["kind"] == "reply")
    assert len(reply["extra"]["marks"]) == 2
