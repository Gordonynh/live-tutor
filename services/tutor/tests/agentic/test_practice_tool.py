"""WP14-3b (docs/V14-ARCH.md §3.3, §5.2, §5.3, §9.2): the chat tool ``practice_questions``, the ``generated`` /
``keyed`` fields of ``library_questions`` and ``mastery_quiz(library_question_id)``.

The model is scripted (``FakeChatClient``) and runs the real chat loop with the real tool registry. The practice
runtime (``agentic/practice.py``'s ``run_in_chat``, WP14-3a) is faked here: it records what the tool handed over and
returns the set's counts, so these tests hold the tool's side of the seam (arguments, guards, the student's own
text for a mimicked message, the trace, the terminal result) whatever the runtime does with it."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contracts import Cost, TurnCreate
from tutor.agentic.session_store import AgentSessionStore
from tutor.agentic.tools import practice_questions as pq
from tutor.agentic.tools.library_questions import question_key, search
from tutor.agentic.tools.start_lesson import AgentDeps, ToolEnv, bind_env, env_factory
from tutor.agentic.turns import ModelTarget, TurnHub
from tutor.library import indexing
from tutor.library.db import LibraryDB
from tutor.library.generated import GenBatch, GenItem, save_batch
from tutor.library.store import CHAT_PAPER_ID, LibraryStore
from tutor.sessions.store import SessionStore
from tutor.testing.agent_script import Call, FakeChatClient, Round

Q_VALUE = "等差数列 {a_n} 中 a_3=5，a_7=13，求数列前 9 项的和 S_9 的值（写出精确值）。"
Q_CHOICE = "等差数列 {a_n} 中，已知 a_2=3，公差 d=2，则 a_5 等于下列哪一个值？请选出正确的一项。"
Q_TF = "判断：等差数列的前 n 项和 S_n 一定是关于 n 的二次函数，这个说法是否正确？请作出判断。"
Q_OPEN = "说明为什么等差数列的前 n 项和公式可以用「首尾配对」的方法推导出来，写出推导过程。"
STUDENT = "已知等差数列 a_1=2，公差 3，求 a_10"


# ---------------------------------------------------------------- fixtures


class AgentSpend:
    def agent_total(self, unit: str) -> float:
        return 0.0

    def agent_cap(self, unit: str) -> Cost:
        return Cost(amount=3.0, unit=unit)  # type: ignore[arg-type]

    def add(self, scope: str, ref: str, cost: Cost) -> None:
        pass


@pytest.fixture(autouse=True)
def _loop_globals(monkeypatch):
    from tutor.agentic.agents._shared import tool_composition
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
    # The chat mount of practice_questions is one line of tool_composition (not this package's file, see the
    # handoff); mounted here the way that line would.
    monkeypatch.setitem(tool_composition._CONDITIONAL_MOUNT_FLAGS, "practice_questions", "is_chat_turn")
    yield
    set_client_factory(None)
    reset_tool_registry()
    clear_capability_overrides()


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    agent = AgentSessionStore(sessions)
    store = LibraryStore(LibraryDB(tmp_path / "library.db"))
    library = SimpleNamespace(store=store, db=store.db, queue=None)
    deps = AgentDeps(sessions=sessions, agent=agent, lessons=None, library=library)
    return SimpleNamespace(sessions=sessions, agent=agent, store=store, library=library, deps=deps)


@pytest.fixture
def runtime(monkeypatch) -> SimpleNamespace:
    """A fake practice runtime (``practice.run_set`` on the running turn): records the call, returns ``outcome``."""
    rec = SimpleNamespace(calls=[], outcome={"set_id": "gb0123456789ab", "requested": 2, "completed": 2, "failed": 0,
                                             "paper_id": "pp0123456789ab", "paper_title": "练习 · 等差数列 · 12-17"})

    async def go(request: dict[str, Any], trace: str) -> Any:
        from tutor.agentic.tools.start_lesson import current_env

        rec.calls.append({"request": request, "session_id": current_env().session_id, "trace": trace})
        return rec.outcome

    monkeypatch.setattr(pq, "_runtime", lambda: go)
    return rec


def new_session(world: SimpleNamespace) -> str:
    return world.sessions.create(None, None, None, "新对话", mode="chat")["id"]


def turn(world: SimpleNamespace, sid: str, text: str, *calls: Call) -> tuple[list[dict[str, Any]], FakeChatClient]:
    client = FakeChatClient([Round(text="好，出几道题。", calls=calls), Round(text="不该有这一轮。")])
    target = ModelTarget(client=client, model="m-1", label="fake:m-1", binding="fake")
    hub = TurnHub(world.agent, lambda role: target, AgentSpend(), tool_env=env_factory(world.deps))

    async def go() -> list[dict[str, Any]]:
        state, t = hub.start(sid, TurnCreate(text=text))
        assert state == "started"
        await asyncio.wait_for(t.task, 10)
        return t.events.events

    return asyncio.run(go()), client


def tool_done(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e["t"] == "tool_done"]


def gen_items() -> list[GenItem]:
    return [
        GenItem(text=Q_VALUE, up_type="short_answer", answer="81", explanation="S_9=9a_5=9\\times9=81",
                verify="9\\times9=81", verified="ok", grader="judge", difficulty="medium"),
        GenItem(text=Q_CHOICE, up_type="choice", answer="C", explanation="a_5=a_2+3d=9",
                options=[("A", "5"), ("B", "7"), ("C", "9"), ("D", "11")], grader="choice", difficulty="easy"),
        GenItem(text=Q_TF, up_type="true_false", answer="B", explanation="公差为 0 时不是二次函数",
                options=[("A", "对"), ("B", "错")], grader="choice", difficulty="medium"),
        GenItem(text=Q_OPEN, up_type="written", answer="倒序相加：2S_n=n(a_1+a_n)", explanation="首尾配对",
                grader="model", difficulty="hard"),
    ]


def save_gen(world: SimpleNamespace, session_id: str = "s-other") -> list[int]:
    saved = save_batch(world.store, GenBatch(mode="custom", topic="等差数列", topic_ids=["math.seq.arith"],
                                             session_id=session_id, requested=4), gen_items())
    return saved.question_ids


def imported(world: SimpleNamespace, text: str, answer: str | None, options: list[tuple[str, str]] = (),
             qtype: str = "answer") -> int:
    from contracts.library import SplitOption, SplitQuestion

    with world.store.db.connect() as conn:
        if conn.execute("SELECT 1 FROM papers WHERE id = 'pp00000000imp'").fetchone() is None:
            conn.execute("INSERT INTO papers (id, title, source, sha, status, created_at, updated_at)"
                         " VALUES ('pp00000000imp', '某卷', 'upload', NULL, 'ready', 0, 0)")
        nxt = conn.execute("SELECT COALESCE(MAX(ord) + 1, 0) FROM questions WHERE paper_id = 'pp00000000imp'"
                           ).fetchone()[0]
    q = SplitQuestion(key=f"q{nxt + 1}", label=str(nxt + 1), qtype=qtype, text=text, regions=[], confidence=1.0,
                      options=[SplitOption(label=a, text=b) for a, b in options])
    qid = world.store.add_question("pp00000000imp", nxt, q, None, 0)
    if answer is not None:
        with world.store.db.connect() as conn:
            conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, ?, 'inline')", (qid, answer))
    return qid


# ---------------------------------------------------------------- practice_questions in a chat turn


def test_practice_questions_runs_the_set_and_ends_the_turn(world, runtime) -> None:
    sid = new_session(world)
    events, client = turn(world, sid, "出两道等差数列的题练练",
                          Call("practice_questions", {"topic": "等差数列求和", "count": 2,
                                                      "question_types": ["choice", "fill_in_blank", "coding"],
                                                      "difficulty": "medium"}))
    [call] = runtime.calls
    assert call["request"] == {"mode": "custom", "count": 2, "question_types": ["choice", "fill_in_blank"],
                               "difficulty": "medium", "topic": "等差数列求和"}
    assert call["session_id"] == sid
    assert "学生：出两道等差数列的题练练" in call["trace"] and "主题：等差数列求和" in call["trace"]
    [done] = tool_done(events)
    assert done["ok"] is True and done["summary"] == "出成 2 道"
    assert len(client.calls) == 1  # terminal: no second round
    assert [e["t"] for e in events][-1] == "done"
    assert not any(e["t"] == "para" and "不该有" in e["text"] for e in events)
    tool_tab = next(e for e in events if e["t"] == "tool")
    assert tool_tab["name"] == "practice_questions" and "show" not in tool_tab  # the topic is not on the tool row


PLAN = json.dumps({"analysis": "一道选择、一道填空", "templates": [
    {"question_id": "q_1", "topic": "等差数列求和", "question_type": "choice", "difficulty": "medium"},
    {"question_id": "q_2", "topic": "等差数列通项", "question_type": "fill_in_blank", "difficulty": "easy"}]},
    ensure_ascii=False)
Q_CHOICE_JSON = json.dumps({"question_type": "choice", "question": "已知等差数列 $a_3=5$，$a_7=13$，则 $S_9$ 等于多少？",
                            "options": {"A": "72", "B": "81", "C": "90", "D": "99"}, "correct_answer": "B",
                            "explanation": "SECRET-EXPL-1：公差为 2，首项为 1。"}, ensure_ascii=False)
Q_BLANK_JSON = json.dumps({"question_type": "fill_in_blank", "question": "等差数列 $1, 3, 5, \\dots$ 的第 $10$ 项是 ____。",
                           "correct_answer": "19", "explanation": "SECRET-EXPL-2：首项加九个公差。"}, ensure_ascii=False)


def test_with_the_practice_runtime_the_cards_stream_and_the_turn_ends(world) -> None:
    """The real ``practice.run_set`` (WP14-3a) on a chat turn: plan + one call per question, two practice cards and the
    set card in the same turn, no answer on the wire, the turn ends with the tool."""
    pytest.importorskip("tutor.agentic.practice")
    sid = new_session(world)
    client = FakeChatClient([
        Round(text="好，出两道。", calls=(Call("practice_questions", {"topic": "等差数列", "count": 2}),)),
        Round(text="``PLAN``\n" + PLAN),
        Round(text="``FINISH``\n" + Q_CHOICE_JSON),
        Round(text="``FINISH``\n" + Q_BLANK_JSON),
        Round(text="不该有这一轮。"),
    ])
    target = ModelTarget(client=client, model="m-1", label="fake:m-1", binding="fake")
    hub = TurnHub(world.agent, lambda role: target, AgentSpend(), tool_env=env_factory(world.deps))

    async def go() -> list[dict[str, Any]]:
        state, t = hub.start(sid, TurnCreate(text="出两道等差数列的题练练"))
        assert state == "started"
        await asyncio.wait_for(t.task, 20)
        return t.events.events

    events = asyncio.run(go())
    shown = [e["card"] for e in events if e["t"] == "card"]
    assert shown[-1]["kind"] == "practice_set" and shown[-1]["completed"] == 2
    practice = {c["question_id"]: c for c in shown if c["kind"] == "practice"}  # re-sent in place once stored
    assert len(practice) == 2 and all(c.get("library_question_id") for c in practice.values())
    assert len(client.calls) == 4  # the chat round, the plan, two questions; no round after the tool
    assert [e["t"] for e in events][-1] == "done"
    wire = json.dumps(events, ensure_ascii=False)
    assert "SECRET-EXPL" not in wire
    assert sorted(c["index"] for c in practice.values()) == [1, 2]
    [done] = tool_done(events)
    assert done["ok"] is True and done["summary"] == "出成 2 道"
    assert pq.sets_today(world.deps, sid) == 1  # the set card and its batch count once


def test_count_is_held_to_five_and_a_topic_is_needed(world, runtime) -> None:
    sid = new_session(world)
    env = ToolEnv(deps=world.deps, session_id=sid, session=world.sessions.get(sid))
    tool = pq.PracticeQuestionsTool()
    assert tool.request_of(env, {"topic": "数列", "count": 9})["count"] == 5
    assert tool.request_of(env, {"topic": "数列"})["count"] == 3
    with pytest.raises(pq.Refused) as no_topic:
        tool.request_of(env, {"count": 2})
    assert no_topic.value.code == "topic_required"
    assert tool.request_of(env, {"mimic_question_ids": [7, "8", True, -1, 7]}) == {
        "mode": "mimic", "count": 3, "question_ids": [7, 8]}


def test_mimic_message_reads_the_students_own_text(world, runtime) -> None:
    sid = new_session(world)
    world.sessions.add_message(sid, "user", "chat", STUDENT)
    mid = next(m["id"] for m in world.sessions.messages(sid) if m["text"] == STUDENT)
    rewritten = "已知等差数列 a_1=5，公差 4，求 a_20"
    turn(world, sid, "照这道题出两道类似的",
         Call("practice_questions", {"mimic_message_id": mid, "count": 2, "topic": rewritten}))
    [call] = runtime.calls
    [qid] = call["request"]["question_ids"]
    assert call["request"]["mode"] == "mimic"
    with world.store.db.connect() as conn:
        row = conn.execute("SELECT paper_id, text FROM questions WHERE id = ?", (qid,)).fetchone()
        assert (row["paper_id"], row["text"]) == (CHAT_PAPER_ID, STUDENT)  # the stored message, not the model's
        assert conn.execute("SELECT COUNT(*) FROM questions WHERE text = ?", (rewritten,)).fetchone()[0] == 0
    # the same message again reuses the same library question
    env = ToolEnv(deps=world.deps, session_id=sid, session=world.sessions.get(sid))
    assert pq.message_question(world.deps, sid, mid) == qid
    assert pq.PracticeQuestionsTool().request_of(env, {"mimic_message_id": mid})["question_ids"] == [qid]


def test_mimic_message_zero_is_the_problem_the_student_just_sent(world, runtime) -> None:
    """V14-FIX1: the model never sees message ids, so ``mimic_message_id = 0`` names the turn's own message (the eval:
    Haiku retold the student's problem in ``topic`` instead, 0/2)."""
    sid = new_session(world)
    asked = STUDENT + "。给我出两道类似的题练练"
    turn(world, sid, asked, Call("practice_questions", {"mimic_message_id": 0, "count": 2}))
    [call] = runtime.calls
    [qid] = call["request"]["question_ids"]
    assert call["request"]["mode"] == "mimic" and "topic" not in call["request"]
    with world.store.db.connect() as conn:
        row = conn.execute("SELECT paper_id, text FROM questions WHERE id = ?", (qid,)).fetchone()
    assert (row["paper_id"], row["text"]) == (CHAT_PAPER_ID, asked)


