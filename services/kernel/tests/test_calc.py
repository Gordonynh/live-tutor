"""calc kernel (docs/V05-ARCH.md §2.3.1): the whitelist, the five fact kinds and their readings, the
time limit, no approximate facts, ``holds`` / ``prove`` / ``check``, ``same_answer`` (dual@v1) and the
engine routing. Scenes are written in the parser's output form (contracts.CalcScene)."""

from __future__ import annotations

import pytest

from contracts import CalcScene, Claim, KernelPort, VetBasis, VetPort
from kernel import Kernel, KernelError, KernelTimeout
from kernel import calc


def C(fn: str, *args: str) -> dict:
    return {"fn": fn, "args": list(args), "kw": {}}


def scene(asks=(), vars=(), funcs=(), lets=(), proves=(), checks=(), name="W") -> dict:
    """Statements get lines in the order vars, funcs, lets, asks, proves, checks (1-based)."""
    ln = iter(range(1, 999))
    return {"name": name, "kind": "calc",
            "vars": [{"name": n, "domain": d, "cond": c, "line": next(ln)} for n, d, c in vars],
            "funcs": [{"name": n, "var": v, "expr": e, "line": next(ln)} for n, v, e in funcs],
            "lets": [{"name": n, "expr": e, "line": next(ln)} for n, e in lets],
            "asks": [{"name": n, "expr": c, "line": next(ln)} for n, c in asks],
            "proves": [{"name": n, "expr": C("holds", r), "line": next(ln)} for n, r in proves],
            "checks": [{"name": n, "expr": e, "line": next(ln)} for n, e in checks]}


X = ("x", "real", None)
SERIES = scene(
    vars=[("n", "int", "> 0")], funcs=[("a", "n", "2+3*(n-1)")], lets=[("a1", "2"), ("d", "3")],
    asks=[("a10", C("value", "a", "10")), ("s10", C("sum", "a(k)", "k", "1", "10")),
          ("sn", C("sum", "a(k)", "k", "1", "n")), ("an", C("value", "a1+(n-1)*d"))],
    proves=[("q", "gt(s10,100)")], checks=[("a10", "29")])


@pytest.fixture(scope="module")
def k():
    return Kernel()


def facts(k, sc):
    return k.evaluate(sc).facts


# ------------------------------------------------------------------ the five kinds


def test_series_scalars_expr_and_bind(k):
    r = k.evaluate(SERIES)
    f = r.facts
    assert r.fig.kind == "calc" and r.fig.model_dump(exclude_none=True) == {"kind": "calc"}
    assert (f["a10"].kind, f["a10"].exact, f["a10"].latex, f["a10"].spoken, f["a10"].float) == \
        ("scalar", "29", "29", "二十九", 29.0)
    assert f["a10"].bind == "a_{10}" and f["s10"].bind is None
    assert (f["s10"].exact, f["s10"].spoken) == ("155", "一百五十五")
    assert f["sn"].kind == "expr" and f["sn"].exact == "n*(3*n + 1)/2" and f["sn"].float is None
    assert f["an"].kind == "expr" and f["an"].exact == "3*n - 1"
    assert r.proofs["q"].status == "proved" and r.proofs["q"].board == "$155>100$"
    assert r.checks["a10"].ok and r.warnings == []


def test_finite_set_interval_union_and_readings(k):
    f = facts(k, scene(vars=[X], asks=[("r", C("solve", "eq(x**2-4*x+3,0)", "x")),
                                       ("s", C("solve", "lt(x**2-3*x-4,0)", "x")),
                                       ("u", C("solve", "gt(x**2-3*x-4,0)", "x")),
                                       ("c", C("solve", "le(x**2-3*x-4,0)", "x")),
                                       ("z", C("roots", "x**3-x", "x"))]))
    assert (f["r"].kind, f["r"].exact, f["r"].latex, f["r"].spoken) == ("set", "{1, 3}", r"\{1,3\}", "x 等于一或三")
    assert (f["s"].kind, f["s"].exact, f["s"].latex, f["s"].spoken) == \
        ("interval", "Interval.open(-1, 4)", "(-1,4)", "x 大于负一且小于四")
    assert f["u"].latex == r"(-\infty,-1)\cup (4,+\infty)" and f["u"].spoken == "x 小于负一或 x 大于四"
    assert f["c"].spoken == "x 大于等于负一且小于等于四"
    assert f["z"].spoken == "x 等于负一、零或一"


