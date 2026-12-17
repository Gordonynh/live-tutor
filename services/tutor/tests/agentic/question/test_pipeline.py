# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/agents/question/test_pipeline.py, DeepTutor 1.6.15. Import prefix changed; Chinese prompt pack only;
# knowledge-base, PageIndex and MinerU cases replaced (tool surface, library mimic); history cases rewritten against
# sessions.db cards; the coding type replaced by true_false; answer-free emission and envelope asserted
# (docs/V14-ARCH.md §6.1); the summarizer default is off (§8.3).
"""Unit tests for the QuestionPipeline primitives.

These tests cover the pure helpers (plan parsing, payload normalization,
issue collection), structured per-question emission, and pipeline control
flow with stubbed LLM calls and a real StreamBus.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from tutor.agentic.agents.question.pipeline import (
    CALL_KIND_QUIZ_QUESTION,
    STAGE_QUIZZING,
    QuestionPipeline,
    QuestionPipelineError,
    QuizPair,
    QuizPlan,
    QuizTemplate,
)
from tutor.agentic.runtime.agentic import LabeledStepResult
from tutor.agentic.services.llm.reasoning_params import RETRY_REASONING_EFFORT

# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _make_pipeline(language: str = "zh") -> QuestionPipeline:
    """Build a pipeline with the stubbed LLM configuration (conftest)."""
    return QuestionPipeline(language=language)


class _StubStreamBus:
    """Captures every emission for assertion. No event ordering checks
    beyond ``contents`` containing what we expect."""

    def __init__(self) -> None:
        self.contents: list[dict[str, Any]] = []
        self.progress_events: list[dict[str, Any]] = []
        self.error_events: list[dict[str, Any]] = []

    async def content(
        self,
        text: str,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.contents.append(
            {"text": text, "source": source, "stage": stage, "metadata": metadata or {}}
        )

    async def progress(
        self,
        message: str,
        current: int = 0,
        total: int = 0,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.progress_events.append(
            {
                "message": message,
                "source": source,
                "stage": stage,
                "metadata": metadata or {},
            }
        )

    async def error(
        self,
        message: str,
        source: str = "",
        stage: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.error_events.append(
            {"message": message, "source": source, "stage": stage, "metadata": metadata or {}}
        )


# ---------------------------------------------------------------------------
# Plan completeness
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "valid_count"),
    [
        pytest.param("", 0, id="empty-response"),
        pytest.param('{"templates": [', 0, id="truncated-json"),
        pytest.param('{"templates": [{"topic": "Algebra"}]}', 1, id="partial-plan"),
        pytest.param(
            '{"templates": [{"topic": "Algebra"}, {"topic": "algebra"}]}',
            1,
            id="duplicate-topics",
        ),
        pytest.param(
            '{"templates": [{"topic": "Algebra"}, {"topic": "Geometry"}]}',
            2,
            id="complete-plan",
        ),
    ],
)
def test_a_plan_with_no_templates_fails_and_a_short_one_proceeds(
    monkeypatch, raw: str, valid_count: int
) -> None:
    """Two different outcomes, told apart by whether a quiz can exist at all.

    No templates is not a small quiz, it is no quiz: phase 3 iterates the
    templates, so an empty plan used to ship a zero-question result with no
    error anywhere (#1318). Fewer templates than asked is a smaller quiz, and
    three real questions are better than a failure — that case warns and continues.
    """
    from tutor.agentic.core.context import UnifiedContext
    from tutor.agentic.core.stream import StreamEventType
    from tutor.agentic.runtime.stream_bus import StreamBus

    pipeline = _make_pipeline()
    bus = StreamBus()
    context = UnifiedContext(user_message="quiz me", session_id="plan-test")
    monkeypatch.setattr(
        "tutor.agentic.agents.question.pipeline.build_openai_client", lambda config: object()
    )
    monkeypatch.setattr(pipeline, "_explore", AsyncMock(return_value=("", "exploration")))
    monkeypatch.setattr(
        pipeline,
        "_run_labeled_step",
        AsyncMock(return_value=LabeledStepResult(label="PLAN", text=raw)),
    )

    async def quiz_one(*, template: QuizTemplate, **kwargs: Any) -> QuizPair:
        return QuizPair(
            question_id=template.question_id,
            question=template.topic,
            question_type=template.question_type,
            correct_answer="42",
            explanation="A test answer.",
        )

    quiz = AsyncMock(side_effect=quiz_one)
    monkeypatch.setattr(pipeline, "_quiz_one", quiz)

    async def run():
        kwargs = dict(context=context, user_message="quiz me", num_questions=2, stream=bus)
        if valid_count == 0:
            with pytest.raises(QuestionPipelineError) as exc:
                await pipeline.run(**kwargs)
            assert "重试" in str(exc.value)
            assert exc.value.code == "plan_unusable"
        else:
            payload = await pipeline.run(**kwargs)
            assert payload["summary"]["success"] is True
        await bus.close()
        return [event async for event in bus.subscribe()]

    events = asyncio.run(run())
    if valid_count == 0:
        quiz.assert_not_awaited()
        errors = [event for event in events if event.type == StreamEventType.ERROR]
        assert errors and errors[0].metadata.get("code") == "plan_unusable"
        assert not any(event.type == StreamEventType.RESULT for event in events)
    else:
        assert quiz.await_count == valid_count
        assert any(event.type == StreamEventType.RESULT for event in events)
        # A short plan still says so, so nobody reads the smaller quiz as the
        # one they asked for.
        warned = any(
            event.type == StreamEventType.PROGRESS
            and f"{valid_count} 个模板" in (event.content or "")
            for event in events
        )
        assert warned or valid_count == 2


# ---------------------------------------------------------------------------
# parse_plan
# ---------------------------------------------------------------------------


def test_parse_plan_happy_path() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "analysis": "mix of recall + applied",
            "templates": [
                {"topic": "Definition of X", "question_type": "choice", "difficulty": "easy"},
                {"topic": "Apply X to Y", "question_type": "written", "difficulty": "medium"},
            ],
        }
    )
    plan = pipeline._parse_plan(raw, requested=2, allowed_types=[], target_difficulty="")
    assert plan.analysis == "mix of recall + applied"
    assert [t.topic for t in plan.templates] == ["Definition of X", "Apply X to Y"]
    assert [t.question_id for t in plan.templates] == ["q_1", "q_2"]
    assert plan.templates[0].question_type == "choice"
    assert plan.templates[1].difficulty == "medium"


def test_parse_plan_dedupes_topics_case_insensitive() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": "Matrix Multiplication", "question_type": "written"},
                {"topic": "matrix multiplication", "question_type": "choice"},
                {"topic": "Eigenvalues", "question_type": "written"},
            ]
        }
    )
    plan = pipeline._parse_plan(raw, requested=3, allowed_types=[], target_difficulty="")
    assert len(plan.templates) == 2
    assert plan.templates[0].topic == "Matrix Multiplication"
    assert plan.templates[1].topic == "Eigenvalues"


def test_parse_plan_respects_user_specified_type_and_difficulty() -> None:
    """When ``allowed_types`` restricts the set to a single type, every
    template must use that type. Difficulty override behaves the same way."""
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": "T1", "question_type": "choice", "difficulty": "easy"},
                {"topic": "T2", "question_type": "written", "difficulty": "hard"},
            ]
        }
    )
    plan = pipeline._parse_plan(
        raw, requested=2, allowed_types=["true_false"], target_difficulty="medium"
    )
    assert all(t.question_type == "true_false" for t in plan.templates)
    assert all(t.difficulty == "medium" for t in plan.templates)


def test_parse_plan_invalid_json_returns_empty() -> None:
    pipeline = _make_pipeline()
    plan = pipeline._parse_plan(
        "not even json", requested=3, allowed_types=[], target_difficulty=""
    )
    assert isinstance(plan, QuizPlan)
    assert plan.templates == []


def test_parse_plan_truncates_to_requested() -> None:
    pipeline = _make_pipeline()
    raw = json.dumps(
        {
            "templates": [
                {"topic": f"T{i}", "question_type": "written", "difficulty": "easy"}
                for i in range(5)
            ]
        }
    )
    plan = pipeline._parse_plan(raw, requested=2, allowed_types=[], target_difficulty="")
    assert len(plan.templates) == 2


# ---------------------------------------------------------------------------
# Payload normalization + issue collection
# ---------------------------------------------------------------------------


def test_normalize_choice_resolves_answer_text_to_key() -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "question": "What?",
        "options": {"A": "alpha", "B": "beta", "C": "gamma", "D": "delta"},
        "correct_answer": "beta",
        "explanation": "because",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    assert normalized["correct_answer"] == "B"
    assert set(normalized["options"].keys()) == {"A", "B", "C", "D"}


def test_collect_issues_choice_missing_keys() -> None:
    template = QuizTemplate(question_id="q_1", topic="t", question_type="choice", difficulty="easy")
    payload = {
        "question": "What?",
        "options": {"A": "x", "B": "y", "C": "z"},
        "correct_answer": "A",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert "choice_options_must_be_a_to_d" in issues


def test_collect_issues_written_must_not_have_options() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload = {
        # live-tutor: a stem of at least 20 characters (docs/V14-ARCH.md §6.4).
        "question": "Explain X in a few sentences, with one example.",
        "options": {"A": "x", "B": "y", "C": "z", "D": "w"},
        "correct_answer": "Because…",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    # Normalization strips options for non-choice types — so the issue surfaces
    # only when the LLM emits a choice-looking shape (single A-D answer key)
    # AND options got stripped during normalization. Here options are stripped
    # so the structural issue disappears; what remains is the answer-key smell.
    assert normalized["options"] is None
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert issues == []  # answer text "Because…" is not a single A-D key


def test_collect_issues_written_answer_looks_like_key() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload = {
        "question": "Which is right?",
        "correct_answer": "B",
        "explanation": "ok",
    }
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert "non_choice_correct_answer_looks_like_option_key" in issues


def test_collect_issues_missing_fields() -> None:
    template = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    payload: dict[str, Any] = {"question": "  ", "correct_answer": "", "explanation": ""}
    normalized = QuestionPipeline._normalize_quiz_payload(template, payload)
    issues = QuestionPipeline._collect_quiz_issues(template, normalized)
    assert {"missing_question", "missing_correct_answer", "missing_explanation"} <= set(issues)


# ---------------------------------------------------------------------------
# _emit_quiz_question — structured event shape
# ---------------------------------------------------------------------------


def test_emit_quiz_question_structures_metadata() -> None:
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    qa_pair = QuizPair(
        question_id="q_2",
        question="Solve x.",
        question_type="written",
        correct_answer="42",
        explanation="because",
        topic="algebra",
        difficulty="easy",
    )
    asyncio.run(pipeline._emit_quiz_question(stream=bus, qa_pair=qa_pair, index=1, total=3))
    assert len(bus.contents) == 1
    event = bus.contents[0]
    assert event["source"] == "deep_question"
    assert event["stage"] == STAGE_QUIZZING
    meta = event["metadata"]
    assert meta["call_kind"] == CALL_KIND_QUIZ_QUESTION
    assert meta["trace_role"] == "quiz_question"
    assert meta["question_index"] == 1
    assert meta["total_questions"] == 3
    # qa_pair is the structured payload the turn runtime reads to render the card
    assert meta["qa_pair"]["question_id"] == "q_2"
    assert meta["qa_pair"]["question_type"] == "written"
    # live-tutor (§6.1): no answer anywhere in the event.
    assert "correct_answer" not in meta["qa_pair"] and "explanation" not in meta["qa_pair"]
    assert "42" not in event["text"] and "because" not in event["text"]
    assert "42" not in json.dumps(meta, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Quiz history loader (sessions.db cards)
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_session_store(tmp_path: Path):
    from tutor.sessions.store import SessionStore

    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    return store


def _card(store: Any, sid: str, card: dict[str, Any], turn_id: str) -> None:
    store.add_message(
        sid,
        "tutor",
        card["kind"],
        "",
        extra_json=json.dumps({"turn_id": turn_id, "card": card}, ensure_ascii=False),
        secret_json=json.dumps({"answer": "SECRET-SHOULD-NOT-BE-READ"}),
    )


def _graded(qid: str, prompt: str, *, outcome: str | None, answer: str, kind: str = "practice") -> dict[str, Any]:
    card: dict[str, Any] = {"kind": kind, "question_id": qid, "prompt": prompt, "question_type": "short",
                            "grader": "judge"}
    if outcome is not None:
        card["result"] = {"question_id": qid, "outcome": outcome, "grader": "judge",
                          "learner_answer": answer, "correct_body": "4" if qid == "q_1" else "9"}
    return card


def test_history_loader_returns_session_scoped_entries(tmp_session_store) -> None:
    """Two sessions' worth of graded cards; the loader returns only the
    target session's graded entries, oldest first, with is_correct=None when
    the learner gave no answer (and nothing for an ungraded card)."""
    from tutor.agentic.agents.question.history import load_session_quiz_history

    store = tmp_session_store
    s1 = store.create(None, mode="practice", title="quiz session")["id"]
    s2 = store.create(None, mode="practice", title="other session")["id"]
    _card(store, s1, _graded("q_1", "What is 2+2?", outcome="right", answer="4"), "t1")
    _card(store, s1, _graded("q_2", "What is 3*3?", outcome="wrong", answer="8", kind="check"), "t1")
    _card(store, s1, _graded("q_3", "What is e^0?", outcome="unclear", answer=""), "t2")
    _card(store, s1, _graded("q_4", "Not graded yet", outcome=None, answer=""), "t2")
    _card(store, s2, _graded("q_1", "OTHER SESSION should not leak", outcome="right", answer="x"), "t99")

    entries = asyncio.run(load_session_quiz_history(s1, store=store))
    questions = [e.question for e in entries]
    assert "OTHER SESSION should not leak" not in questions
    assert questions == ["What is 2+2?", "What is 3*3?", "What is e^0?"]  # chronological, graded only
    assert entries[0].is_correct is True
    assert entries[1].is_correct is False
    # Unanswered entry: no learner answer, so loader surfaces None
    # (so the prompt renders "unknown" instead of misleadingly "incorrect").
    assert entries[2].is_correct is None
    assert entries[2].user_answer == ""
    assert entries[0].correct_answer == "4"
    assert all("SECRET" not in e.correct_answer for e in entries)


def test_history_loader_returns_empty_for_unknown_session(tmp_session_store) -> None:
    from tutor.agentic.agents.question.history import load_session_quiz_history

    entries = asyncio.run(load_session_quiz_history("", store=tmp_session_store))
    assert entries == []
    entries = asyncio.run(load_session_quiz_history("does-not-exist", store=tmp_session_store))
    assert entries == []
    # No store bound at all: fails closed.
    assert asyncio.run(load_session_quiz_history("s1")) == []


# ---------------------------------------------------------------------------
# Tool wiring — the model must get native schemas for the mounted tools, or it
# improvises fake ``tool_calls`` JSON inside the THINK body.
# ---------------------------------------------------------------------------


def test_tool_schemas_are_the_library_search_only() -> None:
    """Replaces upstream's knowledge-base case: the surface is ``library_questions`` (docs/V14-ARCH.md §3.3),
    whatever the turn had on, and the schema the model receives forbids extra properties."""
    from tutor.agentic.core.context import UnifiedContext
    from tutor.agentic.services.llm.capabilities import set_capability_overrides

    set_capability_overrides("openai", "test-model", {"supports_tools": True})
    pipeline = QuestionPipeline(language="zh", kb_name="demo-kb", enabled_tools=None)
    ctx = UnifiedContext(user_message="test", session_id="s1", metadata={}, knowledge_bases=["demo-kb"])

    assert pipeline._resolved_tools(ctx) == ["library_questions"]
    assert pipeline._use_native_tools(ctx) is True
    schemas = pipeline._build_llm_tool_schemas(ctx)
    names = [s["function"]["name"] for s in schemas if isinstance(s, dict)]
    assert names == ["library_questions"]
    assert schemas[0]["function"]["parameters"]["additionalProperties"] is False


def test_use_native_tools_false_when_no_tools_resolved() -> None:
    """If no tool is mounted for this turn, ``_use_native_tools`` must return
    False so we don't pass an empty tools array while the prompt still
    mentions tools. Otherwise the model invents calls in text."""
    from tutor.agentic.core.context import UnifiedContext
    from tutor.agentic.services.llm.capabilities import set_capability_overrides

    set_capability_overrides("openai", "test-model", {"supports_tools": True})
    pipeline = QuestionPipeline(language="zh", enabled_tools=[])
    ctx = UnifiedContext(user_message="test", session_id="s1", metadata={}, enabled_tools=[])
    assert pipeline._resolved_tools(ctx) == []
    assert pipeline._use_native_tools(ctx) is False
    # The turn may also withhold built-ins.
    pipeline = QuestionPipeline(language="zh")
    ctx = UnifiedContext(user_message="test", allowed_builtin_tools=[])
    assert pipeline._use_native_tools(ctx) is False


def test_unconfigured_generation_tools_are_not_exposed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Question mode must not advertise media tools that cannot run."""
    from tutor.agentic.agents.question import pipeline as pipeline_module
    from tutor.agentic.core.context import UnifiedContext

    monkeypatch.setattr(pipeline_module, "PRACTICE_TOOLS", ("imagegen", "videogen", "library_questions"))
    pipeline = _make_pipeline()
    monkeypatch.setattr(pipeline.registry, "get", lambda name: object())
    resolved = pipeline._resolved_tools(UnifiedContext(user_message="test"))

    assert resolved == ["library_questions"]


# ---------------------------------------------------------------------------
# Mimic mode — templates_override path
# ---------------------------------------------------------------------------


def test_reference_block_renders_for_mimic_templates() -> None:
    """mimic templates expose the library question + its printed answer
    so the quiz step can shadow / paraphrase the source. custom templates
    get the no-reference placeholder instead, so the model knows to
    invent the stem."""
    pipeline = _make_pipeline()

    custom = QuizTemplate(
        question_id="q_1", topic="t", question_type="written", difficulty="medium"
    )
    block_custom = pipeline._render_reference_block(custom)
    assert "无参考题" in block_custom or block_custom.startswith("（")

    mimic = QuizTemplate(
        question_id="q_1",
        topic="t",
        question_type="written",
        difficulty="medium",
        source="mimic",
        reference_question="证明：等差数列的前 n 项和公式。",
        reference_answer="倒序相加……",
    )
    block_mimic = pipeline._render_reference_block(mimic)
    assert "参考题" in block_mimic
    assert "等差数列" in block_mimic
    assert "参考答案" in block_mimic


def test_build_result_payload_mode_mimic() -> None:
    """``is_mimic=True`` flips the envelope's ``mode`` + ``summary.source``
    so topic-driven and library-driven sets can be told apart."""
    pipeline = _make_pipeline()
    plan = QuizPlan(
        analysis="from-exam",
        templates=[
            QuizTemplate(
                question_id="q_1",
                topic="Hermitian eigenvalues",
                question_type="written",
                difficulty="medium",
                source="mimic",
                reference_question="ref Q",
                reference_answer="ref A",
                reference_id=17,
            )
        ],
    )
    qa = QuizPair(
        question_id="q_1",
        question="Prove …",
        question_type="written",
        correct_answer="the-answer",
        explanation="the-explanation",
        topic="Hermitian eigenvalues",
        difficulty="medium",
    )

    payload_mimic = pipeline._build_result_payload(plan, [qa], is_mimic=True)
    assert payload_mimic["mode"] == "mimic"
    assert payload_mimic["summary"]["source"] == "exam"
    # source / reference id ride along on the template snapshot; the printed answer does not (§6.1).
    assert payload_mimic["summary"]["templates"][0]["source"] == "mimic"
    assert payload_mimic["summary"]["templates"][0]["reference_id"] == 17
    blob = json.dumps(payload_mimic, ensure_ascii=False)
    for secret in ("ref A", "the-answer", "the-explanation"):
        assert secret not in blob
    # Upstream fell back to the question Markdown (with answers) as the mimic response.
    assert payload_mimic["response"] == ""

    payload_custom = pipeline._build_result_payload(plan, [qa], is_mimic=False)
    assert payload_custom["mode"] == "custom"
    assert payload_custom["summary"]["source"] == "topic"


def test_run_with_templates_override_skips_explore_and_plan(monkeypatch) -> None:
    """``templates_override`` is the mimic-mode hook: when provided, the
    pipeline must jump straight to the quiz phase. This guards against a
    refactor accidentally re-enabling the explore / plan calls for mimic
    (which would burn extra LLM rounds and clobber the fixed template list
    with one the LLM invented).
    """
    from tutor.agentic.core.context import UnifiedContext

    pipeline = QuestionPipeline(language="zh")
    ctx = UnifiedContext(
        user_message="please quiz me",
        session_id="s1",
        metadata={},
        enabled_tools=[],
        knowledge_bases=[],
    )

    explore_calls: list[None] = []
    plan_calls: list[None] = []
    quiz_calls: list[QuizTemplate] = []

    async def _fake_explore(**kwargs: Any) -> str:
        explore_calls.append(None)
        return "should not run"

    async def _fake_plan(**kwargs: Any) -> QuizPlan:
        plan_calls.append(None)
        return QuizPlan(analysis="", templates=[])

    async def _fake_quiz_one(*, template: QuizTemplate, **kwargs: Any) -> QuizPair:
        quiz_calls.append(template)
        return QuizPair(
            question_id=template.question_id,
            question=template.reference_question or template.topic,
            question_type=template.question_type,
            correct_answer="A",
            explanation="…",
            topic=template.topic,
            difficulty=template.difficulty,
        )

    async def _fake_emit(**kwargs: Any) -> None:
        return None

    from contextlib import asynccontextmanager

    bus = _StubStreamBus()

    @asynccontextmanager
    async def _fake_stage(*args: Any, **kwargs: Any):
        yield None

    async def _fake_result(payload: dict[str, Any], **kwargs: Any) -> None:
        bus.contents.append({"text": "result", "metadata": payload})

    bus.stage = _fake_stage  # type: ignore[attr-defined]
    bus.result = _fake_result  # type: ignore[attr-defined]

    monkeypatch.setattr(pipeline, "_explore", _fake_explore)
    monkeypatch.setattr(pipeline, "_plan", _fake_plan)
    monkeypatch.setattr(pipeline, "_quiz_one", _fake_quiz_one)
    monkeypatch.setattr(pipeline, "_emit_quiz_question", _fake_emit)
    monkeypatch.setattr(
        "tutor.agentic.agents.question.pipeline.build_openai_client",
        lambda config: object(),
    )

    templates = [
        QuizTemplate(
            question_id="q_1",
            topic="ref topic 1",
            question_type="written",
            difficulty="medium",
            source="mimic",
            reference_question="Q1?",
            reference_answer="A1",
        ),
        QuizTemplate(
            question_id="q_2",
            topic="ref topic 2",
            question_type="written",
            difficulty="medium",
            source="mimic",
            reference_question="Q2?",
            reference_answer="A2",
        ),
    ]

    payload = asyncio.run(
        pipeline.run(
            context=ctx,
            user_message="please quiz me",
            num_questions=2,
            templates_override=templates,
            stream=bus,
        )
    )

    assert explore_calls == [], "explore must NOT run when templates_override is set"
    assert plan_calls == [], "plan must NOT run when templates_override is set"
    assert [t.question_id for t in quiz_calls] == ["q_1", "q_2"]
    assert payload["mode"] == "mimic"
    assert payload["summary"]["source"] == "exam"
    assert payload["summary"]["template_count"] == 2


# ---------------------------------------------------------------------------
# Exploration trace rendering + protocol-label stripping
# ---------------------------------------------------------------------------


def test_strip_protocol_label_removes_only_leading_label() -> None:
    """Only the leading protocol label should be stripped; later occurrences
    (e.g., the model referencing ``THINK`` inside its own prose) must stay
    so the rendered trace remains faithful."""
    assert (
        QuestionPipeline._strip_protocol_label(
            "``THINK``\nfirst I need to check ``TOOL`` mounting."
        )
        == "first I need to check ``TOOL`` mounting."
    )
    assert QuestionPipeline._strip_protocol_label("``FINISH``\nDone.") == "Done."
    assert QuestionPipeline._strip_protocol_label("no label here") == "no label here"


def test_render_exploration_trace_walks_messages_in_order() -> None:
    """Walks a synthetic post-initial message buffer and asserts the
    rendered markdown contains an iteration block per assistant THINK,
    one per tool_call, and one per role=tool result. The final FINISH
    block must appear last so downstream phases read the closing
    synthesis after the tool history."""
    pipeline = _make_pipeline()

    messages = [
        {"role": "assistant", "content": "``THINK``\nI should look up the topic."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_abc",
                    "type": "function",
                    "function": {
                        "name": "library_questions",
                        "arguments": json.dumps({"topic": "等差数列"}, ensure_ascii=False),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_abc",
            "content": "1. [#12] 某卷 · 第 3 题 · 中 已知等差数列……",
        },
        {"role": "user", "content": "(protocol nudge — should be filtered)"},
        {"role": "assistant", "content": "``THINK``\nGood, I have grounding now."},
    ]

    rendered = pipeline._render_exploration_trace(
        messages, finish_text="I researched X; now let me generate 3 questions."
    )

    indices = []
    for marker in [
        "迭代 1 —— 思考",
        "迭代 2 —— 工具调用：library_questions",
        "迭代 2 —— 工具结果：library_questions",
        "迭代 3 —— 思考",
        "最终探索前言",
    ]:
        idx = rendered.find(marker)
        assert idx != -1, f"missing trace section: {marker!r}\n--- rendered ---\n{rendered}"
        indices.append(idx)
    assert indices == sorted(indices)

    # The protocol nudge (role=user) must NOT bleed into the trace.
    assert "protocol nudge" not in rendered
    # Tool call args block must include the arguments verbatim.
    assert "等差数列" in rendered
    # The leading ``THINK`` label must be stripped from rendered thoughts.
    assert "``THINK``" not in rendered
    # FINISH text is at the bottom.
    assert rendered.rstrip().endswith("I researched X; now let me generate 3 questions.")


def test_render_exploration_trace_empty_inputs_uses_marker() -> None:
    pipeline = _make_pipeline()
    rendered = pipeline._render_exploration_trace([], finish_text="")
    # The YAML's empty marker should surface so the planner prompt isn't
    # left with a dangling section header.
    assert rendered.strip().startswith("（")


# ---------------------------------------------------------------------------
# Runtime config wiring
# ---------------------------------------------------------------------------


def test_runtime_config_overrides_max_iterations_and_summarizer_tokens() -> None:
    """``QuestionPipeline.__init__`` must honor the runtime_config payload
    that ``DeepQuestionCapability`` builds via
    ``build_question_runtime_config``."""
    pipeline = QuestionPipeline(
        language="zh",
        runtime_config={
            "exploring": {
                "max_iterations": 12,
                "tool_summarizer": {"enabled": True, "max_tokens": 1234},
            }
        },
    )
    assert pipeline.max_explore_iterations == 12
    assert pipeline.tool_summarizer_enabled is True
    assert pipeline.tool_summarizer_max_tokens == 1234


def test_runtime_config_falls_back_to_defaults_when_missing() -> None:
    """A missing / empty ``exploring`` block must not crash __init__; the
    module-level defaults take over (live-tutor: 2 rounds, summarizer off)."""
    from tutor.agentic.agents.question.pipeline import DEFAULT_MAX_EXPLORE_ITERATIONS
    from tutor.agentic.services.config.loader import DEFAULT_QUESTION_PARAMS

    pipeline = QuestionPipeline(language="zh", runtime_config={})
    assert pipeline.max_explore_iterations == DEFAULT_MAX_EXPLORE_ITERATIONS == 2
    assert pipeline.tool_summarizer_enabled is False
    assert (
        pipeline.tool_summarizer_max_tokens
        == DEFAULT_QUESTION_PARAMS["tool_summarizer"]["max_tokens"]
    )


def test_build_question_runtime_config_reads_capabilities_section() -> None:
    from tutor.agentic.agents.question.request_config import (
        build_question_runtime_config,
    )

    rc = build_question_runtime_config(
        base_config={
            "capabilities": {
                "deep_question": {
                    "exploring": {
                        "max_iterations": 10,
                        "tool_summarizer": {"enabled": False, "max_tokens": 500},
                    }
                }
            }
        }
    )
    assert rc["exploring"]["max_iterations"] == 10
    assert rc["exploring"]["tool_summarizer"]["enabled"] is False
    assert rc["exploring"]["tool_summarizer"]["max_tokens"] == 500


def test_build_question_runtime_config_defaults_when_unconfigured() -> None:
    from tutor.agentic.agents.question.request_config import (
        build_question_runtime_config,
    )
    from tutor.agentic.services.config.loader import load_question_base_config

    rc = build_question_runtime_config(base_config=None)
    assert rc["exploring"]["max_iterations"] == 8
    assert rc["exploring"]["tool_summarizer"]["enabled"] is True
    assert rc["exploring"]["tool_summarizer"]["max_tokens"] == 800
    # live-tutor: the capability always passes the base config of docs/V14-ARCH.md §8.3.
    rc = build_question_runtime_config(base_config=load_question_base_config())
    assert rc["exploring"]["max_iterations"] == 2
    assert rc["exploring"]["tool_summarizer"]["enabled"] is False


# ---------------------------------------------------------------------------
# Tool Summarizer — substitution + streaming
# ---------------------------------------------------------------------------


def test_summarize_tool_result_streams_chunks_and_returns_assembled_text() -> None:
    """The summarizer must open a "Reflecting..." sub-trace node, emit each
    model chunk to ``stream.thinking`` and return the assembled summary."""
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    bus.thinking_events: list[dict[str, Any]] = []  # type: ignore[attr-defined]

    async def _thinking(text, source="", stage="", metadata=None):
        bus.thinking_events.append(  # type: ignore[attr-defined]
            {"text": text, "source": source, "stage": stage, "metadata": metadata or {}}
        )

    bus.thinking = _thinking  # type: ignore[assignment]

    class _Delta:
        def __init__(self, content: str | None) -> None:
            self.content = content

    class _Choice:
        def __init__(self, content: str | None) -> None:
            self.delta = _Delta(content)

    class _Chunk:
        def __init__(self, content: str | None, usage: Any = None) -> None:
            self.choices = [_Choice(content)] if content is not None else []
            self.usage = usage

    async def _stream_chunks():
        for piece in ["Eigenvalues are ", "scalars λ ", "where Av = λv."]:
            yield _Chunk(piece)
        # Trailing usage frame with no choices.
        yield _Chunk(None, usage=None)

    class _Completions:
        async def create(self, **kwargs):
            assert kwargs["stream"] is True
            return _stream_chunks()

    class _Chat:
        def __init__(self) -> None:
            self.completions = _Completions()

    class _FakeClient:
        def __init__(self) -> None:
            self.chat = _Chat()

    summary = asyncio.run(
        pipeline._summarize_tool_result(
            tool_name="library_questions",
            tool_result="<long raw result here>",
            iteration=1,
            stream=bus,
            client=_FakeClient(),
        )
    )

    assert summary == "Eigenvalues are scalars λ where Av = λv."
    states = [ev["metadata"].get("call_state") for ev in bus.progress_events]
    assert "running" in states
    assert "complete" in states
    assert bus.thinking_events  # type: ignore[attr-defined]
    roles = {ev["metadata"].get("trace_role") for ev in bus.thinking_events}  # type: ignore[attr-defined]
    assert roles == {"reflection"}
    joined = "".join(ev["text"] for ev in bus.thinking_events)  # type: ignore[attr-defined]
    assert joined == summary


def test_summarize_tool_result_empty_input_returns_none() -> None:
    """No LLM call should fire for an empty/whitespace result."""
    pipeline = _make_pipeline()
    bus = _StubStreamBus()

    class _DummyClient:
        pass

    result = asyncio.run(
        pipeline._summarize_tool_result(
            tool_name="library_questions",
            tool_result="   ",
            iteration=0,
            stream=bus,
            client=_DummyClient(),
        )
    )
    assert result is None
    assert bus.progress_events == []


# ---------------------------------------------------------------------------
# Payload parsing
# ---------------------------------------------------------------------------


def test_parse_quiz_payload_tolerates_trailing_brace_prose() -> None:
    raw = (
        '{"question":"What is 2+2?","correct_answer":"4",'
        '"explanation":"basic arithmetic"} remark: see {docs}'
    )
    parsed = QuestionPipeline._parse_quiz_payload(raw)
    assert parsed["question"] == "What is 2+2?"
    assert parsed["correct_answer"] == "4"
    assert parsed["explanation"] == "basic arithmetic"


# ---------------------------------------------------------------------------
# plan starvation (#1318)
# ---------------------------------------------------------------------------


async def _plan_with_steps(
    steps: list[LabeledStepResult],
) -> tuple[QuizPlan, list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive ``_plan`` against scripted labeled-step outcomes."""
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    calls: list[dict[str, Any]] = []
    remaining = list(steps)

    async def _fake_step(**kwargs: Any) -> LabeledStepResult:
        calls.append(kwargs)
        return remaining.pop(0)

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        plan = await pipeline._plan(
            user_message="quiz me on gradients",
            exploration_trace="",
            num_questions=2,
            difficulty="medium",
            allowed_types=[],
            per_type_counts={},
            stream=bus,
            client=object(),
        )
    return plan, bus.progress_events, calls


_PLAN_JSON = json.dumps(
    {
        "analysis": "two ideas",
        "templates": [
            {"question_id": "q1", "topic": "chain rule", "question_type": "short_answer"},
            {"question_id": "q2", "topic": "gradients", "question_type": "short_answer"},
        ],
    }
)


def test_plan_starved_by_reasoning_is_asked_again_with_less_thinking() -> None:
    """Round one is all scratchpad: ask again once with thinking turned down."""
    plan, progress, calls = asyncio.run(
        _plan_with_steps(
            [
                LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                LabeledStepResult(label="FINISH", text=_PLAN_JSON),
            ]
        )
    )

    assert [t.topic for t in plan.templates] == ["chain rule", "gradients"]
    assert len(calls) == 2
    assert calls[0].get("reasoning_effort") is None
    assert calls[1]["reasoning_effort"] == RETRY_REASONING_EFFORT == "low"
    assert any("思考" in event["message"] for event in progress)


def test_plan_that_answers_first_time_is_not_asked_twice() -> None:
    """The retry costs a whole LLM round; a healthy plan must not pay it."""
    plan, _progress, calls = asyncio.run(
        _plan_with_steps([LabeledStepResult(label="FINISH", text=_PLAN_JSON)])
    )

    assert len(plan.templates) == 2
    assert len(calls) == 1


def test_plan_still_empty_after_the_retry_fails_instead_of_returning_nothing() -> None:
    """Two starved rounds and no plan is the end of the road (#1318)."""
    with pytest.raises(QuestionPipelineError) as exc:
        asyncio.run(
            _plan_with_steps(
                [
                    LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                    LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                ]
            )
        )

    assert "重试" in str(exc.value)
    assert exc.value.code == "plan_unusable"


# ---------------------------------------------------------------------------
# quiz repair starvation and honest failure accounting (#1508)
# ---------------------------------------------------------------------------


_QUIZ_JSON = json.dumps(
    {
        "question": "State the chain rule in one line, in your own words.",
        "correct_answer": "dy/dx = (dy/du)(du/dx)",
        "explanation": "Compose the derivative of the outer with the inner.",
    }
)


def _quiz_template() -> QuizTemplate:
    return QuizTemplate(
        question_id="q1",
        topic="chain rule",
        question_type="short_answer",
        difficulty="medium",
    )


async def _repair_with_steps(
    steps: list[LabeledStepResult],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive ``_repair_quiz_payload`` against scripted labeled-step outcomes."""
    pipeline = _make_pipeline()
    bus = _StubStreamBus()
    calls: list[dict[str, Any]] = []
    remaining = list(steps)

    async def _fake_step(**kwargs: Any) -> LabeledStepResult:
        calls.append(kwargs)
        return remaining.pop(0)

    with patch.object(QuestionPipeline, "_run_labeled_step", side_effect=_fake_step):
        payload = await pipeline._repair_quiz_payload(
            template=_quiz_template(),
            payload={},
            issues=["missing_question"],
            stream=bus,
            client=object(),
        )
    return payload or {}, bus.progress_events, calls


def test_starved_repair_round_is_asked_again_with_less_thinking() -> None:
    """The round that rescues a starved question can itself starve (#1508)."""
    payload, progress, calls = asyncio.run(
        _repair_with_steps(
            [
                LabeledStepResult(label="UNKNOWN", text="", reasoning_only=True),
                LabeledStepResult(label="FINISH", text=_QUIZ_JSON),
            ]
        )
    )

    assert len(calls) == 2
    assert calls[0].get("reasoning_effort") is None
    assert calls[1]["reasoning_effort"] == RETRY_REASONING_EFFORT
    assert payload["question"].startswith("State the chain rule")
    assert any("思考" in event["message"] for event in progress)


def test_repair_that_answers_first_time_is_not_asked_twice() -> None:
    """The retry costs a whole LLM round; a repair that answered must not pay it."""
    payload, _progress, calls = asyncio.run(
        _repair_with_steps([LabeledStepResult(label="FINISH", text=_QUIZ_JSON)])
    )

    assert payload["correct_answer"]
    assert len(calls) == 1


def _quiz_pair(question: str, *, issues: list[str]) -> QuizPair:
    return QuizPair(
        question_id="q1",
        question=question,
        question_type="short_answer",
        correct_answer="N/A" if issues else "42",
        explanation="N/A" if issues else "arithmetic",
        topic="chain rule",
        difficulty="medium",
        metadata={"issues": issues} if issues else {},
    )


def _summary_for(pairs: list[QuizPair]) -> dict[str, Any]:
    pipeline = _make_pipeline()
    plan = QuizPlan(analysis="two ideas", templates=[_quiz_template(), _quiz_template()])
    payload = pipeline._build_result_payload(plan, pairs, is_mimic=False, finish_text="preface")
    return payload["summary"]


def test_unrepaired_question_is_counted_as_failed_in_the_envelope() -> None:
    """``issues`` is recomputed after the repair attempt, so what survives it
    is a question the learner would get broken: it counts as failed."""
    broken = _quiz_pair("[Generation failed] chain rule", issues=["missing_question"])
    good = _quiz_pair("What is 2+2?", issues=[])

    summary = _summary_for([broken, good])

    assert summary["completed"] == 1
    assert summary["failed"] == 1
    assert summary["success"] is False


def test_a_clean_quiz_is_still_reported_successful() -> None:
    """The other direction: counting issues must not turn into always-failed."""
    summary = _summary_for(
        [_quiz_pair("What is 2+2?", issues=[]), _quiz_pair("And 3+3?", issues=[])]
    )

    assert summary["completed"] == 2
    assert summary["failed"] == 0
    assert summary["success"] is True
