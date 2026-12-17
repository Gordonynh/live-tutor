# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/capabilities/mastery/pipeline.py, DeepTutor 1.6.15. Source-lesson packets, the knowledge-base
# seed, deferred outline tools (no deferred tools here) and source access around the run removed. V13-FIX2: the
# ``share_history`` switch (off in the turn runtime: history is sent as stored, for a byte-stable cache prefix).
"""The mastery tutoring loop.

Mastery used to be a chat turn wearing a hat: the chat pipeline ran, and a
loop extension added nine tools and one system block on top of chat's own
playbook. That block then had to spend most of its length *arguing* with the
prompt above it — "this differs from ordinary chat, where ask_user is just a
tool", "posing a question ends the turn", "never write the choices as plain
text" — because the model had already been told, in the block before, how an
ordinary exploring turn behaves.

This class is the same loop engine with the tutor's own protocol stated first
instead. :class:`MasteryPromptAssembler` replaces the foundation of the system
prompt — identity, standing policy, what a round means — so "posing a question
ends the turn" arrives as this loop's native turn semantics rather than as an
exception to somebody else's.

What is deliberately *not* changed is the tool surface. A mastery turn mounts
exactly what a chat turn would (the learner's own composer toggles, the same
auto-mount rules) plus the mastery tools, so moving into a course never
silently takes a tool away. Narrowing that surface is a one-line override here
if it ever proves worth doing — which is the point of having this class at all.
"""

from __future__ import annotations

from typing import Any

from tutor.agentic.agents.loop.pipeline import AgenticLoopPipeline
from tutor.agentic.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock
from tutor.agentic.capabilities.mastery.history import STATE_REFERENCE_NOTICE, share_mastery_history
from tutor.agentic.capabilities.mastery.loop import NATIVE_LOOP_FLAG
from tutor.agentic.capabilities.mastery.memory import MEMORY_NOTICE
from tutor.agentic.capabilities.mastery.mode import normalize_mode
from tutor.agentic.core.context import UnifiedContext


class MasteryPromptAssembler(LoopPromptAssembler):
    """Open the system prompt with the tutor's protocol, not chat's.

    The one block that varies is what *this* conversation is for. It sits
    directly after the tutor's identity and before the loop protocol, because
    a sitting's purpose is the frame everything below it is read through —
    "design the outline" and "clear what is due" produce very different right
    answers from the same playbook.
    """

    def blocks(self, **kwargs):
        if getattr(self, "native_tool_schemas", False):
            kwargs["include_tool_manifest"] = False
        return super().blocks(**kwargs)

    def foundation_blocks(self, context: UnifiedContext) -> list[PromptBlock]:
        kind = normalize_mode(context.metadata.get("mastery_session_mode"))
        return [
            PromptBlock("mastery_tutor", self._t("general")),
            PromptBlock("mastery_session_mode", self._t(f"session.{kind}")),
            PromptBlock("runtime_context", self._runtime_context_block()),
            PromptBlock("runtime_policy", self._t("runtime_policy")),
            PromptBlock("mastery_loop", self._t("loop.system")),
            PromptBlock("mastery_playbook", self._t("playbook")),
        ]


class MasteryLoopPipeline(AgenticLoopPipeline):
    """Run a mastery tutoring turn as one agent loop.

    Same engine, same tool surface, different protocol — see the module
    docstring.
    """

    prompt_module = "mastery"
    prompt_agent = "mastery_loop"
    # Labels and notices are engine copy, shared with every loop; the mastery
    # pack states only the tutor's own blocks.
    prompt_base_module = "chat"
    prompt_base_agent = "agentic_chat"
    prompt_assembler_class = MasteryPromptAssembler
    #: live-tutor (V13-FIX2): upstream replaces repeated state in older tool results by references to the newest
    #: copy, per request. The newest copy moves every turn (and inside a turn), so the history bytes change and the
    #: prompt cache misses. The turn runtime turns this off; the cache makes the repeats cost 0.1x instead.
    share_history: bool = True

    async def _capability_pre_loop_briefings(self, context, stream):
        briefing = await super()._capability_pre_loop_briefings(context, stream)
        snapshot = context.extension("mastery").get("status_snapshot")
        return briefing.replace(snapshot, "", 1).strip() if snapshot else briefing

    def _build_system_prompt(self, enabled_tools, context, *, include_tool_manifest=True):
        self._prompt_assembler.native_tool_schemas = (
            bool(enabled_tools) and self._can_use_native_tool_calling()
        )
        prompt = super()._build_system_prompt(
            enabled_tools,
            context,
            include_tool_manifest=include_tool_manifest,
        )
        snapshot = context.extension("mastery").get("status_snapshot")
        if snapshot:
            self._runtime_snapshots["mastery_status_snapshot"] = snapshot
        return prompt + (STATE_REFERENCE_NOTICE if self.share_history else "") + MEMORY_NOTICE

    def project_model_request(self, messages):
        from copy import deepcopy

        projected = deepcopy(messages)
        if self.share_history:
            share_mastery_history(projected, len(projected))
        return projected

    def _build_loop_messages(self, **kwargs):
        messages = super()._build_loop_messages(**kwargs)
        if self.share_history:
            share_mastery_history(messages, self._model_turn_start)
        return messages

    async def run(self, context: UnifiedContext, stream: Any) -> dict[str, Any]:
        # Tells MasteryLoopCapability that the playbook is already the
        # foundation of this prompt, so it does not contribute a second copy.
        context.metadata[NATIVE_LOOP_FLAG] = True
        return await super().run(context, stream)


__all__ = ["MasteryLoopPipeline", "MasteryPromptAssembler"]
