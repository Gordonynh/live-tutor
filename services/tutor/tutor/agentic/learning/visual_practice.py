# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/visual_practice.py, DeepTutor 1.6.15. Replaces source-bound visual practice with a
# shim: visual_hint_count and public_visual copied; everything that reads source images raises ValueError.
"""Source-bound visual questions — not in this version (docs/V13-ARCH.md §1.1, §3.2).

``mastery_quiz`` has no ``visual`` parameter here, so no question carries a ``visual_context`` and the service's
visual branches never run. The pure helpers stay for the call sites that format an empty context.
"""

from __future__ import annotations

from typing import Any

_UNAVAILABLE = "看图练习这一版没有（visual practice is not available in this version)."


def visual_hint_count(value: Any) -> int:
    """Normalize explicit assistance before resolving any source or image."""
    if value is None:
        return 0
    if type(value) is int and value >= 0:
        return value
    if (
        isinstance(value, list)
        and value
        and all(isinstance(hint, str) and hint.strip() for hint in value)
    ):
        return len(value)
    raise ValueError(
        "visual.hints_used must be a nonnegative integer or a nonempty list of "
        "nonempty hint descriptions; omit it or use null when no hints were used."
    )


def public_visual(context: dict[str, Any]) -> dict[str, Any]:
    return {
        key: context[key]
        for key in (
            "task",
            "sources",
            "answer_cues",
            "key_status",
            "hints_used",
            "pixels_inspected",
        )
        if key in context
    }


def prepare_visual(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], list[str]]:
    raise ValueError(_UNAVAILABLE)


def account_for_recent_assistance(context: dict[str, Any], attempts: Any, kp_id: str) -> dict[str, Any]:
    if context:
        raise ValueError(_UNAVAILABLE)
    return context


def verified_visual_images(pending: Any) -> list[dict]:
    raise ValueError(_UNAVAILABLE)


def evaluate_visual(pending: Any, answer: str) -> tuple[str, str]:
    raise ValueError(_UNAVAILABLE)


__all__ = [
    "account_for_recent_assistance",
    "evaluate_visual",
    "prepare_visual",
    "public_visual",
    "verified_visual_images",
    "visual_hint_count",
]