def test_mimic_message_zero_falls_back_to_the_latest_problem(world, runtime) -> None:
    sid = new_session(world)
    world.sessions.add_message(sid, "user", "chat", STUDENT)
    turn(world, sid, "照刚才那道题出两道", Call("practice_questions", {"mimic_message_id": 0}))
    [call] = runtime.calls
    [qid] = call["request"]["question_ids"]
    with world.store.db.connect() as conn:
        assert conn.execute("SELECT text FROM questions WHERE id = ?", (qid,)).fetchone()["text"] == STUDENT
    # no problem anywhere in the session: refused, nothing run
    other = new_session(world)
    events, _ = turn(world, other, "出几道题", Call("practice_questions", {"mimic_message_id": 0}))
    assert tool_done(events)[-1]["ok"] is False and len(runtime.calls) == 1


def test_the_tool_tells_the_model_to_pass_the_message() -> None:
    spec = pq.PracticeQuestionsTool().get_definition()
    assert "ALWAYS pass mimic_message_id" in spec.description and "0 means" in spec.description
    param = next(p for p in spec.parameters if p.name == "mimic_message_id")
    assert param.minimum == 0 and "0 =" in param.description


def test_mimic_message_must_be_the_students_message_in_this_session(world, runtime) -> None:
    sid, other = new_session(world), new_session(world)
    world.sessions.add_message(other, "user", "chat", STUDENT)
    world.sessions.add_message(sid, "tutor", "reply", "已知数列 a_1=1，求 a_2")
    elsewhere = next(m["id"] for m in world.sessions.messages(other) if m["text"] == STUDENT)
    tutor = next(m["id"] for m in world.sessions.messages(sid) if m["role"] == "tutor")
    for mid in (elsewhere, tutor, 999999):
        events, _ = turn(world, sid, "出题", Call("practice_questions", {"mimic_message_id": mid}))
        assert tool_done(events)[-1]["ok"] is False
    assert runtime.calls == []


