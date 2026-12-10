"""Kernel contracts: a scene (parsed model layer of a ``.bs`` fig block) in, ``KernelResult``
out. MVP-ARCH §4.1, §7 (WP1 / WP2 boundary); v0.2 kinds: docs/V02-ARCH.md §2; v0.3 kinds:
docs/V03-ARCH.md §2.

One scene class per figure kind, told apart by ``kind``: ``Scene`` (``solid3d``, v0.1; the name is
kept), ``PlotScene`` (``plot2d``), ``ChemScene`` (``chem``), ``PedScene`` (``pedigree``) and
``MolScene`` (``mol3d``); ``AnyScene`` is the union. The result has the same shape for every kind:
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
from .lesson import AnyFig


_Float = float  # FactForm has a field called `float`, which hides the builtin inside that class


class Call(Model):
    """``fn(args…; kw…)``, e.g. ``foot(B, PC)``, ``plane(P,A,C)``, ``square(A,B,C,D; side=2)``."""

    fn: str
    args: list[Union[str, "Call"]]
    kw: dict[str, str] = Field(default_factory=dict)


Term = Union[str, Call]


class SolidSpec(Model):
    """``solid <template> key=value…``. Values: a raw string, a ``Call`` (the base) or a list of
    point names (``top=A1,B1,C1``)."""

    template: Literal["pyramid", "prism", "cube", "cuboid"]
    args: dict[str, Union[str, Call, list[str]]]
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


class CheckDecl(Model):
    name: str = Field(description="name of the ask being checked")
    expr: str = Field(description="expected value as a scalar expression")
    line: int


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
    ``x**3-3*x+1``) or ``let g = deriv(f)`` (``expr`` is the ``Call``)."""

    name: str = Field(description="one lower-case letter plus optional digits")
    var: str = Field(description='the variable, "x" in v0.2')
    expr: Union[str, Call]
    line: int


class SpanDecl(Model):
    """``span [-2, 2]``: the interval a question restricts the function to. ``lo`` / ``hi`` are
    scalar expressions; in later statements the names ``lo`` and ``hi`` stand for them."""

    lo: str
    hi: str
    closed: tuple[bool, bool] = Field(description="[ or ] → true, ( or ) → false")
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


AnyScene = Annotated[Union[Scene, PlotScene, ChemScene, PedScene, MolScene], Field(discriminator="kind")]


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
