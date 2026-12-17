# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_assessment.py, DeepTutor 1.6.15. Notebook-persistence and linked-retention
# tests replaced by tests of the assessment-sink hand-off.
"""Tests for the assessment adapter guided learning uses to hand graded attempts on.

Adapted: upstream persisted every attempt into its question notebook (SQLite) and reconciled linked retention across
surfaces. live-tutor hands each attempt to the assessment sink (``learning.seams``; WP13-6 wires learner evidence),
so the normalization, identity and linkage tests are kept and the notebook-persistence ones are replaced by tests of
the sink hand-off.
"""

from __future__ import annotations

import asyncio

import pytest

from tutor.agentic.learning import seams
from tutor.agentic.learning.assessment import (
    AssessmentOutcome,
    AssessmentRecord,
    RecordAssessmentError,
    is_correct_to_result,
    record_assessment,
    result_to_is_correct,
    to_notebook_item,
)


def _mastery_record(**overrides) -> AssessmentRecord:
    values: dict = {
        "session_id": "session-1",
        "turn_id": "turn-1",
        "question_id": "q-1",
        "question": "What is 2+2?",
        "result": "incorrect",
        "is_correct": False,
        "source": "mastery_path",
        "assessment_type": "quiz",
        "mastery_path_id": "path-1",
        "knowledge_point_id": "kp-1",
        "quality": 0.0,
    }
    values.update(overrides)
    return AssessmentRecord(**values)


def test_assessment_id_is_derived_identity() -> None:
    record = _mastery_record()
    same = _mastery_record()
    assert record.assessment_id == same.assessment_id
    assert len(record.assessment_id) == 40  # sha1 hex


def test_unknown_source_falls_back_to_deep_question() -> None:
    record = AssessmentRecord(
        session_id="s",
        question_id="q",
        question="...",
        source="made_up_surface",
    )
    assert record.source == "deep_question"


def test_result_wins_over_conflicting_bool() -> None:
    record = _mastery_record(result="partial", is_correct=True)
    diagnostics: list[str] = []
    item = to_notebook_item(record, diagnostics)
    assert item["result"] == "partial"
    assert item["is_correct"] is False  # partial is never a boolean "correct"
    assert "is_correct_result_conflict" in diagnostics


def test_ungraded_is_not_treated_as_wrong() -> None:
    record = _mastery_record(result="ungraded", is_correct=False)
    assert result_to_is_correct("ungraded") is False
    assert is_correct_to_result(False) == "incorrect"
    item = to_notebook_item(record, [])
    assert item["result"] == "ungraded"
    assert item["is_correct"] is False


def test_non_mastery_complete_linkage_is_preserved() -> None:
    record = AssessmentRecord(
        session_id="s",
        turn_id="t",
        question_id="q",
        question="...",
        source="book",
        mastery_path_id="path-1",
        knowledge_point_id="kp-1",
    )
    diagnostics: list[str] = []
    item = to_notebook_item(record, diagnostics)
    assert item["mastery_path_id"] == "path-1"
    assert item["knowledge_point_id"] == "kp-1"
    assert diagnostics == []


def test_incomplete_linkage_is_dropped() -> None:
    record = AssessmentRecord(
        session_id="s",
        question_id="q",
        question="...",
        source="book",
        mastery_path_id="path-1",
    )
    diagnostics: list[str] = []
    item = to_notebook_item(record, diagnostics)
    assert item["mastery_path_id"] == ""
    assert item["knowledge_point_id"] == ""
    assert "dropped_incomplete_mastery_linkage" in diagnostics


def test_mastery_defaults_attempt_and_hints() -> None:
    record = _mastery_record(attempt_count=0, hints_used=-3)
    item = to_notebook_item(record, [])
    assert item["attempt_count"] == 1
    assert item["hints_used"] == 0


def test_missing_identity_is_rejected() -> None:
    with pytest.raises(ValueError):
        AssessmentRecord(session_id="", question_id="q", question="...")
    with pytest.raises(ValueError):
        AssessmentRecord(session_id="s", question_id="", question="...")


def test_missing_question_is_rejected() -> None:
    with pytest.raises(ValueError):
        AssessmentRecord(session_id="s", question_id="q", question="  ")


def test_record_hands_the_normalized_attempt_to_the_sink() -> None:
    received = []

    async def sink(record, item):
        received.append((record, item))

    seams.set_assessment_sink(sink)
    outcome = asyncio.run(record_assessment(_mastery_record(grader="rule")))
    assert isinstance(outcome, AssessmentOutcome)
    assert outcome.attempt_recorded is True and outcome.attempt_id
    assert outcome.diagnostics == []
    (record, item), = received
    assert record.grader == "rule"
    assert item["source"] == "mastery_path"
    assert item["assessment_type"] == "quiz"
    assert item["result"] == "incorrect"
    assert item["mastery_path_id"] == "path-1"
    assert item["knowledge_point_id"] == "kp-1"
    assert item["is_correct"] is False


def test_without_a_sink_the_attempt_is_not_recorded_and_says_so() -> None:
    outcome = asyncio.run(record_assessment(_mastery_record()))
    assert outcome.attempt_recorded is False
    assert outcome.diagnostics == ["no_sink"]


def test_a_failing_sink_raises_record_error() -> None:
    async def sink(_record, _item):
        raise RuntimeError("store down")

    seams.set_assessment_sink(sink)
    with pytest.raises(RecordAssessmentError):
        asyncio.run(record_assessment(_mastery_record()))