def test_the_sixth_set_of_a_day_is_refused(world, runtime) -> None:
    sid = new_session(world)
    now = time.time()
    with world.store.db.connect() as conn:
        for i in range(5):
            conn.execute("INSERT INTO gen_batches (id, paper_id, learner_id, session_id, mode, topic, topic_ids_json,"
                         " point_ref, mimic_of_json, requested, completed, failed, prompt_sha, model, created_at)"
                         " VALUES (?, NULL, NULL, ?, 'custom', '', '[]', NULL, '[]', 3, 3, 0, '', '', ?)",
                         (f"gb00000000000{i}", sid, now - i))
        # yesterday's and another session's batches do not count
        conn.execute("INSERT INTO gen_batches (id, paper_id, learner_id, session_id, mode, topic, topic_ids_json,"
                     " point_ref, mimic_of_json, requested, completed, failed, prompt_sha, model, created_at)"
                     " VALUES ('gb0000000000y1', NULL, NULL, 'other', 'custom', '', '[]', NULL, '[]', 3, 3, 0, '',"
                     " '', ?)", (now,))
    assert pq.sets_today(world.deps, sid, now) == 5
    assert pq.sets_today(world.deps, sid, now + 86400) == 0
    events, client = turn(world, sid, "再出一组", Call("practice_questions", {"topic": "等差数列"}))
    [done] = tool_done(events)
    assert done["ok"] is False and runtime.calls == []
    assert len(client.calls) == 2 and "今天已经出过 5 组" in repr(client.calls[1])


