"""Display list (``lesson.json``): the only thing the web client reads. MVP-ARCH §4.2, §9.2;
v0.2 figure kinds: docs/V02-ARCH.md §3; v0.3 figure kinds: docs/V03-ARCH.md §3; v0.8 (handoff
docs/handoff/V08-0.md): ``PlaneFig`` (``plane2d``), ``PlotCurve.family`` (slider) and ``OpPic.gen``.

A figure has a ``kind``: ``solid3d`` (class ``Fig``, v0.1), ``plot2d`` (``PlotFig``), ``chem``
(``ChemFig``), ``pedigree`` (``PedFig``) or ``mol3d`` (``MolFig``); ``AnyFig`` is the union.
Figure ops (``fig.show`` / ``fig.pulse`` / ``fig.meas`` …) are shared by all kinds, the entity
strings they carry are per kind.

solid3d entity strings (``ents`` of fig.show / fig.pulse / fig.meas), same spelling as in ``.bs``
without the ``F.`` prefix:

* ``"P"``            a point (one capital letter + optional digits, e.g. ``A1``)
* ``"PC"``, ``"A1M"`` the segment between two points (an edge of the solid or a declared ``seg``)
* ``"face(P,A,C)"``  a face of the solid, or the triangle/polygon through the listed points
* ``"ang(B,E,D)"``   the angle at the middle point
* ``"net(EBC,ECD)"`` (2026-12) a chain of faces, each sharing an edge with the one before, written in the solid's own
                     vertex order: over the op the later faces turn about their shared edges into the first face's
                     plane (the outside turn) and stay there; the moved vertices are labelled with primes (``D'``),
                     as in the plane2d figure of the same ``net`` (``board-runtime/src/net3d.ts``)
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

pedigree entity strings (``G`` is a ``PedFig``: a pedigree chart laid out by the kernel, one row
per generation; the client draws the standard symbols and never infers anything):

* ``"chart"``         the whole chart: every symbol with its number, the marriage and descent
                      lines and the generation numerals, drawn generation by generation
* ``"gen(2)"``        one generation: its numeral, its symbols and numbers, and the marriage lines
                      between two of its members
* ``"II2"``           one individual (``PedInd.id``): symbol and number. Square = male, circle =
                      female, diamond = sex not known; filled = affected; ``?`` inside = not known
* ``"pair(I1,I2)"``   the marriage line of that couple (a ``PedUnion``, in either order)
* ``"kids(I1,I2)"``   the descent lines from that couple down to its children
* ``"ring(II1)"``     a ring around that individual's symbol, in the accent colour, that stays
* ``"legend"``        the legend: what the symbols on this chart stand for

``fig.meas`` on a pedigree individual writes ``tex`` under its symbol (a genotype such as ``Aa``, or
a distribution such as one third ``AA``, two thirds ``Aa``). ``fig.grid`` reveals cells of a cross
table (``tables``), a board block of its own, as for plot2d.

mol3d entity strings (``M`` is a ``MolFig``: ball-and-stick models of small molecules side by side,
all turned by one camera; the coordinates are the ideal VSEPR geometry, bond length 1):

* ``"mol(NH3)"``      one molecule (``Mol.id``): its atoms and bonds and the formula under it
* ``"lp(NH3)"``       the lone pairs of its central atom, drawn as lobes (``Mol.lobes``)
* ``"ang(NH3)"``      the arc of its bond angle (``Mol.angle``)
* ``"cage(NH3)"``     the dashed outline of the polyhedron its electron pairs point to (``Mol.cage``)
* ``"shape(NH3)"``    the name of its shape (``Mol.shape``), written under the formula in board font

``fig.meas`` on ``ang(…)`` writes ``tex`` at that arc. ``fig.view`` turns every molecule of the
figure together, with the camera convention above.

calc (v0.5, docs/V05-ARCH.md §2.3.1; ``W`` is a ``CalcFig``): the solve-first block of a model-written
lesson. It takes no room on the board (the renderer's height is 0) and has no entity strings; its facts
feed the narration, ``tab`` cells, ``line1d`` figures and slots.

line1d entity strings (v0.5, §2.3.2; ``N`` is a ``LineFig``: a number line laid out by the kernel):

* ``"axis"``          the axis with its arrow head and every tick with its label
* ``"set(s)"``        the segments of set ``s`` (a key of ``sets``): thick strokes 8 px above the axis,
                      a hollow ring at an open end, a dot at a closed end, an arrow at an unbounded end
* ``"A"``             a named point (a key of ``pts``): dot on the axis and its ``tex`` under it

diagram entity strings (v0.5, §2.3.3; ``S`` is a ``DiagramFig``: a schematic drawing normalised as one
picture by the kernel; the client maps the box, flips y and draws, it never rescales one item alone):

* ``"car"``           an item (a key of ``items``: box, oval, line, arrow, poly, arc, angle or label),
                      with its label if it has one
* ``"A"``             a named point (a key of ``pts``): a dot and its name
* ``"all"``           every item and every point, in declaration order

The small word 示意 in the top right corner belongs to the block and is drawn with the first op.

plane2d entity strings (v0.8, docs/V05-ARCH.md §2.3; ``P`` is a ``PlaneFig``: an exact plane construction laid
out by the kernel, maths coordinates scaled by one factor, y up; the client maps and draws, it never constructs):

* ``"A"``             a point (a key of ``pts``): the dot and its name on the side the kernel chose
* ``"AB"``            a segment: a ``seg`` / ``line`` item, or an edge of a ``tri`` / ``poly`` item
* ``"ABC"``           a polygon item (its name is its vertex run), every edge
* ``"c1"``            a circle, curve or angle item by its name
* ``"axes"``          the coordinate axes with their ticks (only when ``PlaneFig.axes``)
* ``"all"``           every item and every point, in declaration order

``fig.meas`` writes ``tex`` next to a segment (its middle), a point or an angle item. ``fig.mark`` (``rel`` right /
arc / parallel / equal, ``pts`` as for solid3d) draws the relation marks; the compiler has the kernel confirm
right angles, parallels and equal lengths first (rule 3).

Nothing is visible until an op shows it, for every kind.

v0.6 (docs/V05-ARCH.md §3.4, §4.4; handoff docs/handoff/V06-A.md): ``Lesson.polls`` (the tutor asks and waits),
the choice card ``OpPoll`` and the board rewrites ``OpSwap`` / ``OpWipe`` / ``OpPage``. The board stays a pure
function of the clock: the state at time t is every op with ``t`` ≤ now applied in time order. A poll's expected
answer, the right option and the ``right`` / ``reveal`` sentences live only in the server's lesson package:
the ``lesson.json`` a page receives has ``Poll.key``, ``Poll.right`` and ``Poll.reveal`` removed (they are
left out of the JSON when empty, so the trimmed lesson still validates).
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model, Quad, Pair, Vec3


def _absent(v: object) -> bool:
    """``exclude_if`` of fields added after v0.4: a field at its default is left out of the JSON, so a
    v0.4 lesson keeps its exact bytes (docs/V05-ARCH.md §2.2)."""
    return v is None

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


class RoundBody(Model):
    """A solid of revolution (2026-12: ``solid cylinder|cone|frustum``). The axis is vertical (the world z axis
    direction): the base circle lies in the plane z = z(bottom) with centre ``bottom``, the top circle in
    z = z(top) with centre ``top`` (a cone has an apex there instead, ``r2`` = 0). The page draws the two rims
    (the hidden half dashed), the two silhouette generatrices and nothing else for ``body``; ``Fig.faces`` is empty."""

    kind: Literal["cylinder", "cone", "frustum"]
    bottom: str = Field(description="centre of the base circle, a point of Fig.pts")
    top: str = Field(description="centre of the top circle (cylinder, frustum) or the apex (cone), a point of Fig.pts")
    r: float = Field(description="radius of the base circle")
    r2: float = Field(description="radius of the top circle: r for a cylinder, 0 for a cone")
    pts: list[str] = Field(description="the points the solid line names (centres, apex, points on the rims), shown with body")


class Fig(Model):
    """A solid figure (v0.1). The name is kept; the union of all figure kinds is ``AnyFig``."""

    kind: Literal["solid3d"]
    convex: bool
    pts: dict[str, Vec3] = Field(description="every named point, solid vertices and derived points")
    faces: list[list[str]] = Field(description="faces of the solid, CCW seen from outside (empty for a round body)")
    segs: dict[str, tuple[str, str]] = Field(description="auxiliary segments: name -> [point, point]")
    camera: Camera
    round: RoundBody | None = Field(default=None, exclude_if=_absent,
                                    description="2026-12: the cylinder / cone / frustum this figure is; absent = a polyhedron")


MarkStyle = Literal["stress", "shade", "rule", "ring"]
"""Inline emphasis of a run and style of a ``line.mark`` (v0.5): ``stress`` = accent colour, ``shade`` = a
highlighter band under the characters, ``rule`` = a hand-drawn underline, ``ring`` = a hand-drawn ellipse
around them. Script: ``**…**`` stress, ``==…==`` shade, ``__…__`` rule, ``[[…]]`` ring."""


class Run(Model):
    t: Literal["text", "math"]
    s: str = Field(description="plain text, or LaTeX without the surrounding $ (no CJK inside math)")
    mark: MarkStyle | None = Field(default=None, exclude_if=_absent,
                                   description="v0.5 inline emphasis of the whole run; absent = none")


# ---- plot2d (v0.2): a function graph. Everything is computed by the kernel (kernel/func.py).


class PlotWindow(Model):
    x0: float
    x1: float
    y0: float
    y1: float


class PlotTick(Model):
    v: float = Field(description="position on the axis")
    tex: str = Field(description="label, LaTeX")


class PlotFamily(Model):
    """The curve of a function for every value of the figure's slider (v0.8, ``param a in [lo, hi] step s``;
    docs/V05-ARCH.md §2.3 滑块, OPS §13.2). The page switches ``PlotCurve.paths`` to ``paths[i]`` locally when the
    student moves the slider: no message is sent, nothing is recompiled, and every other part of the figure (points,
    pieces, tables, ticks, window) stays at the default value, which is what the narration's slots say."""

    param: str = Field(description='name of the parameter, e.g. "a"')
    tex: str = Field(description='how the slider names it, LaTeX: "a"')
    values: list[float] = Field(description="the parameter's values, ascending: lo, lo+step, …, hi (2–41 of them)")
    labels: list[str] = Field(description="LaTeX of each value, exact: \"-\\frac{1}{2}\", \"1\"; same length as values")
    at: int = Field(description="index of the default value in values; paths[at] equals PlotCurve.paths")
    paths: list[list[list[Pair]]] = Field(description="paths[i]: the sampled polylines at values[i], as PlotCurve.paths "
                                                       "(same window, x ascending, one per continuous branch)")


