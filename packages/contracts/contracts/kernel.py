"""Kernel contracts: ``Scene`` (parsed model layer of a ``.bs`` fig block) in,
``KernelResult`` out. MVP-ARCH §4.1, §7 (WP1 / WP2 boundary).

``Call`` keeps the script's structure; leaves are raw strings: a point (``B``), a line (``PC``),
a previously defined name (``phi``) or a scalar expression (``2*pi/3``, ``1/3``, ``a``). The
kernel parses scalar expressions with its own whitelist grammar (never ``eval``/``parse_expr``).
"""

from __future__ import annotations

from typing import Literal, Union

from pydantic import Field

from .common import Model
from .lesson import Fig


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


class FactForm(Model):
    exact: str = Field(description='SymPy str() of the exact value, e.g. "2*sqrt(6)/3"')
    latex: str = Field(description="board form, no CJK")
    spoken: str = Field(description="Chinese reading for TTS")
    float: float


class Fact(FactForm):
    """One ``ask``. For angles the main form is in radians and ``deg`` holds the degree form."""

    name: str
    kind: Literal["length", "angle", "scalar", "area", "volume"]
    expr: str = Field(description="source expression, e.g. dihedral(B, PC, D)")
    deg: FactForm | None = Field(description="angles only: the same value in degrees")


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
    fig: Fig
    pts_exact: dict[str, tuple[str, str, str]] = Field(description="exact coordinates, SymPy str()")
    params: dict[str, float] = Field(description="numeric instance of each param used for fig.pts")
    facts: dict[str, Fact]
    proofs: dict[str, Proof]
    checks: dict[str, CheckResult]
    warnings: list[str]
    elapsed_ms: float
