# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/assessment.py, deeptutor/core/assessment.py, DeepTutor 1.6.15. The assessment values of
# core/assessment.py inlined; record_assessment hands the record to the assessment sink (learning/seams.py, WP13-6:
# our learner evidence) instead of upstream's question notebook; cross-surface linked retention and its
# reconciliation removed (v1.3: lesson checks do not move path gates, docs/V13-ARCH.md §5.3).
"""Assessment records of guided learning.

Every graded Mastery Path attempt is normalised into an :class:`AssessmentRecord` and handed to the installed
assessment sink (:func:`tutor.agentic.learning.seams.set_assessment_sink`), which writes live-tutor's learner
evidence (docs/V13-ARCH.md §4.3). Identity is ``(origin_type, origin_ref, turn_id, question_id)``; conversation
records use their session id as ``origin_ref``. Without a sink nothing is recorded outside the path and the outcome
says so (``no_sink``).
"""

from __future__ import annotations

from hashlib import sha1
import logging
import time
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AssessmentSource = Literal[
    "deep_question", "mastery_path", "immersive_reading", "book", "partner_chat", "import"
]
QuestionOriginType = Literal["conversation", "external_import", "document_analysis"]
AssessmentType = Literal["quiz", "focus_check", "qualitative", "review"]
AssessmentResult = Literal["correct", "incorrect", "partial", "ungraded", "voided"]

ASSESSMENT_SOURCES = frozenset(get_args(AssessmentSource))
QUESTION_ORIGIN_TYPES = frozenset(get_args(QuestionOriginType))
ASSESSMENT_TYPES = frozenset(get_args(AssessmentType))
ASSESSMENT_RESULTS = frozenset(get_args(AssessmentResult))

logger = logging.getLogger(__name__)


class RecordAssessmentError(RuntimeError):
    """Raised when a review record cannot be persisted consistently."""


class AssessmentOutcome(BaseModel):
    model_config = ConfigDict(extra="ignore")

    entry_id: int | None = None
    upserted: bool = False
    attempt_id: str = ""
    attempt_recorded: bool = False
    diagnostics: list[str] = Field(default_factory=list)


def result_to_is_correct(result: str) -> bool:
    """Bool compatibility: only a fully correct result is true."""
    return str(result or "").strip() == "correct"


def is_correct_to_result(is_correct: bool | None) -> AssessmentResult:
    """Map the legacy bool onto a graded result; unknown stays ungraded."""
    if is_correct is True:
        return "correct"
    if is_correct is False:
        return "incorrect"
    return "ungraded"


def build_grade_result(
    *,
    result: str = "",
    is_correct: bool | None = None,
) -> AssessmentResult:
    """Canonical result string; an explicit result wins over the bool."""
    value = str(result or "").strip()
    if value in ASSESSMENT_RESULTS:
        return value  # type: ignore[return-value]
    return is_correct_to_result(is_correct)