def test_four_sets_leave_room_for_a_fifth(world, runtime) -> None:
    sid = new_session(world)
    with world.store.db.connect() as conn:
        for i in range(4):
            conn.execute("INSERT INTO gen_batches (id, paper_id, learner_id, session_id, mode, topic, topic_ids_json,"
                         " point_ref, mimic_of_json, requested, completed, failed, prompt_sha, model, created_at)"
                         " VALUES (?, NULL, NULL, ?, 'custom', '', '[]', NULL, '[]', 3, 3, 0, '', '', ?)",
                         (f"gb00000000001{i}", sid, time.time()))
    turn(world, sid, "再出一组", Call("practice_questions", {"topic": "等差数列"}))
    assert len(runtime.calls) == 1


def test_nothing_made_lets_the_model_say_so(world, runtime) -> None:
    runtime.outcome = {"set_id": "gb0123456789ab", "requested": 3, "completed": 0, "failed": 3,
                       "reason": "quiz_failed"}
    sid = new_session(world)
    events, client = turn(world, sid, "出题", Call("practice_questions", {"topic": "等差数列"}))
    assert tool_done(events)[0]["ok"] is False
    assert len(client.calls) == 2  # not terminal: the model tells the student


def test_not_in_guided_learning_and_not_without_the_runtime(world, monkeypatch) -> None:
    sid = new_session(world)
    tool = pq.PracticeQuestionsTool()
    token = bind_env(ToolEnv(deps=world.deps, session_id=sid, mode="mastery"))
    try:
        got = asyncio.run(tool.execute(topic="等差数列"))
        assert got.success is False and "mastery_quiz" in got.content
    finally:
        bind_env(None)
    _ = token
    monkeypatch.setattr(pq, "_runtime", lambda: None)
    bind_env(ToolEnv(deps=world.deps, session_id=sid, mode="chat"))
    try:
        got = asyncio.run(tool.execute(topic="等差数列"))
        assert got.success is False and not got.terminate_turn
    finally:
        bind_env(None)


