# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/pipeline.py, DeepTutor 1.6.15. PageIndex / knowledge-base / workspace / sandbox /
# attached-image branches and cut tools' kwargs removed; tool surface = ("library_questions",); `coding` dropped and
# the true/false type renamed `true_false`; plan and per-question system prompts made byte-stable (shared batch block
# in the per-question system prompt, counts in the user message); answers kept off the stream (answer-free question
# events and result envelope, server-side part through the `on_question` sink); `verify`, length checks, an injectable
# key check, batch budget and `explore=False` added; errors carry reason codes, not upstream text (docs/V14-ARCH.md
# §3.1, §4.4, §6). V14-FIX1: the explore rounds are a strict cap (no forced-finish call after them).
"""QuestionPipeline — explore → plan → one loop per question.

Phase shape (upstream's, unchanged):

* **Phase 1 (Explore)** — one agentic loop over ``THINK`` / ``TOOL`` /
  ``FINISH``. The tool surface is the read-only ``library_questions``. The
  ``FINISH`` text streams live as a brief preface for the student. Prior
  quiz history and the learner block (``<learner>``) are fed in so the model
  articulates avoidance and weak-spot coverage. ``explore=False`` skips it
  (the chat tool: the chat turn already explored); the caller supplies the
  trace.
* **Phase 2 (Plan)** — one ``PLAN`` labeled step emits a JSON plan with
  per-question templates ``[{question_id, topic, question_type,
  difficulty}, ...]``. No tools, no loop.
* **Phase 3 (Quiz)** — for each template, one agentic loop over
  ``THINK`` / ``TOOL`` / ``FINISH``. ``FINISH`` is a strict JSON payload
  describing one question; the pipeline parses it, normalises it, runs the
  structural checks plus the injected key check (``agentic/practice_keys.py``,
  docs/V14-ARCH.md §6.2), repairs once on a problem, and emits an
  answer-free ``quiz_question_emitted`` event so the page can render the card
  the moment it's ready.

What changed for live-tutor (docs/V14-ARCH.md):

* **Cache (§4.4).** The explore and plan system prompts do not depend on the
  request; the per-question system prompt is the static rules plus one
  ``## 本批共享材料`` block (exploration trace + whole plan), so it is byte-
  identical for every question of a batch and question 2 on reads it from the
  cache. The question number, template and earlier questions are in the user
  message.
* **Answers stay on the server (§6.1).** Question events and the result
  envelope carry no answer, explanation or ``verify``. The full
  :class:`QuizPair` reaches the turn runtime through ``on_question`` (and
  ``context.extension("practice")["pairs"]``), never through the stream.
* **Errors (§4.3)** carry a reason code (``plan_unusable``, ``quiz_failed``)
  and our own sentence, never an exception's text.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
import inspect
import json
import logging
import re
from typing import Any

from tutor.agentic.agents._shared.capability_result import emit_capability_result
from tutor.agentic.agents._shared.tool_runtime import (
    bind_workspace_tool_runtime,
    drop_unconfigured_generation_tools,
)
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.trace import (
    build_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from tutor.agentic.runtime.agentic import (
    DispatchOutcome,
    LabeledStepResult,
    LabelProtocol,
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
    can_use_native_tool_calling,
    dispatch_tool_calls,
    run_agentic_loop,
    run_labeled_step,
)
from tutor.agentic.runtime.agentic.labels import find_inline_labels
from tutor.agentic.runtime.agentic.messages import assistant_message
from tutor.agentic.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    tool_error_message_factory,
)
from tutor.agentic.runtime.agentic.usage import record_streamed_usage
from tutor.agentic.runtime.registry.tool_registry import get_tool_registry
from tutor.agentic.runtime.stream_bus import StreamBus
from tutor.agentic.services.config import parse_language
from tutor.agentic.services.config.loader import get_capability_params
from tutor.agentic.services.llm import get_llm_config
from tutor.agentic.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from tutor.agentic.services.prompt import get_prompt_manager
from tutor.agentic.services.prompt.language import append_language_directive
from tutor.agentic.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)


SOURCE = "deep_question"
FEATURE = "deep_question"
#: The prompt pack (``tutor/agentic/prompts/zh/question_pipeline.v<N>.yaml``, the highest version; v2 since V14-FIX1).
PROMPT_AGENT = "question_pipeline"

STAGE_EXPLORING = "exploring"
STAGE_PLANNING = "planning"
STAGE_QUIZZING = "quizzing"

LABEL_THINK = "THINK"
LABEL_TOOL = "TOOL"
LABEL_FINISH = "FINISH"
LABEL_PLAN = "PLAN"

# Sub-trace metadata the turn runtime turns into a question card.
CALL_KIND_QUIZ_QUESTION = "quiz_question_emitted"
TRACE_ROLE_QUIZ_QUESTION = "quiz_question"
TRACE_GROUP_QUIZ = "quiz"
#: live-tutor: a question that still failed its checks after the repair (no card, counted as failed).
TRACE_KIND_QUIZ_FAILED = "quiz_question_failed"

#: live-tutor (docs/V14-ARCH.md §3.3): the pipeline's whole tool surface.
PRACTICE_TOOLS: tuple[str, ...] = ("library_questions",)

_PROTOCOL_EXPLORE = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_PLAN = LabelProtocol(
    allowed=(LABEL_PLAN,),
    terminal=frozenset({LABEL_PLAN}),
    intermediate=frozenset(),
    final=frozenset(),
    tool_label=None,
)
_PROTOCOL_QUIZ = LabelProtocol(
    allowed=(LABEL_THINK, LABEL_TOOL, LABEL_FINISH),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset({LABEL_THINK}),
    final=frozenset({LABEL_FINISH}),
    tool_label=LABEL_TOOL,
)
_PROTOCOL_REPAIR = LabelProtocol(
    allowed=(LABEL_FINISH,),
    terminal=frozenset({LABEL_FINISH}),
    intermediate=frozenset(),
    final=frozenset({LABEL_FINISH}),
    tool_label=None,
)

#: docs/V14-ARCH.md §8.3 (upstream 8 and 5).
DEFAULT_MAX_EXPLORE_ITERATIONS = 2
DEFAULT_MAX_QUIZ_ITERATIONS_PER_QUESTION = 3
# Token budgets live in ``services/config/loader.py`` (``DEFAULT_QUESTION_PARAMS``), one entry per stage.
FINALIZATION_REPAIR_ATTEMPTS = 2
#: V14-FIX1: the explore rounds are a hard cap on its calls (no forced finish after them); the last round is told so.
STRICT_EXPLORE_CAP = True
EXPLORE_LAST_ROUND = "这是探索的最后一轮：不要再调用工具，第一行写 ``FINISH``，接着写给学生的出题前言。"
# Tool-result summarizer (Phase 1 reflection step), off by default here (§8.3): one extra call per tool result.
TOOL_SUMMARIZER_TEMPERATURE = 0.2

#: live-tutor (docs/V14-ARCH.md §6.4): length limits in characters.
QUESTION_MIN_CHARS = 20
QUESTION_MAX_CHARS = 800
OPTION_MAX_CHARS = 300
EXPLANATION_MAX_CHARS = 1500


class QuestionType(StrEnum):
    """Canonical question-type taxonomy. Source of truth for the planner,
    quiz-step prompt schema, and the normalizer / validator below.

    live-tutor: no coding questions (a ``coding`` type from the model is read
    as ``written``); upstream's true/false type is called ``true_false``."""

    CHOICE = "choice"
    TRUE_FALSE = "true_false"
    FILL_IN_BLANK = "fill_in_blank"
    SHORT_ANSWER = "short_answer"
    WRITTEN = "written"


_VALID_QUESTION_TYPES: frozenset[str] = frozenset(qt.value for qt in QuestionType)
_TYPE_ALIASES: dict[str, str] = {"coding": QuestionType.WRITTEN.value}
_TYPES_WITH_OPTIONS: frozenset[str] = frozenset({QuestionType.CHOICE.value})
_VALID_DIFFICULTIES = ("easy", "medium", "hard")
_CHOICE_KEYS = ("A", "B", "C", "D")
_FILL_IN_BLANK_TOKEN = "____"
_TRUE_FALSE_ANSWERS: frozenset[str] = frozenset({"true", "false"})
#: The card a true/false question becomes (docs/V14-ARCH.md §6.2): a two-option choice.
TRUE_FALSE_OPTIONS: dict[str, str] = {"A": "对", "B": "错"}