def test_empty_set_reads_no_solution(k):
    f = facts(k, scene(vars=[X], asks=[("r", C("solve", "lt(x**2,0)", "x"))]))
    assert (f["r"].kind, f["r"].exact, f["r"].latex, f["r"].spoken) == ("set", "EmptySet", r"\varnothing", "无解")


def test_truth(k):
    f = facts(k, scene(asks=[("t", C("value", "gt(sqrt(2)+sqrt(3),3)")),
                             ("u", C("value", "lt(choose(5,2),3)"))]))
    assert (f["t"].kind, f["t"].exact, f["t"].spoken, f["t"].latex) == ("truth", "True", "成立", r"\text{true}")
    assert (f["u"].exact, f["u"].spoken) == ("False", "不成立")


def test_probability_and_whitelist_functions(k):
    f = facts(k, scene(asks=[("p", C("value", "choose(5,2)/2**5")), ("q", C("value", "0.9**2")),
                             ("m", C("value", "perm(5,2)+fact(4)+gcd(12,18)+lcm(4,6)+floor(7/2)+ceil(1/2)")),
                             ("t", C("value", "asin(1/2)+acos(1)+atan(1)"))]))
    assert (f["p"].exact, f["p"].latex, f["p"].spoken) == ("5/16", r"\dfrac{5}{16}", "十六分之五")
    assert f["q"].exact == "81/100"  # decimals are exact rationals, never binary floats
    assert f["m"].exact == str(20 + 24 + 6 + 12 + 3 + 1)
    assert f["t"].exact == "5*pi/12"


def test_calculus_operators(k):
    f = facts(k, scene(vars=[X], funcs=[("f", "x", "x**3-3*x+1")],
                       asks=[("d", C("deriv", "f")), ("d2", C("deriv", "x**3", "x", "2")),
                             ("i", C("integral", "x**2", "x", "0", "1")), ("j", C("integral", "2*x", "x")),
                             ("l", C("limit", "sin(x)/x", "x", "0")), ("l2", C("limit", "1/x**2", "x", "0")),
                             ("g", C("sum", "(1/2)**k", "k", "1", "inf")), ("pr", C("prod", "k", "k", "1", "5"))]))
    assert (f["d"].kind, f["d"].exact, f["d"].spoken) == ("expr", "3*x**2 - 3", "三 x 的平方减三")
    assert f["d2"].exact == "6*x"
    assert f["i"].exact == "1/3" and f["j"].exact == "x**2"
    assert f["l"].exact == "1"
    assert (f["l2"].exact, f["l2"].latex, f["l2"].spoken, f["l2"].float) == ("oo", r"+\infty", "正无穷", None)
    assert f["g"].exact == "1" and f["pr"].exact == "120"


def test_factored_expand_simplify_keep_their_form(k):
    f = facts(k, scene(vars=[X], asks=[("f", C("factored", "x**2-4*x+3")), ("e", C("expand", "(x-1)*(x-3)")),
                                       ("s", C("simplify", "(x**2-1)/(x-1)"))]))
    assert f["f"].exact == "(x - 3)*(x - 1)" and f["e"].exact == "x**2 - 4*x + 3" and f["s"].exact == "x + 1"


def test_domain_of_a_function(k):
    f = facts(k, scene(funcs=[("f", "x", "sqrt(x-1)+ln(3-x)")], asks=[("dm", C("interval", "f"))]))
    assert (f["dm"].kind, f["dm"].latex, f["dm"].spoken) == ("interval", "[1,3)", "x 大于等于一且小于三")


def test_integer_and_positive_domains(k):
    f = facts(k, scene(vars=[("n", "int", "> 0"), ("x", "pos", None)],
                       asks=[("m", C("solve", "le(n**2,10)", "n")), ("r", C("solve", "eq(x**2,4)", "x"))]))
    assert (f["m"].exact, f["m"].spoken) == ("{1, 2, 3}", "n 等于一、二或三")
    assert f["r"].exact == "{2}"  # x = -2 is outside pos


def test_system_of_equations(k):
    f = facts(k, scene(vars=[X, ("y", "real", None)], asks=[("s", C("solve", "all(eq(x+y,3),eq(x-y,1))", "x", "y"))]))
    assert (f["s"].kind, f["s"].exact, f["s"].latex, f["s"].spoken) == \
        ("set", "{(2, 1)}", r"\{(2,1)\}", "x 等于二，y 等于一")