def test_the_trace_has_text_messages_only(world) -> None:
    sid = new_session(world)
    world.sessions.add_message(sid, "user", "chat", "我想练等差数列")
    world.agent.add_card(sid, {"kind": "check", "question_id": "c1", "prompt": "检查题题面", "question_type": "short",
                               "options": [], "grader": "judge"}, "t1", secret={"answer": "SECRET-42"})
    trace = pq.exploration_trace(world.deps, sid, {"topic": "等差数列", "count": 3})
    assert "我想练等差数列" in trace and "SECRET-42" not in trace and "检查题题面" not in trace


def test_nothing_is_logged(world, runtime, caplog) -> None:
    sid = new_session(world)
    with caplog.at_level("DEBUG"):
        turn(world, sid, "出两道等差数列的题练练", Call("practice_questions", {"topic": "等差数列求和", "count": 2}))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "等差数列" not in text and "practice_questions: set gb0123456789ab, 2 of 2" in text


def test_the_tool_is_in_the_catalog() -> None:
    from tutor.agentic.tools.builtin_specs import BUILTIN_TOOL_SPEC_BY_NAME

    tool = BUILTIN_TOOL_SPEC_BY_NAME["practice_questions"].create()
    schema = tool.get_definition().to_openai_schema()["function"]
    assert schema["parameters"]["properties"]["count"]["maximum"] == 5


