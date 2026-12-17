"""V14-FIX1 (docs/handoff/V14-FIX1.md): the pipeline side of the fixes after the real-model eval.

* the explore rounds are a strict cap: a model that calls a tool in every round makes exactly two explore calls (no
  forced-finish call), the last round is told to finish, and the plan still gets the tool results;
* a question that points at a figure it does not have (「如图」) is repaired once with ``figure_missing``, and dropped
  when the repair still points at one;
* the prompt pack in use is ``question_pipeline.v2.yaml`` (v1 untouched).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from agentic_loop_fakes import Call, ScriptedChatClient, Turn

from tutor.agentic.agents.question.capability import practice_key_check
from tutor.agentic.agents.question.pipeline import QuestionPipeline, QuizTemplate
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.stream import StreamEventType
from tutor.agentic.runtime.agentic.client import set_client_factory
from tutor.agentic.runtime.stream_bus import StreamBus
from tutor.agentic.services.llm.capabilities import set_capability_overrides

PLAN = json.dumps({"analysis": "一道填空", "templates": [
    {"question_id": "q_1", "topic": "等差数列通项", "question_type": "fill_in_blank", "difficulty": "easy"}]},
    ensure_ascii=False)
Q_BLANK = json.dumps({"question_type": "fill_in_blank", "question": "等差数列 $1, 3, 5, \\dots$ 的第 $10$ 项是 ____。",
                      "correct_answer": "19", "explanation": "首项加九个公差。"}, ensure_ascii=False)
Q_FIGURE = json.dumps({"question_type": "fill_in_blank",
                       "question": "如图，正方体 $ABCD-A_1B_1C_1D_1$ 的棱长为 $2$，则对角线 $AC_1$ 的长是 ____。",
                       "correct_answer": "2\\sqrt{3}", "explanation": "体对角线等于棱长乘根号三。"}, ensure_ascii=False)
Q_WORDS = json.dumps({"question_type": "fill_in_blank",
                      "question": "正方体 $ABCD-A_1B_1C_1D_1$ 的棱长为 $2$，则体对角线 $AC_1$ 的长是 ____。",
                      "correct_answer": "2\\sqrt{3}", "explanation": "体对角线等于棱长乘根号三。"}, ensure_ascii=False)
LOOKUP = Call("library_questions", {"topic": "等差数列"})


@pytest.fixture
def tools_on() -> None:
    set_capability_overrides("openai", "test-model", {"supports_tools": True})


def _pipeline(**kwargs: Any) -> QuestionPipeline:
    from tutor.agentic.agents.question.request_config import build_question_runtime_config
    from tutor.agentic.services.config.loader import load_question_base_config

    return QuestionPipeline(language="zh",
                            runtime_config=build_question_runtime_config(base_config=load_question_base_config()),
                            **kwargs)


async def _run(client: ScriptedChatClient, coro_factory) -> tuple[Any, list[Any]]:
    set_client_factory(lambda config: client)
    bus = StreamBus()
    result = await coro_factory(bus)
    await bus.close()
    return result, [event async for event in bus.subscribe()]


def _system(call: dict[str, Any]) -> str:
    return str(call["messages"][0]["content"])


# ---------------------------------------------------------------- the explore cap


async def test_explore_that_keeps_calling_tools_makes_two_calls(tools_on) -> None:
    client = ScriptedChatClient([
        Turn(text="``TOOL``\n查一下题库。", calls=(LOOKUP,)),
        Turn(text="``TOOL``\n再查一次。", calls=(LOOKUP,)),  # the last round ignores the notice: no third call
        Turn(text="``PLAN``\n" + PLAN),
        Turn(text="``FINISH``\n" + Q_BLANK),
    ])
    payload, events = await _run(client, lambda bus: _pipeline().run(
        context=UnifiedContext(user_message="等差数列", session_id="s1", language="zh"),
        user_message="等差数列", num_questions=1, stream=bus))
    explore = [c for c in client.calls if "这一步是出题探索" in _system(c)]
    assert len(explore) == 2 and client.call_count == 2 + 1 + 1
    assert payload["summary"]["completed"] == 1
    last = json.dumps(explore[1]["messages"][-1], ensure_ascii=False)
    assert "最后一轮" in last and "FINISH" in last
    assert "最后一轮" not in json.dumps(explore[0]["messages"], ensure_ascii=False)
    # the plan still reads both tool rounds
    plan = next(c for c in client.calls if "这一步是出题规划" in _system(c))
    assert json.dumps(plan["messages"], ensure_ascii=False).count("library_questions") >= 2
    assert not [e for e in events if e.type == StreamEventType.ERROR]


async def test_explore_that_finishes_in_round_two_is_unchanged(tools_on) -> None:
    client = ScriptedChatClient([
        Turn(text="``TOOL``\n查一下题库。", calls=(LOOKUP,)),
        Turn(text="``FINISH``\n好的，这组题练等差数列。现在开始出这组题。"),
        Turn(text="``PLAN``\n" + PLAN),
        Turn(text="``FINISH``\n" + Q_BLANK),
    ])
    payload, events = await _run(client, lambda bus: _pipeline().run(
        context=UnifiedContext(user_message="等差数列", session_id="s1", language="zh"),
        user_message="等差数列", num_questions=1, stream=bus))
    assert client.call_count == 4 and payload["summary"]["completed"] == 1
    preface = "".join(e.content for e in events if e.type == StreamEventType.CONTENT and e.stage == "exploring")
    assert "现在开始出这组题" in preface


async def test_a_protocol_slip_in_explore_does_not_add_a_call(tools_on) -> None:
    client = ScriptedChatClient([
        Turn(text="没有标签的一段话。"),  # protocol violation: costs its round
        Turn(text="``TOOL``\n查一下。", calls=(LOOKUP,)),
        Turn(text="``PLAN``\n" + PLAN),
        Turn(text="``FINISH``\n" + Q_BLANK),
    ])
    payload, _ = await _run(client, lambda bus: _pipeline().run(
        context=UnifiedContext(user_message="等差数列", session_id="s1", language="zh"),
        user_message="等差数列", num_questions=1, stream=bus))
    assert len([c for c in client.calls if "这一步是出题探索" in _system(c)]) == 2
    assert payload["summary"]["completed"] == 1


# ---------------------------------------------------------------- figures


async def test_a_figure_reference_is_repaired_once(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_FIGURE), Turn(text="``FINISH``\n" + Q_WORDS)])
    payload, events = await _run(client, lambda bus: _pipeline(key_check=practice_key_check()).run(
        context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
        templates_override=[QuizTemplate("q_1", "空间几何", "fill_in_blank", "medium")], stream=bus))
    assert client.call_count == 2
    repair = client.calls[1]
    assert "这一步是修题" in _system(repair) and "figure_missing" in _system(repair)
    assert "figure_missing" in json.dumps(repair["messages"][1:], ensure_ascii=False)
    assert payload["summary"]["completed"] == 1


async def test_a_figure_reference_left_after_the_repair_drops_the_question(tools_on) -> None:
    client = ScriptedChatClient([Turn(text="``FINISH``\n" + Q_FIGURE), Turn(text="``FINISH``\n" + Q_FIGURE)])
    payload, events = await _run(client, lambda bus: _pipeline(key_check=practice_key_check()).run(
        context=UnifiedContext(session_id="s1"), user_message="x", num_questions=1,
        templates_override=[QuizTemplate("q_1", "空间几何", "fill_in_blank", "medium")], stream=bus))
    assert client.call_count == 2
    assert not [e for e in events if e.metadata.get("call_kind") == "quiz_question_emitted"]
    failed = [e for e in events if e.metadata.get("trace_kind") == "quiz_question_failed"]
    assert failed and "figure_missing" in failed[0].metadata["issues"]
    assert payload["summary"]["completed"] == 0 and payload["summary"]["failed"] == 1


# ---------------------------------------------------------------- the pack


def test_question_pipeline_v2_is_loaded_and_v1_is_kept() -> None:
    from tutor.agentic.services.prompt.manager import get_prompt_manager

    pm = get_prompt_manager()
    assert pm.resolve("question_pipeline").name == "question_pipeline.v2.yaml"
    pack = pm.load_prompts("question", "question_pipeline", "zh")
    assert "如图" in pack["quiz_step"]["system"] and "figure_missing" in pack["repair"]["system"]
    assert "FINISH" in pack["protocol"]["last_round"]
    root = Path(pm.resolve("question_pipeline")).parent
    v1 = (root / "question_pipeline.v1.yaml").read_text(encoding="utf-8")
    assert "figure_missing" not in v1 and "last_round" not in v1
    # the mock recognises the stages by these phrases: unchanged
    for phrase in ("这一步是出题探索", "这一步是出题规划", "这一步是写一道题", "这一步是修题"):
        assert phrase in (root / "question_pipeline.v2.yaml").read_text(encoding="utf-8")