def test_any_all_and_point_removed(k):
    f = facts(k, scene(vars=[X], asks=[("a", C("solve", "any(lt(x,-1),gt(x,4))", "x")),
                                       ("b", C("solve", "all(gt(x,-1),lt(x,4))", "x")),
                                       ("c", C("solve", "gt(x**2,0)", "x"))]))
    assert f["a"].exact == "Union(Interval.open(-oo, -1), Interval.open(4, oo))"
    assert f["b"].exact == "Interval.open(-1, 4)"
    assert f["c"].spoken == "x 小于零或 x 大于零"


def test_prove_for_all_values_and_refuted(k):
    r = k.evaluate(scene(vars=[X], proves=[("p", "gt(x**2+1,0)"), ("q", "gt(x**2-1,0)"), ("c", "lt(2,1)")]))
    assert r.proofs["p"].status == "proved" and r.proofs["p"].spoken == "x 的平方加一大于零恒成立"
    assert r.proofs["p"].board.endswith("恒成立")
    assert r.proofs["q"].status == "refuted" and r.proofs["c"].status == "refuted"


def test_holds_through_engine(k, call):
    sc = SERIES
    assert k.holds(sc, call("gt(s10, 100)")) is True
    assert k.holds(sc, call("eq(a10, 28)")) is False
    assert k.holds(sc, call("ge(a(n), 2)")) is None  # n int > 0 is unbounded: not decided by listing


def test_check_mismatch_keeps_kernel_value(k):
    r = k.evaluate(scene(asks=[("a", C("value", "1+1"))], checks=[("a", "3")]))
    assert not r.checks["a"].ok and r.facts["a"].exact == "2"
    assert "kernel value kept" in r.warnings[0]


# ------------------------------------------------------------------ errors carry the line, no guesses


@pytest.mark.parametrize("ask, words", [
    (C("solve", "eq(x**5-x+1,0)", "x"), "闭式"),  # no radical roots: no approximate fact
    (C("solve", "eq(sin(x),0)", "x"), "无穷多个"),  # infinitely many isolated solutions
    (C("value", "__import__(1)"), "not allowed"),  # untrusted text: only the whitelist
    (C("value", "x+"), "cannot parse"),
    (C("value", "1/0"), "division by zero"),
    (C("value", "sqrt(-1)"), "not real"),
    (C("integral", "exp(x**2)", "x"), "闭式"),
    (C("sum", "1/k", "k", "1", "inf"), "不收敛"),
    (C("value", "q", "1"), "函数名"),
    (C("solve", "eq(x**2,y)", "x"), "别的未知量"),
    (C("mystery", "1"), "最外层算子"),
])
def test_errors_with_line(k, ask, words):
    sc = scene(vars=[X, ("y", "real", None)], asks=[("z", ask)])
    with pytest.raises(KernelError) as e:
        k.evaluate(sc)
    assert e.value.line == 3 and words in e.value.msg


def test_names_are_one_namespace_and_unknown_needs_var(k):
    with pytest.raises(KernelError, match="已经用过") as e:
        k.evaluate(scene(vars=[X], lets=[("x", "2")], asks=[("z", C("value", "1"))]))
    assert e.value.line == 2
    with pytest.raises(KernelError, match="不能放进算式"):
        k.evaluate(scene(vars=[X], asks=[("r", C("solve", "eq(x,1)", "x")), ("z", C("value", "r+1"))]))


def test_timeout_is_a_kernel_timeout_with_the_line():
    slow = Kernel(op_timeout_s=0.05)
    sc = scene(vars=[X], asks=[("z", C("integral", "x**7*exp(x)*sin(x)*cos(3*x)", "x"))])
    with pytest.raises(KernelTimeout) as e:
        slow.evaluate(sc)
    assert e.value.line == 2 and "请拆小" in str(e.value)


# ------------------------------------------------------------------ same_answer (dual@v1)


