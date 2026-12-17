# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/chat/capability.py, DeepTutor 1.6.15. Request-schema registration removed (no upstream request
# contracts here).
"""Agentic chat capability."""

from __future__ import annotations

from tutor.agentic.agents.chat.agentic_pipeline import CHAT_OPTIONAL_TOOLS, AgenticChatPipeline
from tutor.agentic.core.capability_protocol import CapabilityManifest, TurnCapability
from tutor.agentic.core.context import UnifiedContext
from tutor.agentic.runtime.stream_bus import StreamBus


class ChatCapability(TurnCapability):
    manifest = CapabilityManifest(
        name="chat",
        description=(
            "Agentic chat: an exploring agent loop with tools, followed by "
            "a respond stage that streams the answer."
        ),
        stages=["exploring", "responding"],
        tools_used=CHAT_OPTIONAL_TOOLS,
        cli_aliases=["chat"],
    )

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        pipeline = AgenticChatPipeline(language=context.language)
        await pipeline.run(context, stream)
