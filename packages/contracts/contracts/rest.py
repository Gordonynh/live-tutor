"""REST payloads of the tutor service (MVP-ARCH §5, §9.1)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .anchor import AnchorIndex
from .common import Model
from .lesson import Lesson, Material

LessonStatus = Literal["ocr", "model", "script", "tts", "ready", "failed"]


class MaterialCreated(Model):
    material_id: str


class MaterialDetail(Model):
    """``GET /api/materials/{id}``. Page images: ``/api/materials/{id}/<Page.img>``."""

    material: Material
    index: AnchorIndex
    summary: str = Field(description="the text-only anchor digest shown to the model, §4.5")


class LessonCreate(Model):
    material_id: str | None = None
    text: str | None = None


class LessonCreated(Model):
    lesson_id: str


class LessonState(Model):
    """``GET /api/lessons/{id}`` and each SSE event of ``…/events``.
    Audio: ``/api/lessons/{id}/<Utt.audio>``."""

    id: str
    status: LessonStatus
    reason: str | None = Field(default=None, description='failed: e.g. "model_not_configured"')
    message: str | None = None
    lesson: Lesson | None = Field(default=None, description="present when status = ready")
