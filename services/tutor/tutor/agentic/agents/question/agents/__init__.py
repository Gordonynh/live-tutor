# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/agents/__init__.py, DeepTutor 1.6.15. Copied unchanged apart from the import prefix.
"""Question generation sub-agents.

Currently only the standalone single-call ``FollowupAgent`` lives here —
the per-question / per-batch work is done by the single
:mod:`tutor.agentic.agents.question.pipeline` module.
"""

from importlib import import_module
from typing import Any

__all__ = ["FollowupAgent"]


def __getattr__(name: str) -> Any:
    if name == "FollowupAgent":
        module = import_module("tutor.agentic.agents.question.agents.followup_agent")
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
