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


def test_the_kind_of_an_angle_narrows_a_given():
    """g11 (2026-12-13): 「已知sinα=3/5，且α为锐角」. sin α = 3/5 alone has solutions with cos α = ±4/5, so cos α = 4/5 and
    every line after it were open; the angle's kind (锐角 / 钝角 / 第 k 象限角) or a range of the problem (α∈(π/2, π))
    keeps only the solutions of that kind. A line true only for the other kind, a wrong value and a conclusion stay
    open; a kind said in a conditional clause narrows nothing."""
    acute = "已知sinα=3/5，且α为锐角，求sin2α的值。"
    vs = _plain(acute, r"\cos\alpha=\dfrac{4}{5}", r"\sin 2\alpha=2\sin\alpha\cos\alpha=2\times\dfrac{3}{5}\times\dfrac{4}{5}",
                r"\sin 2\alpha=\dfrac{24}{25}", r"0<2\alpha<180°", r"\cos\alpha=\pm\sqrt{1-\sin^2\alpha}")
    assert [v.state for v in vs] == ["ok"] * 5
    vs = _plain(acute, r"\cos\alpha=-\dfrac{4}{5}", r"\sin 2\alpha=\dfrac{12}{25}", r"\alpha=\arcsin\dfrac{3}{5}")
    assert [v.state for v in vs] == ["open"] * 3
    # without the kind both polarities are solutions: the positive cosine is not shown
    assert [v.state for v in _plain("已知sinα=3/5，求sin2α的值。", r"\cos\alpha=\dfrac{4}{5}")] == ["open"]
    obtuse = _plain("已知sinα=3/5，且α为钝角，求sin2α的值。", r"\cos\alpha=-\dfrac{4}{5}", r"\cos\alpha=\dfrac{4}{5}")
    assert [v.state for v in obtuse] == ["ok", "open"]
    ranged = _plain(r"已知$\sin\alpha=\frac{3}{5}$，$\alpha\in(\frac{\pi}{2},\pi)$，求 cos α。", r"\cos\alpha=-\dfrac{4}{5}",
                    r"\cos\alpha=\dfrac{4}{5}")
    assert [v.state for v in ranged] == ["ok", "open"]
    third = _plain("已知tanα=2，α是第三象限角，求sinα。", r"\sin\alpha=-\dfrac{2}{\sqrt{5}}", r"\sin\alpha=\dfrac{2}{\sqrt{5}}")
    assert [v.state for v in third] == ["ok", "open"]
    assert [v.state for v in _plain("若α为锐角，已知sinα=3/5，求sin2α。", r"\cos\alpha=\dfrac{4}{5}")] == ["open"]
    assert [v.state for v in _plain("已知sinα=3/5，α不是锐角，求cosα。", r"\cos\alpha=\dfrac{4}{5}")] == ["open"]


def _defs_basis(**facts):
    raw = B["prob"].model_dump()  # 抛 5 枚硬币，恰有 2 枚正面: ask p = choose(5,2)/2^5 = 5/16
    extra = {f"W.{k}": {**raw["facts"]["W.p"], "name": k, "expr": k, "exact": v} for k, v in facts.items()}
    return VetBasis.model_validate({**raw, "facts": {**raw["facts"], **extra}})


def _states(basis, *parts):
    return [v.state for v in run(basis, [rel(k, p) for k, p in enumerate(parts)], 20000)]


def test_names_the_board_defines_are_checked_where_they_meet_the_basis():
    """g09 (2026-12-13): the board names its intermediate quantities (P_1, N), the calc block asks m and p. A definition
    ``X = …`` of a name nothing binds is used by the other claims; a claim that uses only confirmed names (whose value
    is a calc ask, or which meet a bound name such as the probability P in an ok claim) is ok, wherever in the lesson it
    stands."""
    with_m = _defs_basis(m="10")
    board = [r"P_1=\left(\frac{1}{2}\right)^2\left(\frac{1}{2}\right)^3", r"P=N\times P_1",
             r"N=C_5^2=\frac{5!}{2!\,3!}", r"N=\binom{5}{2}=10", r"P_1=\left(\frac{1}{2}\right)^5=\frac{1}{32}"]
    assert _states(with_m, *board) == ["ok"] * 5
    # P = N × P_1 alone confirms both names, even without an ask for the count
    assert _states(B["prob"], *board) == ["ok"] * 5
    # a definition that never meets the basis says only what the model meant by it
    assert _states(B["prob"], r"N=\binom{5}{2}=10") == ["open"]
    assert _states(with_m, r"N=\binom{5}{2}=10") == ["ok"]  # its value is the ask m
    assert _states(B["prob"], r"N=10") == ["open"]  # a bare number computes nothing


