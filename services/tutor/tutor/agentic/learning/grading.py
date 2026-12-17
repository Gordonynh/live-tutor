# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/grading.py, DeepTutor 1.6.15. Copied; the value-answer judge hook added (the seam where
# WP13-6 installs live/judge.py, docs/V13-ARCH.md §6.3).
"""Deterministic answer grading + coarse error classification for Mastery Path."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from tutor.agentic.learning.models import ErrorType


def grade_answer(user_answer: str, expected_answer: str, question_type: str = "short") -> bool:
    """Grade user answer against expected answer.

    Args:
        user_answer: The user's submitted answer.
        expected_answer: The stored expected answer.
        question_type: One of "choice", "short", "open".

    Returns:
        True if answer is correct.
    """
    user = user_answer.strip().lower()
    expected = expected_answer.strip().lower()

    if not expected:
        return False

    if question_type == "choice":
        user_norm = user.replace(" ", "")
        expected_norm = expected.replace(" ", "")
        return user_norm == expected_norm

    if question_type == "short":
        if user == expected:
            return True
        if len(expected) <= 30:
            return SequenceMatcher(None, user, expected).ratio() >= 0.85
        return False

    if question_type == "open":
        keywords = [k.strip() for k in re.split(r"[,;，；。\n]+", expected) if k.strip()]
        if not keywords:
            return False
        matched = sum(1 for kw in keywords if kw in user)
        return matched / len(keywords) >= 0.6

    return False


def classify_error(user_answer: str) -> ErrorType:
    """Coarse error classification for a wrong answer.

    A blank answer signals the student did not know (metacognitive); anything
    else is treated as a wrong application. The richer four-type taxonomy is
    assigned later by the LLM in the error-diagnosis stage.
    """
    from tutor.agentic.learning.models import ErrorType

    return ErrorType.METACOGNITIVE if not user_answer.strip() else ErrorType.APPLICATION_ERROR


# ---- value-answer judge (live-tutor, docs/V13-ARCH.md §6.3) ------------------------------------------------
#
# A short answer that reads as a value (a number, an expression, a set, an interval) is judged deterministically by
# live-tutor's kernel judge (``live/judge.py``) before any model sees it. WP13-6 installs that judge here with
# :func:`set_value_judge`; this module does not import it. The judge receives the posed question (a
# ``PendingQuestion``: ``prompt``, ``expected_answer``, ``accepted_answers``, ``question_type``) and the learner's
# answer, and returns a :class:`ValueVerdict`, or ``None`` when the expected answer is not a value it can read (the
# answer then goes to the model assessment, marked as model-graded). Choice questions never reach the judge: they
# are graded by label (``semantic_assessment.exact_verdict``).


@dataclass(frozen=True, slots=True)
class ValueVerdict:
    """``right`` / ``wrong`` are final; ``unclear`` asks the learner to say it again (no grade is saved)."""

    result: Literal["right", "wrong", "unclear"]
    feedback: str = ""


ValueJudge = Callable[[Any, str], "ValueVerdict | None"]
_value_judge: ValueJudge | None = None


def set_value_judge(judge: ValueJudge | None) -> None:
    """Install (or remove, with ``None``) the deterministic judge for value answers."""
    global _value_judge
    _value_judge = judge


def judge_value(question: Any, answer: str) -> ValueVerdict | None:
    """The installed judge's verdict, or ``None`` (no judge, not a value, or the judge failed)."""
    if _value_judge is None:
        return None
    try:
        return _value_judge(question, answer)
    except Exception:  # a judge fault must never become a wrong answer
        import logging

        logging.getLogger(__name__).warning("value judge failed; falling back", exc_info=True)
        return None


# ---- answer-key check when a question is posed (docs/V13-ARCH.md §6.3) ------------------------------------
#
# ``mastery_quiz`` takes an optional ``verify``: an equation that should hold when the answer key is right. WP13-6
# installs the vet layer here with :func:`set_quiz_verifier`. ``ok`` marks the card 「答案已核对」; ``bad`` means the
# key is wrong and the question is refused (the tutor must pose it again); ``open`` / ``None`` leave it unchecked.

QuizVerifier = Callable[[Any], "Literal['ok', 'bad', 'open'] | None"]
_quiz_verifier: QuizVerifier | None = None


def set_quiz_verifier(verifier: QuizVerifier | None) -> None:
    global _quiz_verifier
    _quiz_verifier = verifier


def verify_question(question: Any) -> str:
    """``ok`` / ``bad`` / ``open``; ``""`` when there is nothing to check or no verifier."""
    if _quiz_verifier is None or not str(getattr(question, "verify", "") or "").strip():
        return ""
    try:
        return str(_quiz_verifier(question) or "")
    except Exception:
        import logging

        logging.getLogger(__name__).warning("quiz verifier failed; leaving the key unchecked", exc_info=True)
        return ""


__all__ = [
    "QuizVerifier",
    "ValueJudge",
    "ValueVerdict",
    "classify_error",
    "grade_answer",
    "judge_value",
    "set_quiz_verifier",
    "set_value_judge",
    "verify_question",
]