class PlotCurve(Model):
    tex: str = Field(description='label drawn next to the curve, e.g. "f(x)"')
    paths: list[list[Pair]] = Field(
        description="sampled polylines inside the window, x ascending, one per continuous branch; every "
        "named point on the curve, every piece boundary and both span ends are sample points")
    family: PlotFamily | None = Field(default=None, exclude_if=_absent,
                                      description="v0.8: the curve at every slider value, when the function uses the "
                                                  "figure's parameter; absent = no slider")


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
    key: str = Field(description='row name used by `grid … row=<key>`: "x", "d", "f" in a trend table; "g", "r1", "r2" in a cross table')
    cells: list[list[Run]] = Field(description="cells[0] is the row header; every row has the same length")


class FigTable(Model):
    """A kernel-made table (v0.2: the trend table 导数符号与单调性表 of a function; v0.3: the
    cross table 棋盘格 of two parental genotypes)."""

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


# ---- pedigree (v0.3): a pedigree chart. Layout and tables are computed by the kernel (kernel/bio.py).


class PedInd(Model):
    """One symbol of the chart."""

    id: str = Field(description='generation numeral + number: "I1", "II3"')
    gen: int = Field(description="generation, 1-based: the row of the chart")
    num: int = Field(description="number within the generation, written next to the symbol")
    sex: Literal["male", "female", "unknown"] = Field(description="square / circle / diamond")
    pheno: Literal["normal", "affected", "unknown"] = Field(description="empty / filled / a question mark inside")
    x: float = Field(description="horizontal position in chart units; members of one generation are at least 1 apart")
    tex: str = Field(description='how the board writes the individual, LaTeX: "\\mathrm{II}\\text{-}2"')