def test_a_wrong_definition_is_never_ok():
    """The other direction: a definition whose use disagrees with the basis stays open, and so does the use; an arithmetic
    slip inside a definition is bad; two values for one name define nothing; lower-case letters are never names."""
    wrong = _states(B["prob"], r"P_1=\left(\frac{1}{2}\right)^4", r"N=\binom{5}{2}=10", r"P=N\times P_1")
    assert wrong[0] == "open" and wrong[2] == "open"
    assert _states(B["prob"], r"P_1=\left(\frac{1}{2}\right)^5=\frac{1}{16}") == ["bad"]
    twice = _states(_defs_basis(m="10"), r"N=\binom{5}{2}=10", r"N=\binom{5}{1}=5", r"P=N\times\frac{1}{32}")
    assert "ok" not in twice
    assert _states(_defs_basis(m="10"), r"k=\binom{5}{2}=10", r"P=k\times\frac{1}{32}") == ["open", "open"]


def _when(basis, part, *conds):
    (v,) = run(basis, [rel("c", part, when=list(conds))], 20000)
    return v


def test_a_relation_stated_under_a_condition_holds_for_every_value_it_allows():
    """g03 (2026-12-13): 「$n\\ge2$ 时，$a_n=…$」「$n=1$ 时 $2\\times1+1=3=a_1$」. The condition is no claim and no given; the
    relation must hold for every value of its one unknown that the condition allows (a range: the solution set contains
    it, or an identity drawn inside it; a few values: each one substituted)."""
    seq = B["seq"]  # a_n = 2 + 3(n-1), n a positive integer
    assert _when(seq, r"a_n\ge5", r"n\ge2").state == "ok"  # 3n-1 ≥ 5 exactly when n ≥ 2
    assert one("seq", r"a_n\ge5").state != "ok"  # without the condition it fails at n = 1
    assert _when(seq, r"a_n=a_{n-1}+3", r"n\geq 2").state == "ok"
    assert _when(seq, r"a_n=2", "n=1").state == "ok"
    assert _when(seq, r"2\times1+1=3", "n=1").state == "ok"  # a constant line under a condition: plain arithmetic
    assert _when(B["none"], r"|x|=x", "x>0").state == "ok"
    assert _when(B["none"], r"|x|=-x", "x<0").state == "ok"
    assert _when(B["none"], r"\sqrt{x^2}=x", r"x\ge0").state == "ok"
    assert _when(B["none"], r"x^2>1", "x>1", r"x<5").state == "ok"  # several conditions: all of them hold
    # a condition the basis makes true is no condition at all; one it contradicts backs nothing
    assert _when(seq, r"a_{10}=29", "a_1=2").state == "ok"
    assert _when(seq, r"a_{10}=29", "a_1=5").state == "open"


def test_a_conditional_relation_is_never_ok_by_its_condition():
    """The other direction: a relation false somewhere in its condition's range is bad when nothing solves for that unknown
    (the counter names the value), open when it may be one case of a solution (「当 x>0 时 x=2」) or the condition is no
    range of one unknown; the same text without a condition keeps its own verdict."""
    seq = B["seq"]
    v = _when(seq, r"a_n\ge5", r"n\ge1")
    assert v.state == "bad" and v.counter.startswith("n=1 时")
    v = _when(seq, r"a_n=3", "n=1")
    assert v.state == "bad" and "n=1" in v.counter
    v = _when(B["none"], r"|x|=x", "x<0")
    assert v.state == "bad" and v.counter.startswith("x=-")
    assert _when(B["none"], r"|x|=x", "x>-1").state == "bad"
    assert _when(B["none"], "x=2", "x>0").state == "open"
    assert _when(B["quad"], r"x=3", "x>2").state == "open"  # a case of a solved unknown: never bad, not shown ok
    assert _when(seq, r"a_n=3n-1", "n^2=4").state == "open"  # an equation to solve is no range
    assert _when(B["none"], r"x+y=y+x+1", "x>y").state != "ok"  # two unknowns in the condition
    assert _when(B["none"], r"S_n=n^2", r"n\ge1").state == "open"  # an unbound placeholder
    # one call, the same relation with and without its condition: two verdicts, not one cached
    a, b = run(seq, [rel("a", r"a_n\ge5", when=[r"n\ge2"]), rel("b", r"a_n\ge5")], 20000)
    assert a.state == "ok" and b.state != "ok"


