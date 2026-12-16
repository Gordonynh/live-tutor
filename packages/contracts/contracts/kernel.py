"""Kernel contracts: a scene (parsed model layer of a ``.bs`` fig block) in, ``KernelResult``
out. MVP-ARCH §4.1, §7 (WP1 / WP2 boundary); v0.2 kinds: docs/V02-ARCH.md §2; v0.3 kinds:
docs/V03-ARCH.md §2; v0.5 kinds and the vet layer: docs/V05-ARCH.md §2.3, §2.4; v0.8 (handoff
docs/handoff/V08-0.md): ``PlaneScene`` (``plane2d``), the plot2d slider (``PlotScene.sliders``) and units on
calc ``let`` / ``var`` / ``check`` lines; v1.1 (handoff docs/handoff/V11-0.md): ``PlaneScene.flat`` (``FlatDecl``), the
plane statement of live answers that lays points of a solid figure flat (docs/V11-ARCH.md §3.4).

One scene class per figure kind, told apart by ``kind``: ``Scene`` (``solid3d``, v0.1; the name is
kept), ``PlotScene`` (``plot2d``), ``ChemScene`` (``chem``), ``PedScene`` (``pedigree``),
``MolScene`` (``mol3d``), from v0.5 ``CalcScene`` (``calc``), ``LineScene`` (``line1d``) and
``DiagramScene`` (``diagram``), and from v0.8 ``PlaneScene`` (``plane2d``); ``AnyScene`` is the union. The result has the same shape for every kind:
a figure, facts (every ``ask`` and, per kind, the things a script may name: species and elements
for chem and mol3d, individuals for pedigree), proofs and checks.

``Call`` keeps the script's structure; leaves are raw strings: a point (``B``), a line (``PC``),
a previously defined name (``phi``) or a scalar expression (``2*pi/3``, ``1/3``, ``a``). The
kernel parses scalar expressions with its own whitelist grammar (never ``eval``/``parse_expr``).
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model
from .lesson import AnyFig, BoardVet, PlaneItemKind, VetWhy


_Float = float  # FactForm has a field called `float`, which hides the builtin inside that class


class Call(Model):
    """``fn(args…; kw…)``, e.g. ``foot(B, PC)``, ``plane(P,A,C)``, ``square(A,B,C,D; side=2)``."""

    fn: str
    args: list[Union[str, "Call"]]
    kw: dict[str, str] = Field(default_factory=dict)


Term = Union[str, Call]


class SolidSpec(Model):
    """``solid <template> key=value…``. Values: a raw string, a ``Call`` (the base) or a list of
    point names (``top=A1,B1,C1``). 2026-12, solids of revolution: ``base=circle(O; r=1)``, ``top=O1`` /
    ``top=circle(O1; r=1)``, and the points on the rims ``rim=A(0),B(180)`` / ``rim2=A1(0)``, each a ``Call`` whose
    ``fn`` is the point name and whose one argument is its angle in degrees (counter-clockwise seen from above)."""

    template: Literal["pyramid", "prism", "cube", "cuboid", "bipyramid", "cylinder", "cone", "frustum"]
    args: dict[str, Union[str, Call, list[Union[str, Call]]]]
    line: int = Field(description="1-based source line, for diagnostics")


class ParamDecl(Model):
    name: str
    cond: str | None = Field(description='e.g. "> 0"')
    line: int


class LetDecl(Model):
    name: str
    expr: Call
    line: int


class AskDecl(Model):
    name: str
    expr: Call
    line: int


class ProveDecl(Model):
    name: str
    expr: Call
    line: int


def _absent(v: object) -> bool:
    """``exclude_if`` of fields added after v0.7: a field at its default is left out of the JSON, so a scene of
    an older script keeps its exact bytes (scene JSON is part of the kernel and vet cache keys)."""
    return v is None or v == []


class CheckDecl(Model):
    name: str = Field(description="name of the ask being checked")
    expr: str = Field(description="expected value as a scalar expression")
    line: int
    unit: str | None = Field(default=None, exclude_if=_absent,
                             description='v0.8, calc only: the unit written after the value (check v == 20 m/s → "m/s"), '
                                         "in the normal form of ConstDecl.unit; absent = a pure number")


class Scene(Model):
    name: str = Field(description="figure name, e.g. F")
    kind: Literal["solid3d"]
    solid: SolidSpec
    params: list[ParamDecl]
    lets: list[LetDecl]
    segs: list[str]
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


# ---------------------------------------------------------------- plot2d scene (v0.2)


class FuncDecl(Model):
    """``func f(x) = x^3 - 3*x + 1`` (``expr`` is the scalar expression, written back as
    ``x**3-3*x+1``) or ``let g = deriv(f)`` (``expr`` is the ``Call``). In a calc block (v0.5):
    ``func a(n) = 2 + 3*(n - 1)``, always a scalar expression."""

    name: str = Field(description="plot2d: one lower-case letter plus optional digits; calc: one letter of either case plus optional digits")
    var: str = Field(description='the variable: "x" in plot2d; in calc the name written in the brackets (n)')
    expr: Union[str, Call]
    line: int


class SpanDecl(Model):
    """``span [-2, 2]``: the interval a question restricts the function to. ``lo`` / ``hi`` are
    scalar expressions; in later statements the names ``lo`` and ``hi`` stand for them."""

    lo: str
    hi: str
    closed: tuple[bool, bool] = Field(description="[ or ] → true, ( or ) → false")
    line: int


class SliderDecl(Model):
    """``param a in [-2, 2] step 0.5 = 1`` in a plot2d block (v0.8, docs/V05-ARCH.md §2.3 滑块; glossary
    ``slider``): a parameter the student can change with a slider on the page. The function bodies may use
    ``name``; the kernel evaluates every fact, point, piece and table at ``default`` only (the narration's numbers
    are slots at the default value) and samples each curve that uses the parameter once per value
    ``lo, lo+step, …, hi`` into ``PlotCurve.family``. At most 41 values: more is a ``KernelError`` that asks for a
    larger step. ``lo`` / ``hi`` / ``step`` / ``default`` are scalar expressions; ``default`` must be one of the
    values (the kernel checks)."""

    name: str = Field(description="one lower-case letter plus optional digits, not x / e and not a function name")
    lo: str = Field(description="smallest value, scalar expression")
    hi: str = Field(description="largest value, scalar expression; lo < hi")
    step: str = Field(description="distance between two values, scalar expression > 0")
    default: str | None = Field(default=None, exclude_if=_absent,
                                description="the value the lesson is taught at (`= <value>` at the end of the line); "
                                            "absent = lo")
    line: int


class PlotScene(Model):
    """Statements are evaluated in source order (``line``): a ``let`` may use an earlier ``ask``."""

    name: str = Field(description="figure name, e.g. G")
    kind: Literal["plot2d"]
    funcs: list[FuncDecl] = Field(description="`func` statements and function-valued `let`s (deriv)")
    span: SpanDecl | None
    lets: list[LetDecl] = Field(description="point-valued lets: at(f, <scalar>)")
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]
    sliders: list[SliderDecl] = Field(default_factory=list, exclude_if=_absent,
                                      description="v0.8 `param … in […] step …` lines; at most one per figure; "
                                                  "absent = none")


# ---------------------------------------------------------------- chem scene (v0.2)


class SpeciesDecl(Model):
    formula: str = Field(description='as written, mhchem style: "KMnO4", "Ca(OH)2", "MnO4^-", "Fe^3+"')
    tag: str | None = Field(description='annotation in parentheses after the formula: "浓", "稀", "aq" …')
    state: Literal["gas", "ppt"] | None = Field(description="trailing ^ (gas) or v (precipitate)")


class RxnDecl(Model):
    """``rxn KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O``: the unbalanced skeleton."""

    lhs: list[SpeciesDecl]
    rhs: list[SpeciesDecl]
    arrow: Literal["->", "=", "<=>"]
    line: int


class ChemScene(Model):
    name: str = Field(description="figure name, e.g. R")
    kind: Literal["chem"]
    rxn: RxnDecl
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


# ---------------------------------------------------------------- pedigree scene (v0.3)


class IndDecl(Model):
    """``ind II2 male normal of=I1,I2``: one individual of a pedigree. The id is the generation
    in Roman numerals plus the number within it (``I1``, ``II3``, ``III1``)."""

    id: str = Field(description='generation numeral + number within the generation: "II2"')
    sex: Literal["male", "female", "unknown"]
    pheno: Literal["normal", "affected", "unknown"] = Field(description="unknown: the individual the problem asks about")
    parents: tuple[str, str] | None = Field(description="of=<id>,<id> as written; null for a founder or someone who married in")
    geno: str | None = Field(description='geno=<genotype>: a genotype the problem states, e.g. "Aa", "XAXa"')
    carrier: bool | None = Field(description="carrier=no → false (carries no disease allele), carrier=yes → true; null when not stated")
    line: int


class MateDecl(Model):
    """``mate II2 II3``: a couple without listed children (couples with children follow from ``of=``)."""

    a: str
    b: str
    line: int


class ModeDecl(Model):
    """``mode AR``: the inheritance mode the problem text states."""

    mode: Literal["AD", "AR", "XD", "XR", "Y"]
    line: int


class PedScene(Model):
    """Statements are evaluated in source order (``line``), like plot2d."""

    name: str = Field(description="figure name, e.g. G")
    kind: Literal["pedigree"]
    alleles: tuple[str, str] = Field(description='letters of the dominant and the recessive allele; ["A", "a"] unless `gene` says otherwise')
    inds: list[IndDecl]
    mates: list[MateDecl]
    mode: ModeDecl | None = Field(description="the stated mode; null = the kernel must be able to infer a unique one")
    lets: list[LetDecl] = Field(description="cross tables: let <name> = cross(<genotype>, <genotype>)")
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


# ---------------------------------------------------------------- mol3d scene (v0.3)


class MolDecl(Model):
    """``mol NH3``: one molecule or ion AXn with a single central atom and n identical atoms
    around it, written like a chem species (``CH4``, ``NH4^+``, ``SO4^2-``)."""

    formula: str
    line: int


class MolScene(Model):
    name: str = Field(description="figure name, e.g. M")
    kind: Literal["mol3d"]
    mols: list[MolDecl] = Field(description="shown side by side in this order")
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


# ---------------------------------------------------------------- calc scene (v0.5)


class VarDecl(Model):
    """``var n int > 0``: an unknown and its domain. real = any real number, int = integers, pos = x > 0,
    nonneg = x >= 0; ``cond`` narrows it further."""

    name: str = Field(description="one lower-case letter plus optional digits (not e)")
    domain: Literal["real", "int", "pos", "nonneg"]
    cond: str | None = Field(description='e.g. "> 0"; null = none')
    line: int
    unit: str | None = Field(default=None, exclude_if=_absent,
                             description='v0.8: the unit of the unknown (var t pos s → "s"; var t pos > 0 s → cond "> 0", '
                                         "unit \"s\"), normal form as ConstDecl.unit; absent = a pure number")


class ConstDecl(Model):
    """``let a1 = 2``: a named constant of a calc block (a scalar expression over literal numbers and
    earlier names; a literal number must appear in the problem text, rule 2)."""

    name: str
    expr: str = Field(description="scalar expression, written back: 2, 1/3, sqrt(2), a1+d")
    line: int
    unit: str | None = Field(
        default=None, exclude_if=_absent,
        description='v0.8: the unit written after the value (let v0 = 20 m/s → expr "20", unit "m/s"). Normal form: unit '
                    'words of boardscript.parser.UNIT_WORDS joined by "*" and "/", left to right, each with an optional '
                    'integer power "^n" (m/s^2, kg*m/s^2, km/h, g/mol); no spaces, no brackets. The kernel '
                    "(kernel/calc_units.py) turns it into a sympy.physics.units quantity; absent = a pure number")


class CalcScene(Model):
    """``fig W calc`` (docs/V05-ARCH.md §2.3.1). Statements are evaluated in source order (``line``).

    ``asks``: ``Call.fn`` is one of the top-level operators (value solve roots factored expand simplify sum
    prod limit deriv integral interval); a right side that is not such a call is stored as
    ``Call(fn="value", args=[<expression>])`` (``ask p = choose(5,2)/2^5``). The arguments are strings in the
    calc expression syntax: scalar expressions over the block's names, calls of the block's ``func``s, the
    functions of ``CALC_FNS`` and, inside ``solve`` / ``roots`` / ``holds``, the relations eq lt le gt ge
    any all (``solve(eq(x**2-4*x+3,0),x)``). ``proves``: ``Call(fn="holds", args=[<relation>])``.
    ``checks``: ``expr`` is a scalar expression. The kernel parses all of them with its own whitelist grammar."""

    name: str = Field(description="figure name, e.g. W")
    kind: Literal["calc"]
    vars: list[VarDecl]
    funcs: list[FuncDecl]
    lets: list[ConstDecl]
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


# ---------------------------------------------------------------- line1d scene (v0.5)


class LineSetDecl(Model):
    """A set on the number line: ``from W.s`` (the interval / finite-set fact ``s`` of calc block ``W``;
    the set is called ``s``) or ``span [-2, 5]`` (literal ends; the set is called ``span``)."""

    name: str
    src: str | None = Field(description='from: the fact, "W.s"; null for span')
    lo: str | None = Field(description='span: left end, scalar expression or "-inf"; null for from')
    hi: str | None = Field(description='span: right end, scalar expression or "inf"; null for from')
    closed: tuple[bool, bool] | None = Field(description="span: [ or ] → true; null for from")
    line: int


class LinePtDecl(Model):
    """``pt A = W.r:1`` (the 1st value of the finite-set fact ``r``), ``pt A = W.a10`` (a scalar fact) or
    ``pt A = 3`` (a literal)."""

    name: str = Field(description="one capital letter plus optional digits")
    src: str | None = Field(description='the fact, "W.r"; null for a literal')
    index: int | None = Field(description="1-based position in a finite set fact (values ascending); null otherwise")
    expr: str | None = Field(description="the literal as a scalar expression; null when src is set")
    line: int


class LineScene(Model):
    """``fig N line1d`` (docs/V05-ARCH.md §2.3.2). The parser leaves ``given`` empty; before calling
    ``KernelPort.evaluate`` the compiler puts in every fact the scene names (``from`` / ``pt``), keyed
    ``"W.s"``, taken from the results of the earlier figures. The kernel reads only ``given``."""

    name: str = Field(description="figure name, e.g. N")
    kind: Literal["line1d"]
    sets: list[LineSetDecl]
    pts: list[LinePtDecl]
    given: dict[str, "Fact"] = Field(default_factory=dict,
                                     description='facts of other figures this scene names, "W.s" -> fact; filled by the compiler')


# ---------------------------------------------------------------- diagram scene (v0.5)


class DiagramPtDecl(Model):
    """``pt A (0, 1.5)``: a named point of a diagram."""

    name: str = Field(description="one capital letter plus optional digits")
    at: tuple[float, float]
    line: int


class DiagramItemDecl(Model):
    """One drawing statement of a diagram, in script units (any scale, y up). ``pts`` entries are a
    literal ``[x, y]`` or the name of a ``pt`` declared before:

    * ``box car (0,0) (4,2) "小车"`` / ``oval w1 (0.5,-0.4) (1.3,0.4)``: two opposite corners
    * ``line ground (-1,0) (9,0)`` / ``arrow f (4,1) (7,1) "$F$"``: start, end
    * ``poly roof A B C …``: three or more vertices
    * ``arc a O 2 0 90``: centre, then ``r`` and ``deg`` (start, end in degrees, counter-clockwise)
    * ``angle th B A C [right]``: three point names, the angle at the middle one
    * ``label "光滑水平面" at (4,-0.6)`` / ``label tip "…" at A``: anchor; unnamed labels are called
      label1, label2 … in their order

    Every kind but label may end with a quoted label text."""

    name: str
    kind: Literal["box", "oval", "line", "arrow", "poly", "arc", "angle", "label"]
    pts: list[Union[str, tuple[float, float]]]
    r: float | None = Field(description="arc: radius; null for the other kinds")
    deg: tuple[float, float] | None = Field(description="arc: start and end angle in degrees; null for the other kinds")
    right: bool = Field(description="angle: drawn as a right angle")
    label: str | None = Field(description="text as written (may hold $…$); null = none")
    line: int


class DiagramScene(Model):
    """``fig S diagram`` (docs/V05-ARCH.md §2.3.3). Coordinates are layout numbers, never spoken; the
    kernel normalises the whole drawing at once (``DiagramFig``). A diagram has no facts and no proofs."""

    name: str = Field(description="figure name, e.g. S")
    kind: Literal["diagram"]
    pts: list[DiagramPtDecl]
    items: list[DiagramItemDecl]


# ---------------------------------------------------------------- plane2d scene (v0.8)


class PlanePtDecl(Model):
    """``pt A (0, 0)``: a free point of a plane construction. Only free points have coordinates; every other point
    is built from them (``let M = mid(B, C)``). The coordinates are exact scalar expressions (``2``, ``sqrt(3)``,
    ``a`` for an earlier ask); rule 2 applies to their numbers as to the numbers of a ``solid`` line."""

    name: str = Field(description="one capital letter plus optional digits")
    at: tuple[str, str] = Field(description="[x, y], scalar expressions, maths coordinates (y up)")
    line: int


class PlaneItemDecl(Model):
    """One drawn object of a plane construction (v0.8, docs/V05-ARCH.md §2.3 精确平面构图):

    * ``seg AB AH``: one item per segment, named by its two points (``AB``)
    * ``line AB``: the whole line through A and B, clipped to the window; named ``AB`` like a segment (one item per
      name: a figure cannot have both ``seg AB`` and ``line AB``)
    * ``tri ABC`` / ``poly ABCD``: a closed polygon, named by its vertex run (``ABC``); its edges count as segments
      (``AB``, ``BC``, ``CA``) for entities, measures and relations
    * ``circ c1 = circle(O, A)`` (centre, a point on it), ``circle(O; r=2)`` (centre, radius), ``circle(A, B, C)``
      (through three points): ``expr`` is that call
    * ``curve k = implicit(x^2/4 + y^2 - 1)``: the zero set of an expression in x and y (marching squares, 200 × 200);
      ``expr`` is ``implicit(<expr>)``
    * ``angle th B A C [right]``: the mark of the angle at the middle point (an arc, or a small square when
      ``right``; the compiler asks the kernel to confirm a right angle, rule 3)"""

    name: str = Field(description="seg / line: the two point names run together; poly: the vertex run; "
                                  "circ / curve / angle: a lower-case name")
    kind: PlaneItemKind
    pts: list[str] = Field(description="seg / line: [A, B]; poly: the vertices in order (3+); angle: [P, V, Q]; "
                                       "circ / curve: empty")
    expr: Call | None = Field(description="circ: circle(…); curve: implicit(<expression in x and y>); null otherwise")
    right: bool = Field(description="angle: drawn and checked as a right angle; false for the other kinds")
    line: int


class NetDecl(Model):
    """``net F EBC ECD [h=sqrt(2)]`` in a ``fig N plane2d`` block (2026-12, 展开图): the faces of the solid figure ``F``
    unfolded into one plane, a chain of two or more faces where each face shares an edge with the one before it. The
    first face keeps its vertex names; each later face is turned about the edge it shares with the face before it into
    the plane, and every vertex it brings is a moved copy named with a prime (``D'``; a name already taken gets
    another prime, ``A''``). The kernel lays the faces out from the solid's exact edge lengths (an isometry of each
    face; the first shared edge upright, the end with the larger z on top, the first face on its left) and adds one
    ``poly`` item per face, named by its 2D vertex run (``EBC``, ``ECD'``).

    The parser fills ``solid``, ``faces``, ``given`` and ``line``; before calling the kernel the compiler checks the
    chain against the solid's faces and fills ``names`` (the 2D names, face by face, same order as ``faces``) and
    ``coords`` (the solid's exact coordinates of every vertex of the chain, SymPy ``str()``, with the solid's ``param``
    names left as symbols). ``given`` binds those params to exact scalar expressions (a fact of an earlier figure is
    folded to its exact value by the compiler); a param the coordinates use must be given."""

    solid: str = Field(description="name of the solid3d figure the faces belong to, e.g. F")
    faces: list[list[str]] = Field(description="the faces of the chain in unfolding order, vertex names as written: "
                                               '[["E","B","C"], ["E","C","D"]]')
    given: dict[str, str] = Field(default_factory=dict, description='param -> exact scalar expression: {"h": "sqrt(2)"}')
    names: list[list[str]] = Field(default_factory=list,
                                   description='2D vertex names per face, filled by the compiler: [["E","B","C"], ["E","C","D\'"]]')
    coords: dict[str, tuple[str, str, str]] = Field(default_factory=dict,
                                                    description="exact 3D coordinates of the chain's vertices, filled by the compiler")
    cut: list[str] = Field(default_factory=list, exclude_if=_absent,
                           description='2026-12, lateral net of a round solid (net F side PA): the generatrix cut open, '
                                       '[apex, rim point] or [base rim point, top rim point]; faces is then empty')
    laps: int | None = Field(default=None, exclude_if=_absent,
                             description="lateral net: how many copies of the lateral surface side by side (laps=2: a "
                                         "string wound twice round a cylinder); absent = 1")
    axis: list[str] = Field(default_factory=list, exclude_if=_absent,
                            description="lateral net, filled by the compiler: [base centre, top centre or apex] and the "
                                        "round solid's kind, e.g. [\"O\", \"P\", \"cone\"]")
    line: int


class FlatDecl(Model):
    """``flat F BDE [O …] [h=sqrt(2)]`` (v1.1, docs/V11-ARCH.md §3.4): the first statement of a ``fig Y plane2d`` block
    drawn in a live answer, never in a prepared script. The points of the solid figure ``F`` laid flat in their true
    shape: ``poly`` is a polygon of three or more of F's points, in order, coplanar and not collinear; ``extra`` are
    single points in the same plane, drawn as points. The kernel maps them by an isometry computed from F's exact
    coordinates (``poly[0]`` at the origin, ``poly[1]`` on the positive x axis, ``poly[2]`` in the upper half plane), so
    lengths and angles equal those of the solid. The polygon is one ``poly`` item named by its vertex run (``BDE``);
    its edges count as segments. A scene with ``flat`` has no ``pts``, no ``axes`` and no ``net``.

    The parser fills ``solid``, ``poly``, ``extra``, ``given`` and ``line``; before calling the kernel the compiler
    checks the points against the solid (``plane.flat_pts``) and fills ``coords`` (the solid's exact coordinates of
    every point of ``poly`` and ``extra``, SymPy ``str()``, the solid's ``param`` names left as symbols), as for
    ``NetDecl``. ``given`` binds those params to exact scalar expressions; a param the coordinates use must be given."""

    solid: str = Field(description="name of the solid3d figure the points belong to, e.g. F")
    poly: list[str] = Field(description='the polygon\'s vertices in order, at least three: ["B", "D", "E"]')
    extra: list[str] = Field(default_factory=list, description='single points in the polygon\'s plane: ["O"]')
    given: dict[str, str] = Field(default_factory=dict, description='param -> exact scalar expression: {"h": "sqrt(2)"}')
    coords: dict[str, tuple[str, str, str]] = Field(default_factory=dict,
                                                    description="exact 3D coordinates of every point of poly and extra, "
                                                                "filled by the compiler")
    line: int


class PlaneScene(Model):
    """``fig P plane2d`` (v0.8; TEACH §20.3, OPS §19.3 as adapted in docs/V05-ARCH.md §2.3): an exact plane
    construction. Statements are evaluated in source order (``line``): a ``let`` may use a circle declared above it
    and a circle may go through a point built above it. Points: ``pts`` (free) and ``lets`` (built:
    ``mid(P, Q)``, ``foot(P, AB)``, ``meet(AB, CD)``, ``meet(c1, AB; pick=1)`` / ``meet(c1, c2; other=P)``,
    ``divide(A, B; t=1/3)``, ``touch(c1, P; pick=1)``; lines are written as two point names run together).
    ``asks``: ``len ang dist area slope radius xof yof cos sin tan val``; ``proves``: ``perp parallel eq
    collinear concyclic on tangent``. The kernel (kernel/plane.py) reads everything with its own whitelist."""

    name: str = Field(description="figure name, e.g. P")
    kind: Literal["plane2d"]
    axes: bool = Field(default=False, description="an `axes` line: draw the coordinate axes (analytic geometry)")
    pts: list[PlanePtDecl]
    lets: list[LetDecl] = Field(description="built points: let <Point> = <constructor>(…)")
    items: list[PlaneItemDecl]
    net: NetDecl | None = Field(default=None, exclude_if=_absent,
                                description="2026-12: an unfolded chain of faces of a solid figure (its vertices are free "
                                            "points, its faces poly items); absent = none")
    flat: FlatDecl | None = Field(default=None, exclude_if=_absent,
                                  description="v1.1, live answers only: points of a solid figure laid flat in their true "
                                              "shape (the scene's only points besides built ones); absent = none, and a "
                                              "scene without it keeps its exact bytes")
    asks: list[AskDecl]
    proves: list[ProveDecl]
    checks: list[CheckDecl]


AnyScene = Annotated[Union[Scene, PlotScene, ChemScene, PedScene, MolScene, CalcScene, LineScene, DiagramScene,
                           PlaneScene],
                     Field(discriminator="kind")]


# ---------------------------------------------------------------- results


class FactForm(Model):
    exact: str = Field(description='SymPy str() of the exact value, e.g. "2*sqrt(6)/3"')
    latex: str = Field(description="board form, no CJK")
    spoken: str = Field(description="Chinese reading for TTS")
    float: _Float | None = Field(description="numeric value; null for facts that are not one number")


FactKind = Literal[
    "length", "angle", "scalar", "area", "volume",  # solid3d (v0.1); scalar is shared
    "expr", "interval", "points",  # plot2d: an expression in x, interval(s), a finite set of x values
    "count", "oxstate", "species", "element", "equation",  # chem (count is shared with plot2d)
    "individual", "genotype",  # pedigree: a person of the chart; a genotype or a genotype distribution
    "bondangle", "hybrid",  # mol3d: a bond angle in degrees; a hybridisation (sp, sp2, sp3 …)
    "set", "truth",  # calc (v0.5, with scalar / expr / interval): a finite solution set; true or false
]


class Fact(FactForm):
    """One ``ask`` (chem and mol3d also list every species and element under its id / symbol,
    pedigree every individual under its id). For angles the main form is in radians and ``deg``
    holds the degree form; a ``bondangle`` is in degrees and has no ``deg``. ``float`` is null for
    the kinds expr, interval, points, species, element, equation, individual, genotype and hybrid.

    ``source`` tells a computed value from a looked-up one: null (left out of the JSON) means the
    kernel derived the value; a string names the reviewed data table entry it was read from
    (v0.3: measured bond angles), so a lesson can say where the number comes from."""

    name: str
    kind: FactKind
    expr: str = Field(description="source expression, e.g. dihedral(B, PC, D)")
    deg: FactForm | None = Field(description="angles only: the same value in degrees")
    source: str | None = Field(default=None, exclude_if=lambda v: v is None,
                               description="where a looked-up value comes from; absent for values the kernel computed")
    bind: str | None = Field(default=None, exclude_if=lambda v: v is None,
                             description="v0.5: the LaTeX name the board writes this quantity under (BE for F.be), "
                                         "so the vet layer can bind it in a literal formula; absent = none")
    vet: BoardVet | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.5 general tier: open when the value cannot be trusted as a reading of the problem "
                    "(the answer of a calc block whose dual reading differed); absent = checked by construction")
    vet_why: VetWhy | None = Field(
        default=None, exclude_if=lambda v: v is None, description="v0.5: why the fact is open (model)")
    unit: str | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.8 calc with units: the unit of the value, normal form as ConstDecl.unit (m/s); exact / latex / "
                    "spoken / float are the magnitude in that unit, the unit is written by the script itself. "
                    "Absent = a pure number")


class Proof(Model):
    """One ``prove``: three-valued verdict plus its readings."""

    name: str
    expr: str
    status: Literal["proved", "refuted", "unknown"]
    spoken: str = Field(description='e.g. "BD 垂直于平面 PAC"')
    board: str = Field(description="jot source with $…$ math, e.g. $BD\\perp$ 平面 $PAC$")


class CheckResult(Model):
    name: str
    expected: str
    got: str
    ok: bool


class KernelResult(Model):
    name: str = Field(description="figure name")
    fig: AnyFig
    pts_exact: dict[str, Union[tuple[str, str, str], tuple[str, str]]] = Field(
        description="exact coordinates, SymPy str(): [x,y,z] for solid3d, [x,y] for plot2d, empty for the other kinds")
    params: dict[str, float] = Field(description="numeric instance of each param used for fig.pts")
    facts: dict[str, Fact]
    proofs: dict[str, Proof]
    checks: dict[str, CheckResult]
    warnings: list[str]
    elapsed_ms: float


LineScene.model_rebuild()


# ---------------------------------------------------------------- vet layer (v0.5, docs/V05-ARCH.md §2.4)

VetState = Literal["ok", "open", "bad"]
"""Verdict of the vet layer: ok = checked (已核验); open = could not be checked (未核验); bad = shown to be
wrong. ``bad`` exists only during prep and repair; it never reaches a lesson (``BoardVet`` is ok / open)."""


class VetBasis(Model):
    """What a lesson's claims are checked against (§2.4.1). Built by the compiler once per lesson (and once
    per live answer). The kernel derives its symbol bindings from ``scenes`` and ``facts`` itself
    (``kernel/vet/binds.py``: calc ``let a1`` binds a_1 / a_{1} / a1, ``func a(n)`` binds a_n / a_{n} / a(n)
    and turns a_{10} into a(10), ``f'(x)`` is deriv(f), a fact with ``bind`` binds that name); ``binds``
    only adds what the compiler knows and the kernel cannot see. The fingerprint of the basis is part of the
    vet cache key."""

    problem: str = Field(description="the problem text as the lesson knows it (material text, anchor lines joined by newlines)")
    numbers: list[str] = Field(description='the numbers of the problem text, as the compiler folds them for rule 2: "2", "0.25", "10"')
    scenes: list[AnyScene] = Field(description="every fig block of the lesson, in script order (domains from calc `var`, relations of `ask` / `prove` / `check`)")
    facts: dict[str, Fact] = Field(description='every fact of every figure, keyed "<fig>.<fact>": "W.a10", "F.be"')
    binds: dict[str, str] = Field(default_factory=dict,
                                  description='extra bindings: LaTeX name as written ("a_n", "BE", "S_{10}") -> fact key "W.a10" '
                                              'or a calc name; empty in the usual case')


ClaimKind = Literal["rel", "set", "func"]


class Claim(Model):
    """One checkable statement the compiler collected (§2.4.2). Kinds:

    * ``rel``: a relation or a chain of relations in LaTeX (``a_{10}=2+9\\times 3=29``, ``1<x<3``,
      ``x^2-4x+3=(x-1)(x-3)``). ``parts`` holds one piece, or several that the board joined with 或 / 且
      (``join`` = any / all: ``x=1`` 或 ``x=3``). The kernel cuts each piece at its top-level relation symbols
      itself and parses every side on its own. A continued ``eq`` (``=3n-1``) arrives with the last side of the
      line before already put in front.
    * ``set``: an interval or a finite set in LaTeX (``[-2,5]``, ``(-\\infty,1)\\cup(3,+\\infty)``,
      ``\\{1,3\\}``), compared for equality with the fact ``ref`` (a literal ``span`` of a line1d); no
      ``ref`` → open, why unbound.
    * ``func``: a plot2d function body in the kernel's expression syntax (``FuncDecl.expr``,
      ``x**3-3*x+1``), compared with the calc function ``ref`` ("W.f"): identical → ok, otherwise open, why plot.

    ``prev`` links the steps of one derivation (an ``eq`` chain, §2.4.4): the kernel judges whether this
    claim is equivalent to the claim ``prev`` names, and anchors the chain on the basis (premise).

    ``when`` (2026-12-13): conditions the relation is stated under. The kernel reads them as a range of one unknown and
    checks the relation for all of it; a conditional claim anchors no chain step after it."""

    id: str = Field(description="chosen by the compiler, unique within one vet call; the verdict echoes it")
    line: int = Field(description="1-based source line, for the diagnostic")
    kind: ClaimKind
    parts: list[str] = Field(description="rel: one or more LaTeX pieces; set: one LaTeX set; func: one expression")
    join: Literal["any", "all"] = Field(default="all", description="rel with several parts: 或 (any) or 且 (all)")
    prev: str | None = Field(default=None, description="id of the previous step of the same derivation, earlier in the "
                                                       "list; null = head of a chain or a standalone line")
    ref: str | None = Field(default=None, description='set / func: the fact or calc function compared with, "W.s", "W.f"')
    when: list[str] = Field(default_factory=list, exclude_if=lambda v: not v,
                            description='rel, 2026-12-13: the conditions the board states the relation under (「$n\\ge2$ 时 $a_n=…$」, '
                                        '「$a_n=…\\ (n\\geq2)$」), LaTeX, all of them hold; the relation is checked for every value '
                                        'of the condition\'s one unknown, the condition itself is neither a claim nor a given')


class VetVerdict(Model):
    """The kernel's verdict on one claim (§2.4.4). ``open`` always has a ``why``; ``bad`` always has a
    ``counter``; a timeout is open, never bad."""

    claim: str = Field(description="Claim.id")
    state: VetState
    why: VetWhy | None = Field(
        default=None, description="open only")
    counter: str | None = Field(default=None,
                                description='bad only: Chinese, no LaTeX, for the repair diagnostic: "x=2 时左边 -1，右边 -5", '
                                            '"左边等于 12，右边等于 13", "丢掉了解 x=3"')
    sides: list[str] = Field(default_factory=list,
                             description='rel: the exact value of every side that has one, SymPy str() ("29", "1/4", '
                                         '"2*sqrt(6)/3"), in order; the compiler uses them for rule G2 and block rule 1')