class PedUnion(Model):
    """A couple: the marriage line between ``a`` and ``b`` and the descent lines to ``kids``."""

    a: str = Field(description="the partner on the left")
    b: str
    kids: list[str] = Field(description="their children on the chart, left to right; empty for a couple without listed children")


class PedFig(Model):
    kind: Literal["pedigree"]
    inds: list[PedInd] = Field(description="generation by generation, left to right")
    unions: list[PedUnion]
    gens: list[str] = Field(description='LaTeX numeral of each generation, top row first: "\\mathrm{I}", "\\mathrm{II}"')
    tables: dict[str, FigTable] = Field(description="cross tables by name (`let <name> = cross(…)`)")


# ---- mol3d (v0.3): ball-and-stick molecules. Everything is computed by the kernel (kernel/mol.py).


class MolAtom(Model):
    el: str = Field(description="element symbol; the client picks the colour")
    pos: Vec3 = Field(description="centre of the ball; the central atom is at the origin, bond length is 1")
    r: float = Field(description="radius of the ball in the same units")


class MolBond(Model):
    a: int = Field(description="index into Mol.atoms")
    b: int
    order: Literal[1, 2, 3] = Field(description="single / double / triple: that many parallel sticks")


class MolLobe(Model):
    """A lone pair, drawn as a lobe on an atom."""

    at: int = Field(description="index into Mol.atoms")
    dir: Vec3 = Field(description="unit vector from the atom to the tip of the lobe")


class MolAngle(Model):
    """The bond angle ``ang(<molecule>)`` draws: the arc at atom ``v`` between its bonds to ``a`` and ``b``."""

    a: int
    v: int
    b: int


class MolCage(Model):
    """Outline of the polyhedron the electron pairs point to (the VSEPR model)."""

    pts: list[Vec3]
    edges: list[tuple[int, int]] = Field(description="pairs of indices into pts")


class Mol(Model):
    id: str = Field(description="species id, as for chem: the formula made slot-safe (NH3, NH4_p)")
    tex: str = Field(description='formula written under the model, LaTeX: "\\ce{NH3}"')
    atoms: list[MolAtom] = Field(description="the central atom first, then the atoms bonded to it")
    bonds: list[MolBond]
    lobes: list[MolLobe] = Field(description="lone pairs of the central atom")
    angle: MolAngle
    cage: MolCage
    shape: str = Field(description="Chinese name of the molecule's shape (三角锥形), for `shape(<id>)`")


class MolFig(Model):
    kind: Literal["mol3d"]
    camera: Camera = Field(description="the view all molecules start in; dragging turns them together")
    mols: list[Mol] = Field(description="side by side, in script order")


# ---- calc (v0.5): the solve-first block. Facts come from the kernel (kernel/calc.py); nothing is drawn.


class CalcFig(Model):
    """The figure of a ``fig W calc`` block (docs/V05-ARCH.md §2.3.1). The block's values are facts of the
    kernel result, not part of the figure; on the board it takes no room."""

    kind: Literal["calc"]
    dual: Literal["agree", "differ", "skipped"] | None = Field(
        default=None, exclude_if=_absent,
        description="general tier, when the scheme names an answer: whether a second, independent reading "
                    "of the problem (prompt dual@v1) gave the same answer. agree: the answer fact is checked; "
                    "differ / skipped: it is marked open (why=model). Absent: not compared (exact tier, no answer)")


# ---- line1d (v0.5): a number line. Window, ticks and segments are computed by the kernel (kernel/line1d.py).


class LineSeg(Model):
    """One interval of a set on the number line; a single value is a segment with lo == hi, both closed."""

    lo: float | None = Field(description="left end; null = minus infinity (drawn as an arrow to the window edge)")
    hi: float | None = Field(description="right end; null = plus infinity")
    lo_open: bool = Field(description="the left end is not in the set (hollow ring); true when lo is null")
    hi_open: bool = Field(description="the right end is not in the set; true when hi is null")
    lo_tex: str | None = Field(description="LaTeX of the exact left end, e.g. \"-1\", \"\\frac{1}{2}\"; null when lo is null")
    hi_tex: str | None = Field(description="LaTeX of the exact right end; null when hi is null")


class LinePoint(Model):
    x: float
    tex: str = Field(description="LaTeX written under the dot: the exact value")


