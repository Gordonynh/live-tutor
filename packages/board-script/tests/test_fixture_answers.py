"""The statements the hand-written lessons make in words (fixtures/scripts), checked with the real
kernel. Slots (``{=F.x}``, ``{?F.c}``) and relation marks are checked by the compiler already;
this covers what a sentence says outside a slot, in the lecture and in every qa branch."""

from __future__ import annotations

import pytest
import sympy as sp

from boardscript import parse
from contracts import Call

kernel = pytest.importorskip("kernel")


def solve(source: str, extra: str):
    """Kernel result of the script's figure with more ``ask`` lines, and a ``holds`` for it."""
    head = source[: source.index("\nstanza ")].rstrip()
    scene = parse(head + "\n" + extra).scenes[0]
    k = kernel.Kernel()
    res = k.evaluate(scene)
    value = lambda name: sp.sympify(res.facts[name].exact)  # noqa: E731
    holds = lambda fn, *args: k.holds(scene, Call(fn=fn, args=list(args)))  # noqa: E731
    return res, value, holds


def length(a: str, b: str) -> Call:
    return Call(fn="len", args=[a, b])


def unit_cos(u, v):
    return sp.simplify(u.dot(v) / sp.sqrt(u.dot(u) * v.dot(v)))


def test_p01_statements(source):
    res, value, holds = solve(source("p01"), "  ask bed = ang(B,E,D)\n  ask ab = len(A,B)\n  ask bc = len(B,C)\n")
    P = {name: sp.Matrix([sp.sympify(x) for x in xyz]) for name, xyz in res.pts_exact.items()}
    assert all(p.status == "proved" for p in res.proofs.values()) and set(res.proofs) == {"c1", "c2", "c3", "c4"}
    # b3 / q1 / q7 / q9: E is the foot from B, DE ⊥ PC as well, so ∠BED is the plane angle of B-PC-D
    assert holds("perp", "BE", "PC") and holds("perp", "DE", "PC")
    assert value("bed") == value("phi") == 2 * sp.pi / 3
    # b4 / q10 / q13: its cosine is −1/2 (law of cosines: (BE² + DE² − BD²) / (2·BE·DE) with DE = BE), negative, hence obtuse
    be, bd = value("be"), value("bd")
    assert sp.simplify((2 * be**2 - bd**2) / (2 * be**2)) == value("cosphi") == sp.Rational(-1, 2)
    assert value("cosphi") < 0 and sp.pi / 2 < value("bed") < sp.pi
    # b2 / q2 / q5 / q12
    assert holds("perp", "BD", "AC") and holds("perp", "PA", "BD") and holds("perp", "PA", Call(fn="plane", args=["A", "B", "C", "D"]))
    # q3: PBC and PDC are congruent (PC is shared); q4: DE = BE
    assert holds("eq", length("P", "B"), length("P", "D")) and holds("eq", length("B", "C"), length("D", "C"))
    assert holds("eq", length("B", "E"), length("D", "E"))
    # q4: BC ⊥ PB, and BE is the altitude on the hypotenuse: BE = PB·BC / PC
    assert holds("perp", "BC", "PB")
    assert sp.simplify(value("pb") * value("bc") / value("pc") - be) == 0
    # q6: the normals of PBC and PCD make an angle whose cosine is ±1/2
    n1, n2 = (P["B"] - P["P"]).cross(P["C"] - P["P"]), (P["C"] - P["P"]).cross(P["D"] - P["P"])
    assert sp.Abs(unit_cos(n1, n2)) == sp.Rational(1, 2)
    # q8: BD is the diagonal of the square of side 2: side · √2
    assert value("ab") == 2 and sp.simplify(bd - sp.sqrt(2) * value("ab")) == 0
    # q11: PC lies in both faces, B in one and D in the other
    assert holds("coplanar", "P", "B", "C", "E") and holds("coplanar", "P", "C", "D", "E")


def test_p02_statements(source):
    res, value, holds = solve(source("p02"), "  ask a1ma = ang(A1,M,A)\n  ask ab = len(A,B)\n  ask ac = len(A,C)\n  ask bm = len(B,M)\n")
    P = {name: sp.Matrix([sp.sympify(x) for x in xyz]) for name, xyz in res.pts_exact.items()}
    assert all(p.status == "proved" for p in res.proofs.values()) and set(res.proofs) == {"c1", "c2", "c3", "c4"}
    # b2 / q1 / q2 / q7: AB = AC and M the midpoint give AM ⊥ BC; BB1 ⊥ base gives BB1 ⊥ AM; hence AM ⊥ BCC1B1
    assert holds("eq", length("A", "B"), length("A", "C")) and sp.simplify(value("bm") - value("bc") / 2) == 0
    assert holds("perp", "AM", "BC") and holds("perp", "AM", "BB1") and holds("perp", "BB1", Call(fn="plane", args=["A", "B", "C"]))
    assert holds("perp", "AM", Call(fn="plane", args=["B", "C", "C1", "B1"]))
    # b3 / q3 / q8 / q11: AA1 ⊥ base, so A is the projection of A1 and ∠A1MA is the angle of A1M with the base
    assert holds("perp", "AA1", Call(fn="plane", args=["A", "B", "C"])) and holds("perp", "AA1", "AM")
    assert sp.simplify(sp.sin(value("a1ma")) - value("sintheta")) == 0  # the same angle, written acos(√3/3) and asin(√6/3)
    assert abs(float(value("a1ma") - value("theta"))) < 1e-12 and value("a1ma") < sp.pi / 2
    # b4 / q4 / q9: right triangle A1AM: A1M² = AA1² + AM², sin = AA1 / A1M = 2/√6 = √6/3
    aa1, am, a1m = value("aa1"), value("am"), value("a1m")
    assert sp.simplify(a1m**2 - aa1**2 - am**2) == 0 and (aa1, am, a1m) == (2, sp.sqrt(2), sp.sqrt(6))
    assert sp.simplify(aa1 / a1m - value("sintheta")) == 0 and value("sintheta") == sp.sqrt(6) / 3
    # q5 / q10: ABC is an isosceles right triangle with legs 2: BC = 2√2 (Pythagoras), AM = BC / 2
    assert holds("perp", "AB", "AC") and value("ab") == value("ac") == 2
    assert sp.simplify(value("bc") ** 2 - value("ab") ** 2 - value("ac") ** 2) == 0 and value("bc") == 2 * sp.sqrt(2)
    assert sp.simplify(am - value("bc") / 2) == 0
    # q6: the normal of ABC runs along AA1; |cos| of A1M with it is the sine of the angle
    assert sp.simplify(sp.Abs(unit_cos(P["M"] - P["A1"], P["A1"] - P["A"])) - value("sintheta")) == 0
