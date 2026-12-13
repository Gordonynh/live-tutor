"""kernel.vet judgments (V05 table 2.4.4), chains and premise anchoring (revisions 2, 3), the
acceptance cases of §9.1 items 4, 13 and 14."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts import Claim, VetBasis
from kernel.vet import run

DOC = json.loads((Path(__file__).resolve().parents[3] / "fixtures" / "vet_vectors.json").read_text(encoding="utf-8"))
B = {k: VetBasis.model_validate(v) for k, v in DOC["bases"].items()}


def rel(i, *parts, **kw):
    return Claim(id=str(i), line=kw.pop("line", 1), kind=kw.pop("kind", "rel"), parts=list(parts), **kw)


def one(basis, *parts, **kw):
    (v,) = run(B[basis], [rel("c", *parts, **kw)], 20000)
    return v


def chain(basis, *steps):
    return run(B[basis], [rel(k, s, prev=str(k - 1) if k else None) for k, s in enumerate(steps)], 20000)


def test_identity_is_ok():
    v = one("none", r"x^2-4x+3=(x-1)(x-3)")
    assert v.state == "ok" and v.why is None and v.counter is None


def test_arithmetic_error_is_bad_with_both_values():
    v = one("none", r"3\times4=13")
    assert v.state == "bad" and v.counter == "左边等于 12，右边等于 13" and v.sides == ["12", "13"]
    v = one("seq", r"a_{10}=28")
    assert v.state == "bad" and "29" in v.counter and "28" in v.counter
    v = one("seq", r"a_{10}=2+9\times 3=30")
    assert v.state == "bad" and v.counter.startswith("第 2 个关系")


def test_numeric_relation_keeps_its_sides():
    v = one("none", r"\frac{2}{3}+\frac{1}{6}=\frac{5}{6}")
    assert v.state == "ok" and v.sides == ["5/6", "5/6"]
    v = one("tmpl", r"BE=\frac{2\sqrt{6}}{3}")
    assert v.state == "ok" and v.sides == ["2*sqrt(6)/3", "2*sqrt(6)/3"]


def test_counters_carry_no_latex():
    for b, t in [("none", r"\sqrt{3}>2"), ("quad", r"x=4"), ("quad", r"x^2-4x+3=(x-1)(x-3)^2"),
                 ("seq", r"S_n=\frac{n(3n-1)}{2}"), ("none", r"\sqrt{2}\approx 1.42")]:
        v = one(b, t)
        assert v.state == "bad" and "\\" not in v.counter and "$" not in v.counter, (t, v.counter)


def test_approx_by_written_digits():
    assert one("none", r"\sqrt{2}\approx 1.41").state == "ok"
    assert one("none", r"1.41\approx\sqrt{2}").state == "ok"
    assert one("none", r"\sqrt{2}\approx 1.42").state == "bad"
    assert one("none", r"\pi\approx 3.1416").state == "ok"
    v = one("none", r"x\approx 1.4")
    assert (v.state, v.why) == ("open", "unbound")


def test_lost_root_is_bad_extra_root_needs_check():
    vs = chain("chainp", r"x^2-4x+3=0", r"(x-1)(x-3)=0", r"x=3")
    assert [v.state for v in vs] == ["ok", "ok", "bad"] and vs[2].counter == "和上一步不等价，丢掉了解 x=1"
    vs = chain("sqrtb", r"\sqrt{x+2}=x", r"x+2=x^2", r"x=2 \text{ 或 } x=-1", r"x=2")
    assert [(v.state, v.why) for v in vs] == [("ok", None), ("open", "needs_check"), ("open", "needs_check"), ("ok", None)]


def test_chain_premise_no_green_tick():
    """Acceptance 13: the head copies the problem wrongly, every step after it is equivalent."""
    vs = chain("chainp", r"x^2-4x-3=0", r"x^2-4x=3", r"(x-2)^2=7", r"x=2\pm\sqrt{7}")
    assert all((v.state, v.why) == ("open", "premise") for v in vs)


def test_reanchoring_on_the_basis():
    # unanchored head (a different but equivalent form is fine: re-anchored when a step matches the basis)
    vs = chain("quad", r"x^2+3=4x", r"x^2-4x+3=0", r"x=1 \text{ 或 } x=3")
    assert [v.state for v in vs] == ["ok", "ok", "ok"]
    vs = chain("none", r"2x+1=7", r"2x=6", r"x=3")
    assert [(v.state, v.why) for v in vs] == [("open", "premise")] * 3


def test_standalone_equation_compares_solution_sets():
    """Revision 3: x^2-4x+3=(x-1)(x-3)^2 holds at x=1 and x=3 but is not a valid rewrite."""
    v = one("quad", r"x^2-4x+3=(x-1)(x-3)^2")
    assert v.state == "bad" and "不是恒等变形" in v.counter
    assert one("quad", r"x^2+3=4x").state == "ok"  # same solution set as the calc relation
    v = one("quad", r"x^2-4x-3=0")
    assert v.state == "bad"  # misses the calc solutions
    v = one("chainp", r"x^2-4x-3=0")
    assert (v.state, v.why) == ("open", "unbound")  # problem relations anchor, they never make a claim bad


def test_conclusions():
    assert one("quad", r"x=1 \text{ 或 } x=3").state == "ok"
    assert one("quad", "x=1", "x=3", join="any").state == "ok"
    v = one("quad", r"x=4")
    assert v.state == "bad" and "x=1 或 x=3" in v.counter
    assert one("quad", r"x\in(-1,4)").state == "ok"
    assert one("quad", r"x\in[-1,4]").state == "bad"
    assert one("quad", r"-1<x<4").state == "ok"
    assert one("ineq2", r"x<2 \text{ 或 } x>3").state == "ok"


def test_dual_differ_caps_at_model():
    for t in (r"x=1 \text{ 或 } x=3", r"x=4"):
        v = one("dualq", t)
        assert (v.state, v.why) == ("open", "model")


def test_unit_never_bound():
    v = one("phys", r"20\,\text{m/s}")  # v0.8: a quantity on its own asserts nothing (was open / unit)
    assert v.state == "ok"
    v = one("phys", r"5m=10")
    assert (v.state, v.why) == ("open", "unit")
    assert one("phys", r"m\times 5=10").state == "ok"


def test_parse_failure_is_open():
    for t in (r"\overrightarrow{AB}=0", r"x=1或x=3", r"a_10=29"):
        v = one("seq", t)
        assert (v.state, v.why) == ("open", "parse"), t


def test_unbound_quantities_are_open():
    for t in (r"S_n=n^2", r"P(A)=\frac{1}{3}", r"x_1+x_2=4"):
        v = one("none", t)
        assert (v.state, v.why) == ("open", "unbound"), t
    # but an identity in unbound values is still an identity
    assert one("none", r"S_n+S_n=2S_n").state == "ok"


def test_sequence_bindings():
    assert one("seq", r"a_n=3n-1").state == "ok"
    assert one("seq", r"S_n=\frac{n(3n+1)}{2}").state == "ok"
    v = one("seq", r"a_n=3n+1")
    assert v.state == "bad" and "n=1" in v.counter
    assert one("seq", r"a_{n+1}-a_n=d").state == "ok"
    assert one("geo", r"\frac{b_{n+1}}{b_n}=q").state == "ok"


def test_set_and_func_claims():
    assert one("quad", "(-1,4)", kind="set", ref="W.s").state == "ok"
    v = one("quad", "[-1,4]", kind="set", ref="W.s")
    assert v.state == "bad" and "(-1, 4)" in v.counter
    assert (one("quad", "[-2,5]", kind="set").why) == "unbound"
    assert one("plotb", "x**3-3*x+1", kind="func", ref="W.f").state == "ok"
    v = one("plotb", "x**3-3*x+2", kind="func", ref="W.f")
    assert (v.state, v.why) == ("open", "plot")
    assert one("plotb", "x**3", kind="func", ref="W.g").why == "plot"


def test_arrows_inside_one_eq():
    assert one("quad", r"x^2-4x+3=0 \Rightarrow (x-1)(x-3)=0 \Rightarrow x=1 \text{ 或 } x=3").state == "ok"
    v = one("quad", r"x^2-4x+3=0 \therefore x=1")
    assert v.state == "bad"


def test_bare_expression_asserts_nothing():
    v = one("seq", r"a_{10}")
    assert v.state == "ok" and v.sides == ["29"]


@pytest.mark.parametrize("t", [r"\sin 2x=2\sin x\cos x", r"\sum_{k=1}^{n} k=\frac{n(n+1)}{2}", r"\sqrt{x^2}=|x|",
                               r"\frac{x^2-1}{x-1}=x+1"])
def test_harder_identities(t):
    assert one("none", t).state == "ok"


def test_inequality_true_everywhere():
    assert one("none", r"x^2+1>0").state == "ok"
    assert one("none", r"(x-1)^2\ge 0").state == "ok"


# ---------------------------------------------------------------- givens of the problem text (2026-12-13)


def _plain(problem: str, *parts, prev=None):
    basis = VetBasis(problem=problem, numbers=[], scenes=[], facts={}, binds={})
    claims = [rel(k, p, prev=str(k - 1) if (prev and k) else None) for k, p in enumerate(parts)]
    return run(basis, claims, 20000)


def test_a_problem_typed_without_dollars_still_states_its_relations():
    from kernel.vet.binds import plain_relations

    got = [t for _, t in plain_relations("已知tanα=2，求(sinα+cosα)/(sinα-cosα)的值。解不等式x^2-5x+6>0。")]
    assert got == ["\\tan α=2", "x^2-5x+6>0"]
    # unreadable runs anchor nothing: a product or a name (AB), a subscript (a1), a unit (cm), an angle (∠A=60°)
    assert plain_relations("在△ABC中，AB=2，∠A=60°，a1=2，长3cm=0.03m") == []
    assert [t for _, t in plain_relations("$x=1$ 且 y=2，sinx+cosx=1/5")] == ["y=2", "\\sin x+\\cos x=1/5"]
    (v,) = _plain("解不等式x^2-5x+6>0。", r"(x-2)(x-3)>0")
    assert v.state == "ok"  # a head anchored on the plain-text relation, as on a $…$ one


def test_a_line_that_follows_from_a_periodic_given_is_ok():
    """g10 (弦化切): tan α = 2 has no solution set the chain rules can compare, so every line in α was open / premise. A
    line true at every solution of the given (five periods of atan 2 + kπ) is ok; a line true at only some of them (the
    sine's polarity), a conclusion (α = arctan 2) and a wrong line stay open."""
    problem = "已知tanα=2，求(sinα+cosα)/(sinα-cosα)的值。"
    vs = _plain(problem, r"\sin\alpha=2\cos\alpha", r"\frac{\tan\alpha+1}{\tan\alpha-1}=\frac{2+1}{2-1}",
                r"\cos\alpha\neq 0", r"\sin\alpha=\frac{2}{\sqrt{5}}", r"\alpha=\arctan 2", r"\sin\alpha=3\cos\alpha")
    assert [(v.state, v.why) for v in vs[:3]] == [("ok", None)] * 3
    assert [v.state for v in vs[3:]] == ["open", "open", "open"]
    # in a chain: the step from the given is ok, a wrong step after it is not
    vs = _plain(problem, r"\frac{\sin\alpha+\cos\alpha}{\sin\alpha-\cos\alpha}=\frac{2\cos\alpha+\cos\alpha}{2\cos\alpha-\cos\alpha}",
                r"\frac{2\cos\alpha+\cos\alpha}{2\cos\alpha-\cos\alpha}=\frac{3\cos\alpha}{\cos\alpha}=4", prev=True)
    assert vs[0].state == "ok" and vs[1].state != "ok"
    # a conditional clause is no given (若 … 时)
    (v,) = _plain("若tanα=2时，求sinα。", r"\sin\alpha=2\cos\alpha")
    assert v.state == "open"


def test_a_bare_p_is_the_probability_ask_p():
    """g07 (2026-12-13): the card names the probability P, fig@v4 asks it as ``p``, the board writes ``P=\\dfrac{4}{10}``
    (open / premise while P was a free unknown). A bare P is the ask p when that is a probability; P(A) stays a
    placeholder (it may be another event's), and a wrong value is bad."""
    assert one("prob", r"P=\dfrac{10}{32}=\dfrac{5}{16}").state == "ok"
    v = one("prob", r"P=\dfrac{10}{16}")
    assert v.state == "bad" and "5/16" in v.counter
    assert one("prob", r"P(A)=\dfrac{5}{16}").state == "open"
    # not a probability, or two blocks ask p, or P is a calc name of its own: no binding
    raw = B["prob"].model_dump()
    big = VetBasis.model_validate({**raw, "facts": {"W.p": {**raw["facts"]["W.p"], "exact": "5/2"}}})
    (v,) = run(big, [rel("c", r"P=\dfrac{5}{2}")], 20000)
    assert v.state == "open"
    two = VetBasis.model_validate({**raw, "scenes": raw["scenes"] + [{**raw["scenes"][0], "name": "V"}],
                                   "facts": {**raw["facts"], "V.p": raw["facts"]["W.p"]}})
    (v,) = run(two, [rel("c", r"P=\dfrac{5}{16}")], 20000)
    assert v.state == "open"
