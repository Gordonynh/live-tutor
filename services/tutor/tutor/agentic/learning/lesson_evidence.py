# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/lesson_evidence.py, DeepTutor 1.6.15. Replaces the PDF-page lesson preparation with a
# shim: no topic sources exist in live-tutor, so every objective's source scope is empty; objective_fingerprint and
# _json_response copied; preparation, page images and source packets raise LessonUnavailable.
"""Objective-bound source lessons — not in this version (docs/V13-ARCH.md §1.1, §3.2).

Upstream prepared each objective from selected PDF pages (``mastery_prepare_lesson``) and validated every taught or
graded objective against that packet. live-tutor keeps no topic sources, so the selected scope of every objective
is empty: :func:`validate_evidence` accepts the empty packet (the upstream rule for an objective without PDF
materials) and refuses a non-empty one; anything that would read pages raises :class:`LessonUnavailable`, which
every upstream call site already treats as "teach and grade without a source packet".
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from tutor.agentic.core.capability_protocol import CapabilityPrerequisiteError
from tutor.agentic.learning.policy import find_knowledge_point

SCHEMA = 1
PREPARATION_VERSION = 2
MAX_LESSON_PAGES = 6
_UNAVAILABLE = "这一版没有资料课（source lessons are not available in this version)."


class LessonUnavailable(CapabilityPrerequisiteError):
    """Raised when a source lesson cannot be prepared or validated."""


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def objective_fingerprint(progress: Any, kp_id: str) -> str:
    kp, module_id, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        raise LessonUnavailable("The learning objective no longer exists. Refresh the outline.")
    module = next(m for m in progress.modules if m.id == module_id)
    identity = kp.model_dump()
    identity["prerequisite_ids"] = sorted(identity["prerequisite_ids"])
    identity["topic_source_ids"] = sorted(identity["topic_source_ids"])
    return _fingerprint(
        {"kp": identity, "module_objective": module.objective, "module_name": module.name}
    )


def selected_scope(topic: Any, progress: Any, kp_id: str) -> dict[str, list[str] | None]:
    """Always empty: no objective has PDF materials here."""
    kp, _, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        raise LessonUnavailable("Unknown learning objective.")
    return {}


def cached_lesson(
    store: Any, progress: Any, kp_id: str, config: Any, *, focus: str | None = None
) -> dict[str, Any] | None:
    return None


def validate_evidence(
    store: Any, progress: Any, kp_id: str, evidence: dict[str, Any], *, allow_partial: bool = False
) -> None:
    """The empty packet is valid (empty scope); any stored packet is stale."""
    selected_scope(None, progress, kp_id)
    if evidence:
        raise LessonUnavailable("This question's selected PDF materials have changed.")


def question_snapshot(store: Any, progress: Any, kp_id: str) -> dict[str, Any]:
    evidence = progress.lesson_evidence.get(kp_id, {})
    validate_evidence(store, progress, kp_id, evidence)
    return json.loads(json.dumps(evidence))


def _json_response(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        result = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise LessonUnavailable(
            "The model returned an invalid source-selection response. Please retry."
        ) from exc
    if not isinstance(result, dict):
        raise LessonUnavailable("The source-selection response is not an object.")
    return result


def image_message(sources: list[dict[str, Any]]) -> dict[str, Any]:
    raise LessonUnavailable(_UNAVAILABLE)


async def prepare_lesson(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise LessonUnavailable(_UNAVAILABLE)


def lesson_context(evidence: dict[str, Any]) -> str:
    return ""


def public_sources(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    return []


__all__ = [
    "LessonUnavailable",
    "cached_lesson",
    "image_message",
    "lesson_context",
    "objective_fingerprint",
    "prepare_lesson",
    "public_sources",
    "question_snapshot",
    "selected_scope",
    "validate_evidence",
]