def _canonical_type(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    return _TYPE_ALIASES.get(value, value)


# ---------------------------------------------------------------------------
# Question-type whitelist helpers (used by ``run`` / ``_explore`` / ``_plan``).
#
# Upstream defines these four helpers twice; the second definitions are the ones
# Python keeps, and they are the ones kept here.
# ---------------------------------------------------------------------------


def _normalize_type_list(raw: list[str] | None) -> list[str]:
    """Coerce a user-supplied type list into the canonical taxonomy.

    Unknown values are dropped; duplicates collapse; order preserved
    relative to first appearance. Empty list means "any type".
    """
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        value = _canonical_type(item)
        if value in _VALID_QUESTION_TYPES and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _normalize_per_type_counts(
    raw: dict[str, int] | None,
    allowed_types: list[str],
) -> dict[str, int]:
    """Coerce per-type quantity targets into the canonical taxonomy.

    Drops counts for types not in ``allowed_types`` (when non-empty) or
    not in the canonical taxonomy (when allowed_types is empty). Negative
    or non-integer values become 0. Empty dict means "let the planner
    distribute".
    """
    if not raw:
        return {}
    accepted: frozenset[str] = frozenset(allowed_types) if allowed_types else _VALID_QUESTION_TYPES
    out: dict[str, int] = {}
    for key, value in raw.items():
        canonical = _canonical_type(key)
        if canonical not in accepted:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count > 0:
            out[canonical] = count
    return out


def _format_allowed_types(allowed_types: list[str]) -> str:
    """Prompt-side rendering of the allowed-types directive."""
    if not allowed_types:
        return "任意（规划器按每道题选择）"
    return ", ".join(f"``{t}``" for t in allowed_types)


def _format_per_type_counts(per_type_counts: dict[str, int]) -> str:
    """Prompt-side rendering of the per-type quantity directive."""
    if not per_type_counts:
        return "不限（规划器自行分配）"
    return ", ".join(f"{t}={n}" for t, n in per_type_counts.items())


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuizTemplate:
    question_id: str
    topic: str
    question_type: str
    difficulty: str
    # ``source`` distinguishes templates the planner invents from templates
    # lifted out of the library (``mimic``). ``mimic`` templates carry the
    # original text so the quiz step can shadow / paraphrase rather than invent.
    source: str = "custom"
    reference_question: str | None = None
    reference_answer: str | None = None
    #: live-tutor: the library question a ``mimic`` template was made from.
    reference_id: int | None = None


@dataclass(frozen=True)
class QuizPlan:
    analysis: str
    templates: list[QuizTemplate] = field(default_factory=list)


@dataclass(frozen=True)
class QuizHistoryEntry:
    """One prior quiz item the learner attempted in this session."""

    question: str
    question_type: str
    correct_answer: str
    user_answer: str
    is_correct: bool | None
    turn_id: str = ""


@dataclass
class QuizPair:
    """Final shape one question takes.

    Holds the answer: it never goes onto the stream as a whole. The page sees
    :meth:`QuestionPipeline.public_qa_dict`; the turn runtime gets the pair
    itself through ``on_question``.
    """

    question_id: str
    question: str
    question_type: str
    correct_answer: str
    explanation: str
    options: dict[str, str] | None = None
    topic: str = ""
    difficulty: str = ""
    #: live-tutor: an equation that holds only when the answer is right (checked by the vet layer).
    verify: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def issues(self) -> list[str]:
        return list(self.metadata.get("issues") or [])


#: ``key_check(template, payload, *, previous, final) -> {"issues", "verified", "grader", "question_type"} | [issues]``
KeyCheck = Callable[..., Any]
#: ``on_question(pair, index, total) -> extra public card fields | None`` (may be async).
QuestionSink = Callable[..., Any]


class QuestionPipelineError(RuntimeError):
    """A batch that cannot go on; ``code`` is the reason code of the error event (docs/V14-ARCH.md §4.3)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _clean(text: Any) -> str:
    """V13's text cleaning (closed ``<think>`` blocks, control and direction characters)."""
    from tutor.agentic.sse import clean_text

    return clean_text(str(text or ""))


# ---------------------------------------------------------------------------
# QuestionPipeline
# ---------------------------------------------------------------------------


class QuestionPipeline:
    """One-shot orchestrator: instantiate per turn, call :meth:`run` once."""

    def __init__(
        self,
        *,
        language: str = "zh",
        kb_name: str | None = None,
        enabled_tools: list[str] | None = None,
        max_explore_iterations: int = DEFAULT_MAX_EXPLORE_ITERATIONS,
        max_quiz_iterations_per_question: int = DEFAULT_MAX_QUIZ_ITERATIONS_PER_QUESTION,
        runtime_config: dict[str, Any] | None = None,
        budgets: dict[str, Any] | None = None,
        key_check: KeyCheck | None = None,
        on_question: QuestionSink | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        self.language = parse_language(language)
        # live-tutor has no knowledge bases; the argument is accepted for upstream callers and ignored.
        _ = kb_name
        self.enabled_tools = None if enabled_tools is None else list(enabled_tools)
        self.strict_explore_cap = STRICT_EXPLORE_CAP
        self.runtime_config: dict[str, Any] = dict(runtime_config or {})

        # Pull the exploring sub-config. Direct kwargs win for callers that
        # don't go through ``build_question_runtime_config``; runtime_config
        # is the path the capability wires up.
        exploring_cfg = (
            self.runtime_config.get("exploring")
            if isinstance(self.runtime_config.get("exploring"), dict)
            else {}
        )
        cfg_max_iter = exploring_cfg.get("max_iterations")
        if isinstance(cfg_max_iter, int) and cfg_max_iter > 0:
            self.max_explore_iterations = max(1, int(cfg_max_iter))
        else:
            self.max_explore_iterations = max(1, int(max_explore_iterations))

        summarizer_cfg = (
            exploring_cfg.get("tool_summarizer")
            if isinstance(exploring_cfg.get("tool_summarizer"), dict)
            else {}
        )
        self._budgets = get_capability_params("question", budgets)
        summarizer_tokens = summarizer_cfg.get("max_tokens")
        if isinstance(summarizer_tokens, int) and summarizer_tokens > 0:
            self.tool_summarizer_max_tokens = int(summarizer_tokens)
        else:
            self.tool_summarizer_max_tokens = int(self._budgets["tool_summarizer"]["max_tokens"])
        # live-tutor (§8.3): off unless the runtime config turns it on.
        self.tool_summarizer_enabled = bool(summarizer_cfg.get("enabled", False))

        self.max_quiz_iterations_per_question = max(1, int(max_quiz_iterations_per_question))

        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        self.client_config = LLMClientConfig(
            binding=self.binding,
            model=self.model,
            api_key=getattr(self.llm_config, "api_key", None),
            base_url=getattr(self.llm_config, "base_url", None),
            api_version=getattr(self.llm_config, "api_version", None),
            extra_headers=getattr(self.llm_config, "extra_headers", None) or None,
            reasoning_effort=self.reasoning_effort,
            wire_api=getattr(self.llm_config, "wire_api", None) or "auto",
            api_format=getattr(self.llm_config, "api_format", None) or "auto",
        )

        self.registry = get_tool_registry()
        self.usage = UsageTracker(model=self.model)
        self._temperature = 0.4
        self.key_check = key_check
        self.on_question = on_question
        self.should_stop = should_stop
        #: Why the batch stopped early (``budget``), or ``None``.
        self.stopped: str | None = None

        try:
            self._prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="question",
                    agent_name=PROMPT_AGENT,
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load question pipeline prompts (%s)", type(exc).__name__)
            self._prompts = {}

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    async def run(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str = "",
        question_types: list[str] | None = None,
        per_type_counts: dict[str, int] | None = None,
        conversation_context: str = "",
        attachments: list[Any] | None = None,
        quiz_history: list[QuizHistoryEntry] | None = None,
        templates_override: list[QuizTemplate] | None = None,
        explore: bool = True,
        exploration_trace: str | None = None,
        summary_extra: dict[str, Any] | None = None,
        stream: StreamBus,
    ) -> dict[str, Any]:
        """Drive the pipeline. ``templates_override`` is the mimic-mode hook:
        when the caller supplies pre-built templates (library questions), Phase 1
        (Explore) and Phase 2 (Plan) are skipped.

        ``question_types`` is the allowed-types whitelist (empty = any
        type). ``per_type_counts`` optionally pins how many questions of
        each type to produce.

        live-tutor: ``explore=False`` skips Phase 1 only, using
        ``exploration_trace`` as the trace (the chat tool); ``attachments`` are
        accepted and ignored (no images in this version); ``summary_extra`` is
        merged into the result envelope's ``summary`` (e.g. skipped figures).
        """
        _ = attachments
        quiz_history = list(quiz_history or [])
        requested = max(1, int(num_questions or 1))

        allowed_types = _normalize_type_list(question_types)
        counts = _normalize_per_type_counts(per_type_counts, allowed_types)

        client = build_openai_client(self.client_config)

        try:
            return await self._run_inner(
                context=context,
                user_message=user_message,
                num_questions=requested,
                difficulty=str(difficulty or "").strip().lower(),
                allowed_types=allowed_types,
                per_type_counts=counts,
                conversation_context=conversation_context.strip(),
                quiz_history=quiz_history,
                templates_override=list(templates_override) if templates_override else None,
                explore=explore,
                exploration_trace=exploration_trace,
                summary_extra=dict(summary_extra or {}),
                stream=stream,
                client=client,
            )
        except Exception as exc:
            logger.warning("QuestionPipeline.run failed (%s)", type(exc).__name__)
            await self._emit_visible_failure(stream, exc)
            raise

    async def _run_inner(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        conversation_context: str,
        quiz_history: list[QuizHistoryEntry],
        templates_override: list[QuizTemplate] | None,
        explore: bool,
        exploration_trace: str | None,
        summary_extra: dict[str, Any],
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any]:
        is_mimic = templates_override is not None
        # Counts only: no request text, no topic (docs/V14-ARCH.md §6.1).
        logger.info(
            "QuestionPipeline.run: requested=%d explore_iter=%d quiz_iter/q=%d history=%d mode=%s explore=%s",
            num_questions,
            self.max_explore_iterations,
            self.max_quiz_iterations_per_question,
            len(quiz_history),
            "mimic" if is_mimic else "custom",
            explore,
        )
        batch = context.extension("practice")
        batch["pairs"] = []

        finish_text = ""
        if is_mimic:
            # Mimic mode: templates come from library questions. We skip explore
            # + plan and synthesize a minimal Plan envelope so downstream
            # rendering / result code paths stay identical.
            exploration_trace = self._t("empty.no_exploration_trace")
            plan = QuizPlan(analysis="", templates=list(templates_override or []))
        else:
            if explore:
                # ----- Phase 1: Explore -----
                async with stream.stage(STAGE_EXPLORING, source=SOURCE):
                    finish_text, exploration_trace = await self._explore(
                        context=context,
                        user_message=user_message,
                        num_questions=num_questions,
                        difficulty=difficulty,
                        allowed_types=allowed_types,
                        per_type_counts=per_type_counts,
                        conversation_context=conversation_context,
                        quiz_history=quiz_history,
                        stream=stream,
                        client=client,
                    )
            else:
                exploration_trace = (exploration_trace or "").strip() or self._t(
                    "empty.no_exploration_trace"
                )

            # ----- Phase 2: Plan -----
            async with stream.stage(STAGE_PLANNING, source=SOURCE):
                plan = await self._plan(
                    user_message=user_message,
                    exploration_trace=exploration_trace,
                    num_questions=num_questions,
                    difficulty=difficulty,
                    allowed_types=allowed_types,
                    per_type_counts=per_type_counts,
                    stream=stream,
                    client=client,
                )
        batch["plan"] = plan

        # ----- Phase 3: Quiz (per-question) -----
        qa_pairs: list[QuizPair] = []
        public_extra: dict[str, dict[str, Any]] = {}
        shared_block = self._render_shared_block(exploration_trace or "", plan)
        async with stream.stage(STAGE_QUIZZING, source=SOURCE):
            for index, template in enumerate(plan.templates):
                if self._over_budget(len(plan.templates)):
                    self.stopped = "budget"
                    await stream.progress(
                        self._t("notices.budget_stop"),
                        source=SOURCE,
                        stage=STAGE_QUIZZING,
                        metadata={"trace_kind": "warning", "code": "budget"},
                    )
                    break
                qa_pair = await self._quiz_one(
                    template=template,
                    question_number=index + 1,
                    total_questions=len(plan.templates),
                    exploration_trace=exploration_trace or "",
                    plan=plan,
                    previous_pairs=[p for p in qa_pairs if not p.issues],
                    context=context,
                    stream=stream,
                    client=client,
                    shared_block=shared_block,
                )
                qa_pairs.append(qa_pair)
                batch["pairs"].append(qa_pair)
                extra = await self._deliver(qa_pair, index=index, total=len(plan.templates))
                if extra:
                    public_extra[qa_pair.question_id] = extra
                if qa_pair.issues:
                    await self._emit_quiz_failure(
                        stream=stream, qa_pair=qa_pair, index=index, total=len(plan.templates)
                    )
                else:
                    await self._emit_quiz_question(
                        stream=stream,
                        qa_pair=qa_pair,
                        index=index,
                        total=len(plan.templates),
                        extra=extra,
                    )

        # ----- Result envelope -----
        result_payload = self._build_result_payload(
            plan,
            qa_pairs,
            is_mimic=is_mimic,
            finish_text=finish_text,
            requested=num_questions,
            public_extra=public_extra,
        )
        result_payload["summary"].update(summary_extra)
        if qa_pairs and result_payload["summary"]["completed"] == 0:
            await stream.error(
                self._t("notices.repair_failed"),
                source=SOURCE,
                stage=STAGE_QUIZZING,
                metadata={"code": "quiz_failed", "trace_kind": "error"},
            )
        await emit_capability_result(stream, result_payload, source=SOURCE, usage=self.usage)
        return result_payload

    # ------------------------------------------------------------------
    # live-tutor: budget and the server-side sink
    # ------------------------------------------------------------------
    def _over_budget(self, total_questions: int) -> bool:
        """Before a question: the batch's call / input-token budget (§8.3) or the caller's stop signal."""
        if self.should_stop is not None:
            try:
                if self.should_stop():
                    return True
            except Exception:
                logger.debug("should_stop failed", exc_info=True)
        limits = self._budgets.get("batch") or {}
        max_calls = int(limits.get("calls_base", 4)) + int(limits.get("calls_per_question", 3)) * total_questions
        if self.usage.calls >= max_calls:
            return True
        return self.usage.prompt_tokens >= int(limits.get("max_input_tokens", 150_000))

    async def _deliver(self, qa_pair: QuizPair, *, index: int, total: int) -> dict[str, Any]:
        """Hand the whole pair (answers included) to the turn runtime; returns extra public card fields."""
        if self.on_question is None:
            return {}
        try:
            extra = await _maybe_await(self.on_question(qa_pair, index, total))
        except Exception as exc:
            # A failing sink (e.g. the library is busy) does not lose the question for the student.
            logger.warning("on_question failed (%s)", type(exc).__name__)
            return {}
        if not isinstance(extra, dict):
            return {}
        # Only fields that carry no answer may ride on the card.
        allowed = {"library_question_id", "verified", "set_id"}
        return {k: v for k, v in extra.items() if k in allowed}

    # ------------------------------------------------------------------
    # Phase 1: Explore
    # ------------------------------------------------------------------
    async def _explore(
        self,
        *,
        context: UnifiedContext,
        user_message: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        conversation_context: str,
        quiz_history: list[QuizHistoryEntry],
        stream: StreamBus,
        client: Any,
    ) -> tuple[str, str]:
        """Drive Phase 1 and return a ``(finish_text, exploration_trace)`` pair.

        ``finish_text`` is the student-facing exploration preface (already
        streamed to ``stream.content`` during the loop via
        ``stream_body_live=True``). It is **not** consumed by downstream
        phases. ``exploration_trace`` is the full reasoning + tool-call
        history serialized for the plan / quiz prompts.
        """
        # Byte-stable: only the tool list, which is fixed (§4.4).
        system_prompt = self._t("explore.system", tool_list=self._tool_list_text(context))
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "explore.user_template",
            user_message=user_message,
            num_questions=num_questions,
            allowed_types=_format_allowed_types(allowed_types),
            per_type_counts=_format_per_type_counts(per_type_counts),
            difficulty=difficulty or "auto",
            learner_context=self._learner_context(context),
            library_examples=self._render_library_examples(context),
            conversation_context=conversation_context or self._t("empty.no_conversation"),
            quiz_history=self._render_quiz_history(quiz_history),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        # Capture the initial-message count so the trace renderer can skip
        # them: only post-system+user iteration messages constitute the
        # exploration trace passed downstream.
        initial_message_count = len(messages)

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )

        host = _ExploreLoopHost(pipeline=self, stream=stream, context=context, client=client)
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_EXPLORE,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["answering"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            max_iterations=self.max_explore_iterations,
            host=host,
            usage=self.usage,
            stream_body_live=True,
            eager_sub_trace=True,
        )
        finish_text = (outcome.final_text or "").strip()
        exploration_trace = self._render_exploration_trace(
            outcome.messages[initial_message_count:],
            finish_text=finish_text,
        )
        return finish_text, exploration_trace

    # ------------------------------------------------------------------
    # Phase 2: Plan
    # ------------------------------------------------------------------
    async def _plan(
        self,
        *,
        user_message: str,
        exploration_trace: str,
        num_questions: int,
        difficulty: str,
        allowed_types: list[str],
        per_type_counts: dict[str, int],
        stream: StreamBus,
        client: Any,
    ) -> QuizPlan:
        # Byte-stable: the count is in the user message (§4.4).
        system_prompt = self._t("plan.system")
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t(
            "plan.user_template",
            user_message=user_message,
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            num_questions=num_questions,
            allowed_types=_format_allowed_types(allowed_types),
            per_type_counts=_format_per_type_counts(per_type_counts),
            difficulty=difficulty or "auto",
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root="quiz-plan",
            label=self._t("labels.plan", default="Plan"),
            stage=STAGE_PLANNING,
            call_kind="llm_planning",
            trace_role="plan",
            trace_group="plan",
        )
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_PLAN,
            stream=stream,
            stage=STAGE_PLANNING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["planning"]["max_tokens"],
        )
        if step.reasoning_only:
            # The round was all thinking and no plan. Parsing it would hand
            # back an empty object indistinguishable from a model that had
            # nothing to say, and phase 3 iterates the templates — so a quiz
            # of zero questions would ship with no error anywhere (#1318).
            # Ask once more with thinking turned down, which is what frees
            # the budget for the answer.
            await stream.progress(
                self._t(
                    "notices.plan_reasoning_retry",
                    default=(
                        "The planner spent its whole budget reasoning; "
                        "asking again with less thinking."
                    ),
                ),
                source=SOURCE,
                stage=STAGE_PLANNING,
                metadata={"trace_kind": "warning"},
            )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_PLAN,
                stream=stream,
                stage=STAGE_PLANNING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["planning"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        plan = self._parse_plan(
            step.text,
            requested=num_questions,
            allowed_types=allowed_types,
            target_difficulty=difficulty,
        )
        if not plan.templates:
            # The retry above already gave a starved planner its second pass.
            # Still nothing means phase 3 would iterate an empty list and ship
            # a quiz of zero questions with no error anywhere — the shape
            # #1318 took. Fail where the cause is still legible.
            raise QuestionPipelineError("plan_unusable", self._t("notices.plan_unusable"))
        if len(plan.templates) < num_questions:
            # Fewer than asked is a smaller quiz, not a broken one: the
            # learner would rather answer three real questions than read a
            # failure. `_parse_plan` already caps the other direction.
            await stream.progress(
                self._t(
                    "notices.plan_count_mismatch",
                    got=len(plan.templates),
                    requested=num_questions,
                ),
                source=SOURCE,
                stage=STAGE_PLANNING,
                metadata={"trace_kind": "warning"},
            )
        return plan

    def _parse_plan(
        self,
        raw: str,
        *,
        requested: int,
        allowed_types: list[str],
        target_difficulty: str,
    ) -> QuizPlan:
        data = parse_json_response(raw, logger_instance=logger, fallback={})
        if not isinstance(data, dict) or not data:
            return QuizPlan(analysis="", templates=[])
        analysis = str(data.get("analysis", "") or "")

        raw_items: list[Any]
        if isinstance(data.get("templates"), list):
            raw_items = list(data["templates"])
        elif isinstance(data.get("ideas"), list):
            raw_items = list(data["ideas"])
        else:
            raw_items = []

        # If the caller restricted types, the plan must only use that set.
        # Otherwise fall back to the full canonical taxonomy.
        allowed_set: frozenset[str] = (
            frozenset(allowed_types) if allowed_types else _VALID_QUESTION_TYPES
        )
        # The chosen fallback when the planner emits an out-of-set type:
        # prefer SHORT_ANSWER when allowed, else the first allowed type, else
        # WRITTEN as a global default.
        if QuestionType.SHORT_ANSWER.value in allowed_set:
            fallback_type = QuestionType.SHORT_ANSWER.value
        elif allowed_types:
            fallback_type = allowed_types[0]
        else:
            fallback_type = QuestionType.WRITTEN.value

        templates: list[QuizTemplate] = []
        seen_topics: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            topic = str(item.get("topic") or item.get("concentration") or "").strip()
            if not topic or topic.lower() in seen_topics:
                continue
            seen_topics.add(topic.lower())

            qtype_raw = _canonical_type(item.get("question_type", ""))
            qtype = qtype_raw if qtype_raw in allowed_set else fallback_type

            diff_raw = str(item.get("difficulty", "")).strip().lower()
            diff = target_difficulty or diff_raw
            diff = diff if diff in _VALID_DIFFICULTIES else "medium"

            templates.append(
                QuizTemplate(
                    question_id=f"q_{len(templates) + 1}",
                    topic=topic,
                    question_type=qtype,
                    difficulty=diff,
                )
            )
            if len(templates) >= requested:
                break
        return QuizPlan(analysis=analysis, templates=templates)

    # ------------------------------------------------------------------
    # Phase 3: Quiz (one question)
    # ------------------------------------------------------------------
    async def _quiz_one(
        self,
        *,
        template: QuizTemplate,
        question_number: int,
        total_questions: int,
        exploration_trace: str,
        plan: QuizPlan,
        previous_pairs: list[QuizPair],
        context: UnifiedContext,
        stream: StreamBus,
        client: Any,
        shared_block: str | None = None,
    ) -> QuizPair:
        system_prompt = self._quiz_system_prompt(
            context, shared_block or self._render_shared_block(exploration_trace, plan)
        )
        user_prompt = self._t(
            "quiz_step.user_template",
            question_number=question_number,
            total_questions=total_questions,
            question_id=template.question_id,
            topic=template.topic,
            question_type=template.question_type,
            difficulty=template.difficulty,
            learner_context=self._learner_context(context),
            previous_questions=self._render_previous_questions(previous_pairs),
            reference_block=self._render_reference_block(template),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)

        tool_schemas = (
            self._build_llm_tool_schemas(context) if self._use_native_tools(context) else None
        )
        host = _QuizLoopHost(
            pipeline=self,
            template=template,
            stream=stream,
            context=context,
            client=client,
        )
        outcome = await run_agentic_loop(
            initial_messages=messages,
            protocol=_PROTOCOL_QUIZ,
            client=client,
            model=self.model,
            completion_kwargs=self._completion_kwargs(self._budgets["quiz_finish"]["max_tokens"]),
            binding=self.binding,
            tool_schemas=tool_schemas,
            stream=stream,
            source=SOURCE,
            stage=STAGE_QUIZZING,
            max_iterations=self.max_quiz_iterations_per_question,
            host=host,
            usage=self.usage,
            stream_body_live=False,
            eager_sub_trace=True,
        )
        payload = self._parse_quiz_payload(outcome.final_text)
        normalized = self._normalize_quiz_payload(template, payload)
        issues = self._collect_quiz_issues(template, normalized)
        report = await self._check_keys(template, normalized, previous_pairs, final=False)
        issues = _merge_issues(issues, report)
        if issues:
            await stream.progress(
                self._t("notices.repair_attempted"),
                source=SOURCE,
                stage=STAGE_QUIZZING,
                metadata={"trace_kind": "warning", "issues": list(issues)},
            )
            repaired = await self._repair_quiz_payload(
                template=template,
                payload=normalized,
                issues=issues,
                stream=stream,
                client=client,
            )
            if repaired:
                normalized = self._normalize_quiz_payload(template, repaired)
            issues = self._collect_quiz_issues(template, normalized)
            report = await self._check_keys(template, normalized, previous_pairs, final=True)
            issues = _merge_issues(issues, report)
            if issues:
                await stream.progress(
                    self._t("notices.repair_failed"),
                    source=SOURCE,
                    stage=STAGE_QUIZZING,
                    metadata={"trace_kind": "warning", "issues": list(issues)},
                )
        if isinstance(report, dict) and report.get("question_type") in _VALID_QUESTION_TYPES:
            # The key check may demote a question (an unreadable blank becomes an open question, §6.2).
            template = replace(template, question_type=str(report["question_type"]))
            normalized["question_type"] = template.question_type
        return self._payload_to_qa_pair(template, normalized, issues=issues, report=report)

    async def _check_keys(
        self,
        template: QuizTemplate,
        payload: dict[str, Any],
        previous: list[QuizPair],
        *,
        final: bool,
    ) -> dict[str, Any]:
        """The injected answer-key check (``agentic/practice_keys.py``); ``{}`` without one.

        A failing check is a ``key_check_failed`` issue, so a question is never shown unchecked by accident.
        """
        if self.key_check is None:
            return {}
        try:
            raw = await _maybe_await(
                self.key_check(template, dict(payload), previous=list(previous), final=final)
            )
        except Exception as exc:
            logger.warning("key check failed (%s)", type(exc).__name__)
            return {"issues": ["key_check_failed"]}
        if raw is None:
            return {}
        if isinstance(raw, (list, tuple)):
            return {"issues": [str(i) for i in raw]}
        if isinstance(raw, dict):
            out = dict(raw)
            out["issues"] = [str(i) for i in (raw.get("issues") or [])]
            return out
        return {}

    async def _repair_quiz_payload(
        self,
        *,
        template: QuizTemplate,
        payload: dict[str, Any],
        issues: list[str],
        stream: StreamBus,
        client: Any,
    ) -> dict[str, Any] | None:
        system_prompt = append_language_directive(
            self._t("repair.system"),
            self.language,
        )
        user_prompt = self._t(
            "repair.user_template",
            question_id=template.question_id,
            topic=template.topic,
            question_type=template.question_type,
            difficulty=template.difficulty,
            invalid_payload=json.dumps(payload, ensure_ascii=False, indent=2),
            issues=json.dumps(issues, ensure_ascii=False),
        )
        messages = self._build_system_user_messages(system_prompt, user_prompt)
        iter_meta = self._build_simple_trace_meta(
            call_id_root=f"quiz-repair-{template.question_id}",
            label=self._t("labels.repair", default="Repair question format"),
            stage=STAGE_QUIZZING,
            call_kind="llm_reasoning",
            trace_role="thought",
            trace_group=TRACE_GROUP_QUIZ,
            question_id=template.question_id,
        )
        # Repair uses a FINISH-only protocol so the host's existing parser
        # path can re-use ``_parse_quiz_payload`` on the buffered text.
        step = await self._run_labeled_step(
            client=client,
            messages=messages,
            tool_schemas=None,
            protocol=_PROTOCOL_REPAIR,
            stream=stream,
            stage=STAGE_QUIZZING,
            iter_meta=iter_meta,
            max_tokens=self._budgets["repair"]["max_tokens"],
        )
        if step.reasoning_only:
            # The round that exists to rescue a starved question is itself an
            # LLM round and starves the same way (#1508), and nothing after it
            # will ever ask again. Turn the thinking down, once.
            await stream.progress(
                self._t(
                    "notices.repair_reasoning_retry",
                    default=(
                        "The repair round spent its whole budget reasoning; "
                        "asking again with less thinking."
                    ),
                ),
                source=SOURCE,
                stage=STAGE_QUIZZING,
                metadata={"trace_kind": "warning"},
            )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=STAGE_QUIZZING,
                iter_meta=iter_meta,
                max_tokens=self._budgets["repair"]["max_tokens"],
                reasoning_effort=RETRY_REASONING_EFFORT,
            )
        return self._parse_quiz_payload(step.text)

    # ------------------------------------------------------------------
    # Tool Summarizer (Phase 1 reflection over a single tool_result)
    # ------------------------------------------------------------------
    async def _summarize_tool_result(
        self,
        *,
        tool_name: str,
        tool_result: str,
        iteration: int,
        stream: StreamBus,
        client: Any,
    ) -> str | None:
        """Run one main-model LLM call that compresses ``tool_result`` into a
        lossless summary. The summary is streamed to the trace under a
        "Reflecting..." sub-trace node and returned to the caller, which then
        substitutes it for the raw result in the loop's message buffer.

        Returns ``None`` on failure / empty input so the caller can keep the
        raw result instead.
        """
        text = (tool_result or "").strip()
        if not text:
            return None

        system_prompt = self._t("tool_summarizer.system")
        system_prompt = append_language_directive(system_prompt, self.language)
        user_prompt = self._t("tool_summarizer.user_template", tool_result=text)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        call_id = new_call_id(f"quiz-reflect-iter-{iteration}-{tool_name or 'tool'}")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_EXPLORING,
            label=self._t("labels.reflecting", default="Reflecting..."),
            call_kind="tool_result_reflection",
            trace_id=call_id,
            trace_role="reflection",
            trace_group="reflection",
            tool=tool_name,
            iteration=iteration,
        )
        # Open the sub-trace card before the LLM stream starts so the panel
        # registers the "Reflecting..." node immediately.
        await stream.progress(
            self._t("labels.reflecting", default="Reflecting..."),
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(
                meta, {"trace_kind": "call_status", "call_state": "running"}
            ),
        )

        # ``build_completion_kwargs`` returns generation/provider kwargs;
        # ``model``/``messages``/``stream`` must be added explicitly
        # (mirrors how ``run_labeled_step`` composes its create call).
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            **build_completion_kwargs(
                temperature=TOOL_SUMMARIZER_TEMPERATURE,
                model=self.model,
                max_tokens=self.tool_summarizer_max_tokens,
                binding=self.binding,
                reasoning_effort=self.reasoning_effort,
            ),
        }
        kwargs["stream_options"] = {"include_usage": True}

        chunks: list[str] = []
        # Keep the latest usage frame only — some providers emit usage on
        # multiple stream chunks; recording each one would N× inflate calls.
        usage_seen = None
        try:
            response_stream = await client.chat.completions.create(**kwargs)
            async for chunk in response_stream:
                usage_frame = getattr(chunk, "usage", None)
                if usage_frame is not None:
                    usage_seen = usage_frame
                if not getattr(chunk, "choices", None):
                    continue
                delta = chunk.choices[0].delta
                if delta is None:
                    continue
                text_chunk = getattr(delta, "content", None) or ""
                if not text_chunk:
                    continue
                chunks.append(text_chunk)
                await stream.thinking(
                    text_chunk,
                    source=SOURCE,
                    stage=STAGE_EXPLORING,
                    metadata=merge_trace_metadata(meta, {"trace_kind": "llm_chunk"}),
                )
            # Zero-char defaults: the summarizer has no estimate fallback.
            record_streamed_usage(self.usage, usage_seen)
        except Exception as exc:
            logger.warning("Tool summarizer failed (%s)", type(exc).__name__)
            await stream.progress(
                self._t("notices.tool_summarizer_failed"),
                source=SOURCE,
                stage=STAGE_EXPLORING,
                metadata=merge_trace_metadata(
                    meta, {"trace_kind": "warning", "call_state": "error"}
                ),
            )
            return None
        finally:
            await stream.progress(
                "",
                source=SOURCE,
                stage=STAGE_EXPLORING,
                metadata=merge_trace_metadata(
                    meta, {"trace_kind": "call_status", "call_state": "complete"}
                ),
            )

        summary = "".join(chunks).strip()
        return summary or None

    # ------------------------------------------------------------------
    # Exploration trace serialization (Phase 1 → Phase 2/3 hand-off)
    # ------------------------------------------------------------------
    def _render_exploration_trace(
        self,
        loop_messages: list[dict[str, Any]],
        *,
        finish_text: str,
    ) -> str:
        """Serialize the explore loop's post-initial messages into a
        markdown blob consumed by the plan + quiz prompts.

        The final FINISH assistant message is included as a labeled "final
        exploration preface" block so the planner can read the same closing
        synthesis the student saw, while still having every preceding tool
        result + thought to draw on.
        """
        if not loop_messages and not finish_text:
            return self._t("empty.no_exploration_trace")

        blocks: list[str] = []
        iteration = 0
        # Map tool_call_id → invoked function name so tool messages can
        # surface a human-readable label even though the role=tool message
        # itself only carries the id.
        tool_call_names: dict[str, str] = {}

        for message in loop_messages:
            role = message.get("role")
            content = (message.get("content") or "").strip()

            if role == "assistant":
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    iteration += 1
                    for tc in tool_calls:
                        function = tc.get("function") or {}
                        name = function.get("name") or "tool"
                        tc_id = tc.get("id") or ""
                        if tc_id:
                            tool_call_names[tc_id] = name
                        raw_args = function.get("arguments") or "{}"
                        try:
                            parsed_args = json.loads(raw_args)
                            args_display = json.dumps(parsed_args, ensure_ascii=False, indent=2)
                        except Exception:
                            args_display = str(raw_args)
                        header = self._t(
                            "trace.iteration_tool_call",
                            n=iteration,
                            tool=name,
                            default=f"Iteration {iteration} — Tool call: {name}",
                        )
                        body_parts: list[str] = []
                        if content:
                            body_parts.append(content)
                        body_parts.append(f"Arguments:\n```json\n{args_display}\n```")
                        blocks.append(f"### {header}\n\n" + "\n\n".join(body_parts))
                    continue

                # Plain assistant content = a THINK iteration. Strip the
                # leading protocol label so downstream consumers don't have
                # to.
                if not content:
                    continue
                iteration += 1
                stripped = self._strip_protocol_label(content)
                header = self._t(
                    "trace.iteration_thought",
                    n=iteration,
                    default=f"Iteration {iteration} — Thought",
                )
                blocks.append(f"### {header}\n\n{stripped}")

            elif role == "tool":
                tc_id = message.get("tool_call_id") or ""
                name = tool_call_names.get(tc_id, "tool")
                header = self._t(
                    "trace.iteration_tool_result",
                    n=iteration,
                    tool=name,
                    default=f"Iteration {iteration} — Tool result: {name}",
                )
                blocks.append(f"### {header}\n\n{content or '(empty)'}")

            elif role == "user":
                # User-role messages inside the loop are protocol-repair
                # nudges or force-finish prompts injected by the host —
                # noise that downstream readers don't need.
                continue

        finish_label = self._t(
            "trace.finish_preface", default="Final exploration preface (also shown to the user)"
        )
        if finish_text:
            blocks.append(f"### {finish_label}\n\n{finish_text.strip()}")

        return "\n\n".join(blocks) if blocks else self._t("empty.no_exploration_trace")

    @staticmethod
    def _strip_protocol_label(text: str) -> str:
        """Drop a leading ``THINK`` / ``TOOL`` / ``FINISH`` label so the trace
        rendering doesn't double up on protocol noise."""
        stripped = text.lstrip()
        for label in ("``THINK``", "``TOOL``", "``FINISH``"):
            if stripped.startswith(label):
                return stripped[len(label) :].lstrip("\n").lstrip()
        return text

    # ------------------------------------------------------------------
    # Incremental emission (per question)
    # ------------------------------------------------------------------
    async def _emit_quiz_question(
        self,
        *,
        stream: StreamBus,
        qa_pair: QuizPair,
        index: int,
        total: int,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """One answer-free question event. Upstream put the answer and explanation in both the body and
        ``qa_pair``; here the body is the stem and options only and ``qa_pair`` is :meth:`public_qa_dict`."""
        public = self.public_qa_dict(qa_pair)
        public.update(extra or {})
        meta = build_trace_metadata(
            call_id=new_call_id(f"quiz-question-{index + 1}"),
            phase=STAGE_QUIZZING,
            label=f"{self._t('labels.quiz_step', default='Question')} {index + 1}",
            call_kind=CALL_KIND_QUIZ_QUESTION,
            trace_id=qa_pair.question_id,
            trace_role=TRACE_ROLE_QUIZ_QUESTION,
            trace_group=TRACE_GROUP_QUIZ,
            question_index=index,
            total_questions=total,
            qa_pair=public,
        )
        await stream.content(
            self._render_question_markdown(qa_pair, index + 1),
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "llm_output"}),
        )

    async def _emit_quiz_failure(
        self,
        *,
        stream: StreamBus,
        qa_pair: QuizPair,
        index: int,
        total: int,
    ) -> None:
        """live-tutor: a question that failed its checks gets no card (§4.5), only a progress event with the
        issue codes (no text of the question)."""
        await stream.progress(
            self._t("notices.repair_failed"),
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata={
                "trace_kind": TRACE_KIND_QUIZ_FAILED,
                "question_id": qa_pair.question_id,
                "question_index": index,
                "total_questions": total,
                "issues": qa_pair.issues,
            },
        )

    # ------------------------------------------------------------------
    # Final result envelope
    # ------------------------------------------------------------------
    def _build_result_payload(
        self,
        plan: QuizPlan,
        qa_pairs: list[QuizPair],
        *,
        is_mimic: bool = False,
        finish_text: str = "",
        requested: int | None = None,
        public_extra: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Compose the terminal envelope (the page-facing part only: no answers).

        ``response`` is the explore FINISH preface (empty in mimic mode, where
        upstream fell back to the question Markdown with the answers).
        ``summary.results`` holds each question's public card fields and its
        issue codes; ``summary.templates`` the plan without reference answers.
        """
        public_extra = public_extra or {}
        results = []
        for qa_pair in qa_pairs:
            public = self.public_qa_dict(qa_pair)
            public.update(public_extra.get(qa_pair.question_id, {}))
            results.append(
                {
                    "qa_pair": public,
                    "metadata": {"issues": qa_pair.issues, "verified": public["verified"]},
                }
            )
        # ``issues`` is what survives the repair attempt, so a non-empty list
        # means the question is still broken and is not shown (counted failed).
        successful = sum(1 for qa in qa_pairs if not qa.issues)
        payload: dict[str, Any] = {
            "response": finish_text.strip(),
            "summary": {
                "success": successful == len(qa_pairs) and bool(qa_pairs),
                "source": "exam" if is_mimic else "topic",
                "requested": len(plan.templates),
                "asked": int(requested) if requested is not None else len(plan.templates),
                "template_count": len(plan.templates),
                "completed": successful,
                "failed": len(qa_pairs) - successful,
                "stopped": self.stopped,
                "templates": [self._template_to_dict(t) for t in plan.templates],
                "results": results,
                "analysis": plan.analysis,
            },
            "mode": "mimic" if is_mimic else "custom",
        }
        return payload

    # ------------------------------------------------------------------
    # Quiz payload parsing / validation / normalization
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_quiz_payload(raw: str) -> dict[str, Any]:
        text = (raw or "").strip()
        if not text:
            return {}
        # Strip a single fenced block if the model wrapped the JSON
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            # First JSON object only; trailing brace-prose must not extend the slice.
            start = text.find("{")
            if start == -1:
                return {}
            try:
                parsed, _end = json.JSONDecoder().raw_decode(text[start:])
            except json.JSONDecodeError:
                return {}
        return parsed if isinstance(parsed, dict) else {}

    @classmethod
    def _normalize_quiz_payload(
        cls, template: QuizTemplate, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = dict(payload or {})
        expected_type = template.question_type
        normalized["question_type"] = expected_type
        normalized["question"] = _clean(normalized.get("question"))
        normalized["correct_answer"] = _clean(normalized.get("correct_answer"))
        normalized["explanation"] = _clean(normalized.get("explanation"))
        normalized["verify"] = _clean(normalized.get("verify"))

        raw_options = normalized.get("options")
        if expected_type == QuestionType.CHOICE.value:
            clean: dict[str, str] = {}
            if isinstance(raw_options, dict):
                for key, value in raw_options.items():
                    k = str(key or "").strip().upper()[:1]
                    v = _clean(value)
                    if k in _CHOICE_KEYS and v:
                        clean[k] = v
            normalized["options"] = {k: clean[k] for k in _CHOICE_KEYS if k in clean} or None
            if clean and normalized["correct_answer"]:
                ans = normalized["correct_answer"].upper().strip()
                if ans in clean:
                    normalized["correct_answer"] = ans
                else:
                    for key, value in clean.items():
                        if normalized["correct_answer"].lower() == value.lower():
                            normalized["correct_answer"] = key
                            break
        elif expected_type == QuestionType.TRUE_FALSE.value:
            # True/false answers ride through correct_answer as the lowercase
            # literal "true"/"false". Coerce any Chinese / casing variants the
            # model might emit before the rest of the pipeline sees them.
            normalized["options"] = None
            raw_ans = normalized["correct_answer"].lower()
            if raw_ans in {"true", "t", "对", "正确", "yes", "y", "1", "√"}:
                normalized["correct_answer"] = "true"
            elif raw_ans in {"false", "f", "错", "错误", "no", "n", "0", "×"}:
                normalized["correct_answer"] = "false"
        else:
            normalized["options"] = None
        return normalized

    @classmethod
    def _collect_quiz_issues(cls, template: QuizTemplate, payload: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        question = str(payload.get("question") or "").strip()
        correct = str(payload.get("correct_answer") or "").strip()
        explanation = str(payload.get("explanation") or "").strip()
        options = payload.get("options")

        if not question:
            issues.append("missing_question")
        if not correct:
            issues.append("missing_correct_answer")
        if not explanation:
            issues.append("missing_explanation")

        qtype = template.question_type
        if qtype == QuestionType.CHOICE.value:
            if not isinstance(options, dict) or set(options.keys()) != set(_CHOICE_KEYS):
                issues.append("choice_options_must_be_a_to_d")
            elif len({v.strip() for v in options.values()}) != len(options):
                # live-tutor (§6.2): options must differ.
                issues.append("choice_options_duplicate")
            if correct.upper() not in _CHOICE_KEYS:
                issues.append("choice_correct_answer_must_be_option_key")
        elif qtype == QuestionType.TRUE_FALSE.value:
            if isinstance(options, dict) and options:
                issues.append("true_false_must_not_have_options")
            if correct.lower() not in _TRUE_FALSE_ANSWERS:
                issues.append("true_false_correct_answer_must_be_true_or_false")
        elif qtype == QuestionType.FILL_IN_BLANK.value:
            if isinstance(options, dict) and options:
                issues.append("fill_in_blank_must_not_have_options")
            if question and question.count(_FILL_IN_BLANK_TOKEN) != 1:
                issues.append("fill_in_blank_question_must_contain_blank_token")
        else:
            if isinstance(options, dict) and options:
                issues.append("non_choice_must_not_have_options")
            if correct.upper() in _CHOICE_KEYS and len(correct) == 1:
                issues.append("non_choice_correct_answer_looks_like_option_key")

        # live-tutor (§6.4): lengths.
        if question and len(question) < QUESTION_MIN_CHARS:
            issues.append("question_too_short")
        if len(question) > QUESTION_MAX_CHARS:
            issues.append("question_too_long")
        if isinstance(options, dict) and any(len(v) > OPTION_MAX_CHARS for v in options.values()):
            issues.append("option_too_long")
        if len(explanation) > EXPLANATION_MAX_CHARS:
            issues.append("explanation_too_long")
        return issues

    def _payload_to_qa_pair(
        self,
        template: QuizTemplate,
        payload: dict[str, Any],
        *,
        issues: list[str],
        report: dict[str, Any] | None = None,
    ) -> QuizPair:
        report = report or {}
        question = str(payload.get("question") or "").strip()[:QUESTION_MAX_CHARS]
        if not question:
            question = f"[Generation failed] {template.topic}"
        options = payload.get("options") if isinstance(payload.get("options"), dict) else None
        if options:
            options = {k: str(v)[:OPTION_MAX_CHARS] for k, v in options.items()}
        correct = str(payload.get("correct_answer") or "").strip() or "N/A"
        metadata: dict[str, Any] = {}
        if issues:
            metadata["issues"] = list(issues)
        verified = str(report.get("verified") or "").strip().lower()
        metadata["verified"] = verified if verified in ("ok", "open", "none") else "none"
        metadata["grader"] = str(report.get("grader") or "") or self._default_grader(
            template.question_type, correct
        )
        if template.reference_id is not None:
            metadata["ref_question_id"] = template.reference_id
        return QuizPair(
            question_id=template.question_id,
            question=question,
            question_type=template.question_type,
            correct_answer=correct,
            explanation=(str(payload.get("explanation") or "").strip() or "N/A")[:EXPLANATION_MAX_CHARS],
            options=options,
            topic=template.topic,
            difficulty=template.difficulty,
            verify=str(payload.get("verify") or "").strip(),
            metadata=metadata,
        )

    @staticmethod
    def _default_grader(question_type: str, answer: str) -> str:
        """How the card is graded when no key check said (docs/V14-ARCH.md §6.2): letters for choice and
        true/false, the judge for an answer that reads as a value, the task model otherwise."""
        if question_type in (QuestionType.CHOICE.value, QuestionType.TRUE_FALSE.value):
            return "choice"
        if question_type in (QuestionType.FILL_IN_BLANK.value, QuestionType.SHORT_ANSWER.value):
            try:
                from tutor.agentic.judging import read_value

                if read_value(answer) is not None:
                    return "judge"
            except Exception:
                logger.debug("read_value failed", exc_info=True)
        return "model"

    # ------------------------------------------------------------------
    # live-tutor: the page-facing and server-side views of a question
    # ------------------------------------------------------------------
    @staticmethod
    def card_type(qa: QuizPair) -> str:
        """The card's question type (``AgentQuiz.question_type``): choice / short / open."""
        if qa.question_type in (QuestionType.CHOICE.value, QuestionType.TRUE_FALSE.value):
            return "choice"
        grader = str(qa.metadata.get("grader") or "")
        if grader == "judge":
            return "short"
        return "open"

    @staticmethod
    def card_options(qa: QuizPair) -> list[dict[str, str]]:
        """The card's options: a choice question's A–D, a true/false question's 「对」「错」."""
        if qa.question_type == QuestionType.TRUE_FALSE.value:
            return [{"label": k, "body": v} for k, v in TRUE_FALSE_OPTIONS.items()]
        if isinstance(qa.options, dict):
            return [{"label": k, "body": qa.options[k]} for k in _CHOICE_KEYS if k in qa.options]
        return []

    @classmethod
    def public_qa_dict(cls, qa: QuizPair) -> dict[str, Any]:
        """What the page may see before the question is graded: no answer, explanation or ``verify``."""
        return {
            "question_id": qa.question_id,
            "question": qa.question,
            "question_type": qa.question_type,
            "card_type": cls.card_type(qa),
            "options": cls.card_options(qa),
            "difficulty": qa.difficulty,
            "topic": qa.topic,
            "verified": qa.metadata.get("verified") == "ok",
            "grader": str(qa.metadata.get("grader") or ""),
        }

    @classmethod
    def server_qa_dict(cls, qa: QuizPair) -> dict[str, Any]:
        """The server-only part (``secret_json`` / ``gen_keys``): the answer as the card's grader reads it."""
        answer_key = qa.correct_answer
        if qa.question_type == QuestionType.TRUE_FALSE.value:
            answer_key = "A" if qa.correct_answer == "true" else "B"
        return {
            "question_id": qa.question_id,
            "up_type": qa.question_type,
            "answer": answer_key,
            "correct_answer": qa.correct_answer,
            "explanation": qa.explanation,
            "verify": qa.verify,
            "verified": qa.metadata.get("verified", "none"),
            "grader": qa.metadata.get("grader", ""),
            "issues": qa.issues,
            "ref_question_id": qa.metadata.get("ref_question_id"),
        }

    # ------------------------------------------------------------------
    # Forced-finish (max-iter recovery) — shared by explore + quiz
    # ------------------------------------------------------------------
    async def _force_finish(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        stream: StreamBus,
        stage: str,
        trace_root: str,
        trace_extras: dict[str, Any],
        stream_body_live: bool,
    ) -> tuple[str, bool, int]:
        messages.append({"role": "user", "content": self._t("protocol.force_finish")})
        await stream.progress(
            self._t("notices.max_iterations_reached"),
            source=SOURCE,
            stage=stage,
            metadata={"trace_kind": "warning"},
        )
        calls = 0
        for attempt in range(FINALIZATION_REPAIR_ATTEMPTS):
            iter_meta = self._build_simple_trace_meta(
                call_id_root=f"{trace_root}-force-{attempt}",
                label=self._t("labels.reasoning", default="Reasoning"),
                stage=stage,
                **trace_extras,
            )
            final_meta = None
            if stream_body_live:
                final_call_id = new_call_id(f"{trace_root}-force-final-{attempt}")
                final_meta = build_trace_metadata(
                    call_id=final_call_id,
                    phase=stage,
                    label=self._t("labels.explore", default="Explore"),
                    call_kind="llm_final_response",
                    trace_id=final_call_id,
                    trace_role="response",
                    trace_group="stage",
                )
            step = await self._run_labeled_step(
                client=client,
                messages=messages,
                tool_schemas=None,
                protocol=_PROTOCOL_REPAIR,
                stream=stream,
                stage=stage,
                iter_meta=iter_meta,
                max_tokens=self._budgets["answering"]["max_tokens"],
                final_meta=final_meta,
            )
            calls += 1
            if step.label == LABEL_FINISH and not find_inline_labels(
                step.text, allowed_labels=_PROTOCOL_EXPLORE.allowed
            ):
                return step.text, True, calls
            messages.append(
                assistant_message(
                    step.text[:500],
                    reasoning_content=step.reasoning_content or None,
                    thinking_blocks=list(step.thinking_blocks) or None,
                )
            )
            messages.append({"role": "user", "content": self._t("protocol.force_finish_repair")})
        return self._t("protocol.fallback_final"), False, calls

    # ------------------------------------------------------------------
    # Tool integration
    # ------------------------------------------------------------------
    def _resolved_tools(self, context: UnifiedContext) -> list[str]:
        """The pipeline's tool surface: :data:`PRACTICE_TOOLS` that are registered, narrowed by an explicit
        ``enabled_tools`` list and the turn's ``allowed_builtin_tools`` (docs/V14-ARCH.md §3.3)."""
        names = [name for name in PRACTICE_TOOLS if self.registry.get(name) is not None]
        if self.enabled_tools is not None:
            names = [name for name in names if name in self.enabled_tools]
        allowed = getattr(context, "allowed_builtin_tools", None)
        if allowed is not None:
            names = [name for name in names if name in allowed]
        return drop_unconfigured_generation_tools(list(dict.fromkeys(names)))

    def _use_native_tools(self, context: UnifiedContext) -> bool:
        """Native tool calling is only worth enabling when (a) the binding /
        model actually supports it and (b) we have at least one tool to
        mount. Returning True with no tools would make the model improvise
        text-based "tool calls" since the prompt still mentions tools."""
        return bool(self._resolved_tools(context)) and can_use_native_tool_calling(
            binding=self.binding, model=self.model
        )

    def _build_llm_tool_schemas(self, context: UnifiedContext) -> list[dict[str, Any]]:
        schemas = self.registry.build_openai_schemas(self._resolved_tools(context))
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict):
                continue
            parameters = function.get("parameters") or {}
            if not isinstance(parameters, dict):
                continue
            parameters["additionalProperties"] = False
        return schemas

    def _augment_tool_kwargs(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        return bind_workspace_tool_runtime(tool_name, args, context)

    def _retrieve_trace_metadata(
        self,
        tool_meta: dict[str, Any],
        *,
        tool_name: str,
        tool_args: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Upstream labels its retrieval tool's sub-trace here; ``library_questions`` keeps the default."""
        _ = tool_meta, tool_name, tool_args
        return None

    def _tool_list_text(self, context: UnifiedContext) -> str:
        text = self.registry.build_prompt_text(
            self._resolved_tools(context),
            format="list_with_usage",
            language=self.language,
        )
        return text or self._fallback_empty_tool_list()

    def _fallback_empty_tool_list(self) -> str:
        return "- 无" if self.language == "zh" else "- none"

    # ------------------------------------------------------------------
    # LLM call helpers
    # ------------------------------------------------------------------
    def _completion_kwargs(
        self, max_tokens: int, reasoning_effort: str | None = None
    ) -> dict[str, Any]:
        return build_completion_kwargs(
            temperature=self._temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            # A step may turn thinking down for one call (a retry after the
            # model spent the whole budget on it); otherwise the configured
            # level stands.
            reasoning_effort=reasoning_effort or self.reasoning_effort,
        )

    async def _run_labeled_step(
        self,
        *,
        client: Any,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None,
        protocol: LabelProtocol,
        stream: StreamBus,
        stage: str,
        iter_meta: dict[str, Any],
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        final_meta: dict[str, Any] | None = None,
        eager_sub_trace: bool = True,
    ) -> LabeledStepResult:
        if max_tokens is None:
            max_tokens = int(self._budgets["answering"]["max_tokens"])
        return await run_labeled_step(
            client=client,
            model=self.model,
            messages=messages,
            completion_kwargs=self._completion_kwargs(max_tokens, reasoning_effort),
            tool_schemas=tool_schemas,
            allowed_labels=protocol.allowed,
            final_labels=protocol.final,
            tool_label=protocol.tool_label,
            stream=stream,
            source=SOURCE,
            stage=stage,
            iter_meta=iter_meta,
            binding=self.binding,
            usage=self.usage,
            final_meta=final_meta,
            eager_sub_trace=eager_sub_trace,
        )

    # ------------------------------------------------------------------
    # Message + trace assembly
    # ------------------------------------------------------------------
    def _build_system_user_messages(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def _build_simple_trace_meta(
        self,
        *,
        call_id_root: str,
        label: str,
        stage: str,
        call_kind: str = "llm_reasoning",
        trace_role: str = "thought",
        trace_group: str = "stage",
        **extra: Any,
    ) -> dict[str, Any]:
        call_id = new_call_id(call_id_root)
        return build_trace_metadata(
            call_id=call_id,
            phase=stage,
            label=label,
            call_kind=call_kind,
            trace_id=call_id,
            trace_role=trace_role,
            trace_group=trace_group,
            **extra,
        )

    def _quiz_system_prompt(self, context: UnifiedContext, shared_block: str) -> str:
        """Static rules + tool list + the batch's shared block: byte-identical within a batch (§4.4)."""
        system_prompt = self._t("quiz_step.system", tool_list=self._tool_list_text(context))
        system_prompt = append_language_directive(system_prompt, self.language)
        return f"{system_prompt}\n\n{shared_block}".rstrip()

    def _render_shared_block(self, exploration_trace: str, plan: QuizPlan) -> str:
        return self._t(
            "quiz_step.shared_template",
            exploration_trace=exploration_trace or self._t("empty.no_exploration_trace"),
            plan_summary=self._render_plan_summary(plan),
        )

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------
    def _learner_context(self, context: UnifiedContext) -> str:
        """The ``<learner>`` block the turn runtime put in ``memory_context`` (data, not instructions)."""
        text = str(getattr(context, "memory_context", "") or "").strip()
        return text or self._t("empty.no_learner")

    def _render_library_examples(self, context: UnifiedContext) -> str:
        """Up to three library question stems for a topic request (docs/V14-ARCH.md §5.1), as data."""
        raw = (context.metadata or {}).get("library_examples")
        if isinstance(raw, str):
            raw = [raw]
        items = [str(x).strip() for x in raw or [] if str(x or "").strip()] if isinstance(raw, list) else []
        if not items:
            return self._t("empty.no_library_examples")
        return "\n".join(f"{i}. {text[:300]}" for i, text in enumerate(items[:3], 1))

    def _render_quiz_history(self, history: list[QuizHistoryEntry]) -> str:
        if not history:
            return self._t("empty.no_quiz_history")
        lines = [
            (
                f"- ({entry.turn_id or '?'}) [{self._correctness_label(entry.is_correct)}] "
                f"{entry.question[:160]}"
                + (
                    f" —— 学生答案：{entry.user_answer[:80]}；参考答案：{entry.correct_answer[:80]}"
                    if entry.user_answer or entry.correct_answer
                    else ""
                )
            )
            for entry in history
        ]
        return "\n".join(lines)

    def _correctness_label(self, is_correct: bool | None) -> str:
        if is_correct is True:
            return "correct" if self.language != "zh" else "做对"
        if is_correct is False:
            return "incorrect" if self.language != "zh" else "做错"
        return "unknown" if self.language != "zh" else "未知"

    def _render_plan_summary(self, plan: QuizPlan) -> str:
        if not plan.templates:
            return "(empty plan)"
        lines = []
        if plan.analysis:
            lines.append(f"Analysis: {plan.analysis}")
        for template in plan.templates:
            lines.append(
                f"  - [{template.question_id}] ({template.question_type}/"
                f"{template.difficulty}) {template.topic}"
            )
        return "\n".join(lines)

    def _render_previous_questions(self, qa_pairs: list[QuizPair]) -> str:
        if not qa_pairs:
            return self._t("empty.no_previous_questions")
        return "\n".join(f"{i}. {qa.question}" for i, qa in enumerate(qa_pairs, 1))

    def _render_reference_block(self, template: QuizTemplate) -> str:
        """Mimic-mode reference block injected into ``quiz_step.user_template``.

        For ``custom`` templates this is the YAML-supplied empty marker so
        the LLM treats this as a generative task; for ``mimic`` templates
        we surface the library question (and its printed answer when the
        paper had one: docs/V14-ARCH.md §12.3 item 7) so the LLM shadows the
        source's style and difficulty rather than inventing a fresh stem.
        """
        if template.source != "mimic":
            return self._t("empty.no_reference")
        reference_q = (template.reference_question or "").strip()
        reference_a = (template.reference_answer or "").strip()
        if not reference_q and not reference_a:
            return self._t("empty.no_reference")
        lines: list[str] = []
        if reference_q:
            lines.append(f"参考题：\n{reference_q}")
        if reference_a:
            lines.append(f"参考答案：\n{reference_a}")
        return "\n\n".join(lines)

    def _render_question_markdown(self, qa: QuizPair, ordinal: int) -> str:
        """The stem and options. Upstream appended the answer and explanation; they stay on the server."""
        header = "题目" if self.language == "zh" else "Question"
        lines = [f"### {header} {ordinal}\n", qa.question]
        for option in self.card_options(qa):
            lines.append(f"- {option['label']}. {option['body']}")
        return "\n".join(lines).strip()

    @staticmethod
    def _qa_pair_to_dict(qa: QuizPair) -> dict[str, Any]:
        """Upstream's full shape, answers included: for server-side callers only, never for the stream."""
        return {
            "question_id": qa.question_id,
            "question": qa.question,
            "question_type": qa.question_type,
            "options": qa.options,
            "correct_answer": qa.correct_answer,
            "explanation": qa.explanation,
            "verify": qa.verify,
            "difficulty": qa.difficulty,
            "topic": qa.topic,
        }

    @staticmethod
    def _template_to_dict(template: QuizTemplate) -> dict[str, Any]:
        """A template for the page: the reference question's id, never its printed answer."""
        return {
            "question_id": template.question_id,
            "topic": template.topic,
            "question_type": template.question_type,
            "difficulty": template.difficulty,
            "source": template.source,
            "reference_id": template.reference_id,
        }

    # ------------------------------------------------------------------
    # Visible failure
    # ------------------------------------------------------------------
    async def _emit_visible_failure(self, stream: StreamBus, exc: BaseException) -> None:
        """One error event with a reason code and our own sentence (upstream also streamed the exception text
        into the answer body)."""
        call_id = new_call_id("quiz-failure")
        meta = build_trace_metadata(
            call_id=call_id,
            phase=STAGE_QUIZZING,
            label=self._t("labels.quiz_step", default="Question"),
            call_kind="llm_final_response",
            trace_id=call_id,
            trace_role="response",
            trace_group="stage",
        )
        if isinstance(exc, QuestionPipelineError):
            code, message = exc.code, str(exc)
        else:
            code, message = "quiz_failed", self._t("notices.repair_failed")
        await stream.error(
            message,
            source=SOURCE,
            stage=STAGE_QUIZZING,
            metadata=merge_trace_metadata(meta, {"trace_kind": "error", "code": code}),
        )

    # ------------------------------------------------------------------
    # YAML lookup
    # ------------------------------------------------------------------
    def _t(self, key: str, default: str = "", **kwargs: Any) -> str:
        value: Any = self._prompts
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        if not isinstance(value, str):
            return default
        if kwargs:
            try:
                return value.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return value
        return value


def _merge_issues(issues: list[str], report: dict[str, Any] | None) -> list[str]:
    extra = list((report or {}).get("issues") or [])
    return list(dict.fromkeys([*issues, *extra]))


# ---------------------------------------------------------------------------
# LoopHosts
# ---------------------------------------------------------------------------


class _BaseLoopHost:
    """Common LoopHost wiring shared by explore + quiz hosts.

    Subclasses customize the iteration trace metadata, the final-emission
    behavior, and the force-finalize copy.
    """

    def __init__(
        self,
        *,
        pipeline: QuestionPipeline,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        self._pipeline = pipeline
        self._stream = stream
        self._context = context
        self._client = client

    async def guard_context_window(self, messages: list[dict[str, Any]]) -> None:
        # No in-loop trimmer for the quiz pipeline. Per-phase message buffers
        # are bounded by max_iterations × per-call size.
        return

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        too_many = None
        if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
            too_many = self._pipeline._t(
                "notices.too_many_tool_calls",
                requested=len(tool_calls),
                limit=MAX_PARALLEL_TOOL_CALLS,
            )
        return await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=self._context,
            stream=self._stream,
            source=SOURCE,
            stage=self._stage,
            iteration_index=iteration,
            registry=self._pipeline.registry,
            kwarg_augmenter=self._pipeline._augment_tool_kwargs,
            retrieve_meta_factory=lambda meta, tn, ta: self._pipeline._retrieve_trace_metadata(
                meta, tool_name=tn, tool_args=ta
            ),
            tool_call_label=self._pipeline._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._pipeline._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._pipeline._t("notices.empty_tool_result"),
            start_retrieval_message=self._pipeline._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._pipeline._t),
            trace_id_prefix=self._trace_id_prefix,
        )

    async def resolve_pause(self, dispatch: DispatchOutcome) -> bool:
        # ``ask_user`` is not on this surface; a pause terminates the loop cleanly.
        return False

    async def emit_terminator(self, payload: dict[str, Any] | None) -> None:
        # No quiz tool is wired to terminate the loop with content.
        return

    def protocol_retry_notice(self) -> str:
        return self._pipeline._t(
            "notices.protocol_retry",
            default="The model violated the action-label protocol; retrying.",
        )

    def protocol_repair_message(self, violation: str) -> str:
        return self._pipeline._t(
            f"protocol.{violation}",
            default=f"Protocol violation: {violation}.",
        )

    # The two attributes below are set by each subclass.
    _stage: str = ""
    _trace_id_prefix: str = "iter"


class _ExploreLoopHost(_BaseLoopHost):
    """Drives the Explore phase. FINISH streams live as the preface.

    When the summarizer is on, layers it over the base ``dispatch_tools``:
    after the parent dispatch returns, this host fires one main-model LLM
    call per ``role=tool`` message to compress the raw result and substitutes
    it back into the loop's message buffer.
    """

    _stage = STAGE_EXPLORING
    _trace_id_prefix = "quiz-explore-iter"

    async def dispatch_tools(
        self,
        *,
        iteration: int,
        tool_calls: list[dict[str, Any]],
    ) -> DispatchOutcome:
        outcome = await super().dispatch_tools(iteration=iteration, tool_calls=tool_calls)
        if not self._pipeline.tool_summarizer_enabled or not outcome.tool_messages:
            return outcome

        # Build a tool_call_id → name map so the reflection node carries a
        # human-readable tool label.
        name_by_id: dict[str, str] = {}
        for tc in tool_calls:
            tc_id = tc.get("id") or ""
            if tc_id:
                name_by_id[tc_id] = str(tc.get("name") or "tool")

        summarized: list[dict[str, Any]] = []
        for message in outcome.tool_messages:
            new_message = dict(message)
            content = str(message.get("content") or "")
            tc_id = str(message.get("tool_call_id") or "")
            tool_name = name_by_id.get(tc_id, "tool")
            summary = await self._pipeline._summarize_tool_result(
                tool_name=tool_name,
                tool_result=content,
                iteration=iteration,
                stream=self._stream,
                client=self._client,
            )
            if summary:
                new_message["content"] = summary
            summarized.append(new_message)

        return DispatchOutcome(
            sources=outcome.sources,
            tool_messages=summarized,
            terminate=outcome.terminate,
            terminate_payload=outcome.terminate_payload,
            pause=outcome.pause,
            pause_payload=outcome.pause_payload,
            pause_tool_call_id=outcome.pause_tool_call_id,
        )

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"quiz-explore-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group="stage",
        )
        final_call_id = new_call_id("quiz-explore-final")
        final_meta = build_trace_metadata(
            call_id=final_call_id,
            phase=STAGE_EXPLORING,
            label=self._pipeline._t("labels.explore", default="Explore"),
            call_kind="llm_final_response",
            trace_id=final_call_id,
            trace_role="response",
            trace_group="stage",
        )
        return iter_meta, final_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Reached only when ``stream_body_live=False``; the explore loop runs
        # with ``stream_body_live=True``. Kept for protocol compliance.
        if not text:
            return
        await self._stream.content(
            text,
            source=SOURCE,
            stage=STAGE_EXPLORING,
            metadata=merge_trace_metadata(final_meta, {"trace_kind": "llm_output"}),
        )

    async def before_iteration(
        self,
        *,
        messages: list[dict[str, Any]],
        iteration: int,
        max_iterations: int,
    ) -> None:
        # V14-FIX1: the explore cap is strict (docs/V14-ARCH.md §8.3: rounds = calls). The last round is told to end
        # with FINISH and no tools, so that it is the preface instead of one more tool round.
        if max_iterations > 1 and iteration == max_iterations - 1:
            messages.append({"role": "user", "content": self._pipeline._t("protocol.last_round",
                                                                         default=EXPLORE_LAST_ROUND)})

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        # V14-FIX1: no forced-finish call once the explore rounds are spent (upstream adds up to two). The plan reads
        # the exploration trace, which keeps every tool result; the student just gets no preface this time.
        if self._pipeline.strict_explore_cap:
            await self._stream.progress(
                self._pipeline._t("notices.max_iterations_reached"),
                source=SOURCE,
                stage=STAGE_EXPLORING,
                metadata={"trace_kind": "warning"},
            )
            return "", False, 0
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_EXPLORING,
            trace_root="quiz-explore",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": "stage",
            },
            stream_body_live=True,
        )