class LineFig(Model):
    """``fig N line1d`` (docs/V05-ARCH.md §2.3.2). Every finite end and every point is a tick and lies
    inside ``window``; ticks use a 1 / 2 / 5 × 10^k step and the window reaches one step beyond."""

    kind: Literal["line1d"]
    window: tuple[float, float] = Field(description="[x0, x1], x0 < x1: the part of the axis shown")
    ticks: list[PlotTick] = Field(description="left to right; the client may skip every other label when they overlap")
    sets: dict[str, list[LineSeg]] = Field(description="set name -> segments, left to right, disjoint")
    pts: dict[str, LinePoint] = Field(description="named points")


# ---- diagram (v0.5): a schematic drawing, normalised as one picture by the kernel (kernel/diagram.py).

DiagramKind = Literal["box", "oval", "line", "arrow", "poly", "arc", "angle", "label"]
LabelSide = Literal["c", "n", "ne", "e", "se", "s", "sw", "w", "nw"]


class DiagramItem(Model):
    """One item of a diagram. Coordinates are board px inside the figure box, origin bottom-left, y up
    (the client flips y). What ``pts`` holds depends on ``kind``:

    * box, oval: [lower-left corner, upper-right corner] (an oval is the ellipse inscribed in that box)
    * line, arrow: [start, end] (the arrow head is at the end)
    * poly: the vertices of a closed polygon, at least three
    * arc: a sampled open polyline along the circle, from the start angle to the end angle
    * angle: [P, V, Q]: the mark of the angle at V between rays VP and VQ (an arc, or a small square when
      ``right``)
    * label: [anchor]
    """

    kind: DiagramKind
    pts: list[Pair]
    right: bool = Field(description="angle only: drawn as a right-angle square; false for the other kinds")
    label: list[Run] | None = Field(description="the item's text (a label item's own text); null = none")
    at: Pair | None = Field(description="anchor of the label: the point its side is measured from; null without label")
    side: LabelSide | None = Field(
        description="where the label box sits relative to ``at`` (compass direction, c = centred on it), chosen "
                    "by the kernel among 8 directions to avoid lines and other labels; null without label")


class DiagramFig(Model):
    """``fig S diagram`` (docs/V05-ARCH.md §2.3.3). One coordinate system for the whole drawing: the
    bounding box of every finite point is scaled by one factor into at most 496 × 240 and moved to the
    origin; the scale is quantised to 0.01 and coordinates to 0.1 so the result is deterministic."""

    kind: Literal["diagram"]
    w: float = Field(description="width of the drawing in board px, at most 496")
    h: float = Field(description="height of the drawing in board px, at most 240")
    scale: float = Field(description="board px per script unit (1 when the drawing has no extent)")
    pts: dict[str, Pair] = Field(description="named points (`pt`), in figure-box coordinates, y up")
    items: dict[str, DiagramItem] = Field(description="item name -> item, in declaration order; an unnamed "
                                                       "label is called label1, label2 … in its order")


# ---- plane2d (v0.8): an exact plane construction. Points, curves and label sides come from the kernel (kernel/plane.py).

PlaneItemKind = Literal["seg", "line", "poly", "circ", "curve", "angle", "sector"]


class PlanePoint(Model):
    """A point of a plane construction (free or built), in figure-box coordinates."""

    x: float = Field(description="board px from the left of the drawing")
    y: float = Field(description="board px from the bottom of the drawing (y up; the client flips)")
    tex: str = Field(description='its name as written on the board, LaTeX: "A", "A_1"')
    side: LabelSide = Field(description="where the name sits relative to the dot, chosen by the kernel among the 8 "
                                        "compass directions (never c) to keep off lines and other names")
    xtex: str = Field(description="LaTeX of the exact x coordinate in maths units (for meas on analytic figures)")
    ytex: str = Field(description="LaTeX of the exact y coordinate in maths units")


class PlaneItem(Model):
    """One drawn object of a plane construction, in figure-box coordinates (board px, origin bottom-left, y up).

    * seg: ``pts`` = [A, B]; ``path`` empty (drawn between the two points)
    * line: ``pts`` = [A, B]; ``path`` = [[start, end]], the line clipped to the drawing
    * poly: ``pts`` = the vertices in order; ``path`` empty (closed polygon through the points)
    * circ: ``pts`` = [centre] when the centre is a named point, else empty; ``path`` = one closed polyline
      (first point repeated at the end); ``r`` = radius in board px
    * curve: ``pts`` empty; ``path`` = the polylines of the zero set inside the drawing
    * angle: ``pts`` = [P, V, Q]; ``path`` empty; ``right`` as declared
    * sector (2026-12, the lateral net of a cone or frustum): ``pts`` = the corners in order (``[P, A, A']`` for a
      sector, ``[A, A', A1', A1]`` for an annular sector); ``path`` = one closed polyline of the outline (first point
      repeated at the end); ``arcs`` = the indices i whose boundary piece pts[i] → pts[i+1] is a circular arc, the
      other pieces are straight (they count as segments, like polygon edges)
    """

    kind: PlaneItemKind
    pts: list[str]
    path: list[list[Pair]]
    r: float | None = Field(description="circ: radius in board px; null for the other kinds")
    right: bool = Field(description="angle: a right-angle square instead of an arc; false for the other kinds")
    label: list[Run] | None = Field(description="label written beside a circ / curve / line (its name or equation; "
                                                "runs, as a diagram label); null = none")
    at: Pair | None = Field(description="anchor of the label; null without label")
    side: LabelSide | None = Field(description="side of the label box relative to at, chosen by the kernel; null without label")
    arcs: list[int] | None = Field(default=None, exclude_if=_absent,
                                   description="sector: indices i of the arc pieces pts[i] -> pts[i+1]; absent for the other kinds")


