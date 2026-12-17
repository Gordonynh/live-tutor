# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/__init__.py, DeepTutor 1.6.15. Reading-record models removed (no reading); otherwise
# copied unchanged apart from the import prefix.
"""Mastery Path — structured mastery-based learning engine.

Modules:
    models      — Pydantic data models
    storage     — transactional SQLite persistence and legacy JSON migration
    scheduler   — Spaced repetition
    mastery     — Mastery scoring policy (swappable)
    grading     — Deterministic answer grading
    service     — Business logic
    prompts     — LLM prompt templates
"""

from tutor.agentic.learning.models import (
    DiagnosticResult,
    ErrorRecord,
    ErrorType,
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearningEvidence,
    LearningModule,
    LearningProgress,
    LearningStage,
    MasteryEvent,
    MasteryInteraction,
    MasteryPathLease,
    PendingQuestion,
    QuizAttempt,
    RepetitionState,
    RetryAttempt,
    ReviewTask,
)

__all__ = [
    "DiagnosticResult",
    "ErrorRecord",
    "ErrorType",
    "InteractionStatus",
    "KnowledgePoint",
    "KnowledgeType",
    "LearningEvidence",
    "LearningModule",
    "LearningProgress",
    "LearningStage",
    "MasteryEvent",
    "MasteryInteraction",
    "MasteryPathLease",
    "PendingQuestion",
    "QuizAttempt",
    "RepetitionState",
    "RetryAttempt",
    "ReviewTask",
]
