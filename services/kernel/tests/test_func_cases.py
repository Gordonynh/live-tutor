"""``kernel.func`` beyond the p03 golden (docs/handoff/V02-DESIGN.md §4.1): other polynomials
(repeated roots, a derivative without real zeros, a constant), extrema on closed intervals,
``rising`` / ``falling``, the reading table, the whitelist grammar, error lines, and what happens
when the exact route is closed (trigonometric functions, zeros without a closed form)."""

from __future__ import annotations

import re
import time

import pytest

from contracts import Call, KernelResult
from kernel import Kernel, KernelError, KernelTimeout, func, func_expr


def _norm(s: str) -> str:
    """Scalar text as the compiler writes it back: no blanks, ``^`` as ``**``."""
    return s.replace(" ", "").replace("^", "**")


def _call(s: str) -> dict:
    m = re.fullmatch(r"(\w+)\((.*)\)", s.strip())
    return {"fn": m[1], "args": [_norm(a) for a in m[2].split(",")] if m[2].strip() else [], "kw": {}}


def plot(text: str) -> dict:
    """A ``PlotScene`` dict from the lines of a ``fig G plot2d`` block (a stand-in for the
    compiler's parser). Line numbers start at 1; blank lines count."""
    sc = {"name": "G", "kind": "plot2d", "funcs": [], "span": None, "lets": [], "asks": [], "proves": [], "checks": []}
    for no, raw in enumerate(text.strip().splitlines(), 1):
        head, _, rest = raw.strip().partition(" ")
        if head == "func":
            m = re.fullmatch(r"(\w+)\((\w+)\)\s*=\s*(.*)", rest)
            sc["funcs"].append({"name": m[1], "var": m[2], "expr": _norm(m[3]), "line": no})
        elif head == "span":
            m = re.fullmatch(r"([\[(])(.+),(.+)([\])])", rest)
            sc["span"] = {"lo": _norm(m[2]), "hi": _norm(m[3]), "closed": [m[1] == "[", m[4] == "]"], "line": no}
        elif head in ("let", "ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            d = {"name": name, "expr": _call(expr), "line": no}
            if head == "let" and name[0].islower():
                sc["funcs"].append({**d, "var": "x"})
            else:
                sc[head + "s"].append(d)
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            sc["checks"].append({"name": name, "expr": _norm(expr), "line": no})
        elif head:
            raise ValueError(f"line {no}: {raw!r}")
    return sc


def solve(text: str) -> KernelResult:
    return Kernel().evaluate(plot(text))


def fails(text: str) -> KernelError:
    with pytest.raises(KernelError) as e:
        solve(text)
    return e.value


def forms(fact) -> tuple[str, str, str]:
    return fact.exact, fact.latex, fact.spoken


def table(result) -> dict[str, list[str]]:
    return {row.key: ["".join(run.s for run in cell) for cell in row.cells] for row in result.fig.tables["trend"].rows}


# ---------------------------------------------------------------- other polynomials


def test_repeated_root_keeps_both_pieces_and_is_no_extremum():
    r = solve("""
        func f(x) = x^3
        let g = deriv(f)
        span [-1, 1]
        ask x0 = root(g, 1)
        let O = at(f, x0)
        ask up = incr(f)
        ask top = max(f, span)
        ask where = argmax(f, span)
        ask low = argmin(f, span)
        prove a = localmax(f, O)
        prove b = localmin(f, O)
        prove c = rising(f, span)
        prove d = pos(g, span)
    """)
    assert r.facts["x0"].exact == "0"  # the double zero of 3x² is listed once
    assert [(p.tex, p.dir) for p in r.fig.pieces["f"]] == [(r"(-\infty,0)", "up"), (r"(0,+\infty)", "up")]
    # the pieces stay two (table, arcs), but the increasing interval is the whole line: x³ is
    # defined and continuous at 0, so it keeps rising across the stationary point
    assert forms(r.facts["up"]) == ("Interval(-oo, oo)", r"(-\infty,+\infty)", "负无穷到正无穷")
    assert (r.facts["top"].exact, r.facts["where"].exact, r.facts["low"].exact) == ("1", "{1}", "{-1}")
    assert [r.proofs[k].status for k in "abcd"] == ["refuted", "refuted", "proved", "refuted"]  # g(0) = 0 inside the span
    assert table(r) == {"x": ["x", r"(-\infty,0)", "0", r"(0,+\infty)"], "d": ["f'(x)", "+", "0", "+"],
                        "f": ["f(x)", r"\nearrow", "无极值", r"\nearrow"]}
    assert r.warnings == []


def test_zeros_are_listed_once_and_counted():
    text = """
        func f(x) = x^3 - 3*x + 2
        ask a = root(f, 1)
        ask b = root(f, 2)
        ask fac = factored(f)
    """
    r = solve(text)  # (x - 1)²(x + 2)
    assert (r.facts["a"].exact, r.facts["b"].exact) == ("-2", "1")
    assert r.facts["fac"].exact == "(x - 1)**2*(x + 2)" and r.facts["fac"].latex == r"\left(x - 1\right)^{2} \left(x + 2\right)"
    e = fails(text + "ask c = root(f, 3)")
    assert e.line == 5 and "2 real zeros" in e.msg


def test_derivative_without_real_zeros_is_one_piece():
    text = """
        func f(x) = x^3 + x
        let g = deriv(f)
        ask all = piece(f, 1)
        ask up = incr(f)
        prove s = pos(g, all)
        prove t = rising(f, all)
        prove u = falling(f, all)
    """
    r = solve(text)
    assert forms(r.facts["all"]) == ("Interval(-oo, oo)", r"(-\infty,+\infty)", "负无穷到正无穷")
    assert r.facts["up"].exact == "Interval(-oo, oo)" and len(r.fig.pieces["f"]) == 1
    assert [r.proofs[k].status for k in "stu"] == ["proved", "proved", "refuted"]
    assert table(r) == {"x": ["x", r"(-\infty,+\infty)"], "d": ["f'(x)", "+"], "f": ["f(x)", r"\nearrow"]}
    assert fails(text + "ask down = decr(f)").line == 8  # there is no decreasing interval to read out
    e = fails(text + "ask z = root(g, 1)")
    assert e.line == 8 and "no real zero" in e.msg
    assert fails(text + "ask p = piece(f, 2)").line == 8


def test_constant_function_is_flat():
    text = """
        func f(x) = 5
        let g = deriv(f)
        span [-2, 2]
        ask all = piece(f, 1)
        ask top = max(f, span)
        ask fx = expr(f)
        prove a = pos(f, span)
        prove b = neg(f, span)
        prove c = rising(f, span)
        prove d = pos(g, span)
    """
    r = solve(text)
    assert [(p.tex, p.dir) for p in r.fig.pieces["f"]] == [(r"(-\infty,+\infty)", "flat")]
    assert forms(r.facts["top"]) == ("5", "5", "五") and forms(r.facts["fx"]) == ("5", "5", "五")
    assert [r.proofs[k].status for k in "abcd"] == ["proved", "refuted", "refuted", "refuted"]  # g is zero everywhere
    assert table(r) == {"x": ["x", r"(-\infty,+\infty)"], "d": ["f'(x)", "0"], "f": ["f(x)", r"\rightarrow"]}
    assert len(r.fig.curves["f"].paths) == 1 and all(y == 5.0 for _, y in r.fig.curves["f"].paths[0])
    assert fails(text + "ask up = incr(f)").line == 11
    assert "every x" in fails(text + "ask at = argmax(f, span)").msg  # not a finite set of points
    e = fails(text + "ask z = root(g, 1)")  # g = 0: not finitely many zeros
    assert e.line == 11 and "zero everywhere" in e.msg


def test_quartic_alternates_and_ties():
    r = solve("""
        func f(x) = x^4 - 2*x^2
        span [-sqrt(2), sqrt(2)]
        ask up = incr(f)
        ask down = decr(f)
        ask top = max(f, span)
        ask tops = argmax(f, span)
        ask lows = argmin(f, span)
        ask r3 = root(f, 3)
    """)
    assert r.facts["up"].latex == r"(-1,0),\ (1,+\infty)" and r.facts["down"].spoken == "负无穷到负一，和零到一"
    assert r.facts["top"].exact == "0"
    assert forms(r.facts["tops"]) == ("{0, -sqrt(2), sqrt(2)}", r"- \sqrt{2},\ 0,\ \sqrt{2}", "负根号二、零或根号二")
    assert forms(r.facts["lows"]) == ("{-1, 1}", r"-1,\ 1", "负一或一")
    assert forms(r.facts["r3"]) == ("sqrt(2)", r"\sqrt{2}", "根号二")  # zeros -√2, 0 (double), √2
    assert table(r)["f"] == ["f(x)", r"\searrow", "极小值 -1", r"\nearrow", "极大值 0", r"\searrow", "极小值 -1", r"\nearrow"]
    assert r.fig.span.tex == r"[- \sqrt{2},\sqrt{2}]" and r.fig.span.x1 == 2 ** 0.5


# ---------------------------------------------------------------- extrema on closed intervals

CUBIC = """
    func f(x) = x^3 - 6*x
    let g = deriv(f)
    span [-2, 3]
    ask x1 = root(g, 1)
    ask x2 = root(g, 2)
    ask mid = piece(f, 2)
    ask right = piece(f, 3)
    let A = at(f, x1)
    let B = at(f, x2)
"""


def test_extrema_compare_ends_with_stationary_points():
    r = solve(CUBIC + """
        ask top = max(f, span)
        ask low = min(f, span)
        ask at1 = argmax(f, span)
        ask at2 = argmin(f, span)
        prove e1 = localmax(f, A)
        prove e2 = localmin(f, B)
        prove q = eq(low, -4*sqrt(2))
        check top == 9
        check low == -sqrt(32)
    """)
    assert forms(r.facts["top"]) == ("9", "9", "九") and r.facts["at1"].exact == "{3}"  # f(3) = 9 is larger than f(-√2) = 4√2
    assert forms(r.facts["low"]) == ("-4*sqrt(2)", r"- 4 \sqrt{2}", "负四倍根号二")
    assert forms(r.facts["at2"]) == ("{sqrt(2)}", r"\sqrt{2}", "根号二")
    assert r.facts["low"].float == pytest.approx(-5.656854249)
    assert (r.proofs["e1"].status, r.proofs["e2"].status, r.proofs["q"].status) == ("proved",) * 3
    assert r.proofs["e2"].spoken == "f(x) 在 x 等于根号二处取得极小值"
    assert r.proofs["e2"].board == r"$f(x)$ 在 $x=\sqrt{2}$ 处取得极小值"
    assert r.proofs["q"].spoken == "负四倍根号二等于负四倍根号二" and r.proofs["q"].board == r"$- 4 \sqrt{2}=- 4 \sqrt{2}$"
    assert r.checks["low"].ok and r.checks["top"].ok and r.warnings == []
    assert r.pts_exact["A"] == ("-sqrt(2)", "4*sqrt(2)") and r.fig.pts["A"].xtex == r"- \sqrt{2}" and r.fig.pts["A"].slope == 0.0


@pytest.mark.parametrize("extra, line, word", [
    ("ask m = max(f, mid)", 10, "closed"),  # (-√2, √2) is open
    ("ask m = argmin(f, mid)", 10, "closed"),
    ("ask m = max(f, right)", 10, "closed"),  # unbounded
    ("ask both = incr(f)\nask m = min(f, both)", 11, "more than one"),
    ("ask m = max(f, x1)", 10, "not an interval"),
    ("ask m = max(f)", 10, "wrong arguments"),
])
def test_extrema_need_one_bounded_closed_interval(extra, line, word):
    e = fails(CUBIC + extra)
    assert e.line == line and word in e.msg


def test_half_open_span_has_no_maximum():
    text = "func f(x) = x^2\nspan (-1, 2]\nask d = interval(span)\n"
    r = solve(text)
    assert forms(r.facts["d"]) == ("Interval.Lopen(-1, 2)", "(-1,2]", "负一到二") and r.fig.span.closed == (False, True)
    assert fails(text + "ask m = max(f, span)").line == 4


# ---------------------------------------------------------------- rising / falling, holds


def test_rising_and_falling():
    sc = plot(CUBIC + """
        ask up = incr(f)
        prove r1 = falling(f, mid)
        prove r2 = rising(f, mid)
        prove r3 = rising(f, up)
        prove r4 = rising(g, right)
        prove r5 = falling(f, span)
    """)
    r = Kernel().evaluate(sc)
    assert [r.proofs[f"r{i}"].status for i in range(1, 6)] == ["proved", "refuted", "proved", "proved", "refuted"]
    assert r.proofs["r1"].spoken == "f(x) 在区间负根号二到根号二上单调递减"
    assert r.proofs["r1"].board == r"$f(x)$ 在 $(- \sqrt{2},\sqrt{2})$ 上单调递减"
    assert r.proofs["r3"].spoken == "f(x) 在区间负无穷到负根号二，和根号二到正无穷上单调递增"
    assert r.proofs["r4"].spoken == "f(x) 的导数在区间根号二到正无穷上单调递增"
    assert r.proofs["r4"].board == r"$f'(x)$ 在 $(\sqrt{2},+\infty)$ 上单调递增"
    k = Kernel()
    rel = lambda fn, *a: Call(fn=fn, args=list(a))  # noqa: E731
    assert k.holds(sc, rel("falling", "f", "mid")) is True and k.holds(sc, rel("rising", "f", "span")) is False
    assert k.holds(sc, rel("neg", "g", "mid")) is True and k.holds(sc, rel("pos", "g", "up")) is True
    assert k.holds(sc, rel("eq", "x2", "sqrt(2)")) is True and k.holds(sc, rel("eq", "x1", "x2")) is False
    assert k.holds(sc, rel("localmax", "f", "B")) is False
    for bad in (rel("perp", "f", "g"), rel("pos", "f"), rel("pos", "h", "mid"), rel("localmax", "g", "A"), rel("eq", "mid", "x1")):
        with pytest.raises(KernelError):
            k.holds(sc, bad)


# ---------------------------------------------------------------- the reading table


@pytest.mark.parametrize("body, exact, tex, say", [
    ("1 - x^2", "1 - x**2", "1 - x^{2}", "一减 x 的平方"),
    ("-x^2 - x", "-x**2 - x", "- x^{2} - x", "负 x 的平方减 x"),
    ("x^3/3 - x^2/2", "x**3/3 - x**2/2", r"\dfrac{x^{3}}{3} - \dfrac{x^{2}}{2}", "三分之 x 的立方减二分之 x 的平方"),
    ("(x + 1)^2", "x**2 + 2*x + 1", "x^{2} + 2 x + 1", "x 的平方加二 x 加一"),  # bodies are expanded
    ("x^4 - 0.5*x", "x**4 - x/2", r"x^{4} - \dfrac{x}{2}", "x 的四次方减二分之 x"),
    ("x + 1/x", "x + 1/x", r"x + \dfrac{1}{x}", "x 加 x 分之一"),
    ("x*exp(x)", "x*exp(x)", "x e^{x}", "x 乘 e 的 x 次方"),
    ("e^x - x", "-x + exp(x)", "- x + e^{x}", "e 的 x 次方减 x"),
    ("x - ln(x)", "x - log(x)", r"x - \ln{\left(x \right)}", "x 减自然对数 x"),
    ("x*ln(x)", "x*log(x)", r"x \ln{\left(x \right)}", "x 乘自然对数 x"),
    ("sqrt(x)", "sqrt(x)", r"\sqrt{x}", "根号 x"),
    ("sin(x) + cos(x)", "sin(x) + cos(x)", r"\sin{\left(x \right)} + \cos{\left(x \right)}", "正弦 x 加余弦 x"),
])
def test_expression_forms(body, exact, tex, say):
    assert forms(solve(f"func f(x) = {body}\nask fx = expr(f)").facts["fx"]) == (exact, tex, say)


def test_names_of_derivatives():
    r = solve("""
        func f(x) = x^4
        let g = deriv(f)
        let h = deriv(g)
        let k = deriv(h)
        span [1, 2]
        ask hx = expr(h)
        prove a = pos(h, span)
        prove b = rising(k, span)
    """)
    assert {n: c.tex for n, c in r.fig.curves.items()} == {"f": "f(x)", "g": "f'(x)", "h": "f''(x)", "k": "f^{(3)}(x)"}
    assert r.facts["hx"].exact == "12*x**2"
    assert r.proofs["a"].spoken == "在区间一到二上，f(x) 的二阶导数大于零"
    assert r.proofs["a"].board == "在 $[1,2]$ 上，$f''(x)>0$"
    assert r.proofs["b"].spoken == "f(x) 的三阶导数在区间一到二上单调递增"


def test_scalar_forms_and_approximate_reading():
    r = solve("""
        func f(x) = x*exp(x)
        let g = deriv(f)
        span [1/2, 3]
        ask x1 = root(g, 1)
        ask y1 = value(f, x1)
        ask half = val(lo)
        ask sum = val(lo + hi^2)
        ask dom = interval(span)
        ask odd = val(sin(1))
    """)
    assert forms(r.facts["y1"]) == ("-exp(-1)", r"- \dfrac{1}{e}", "负 e 分之一")
    assert forms(r.facts["half"]) == ("1/2", r"\dfrac{1}{2}", "二分之一") and r.facts["half"].float == 0.5
    assert r.facts["sum"].exact == "19/2" and r.facts["sum"].spoken == "二分之十九"
    assert forms(r.facts["dom"]) == ("Interval(1/2, 3)", r"[\dfrac{1}{2},3]", "二分之一到三") and r.facts["dom"].float is None
    assert r.facts["odd"].spoken == "正弦一" and r.facts["odd"].float == pytest.approx(0.841470985)
    assert r.warnings == []


# ---------------------------------------------------------------- beyond polynomials: computed when possible


def test_logarithm_has_a_domain():
    text = """
        func f(x) = x - ln(x)
        span [1/2, 2]
        ask down = decr(f)
        ask up = incr(f)
        ask low = min(f, span)
        ask at = argmin(f, span)
        prove a = falling(f, down)
    """
    r = solve(text)
    assert (r.facts["down"].latex, r.facts["up"].latex) == ("(0,1)", r"(1,+\infty)")
    assert (r.facts["low"].exact, r.facts["at"].exact, r.proofs["a"].status) == ("1", "{1}", "proved")
    assert table(r) == {"x": ["x", "(0,1)", "1", r"(1,+\infty)"], "d": ["f'(x)", "-", "0", "+"],
                        "f": ["f(x)", r"\searrow", "极小值 1", r"\nearrow"]}
    assert all(x > 0 for path in r.fig.curves["f"].paths for x, _ in path)
    assert "not defined at" in fails(text + "ask bad = value(f, lo - 1)").msg
    assert fails(text + "let P = at(f, 0)").line == 8
    wide = text.replace("span [1/2, 2]", "span [-1, 2]")
    assert "not defined on the whole" in fails(wide).msg  # the minimum on [-1, 2] does not exist


def test_pole_splits_the_domain():
    r = solve("""
        func f(x) = x + 1/x
        span [1/2, 2]
        ask down = decr(f)
        ask top = max(f, span)
        ask at = argmax(f, span)
        ask low = min(f, span)
        prove a = falling(f, down)
        prove b = pos(f, span)
    """)
    assert r.facts["down"].latex == r"(-1,0),\ (0,1)"
    assert forms(r.facts["top"]) == ("5/2", r"\dfrac{5}{2}", "二分之五") and r.facts["at"].spoken == "二分之一或二"
    assert r.facts["low"].exact == "2" and (r.proofs["a"].status, r.proofs["b"].status) == ("proved", "proved")
    t = table(r)
    assert t["x"] == ["x", r"(-\infty,-1)", "-1", "(-1,0)", "0", "(0,1)", "1", r"(1,+\infty)"]
    assert t["d"] == ["f'(x)", "+", "0", "-", "无定义", "-", "0", "+"]
    assert t["f"] == ["f(x)", r"\nearrow", "极大值 -2", r"\searrow", "无定义", r"\searrow", "极小值 2", r"\nearrow"]
    assert len(r.fig.curves["f"].paths) == 2 and r.warnings == []


def test_what_cannot_be_listed_is_an_error_or_unknown_never_a_guess():
    periodic = """
        func f(x) = sin(x)
        span [1, 2]
        ask v = value(f, pi/6)
        prove a = pos(f, span)
        prove b = neg(f, span)
        prove c = rising(f, span)
    """
    r = solve(periodic)
    assert r.facts["v"].exact == "1/2"
    # no finite list of zeros: positive on [1, 2] cannot be proved, negative is refuted by a sample
    assert [r.proofs[k].status for k in "abc"] == ["unknown", "refuted", "unknown"]
    assert r.fig.curves["f"].paths and "f" not in r.fig.pieces and r.fig.tables == {}
    assert any("no monotonic pieces for f" in w for w in r.warnings)
    for extra in ("ask p = piece(f, 1)", "ask z = root(f, 1)", "ask u = incr(f)", "ask m = max(f, span)"):
        assert fails(periodic + extra).line == 7
    e = fails("func f(x) = x^3 - 3*x + 1\nask z = root(f, 1)")  # three real zeros, none in radicals
    assert e.line == 2 and "closed form" in e.msg
    assert "piecewise" in fails("func f(x) = abs(x - 1)\nask p = piece(f, 1)").msg


# ---------------------------------------------------------------- the whitelist grammar


@pytest.mark.parametrize("body", [
    "__import__('os').system('true')", "x.__class__", "().__class__", "lambda: 1", "open(\"f\")", "exec(x)", "eval(x)",
    "f(x)", "getattr(x, 1)", "x; x", "x if x else 1", "[x]", "{x}", "x = 1", "x == 1", "x and 1", "x @ x", "x // 2", "x % 2",
    "3x", "2(x+1)", "x x", "y", "X", "lo", "sqrt(x, 2)", "sqrt()", "asin(x)", "log(x)", "x^x", "x^(1/x)", "(-2)^x", "x^100",
    "x^(1/100)", "10^10^10", "1/0", "0^-1", "1" + "0" * 12, "ln(-1)", "sqrt(-2)", "", "x +", "x" + "+x" * 120, "x°", "√x", "π",
])
def test_grammar_rejects(body):
    e = fails(f"func g(x) = x\nfunc f(x) = {body}")
    assert e.line == 2


@pytest.mark.parametrize("body, exact", [
    ("x^2", "x**2"), ("x**2", "x**2"), ("-x^2", "-x**2"), ("2^-1*x", "x/2"), ("x^(1/2)", "sqrt(x)"), ("e^x", "exp(x)"),
    ("2^(x-1)", "2**x/2"), ("exp(-x^2)", "exp(-x**2)"), ("pi*x", "pi*x"), ("e", "E"), ("abs(x)", "Abs(x)"),
    ("ln(x)/x", "log(x)/x"), ("tan(x)", "tan(x)"), ("(((x)))", "x"), ("1.5*x", "3*x/2"), ("+x", "x"),
])
def test_grammar_accepts(body, exact):
    assert str(func_expr.parse_body(body)) == exact


def test_scalars_know_only_scene_names():
    names = {"lo": func_expr.parse("-2", lambda n: None)}
    assert str(func_expr.parse_number("lo^3 - 3*lo", names)) == "-2"
    for text in ("x", "hi", "f", "lo.real", "__import__('os')"):
        with pytest.raises(KernelError):
            func_expr.parse_number(text, names, 7)
    assert fails("func f(x) = x\nask a = val(x)").line == 2  # x is not a number
    assert fails("func f(x) = x\nask a = val(b)\nask b = val(1)").line == 2  # used before it is defined
    assert fails("func f(x) = x\nask i = piece(f, 1)\nask a = val(i + 1)").line == 3  # an interval is not a scalar


# ---------------------------------------------------------------- statements, names, lines


@pytest.mark.parametrize("text, line", [
    ("func f(x) = x\nfunc f(x) = x^2", 2),  # defined twice
    ("func f(x) = x\nask f = val(1)", 2),
    ("func f(x) = x\nask a = val(1)\nprove a = eq(a, 1)", 3),
    ("func f(x) = x\nlet A = at(f, 1)\nlet A = at(f, 2)", 3),
    ("func x(x) = x", 1), ("func e(x) = x", 1), ("func ff(x) = x", 1), ("func F(x) = x", 1),  # function names
    ("func f(t) = t", 1),  # the variable is x
    ("func f(x) = x\nask lo = val(1)", 2), ("func f(x) = x\nask span = val(1)", 2), ("func f(x) = x\nask pi = val(1)", 2),
    ("func f(x) = x\nask sqrt = val(1)", 2),
    ("let g = deriv(f)\nfunc f(x) = x", 1),  # source order: f does not exist yet
    ("func f(x) = x\nlet g = at(f, 1)", 2), ("func f(x) = x\nlet g = deriv(f, f)", 2),
    ("func f(x) = x\nlet A = deriv(f)", 2), ("func f(x) = x\nlet A = at(f)", 2), ("func f(x) = x\nlet a1b = at(f, 1)", 2),
    ("func f(x) = x\nlet A = at(f, x1)\nask x1 = root(f, 1)", 2),  # x1 comes later
    ("func f(x) = x\nask a = val(lo)", 2),  # no span yet
    ("func f(x) = x\nask a = interval(span)", 2),
    ("func f(x) = x\nask a = val(lo)\nspan [0, 1]", 2),
    ("func f(x) = x\nspan [2, 1]", 2), ("func f(x) = x\nspan [1, 1]", 2), ("func f(x) = x\nspan [0, x]", 2),
    ("func f(x) = x\nask a = slope(f, 1)", 2), ("func f(x) = x\nask a = dihedral(f, 1)", 2),  # not plot2d measures
    ("func f(x) = x\nask a = root(f)", 2), ("func f(x) = x\nask a = root(f, 0)", 2), ("func f(x) = x\nask a = root(f, k)", 2),
    ("func f(x) = x\nask a = root(f, 1.5)", 2), ("func f(x) = x\nask a = expr(f, 1)", 2), ("func f(x) = x\nask a = expr(h)", 2),
    ("func f(x) = x\nask a = value(f)", 2), ("func f(x) = 1/x\nask a = value(f, 0)", 2),
    ("func f(x) = x\nask a = val(1)\nprove p = pos(f, a)", 3), ("func f(x) = x\nprove p = localmax(f, A)", 2),
    ("func f(x) = x\nask a = val(1)\ncheck b == 1", 3),  # no such ask
    ("func f(x) = x\nask i = piece(f, 1)\ncheck i == 1", 3),  # only numbers are checked
    ("func f(x) = x\nask a = val(1)\ncheck a == q", 3),
])
def test_bad_statements_carry_their_line(text, line):
    assert fails(text).line == line


def test_checks_compare_exact_values():
    r = solve("""
        func f(x) = x^2 - 2
        ask z = root(f, 2)
        ask v = value(f, 3)
        check z == sqrt(8)/2
        check v == 8
    """)
    assert r.checks["z"].ok and (r.checks["z"].expected, r.checks["z"].got) == ("sqrt(2)", "sqrt(2)")
    assert (r.checks["v"].ok, r.checks["v"].expected, r.checks["v"].got) == (False, "8", "7")
    assert r.facts["v"].exact == "7" and any("kernel value kept" in w for w in r.warnings)


def test_a_figure_without_functions_or_points_is_still_a_figure():
    r = solve("ask a = val(2^10)")
    assert r.facts["a"].spoken == "一千零二十四" and r.fig.curves == {} and r.fig.tables == {} and r.fig.span is None
    assert r.fig.window.x0 < 0 < r.fig.window.x1 and r.fig.window.y0 < 0 < r.fig.window.y1


# ---------------------------------------------------------------- engine behaviour


def test_results_are_cached_by_content_and_handed_out_as_copies():
    sc = plot(CUBIC + "ask top = max(f, span)")
    a = func.evaluate(sc)
    a.facts["top"].spoken = "改了"
    a.fig.curves["f"].paths.clear()
    b = Kernel().evaluate(sc)
    assert b.facts["top"].spoken == "九" and b.fig.curves["f"].paths
    assert func.holds(sc, Call(fn="eq", args=["top", "9"])) is True
    assert func.holds(sc, {"fn": "eq", "args": ["top", "8"], "kw": {}}) is False


def test_cold_solve_is_fast_and_reports_its_time():
    sc = plot(CUBIC + "ask top = max(f, span)\nask low = argmin(f, span)\nprove p = localmax(f, A)")
    func._cache.clear()
    t = time.perf_counter()
    r = func.evaluate(sc)
    assert time.perf_counter() - t < 1.0 and 0 < r.elapsed_ms < 1000


def test_a_slow_statement_times_out_with_its_line(monkeypatch):
    def slow(text, line=None):
        time.sleep(0.3)
        return func_expr.parse_body(text, line)

    monkeypatch.setattr(func, "parse_body", slow)
    with pytest.raises(KernelTimeout) as e:
        func.evaluate(plot("ask a = val(1)\nfunc f(x) = x + 41"), op_timeout_s=0.05)
    assert e.value.line == 2
    assert func.evaluate(plot("func f(x) = x + 42"), op_timeout_s=None).fig.curves["f"].tex == "f(x)"  # None = no limit


# ================================================================ regressions: independent v0.2 review
# Every expected value below was worked out by hand (the derivation is in the comment next to it),
# not read off the kernel.

# ---------------------------------------------------------------- 7: incr / decr across a stationary point


def test_cubic_rises_on_the_whole_line():
    """f = x³, f' = 3x² ≥ 0 with the one zero x = 0, where f is defined: increasing on (-∞, +∞)."""
    r = solve("""
        func f(x) = x^3
        ask up = incr(f)
        ask p1 = piece(f, 1)
        ask p2 = piece(f, 2)
    """)
    assert forms(r.facts["up"]) == ("Interval(-oo, oo)", r"(-\infty,+\infty)", "负无穷到正无穷")
    # the partition itself is unchanged: table columns, arc(f,1) / arc(f,2) and piece() still see two pieces
    assert (r.facts["p1"].latex, r.facts["p2"].latex) == (r"(-\infty,0)", r"(0,+\infty)")
    assert [(p.tex, p.dir) for p in r.fig.pieces["f"]] == [(r"(-\infty,0)", "up"), (r"(0,+\infty)", "up")]
    assert table(r)["f"] == ["f(x)", r"\nearrow", "无极值", r"\nearrow"]


def test_falling_cubic():
    """f = -x³: f' = -3x² ≤ 0, decreasing on the whole line, no increasing interval."""
    text = """
        func f(x) = -x^3
        ask down = decr(f)
    """
    assert forms(solve(text).facts["down"]) == ("Interval(-oo, oo)", r"(-\infty,+\infty)", "负无穷到正无穷")
    assert "no increasing interval" in fails(text + "ask up = incr(f)").msg


def test_double_zero_next_to_a_turning_point():
    """f = x⁴ - 4x³, f' = 4x²(x - 3): zeros 0 (double, no change of direction) and 3 (minimum).
    f' < 0 on (-∞, 0) and (0, 3), f' > 0 on (3, +∞): decreasing on (-∞, 3), increasing on (3, +∞)."""
    r = solve("""
        func f(x) = x^4 - 4*x^3
        ask down = decr(f)
        ask up = incr(f)
    """)
    assert forms(r.facts["down"]) == ("Interval.open(-oo, 3)", r"(-\infty,3)", "负无穷到三")
    assert forms(r.facts["up"]) == ("Interval.open(3, oo)", r"(3,+\infty)", "三到正无穷")
    assert [p.dir for p in r.fig.pieces["f"]] == ["down", "down", "up"]


def test_only_the_touching_same_direction_pieces_are_joined():
    """f = x⁵ - 5x³/3, f' = 5x²(x² - 1): zeros -1, 0, 1. Up, down, down, up: the two falling pieces
    join into (-1, 1); the two rising ones are apart and stay listed one by one."""
    r = solve("""
        func f(x) = x^5 - 5*x^3/3
        ask down = decr(f)
        ask up = incr(f)
    """)
    assert forms(r.facts["down"]) == ("Interval.open(-1, 1)", "(-1,1)", "负一到一")
    assert forms(r.facts["up"]) == ("Union(Interval.open(-oo, -1), Interval.open(1, oo))", r"(-\infty,-1),\ (1,+\infty)",
                                    "负无穷到负一，和一到正无穷")


def test_a_hole_in_the_domain_keeps_the_pieces_apart():
    """f = 1/x falls on (-∞, 0) and on (0, +∞) but not across 0, where it is not defined."""
    r = solve("""
        func f(x) = 1/x
        ask down = decr(f)
    """)
    assert forms(r.facts["down"]) == ("Union(Interval.open(-oo, 0), Interval.open(0, oo))", r"(-\infty,0),\ (0,+\infty)",
                                      "负无穷到零，和零到正无穷")


def test_p03_is_unchanged():
    """x³ - 3x + 1: the rising pieces (-∞, -1) and (1, +∞) have a falling piece between them."""
    r = solve("""
        func f(x) = x^3 - 3*x + 1
        ask up = incr(f)
        ask down = decr(f)
    """)
    assert (r.facts["up"].latex, r.facts["down"].latex) == (r"(-\infty,-1),\ (1,+\infty)", "(-1,1)")