def _seg_basis(problem: str, *scenes, facts=None):
    return VetBasis.model_validate({"problem": problem, "numbers": [], "scenes": list(scenes), "facts": facts or {},
                                    "binds": {}})


def _triangle(*labels):
    def item(name, kind, pts, label=None):
        return {"name": name, "kind": kind, "pts": pts, "r": None, "deg": None, "right": False, "label": label, "line": 5}

    items = [item("ab", "line", [[0, 0], [4, 0]]), item("bc", "line", [[4, 0], [4, 3]]), item("ca", "line", [[4, 3], [0, 0]])]
    items += [item(f"label{k}", "label", [xy], text) for k, (text, xy) in enumerate(labels, 1)]
    return {"name": "T", "kind": "diagram", "items": items,
            "pts": [{"name": "A", "at": [0, 0], "line": 2}, {"name": "B", "at": [4, 0], "line": 3},
                    {"name": "C", "at": [4, 3], "line": 4}]}


G11 = [r"AB=\sqrt{5^2-3^2}=\sqrt{16}=4", r"\cos\alpha=\dfrac{AB}{AC}=\dfrac{4}{5}",
       r"\sin2\alpha=2\times\dfrac{BC}{AC}\times\dfrac{AB}{AC}=2\times\dfrac{3}{5}\times\dfrac{4}{5}=\dfrac{24}{25}"]
ACUTE = "已知sinα=3/5，且α为锐角，求sin2α的值。"


def test_two_capital_points_are_a_segment_not_a_product():
    """g11 (2026-12-13): the board draws a right triangle ABC and writes 「$AB=\\sqrt{5^2-3^2}=4$」. When the problem or a
    figure names points, AB is one name: a segment. The problem's own lengths bind it (「AC=3」); the lengths a diagram
    writes beside its segments are definitions (``defs``), used once a line meets the problem with them (cos α = AB/AC
    against 「sinα=3/5，α为锐角」); otherwise it is unbound, never A·B."""
    from kernel.vet import binds

    labelled = _seg_basis(ACUTE, _triangle(("5", [1.8, 1.9]), ("3", [4.3, 1.5])))
    assert binds.build(labelled).points == frozenset("ABC")
    assert _states(labelled, *G11) == ["ok"] * 3
    assert _states(_seg_basis(ACUTE, _triangle()), *G11) == ["open"] * 3  # no lengths: unbound, not products
    assert [v.why for v in run(_seg_basis(ACUTE, _triangle()), [rel(0, G11[0])], 20000)] == ["unbound"]
    rt = "在Rt△ABC中，∠C=90°，AC=3，BC=4，求AB的长。"
    assert _states(_seg_basis(rt), r"AC+BC=7", r"AC^2+BC^2=25", r"CA=3") == ["ok"] * 3
    assert _states(_seg_basis(f"{rt[:-6]}$AB=5$。"), r"AB^2=AC^2+BC^2") == ["ok"]
    # no points named: letters stay what they were
    assert _states(_seg_basis("事件A与B相互独立，求P(AB)。"), r"AB=A\cdot B") == ["ok"]


def test_a_segment_is_never_ok_by_a_wrong_length():
    """The other direction: a wrong length is bad where the problem binds it; a label that disagrees with the board, a
    line that misses the problem, a definition that only uses given lengths (it confirms nothing by itself), a length
    inside a conditional clause: open."""
    rt = "在Rt△ABC中，∠C=90°，AC=3，BC=4，求AB的长。"
    assert _states(_seg_basis(rt), r"AC\cdot BC=13") == ["bad"]
    assert _states(_seg_basis(rt), r"AB=AC+BC=7") == ["open"]
    assert _states(_seg_basis("在△ABC中，若AC=3，求BC。"), r"AC=3") == ["open"]
    assert _states(_seg_basis(ACUTE, _triangle(("6", [1.8, 1.9]), ("3", [4.3, 1.5]))), *G11) == ["open"] * 3
    wrong = _states(_seg_basis(ACUTE, _triangle(("5", [1.8, 1.9]), ("3", [4.3, 1.5]))), G11[0],
                    r"\cos\alpha=\dfrac{BC}{AC}=\dfrac{3}{5}")
    assert wrong == ["open", "open"]
    # a label between two segments belongs to neither
    assert _states(_seg_basis(ACUTE, _triangle(("5", [3.0, 1.0]), ("3", [4.3, 1.5]))), *G11) == ["open"] * 3
