"""Display list (``lesson.json``): the only thing the web client reads. MVP-ARCH §4.2, §9.2;
v0.2 figure kinds: docs/V02-ARCH.md §3.

A figure has a ``kind``: ``solid3d`` (class ``Fig``, v0.1), ``plot2d`` (``PlotFig``) or ``chem``
(``ChemFig``); ``AnyFig`` is the union. Figure ops (``fig.show`` / ``fig.pulse`` / ``fig.meas`` …)
are shared by all kinds, the entity strings they carry are per kind.

solid3d entity strings (``ents`` of fig.show / fig.pulse / fig.meas), same spelling as in ``.bs``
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

plot2d entity strings (``G`` is a ``PlotFig``; maths coordinates, y up, the client only maps the
window onto the block and never evaluates a function):

* ``"axes"``          both axes with arrow heads, the origin label and the kernel's ticks
* ``"f"``             the curve of function ``f`` (a key of ``curves``), drawn left to right
* ``"arc(f,2)"``      the part of that curve over the 2nd monotonic piece (``pieces["f"][1]``, 1-based)
* ``"zone(f,2)"``     the vertical band over that piece, tinted by its ``dir``, with a ↗ / ↘ glyph
* ``"A"``             a named point (a key of ``pts``): dot and name
* ``"drop(A)"``       dashed guides from A to both axes, labelled with ``xtex`` / ``ytex``
* ``"tan(A)"``        a short tangent stroke through A with slope ``pts["A"].slope``
* ``"level(A)"``      a dashed horizontal line through A across the window
* ``"span"``          the interval ``span`` on the x axis: end marks, thick axis stretch, dashed verticals

``fig.meas`` on a plot2d point writes ``tex`` next to it. ``fig.grid`` reveals cells of a kernel-made
table (``tables``); the table is its own board block, placed by the first op that names it.

chem entity strings (``R`` is a ``ChemFig``: one reaction equation laid out on one line):

* ``"eqn"``           the skeleton: every term's formula, tag and state mark, the ``+`` between
                      them and the arrow; no coefficients
* ``"KMnO4"``         one term, by its species id (``ChemTerm.id``)
* ``"coef(KMnO4)"``   the balanced coefficient in front of that term (a coefficient 1 draws nothing)
* ``"coefs"``         every coefficient
* ``"eqsign"``        replaces the arrow with the long equals of a balanced equation
* ``"ox(Mn)"``        oxidation-state labels above every part whose ``el`` is Mn
* ``"ox(Mn,KMnO4)"``  the same, in one term only
* ``"bridge(Mn)"``    the electron-transfer bridge of that id (``ChemBridge.id``), arrow and label
* ``"wire"``          the single-line bridge (id ``wire``)

Nothing is visible until an op shows it, for every kind.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model, Quad, Pair, Vec3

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
    """A solid figure (v0.1). The name is kept; the union of all figure kinds is ``AnyFig``."""

    kind: Literal["solid3d"]
    convex: bool
    pts: dict[str, Vec3] = Field(description="every named point, solid vertices and derived points")
    faces: list[list[str]] = Field(description="faces of the solid, CCW seen from outside")
    segs: dict[str, tuple[str, str]] = Field(description="auxiliary segments: name -> [point, point]")
    camera: Camera


class Run(Model):
    t: Literal["text", "math"]
    s: str = Field(description="plain text, or LaTeX without the surrounding $ (no CJK inside math)")


# ---- plot2d (v0.2): a function graph. Everything is computed by the kernel (kernel/func.py).


class PlotWindow(Model):
    x0: float
    x1: float
    y0: float
    y1: float


class PlotTick(Model):
    v: float = Field(description="position on the axis")
    tex: str = Field(description="label, LaTeX")


class PlotCurve(Model):
    tex: str = Field(description='label drawn next to the curve, e.g. "f(x)"')
    paths: list[list[Pair]] = Field(
        description="sampled polylines inside the window, x ascending, one per continuous branch; every "
        "named point on the curve, every piece boundary and both span ends are sample points")


class PlotPoint(Model):
    x: float
    y: float
    on: str | None = Field(description="name of the curve the point lies on")
    xtex: str = Field(description="LaTeX of the exact x coordinate")
    ytex: str = Field(description="LaTeX of the exact y coordinate")
    slope: float | None = Field(description="slope of the curve at the point (for tan(A)); null if there is none")


class PlotPiece(Model):
    """One interval of a function's monotonicity partition."""

    x0: float | None = Field(description="left end; null = unbounded, the client clips to the window")
    x1: float | None = Field(description="right end; null = unbounded")
    dir: Literal["up", "down", "flat"] = Field(description="increasing / decreasing / constant on the piece")
    tex: str = Field(description='the interval, e.g. "(-\\infty,-1)"')


