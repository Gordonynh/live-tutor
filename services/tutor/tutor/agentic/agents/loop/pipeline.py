# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/loop/pipeline.py, DeepTutor 1.6.15. Knowledge-base seed and manifests, PageIndex, MCP/CLI
# provider views, workspace and sandbox binding, notebooks, partners, the TypeScript engine and per-tool kwargs of
# cut tools removed; tool surface per docs/V13-ARCH.md §3.3; settlement budget read from the chat params. V13-FIX2:
# ``retain_runtime_snapshots`` keeps a changed runtime snapshot in the history and appends the new value after it.
"""Turn assembly for the exploring-loop agent.

This is the loop's *host*: it owns everything :class:`~tutor.agentic.agents.loop.agent_loop.AgentLoop`
needs to run a turn — the LLM client, the round and token budgets, the tool
surface, the message list, tool dispatch and kwargs injection, the capability
hooks — and none of what makes a turn a *chat* turn.

What a specific loop owns is stated as three class attributes
(:attr:`~AgenticLoopPipeline.prompt_module`, :attr:`~AgenticLoopPipeline.prompt_agent`,
:attr:`~AgenticLoopPipeline.prompt_assembler_class`): which prompt pack to load
and how to assemble it into a system prompt. Chat is the default profile
because chat is what the base blocks describe; a loop with its own protocol —
mastery tutoring — subclasses and swaps the profile instead of adding a
correction block on top of chat's.

Tool composition is deliberately *not* one of those seams. A specialised loop
gets the same surface a chat turn would (the user's composer toggles, the same
auto-mount rules) plus its capability's own tools, so switching modes never
silently takes a tool away. A loop that wants a narrower surface overrides
:meth:`~AgenticLoopPipeline._compose_enabled_tools`.
"""

from __future__ import annotations

import logging
from typing import Any

from tutor.agentic.agents._shared.tool_composition import (
    ToolMountFlags,
    compose_enabled_tools,
    default_optional_tools,
    user_has_mastery_topics,
    user_has_memory,
)
from tutor.agentic.agents.loop.context_budget import LLMRequestSnapshot, build_context_budget
from tutor.agentic.agents.loop.prompt_blocks import LoopPromptAssembler
from tutor.agentic.capabilities import (
    LoopExtension,
    PromptBlock,
    active_loop_capabilities,
    any_exclusive_capability_active,
)
from tutor.agentic.capabilities.protocol import END_LOOP
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.core.tool_protocol import ToolLookup
from tutor.agentic.core.trace import (
    build_trace_metadata,
    merge_trace_metadata,
    new_call_id,
)
from tutor.agentic.runtime.agentic import (
    DispatchOutcome,
    LLMClientConfig,
    UsageTracker,
    build_completion_kwargs,
    build_openai_client,
    can_use_native_tool_calling,
    dispatch_tool_calls,
)
from tutor.agentic.runtime.agentic.tool_dispatch import (
    MAX_PARALLEL_TOOL_CALLS,
    tool_error_message_factory,
)
from tutor.agentic.runtime.registry.deferred_tools import DeferredToolLoader
from tutor.agentic.runtime.registry.tool_registry import get_tool_registry
from tutor.agentic.runtime.stream_bus import StreamBus
from tutor.agentic.services.config import get_chat_params
from tutor.agentic.services.llm import (
    get_llm_config,
    get_token_limit_kwargs,  # noqa: F401  (re-exported for tests)
    prepare_multimodal_messages,
    supports_tools,  # noqa: F401  (re-exported for tests)
)
from tutor.agentic.services.llm.context_window import resolve_effective_context_window
from tutor.agentic.services.prompt import get_prompt_manager, normalize_language
from tutor.agentic.services.prompt.lookup import prompt_text as _prompt_text
from tutor.agentic.tools.builtin import MEMORY_READER_KWARG

logger = logging.getLogger(__name__)

LOOP_EXCLUDED_TOOLS: set[str] = set()
LOOP_OPTIONAL_TOOLS = default_optional_tools(excluded=LOOP_EXCLUDED_TOOLS)

# Exploring-loop budget: max LLM rounds in one turn's loop. A round without
# tool calls ends the loop early — that is the normal exit. Upstream's default;
# live-tutor's chat params (services.config) start from docs/V13-ARCH.md §8.2.
DEFAULT_MAX_ROUNDS = 8
# Tool-capable rounds after the exploration budget before the forced finish.
DEFAULT_SETTLEMENT_ROUNDS = 3
CONTEXT_WINDOW_GUARD_RATIO = 0.9
# Provider image token accounting varies by model and resolution. Reserve a
# conservative amount for each image instead of treating source pixels as free.
IMAGE_TOKEN_GUARD_RESERVE = 4096
_DispatchOutcome = DispatchOutcome


def _read_int(cfg: Any, *, key: str, default: int) -> int:
    if isinstance(cfg, dict):
        value = cfg.get(key, default)
    else:
        value = default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalise_user_reply(raw: Any) -> tuple[str, list[dict[str, str]] | None]:
    if isinstance(raw, str):
        return raw, None
    if isinstance(raw, dict):
        text = str(raw.get("text") or "")
        answers_raw = raw.get("answers")
        if isinstance(answers_raw, list) and answers_raw:
            answers: list[dict[str, str]] = []
            for entry in answers_raw:
                if not isinstance(entry, dict):
                    continue
                qid = str(entry.get("questionId") or entry.get("id") or "").strip()
                if qid:
                    answers.append({"questionId": qid, "text": str(entry.get("text") or "")})
            return text, answers or None
        return text, None
    return str(raw or ""), None


