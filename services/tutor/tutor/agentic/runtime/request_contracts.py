# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/runtime/request_contracts.py (DeepQuestionRequestConfig, build_request_schema,
# get_capability_request_schema), DeepTutor 1.6.15. Replaces the request-contract registry with a shim over
# ``contracts.PracticeRequest`` (docs/V14-ARCH.md §2.2, §4.2); other capabilities' contracts removed.
"""Request contract of the question capability.

The schema is ``contracts.PracticeRequest``'s (WP14-0). Until that contract is importable, a local stand-in with the
fields of docs/V14-ARCH.md §4.2 takes its place (``PracticeRequestStandIn``); the stand-in only exists so the
capability's manifest and request validation work on their own, and goes away once the contract lands.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class PointRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path_id: str
    point_id: str


class PracticeRequestStandIn(BaseModel):
    """Local stand-in for ``contracts.PracticeRequest`` (docs/V14-ARCH.md §4.2)."""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["custom", "mimic"] = "custom"
    topic: str = Field(default="", max_length=500)
    topic_ids: list[str] = Field(default_factory=list)
    question_ids: list[int] = Field(default_factory=list)
    paper_id: str | None = None
    count: int = Field(default=5, ge=1, le=10)
    question_types: list[str] = Field(default_factory=list)
    difficulty: str | int | None = None
    point_ref: PointRef | None = None


def practice_request_model() -> type[BaseModel]:
    """``contracts.PracticeRequest`` when it exists, else the stand-in."""
    try:
        from contracts import PracticeRequest  # type: ignore[attr-defined]
    except ImportError:
        return PracticeRequestStandIn
    return PracticeRequest


def build_request_schema(model_type: type[BaseModel]) -> dict[str, Any]:
    """A model's JSON schema (upstream also strips titles for the settings UI; live-tutor has no such UI)."""
    return model_type.model_json_schema()


def get_capability_request_schema(capability: str) -> dict[str, Any]:
    """The request schema of ``capability`` (only the question capability has one here)."""
    if capability in ("deep_question", "practice"):
        return build_request_schema(practice_request_model())
    return {}


def validate_practice_request(raw: Any) -> dict[str, Any]:
    """``raw`` (``UnifiedContext.config_overrides``) as a plain dict of the request's fields.

    Invalid or missing input falls back to the defaults field by field, as upstream's tolerant pipeline did: a bad
    value never stops a turn here (the turn route validates the request before it gets this far).
    """
    model = practice_request_model()
    data = raw.model_dump() if isinstance(raw, BaseModel) else dict(raw) if isinstance(raw, dict) else {}
    try:
        return model.model_validate(data).model_dump()
    except ValidationError:
        clean: dict[str, Any] = {}
        for key, value in data.items():
            try:
                model.model_validate({key: value})
            except ValidationError:
                continue
            clean[key] = value
        return model.model_validate(clean).model_dump()


__all__ = [
    "PracticeRequestStandIn",
    "build_request_schema",
    "get_capability_request_schema",
    "practice_request_model",
    "validate_practice_request",
]