class PlotSpan(Model):
    x0: float
    x1: float
    closed: tuple[bool, bool] = Field(description="whether the left / right end belongs to the interval")
    tex: str = Field(description='e.g. "[-2,2]"')


class TableRow(Model):
    key: str = Field(description='row name used by `grid … row=<key>`: "x", "d", "f" in a trend table')
    cells: list[list[Run]] = Field(description="cells[0] is the row header; every row has the same length")


class FigTable(Model):
    """A kernel-made table (v0.2: the trend table 导数符号与单调性表 of a function)."""

    rows: list[TableRow]


class PlotFig(Model):
    kind: Literal["plot2d"]
    window: PlotWindow = Field(description="the part of the plane shown, chosen by the kernel")
    xticks: list[PlotTick]
    yticks: list[PlotTick]
    curves: dict[str, PlotCurve] = Field(description="function name -> sampled curve")
    pts: dict[str, PlotPoint] = Field(description="named points")
    pieces: dict[str, list[PlotPiece]] = Field(description="function name -> monotonic pieces, left to right")
    span: PlotSpan | None = Field(description="the interval declared with `span`, if any")
    tables: dict[str, FigTable] = Field(description='table name -> table; "trend" belongs to the first func')


# ---- chem (v0.2): one reaction equation. Everything is computed by the kernel (kernel/chem.py).


class ChemPart(Model):
    """One piece of a formula, typeset on its own so that labels and bridges can attach to it."""

    s: str = Field(description='mhchem source of the piece (the client typesets \\ce{<s>}): "Mn", "O4", "(", ")2", "^2-"')
    el: str | None = Field(description="element symbol when the piece is an element (with its subscript)")
    ox: str | None = Field(description='LaTeX of that element\'s oxidation state here: "+7", "-1", "0"; null for non-elements')


class ChemTerm(Model):
    id: str = Field(description="species id: the formula made slot-safe (see docs/V02-ARCH.md §2.2)")
    side: Literal["l", "r"]
    coef: int = Field(description="coefficient of the balanced equation (smallest positive integers)")
    parts: list[ChemPart]
    tag: str | None = Field(description="annotation written after the formula in board font, e.g. 浓 → (浓)")
    state: Literal["gas", "ppt"] | None = Field(description="↑ / ↓ after the term")


class ChemBridge(Model):
    """Electron-transfer arrow from one atom to another. ``src`` / ``dst`` are [term index, part index]."""

    id: str = Field(description='entity name: "bridge(Mn)", "bridge(Cl)" (double-line), "wire" (single-line)')
    style: Literal["double", "single"]
    src: tuple[int, int]
    dst: tuple[int, int]
    above: bool = Field(description="drawn over the equation (true) or under it (false)")
    label: list[Run] = Field(description='e.g. text "得到 " + math "2\\times 5e^-"')


class ChemFig(Model):
    kind: Literal["chem"]
    terms: list[ChemTerm] = Field(description="left side first, then the right side, in script order")
    arrow: Literal["->", "=", "<=>"] = Field(description="as written in the script; `eqsign` replaces -> by =")
    bridges: list[ChemBridge]


AnyFig = Annotated[Union[Fig, PlotFig, ChemFig], Field(discriminator="kind")]


# ---------------------------------------------------------------- ops

TextRole = Literal["headline", "derive", "remark", "conclusion"]
MarkRel = Literal["right", "arc", "parallel", "equal"]
MatStyle = Literal["rule", "ring", "frame", "shade", "bar"]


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
    """Relation mark (solid3d only). ``pts``: right → [X, V, Y] right angle at V; arc → [X, V, Y] angle at V;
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


class OpFigGrid(OpBase):
    """``grid``: reveal cells of a kernel-made table of a figure (``PlotFig.tables``). The table
    is a board block of its own; cells already revealed by an earlier op stay."""

    k: Literal["fig.grid"]
    fig: str
    table: str
    cells: list[tuple[int, int]] = Field(description="[row, col] indices into FigTable.rows[row].cells[col]")


class OpFigView(OpBase):
    """Turn the figure (solid3d only). ``yaw``/``pitch`` are absolute targets, ``spin`` is a relative yaw change;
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
    Union[OpText, OpMath, OpFigShow, OpFigPulse, OpFigMark, OpFigMeas, OpFigGrid, OpFigView, OpMatMark, OpMatView],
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
    figs: dict[str, AnyFig] = Field(description="figure name (F) -> figure")
    stanzas: list[Stanza]
    qas: list[Qa]
