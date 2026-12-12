"""kernel.vet.latex_in: normalisation, units, pre-rewrite and the whitelist reader (V05 §2.4.3)."""

from __future__ import annotations

import pytest
import sympy as sp

from contracts import VetBasis
from kernel.vet import env_for
from kernel.vet.latex_in import Group, Piece, VetOpen, check_tree, decimal_places, parse_side, read, read_set

x, n, a, b = (sp.Symbol(s, real=True) for s in "xnab")


def side(tex, env=None):
    return parse_side(tex, env)


def seq_env():
    return env_for(VetBasis.model_validate({
        "problem": "", "numbers": [], "binds": {"PQ": "W.d"},
        "scenes": [{"name": "W", "kind": "calc", "vars": [{"name": "n", "domain": "int", "cond": "> 0", "line": 2}],
                    "funcs": [{"name": "a", "var": "n", "expr": "2+3*(n-1)", "line": 3},
                              {"name": "f", "var": "x", "expr": "x**2", "line": 4}],
                    "lets": [{"name": "a1", "expr": "2", "line": 5}, {"name": "d", "expr": "3", "line": 6}],
                    "asks": [{"name": "s10", "expr": {"fn": "sum", "args": ["a(k)", "k", "1", "10"], "kw": {}}, "line": 7}],
                    "proves": [], "checks": []}],
        "facts": {"W.s10": {"name": "s10", "kind": "scalar", "expr": "", "exact": "155", "latex": "155", "spoken": "",
                            "float": 155.0, "deg": None},
                  "F.be": {"name": "be", "kind": "length", "expr": "", "exact": "2*sqrt(6)/3", "latex": "", "spoken": "",
                           "float": None, "deg": None, "bind": "BE"}}}))


@pytest.mark.parametrize("tex,want", [
    (r"\frac{2}{3}+\frac{1}{6}", sp.Rational(5, 6)),
    (r"\dfrac{3}{4}", sp.Rational(3, 4)),
    (r"0.25", sp.Rational(1, 4)),  # decimal digits, never a binary float
    (r"3\times 4", 12), (r"3\cdot4", 12), (r"12\div 4", 3),
    (r"2x", 2 * x), (r"x(x-1)", x * (x - 1)), (r"(x-1)(x-3)", (x - 1) * (x - 3)),
    (r"\sqrt{8}", 2 * sp.sqrt(2)), (r"\sqrt[3]{8}", 2), (r"√2", sp.sqrt(2)),
    (r"x^{-1}", 1 / x), (r"2^{10}", 1024), (r"x^2", x**2),
    (r"\sin 2x", sp.sin(2 * x)), (r"\sin^2 x", sp.sin(x) ** 2), (r"\sin x\cos x", sp.sin(x) * sp.cos(x)),
    (r"\cos\frac{\pi}{3}", sp.Rational(1, 2)), (r"\log_2 8", 3), (r"\lg 100", 2), (r"\ln e", 1),
    (r"30^\circ", sp.pi / 6), (r"60°", sp.pi / 3), (r"25\%", sp.Rational(1, 4)),
    (r"|x-1|", sp.Abs(x - 1)), (r"\left|x\right|", sp.Abs(x)), (r"5!", 120),
    (r"\binom{5}{2}", 10), (r"C_5^2", 10), (r"A_5^2", 20),
    (r"\sum_{k=1}^{10} k", 55), (r"\lim_{x\to 0}\frac{\sin x}{x}", 1), (r"\int_0^1 x^2\,dx", sp.Rational(1, 3)),
    (r"\frac12", sp.Rational(1, 2)), (r"（2＋3）×4", 20), (r"−3", -3), (r"\lfloor 2.7\rfloor", 2),
    (r"a^2-b^2", a**2 - b**2),
])
def test_reads(tex, want):
    assert sp.simplify(side(tex) - want) == 0


@pytest.mark.parametrize("tex,why", [
    (r"x+1或2", "parse"), (r"\overrightarrow{AB}", "parse"), (r"a_10", "parse"), (r"x^23", "parse"),
    (r"\log x", "parse"), (r"\int x\,dx", "parse"), (r"\frac{1}{0}", "parse"), (r"\angle A", "parse"),
    # v0.8 (WP8-H): 20\,\text{m/s}, 3\,\mathrm{kg}, 20\text{米}, 2\,\text{m/s}^2 are read as quantities now
    # (test_v08_units.py); letters after a number in a basis without units, and unit words that cannot be checked,
    # are still open / unit
    (r"5m", "unit"), (r"5\,\text{元}", "unit"), (r"x" * 401, "parse"), (r"(" * 45 + "x" + ")" * 45, "parse"),
    (r"\text{面积}", "parse"),
])
def test_open(tex, why):
    with pytest.raises(VetOpen) as e:
        read(tex)
    assert e.value.why == why