# ---------------------------------------------------------------- library_questions: generated and keyed


def test_library_questions_returns_generated_questions_without_answers(world) -> None:
    gen = save_gen(world)
    letter = imported(world, "等差数列中 a_1=1，d=2，则 a_3 等于多少？下列选项中选出正确的一项。", "C",
                      [("A", "3"), ("B", "4"), ("C", "5"), ("D", "6")], qtype="choice")
    prose = imported(world, "证明等差数列的通项公式 a_n=a_1+(n-1)d 成立，写出完整的证明过程。", "用数学归纳法证明即可")
    value = imported(world, "等差数列中 a_1=2，d=3，求 a_10 的值，写出计算过程和结果。", "29")
    from tutor.agentic.tools.library_questions import LibraryQuestionsTool, key_flags

    with world.store.db.connect() as conn:
        rows = {r["id"]: r for r in conn.execute(
            "SELECT q.id, q.qtype, p.source FROM questions q JOIN papers p ON p.id = q.paper_id")}
        every = key_flags(conn, rows)
    assert [every[q] for q in gen] == [(True, True), (True, True), (True, True), (True, False)]
    assert (every[letter], every[prose], every[value]) == ((False, True), (False, False), (False, True))
    hits = search(world.deps, query="等差数列", topic=None, learner=None, limit=5)
    assert len(hits) == 5 and any(h["generated"] for h in hits)
    assert all((h["generated"], h["keyed"]) == every[h["id"]] for h in hits)
    bind_env(ToolEnv(deps=world.deps, session_id="s1"))
    try:
        got = asyncio.run(LibraryQuestionsTool().execute(query="等差数列", limit=5))
    finally:
        bind_env(None)
    body = got.content + json.dumps(got.metadata, ensure_ascii=False)
    for secret in ("S_9=9a_5", "a_5=a_2+3d=9", "公差为 0 时", "倒序相加", "用数学归纳法", "9\\\\times9=81"):
        assert secret not in body
    assert "生成的练习题" in got.content and set(got.metadata["generated"]) <= set(gen)


