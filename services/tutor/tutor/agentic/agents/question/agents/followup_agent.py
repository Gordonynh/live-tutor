# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/agents/followup_agent.py, DeepTutor 1.6.15. No BaseAgent: one streamed call through
# the turn's adapter client (``build_openai_client``), with the trace-callback events BaseAgent used to send;
# ``_render_question_context`` copied, and it leaves the reference answer and explanation out until the question is
# graded (docs/V14-ARCH.md §5.4); prompt pack ``question_followup``.
"""Single-call follow-up agent for quiz question threads."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
import logging
from typing import Any

from tutor.agentic.core.trace import build_trace_metadata, new_call_id
from tutor.agentic.runtime.agentic import (
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
)
from tutor.agentic.runtime.agentic.usage import record_streamed_usage
from tutor.agentic.services.config import parse_language
from tutor.agentic.services.llm import get_llm_config
from tutor.agentic.services.prompt import get_prompt_manager
from tutor.agentic.services.prompt.language import append_language_directive

logger = logging.getLogger(__name__)

#: The prompt pack (``tutor/agentic/prompts/zh/question_followup.v1.yaml``).
PROMPT_AGENT = "question_followup"
#: WP14-6: 800 cut one real follow-up in six mid-sentence (Haiku 5.5's thinking counts toward it).
DEFAULT_MAX_TOKENS = 1500
DEFAULT_TEMPERATURE = 0.3

TraceCallback = Callable[[dict[str, Any]], Awaitable[None]]


def is_graded(question_context: dict[str, Any]) -> bool:
    """Whether the learner has answered the question (then the reference answer may be in the context)."""
    if question_context.get("graded") is True:
        return True
    return isinstance(question_context.get("is_correct"), bool)


class FollowupAgent:
    """Answer follow-up questions about a single quiz item in one LLM call."""

    def __init__(
        self,
        language: str = "zh",
        *,
        client: Any = None,
        token_tracker: UsageTracker | None = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = DEFAULT_TEMPERATURE,
        **kwargs: Any,
    ) -> None:
        # ``api_key`` / ``base_url`` / ``api_version`` of upstream callers are accepted and ignored: the turn's
        # adapter client carries the connection.
        _ = kwargs
        self.language = parse_language(language)
        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        self._client = client
        self.usage = token_tracker or UsageTracker(model=self.model)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self._trace_callback: TraceCallback | None = None
        try:
            self.prompts: dict[str, Any] = (
                get_prompt_manager().load_prompts(
                    module_name="question", agent_name=PROMPT_AGENT, language=self.language
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load follow-up prompts (%s)", type(exc).__name__)
            self.prompts = {}

    # ---- BaseAgent's surface, reduced ------------------------------------

    def get_prompt(self, key: str, default: str = "") -> str:
        value = self.prompts.get(key) if isinstance(self.prompts, dict) else None
        return value if isinstance(value, str) and value else default

    def set_trace_callback(self, callback: TraceCallback | None) -> None:
        self._trace_callback = callback

    async def _trace(self, update: dict[str, Any]) -> None:
        if self._trace_callback is None:
            return
        try:
            await self._trace_callback(update)
        except Exception:
            logger.debug("follow-up trace callback failed", exc_info=True)

    def _client_config(self) -> LLMClientConfig:
        return LLMClientConfig(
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

    async def stream_llm(
        self,
        *,
        user_prompt: str,
        system_prompt: str,
        stage: str = "followup_answer",
        attachments: list[Any] | None = None,
        trace_meta: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        """One streamed completion; yields the text pieces and reports them to the trace callback."""
        _ = attachments  # no images in this version
        meta = dict(trace_meta or {})
        client = self._client or build_openai_client(self._client_config())
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": True,
            **build_completion_kwargs(
                temperature=self.temperature,
                model=self.model,
                max_tokens=self.max_tokens,
                binding=self.binding,
                reasoning_effort=self.reasoning_effort,
            ),
            "stream_options": {"include_usage": True},
        }
        await self._trace({"event": "llm_call", "state": "running", "stage": stage, **meta})
        usage_seen = None
        chars = 0
        try:
            response = await client.chat.completions.create(**kwargs)
            async for chunk in response:
                frame = getattr(chunk, "usage", None)
                if frame is not None:
                    usage_seen = frame
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                text = (getattr(delta, "content", None) or "") if delta is not None else ""
                if not text:
                    continue
                chars += len(text)
                await self._trace(
                    {"event": "llm_call", "state": "streaming", "stage": stage, "chunk": text, **meta}
                )
                yield text
        except Exception:
            await self._trace({"event": "llm_call", "state": "error", "stage": stage, **meta})
            raise
        record_streamed_usage(self.usage, usage_seen)
        await self._trace(
            {"event": "llm_call", "state": "complete", "stage": stage, "streaming": True, **meta}
        )

    # ---- upstream's process ----------------------------------------------

    async def process(
        self,
        *,
        user_message: str,
        question_context: dict[str, Any],
        history_context: str = "",
        attachments: list[Any] | None = None,
    ) -> str:
        system_prompt = append_language_directive(
            self.get_prompt("system", ""),
            self.language,
        )
        user_prompt_template = self.get_prompt("answer_followup", "")
        if not user_prompt_template:
            user_prompt_template = (
                "Question context:\n{question_context}\n\n"
                "Conversation history:\n{history_context}\n\n"
                "User follow-up:\n{user_message}\n"
            )

        user_prompt = user_prompt_template.format(
            question_context=self._render_question_context(question_context),
            history_context=history_context or "(none)",
            user_message=user_message.strip() or "(empty)",
        )

        _chunks: list[str] = []
        async for _c in self.stream_llm(
            user_prompt=user_prompt,
            system_prompt=system_prompt,
            stage="followup_answer",
            attachments=attachments,
            trace_meta=build_trace_metadata(
                call_id=new_call_id(
                    f"quiz-followup-{question_context.get('question_id', 'question')}"
                ),
                phase="generation",
                label=f"Answer follow-up for {self._humanize_question_id(question_context.get('question_id', 'question'))}",
                call_kind="llm_generation",
                trace_id=str(question_context.get("question_id", "question")),
                question_id=str(question_context.get("question_id", "")),
            ),
        ):
            _chunks.append(_c)
        return "".join(_chunks)

    @staticmethod
    def _humanize_question_id(question_id: Any) -> str:
        raw = str(question_id or "").strip()
        if raw.lower().startswith("q_") and raw[2:].isdigit():
            return f"Question {raw[2:]}"
        return raw or "question"

    @staticmethod
    def _render_question_context(question_context: dict[str, Any]) -> str:
        options = question_context.get("options") or {}
        option_lines: list[str] = []
        if isinstance(options, dict):
            for key, value in options.items():
                if str(value or "").strip():
                    option_lines.append(f"{key}. {value}")
        elif isinstance(options, list):
            # live-tutor's cards hold options as [{label, body}].
            for option in options:
                if isinstance(option, dict) and str(option.get("body") or "").strip():
                    option_lines.append(f"{option.get('label', '')}. {option.get('body')}")

        correctness = question_context.get("is_correct")
        correctness_text = (
            "correct" if correctness is True else "incorrect" if correctness is False else "unknown"
        )
        graded = is_graded(question_context)

        lines = [
            f"Question ID: {question_context.get('question_id') or '(none)'}",
            f"Question type: {question_context.get('question_type') or '(none)'}",
            f"Difficulty: {question_context.get('difficulty') or '(none)'}",
            f"Topic: {question_context.get('topic') or question_context.get('concentration') or '(none)'}",
            "",
            "Question:",
            str(question_context.get("question", "") or "(none)"),
        ]
        if option_lines:
            lines.extend(["", "Options:", *option_lines])
        if graded:
            lines.extend(
                [
                    "",
                    f"Learner answer: {question_context.get('user_answer') or '(not provided)'}",
                    f"Learner result: {correctness_text}",
                    f"Reference answer: {question_context.get('correct_answer') or '(none)'}",
                    "",
                    "Explanation:",
                    str(question_context.get("explanation", "") or "(none)"),
                ]
            )
        else:
            # live-tutor (§5.4): before the learner answers, the context holds no answer at all, even if a
            # caller passed one in.
            lines.extend(["", "Learner answer: (not answered yet)", "Reference answer: (withheld until answered)"])
        knowledge_context = str(question_context.get("knowledge_context", "") or "").strip()
        if knowledge_context:
            lines.extend(["", "Knowledge context:", knowledge_context])
        return "\n".join(lines).strip()


__all__ = ["FollowupAgent", "is_graded"]
