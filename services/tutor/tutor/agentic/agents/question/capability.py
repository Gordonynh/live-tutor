# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/capability.py, DeepTutor 1.6.15. Reads ``config_overrides`` as a PracticeRequest;
# the follow-up branch and ``_build_trace_bridge`` kept; the mimic branch reads library questions
# (``templates_from_library``) instead of MinerU / temp files / path_service / uploaded PDFs / the
# "[Attached Documents]" fallback; errors carry reason codes; the turn runtime's hooks (library, session store,
# key check, question sink, stop signal) come from ``context.extension("practice")`` (docs/V14-ARCH.md §3.1, §4.2).
"""Deep Question Capability.

Routes one practice turn through the right question-generation path:

* followup — single-call ``FollowupAgent`` reply about one prior question
  (``metadata["question_followup_context"]``; no answer in it before the
  question is graded).
* custom mode — ``QuestionPipeline`` (explore → plan → per-question loop).
* mimic mode  — same pipeline, but library questions (or a paper) produce
  the templates and ``templates_override`` skips explore + plan.

What the turn runtime (``agentic/practice.py``) hands over in
``context.extension("practice")``, all optional:

* ``library`` — the ``LibraryService`` (mimic mode); default: the bound tool
  environment's.
* ``agent_store`` — the ``AgentSessionStore`` for the quiz history; default:
  the bound tool environment's.
* ``key_check`` — the answer-key check (docs/V14-ARCH.md §6.2); default
  :func:`practice_key_check` over ``agentic/practice_keys.py`` (``None`` turns it off);
  ``library_near`` binds its library near-duplicate lookup.
* ``on_question`` — receives every :class:`QuizPair` with its answer (store it
  in the library and the card's ``secret_json``); may return the card's
  ``library_question_id``.
* ``should_stop`` — the batch's time / spend stop signal.
* ``budgets`` — overrides of ``services/config/loader.py``'s stage budgets
  (the ``practice`` entry of ``limits.py``).
* ``explore`` / ``exploration_trace`` — the chat tool runs with
  ``explore=False`` and its own trace (docs/V14-ARCH.md §5.2).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from tutor.agentic.agents._shared.capability_result import emit_capability_result
from tutor.agentic.core.capability_protocol import CapabilityManifest, TurnCapability
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.trace import merge_trace_metadata
from tutor.agentic.i18n import StatusI18n
from tutor.agentic.runtime.agentic.usage import UsageTracker
from tutor.agentic.runtime.request_contracts import (
    get_capability_request_schema,
    validate_practice_request,
)
from tutor.agentic.runtime.stream_bus import StreamBus

logger = logging.getLogger(__name__)

STATUS_PACK = "question_status"
_DIFFICULTY_NAMES = {1: "easy", 2: "medium", 3: "hard", "1": "easy", "2": "medium", "3": "hard",
                     "易": "easy", "中": "medium", "难": "hard"}


def _difficulty(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    value = _DIFFICULTY_NAMES.get(raw, raw)
    value = str(value).strip().lower()
    return value if value in ("easy", "medium", "hard") else ""


def _env_deps() -> Any:
    try:
        from tutor.agentic.tools.start_lesson import current_env

        env = current_env()
    except Exception:
        return None
    return getattr(env, "deps", None) if env is not None else None


def practice_key_check(library_near: Any = None) -> Any:
    """The pipeline's ``key_check`` over ``agentic/practice_keys.py`` (WP14-2), or ``None`` when it is missing.

    ``library_near`` is ``practice_keys.KeyContext.library_near`` (the near-duplicate lookup in the library), bound
    by the turn runtime; without it only the batch and the mimic reference are compared.
    """
    try:
        from tutor.agentic import practice_keys
    except ImportError:
        return None

    def _check(template: Any, payload: dict[str, Any], *, previous: list[Any], final: bool) -> dict[str, Any]:
        refs = []
        if getattr(template, "source", "") == "mimic" and getattr(template, "reference_question", None):
            refs.append((template.reference_id, template.reference_question))
        ctx = practice_keys.KeyContext(
            earlier=[p.question for p in previous],
            references=refs,
            library_near=library_near,
            ref_question_id=getattr(template, "reference_id", None),
        )
        got = practice_keys.check(
            {**payload, "difficulty": getattr(template, "difficulty", "")},
            template.question_type,
            ctx,
            final=final,
        )
        return {"issues": list(got.issues), "verified": got.verified, "grader": got.grader}

    return _check


class DeepQuestionCapability(TurnCapability):
    manifest = CapabilityManifest(
        name="deep_question",
        description="Practice question generation (explore -> plan -> one loop per question).",
        stages=["exploring", "planning", "quizzing", "generation"],
        tools_used=["library_questions"],
        cli_aliases=["quiz"],
        request_schema=get_capability_request_schema("deep_question"),
    )

    @property
    def name(self) -> str:
        return self.manifest.name

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        i18n = StatusI18n(STATUS_PACK, context.language, module="question")
        hooks = context.extension("practice")
        raw = dict(context.config_overrides or {})
        if "count" not in raw and "num_questions" in raw:
            raw["count"] = raw.get("num_questions")  # upstream's field name
        overrides = validate_practice_request(raw)
        mode = str(overrides.get("mode", "custom") or "custom").strip().lower()
        topic = str(overrides.get("topic") or context.user_message or "").strip()

        followup_question_context = context.metadata.get("question_followup_context", {}) or {}
        if isinstance(followup_question_context, dict) and followup_question_context.get("question"):
            await self._run_followup(context, stream, followup_question_context, i18n=i18n)
            return

        # Validate user-fixable input before invoking any provider.
        if mode == "custom" and not topic:
            await self._error(stream, i18n, "topic_required")
            return

        num_questions = int(overrides.get("count") or 1)
        difficulty = _difficulty(overrides.get("difficulty"))
        question_types = list(overrides.get("question_types") or [])
        raw_counts = raw.get("per_type_counts") or {}
        per_type_counts = (
            {str(k): int(v) for k, v in raw_counts.items() if isinstance(v, int) and v > 0}
            if isinstance(raw_counts, dict)
            else {}
        )
        history_context = str(context.metadata.get("conversation_context_text", "") or "").strip()

        from tutor.agentic.agents.question.history import load_session_quiz_history

        quiz_history = await load_session_quiz_history(
            context.session_id or "", store=hooks.get("agent_store")
        )
        pipeline = self._build_pipeline(context, hooks)

        templates = None
        summary_extra: dict[str, Any] = {}
        if mode == "mimic":
            templates, trace = await self._mimic_templates(overrides, hooks)
            if templates is None:
                await self._error(stream, i18n, "mimic_needs_source")
                return
            summary_extra["skipped_figures"] = int(trace.get("skipped_figures", 0))
            if not templates:
                await self._error(stream, i18n, "mimic_empty", extra=summary_extra)
                return
            num_questions = len(templates)

        from tutor.agentic.agents.question.pipeline import QuestionPipelineError

        try:
            await pipeline.run(
                context=context,
                user_message=topic,
                num_questions=num_questions,
                difficulty=difficulty,
                question_types=question_types,
                per_type_counts=per_type_counts,
                conversation_context=history_context,
                quiz_history=quiz_history,
                templates_override=templates,
                explore=bool(hooks.get("explore", True)),
                exploration_trace=hooks.get("exploration_trace"),
                summary_extra=summary_extra,
                stream=stream,
            )
        except QuestionPipelineError:
            # The pipeline already emitted the error event with its reason code.
            return

    # ------------------------------------------------------------------
    def _build_pipeline(self, context: UnifiedContext, hooks: dict[str, Any]) -> Any:
        from tutor.agentic.agents.question.pipeline import QuestionPipeline
        from tutor.agentic.agents.question.request_config import build_question_runtime_config
        from tutor.agentic.services.config.loader import load_question_base_config

        runtime_config = build_question_runtime_config(base_config=load_question_base_config())
        return QuestionPipeline(
            language=context.language,
            enabled_tools=None if context.enabled_tools is None else list(context.enabled_tools),
            runtime_config=runtime_config,
            budgets=hooks.get("budgets"),
            key_check=hooks["key_check"] if "key_check" in hooks else practice_key_check(hooks.get("library_near")),
            on_question=hooks.get("on_question"),
            should_stop=hooks.get("should_stop"),
        )

    async def _mimic_templates(
        self, overrides: dict[str, Any], hooks: dict[str, Any]
    ) -> tuple[list[Any] | None, dict[str, Any]]:
        """Templates from library questions or a paper; ``(None, {})`` when the request names neither."""
        from tutor.agentic.agents.question.mimic_source import (
            DEFAULT_MAX_QUESTIONS,
            templates_from_library,
        )

        question_ids = [q for q in overrides.get("question_ids") or [] if isinstance(q, int)]
        paper_id = overrides.get("paper_id") or None
        if not question_ids and not paper_id:
            return None, {}
        library = hooks.get("library")
        if library is None:
            deps = _env_deps()
            library = getattr(deps, "library", None) if deps is not None else None
        if library is None:
            return [], {"skipped_figures": 0}
        max_questions = min(int(overrides.get("count") or DEFAULT_MAX_QUESTIONS), DEFAULT_MAX_QUESTIONS)
        if question_ids:
            max_questions = DEFAULT_MAX_QUESTIONS
        try:
            return await asyncio.to_thread(
                templates_from_library,
                library,
                question_ids=question_ids or None,
                paper_id=None if question_ids else paper_id,
                max_questions=max_questions,
            )
        except Exception as exc:
            logger.warning("mimic templates failed (%s)", type(exc).__name__)
            return [], {"skipped_figures": 0}

    async def _run_followup(
        self,
        context: UnifiedContext,
        stream: StreamBus,
        followup_question_context: dict[str, Any],
        *,
        i18n: StatusI18n,
    ) -> None:
        from tutor.agentic.agents.question.agents.followup_agent import FollowupAgent

        agent = FollowupAgent(language=context.language)
        usage: UsageTracker = agent.usage
        agent.set_trace_callback(self._build_trace_bridge(stream, i18n=i18n))
        async with stream.stage("generation", source=self.name):
            answer = await agent.process(
                user_message=context.user_message,
                question_context=followup_question_context,
                history_context=str(
                    context.metadata.get("conversation_context_text", "") or ""
                ).strip(),
                attachments=context.attachments,
            )
            if answer:
                await stream.content(answer, source=self.name, stage="generation")
            followup_payload: dict[str, Any] = {
                "response": answer or "",
                "mode": "followup",
                "question_id": followup_question_context.get("question_id", ""),
            }
            await emit_capability_result(stream, followup_payload, source=self.name, usage=usage)

    async def _error(
        self, stream: StreamBus, i18n: StatusI18n, code: str, *, extra: dict[str, Any] | None = None
    ) -> None:
        metadata: dict[str, Any] = {"code": code, "retryable": code != "mimic_empty"}
        if extra:
            metadata.update(extra)
        await stream.error(i18n.t(code, code), source=self.name, metadata=metadata)

    def _build_trace_bridge(self, stream: StreamBus, i18n: StatusI18n | None = None):
        async def _trace_bridge(update: dict[str, Any]) -> None:
            event = str(update.get("event", "") or "")
            stage = str(update.get("phase") or update.get("stage") or "generation")
            base_metadata = {
                key: value
                for key, value in update.items()
                if key
                not in {"event", "state", "response", "chunk", "result", "tool_name", "tool_args"}
            }

            if event == "llm_call":
                state = str(update.get("state", "running"))
                label = str(update.get("label", "") or "")
                if state == "running":
                    await stream.progress(
                        message=label,
                        source=self.name,
                        stage=stage,
                        metadata=merge_trace_metadata(
                            base_metadata,
                            {"trace_kind": "call_status", "call_state": "running"},
                        ),
                    )
                    return
                if state == "streaming":
                    chunk = str(update.get("chunk", "") or "")
                    if chunk:
                        await stream.thinking(
                            chunk,
                            source=self.name,
                            stage=stage,
                            metadata=merge_trace_metadata(
                                base_metadata,
                                {"trace_kind": "llm_chunk"},
                            ),
                        )
                    return
                if state == "complete":
                    was_streaming = update.get("streaming", False)
                    if not was_streaming:
                        response = str(update.get("response", "") or "")
                        if response:
                            await stream.thinking(
                                response,
                                source=self.name,
                                stage=stage,
                                metadata=merge_trace_metadata(
                                    base_metadata,
                                    {"trace_kind": "llm_output"},
                                ),
                            )
                    await stream.progress(
                        message="",
                        source=self.name,
                        stage=stage,
                        metadata=merge_trace_metadata(
                            base_metadata,
                            {"trace_kind": "call_status", "call_state": "complete"},
                        ),
                    )
                    return
                if state == "error":
                    # Our own sentence with a reason code, never the provider's text (docs/V14-ARCH.md §4.3).
                    fallback = (
                        i18n.t("llm_call_failed", "LLM call failed.")
                        if i18n is not None
                        else "LLM call failed."
                    )
                    await stream.error(
                        fallback,
                        source=self.name,
                        stage=stage,
                        metadata=merge_trace_metadata(
                            base_metadata,
                            {"trace_kind": "call_status", "call_state": "error", "code": "llm_call_failed"},
                        ),
                    )
                    return

            if event == "tool_call":
                await stream.tool_call(
                    tool_name=str(update.get("tool_name", "") or "tool"),
                    args=update.get("tool_args", {}) or {},
                    source=self.name,
                    stage=stage,
                    metadata=merge_trace_metadata(
                        base_metadata,
                        {"trace_kind": "tool_call"},
                    ),
                )
                return

            if event == "tool_result":
                state = str(update.get("state", "complete"))
                result = str(update.get("result", "") or "")
                if state == "error":
                    await stream.error(
                        result,
                        source=self.name,
                        stage=stage,
                        metadata=merge_trace_metadata(
                            base_metadata,
                            {"trace_kind": "tool_result"},
                        ),
                    )
                    return
                await stream.tool_result(
                    tool_name=str(update.get("tool_name", "") or "tool"),
                    result=result,
                    source=self.name,
                    stage=stage,
                    metadata=merge_trace_metadata(
                        base_metadata,
                        {"trace_kind": "tool_result"},
                    ),
                )

        return _trace_bridge


__all__ = ["DeepQuestionCapability"]
