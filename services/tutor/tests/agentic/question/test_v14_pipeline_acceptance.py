"""WP14-1 acceptance (docs/V14-ARCH.md §9.2): the ported pipeline driven by a scripted client, end to end.

* call counts: custom = explore 2 + plan 1 + 1 per question; mimic = 1 per question; ``explore=False`` skips the
  explore loop; a reasoning-only plan is retried once at low effort; broken JSON is repaired once;
* cache shape: the plan and per-question system prompts are byte-identical within a batch (and the plan's does not
  depend on the count);
* no answers on the stream: question events, the result envelope and every other event carry no answer,
  explanation or ``verify``; the whole pair reaches ``on_question``;
* the capability: request validation, mimic from library rows, the follow-up branch, reason codes;
* the port itself: no ``deeptutor.`` reference under ``tutor/agentic``, every import of
  ``agents/question`` (function-level included) resolves and none points at a cut module.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import time
from pathlib import Path
from typing import Any

import pytest
from agentic_loop_fakes import Call, ScriptedChatClient, Turn

from tutor.agentic.agents.question.capability import DeepQuestionCapability
from tutor.agentic.agents.question.pipeline import QuestionPipeline, QuizPair, QuizTemplate
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.stream import StreamEventType
from tutor.agentic.runtime.agentic.client import set_client_factory
from tutor.agentic.runtime.stream_bus import StreamBus
from tutor.agentic.services.llm.capabilities import set_capability_overrides

AGENTIC = Path(__file__).resolve().parents[3] / "tutor" / "agentic"

PLAN = json.dumps(
    {
        "analysis": "一道选择、一道填空",
        "templates": [
            {"question_id": "q_1", "topic": "等差数列求和", "question_type": "choice", "difficulty": "medium"},
            {"question_id": "q_2", "topic": "等差数列通项", "question_type": "fill_in_blank", "difficulty": "easy"},
        ],
    },
    ensure_ascii=False,
)
Q_CHOICE = json.dumps(
    {
        "question_type": "choice",
        "question": "已知等差数列 $a_3=5$，$a_7=13$，则 $S_9$ 等于多少？",
        "options": {"A": "72", "B": "81", "C": "90", "D": "99"},
        "correct_answer": "B",
        "explanation": "SECRET-EXPL-1：公差为 2，首项为 1。",
        "verify": "9*(1+17)/2=81",
    },
    ensure_ascii=False,
)
Q_BLANK = json.dumps(
    {
        "question_type": "fill_in_blank",
        "question": "等差数列 $1, 3, 5, \\dots$ 的第 $10$ 项是 ____。",
        "correct_answer": "19",
        "explanation": "SECRET-EXPL-2：首项加九个公差。",
    },
    ensure_ascii=False,
)
SECRETS = ("SECRET-EXPL-1", "SECRET-EXPL-2", "9*(1+17)/2=81")


def _custom_script() -> list[Any]:
    return [
        Turn(text="``TOOL``\n查一下题库。", calls=(Call("library_questions", {"topic": "等差数列"}),)),
        Turn(text="``FINISH``\n好的，这组题练等差数列，侧重求和。现在开始出这组题。"),
        Turn(text="``PLAN``\n" + PLAN),
        Turn(text="``FINISH``\n" + Q_CHOICE),
        Turn(text="``FINISH``\n" + Q_BLANK),
    ]


@pytest.fixture
def tools_on() -> None:
    set_capability_overrides("openai", "test-model", {"supports_tools": True})


def _install(client: ScriptedChatClient) -> None:
    set_client_factory(lambda config: client)


async def _drive(coro_factory, bus: StreamBus) -> tuple[Any, list[Any]]:
    result = await coro_factory()
    await bus.close()
    return result, [event async for event in bus.subscribe()]


def _no_secrets(events: list[Any], secrets: tuple[str, ...] = SECRETS) -> None:
    for event in events:
        blob = json.dumps(
            {"content": event.content, "metadata": event.metadata}, ensure_ascii=False, default=str
        )
        for secret in secrets:
            assert secret not in blob, (event.type, secret)


def _pipeline(**kwargs: Any) -> QuestionPipeline:
    from tutor.agentic.agents.question.request_config import build_question_runtime_config
    from tutor.agentic.services.config.loader import load_question_base_config

    return QuestionPipeline(
        language="zh",
        runtime_config=build_question_runtime_config(base_config=load_question_base_config()),
        **kwargs,
    )


# ---------------------------------------------------------------- call counts and shapes


async def test_custom_batch_is_explore_two_plan_one_and_one_per_question(tools_on) -> None:
    client = ScriptedChatClient(_custom_script())
    _install(client)
    delivered: list[tuple[QuizPair, int, int]] = []

    def on_question(pair: QuizPair, index: int, total: int) -> dict[str, Any]:
        delivered.append((pair, index, total))
        return {"library_question_id": 100 + index, "correct_answer": "LEAK?"}

    pipeline = _pipeline(on_question=on_question)
    bus = StreamBus()
    ctx = UnifiedContext(user_message="等差数列", session_id="s1", language="zh",
                         memory_context="<learner>高一 · 人教版</learner>")
    payload, events = await _drive(
        lambda: pipeline.run(context=ctx, user_message="等差数列", num_questions=2, stream=bus), bus
    )

    assert client.call_count == 2 + 1 + 2
    # The explore loop really called the library search (no env bound here: it answers "unavailable").
    assert any(e.type == StreamEventType.TOOL_CALL and e.content == "library_questions" for e in events)
    stages = [e.stage for e in events if e.type == StreamEventType.STAGE_START]
    assert stages == ["exploring", "planning", "quizzing"]

    # Two answer-free cards, in order, with the sink's public extra and nothing else from it.
    cards = [e for e in events if e.metadata.get("call_kind") == "quiz_question_emitted"]
    assert [c.metadata["question_index"] for c in cards] == [0, 1]
    first = cards[0].metadata["qa_pair"]
    assert first["card_type"] == "choice" and [o["label"] for o in first["options"]] == ["A", "B", "C", "D"]
    assert first["library_question_id"] == 100
    assert "correct_answer" not in first and "LEAK?" not in json.dumps(first, ensure_ascii=False)
    assert cards[1].metadata["qa_pair"]["card_type"] == "short"  # "19" reads as a value
    assert cards[0].content.endswith("- D. 99")  # the stem and options, nothing after them
    _no_secrets(events)

    # The whole pair (answers included) went to the sink.
    assert [p.correct_answer for p, _, _ in delivered] == ["B", "19"]
    assert delivered[0][0].verify == "9*(1+17)/2=81"
    assert QuestionPipeline.server_qa_dict(delivered[0][0])["answer"] == "B"
    assert ctx.extension("practice")["pairs"] == [p for p, _, _ in delivered]

    summary = payload["summary"]
    assert summary["completed"] == 2 and summary["failed"] == 0 and summary["asked"] == 2
    assert payload["response"].startswith("好的")
    results = [e for e in events if e.type == StreamEventType.RESULT]
    assert len(results) == 1 and results[0].metadata["summary"]["results"][0]["qa_pair"]["library_question_id"] == 100

    # The learner block reached the explore and per-question prompts.
    assert "高一 · 人教版" in client.calls[0]["messages"][1]["content"]
    assert "高一 · 人教版" in client.calls[3]["messages"][1]["content"]


async def test_per_question_and_plan_system_prompts_are_byte_stable(tools_on) -> None:
    client = ScriptedChatClient(_custom_script())
    _install(client)
    bus = StreamBus()
    await _drive(lambda: _pipeline().run(context=UnifiedContext(session_id="s1"), user_message="等差数列",
                                         num_questions=2, stream=bus), bus)
    q1, q2 = client.calls[3]["messages"], client.calls[4]["messages"]
    assert q1[0]["content"] == q2[0]["content"]  # cache: question 2 reads question 1's system prompt
    assert "## 本批共享材料" in q1[0]["content"] and "等差数列通项" in q1[0]["content"]
    assert "第 1/2 题" in q1[1]["content"] and "第 2/2 题" in q2[1]["content"]
    assert "这一步是写一道题" in q1[0]["content"]
    assert "这一步是出题探索" in client.calls[0]["messages"][0]["content"]
    assert "这一步是出题规划" in client.calls[2]["messages"][0]["content"]
    # The second question sees the first one as "already written".
    assert "$S_9$" in q2[1]["content"]

    # A batch of another size: the plan and explore system prompts do not change.
    other = ScriptedChatClient(
        [Turn(text="``FINISH``\n好。"), Turn(text="``PLAN``\n" + PLAN), Turn(text="``FINISH``\n" + Q_CHOICE),
         Turn(text="``FINISH``\n" + Q_BLANK)]
    )
    _install(other)
    bus = StreamBus()
    await _drive(lambda: _pipeline().run(context=UnifiedContext(session_id="s2"), user_message="数列",
                                         num_questions=5, stream=bus), bus)
    assert other.calls[1]["messages"][0]["content"] == client.calls[2]["messages"][0]["content"]
    assert other.calls[0]["messages"][0]["content"] == client.calls[0]["messages"][0]["content"]
    assert "5" in other.calls[1]["messages"][1]["content"]


async def test_mimic_is_one_call_per_question(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_CHOICE), Turn(text="``FINISH``\n" + Q_BLANK)])
    _install(client)
    templates = [
        QuizTemplate("q_1", "参考 1", "choice", "medium", source="mimic", reference_question="已知……求 S_9。",
                     reference_answer="PRINTED-KEY", reference_id=7),
        QuizTemplate("q_2", "参考 2", "fill_in_blank", "easy", source="mimic", reference_question="第 10 项是____。",
                     reference_id=8),
    ]
    bus = StreamBus()
    payload, events = await _drive(
        lambda: _pipeline().run(context=UnifiedContext(session_id="s1"), user_message="", num_questions=2,
                                templates_override=templates, stream=bus),
        bus,
    )
    assert client.call_count == 2
    assert [e.stage for e in events if e.type == StreamEventType.STAGE_START] == ["quizzing"]
    # The printed answer goes to the model side only.
    assert "PRINTED-KEY" in client.calls[0]["messages"][1]["content"]
    _no_secrets(events, SECRETS + ("PRINTED-KEY",))
    assert payload["mode"] == "mimic" and payload["summary"]["completed"] == 2


async def test_explore_false_skips_the_explore_loop(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``PLAN``\n" + PLAN), Turn(text="``FINISH``\n" + Q_CHOICE),
                                 Turn(text="``FINISH``\n" + Q_BLANK)])
    _install(client)
    bus = StreamBus()
    payload, events = await _drive(
        lambda: _pipeline().run(context=UnifiedContext(session_id="s1"), user_message="等差数列", num_questions=2,
                                explore=False, exploration_trace="学生在聊天里说想练等差数列。", stream=bus),
        bus,
    )
    assert client.call_count == 3
    assert [e.stage for e in events if e.type == StreamEventType.STAGE_START] == ["planning", "quizzing"]
    assert "学生在聊天里说想练等差数列" in client.calls[0]["messages"][1]["content"]
    assert payload["response"] == ""


async def test_reasoning_only_plan_is_retried_once_at_low_effort(tools_on) -> None:
    client = ScriptedChatClient([
        Turn(text="", reasoning="想了很久……", finish="length"),
        Turn(text="``PLAN``\n" + PLAN),
        Turn(text="``FINISH``\n" + Q_CHOICE),
        Turn(text="``FINISH``\n" + Q_BLANK),
    ])
    _install(client)
    bus = StreamBus()
    payload, _ = await _drive(
        lambda: _pipeline().run(context=UnifiedContext(session_id="s1"), user_message="等差数列", num_questions=2,
                                explore=False, stream=bus),
        bus,
    )
    assert client.call_count == 4
    assert client.calls[0].get("reasoning_effort") is None
    assert client.calls[1]["reasoning_effort"] == "low"
    assert payload["summary"]["completed"] == 2


async def test_broken_json_is_repaired_once(tools_on) -> None:
    broken = json.dumps({"question_type": "choice", "question": "已知等差数列 $a_3=5$，$a_7=13$，则 $S_9$ 等于多少？",
                         "options": {"A": "72", "B": "81", "C": "90"}, "correct_answer": "B",
                         "explanation": "SECRET-EXPL-1"}, ensure_ascii=False)
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + broken), Turn(text="``FINISH``\n" + Q_CHOICE)])
    _install(client)
    template = QuizTemplate("q_1", "等差数列求和", "choice", "medium")
    bus = StreamBus()
    payload, events = await _drive(
        lambda: _pipeline().run(context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
                                templates_override=[template], stream=bus),
        bus,
    )
    assert client.call_count == 2
    assert "这一步是修题" in client.calls[1]["messages"][0]["content"]
    assert "choice_options_must_be_a_to_d" in client.calls[1]["messages"][1]["content"]
    assert payload["summary"]["completed"] == 1
    _no_secrets(events)


async def test_a_question_whose_key_check_fails_twice_is_not_shown(tools_on) -> None:
    """``verify`` judged bad before and after the repair: no card, counted failed, error ``quiz_failed``."""
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_CHOICE), Turn(text="``FINISH``\n" + Q_CHOICE)])
    _install(client)
    seen: list[bool] = []

    def key_check(template: QuizTemplate, payload: dict[str, Any], *, previous: list[QuizPair], final: bool):
        seen.append(final)
        return {"issues": ["answer_fails_verify"], "verified": "none"}

    bus = StreamBus()
    payload, events = await _drive(
        lambda: _pipeline(key_check=key_check).run(
            context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
            templates_override=[QuizTemplate("q_1", "等差数列求和", "choice", "medium")], stream=bus),
        bus,
    )
    assert seen == [False, True]
    assert not [e for e in events if e.metadata.get("call_kind") == "quiz_question_emitted"]
    failed = [e for e in events if e.metadata.get("trace_kind") == "quiz_question_failed"]
    assert failed and failed[0].metadata["issues"] == ["answer_fails_verify"]
    errors = [e for e in events if e.type == StreamEventType.ERROR]
    assert errors and errors[0].metadata["code"] == "quiz_failed"
    assert payload["summary"]["completed"] == 0 and payload["summary"]["failed"] == 1
    _no_secrets(events)


async def test_verified_key_marks_the_card(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_CHOICE)])
    _install(client)
    bus = StreamBus()
    _, events = await _drive(
        lambda: _pipeline(key_check=lambda t, p, **k: {"issues": [], "verified": "ok", "grader": "choice"}).run(
            context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
            templates_override=[QuizTemplate("q_1", "等差数列求和", "choice", "medium")], stream=bus),
        bus,
    )
    card = next(e for e in events if e.metadata.get("call_kind") == "quiz_question_emitted")
    assert card.metadata["qa_pair"]["verified"] is True


async def test_budget_stop_keeps_what_was_written(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_CHOICE)])
    _install(client)
    calls = {"n": 0}

    def should_stop() -> bool:
        calls["n"] += 1
        return calls["n"] > 1  # after the first question

    templates = [QuizTemplate("q_1", "a", "choice", "medium"), QuizTemplate("q_2", "b", "choice", "medium")]
    bus = StreamBus()
    payload, events = await _drive(
        lambda: _pipeline(should_stop=should_stop).run(
            context=UnifiedContext(session_id="s1"), user_message="x", num_questions=2,
            templates_override=templates, stream=bus),
        bus,
    )
    assert client.call_count == 1
    assert payload["summary"]["stopped"] == "budget" and payload["summary"]["completed"] == 1
    assert any(e.metadata.get("code") == "budget" for e in events if e.type == StreamEventType.PROGRESS)


async def test_batch_call_budget_stops_before_the_next_question(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_CHOICE)])
    _install(client)
    pipeline = _pipeline(budgets={"batch": {"calls_base": 0, "calls_per_question": 0}})
    bus = StreamBus()
    payload, _ = await _drive(
        lambda: pipeline.run(context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
                             templates_override=[QuizTemplate("q_1", "a", "choice", "medium")], stream=bus),
        bus,
    )
    # 0 calls allowed: the first question is not even asked.
    assert client.call_count == 0 and payload["summary"]["stopped"] == "budget"


# ---------------------------------------------------------------- the capability


async def test_capability_custom_turn_and_topic_required(tools_on) -> None:
    client = ScriptedChatClient(_custom_script())
    _install(client)
    got: list[QuizPair] = []
    ctx = UnifiedContext(session_id="s1", language="zh",
                         config_overrides={"mode": "custom", "topic": "等差数列", "count": 2})
    ctx.extension("practice").update({"on_question": lambda p, i, n: got.append(p), "key_check": None})
    bus = StreamBus()
    _, events = await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    assert client.call_count == 5 and [p.correct_answer for p in got] == ["B", "19"]
    _no_secrets(events)

    bus = StreamBus()
    empty = UnifiedContext(session_id="s1", config_overrides={"mode": "custom"})
    _, events = await _drive(lambda: DeepQuestionCapability().run(empty, bus), bus)
    errors = [e for e in events if e.type == StreamEventType.ERROR]
    assert [e.metadata["code"] for e in errors] == ["topic_required"]
    assert errors[0].content == "出题需要一个主题。"


async def test_capability_plan_failure_ends_with_a_reason_code(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``PLAN``\n{}"), Turn(text="``PLAN``\n{}")])
    _install(client)
    ctx = UnifiedContext(session_id="s1", config_overrides={"topic": "数列", "count": 2})
    ctx.extension("practice").update({"explore": False, "key_check": None})
    bus = StreamBus()
    _, events = await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    errors = [e for e in events if e.type == StreamEventType.ERROR]
    assert [e.metadata["code"] for e in errors] == ["plan_unusable"]
    assert not [e for e in events if e.type == StreamEventType.CONTENT]  # upstream streamed the exception text


async def test_capability_mimic_from_the_library(tools_on, tmp_path: Path) -> None:
    from tutor.library.db import LibraryDB

    db = LibraryDB(tmp_path / "library.db")
    now = time.time()
    with db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES ('p1', '样卷', 'upload', 'ready', ?, ?)", (now, now))
        for ord_, fig in ((1, 0), (2, 1), (3, 0)):
            conn.execute("INSERT INTO questions (paper_id, ord, qtype, text, has_figure, created_at, updated_at)"
                         " VALUES ('p1', ?, 'blank', ?, ?, ?, ?)", (ord_, f"第 {ord_} 题：数列的第 10 项是____。", fig,
                                                                    now, now))
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_BLANK), Turn(text="``FINISH``\n" + Q_BLANK)])
    _install(client)
    ctx = UnifiedContext(session_id="s1", config_overrides={"mode": "mimic", "paper_id": "p1"})
    ctx.extension("practice").update({"library": type("L", (), {"db": db})(), "key_check": None})
    bus = StreamBus()
    _, events = await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    assert client.call_count == 2
    result = next(e for e in events if e.type == StreamEventType.RESULT)
    assert result.metadata["summary"]["skipped_figures"] == 1
    assert result.metadata["mode"] == "mimic"

    # A paper with nothing to mimic: mimic_empty, no model call.
    with db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES ('p2', '空卷', 'upload', 'ready', ?, ?)", (now, now))
    client2 = ScriptedChatClient([])
    _install(client2)
    ctx = UnifiedContext(session_id="s1", config_overrides={"mode": "mimic", "paper_id": "p2"})
    ctx.extension("practice").update({"library": type("L", (), {"db": db})()})
    bus = StreamBus()
    _, events = await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    assert client2.call_count == 0
    assert [e.metadata["code"] for e in events if e.type == StreamEventType.ERROR] == ["mimic_empty"]


async def test_capability_followup_is_one_call_without_the_answer_before_grading() -> None:
    client = ScriptedChatClient([Turn(text="先想想公差怎么求。")])
    _install(client)
    qctx = {"question_id": "q_1", "question": "等差数列 $1,3,5,\\dots$ 的第 10 项是 ____。", "question_type": "short",
            "correct_answer": "SECRET-19", "explanation": "SECRET-EXPL"}
    ctx = UnifiedContext(session_id="s1", user_message="怎么做", metadata={"question_followup_context": qctx})
    bus = StreamBus()
    _, events = await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    assert client.call_count == 1
    sent = json.dumps(client.calls[0]["messages"], ensure_ascii=False)
    assert "SECRET" not in sent and "这一步是题目追问" in sent
    contents = [e.content for e in events if e.type == StreamEventType.CONTENT]
    assert contents == ["先想想公差怎么求。"]

    # Graded: the reference answer is in the context.
    client = ScriptedChatClient([Turn(text="公差是 2。")])
    _install(client)
    ctx = UnifiedContext(session_id="s1", user_message="为什么",
                         metadata={"question_followup_context": {**qctx, "is_correct": False, "user_answer": "17"}})
    bus = StreamBus()
    await _drive(lambda: DeepQuestionCapability().run(ctx, bus), bus)
    assert "SECRET-19" in json.dumps(client.calls[0]["messages"], ensure_ascii=False)


def test_default_key_check_is_practice_keys(tmp_path: Path) -> None:
    """Without a ``key_check`` hook the capability checks keys with ``agentic/practice_keys.py`` (WP14-2)."""
    pytest.importorskip("tutor.agentic.practice_keys")
    from tutor.agentic.agents.question.capability import practice_key_check

    check = practice_key_check()
    assert check is not None
    template = QuizTemplate("q_1", "t", "fill_in_blank", "easy")
    got = check(template, {"question": "等差数列 1, 3, 5 的第 10 项是 ____。", "correct_answer": "略",
                           "explanation": "e", "options": None}, previous=[], final=False)
    assert "blank_not_value" in got["issues"]


# ---------------------------------------------------------------- the port itself


def test_no_upstream_package_references_under_agentic() -> None:
    hits = [
        f"{path.relative_to(AGENTIC)}:{n}"
        for path in AGENTIC.rglob("*")
        if path.is_file() and path.suffix in (".py", ".yaml")
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "deeptutor." in line
    ]
    assert hits == []


CUT_MODULES = ("coordinator", "tool_composition", "workspace_prompt", "base_agent", "pageindex", "parsing",
               "path_service", "sandbox", "sqlite_store", "question_extractor", "exam_mimic", "rag")


def test_every_import_of_the_question_package_resolves() -> None:
    """All imports (function-level included) of ``agents/question`` resolve, and none names a cut module."""
    package = AGENTIC / "agents" / "question"
    modules: set[str] = set()
    for path in package.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "import_module":
                arg = node.args[0] if node.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    modules.add(arg.value)
    assert modules, "no imports found"
    for name in sorted(modules):
        assert importlib.util.find_spec(name) is not None, name
        if name.startswith("tutor."):
            assert not any(part in CUT_MODULES for part in name.split(".")), name
