"""REST payloads of the tutor service (MVP-ARCH §5, §9.1).

v0.6 (docs/V05-ARCH.md §3.5, §7.3; handoff docs/handoff/V06-A.md): the prep event stream gains the named SSE event
``stanza.ready`` (``StanzaReady``), sent while the lesson is still being prepared; ``GET /api/lessons/{id}`` and
every payload a page receives carry the lesson with ``Poll.key`` / ``Poll.right`` / ``Poll.reveal`` removed;
``GET /api/lessons/{id}/speed/{x}`` returns the ``Lesson`` voiced for speed x (404 when there is none)."""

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


class PrepProgress(Model):
    """Finer prep status for the page (v0.4, docs/V04-ARCH.md §4.3). Never carries problem text."""

    step: Literal["vision", "fig", "script", "repair", "compile", "tts", "align", "scheme", "vet"] = Field(
        description="v0.5 adds scheme (writing the scheme, prompt scheme@v1) and vet (checking claims; the "
                    "second reading dual@v1 counts as part of this step)")
    attempt: int = Field(default=1, description="1-based; repair rounds count up")
    max_attempts: int = 1
    detail: str | None = Field(default=None, description="Chinese, at most 200 characters, e.g. the first compiler diagnostic")


class VetCount(Model):
    """v0.5: vet marks of a general-tier lesson (also in its meta.json)."""

    ok: int = Field(description="blocks marked 已核验")
    open: int = Field(description="blocks marked 未核验")
    cut: int = Field(default=0, description="stanzas cut because a bad claim could not be repaired (vet_cut)")


class LessonState(Model):
    """``GET /api/lessons/{id}`` and each SSE event of ``…/events``.
    Audio: ``/api/lessons/{id}/<Utt.audio>``."""

    id: str
    status: LessonStatus
    reason: str | None = Field(default=None, description='failed: e.g. "model_not_configured", "model_error", '
                                                     '"model_auth", "model_rate_limited", "script_error"')
    message: str | None = None
    lesson: Lesson | None = Field(default=None, description="present when status = ready")
    progress: PrepProgress | None = None
    model: str | None = Field(default=None, description='who wrote the script: "replay" or "<connection>:<model>"')
    tier: Literal["exact", "general"] | None = Field(default=None, exclude_if=lambda v: v is None,
                                                     description="v0.5: the teaching tier of the lesson; absent before "
                                                                 "the tier is known")
    vet: VetCount | None = Field(default=None, exclude_if=lambda v: v is None,
                                 description="v0.5 general tier: how many blocks were marked; absent for the exact tier")
    dual: Literal["agree", "differ", "skipped"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.5 general tier: result of the second reading of the problem (CalcFig.dual); absent = not compared")
    speeds: list[float] | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.6 (V05-ARCH §5.5): the playback speeds besides 1 that have a package "
                    "(GET /api/lessons/{id}/speed/{x}); absent = none, the page offers 1× only")


class StanzaReady(Model):
    """Data of the named SSE event ``stanza.ready`` on ``/api/lessons/{id}/events`` (v0.6, preparing while
    playing). The ordinary unnamed events (``LessonState``) go on as before. ``lesson`` is the page's copy (no poll
    answers) of everything playable so far: materials, figures, every ready stanza in order (``b0`` first) with
    the polls that follow them, and the qa branches written so far (at least ``_fallback``). A stanza once sent
    never changes; the page appends the new ones to its timeline."""

    stanza: str = Field(description='id of the stanza that just became playable, "b0", "b1", …')
    lesson: Lesson = Field(description="the playable part of the lesson, without poll answers")