def test_unit_letter_is_never_substituted():
    env = env_for(VetBasis.model_validate({
        "problem": "", "numbers": [], "facts": {},
        "scenes": [{"name": "W", "kind": "calc", "vars": [], "funcs": [], "lets": [{"name": "m", "expr": "2", "line": 2}],
                    "asks": [{"name": "f", "expr": {"fn": "value", "args": ["m"], "kw": {}}, "line": 3}],
                    "proves": [], "checks": []}]}))
    (p,) = read(r"20\,\text{m/s}", env)  # v0.8: a written unit is a quantity, its m is never the mass
    assert p.sides[0].expr == 20 and p.sides[0].dim is not None
    with pytest.raises(VetOpen) as e:
        read(r"5m=10", env)
    assert e.value.why == "unit"
    assert side("m", env) == 2  # m alone is the bound mass


def test_relations_are_cut_before_parsing():
    (p,) = read(r"\frac{2}{3}+\frac{1}{6}=\frac{5}{6}")
    assert isinstance(p, Piece) and p.ops == ["eq"]
    assert [s.expr for s in p.sides] == [sp.Rational(5, 6), sp.Rational(5, 6)]  # both values kept
    (p,) = read(r"1<x<3")
    assert p.ops == ["lt", "lt"] and p.sides[1].expr == x
    (p,) = read(r"x \le 2 \ne 3 \geq 1 \approx 1.0")
    assert p.ops == ["le", "ne", "ge", "approx"]


def test_or_and_text_split_and_arrows():
    (g,) = read(r"x=1 \text{ 或 } x=3")
    assert isinstance(g, Group) and g.join == "any" and len(g.kids) == 2
    (g,) = read(r"x>1 \text{ and } x<3")
    assert g.join == "all"
    segs = read(r"x^2=4 \Rightarrow x=2\text{或}x=-2")
    assert len(segs) == 2 and segs[1].join == "any"
    with pytest.raises(VetOpen):
        read(r"x=1 \text{或} x=2 \text{且} x=3")


def test_plus_minus_gives_two_readings():
    (g,) = read(r"x=2\pm\sqrt{7}")
    assert g.join == "pm"
    assert {k.sides[1].expr for k in g.kids} == {2 + sp.sqrt(7), 2 - sp.sqrt(7)}


def test_sets():
    assert read_set(r"(-1,4]") == sp.Interval.Lopen(-1, 4)
    assert read_set(r"(-\infty,2)\cup(3,+\infty)") == sp.Union(sp.Interval.open(-sp.oo, 2), sp.Interval.open(3, sp.oo))
    assert read_set(r"\{1,3\}") == sp.FiniteSet(1, 3)
    assert read_set(r"\varnothing") == sp.S.EmptySet
    assert read_set(r"\mathbb{R}") == sp.S.Reals
    (p,) = read(r"x\in[1,2)")
    assert p.ops == ["in"] and p.sides[1].expr == sp.Interval.Ropen(1, 2)
    with pytest.raises(VetOpen):
        read_set(r"(4,1)")  # ends in the wrong order


def test_bindings_by_placeholder():
    env = seq_env()
    assert side("a_{10}", env) == 29 and side("a_n", env) == 3 * n - 1 and side("a(4)", env) == 11
    assert side("a_{n+1}", env) == 3 * n + 2
    assert side("a_1", env) == 2 and side("a1", env) == 2 and side("d", env) == 3
    assert side("S_{10}", env) == 155 and side("s_{10}", env) == 155  # ask s10, either case
    assert side("BE", env) == 2 * sp.sqrt(6) / 3  # Fact.bind: one name, not B*E
    assert side("PQ", env) == 3  # VetBasis.binds wins
    assert side("f'(3)", env) == 6  # derivative of a bound func
    assert side(r"\sum_{k=1}^{10} a_k", env) == 155
    # unbound: placeholders and free letters
    assert side("S_n", env) == sp.Symbol("S__n", real=True)
    assert side("AB", env) == sp.Symbol("A", real=True) * sp.Symbol("B", real=True)
    assert side("g(x)", env) == sp.Symbol("g__(x)", real=True)


def test_whitelist_walk():
    check_tree(sp.sin(x) + sp.binomial(n, 2) * sp.Abs(x))
    with pytest.raises(VetOpen):
        check_tree(sp.gamma(x))
    with pytest.raises(VetOpen):
        check_tree(sp.Heaviside(x))


def test_decimal_places():
    assert decimal_places("1.41") == 2 and decimal_places("3") == 0 and decimal_places("33.3%") == 3
    assert decimal_places(r"\sqrt 2") is None


def test_never_evaluates_text():
    # anything that looks like Python is just characters to the reader
    for tex in ["__import__('os')", "x.__class__", "lambda: 1", "exec`1`"]:
        with pytest.raises(VetOpen):
            read(tex + "=1")
    (p,) = read("eval(1)=1")  # letters times a bracket, nothing runs
    assert p.sides[0].expr == sp.Mul(*(sp.Symbol(c, real=True) for c in "val")) * sp.E