class PlaneFig(Model):
    """``fig P plane2d`` (v0.8, TEACH §20.3, OPS §19.3). One coordinate system for the whole construction: the maths
    window (every point, the circles and the curve parts inside it, plus a margin) is scaled by one factor into at
    most 520 × 360 board px; the scale is quantised to 0.01 and coordinates to 0.1 so the result is deterministic.
    The client draws what is here; it never constructs a point, intersects or samples anything."""

    kind: Literal["plane2d"]
    w: float = Field(description="width of the drawing in board px, at most 520")
    h: float = Field(description="height of the drawing in board px, at most 360")
    scale: float = Field(description="board px per maths unit")
    window: PlotWindow = Field(description="the maths window the drawing shows (x0..x1 maps to 0..w, y0..y1 to 0..h)")
    axes: bool = Field(description="draw the coordinate axes (the `axes` line)")
    xticks: list[PlotTick] = Field(description="ticks of the x axis in maths units; empty unless axes")
    yticks: list[PlotTick] = Field(description="ticks of the y axis in maths units; empty unless axes")
    pts: dict[str, PlanePoint] = Field(description="every named point, free and built, in declaration order")
    items: dict[str, PlaneItem] = Field(description="item name -> item, in declaration order (PlaneItemDecl.name)")


AnyFig = Annotated[Union[Fig, PlotFig, ChemFig, PedFig, MolFig, CalcFig, LineFig, DiagramFig, PlaneFig],
                   Field(discriminator="kind")]


# ---------------------------------------------------------------- ops

TextRole = Literal["headline", "derive", "remark", "conclusion", "term", "quote"]
"""Role of a ``jot`` line. v0.5 adds ``term`` (a term card: ``runs`` is the term, ``gloss`` its
explanation; a card may sit on the same row as the card before it) and ``quote`` (the student's question
quoted at the top of a live answer; v0.6, never logged)."""
MarkRel = Literal["right", "arc", "parallel", "equal"]
MatStyle = Literal["rule", "ring", "frame", "shade", "bar"]
BoardVet = Literal["ok", "open"]
"""Vet mark of a block on the board (general tier only; docs/V05-ARCH.md §2.4.5): ``ok`` = a small green
tick at the end of the block (已核验), ``open`` = a grey 未核验 tag. A ``bad`` verdict never reaches a lesson."""
VetWhy = Literal["parse", "unbound", "timeout", "text", "needs_check", "premise", "unit", "plot", "model"]
"""Why something is ``open`` (the hover text and the screen reader say it in Chinese, §2.4.5): parse = the
formula could not be read; unbound = a quantity with no value; timeout; text = reasoning in words that cannot
be checked; needs_check = a step may have added a root; premise = the step before could not be checked, this
one only follows from it; unit = its units could not be checked (v0.8: an unknown unit word such as 元 or °C, or an ambiguous letter); plot = the graph's function does
not match the calc block; model = two independent readings of the problem gave different answers."""


class OpBase(Model):
    id: str = Field(description="<utt id>.<n>, n counts from 1 within the utterance")
    at: int = Field(description="character offset of the cue in Utt.say")
    t: int = Field(description="start, ms from the start of the utterance")
    dur: int = Field(description="reveal duration in ms")
    vet: BoardVet | None = Field(
        default=None, exclude_if=_absent,
        description="v0.5 general tier: vet mark of the block this op writes (text, math, tab), or of the "
                    "figure block for the first op that places a figure; absent = no mark (exact tier, "
                    "or a block with nothing to check)")
    vet_why: VetWhy | None = Field(default=None, exclude_if=_absent,
                                   description="v0.5: why the block is open; only with vet = open")


class OpText(OpBase):
    """``jot``: one handwritten line; ``$…$`` parts become math runs."""

    k: Literal["text"]
    role: TextRole
    runs: list[Run]
    tag: str | None = Field(default=None, exclude_if=_absent,
                            description="v0.5 `#tag` of the line (without #), unique in the lesson; "
                                        "line.mark points at it")
    gloss: list[Run] | None = Field(default=None, exclude_if=_absent,
                                    description="v0.5, role term only: the explanation under the term")


class OpMath(OpBase):
    """``eq``: one display formula."""

    k: Literal["math"]
    tex: str
    tag: str | None = Field(default=None, exclude_if=_absent, description="v0.5 `#tag` of the formula (without #)")


TabStyle = Literal["table", "pair"]


class OpTab(OpBase):
    """``tab`` (v0.5): a table the script writes (a kernel-made table is ``fig.grid``). Row 0 is the head
    row. ``table``: a ruled grid, head row shaded; ``pair``: two columns side by side for comparing (甲 | 乙),
    always exactly two cells per row. The frame is drawn first, then the head, then the cells in reading
    order. Column widths are the client's (minimum = the longest unbreakable cell + 16, the rest by amount of
    text, total 520)."""

    k: Literal["tab"]
    rows: list[list[list[Run]]] = Field(description="rows[r][c] is the runs of one cell; every row has the same length")
    style: TabStyle
    tag: str | None = Field(default=None, exclude_if=_absent, description="`#tag` of the table (without #)")


class OpLineMark(OpBase):
    """``mark #tag ~"quote" style := gloss`` (v0.5): emphasis on part of a block already written by ``jot``
    or ``eq``. ``[c0, c1)`` are code-point offsets into the block's source text: for a text block the
    concatenation of its runs' ``s`` (a math run contributes its LaTeX), for a formula its ``tex``. Without a
    quote the range is the whole block. Drawn after the block, in the time of one reveal unit."""

    k: Literal["line.mark"]
    tag: str = Field(description="the `#tag` of the block it marks")
    c0: int
    c1: int
    style: MarkStyle
    gloss: list[Run] | None = Field(default=None, exclude_if=_absent,
                                    description="a short comment written beside the mark; absent = none")


