# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/chat/__init__.py, DeepTutor 1.6.15. Copied unchanged apart from this header and the docstring.
"""Chat's binding of the agent loop.

The loop engine and its host live in :mod:`tutor.agentic.agents.loop`; this
package holds what makes a turn a *chat* turn — the capability that starts it
(its prompt pack is ``tutor/agentic/prompts/zh/agentic_chat.v1.yaml``).
"""

from .agentic_pipeline import AgenticChatPipeline

__all__ = ["AgenticChatPipeline"]
