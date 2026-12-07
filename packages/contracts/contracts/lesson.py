"""Display list (``lesson.json``): the only thing the web client reads. MVP-ARCH §4.2, §9.2.

Figure entity strings (``ents`` of fig.show / fig.pulse / fig.meas), same spelling as in ``.bs``
without the ``F.`` prefix:

* ``"P"``            a point (one capital letter + optional digits, e.g. ``A1``)
* ``"PC"``, ``"A1M"`` the segment between two points (an edge of the solid or a declared ``seg``)
* ``"face(P,A,C)"``  a face of the solid, or the triangle/polygon through the listed points
* ``"ang(B,E,D)"``   the angle at the middle point
* ``"body"``         the whole solid: every edge derived from ``faces`` plus its vertices

Nothing of a figure is visible until an op shows it. A figure is placed on the board by the first
op that references it.

Camera / projection convention (kernel scores cameras with it, the client draws with it).
With ψ = yaw and θ = pitch, both in degrees, world right-handed with z up::

    x' = x·cosψ − y·sinψ          y' = x·sinψ + y·cosψ
    screen_x      = x'
    screen_y (up) = y'·sinθ + z·cosθ        (SVG y = −screen_y)
    toward_viewer = −y'·cosθ + z·sinθ       (depth; larger = closer to the viewer)

A face is front-facing when its outward normal has positive ``toward_viewer``. ``faces`` list
vertices counter-clockwise seen from outside (right-hand rule gives the outward normal).
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model, Quad, Vec3

# ---------------------------------------------------------------- materials


class Page(Model):
    n: int = Field(description="0-based page number")
    w: int = Field(description="pixel width of the page image")
    h: int = Field(description="pixel height of the page image")
    img: str = Field(description="URL of the page PNG, relative to the material base URL")


class Material(Model):
    """An uploaded photo / PDF (or typed text) as the client needs it.

    ``Lesson.materials`` is keyed by the script alias (``D1``); ``id`` is the real material id.
    """

    id: str
    kind: Literal["photo", "pdf", "text"]
    pages: list[Page] = Field(description="empty for kind=text")
    text: str = Field(description="recognised problem text, one anchor line per text line")


# ---------------------------------------------------------------- figures


class Camera(Model):
    yaw: float = Field(description="degrees, rotation about the world z axis (see module doc)")
    pitch: float = Field(description="degrees, elevation of the viewer above the xy plane")


class Fig(Model):
    kind: Literal["solid3d"]
    convex: bool
    pts: dict[str, Vec3] = Field(description="every named point, solid vertices and derived points")
    faces: list[list[str]] = Field(description="faces of the solid, CCW seen from outside")
    segs: dict[str, tuple[str, str]] = Field(description="auxiliary segments: name -> [point, point]")
    camera: Camera


# ---------------------------------------------------------------- ops

TextRole = Literal["headline", "derive", "remark", "conclusion"]
MarkRel = Literal["right", "arc", "parallel", "equal"]
MatStyle = Literal["rule", "ring", "frame", "shade", "bar"]


class Run(Model):
    t: Literal["text", "math"]
    s: str = Field(description="plain text, or LaTeX without the surrounding $ (no CJK inside math)")


class OpBase(Model):
    id: str = Field(description="<utt id>.<n>, n counts from 1 within the utterance")
    at: int = Field(description="character offset of the cue in Utt.say")
    t: int = Field(description="start, ms from the start of the utterance")
    dur: int = Field(description="reveal duration in ms")


class OpText(OpBase):
    """``jot``: one handwritten line; ``$…$`` parts become math runs."""

    k: Literal["text"]
    role: TextRole
    runs: list[Run]


class OpMath(OpBase):
    """``eq``: one display formula."""

    k: Literal["math"]
    tex: str


class OpFigShow(OpBase):
    k: Literal["fig.show"]
    fig: str
    ents: list[str]


class OpFigPulse(OpBase):
    k: Literal["fig.pulse"]
    fig: str
    ents: list[str]


class OpFigMark(OpBase):
    """Relation mark. ``pts``: right → [X, V, Y] right angle at V; arc → [X, V, Y] angle at V;
    parallel → [A, B, C, D] meaning AB ∥ CD; equal → [A, B, C, D] meaning AB = CD."""

    k: Literal["fig.mark"]
    fig: str
    rel: MarkRel
    pts: list[str]


class OpFigMeas(OpBase):
    k: Literal["fig.meas"]
    fig: str
    ents: list[str]
    tex: str = Field(description="LaTeX of the value shown next to each entity")


class OpFigView(OpBase):
    """Turn the figure. ``yaw``/``pitch`` are absolute targets, ``spin`` is a relative yaw change;
    all in degrees, eased over ``dur``."""

    k: Literal["fig.view"]
    fig: str
    yaw: float | None = None
    pitch: float | None = None
    spin: float | None = None


class OpMatMark(OpBase):
    k: Literal["mat.mark"]
    mat: str
    page: int
    style: MatStyle
    quads: list[Quad] = Field(description="one quad per visual line of the quote")
    src: str = Field(description='where the quote was found, e.g. "q1.L1[22:30]"')
    coarse: bool = Field(description="true when the quote did not match and the whole line is marked")


class OpMatView(OpBase):
    k: Literal["mat.view"]
    mat: str
    page: int
    quad: Quad = Field(description="region to scroll / zoom to")


Op = Annotated[
    Union[OpText, OpMath, OpFigShow, OpFigPulse, OpFigMark, OpFigMeas, OpFigView, OpMatMark, OpMatView],
    Field(discriminator="k"),
]

# ---------------------------------------------------------------- utterances, stanzas, qa

TimeSpan = Annotated[
    tuple[int, int, int, int],
    Field(description="[c0, c1, t0, t1]: characters [c0,c1) of say are spoken during [t0,t1) ms"),
]


class Utt(Model):
    id: str = Field(description='"<stanza>.u<n>" in stanzas, "qa.<qa id>.u<n>" in qa branches')
    say: str = Field(description="final spoken text: slots expanded, cues removed")
    audio: str | None = Field(description="audio URL relative to the lesson base URL; null = silent")
    dur: int = Field(description="ms; audio length, or the interpolated length when silent")
    timing: Literal["tts", "interp"]
    times: list[TimeSpan]
    ops: list[Op]


class Stanza(Model):
    id: str
    title: str
    utts: list[Utt]


class Qa(Model):
    """Pre-authored answer branch (§9.2). Ids starting with ``_`` are reserved and never matched
    by triggers: ``_fallback`` (required, played when nothing matches) and ``_filler`` (optional,
    each utt is one short filler the client plays right after ``ruling.commit``)."""

    id: str
    triggers: list[str]
    utts: list[Utt]


class Lesson(Model):
    v: int = Field(description="contract version, currently 1")
    id: str
    title: str
    column_w: int = Field(description="logical width of the board column, 560")
    warnings: list[str]
    materials: dict[str, Material] = Field(description="alias (D1) -> material")
    figs: dict[str, Fig] = Field(description="figure name (F) -> figure")
    stanzas: list[Stanza]
    qas: list[Qa]