PIC_GEN_MAX = 4  # v0.8: generated pictures per lesson (TEACH §11.4 suggests 4)
PIC_GEN_QUAD = (0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0)  # OpPic.quad of a generated picture: the whole image


class PicGen(Model):
    """A generated illustration (v0.8, script ``pic gen := 一句图注``; OPS §13.3, TEACH §11; optional, off by default).
    Only an illustration: the narration never depends on what the picture shows, and exact geometry or data are
    never drawn this way (use plane2d / plot2d). The card keeps room at the ``w`` : ``h`` aspect from the start, so
    nothing moves when the image arrives; until then, or when it failed, the card shows a placeholder. The corner tag
    「示意插图」 belongs to the card."""

    caption: str = Field(description="the one-sentence caption written under the card (the script's text; the server "
                                     "derives the generation prompt from it, never from anything the student said)")
    n: int = Field(description="1-based number of the generated picture in the lesson, at most PIC_GEN_MAX (4)")
    w: int = Field(description="width of the requested image in px (1024); with h, the aspect the card reserves")
    h: int = Field(description="height of the requested image in px (768)")
    state: Literal["pending", "ready", "failed"] = Field(
        description="pending: not generated (yet): placeholder; ready: img is the picture; failed: generation timed out "
                    "(15 s), was refused or is switched off: the failure card, the lesson goes on")
    img: str | None = Field(description="URL of the image relative to the lesson base URL (PNG / JPEG / WebP, never SVG); "
                                        "null unless ready")


class OpPic(OpBase):
    """``pic D1.q1.fig1`` (v0.5): a picture card cropped from a page of a material (the figure of a
    question). The client crops ``quad`` out of the page image and fits it into the column.

    v0.8 ``pic gen := 一句图注``: ``gen`` is set and the card shows a generated illustration instead; the crop fields
    are then fixed (``material`` "", ``page`` 0, ``quad`` = ``PIC_GEN_QUAD``, the whole image, ``src``
    "gen.<n>") so that a v0.7 page, which does not know ``gen``, still validates the op. A renderer looks at ``gen``
    first."""

    k: Literal["pic"]
    material: str = Field(description="material alias (D1). Not called `mat`: a pic is a board block, not an op of "
                                      "the material panel (the panel takes the ops that have `mat`). "
                                      '"" for a generated picture (v0.8)')
    page: int
    quad: Quad = Field(description="the region of the page to show")
    src: str = Field(description='the anchor block it comes from, relative form: "q1.fig1"; a generated picture: "gen.<n>"')
    gen: PicGen | None = Field(default=None, exclude_if=_absent,
                               description="v0.8: a generated illustration (the crop fields are fixed); absent = a crop")


class PollOpt(Model):
    """One option of a choice poll as the page sees it (script ``opt B {=W.s2} why=…``). Which option is right
    is not here: it is in ``Poll.key``, which never leaves the server."""

    letter: str = Field(description='"A", "B", "C" or "D", in script order')
    tex: str = Field(description="LaTeX of the option's value, no CJK (a slot expanded, or the literal $…$ of the script)")
    spoken: str = Field(description="Chinese reading of the value (the kernel's reading for a slot); the judge "
                                    "and the screen reader use it")


class OpPoll(OpBase):
    """The card of a choice poll on the board (v0.6, §3.4): the stem, then one box per option. Written in the
    first sentence of ``Poll.ask``; the stem takes the first half of ``dur``, the boxes appear one by one in the
    second half, and the options become clickable only when the card is fully written. The result (tick on the
    picked letter if right, cross if wrong) is session state from ``poll.result``, not an op: wiping or
    rewinding never changes it."""

    k: Literal["poll"]
    poll: str = Field(description='id of the poll (Poll.id), e.g. "k2"')
    stem: list[Run] = Field(description="the question written above the boxes")
    opts: list[PollOpt] = Field(description="2–4 options, letters A, B, … in order")


class OpSwap(OpBase):
    """``swap #tag := …`` (v0.6, §4.4): rewrite a block already written by ``jot`` or ``eq``. The block keeps
    its place, its role and its tag; its height is reserved as max(old, new) when the column is laid out, so
    nothing below it moves. At ``t`` the old content fades out in 120 ms and the new content is written in
    ``dur``. Exactly one of ``runs`` (the block is a text line) and ``tex`` (the block is a formula) is set.
    ``vet`` / ``vet_why`` (general tier) are the marks of the new content."""

    k: Literal["swap"]
    tag: str = Field(description="the `#tag` of the block it rewrites (without #)")
    runs: list[Run] | None = Field(default=None, exclude_if=_absent, description="new content of a text block")
    tex: str | None = Field(default=None, exclude_if=_absent, description="new content of a formula block")


class OpWipe(OpBase):
    """``wipe #tag`` (v0.6, §4.4): the block fades out at ``t`` (``dur`` is the fade); its room stays empty
    until the end of the page, so nothing below it moves."""

    k: Literal["wipe"]
    tag: str = Field(description="the `#tag` of the block it removes (without #)")


