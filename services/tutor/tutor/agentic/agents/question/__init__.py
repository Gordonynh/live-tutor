# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/__init__.py, DeepTutor 1.6.15. The legacy AgentCoordinator export removed (its
# module was cut with the WebSocket routes); import prefix changed.
"""Question generation package.

The main entry point is :class:`~tutor.agentic.agents.question.pipeline.QuestionPipeline`.
Lightweight names (``FollowupAgent``, ``QuizTemplate``, ``QuizPair``, etc.)
are resolved lazily so callers that only need one symbol don't eagerly
import the full pipeline + its LLM dependencies.
"""

from importlib import import_module
from typing import Any

__all__ = [
    "DeepQuestionCapability",
    "FollowupAgent",
    "QuestionPipeline",
    "QuizTemplate",
    "QuizPair",
    "QuizPlan",
    "QuizHistoryEntry",
]


def __getattr__(name: str) -> Any:
    if name == "DeepQuestionCapability":
        module = import_module("tutor.agentic.agents.question.capability")
        return getattr(module, name)
    if name == "FollowupAgent":
        module = import_module("tutor.agentic.agents.question.agents.followup_agent")
        return getattr(module, name)
    if name in {"QuestionPipeline", "QuizTemplate", "QuizPair", "QuizPlan", "QuizHistoryEntry"}:
        module = import_module("tutor.agentic.agents.question.pipeline")
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