def test_same_answer(k):
    a = scene(vars=[X, ("n", "int", "> 0")],
              asks=[("r", C("solve", "eq(x**2-4*x+3,0)", "x")), ("s", C("solve", "lt(x**2-3*x-4,0)", "x")),
                    ("v", C("value", "sqrt(8)/2")), ("e", C("value", "n*(3*n+1)/2"))])
    goal = lambda c, vars=(X,): scene(vars=list(vars), asks=[("goal", c)], name="D")  # noqa: E731
    assert k.same_answer(a, "r", goal(C("roots", "(x-1)*(x-3)", "x"))) is True
    assert k.same_answer(a, "r", goal(C("roots", "(x-1)*(x-2)", "x"))) is False
    assert k.same_answer(a, "s", goal(C("solve", "all(gt(x,-1),lt(x,4))", "x"))) is True
    assert k.same_answer(a, "s", goal(C("solve", "all(ge(x,-1),lt(x,4))", "x"))) is False  # an end differs
    assert k.same_answer(a, "v", goal(C("value", "sqrt(2)"))) is True  # different radical forms
    assert k.same_answer(a, "v", goal(C("solve", "eq(x**2,2)", "x"), vars=[("x", "pos", None)])) is True  # {√2} = √2
    assert k.same_answer(a, "v", goal(C("value", "1.414"))) is False
    m = goal(C("sum", "3*j-1", "j", "1", "m"), vars=[("m", "int", "> 0")])
    assert k.same_answer(a, "e", m) is True  # unknowns matched although they are named differently
    assert k.same_answer(a, "e", goal(C("sum", "3*j", "j", "1", "m"), vars=[("m", "int", "> 0")])) is False
    assert k.same_answer(a, "r", goal(C("value", "1"))) is False
    with pytest.raises(KernelError, match="goal"):
        k.same_answer(a, "r", scene(asks=[("other", C("value", "1"))], name="D"))


def test_module_same_answer_matches_kernel():
    a = scene(asks=[("p", C("value", "choose(5,2)/2**5"))])
    b = scene(asks=[("goal", C("value", "10/32"))], name="D")
    assert calc.same_answer(a, "p", b) is True


# ------------------------------------------------------------------ engine: routing, ports, vet shell


def test_kernel_satisfies_both_ports():
    k = Kernel()
    assert isinstance(k, KernelPort) and isinstance(k, VetPort)


def test_vet_shell_keeps_the_port_promises(monkeypatch):
    import sys
    import types

    k = Kernel()
    basis = VetBasis(problem="", numbers=[], scenes=[CalcScene.model_validate(SERIES)], facts={})
    claims = [Claim(id="c1", line=3, kind="rel", parts=["a_{10}=29"]), Claim(id="c2", line=4, kind="rel", parts=["1=1"])]
    seen = {}

    def run(b, cs, budget):
        seen["args"] = (b, cs, budget)
        return [{"claim": "c2", "state": "ok"}]  # c1 left out

    mod = types.ModuleType("kernel.vet")
    mod.run = run
    monkeypatch.setitem(sys.modules, "kernel.vet", mod)
    out = k.vet(basis, claims, 20000)
    assert seen["args"][2] == 20000 and seen["args"][1] == claims
    assert [(v.claim, v.state, v.why) for v in out] == [("c1", "open", "timeout"), ("c2", "ok", None)]

    def broken(b, cs, budget):
        raise RuntimeError("boom")

    mod.run = broken
    assert [v.state for v in k.vet(basis, claims, 800)] == ["open", "open"]


def test_solved_state_for_the_vet_layer():
    st = calc.solved(SERIES)
    assert st.unknowns["n"].kind == "int" and str(st.funcs["a"](10)) == "29" and st.values["s10"].v == 155


def test_parser_output_evaluates():
    bs = pytest.importorskip("boardscript")
    s = bs.parse("fig W calc\n  var x real\n  var n int > 0\n  func a(n) = 2 + 3*(n - 1)\n  let a1 = 2\n"
                 "  ask a10 = value(a, 10)\n  ask s10 = sum(a(k), k, 1, 10)\n"
                 "  ask r = solve(eq(x^2 - 4*x + 3, 0), x)\n  ask p = choose(5, 2) / 2^5\n"
                 "  prove q = holds(gt(s10, 100))\n  check a10 == 29\n")
    r = Kernel().evaluate(s.scenes[0])
    assert {n: f.exact for n, f in r.facts.items()} == {"a10": "29", "s10": "155", "r": "{1, 3}", "p": "5/16"}
    assert r.proofs["q"].status == "proved" and r.checks["a10"].ok