def _format_user_reply_body(
    text: str,
    answers: list[dict[str, str]] | None,
    ask_user_payload: dict[str, Any],
    *,
    prompts: dict[str, Any] | None = None,
) -> str:
    prompt_map = prompts or {}
    empty = _prompt_text(prompt_map, ("empty", "empty_reply"), "(empty reply)")
    skipped = _prompt_text(prompt_map, ("empty", "skipped_reply"), "(skipped)")
    question_fallback = _prompt_text(prompt_map, ("empty", "question_fallback"), "(question)")
    user_answered = _prompt_text(prompt_map, ("empty", "user_answered"), "User answered:")
    if answers:
        prompts_by_id: dict[str, str] = {}
        for q in ask_user_payload.get("questions") or []:
            if isinstance(q, dict):
                qid = str(q.get("id") or "")
                prompts_by_id[qid] = str(q.get("prompt") or qid)
        lines = [user_answered]
        for entry in answers:
            qid = entry.get("questionId", "")
            prompt = prompts_by_id.get(qid) or qid or question_fallback
            value = (entry.get("text") or "").strip() or skipped
            lines.append(f"- {prompt}\n  -> {value}")
        return "\n".join(lines)
    flat = (text or "").strip() or empty
    return f"{user_answered} {flat}"


def _merge_prompt_packs(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Overlay *override* onto *base*, one nesting level at a time.

    Recursive because a pack's sections are dicts (``loop``, ``notices``): a
    loop that restates ``loop.system`` must not thereby drop ``loop.user`` and
    every notice its engine still emits.
    """
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _merge_prompt_packs(current, value)
        else:
            merged[key] = value
    return merged


def _flatten_ask_user_summary(ask_user_payload: dict[str, Any]) -> str:
    questions = ask_user_payload.get("questions") or []
    if isinstance(questions, list) and questions:
        prompts = [str(q.get("prompt") or "") for q in questions if isinstance(q, dict)]
        prompts = [p for p in prompts if p]
        if prompts:
            return " | ".join(prompts)
    return str(ask_user_payload.get("question") or "")


class AgenticLoopPipeline:
    """Run one turn as a single exploring agent loop.

    Subclass to build a loop that is not chat: point the three profile
    attributes below at your own prompt pack and assembler. Everything else —
    the tool surface, dispatch, budgets, capability hooks — is inherited as-is.
    """

    #: Prompt pack this loop reads its copy from, resolved by the prompt
    #: manager as ``<module>/<agent>`` per language.
    prompt_module: str = "chat"
    prompt_agent: str = "agentic_chat"
    #: Optional pack loaded *underneath* the one above, key by key. Most of a
    #: pack is engine copy — tool-call labels, retry notices, the snip marker —
    #: which belongs to the loop machinery rather than to any one loop. A
    #: specialised pack states only what makes it that loop and inherits the
    #: rest from here, so a new notice added to the engine reaches every loop
    #: instead of silently falling back to an English default in all but one.
    prompt_base_module: str | None = None
    prompt_base_agent: str | None = None
    #: Assembler that turns the turn's fragments into the system prompt. The
    #: base one describes chat; a loop with its own protocol supplies its own
    #: (see :meth:`LoopPromptAssembler.foundation_blocks`).
    prompt_assembler_class: type[LoopPromptAssembler] = LoopPromptAssembler
    #: live-tutor (V13-FIX2): leave snapshots the replayed history carries where they are, even when a section's
    #: value changed (the new value is appended as usual). The history then stays the byte prefix the previous
    #: request sent. Needs a history replayed with ``keep_snapshots`` (ContextBuilder.retain_runtime_snapshots).
    retain_runtime_snapshots: bool = False
    def __init__(
        self,
        language: str = "en",
        *,
        max_rounds: int | None = None,
        settlement_rounds: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        initial_tool_choice: str | None = None,
        event_source: str = "chat",
        event_stage: str = "responding",
        emit_result: bool = True,
    ) -> None:
        # Prompt resources fall back to English; the requested output language
        # must still reach the assembler's final language directive.
        self.language = normalize_language(language)
        self.llm_config = get_llm_config()
        self.binding = getattr(self.llm_config, "binding", None) or "openai"
        self.model = getattr(self.llm_config, "model", None)
        self.api_key = getattr(self.llm_config, "api_key", None)
        self.base_url = getattr(self.llm_config, "base_url", None)
        self.api_version = getattr(self.llm_config, "api_version", None)
        self.extra_headers = getattr(self.llm_config, "extra_headers", None) or {}
        self.reasoning_effort = getattr(self.llm_config, "reasoning_effort", None)
        # Process-wide registry, the base for the whole turn.
        self.registry: ToolLookup = get_tool_registry()
        self._usage = UsageTracker(model=self.model)
        # External (MCP) providers are not ported: no deferred tools, no scoped view.
        self._deferred_loader: DeferredToolLoader | None = None
        self._deferred_pool: list[Any] = []
        # A selected capability may require one specific tool on the first
        # internal loop round. Later rounds return to model-directed selection.
        self.initial_tool_choice = (initial_tool_choice or "").strip() or None
        # The blocks the turn's system prompt was rendered from, kept for the
        # context-budget breakdown (see ``measure_context_budget``).
        self._last_prompt_blocks: list[PromptBlock] = []
        # The loop engine is capability-neutral. Chat keeps these defaults;
        # capabilities such as visualize can reuse the exact loop while owning
        # their stream namespace and final result envelope.
        self.event_source = str(event_source or "chat")
        self.event_stage = str(event_stage or "responding")
        self.emit_result = bool(emit_result)
        self.last_result: dict[str, Any] | None = None

        try:
            chat_cfg = get_chat_params()
        except Exception as exc:
            logger.warning("Failed to load chat params, using defaults: %s", exc)
            chat_cfg = {}
        try:
            self._chat_temperature = float(chat_cfg.get("temperature", 0.2))
        except (TypeError, ValueError):
            self._chat_temperature = 0.2
        self._max_rounds = _read_int(chat_cfg, key="max_rounds", default=DEFAULT_MAX_ROUNDS)
        self._settlement_rounds = _read_int(
            chat_cfg, key="settlement_rounds", default=DEFAULT_SETTLEMENT_ROUNDS
        )
        self._exploring_max_tokens = _read_int(
            chat_cfg.get("exploring"), key="max_tokens", default=1600
        )
        self._respond_max_tokens = _read_int(
            chat_cfg.get("responding"), key="max_tokens", default=8000
        )
        # Per-capability overrides (e.g. deep solve forwards its own round
        # budget / temperature / answer-token cap, read from the solve
        # settings). Chat itself passes none and keeps the chat_cfg values.
        if max_rounds is not None:
            self._max_rounds = max(1, int(max_rounds))
        if settlement_rounds is not None:
            self._settlement_rounds = max(0, int(settlement_rounds))
        if temperature is not None:
            self._chat_temperature = float(temperature)
        if max_tokens is not None:
            self._respond_max_tokens = max(256, int(max_tokens))

        self._prompts: dict[str, Any] = self._load_prompt_pack()
        self._prompt_assembler = self.prompt_assembler_class(
            prompts=self._prompts,
            language=self.language,
        )
        self._client_config = LLMClientConfig(
            binding=self.binding,
            model=self.model,
            api_key=self.api_key,
            base_url=self.base_url,
            api_version=self.api_version,
            extra_headers=self.extra_headers or None,
            reasoning_effort=self.reasoning_effort,
            wire_api=getattr(self.llm_config, "wire_api", None) or "auto",
            api_format=getattr(self.llm_config, "api_format", None) or "auto",
        )

    def _load_prompt_pack(self) -> dict[str, Any]:
        """This loop's copy, with :attr:`prompt_base_module` merged underneath."""
        pack = self._read_prompt_pack(self.prompt_module, self.prompt_agent)
        if not self.prompt_base_module or not self.prompt_base_agent:
            return pack
        base = self._read_prompt_pack(self.prompt_base_module, self.prompt_base_agent)
        return _merge_prompt_packs(base, pack)

    def _read_prompt_pack(self, module_name: str, agent_name: str) -> dict[str, Any]:
        try:
            return (
                get_prompt_manager().load_prompts(
                    module_name=module_name,
                    agent_name=agent_name,
                    language=self.language,
                )
                or {}
            )
        except Exception as exc:
            logger.warning("Failed to load %s/%s prompts: %s", module_name, agent_name, exc)
            return {}

    @property
    def usage(self) -> UsageTracker:
        return self._usage

    @property
    def tool_lookup(self) -> ToolLookup:
        """Registry to use for this turn (upstream's scoped provider view is not ported)."""
        return self.registry

    @property
    def max_rounds(self) -> int:
        return max(1, self._max_rounds)

    @property
    def settlement_rounds(self) -> int:
        """Tool-capable rounds after the exploration budget, before the forced finish."""
        return max(0, getattr(self, "_settlement_rounds", DEFAULT_SETTLEMENT_ROUNDS))

    def effective_max_rounds(self, context: UnifiedContext) -> int:
        """Round budget for this turn, lifted to satisfy any capability minimum.

        A capability that needs guaranteed loop headroom — the subagent
        capability, which must allow its full consult budget plus a finishing
        round — sets ``context.runtime.min_loop_rounds``; the loop honours
        the larger of that and the configured budget. A generic seam (like
        solve's ``solve_max_replans``) so the loop stays capability-agnostic.
        """
        try:
            floor = int(context.runtime.min_loop_rounds or 0)
        except (TypeError, ValueError):
            floor = 0
        return max(self.max_rounds, floor)

    @property
    def exploring_max_tokens(self) -> int:
        return max(128, self._exploring_max_tokens)

    @property
    def respond_max_tokens(self) -> int:
        return max(256, self._respond_max_tokens)

    @property
    def loop_max_tokens(self) -> int:
        """Single per-round token budget for the merged loop.

        The loop has no separate exploring/respond split, so every round —
        including the round that writes the final answer — uses one budget.
        It must be large enough for a full answer; the responding budget is
        that ceiling (tool-only rounds rarely approach it).
        """
        return self.respond_max_tokens

    async def run(self, context: UnifiedContext, stream: StreamBus) -> dict[str, Any]:
        enabled_tools = self._compose_enabled_tools(context)
        use_native_tools = bool(enabled_tools) and self._can_use_native_tool_calling()
        tool_schemas = (
            self._build_llm_tool_schemas(enabled_tools, context) if use_native_tools else None
        )
        if tool_schemas:
            # Reuse the last admitted order. Removed tools stay removed.
            prior = (context.runtime.previous_model_turn or {}).get("tools") or []
            order = {item["function"]["name"]: i for i, item in enumerate(prior)}
            tool_schemas.sort(key=lambda item: order.get(item["function"]["name"], len(order)))

        from tutor.agentic.agents.loop.agent_loop import AgentLoop

        loop = AgentLoop(
            pipeline=self,
            context=context,
            stream=stream,
            client=self._build_openai_client(),
            enabled_tools=enabled_tools if use_native_tools else [],
            tool_schemas=tool_schemas,
        )
        self.last_result = await loop.run()
        return self.last_result

    # ---- prompt assembly -------------------------------------------------

    def _build_system_prompt(
        self,
        enabled_tools: list[str],
        context: UnifiedContext,
        *,
        include_tool_manifest: bool = True,
    ) -> str:
        # Assemble once, then render: the context-budget breakdown is measured
        # from these very blocks, so a second ``blocks()`` call could drift from
        # the prompt actually sent.
        self._last_prompt_blocks = self._prompt_assembler.blocks(
            context=context,
            tool_manifest=self._tool_manifest(enabled_tools),
            capability_blocks=self._capability_system_blocks(context),
            include_tool_manifest=include_tool_manifest,
        )
        stable_blocks, self._runtime_snapshots = self._prompt_assembler.split_for_replay(
            self._last_prompt_blocks
        )
        return self._prompt_assembler.render(
            stable_blocks,
            allow_user_override=not bool(context.metadata.get("reply_language_fixed")),
        )

    def _build_loop_messages(
        self,
        *,
        context: UnifiedContext,
        enabled_tools: list[str],
        kb_seed: str = "",
        include_tool_manifest: bool = True,
    ) -> list[dict[str, Any]]:
        """Build the turn's ONE conversation.

        The loop appends each round (assistant + ``role=tool`` results) to
        this list, so the system prompt stays byte-stable for the whole turn
        and the cache prefix is preserved. Capability seeds ride inside the
        trailing user message, not the system prompt.
        """
        system_prompt = self._build_system_prompt(
            enabled_tools,
            context,
            include_tool_manifest=include_tool_manifest,
        )
        user_content = self._prompt_assembler.user_message(
            context=context,
            kb_seed=kb_seed,
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        history = context.runtime.model_history
        if history is not None:
            from copy import deepcopy

            messages.extend(deepcopy(history))
        for item in context.conversation_history if history is None else []:
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, (str, list)):
                message: dict[str, Any] = {"role": role, "content": content}
                if role == "assistant" and isinstance(item.get("_provider_response_state"), dict):
                    message["_provider_response_state"] = item["_provider_response_state"]
                messages.append(message)
            elif role == "system" and isinstance(content, str) and content.strip():
                # ContextBuilder emits the compressed-history summary as a
                # leading system message; deliver it right after the system
                # prompt so compacted turns stay visible to the model.
                header = _prompt_text(
                    self._prompts,
                    ("notices", "conversation_summary_header"),
                    "[Conversation summary]",
                )
                messages.append({"role": "system", "content": f"{header}\n{content}"})
        previous_snapshots = {
            item["_context_snapshot"]: item.get("content")
            for item in messages
            if isinstance(item.get("_context_snapshot"), str)
        }
        snapshots = dict(self._runtime_snapshots)
        # The rolling summary is a runtime fact like any other: it is rewritten
        # when compaction runs, so it must reach the model as a *trailing*
        # snapshot rather than a leading system message. Appended last, a
        # rewrite (and the compaction that causes it) only ever adds bytes after
        # everything the previous request already sent, keeping that request a
        # prompt-cache hit; the snapshot tag makes the unchanged case a no-op on
        # later turns instead of re-appending a fresh copy every turn.
        from tutor.agentic.services.session.model_history import (
            SUMMARY_SNAPSHOT_NAME,
            summary_snapshot,
        )

        metadata = context.metadata if isinstance(context.metadata, dict) else {}
        summary_row = summary_snapshot(str(metadata.get("conversation_summary") or ""))
        if summary_row is not None:
            snapshots[SUMMARY_SNAPSHOT_NAME] = summary_row["content"]
        for name in sorted(previous_snapshots.keys() - snapshots.keys()):
            snapshots[name] = (
                f"[Runtime context: {name}]\nThis section is now empty; earlier values no longer apply."
            )
        # A changed runtime section replaces its old version in this request.
        # The archive remains intact; actual dialogue/tool evidence is untouched.
        messages = [
            item
            for item in messages
            if self.retain_runtime_snapshots
            or not (
                item.get("role") == "user"
                and isinstance(item.get("_context_snapshot"), str)
                and snapshots.get(item["_context_snapshot"]) != item.get("content")
            )
        ]
        self._model_turn_start = len(messages)
        for name, snapshot in snapshots.items():
            if previous_snapshots.get(name) != snapshot:
                messages.append({"role": "user", "content": snapshot, "_context_snapshot": name})
        messages.append({"role": "user", "content": user_content})
        return self._prepare_messages_with_attachments(messages, context)

    def _finish_exhausted_instruction(self) -> str:
        return self._prompt_assembler.finish_exhausted_instruction()

    def _settle_exhausted_instruction(self) -> str:
        return self._prompt_assembler.settle_exhausted_instruction()

    def _tool_manifest(self, enabled_tools: list[str]) -> str:
        names = list(enabled_tools)
        if self._deferred_loader is not None:
            for name in sorted(self._deferred_loader.loaded_names):
                if name not in names:
                    names.append(name)
        try:
            return self.tool_lookup.build_prompt_text(
                names,
                format="list_with_usage",
                language=self.language,
            )
        except TypeError:
            return self.tool_lookup.build_prompt_text(names)
        except Exception:
            logger.warning("failed to build tool prompt text", exc_info=True)
            return ""

    def _tool_result_snip_marker(self) -> str:
        return self._t(
            "notices.tool_result_snipped",
            default=(
                "[earlier tool result snipped to stay within context window; "
                "call the same tool again if the content is still needed]"
            ),
        )

    def _prepare_messages_with_attachments(
        self,
        messages: list[dict[str, Any]],
        context: UnifiedContext,
    ) -> list[dict[str, Any]]:
        return prepare_multimodal_messages(
            messages,
            context.attachments,
            binding=self.binding,
            model=self.model,
        ).messages

    # ---- tool composition ------------------------------------------------

    @staticmethod
    def _is_mastery_turn(context: UnifiedContext) -> bool:
        return bool(context.metadata.get("mastery_mode")) or context.active_capability == "mastery"

    def _compose_enabled_tools(self, context: UnifiedContext) -> list[str]:
        composed = compose_enabled_tools(
            registry=self.tool_lookup,
            requested_tools=context.enabled_tools,
            optional_whitelist=LOOP_OPTIONAL_TOOLS,
            mount_flags=ToolMountFlags(
                has_memory=user_has_memory(context),
                # Reaching a mastery topic is a chat-wide affordance; a mastery
                # turn moves between paths with its own tools.
                has_mastery_nav=(
                    self._mastery_nav_available(context) and not self._is_mastery_turn(context)
                ),
                is_chat_turn=not self._is_mastery_turn(context),
            ),
            capability_owned=self._capability_owned_tools(context),
            exclusive=self._exclusive_capability_active(context),
            builtin_whitelist=(
                set(context.allowed_builtin_tools)
                if context.allowed_builtin_tools is not None
                else None
            ),
        )
        return list(dict.fromkeys(composed))

    def _mastery_nav_available(self, context: UnifiedContext) -> bool:
        """Whether this turn should be able to point at a mastery topic.

        Resolved once per turn and cached on the context.
        """
        cached = context.metadata.get("_mastery_nav_available")
        if isinstance(cached, bool):
            return cached
        available = user_has_mastery_topics(context)
        context.metadata["_mastery_nav_available"] = available
        return available

    def _active_loop_capabilities(self, context: UnifiedContext) -> tuple[LoopExtension, ...]:
        return active_loop_capabilities(context)

    @staticmethod
    def _exclusive_capability_active(context: UnifiedContext) -> bool:
        """True when a capability owns the turn (its tools replace chat's built-ins)."""
        return any_exclusive_capability_active(context)

    def _capability_owned_tools(self, context: UnifiedContext) -> tuple[str, ...]:
        """The active capabilities' own tools — added on top of chat's full surface."""
        names: list[str] = []
        for cap in self._active_loop_capabilities(context):
            names.extend(cap.owned_tools)
        return tuple(names)

    def _capability_rebinding_tools(self, context: UnifiedContext) -> frozenset[str]:
        """Tools that repoint the rest of the round at a different target.

        Optional, like ``pre_loop``: a capability declares the tools whose
        effect the round's other calls must see (``mastery_switch`` moves the
        turn onto another path), and the dispatcher runs them first and
        re-binds the rest against the result.
        """
        names: list[str] = []
        for cap in self._active_loop_capabilities(context):
            names.extend(getattr(cap, "rebinding_tools", ()) or ())
        return frozenset(names)

    def _capability_system_blocks(self, context: UnifiedContext):
        blocks = []
        for cap in self._active_loop_capabilities(context):
            block = cap.system_block(
                context,
                language=self.language,
                prompts=self._prompts,
            )
            if block is not None:
                blocks.append(block)
        return blocks

    def _capability_pre_loop_seed(self, context: UnifiedContext) -> str:
        seeds = [
            seed.strip()
            for cap in self._active_loop_capabilities(context)
            if (seed := cap.pre_loop_seed(context))
        ]
        return "\n\n".join(seed for seed in seeds if seed)

    def _capability_settlement_recovery(
        self,
        context: UnifiedContext,
    ) -> tuple[str, tuple[str, ...]] | None:
        """Ask for a receipt-backed, restricted final tool action after settlement."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "settlement_recovery", None)
            if not callable(hook):
                continue
            try:
                recovery = hook(context)
            except Exception:
                logger.warning("Settlement recovery failed for %s", cap.name, exc_info=True)
                continue
            if recovery is not None:
                return recovery
        return None

    def _capability_finish_instruction(self, context: UnifiedContext, final_text: str) -> str:
        """Let an active capability reject a narrow tool-less finish once.

        This is a protocol guard, not a content generator: capabilities return
        a short instruction only when their own state proves that required tool
        work remains. A guard failure must not sink the learner's answer.
        """
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "finish_instruction", None)
            if not callable(hook):
                continue
            try:
                instruction = hook(context, final_text)
            except Exception:
                logger.warning(
                    "finish guard failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            content = str(instruction or "").strip()
            if content:
                return content
        return ""

    def _capability_tool_round_output_policy(
        self,
        context: UnifiedContext,
        final_text: str,
        tool_names: tuple[str, ...],
    ) -> str:
        """Let a finish-guard capability classify a tool round's prose."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "tool_round_output_policy", None)
            if not callable(hook):
                continue
            try:
                policy = str(hook(context, final_text, tool_names) or "").strip()
            except Exception:
                logger.warning(
                    "tool-round policy failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            if policy in {"publish", "discard"}:
                return policy
        return ""

    def _capability_final_text_override(
        self,
        context: UnifiedContext,
        final_text: str,
    ) -> str | None:
        """Return a capability-owned canonical answer after private protocol work."""
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "final_text_override", None)
            if not callable(hook):
                continue
            try:
                override = hook(context, final_text)
            except Exception:
                logger.warning(
                    "final-text override failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            if override is not None:
                return str(override).strip()
        return None

    def _has_capability_finish_guard(self, context: UnifiedContext) -> bool:
        """Whether a capability may need to inspect a tool-less finish first."""
        return any(
            callable(getattr(cap, "finish_instruction", None))
            for cap in self._active_loop_capabilities(context)
        )

    def _capability_buffers_visible_output(self, context: UnifiedContext) -> bool:
        """Whether an active capability must see a round before the user does.

        Buffering a round costs the turn its streaming: nothing reaches the
        reader until the round is complete and its protocol has ruled. That is
        the right trade only for a capability whose rounds are *protocol
        artefacts* — a visualization payload, a private invoke/no-invoke
        decision — where the prose either never belongs to the reader or is
        republished verbatim by ``final_text_override`` and would otherwise
        appear twice.

        Ordinary tutoring and authoring prose streams immediately. Finish
        checks may request more tool work, but cannot withdraw public text.

        Declared explicitly rather than inferred, because the two groups are
        indistinguishable from their hooks: both define ``finish_instruction``.
        """
        return any(
            bool(getattr(cap, "buffers_visible_output", False))
            for cap in self._active_loop_capabilities(context)
        )

    async def _capability_pre_loop_briefings(
        self,
        context: UnifiedContext,
        stream: StreamBus,
    ) -> str:
        """Run each active capability's optional async ``pre_loop`` hook and
        join their returned blocks into one seed fragment.

        The hook is optional (read via ``getattr`` so plain capabilities are
        unaffected) and runs once before the answer loop's first LLM call —
        see the ``pre_loop`` docstring on :class:`LoopExtension`. Failures are
        swallowed: a pre-pass is best-effort grounding and must never sink the
        turn.
        """
        blocks: list[str] = []
        for cap in self._active_loop_capabilities(context):
            hook = getattr(cap, "pre_loop", None)
            if not callable(hook):
                continue
            try:
                block = await hook(context, stream, usage=self._usage)
            except Exception:
                logger.warning(
                    "pre_loop hook failed for capability %s",
                    getattr(cap, "name", "?"),
                    exc_info=True,
                )
                continue
            content = (getattr(block, "content", "") or "").strip()
            if content:
                blocks.append(content)
        return "\n\n".join(blocks)

    def _build_llm_tool_schemas(
        self,
        enabled_tools: list[str],
        context: UnifiedContext,
    ) -> list[dict[str, Any]]:
        schemas = self.tool_lookup.build_openai_schemas(enabled_tools)
        for schema in schemas:
            function = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(function, dict):
                continue
            parameters = function.get("parameters")
            if not isinstance(parameters, dict):
                continue
            parameters["additionalProperties"] = False
        return schemas

    # ---- tool execution --------------------------------------------------

    async def _execute_tool_call(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        *,
        stream: StreamBus | None = None,
        retrieve_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from tutor.agentic.runtime.agentic import execute_tool_call

        stream = stream or StreamBus()
        return await execute_tool_call(
            registry=self.tool_lookup,
            tool_name=tool_name,
            tool_args=tool_args,
            stream=stream,
            source=self.event_source,
            stage=self.event_stage,
            retrieve_meta=retrieve_meta,
            empty_tool_result_message=self._t("notices.empty_tool_result"),
            start_retrieval_message=self._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            retrieve_label=self._t("labels.retrieve", default="Retrieve"),
            tool_error_message_factory=tool_error_message_factory(self._t),
        )

    async def _dispatch_tool_calls(
        self,
        *,
        tool_calls: list[dict[str, Any]],
        context: UnifiedContext,
        stream: StreamBus,
        iteration_index: int,
        stage: str = "exploring",
    ) -> DispatchOutcome:
        # Capabilities may bind records to text the turn has actually published.
        # Model messages also contain discarded/private prose and are not proof
        # of delivery. The callback reads the existing bus; it adds no ledger.
        context.extension("published_assistant_content")["snapshot"] = lambda: (
            stream.public_content_snapshot(source=self.event_source, stage=stage)
        )
        too_many = None
        if len(tool_calls) > MAX_PARALLEL_TOOL_CALLS:
            too_many = self._t(
                "notices.too_many_tool_calls",
                requested=len(tool_calls),
                limit=MAX_PARALLEL_TOOL_CALLS,
            )
        return await dispatch_tool_calls(
            tool_calls=tool_calls,
            context=context,
            stream=stream,
            source=self.event_source,
            stage=stage,
            iteration_index=iteration_index,
            registry=self.tool_lookup,
            kwarg_augmenter=self._augment_tool_kwargs,
            rebinding_tools=self._capability_rebinding_tools(context),
            retrieve_meta_factory=lambda meta, tn, ta: self._retrieve_trace_metadata(
                meta, context=context, tool_name=tn, tool_args=ta
            ),
            tool_call_label=self._t("labels.tool_call", default="Tool call"),
            retrieve_label=self._t("labels.retrieve", default="Retrieve"),
            empty_tool_result_message=self._t("notices.empty_tool_result"),
            start_retrieval_message=self._t(
                "notices.start_retrieval", default="Starting retrieval"
            ),
            too_many_tool_calls_message=too_many,
            tool_error_message_factory=tool_error_message_factory(self._t),
            trace_id_prefix=f"{self.event_source}-loop",
        )

    async def _notify_pause_hooks(
        self,
        context: UnifiedContext,
        hook_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        """Tell the active loop capabilities about an ``ask_user`` boundary.

        These hooks record side state (a mastery path commits the question's
        awaiting/answered transitions here) — they do not produce the reply.
        So one failing is a bookkeeping problem, not a reason to throw away a
        turn the learner is in the middle of: log it and keep the conversation
        alive, rather than surfacing a traceback where a question should be.
        """
        for capability in self._active_loop_capabilities(context):
            hook = getattr(capability, hook_name, None)
            if not callable(hook):
                continue
            try:
                await hook(*args, **kwargs)
            except Exception:
                logger.warning(
                    "Loop capability %s failed in %s",
                    getattr(capability, "name", type(capability).__name__),
                    hook_name,
                    exc_info=True,
                )

    async def _await_user_reply_and_resolve(
        self,
        *,
        context: UnifiedContext,
        stream: StreamBus,
        dispatch: DispatchOutcome,
    ) -> bool:
        ask_user = (dispatch.pause_payload or {}).get("ask_user") or {}
        await self._notify_pause_hooks(context, "on_user_pause", context, ask_user)
        waiter = context.runtime.wait_for_user_reply
        if not callable(waiter):
            await self._emit_terminator_final_response(
                stream,
                {
                    "tool_name": (dispatch.pause_payload or {}).get("tool_name", "ask_user"),
                    "content": _flatten_ask_user_summary(ask_user),
                    "metadata": {"ask_user": ask_user},
                },
            )
            return False

        raw_reply = await waiter()
        if raw_reply is None:
            return False
        reply_text, answers = _normalise_user_reply(raw_reply)
        await self._notify_pause_hooks(
            context,
            "on_user_resume",
            context,
            ask_user,
            reply_text=reply_text,
            answers=answers,
        )
        # The reply happened, so it belongs in the transcript whether or not the
        # loop goes on — emit the trace before deciding to stop.
        meta: dict[str, Any] = {
            "trace_kind": "user_reply",
            "ask_user_resolved": True,
            "ask_user_tool_call_id": dispatch.pause_tool_call_id,
            "reply_preview": (reply_text or "")[:200],
        }
        if answers:
            meta["answers"] = list(answers)
        await stream.progress(
            "",
            source=self.event_source,
            stage=self.event_stage,
            metadata=meta,
        )

        # Neutral stop signal for loop plugins (e.g. a crisis redirect): the
        # outer capability owns the final message, so skip further LLM rounds.
        # Everything below only exists to feed the answer back to the model.
        if context.interaction.end_loop or context.metadata.get(END_LOOP):
            return False

        body_text = _format_user_reply_body(
            reply_text,
            answers,
            ask_user,
            prompts=self._prompts,
        )
        continue_directive = self._t(
            "notices.ask_user_resolved_directive",
            default=(
                "[ask_user resolved. Continue the user's original request using these answers. "
                "Do not stop with an acknowledgement.]"
            ),
        )
        directive = f"{body_text}\n\n{continue_directive}"
        for tm in dispatch.tool_messages:
            if tm.get("tool_call_id") == dispatch.pause_tool_call_id:
                tm["content"] = directive
                break
        return True

    def _augment_tool_kwargs(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        kwargs = dict(args)
        if tool_name == "read_memory":
            # Server-side: the learner's memory reader from the turn runtime.
            kwargs[MEMORY_READER_KWARG] = context.extension("memory").get("read")
        elif tool_name == "load_tools":
            kwargs["_tool_loader"] = self._deferred_loader
        for cap in self._active_loop_capabilities(context):
            kwargs = cap.augment_kwargs(tool_name, kwargs, context)
        return kwargs

    def _retrieve_trace_metadata(
        self,
        tool_meta: dict[str, Any],
        *,
        context: UnifiedContext,
        tool_name: str,
        tool_args: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Per-tool trace labels (upstream customises cut tools only; none here)."""
        _ = tool_meta, context, tool_name, tool_args
        return None

    # ---- emissions / context guard --------------------------------------

    async def _emit_final_text(
        self,
        stream: StreamBus,
        text: str,
        final_meta: dict[str, Any],
    ) -> None:
        if not text:
            return
        await stream.content(
            text,
            source=self.event_source,
            stage=self.event_stage,
            metadata=merge_trace_metadata(final_meta, {"trace_kind": "llm_output"}),
        )

    async def _emit_protocol_fallback_final_response(
        self,
        stream: StreamBus,
        content: str,
    ) -> None:
        final_meta = build_trace_metadata(
            call_id=new_call_id(f"{self.event_source}-final-response"),
            phase=self.event_stage,
            label=self._t("labels.final_response", default="Final response"),
            call_kind="llm_final_response",
            trace_id=f"{self.event_source}-final-response",
            trace_role="response",
            trace_group="stage",
            fallback=True,
        )
        await self._emit_final_text(stream, content, final_meta)

    async def _emit_terminator_final_response(
        self,
        stream: StreamBus,
        payload: dict[str, Any] | None,
    ) -> None:
        if not payload:
            return
        content = str(payload.get("content") or "").strip()
        if not content:
            return
        final_meta = build_trace_metadata(
            call_id=new_call_id(f"{self.event_source}-final-response"),
            phase=self.event_stage,
            label=self._t("labels.final_response", default="Final response"),
            call_kind="llm_final_response",
            trace_id=f"{self.event_source}-final-response",
            trace_role="response",
            trace_group="stage",
            terminator_tool=str(payload.get("tool_name") or ""),
        )
        merged: dict[str, Any] = {"trace_kind": "llm_output"}
        tool_metadata = payload.get("metadata") or {}
        if isinstance(tool_metadata, dict) and tool_metadata:
            merged["tool_metadata"] = dict(tool_metadata)
        await stream.content(
            content,
            source=self.event_source,
            stage=self.event_stage,
            metadata=merge_trace_metadata(final_meta, merged),
        )

    async def _guard_context_window(
        self,
        messages: list[dict[str, Any]],
        stream: StreamBus,
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> None:
        try:
            window = resolve_effective_context_window(
                context_window=getattr(self.llm_config, "context_window", None),
                model=str(self.model or ""),
                max_tokens=getattr(self.llm_config, "max_tokens", None),
            )
        except Exception:
            return
        if not window or window <= 0:
            return
        budget = int(window * CONTEXT_WINDOW_GUARD_RATIO)
        # Each message is counted once; the running total moves as tool results are snipped.
        counts = [self._request_message_tokens(msg) for msg in messages]
        total = sum(counts) + self._tool_schema_tokens(tool_schemas)
        if total <= budget:
            return
        marker = self._tool_result_snip_marker()
        snipped = False
        for index, msg in enumerate(messages):
            if msg.get("role") != "tool" or msg.get("content") == marker:
                continue
            msg["content"] = marker
            snipped = True
            after = self._request_message_tokens(msg)
            total += after - counts[index]
            counts[index] = after
            if total <= budget:
                break
        if total > budget:
            logger.warning(
                "Context-window guard: request is about %d tokens against a %d-token budget "
                "(window %d) and no tool results are left to trim; sending it as-is",
                total,
                budget,
                window,
            )
        if snipped:
            await stream.progress(
                self._t("notices.context_window_guard"),
                source=self.event_source,
                stage=self.event_stage,
                metadata={"trace_kind": "warning"},
            )

    def measure_context_budget(self, request: LLMRequestSnapshot) -> dict[str, Any] | None:
        """Break the turn's last real request down for the composer's chip.

        Measured after the fact from what was actually sent — never a dry run.
        Returns ``None`` when the measurement fails, so the turn is unaffected.
        """
        loader = getattr(self, "_deferred_loader", None)
        loaded = loader.loaded_names if loader is not None else set()
        return build_context_budget(
            blocks=self._last_prompt_blocks,
            request=request,
            model=str(self.model or ""),
            context_window=getattr(self.llm_config, "context_window", None),
            max_tokens=getattr(self.llm_config, "max_tokens", None),
            loaded_deferred_names=loaded,
            deferred_tool_count=self._unloaded_deferred_tool_count(loaded),
        )

    def _unloaded_deferred_tool_count(self, loaded: set[str]) -> int:
        """Extended tools whose full schemas never entered the window.

        They cost only their manifest line (the ``extended_tools`` block), so
        they are reported as a scalar rather than as a segment.
        """
        try:
            pool = getattr(self, "_deferred_pool", None) or []
            return sum(1 for tool in pool if tool.get_definition().name not in loaded)
        except Exception:
            logger.debug("deferred-tool count probe failed", exc_info=True)
            return 0

    @staticmethod
    def _request_message_tokens(message: dict[str, Any]) -> int:
        """Tokens one message costs in the request, counted as history planning counts it."""
        from tutor.agentic.services.session.context_builder import _count_model_context_tokens

        # ``_call_llm`` strips this bookkeeping key before the provider sees the message.
        sent = {key: value for key, value in message.items() if key != "_context_snapshot"}
        return _count_model_context_tokens(sent)

    @staticmethod
    def _tool_schema_tokens(tool_schemas: list[dict[str, Any]] | None) -> int:
        """Tokens the ``tools`` payload costs when the request carries it."""
        if not tool_schemas:
            return 0
        from tutor.agentic.services.session.context_builder import _count_model_context_tokens

        return _count_model_context_tokens(tool_schemas)

    @staticmethod
    def _estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
        return sum(AgenticLoopPipeline._request_message_tokens(msg) for msg in messages)

    # ---- LLM client ------------------------------------------------------

    def _build_openai_client(self):
        return build_openai_client(self._client_config)

    def _completion_kwargs(self, max_tokens: int) -> dict[str, Any]:
        return build_completion_kwargs(
            temperature=self._chat_temperature,
            model=self.model,
            max_tokens=max_tokens,
            binding=self.binding,
            reasoning_effort=self.reasoning_effort,
        )

    def _can_use_native_tool_calling(self) -> bool:
        return can_use_native_tool_calling(binding=self.binding, model=self.model)

    # ---- small helpers ---------------------------------------------------

    def _t(self, key: str, default: str = "", **kwargs: Any) -> str:
        value: Any = self._prompts
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                value = default
                break
            value = value[part]
        if not isinstance(value, str):
            value = default
        if kwargs:
            try:
                return value.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return value
        return value


__all__ = [
    "AgenticLoopPipeline",
    "LOOP_OPTIONAL_TOOLS",
    "_DispatchOutcome",
    "_read_int",
]