# ---------------------------------------------------------------- mastery_quiz(library_question_id)


@pytest.fixture
def mastery(tmp_path_factory, world):
    from tutor.agentic.learning import grading, seams
    from tutor.agentic.runtime.registry.tool_registry import reset_tool_registry
    from tutor.agentic.tools.mastery_tool import MasteryBuildTool, MasteryStatusTool

    seams.configure_learner_db(tmp_path_factory.mktemp("learner") / "learner.db")
    seams.set_session_store(None)
    seams.set_aux_completion(None)
    seams.set_assessment_sink(None)
    grading.set_value_judge(None)
    grading.set_quiz_verifier(None)
    reset_tool_registry()
    path_id = "path_practice"
    asyncio.run(MasteryBuildTool().execute(_mastery_path_id=path_id, mode="replace", modules=[
        {"name": "数列", "knowledge_points": [{"name": "等差数列求和", "type": "procedure"}]}]))
    status = json.loads(asyncio.run(MasteryStatusTool().execute(_mastery_path_id=path_id)).content)
    kp = _first_kp(status)
    bind_env(ToolEnv(deps=world.deps, session_id="s-mastery", mode="mastery"))
    yield SimpleNamespace(path_id=path_id, kp=kp)
    bind_env(None)
    seams.configure_learner_db(None)
    seams.set_session_store(None)
    grading.set_value_judge(None)
    grading.set_quiz_verifier(None)
    reset_tool_registry()


def _first_kp(status: Any) -> str:
    if isinstance(status, dict):
        for key in ("knowledge_point_id", "current_knowledge_point_id"):
            if isinstance(status.get(key), str) and status[key]:
                return status[key]
        for value in status.values():
            found = _first_kp(value)
            if found:
                return found
    if isinstance(status, list):
        for item in status:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item.get("type"):
                return item["id"]
            found = _first_kp(item)
            if found:
                return found
    return ""


def quiz(mastery: SimpleNamespace, **kw: Any) -> Any:
    from tutor.agentic.tools.mastery_tool import MasteryQuizTool

    return asyncio.run(MasteryQuizTool().execute(_mastery_path_id=mastery.path_id,
                                                 knowledge_point_id=mastery.kp, **kw))


def grade(mastery: SimpleNamespace, answer: str) -> dict[str, Any]:
    from tutor.agentic.tools.mastery_tool import MasteryGradeTool

    return json.loads(asyncio.run(MasteryGradeTool().execute(_mastery_path_id=mastery.path_id,
                                                             answer=answer)).content)


def test_mastery_quiz_takes_the_answer_from_gen_keys(world, mastery) -> None:
    assert mastery.kp
    gen = save_gen(world)
    got = quiz(mastery, library_question_id=gen[0], question="模型改写的题", expected_answer="80",
               question_type="short")
    assert got.success, got.content
    card = got.metadata["mastery_question"]
    assert card["prompt"] == Q_VALUE and card["library_question_id"] == gen[0]
    shown = {k: v for k, v in card.items() if k not in ("question_id", "prompt")}  # ids are random hex
    assert "81" not in json.dumps(shown, ensure_ascii=False) and "9\\times9" not in json.dumps(shown)
    assert grade(mastery, "81")["is_correct"] is True  # the model's 80 was ignored