class AssessmentRecord(BaseModel):
    """Normalized payload for one review upsert."""

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    origin_type: QuestionOriginType = "conversation"
    origin_ref: str = ""
    turn_id: str = ""
    question_id: str
    source: AssessmentSource = "deep_question"
    assessment_type: AssessmentType = "quiz"
    result: str = ""
    is_correct: bool | None = None
    question: str = ""
    question_type: str = ""
    options: dict[str, str] = Field(default_factory=dict)
    user_answer: str = ""
    correct_answer: str = ""
    explanation: str = ""
    difficulty: str = ""
    material_id: str = ""
    material_title: str = ""
    section_id: str = ""
    section_title: str = ""
    mastery_path_id: str = ""
    knowledge_point_id: str = ""
    attempt_count: int = 1
    hints_used: int = 0
    confidence: float | None = None
    response_time: float | None = None
    quality: float | None = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    bookmarked: bool = False
    visual_context: dict[str, Any] = Field(default_factory=dict)
    resolved: bool | None = None
    attempt_id: str = ""
    #: live-tutor (§6.3): rule | kernel | model. Only rule- and kernel-graded attempts count in the learner record.
    grader: str = ""

    @field_validator("source", mode="before")
    @classmethod
    def _normalize_source(cls, value: object) -> str:
        raw = str(value or "").strip()
        return raw if raw in ASSESSMENT_SOURCES else "deep_question"

    @field_validator("origin_type", mode="before")
    @classmethod
    def _normalize_origin_type(cls, value: object) -> str:
        raw = str(value or "").strip()
        return raw if raw in QUESTION_ORIGIN_TYPES else "conversation"

    @field_validator("assessment_type", mode="before")
    @classmethod
    def _normalize_type(cls, value: object) -> str:
        raw = str(value or "").strip()
        return raw if raw in ASSESSMENT_TYPES else "quiz"

    @field_validator("result", mode="before")
    @classmethod
    def _normalize_result_field(cls, value: object) -> str:
        raw = str(value or "").strip()
        return raw if raw in ASSESSMENT_RESULTS else ""

    @field_validator(
        "session_id",
        "origin_ref",
        "turn_id",
        "question_id",
        "question",
        "question_type",
        "user_answer",
        "correct_answer",
        "explanation",
        "difficulty",
        "material_id",
        "material_title",
        "section_id",
        "section_title",
        "mastery_path_id",
        "knowledge_point_id",
        "attempt_id",
        mode="before",
    )
    @classmethod
    def _strip_text(cls, value: object) -> str:
        return str(value or "").strip()

    @field_validator("options", mode="before")
    @classmethod
    def _options(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {str(key): str(body) for key, body in value.items()}

    @field_validator("attempt_count", mode="before")
    @classmethod
    def _attempt_count(cls, value: object) -> int:
        try:
            return max(1, int(value))  # type: ignore[arg-type,call-overload]
        except (TypeError, ValueError):
            return 1

    @field_validator("hints_used", mode="before")
    @classmethod
    def _hints_used(cls, value: object) -> int:
        try:
            return max(0, int(value))  # type: ignore[arg-type,call-overload]
        except (TypeError, ValueError):
            return 0

    @model_validator(mode="after")
    def _require_identity(self) -> "AssessmentRecord":
        if self.origin_type == "conversation":
            if not self.session_id:
                raise ValueError("conversation assessments require session_id")
            if self.origin_ref and self.origin_ref != self.session_id:
                raise ValueError("conversation origin_ref must match session_id")
            self.origin_ref = self.session_id
        elif not self.origin_ref:
            raise ValueError(f"{self.origin_type} assessments require origin_ref")
        if not self.question_id:
            raise ValueError("question_id is required")
        if not self.question:
            raise ValueError("question is required")
        return self

    @property
    def assessment_id(self) -> str:
        """Audit id derived from the notebook unique key — not a second identity."""
        owner = (
            self.session_id
            if self.origin_type == "conversation"
            else f"{self.origin_type}:{self.origin_ref}"
        )
        raw = f"{owner}|{self.turn_id}|{self.question_id}"
        return sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()

    @property
    def attempt_identity(self) -> str:
        """Idempotency key for one immutable submission.

        Callers with their own durable attempt identity should pass it. The
        fallback deliberately excludes wall-clock time so transport retries
        of the same answer converge; callers that allow the exact same answer
        more than once distinguish it with ``attempt_count`` or ``attempt_id``.
        """
        if self.attempt_id:
            return self.attempt_id
        owner = (
            self.session_id
            if self.origin_type == "conversation"
            else f"{self.origin_type}:{self.origin_ref}"
        )
        raw = "|".join(
            (
                owner,
                self.turn_id,
                self.question_id,
                self.source,
                self.assessment_type,
                str(self.attempt_count),
                self.user_answer,
                self.result,
                str(self.is_correct),
            )
        )
        return sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def _resolve_result(record: AssessmentRecord, diagnostics: list[str]) -> AssessmentResult:
    result = build_grade_result(result=record.result, is_correct=record.is_correct)
    if record.result and record.is_correct is not None:
        if record.result in {"partial", "ungraded"}:
            if record.is_correct:
                logger.warning(
                    "is_correct=%s conflicts with result=%s; using result",
                    record.is_correct,
                    record.result,
                )
                diagnostics.append("is_correct_result_conflict")
        elif result_to_is_correct(record.result) != record.is_correct:
            logger.warning(
                "is_correct=%s conflicts with result=%s; using result",
                record.is_correct,
                record.result,
            )
            diagnostics.append("is_correct_result_conflict")
    return result


def _apply_linkage(record: AssessmentRecord, diagnostics: list[str]) -> tuple[str, str]:
    if record.mastery_path_id and record.knowledge_point_id:
        return record.mastery_path_id, record.knowledge_point_id
    if record.mastery_path_id or record.knowledge_point_id:
        logger.warning(
            "Dropping incomplete mastery linkage on assessment source=%s "
            "mastery_path_id=%s knowledge_point_id=%s",
            record.source,
            record.mastery_path_id,
            record.knowledge_point_id,
        )
        diagnostics.append("dropped_incomplete_mastery_linkage")
    return "", ""


def to_notebook_item(record: AssessmentRecord, diagnostics: list[str]) -> dict[str, Any]:
    """Build the dict ``upsert_notebook_entries`` expects."""
    result = _resolve_result(record, diagnostics)
    mastery_path_id, knowledge_point_id = _apply_linkage(record, diagnostics)
    is_correct = result_to_is_correct(result)
    item: dict[str, Any] = {
        "origin_type": record.origin_type,
        "origin_ref": record.origin_ref,
        "turn_id": record.turn_id,
        "question_id": record.question_id,
        "question": record.question,
        "question_type": record.question_type,
        "options": record.options,
        "correct_answer": record.correct_answer,
        "explanation": record.explanation,
        "difficulty": record.difficulty,
        "user_answer": record.user_answer,
        "is_correct": is_correct,
        "source": record.source,
        "material_id": record.material_id,
        "material_title": record.material_title,
        "section_id": record.section_id,
        "section_title": record.section_title,
        "assessment_type": record.assessment_type,
        "result": result,
        "mastery_path_id": mastery_path_id,
        "knowledge_point_id": knowledge_point_id,
        "attempt_count": record.attempt_count,
        "hints_used": record.hints_used,
        "confidence": record.confidence,
        "response_time": record.response_time,
        "quality": record.quality,
    }
    return item


async def record_assessment(record: AssessmentRecord) -> AssessmentOutcome:
    """Hand one graded attempt to the assessment sink (our learner evidence)."""
    from tutor.agentic.learning.seams import get_assessment_sink

    diagnostics: list[str] = []
    item = to_notebook_item(record, diagnostics)
    attempt_id = record.attempt_identity
    sink = get_assessment_sink()
    if sink is None:
        diagnostics.append("no_sink")
        return AssessmentOutcome(attempt_id=attempt_id, diagnostics=diagnostics)
    try:
        outcome = await sink(record, item)
    except Exception as exc:
        logger.warning("assessment sink failed for one attempt", exc_info=True)
        raise RecordAssessmentError("Failed to record an assessment") from exc
    if isinstance(outcome, AssessmentOutcome):
        outcome.attempt_id = outcome.attempt_id or attempt_id
        outcome.diagnostics = [*diagnostics, *outcome.diagnostics]
        return outcome
    return AssessmentOutcome(attempt_id=attempt_id, attempt_recorded=True, diagnostics=diagnostics)


__all__ = [
    "ASSESSMENT_RESULTS",
    "ASSESSMENT_SOURCES",
    "ASSESSMENT_TYPES",
    "AssessmentOutcome",
    "AssessmentRecord",
    "AssessmentResult",
    "AssessmentSource",
    "AssessmentType",
    "QuestionOriginType",
    "RecordAssessmentError",
    "build_grade_result",
    "is_correct_to_result",
    "record_assessment",
    "result_to_is_correct",
    "to_notebook_item",
]