class _QuizLoopHost(_BaseLoopHost):
    """Drives one quiz question's loop.

    FINISH text is buffered (``stream_body_live=False``); the pipeline
    parses + repairs + emits a structured ``quiz_question_emitted`` event
    after the loop returns. This host's ``emit_final`` is a deliberate
    no-op so the loop doesn't drop the raw JSON (with its answer) into the
    answer body.
    """

    _stage = STAGE_QUIZZING

    def __init__(
        self,
        *,
        pipeline: QuestionPipeline,
        template: QuizTemplate,
        stream: StreamBus,
        context: UnifiedContext,
        client: Any,
    ) -> None:
        super().__init__(pipeline=pipeline, stream=stream, context=context, client=client)
        self._template = template
        self._trace_id_prefix = f"quiz-{template.question_id}-iter"

    def build_iteration_trace_meta(self, iteration: int) -> tuple[dict[str, Any], dict[str, Any]]:
        iter_call_id = new_call_id(f"quiz-{self._template.question_id}-iter-{iteration}")
        iter_meta = build_trace_metadata(
            call_id=iter_call_id,
            phase=STAGE_QUIZZING,
            label=self._pipeline._t("labels.reasoning", default="Reasoning"),
            call_kind="llm_reasoning",
            trace_id=iter_call_id,
            trace_role="thought",
            trace_group=TRACE_GROUP_QUIZ,
            question_id=self._template.question_id,
        )
        # The visible question card is emitted by the pipeline after the
        # loop returns. ``final_meta`` is never consumed because
        # ``stream_body_live=False`` AND ``emit_final`` is a no-op.
        return iter_meta, iter_meta

    async def emit_final(self, text: str, final_meta: dict[str, Any]) -> None:
        # Intentional no-op. See class docstring.
        return

    async def force_finalize(
        self,
        *,
        messages: list[dict[str, Any]],
        start_iteration: int,
    ) -> tuple[str, bool, int]:
        return await self._pipeline._force_finish(
            client=self._client,
            messages=messages,
            stream=self._stream,
            stage=STAGE_QUIZZING,
            trace_root=f"quiz-{self._template.question_id}",
            trace_extras={
                "call_kind": "llm_reasoning",
                "trace_role": "thought",
                "trace_group": TRACE_GROUP_QUIZ,
                "question_id": self._template.question_id,
            },
            stream_body_live=False,
        )


# Awaitable re-export so host return types resolve cleanly when callers
# type-check this module in isolation.
_ = Awaitable  # type: ignore[assignment]

__all__ = [
    "CALL_KIND_QUIZ_QUESTION",
    "PRACTICE_TOOLS",
    "STAGE_EXPLORING",
    "STAGE_PLANNING",
    "STAGE_QUIZZING",
    "TRACE_KIND_QUIZ_FAILED",
    "TRUE_FALSE_OPTIONS",
    "QuestionPipeline",
    "QuestionPipelineError",
    "QuestionType",
    "QuizHistoryEntry",
    "QuizPair",
    "QuizPlan",
    "QuizTemplate",
]