def test_mastery_quiz_poses_a_generated_choice_with_its_options(world, mastery) -> None:
    gen = save_gen(world)
    got = quiz(mastery, library_question_id=gen[1], expected_answer="A")
    assert got.success, got.content
    card = got.metadata["mastery_question"]
    bodies = {o["label"]: o["body"] for o in card["options"]}
    assert sorted(bodies.values()) == ["11", "5", "7", "9"]
    right = next(label for label, body in bodies.items() if body == "9")
    assert grade(mastery, right)["is_correct"] is True


def test_mastery_quiz_true_false_keeps_its_order(world, mastery) -> None:
    gen = save_gen(world)
    got = quiz(mastery, library_question_id=gen[2])
    assert got.success, got.content
    assert [o["body"] for o in got.metadata["mastery_question"]["options"]] == ["对", "错"]
    assert grade(mastery, "B")["is_correct"] is True


def test_mastery_quiz_reads_an_imported_answer_only_when_gradable(world, mastery) -> None:
    value = imported(world, "等差数列中 a_1=2，d=3，求 a_10 的值，写出计算过程和结果。", "29")
    prose = imported(world, "证明等差数列的通项公式 a_n=a_1+(n-1)d 成立，写出完整的证明过程。", "用数学归纳法证明即可")
    none = imported(world, "等差数列中 a_1=1，d=1，求前 10 项和，写出计算过程和结果。", None)
    for qid in (prose, none, 987654):
        got = quiz(mastery, library_question_id=qid, question="自己写的题", expected_answer="1")
        assert got.success is False and "cannot be posed" in got.content
    got = quiz(mastery, library_question_id=value)
    assert got.success, got.content
    assert grade(mastery, "29")["is_correct"] is True


def test_library_question_id_is_a_single_question(world, mastery) -> None:
    gen = save_gen(world)
    got = quiz(mastery, library_question_id=gen[0], questions=[
        {"knowledge_point_id": mastery.kp, "question": "1+1", "expected_answer": "2"},
        {"knowledge_point_id": mastery.kp, "question": "2+2", "expected_answer": "4"}])
    assert got.success is False and "library_question_id" in got.content


def test_question_key_never_leaves_the_server(world) -> None:
    gen = save_gen(world)
    key = question_key(world.library, gen[0])
    assert key is not None and key.answer == "81" and key.question_type == "short" and key.generated
    assert question_key(world.library, gen[3]).question_type == "open"
    assert question_key(None, gen[0]) is None


# ---------------------------------------------------------------- the prompt packs


def test_the_new_prompt_versions_are_loaded() -> None:
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    pm = get_prompt_manager()
    assert pm.resolve("agentic_chat").name == "agentic_chat.v3.yaml"  # V14-FIX1
    assert pm.resolve("mastery_loop").name == "mastery_loop.v4.yaml"  # V13-UX1
    chat = pm.load_prompts("chat", "agentic_chat", "zh")
    loop = pm.load_prompts("capabilities.mastery", "mastery_loop", "zh")
    assert "practice_questions" in chat["runtime_policy"] and "mimic_message_id" in chat["runtime_policy"]
    assert "library_question_id" in loop["playbook"]
    root = Path(pm.resolve("agentic_chat")).parent
    v1 = (root / "agentic_chat.v1.yaml").read_text(encoding="utf-8")
    v2 = (root / "agentic_chat.v2.yaml").read_text(encoding="utf-8")
    v3 = (root / "agentic_chat.v3.yaml").read_text(encoding="utf-8")
    assert "practice_questions" not in v1 and v2.count("\n") == v1.count("\n") + 3
    # V14-FIX1: v3 = v2 + the explicit mimic rule (a typed problem → mimic_message_id 0, not retold in topic)
    assert v3.count("\n") == v2.count("\n") + 3 and "mimic_message_id：就是学生刚发的这条消息写 0" in v3