class OpPage(OpBase):
    """``page`` (v0.6, §4.4): a new board page starts at ``t``; the old page slides away (dragging the clock back
    before ``t`` brings it back). Blocks after it are laid out on the new page. Figures the new page uses are
    pinned again at its top."""

    k: Literal["page"]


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
    """``meas``: a value written next to an entity: a segment of a solid, a point of a graph, an
    individual of a pedigree (under its symbol) or the angle arc of a molecule."""

    k: Literal["fig.meas"]
    fig: str
    ents: list[str]
    tex: str = Field(description="LaTeX of the value shown next to each entity")


class OpFigGrid(OpBase):
    """``grid``: reveal cells of a kernel-made table of a figure (``PlotFig.tables``,
    ``PedFig.tables``). The table is a board block of its own; cells already revealed by an
    earlier op stay."""

    k: Literal["fig.grid"]
    fig: str
    table: str
    cells: list[tuple[int, int]] = Field(description="[row, col] indices into FigTable.rows[row].cells[col]")


class OpFigView(OpBase):
    """Turn the figure (solid3d and mol3d). ``yaw``/``pitch`` are absolute targets, ``spin`` is a relative yaw
    change; all in degrees, eased over ``dur``."""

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
    Union[OpText, OpMath, OpFigShow, OpFigPulse, OpFigMark, OpFigMeas, OpFigGrid, OpFigView, OpMatMark, OpMatView,
          OpTab, OpLineMark, OpPic, OpPoll, OpSwap, OpWipe, OpPage],
    Field(discriminator="k"),
]

# ---------------------------------------------------------------- utterances, stanzas, qa

TimeSpan = Annotated[
    tuple[int, int, int, int],
    Field(description="[c0, c1, t0, t1]: characters [c0,c1) of say are spoken during [t0,t1) ms"),
]


class Utt(Model):
    id: str = Field(description='"<stanza>.u<n>" in stanzas, "qa.<qa id>.u<n>" in qa branches, '
                                '"poll.<poll id>.<group>.u<n>" in polls (group: ask / right / hint / reveal; v0.6)')
    say: str = Field(description="final spoken text: slots expanded, cues removed")
    audio: str | None = Field(description="audio URL relative to the lesson base URL; null = silent")
    dur: int = Field(description="ms; audio length, or the interpolated length when silent")
    timing: Literal["tts", "interp"]
    times: list[TimeSpan]
    ops: list[Op]
    vet: Literal["open"] | None = Field(
        default=None, exclude_if=_absent,
        description="v0.5 general tier: open when the sentence says a number or a property that is only "
                    "backed by open claims (rules G2 / G8); the caption shows a faint dot. Absent = nothing to flag")


class Stanza(Model):
    id: str
    title: str
    utts: list[Utt]
    brief: str | None = Field(default=None, exclude_if=_absent,
                              description="v0.5 one-sentence summary for the scheme rail (script line `brief …`)")


class Qa(Model):
    """Pre-authored answer branch (§9.2). Ids starting with ``_`` are reserved and never matched
    by triggers: ``_fallback`` (required, played when nothing matches) and ``_filler`` (optional,
    each utt is one short filler the client plays right after ``ruling.commit``)."""

    id: str
    triggers: list[str]
    utts: list[Utt]


# ---------------------------------------------------------------- polls (v0.6)

PollKind = Literal["open", "choice"]


def _empty(v: object) -> bool:
    return v is None or v == [] or v == {}


class PollValue(Model):
    """An exact value the judge compares an answer with. Server only (inside ``PollKey``)."""

    kind: str = Field(description='the kernel fact kind of the value: "scalar", "length", "angle", "set", "interval", '
                                  '"points", "count", … (a literal value of the general tier: "scalar", "set" or '
                                  '"interval")')
    exact: str = Field(description='SymPy str() of the exact value: "29", "2*sqrt(6)/3", "{1, 3}", "Interval.open(1, 3)"')
    latex: str = Field(description="board form, no CJK")
    spoken: str = Field(description="Chinese reading")
    deg: bool = Field(default=False, exclude_if=lambda v: not v,
                      description="the value is in degrees (the slot was written {=F.x:deg}); the student may say 度")


class PollKey(Model):
    """The answer of a poll (§3.4). **Server only**: removed from the ``lesson.json`` a page receives, and never
    sent in any message, log line or file name."""

    expect: PollValue = Field(description="the expected answer (choice: the value of the right option)")
    slot: str | None = Field(default=None, exclude_if=_absent,
                             description='"W.a10" when the expectation is a slot; absent for a literal value (general tier)')
    letter: str | None = Field(default=None, exclude_if=_absent, description="choice: the letter of the right option")
    opts: dict[str, PollValue] = Field(default_factory=dict, exclude_if=_empty,
                                       description="choice: the value of every option, by letter")
    why: dict[str, str] = Field(default_factory=dict, exclude_if=_empty,
                                description="choice: why each wrong option is wrong (script `why=`), by letter; no numbers")


