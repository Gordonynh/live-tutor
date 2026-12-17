# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/chat/agentic_pipeline.py, DeepTutor 1.6.15. Knowledge-base seed constants removed.
"""Chat's binding of the agent loop.

Chat is the loop the base host describes, so this is only a name: the
exploring-loop protocol, the tool surface and the prompt pack
(``tutor/agentic/prompts/zh/agentic_chat.v1.yaml``) are all the defaults declared on
:class:`~tutor.agentic.agents.loop.pipeline.AgenticLoopPipeline`.

A mode whose protocol differs from chat's
subclasses the host instead — see
:class:`tutor.agentic.capabilities.mastery.pipeline.MasteryLoopPipeline`.

Module-level symbols are re-exported here because they are patched by name in
tests and read by :mod:`tutor.agentic.agents.chat.capability`.
"""

from __future__ import annotations

from tutor.agentic.agents.loop.pipeline import (
    LOOP_EXCLUDED_TOOLS,
    LOOP_OPTIONAL_TOOLS,
    AgenticLoopPipeline,
    _DispatchOutcome,
    _read_int,
)

#: Chat's optional-tool whitelist. Every loop shares it: a mode never silently
#: removes a tool the user turned on for themselves.
CHAT_OPTIONAL_TOOLS = LOOP_OPTIONAL_TOOLS
CHAT_EXCLUDED_TOOLS = LOOP_EXCLUDED_TOOLS


class AgenticChatPipeline(AgenticLoopPipeline):
    """Run a chat turn as one exploring agent loop."""


__all__ = [
    "CHAT_EXCLUDED_TOOLS",
    "CHAT_OPTIONAL_TOOLS",
    "AgenticChatPipeline",
    "_DispatchOutcome",
    "_read_int",
]