class Poll(Model):
    """The tutor asks and waits (script ``poll k1 after=b4 open expect={=W.a10} wait=30``; docs/V05-ARCH.md §3.4).
    After the last sentence of stanza ``after`` the player plays ``ask`` and waits ``wait_ms`` for a ``reply``.
    The server judges and answers ``poll.result``: ``hint`` is played from this lesson, ``right`` / ``reveal``
    arrive inside ``poll.result.utts`` because the page never has them. Sentence ids: ``poll.<id>.<group>.u<n>``.

    In the server's lesson package every field is filled; the page's ``lesson.json`` has ``key``, ``right`` and
    ``reveal`` removed (empty → left out of the JSON). ``ask`` and ``hint`` never contain the answer (rule P2)."""

    id: str = Field(description='"k1"; unique in the lesson')
    after: str = Field(description='id of the stanza the poll follows, "b4"')
    kind: PollKind = Field(description="open: the student says or types a value; choice: the student picks an option "
                                       "(the card OpPoll is in the first ask sentence)")
    wait_ms: int = Field(description="how long the page waits for an answer (script `wait=30` is seconds; 30 s when absent)")
    ask: list[Utt] = Field(description="the question (script `>` lines)")
    hint: list[Utt] = Field(description="played after the first wrong answer or timeout (script `-` lines)")
    opts: list[PollOpt] = Field(default_factory=list, exclude_if=_empty, description="choice only: the options")
    right: list[Utt] = Field(default_factory=list, exclude_if=_empty,
                             description="server only: played when the answer is right (script `+` lines)")
    reveal: list[Utt] = Field(default_factory=list, exclude_if=_empty,
                              description="server only: the answer, after the second wrong answer or timeout "
                                          "(script `=` lines; contains the expected value)")
    key: PollKey | None = Field(default=None, exclude_if=_absent, description="server only: the answer")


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
    tier: Literal["exact", "general"] = Field(
        default="exact", exclude_if=lambda v: v == "exact",
        description="v0.5 teaching tier (script header `tier general`): exact = every computed number is a "
                    "kernel slot, no vet marks; general = literal formulas allowed, every checkable claim vetted "
                    "and marked ok / open. Absent = exact")
    aim: str | None = Field(default=None, exclude_if=_absent,
                            description="v0.5 the core question of the lesson, one sentence (script header `aim …`)")
    polls: list[Poll] = Field(default_factory=list, exclude_if=_empty,
                              description="v0.6 the questions the tutor asks, in the order of their `after` stanzas; "
                                          "absent = none. A page's copy has no key / right / reveal")
    speed: float | None = Field(default=None, exclude_if=_absent,
                                description="v0.6 playback speed this package was voiced and baked for: 1.25 or 1.5 "
                                            "(GET /api/lessons/{id}/speed/{x}); absent = 1. Utterance and op ids are "
                                            "the same in every speed package")


# ---------------------------------------------------------------- prep scheme (v0.5, not part of lesson.json)

SchemeKind = Literal["read", "idea", "solve", "verify", "recap"]


class SchemePoll(Model):
    expect: str = Field(description='slot of the expected answer, "W.a10"')
    kind: Literal["open", "choice"]


class SchemePart(Model):
    """One part of the scheme: becomes stanza ``id`` with this title and brief."""

    id: str = Field(description='stanza id, "b1"')
    title: str = Field(description="at most 16 characters")
    brief: str = Field(description="one-sentence summary")
    kind: SchemeKind = Field(description="read 审题 / idea 思路 / solve 求解 / verify 检验 / recap 小结")
    facts: list[str] = Field(description='slots this part uses, "W.a10"')
    poll: SchemePoll | None = Field(default=None, description="the question asked after this part (v0.6); null = none")


class LessonScheme(Model):
    """The scheme of a model-written lesson (prompt scheme@v1, strict JSON; docs/V05-ARCH.md §3.2). The
    checks that need the fact table (3–6 parts, every fact exists, every ask used, the five kinds of a solve
    problem, a poll's answer not used before it) are done by the prep pipeline, not by this model."""

    aim: str = Field(description="the core question, one sentence")
    parts: list[SchemePart]
    answer: str | None = Field(default=None, description='slot of what the problem asks for, "W.s10"; rule G5 and dual@v1 use it')


# ---------------------------------------------------------------- problem card (prep harness step A, not part of lesson.json)

CardFigure = Literal["solid3d", "plane2d", "plot2d", "chem", "pedigree", "mol3d", "calc", "line1d", "general"]
CardAskKind = Literal["value", "range", "expr", "proof", "judge", "count"]


class CardGiven(Model):
    """A given condition, quoted from the problem."""

    quote: str = Field(description="the condition word for word as in the problem (at most 80 characters)")
    anchor: str | None = Field(default=None, description='anchor line holding the quote, "D1.q1.L2"; null = not given')
    name: str | None = Field(default=None, description='what it fixes, "AB", "a_1", "q"; null for a relation')
    value: str | None = Field(default=None, description='its value as written in the problem, "2"; null for a relation')


class CardPart(Model):
    """One sub-question or option: what it asks and which method family it needs. Never its answer."""

    id: str = Field(description='"1", "(2)", "A": as the problem numbers it; "1" for a single question')
    asks: str = Field(description="what it asks, in a few words (at most 60 characters), no verdict, no result")
    kind: CardAskKind = Field(description="value / range / expr / proof / judge (a true-or-false option) / count")
    methods: list[str] = Field(default_factory=list,
                               description='method families, e.g. "展开图", "二面角" (at most 3, 12 characters each)')


class CardQuantity(Model):
    """A quantity the lesson will name on its own, with its meaning. Two quantities that happen to be equal stay two."""

    name: str = Field(description='"AO", "h_c": as the lesson will say it')
    meaning: str = Field(description='what it is, "正方形 ABCD 对角线的一半" (at most 40 characters), no value')
    part: str | None = Field(default=None, description="the CardPart id that needs it; null = several")


class ProblemCard(Model):
    """The reading aid of the prep harness's step A (prompt analyze@v1, strict JSON; docs/PREP-HARNESS.md §3). A task
    model reads the problem; the prep checks every quote against the problem text, every number in the card against
    the problem's numbers and refuses verdicts; fig and scheme get it as a hint. Never a source of facts: the lesson
    cites only what the kernel computed."""

    givens: list[CardGiven]
    parts: list[CardPart] = Field(description="at least one")
    quantities: list[CardQuantity] = Field(default_factory=list)
    figure: CardFigure = Field(description="the figure to draw: a template kind, calc / line1d, or general (none fits)")
