"""line1d kernel (docs/V05-ARCH.md §2.3.2): sets from calc facts (read back from ``Fact.exact`` without
sympify) and literal spans, segments with open / closed / infinite ends, nice ticks that include every end
and point, the window one step beyond, and the errors (lo > hi, missing facts, wrong kinds)."""

from __future__ import annotations

import pytest

from kernel import Kernel, KernelError
from kernel import line1d as ld


def C(fn: str, *args: str) -> dict:
    return {"fn": fn, "args": list(args), "kw": {}}


CALC = {"name": "W", "kind": "calc", "vars": [{"name": "x", "domain": "real", "cond": None, "line": 1}],
        "funcs": [], "lets": [], "proves": [], "checks": [],
        "asks": [{"name": "s", "expr": C("solve", "lt(x**2-3*x-4,0)", "x"), "line": 2},
                 {"name": "r", "expr": C("solve", "eq(x**2-4*x+3,0)", "x"), "line": 3},
                 {"name": "u", "expr": C("solve", "ge(x**2-2,0)", "x"), "line": 4},
                 {"name": "a10", "expr": C("value", "29"), "line": 5},
                 {"name": "h", "expr": C("solve", "eq(2*x-1,0)", "x"), "line": 6}]}


@pytest.fixture(scope="module")
def k():
    return Kernel()


@pytest.fixture(scope="module")
def given(k):
    return {f"W.{n}": f for n, f in k.evaluate(CALC).facts.items()}


def line(sets=(), pts=(), given=None) -> dict:
    ln = iter(range(1, 99))
    return {"name": "N", "kind": "line1d", "given": given or {},
            "sets": [{"name": n, "src": src, "lo": lo, "hi": hi, "closed": cl, "line": next(ln)} for n, src, lo, hi, cl in sets],
            "pts": [{"name": n, "src": src, "index": i, "expr": e, "line": next(ln)} for n, src, i, e in pts]}


def FROM(name, src):
    return (name, src, None, None, None)


def SPAN(lo, hi, closed=(True, True)):
    return ("span", None, lo, hi, list(closed))


def check_window(fig) -> None:
    x0, x1 = fig.window
    assert x0 < x1
    vs = [t.v for t in fig.ticks]
    assert vs == sorted(vs) and len(set(vs)) == len(vs) and all(x0 <= v <= x1 for v in vs)
    ends = [e for segs in fig.sets.values() for s in segs for e in (s.lo, s.hi) if e is not None]
    for e in ends + [p.x for p in fig.pts.values()]:
        assert x0 < e < x1 and e in vs  # every end / point is a tick and strictly inside


def test_open_interval_from_calc(k, given):
    fig = k.evaluate(line([FROM("s", "W.s")], given=given)).fig
    assert fig.sets["s"][0].model_dump() == {"lo": -1.0, "hi": 4.0, "lo_open": True, "hi_open": True,
                                             "lo_tex": "-1", "hi_tex": "4"}
    assert fig.window == (-2.0, 5.0) and [t.v for t in fig.ticks] == [-2, -1, 0, 1, 2, 3, 4, 5]
    check_window(fig)


def test_infinite_ends_and_exact_irrational_ticks(k, given):
    fig = k.evaluate(line([FROM("u", "W.u")], given=given)).fig
    left, right = fig.sets["u"]
    assert (left.lo, left.lo_open, left.lo_tex, left.hi_open, left.hi_tex) == (None, True, None, False, r"- \sqrt{2}")
    assert (right.hi, right.hi_open, right.lo_tex) == (None, True, r"\sqrt{2}")
    ticks = {t.v: t.tex for t in fig.ticks}
    assert ticks[left.hi] == r"- \sqrt{2}" and ticks[right.lo] == r"\sqrt{2}"
    check_window(fig)


def test_finite_set_points_and_index(k, given):
    fig = k.evaluate(line([FROM("r", "W.r")], [("A", "W.r", 2, None), ("B", None, None, "3/2"), ("C", "W.a10", None, None),
                                               ("H", "W.h", None, None)], given=given)).fig
    assert [(s.lo, s.hi, s.lo_open, s.hi_open) for s in fig.sets["r"]] == [(1.0, 1.0, False, False), (3.0, 3.0, False, False)]
    assert fig.pts["A"].model_dump() == {"x": 3.0, "tex": "3"}
    assert fig.pts["B"].model_dump() == {"x": 1.5, "tex": r"\dfrac{3}{2}"}
    assert fig.pts["H"].tex == r"\dfrac{1}{2}" and fig.pts["C"].x == 29.0
    check_window(fig)


def test_literal_span_closed_and_half_open(k):
    fig = k.evaluate(line([SPAN("-2", "5")])).fig
    assert fig.sets["span"][0].model_dump() == {"lo": -2.0, "hi": 5.0, "lo_open": False, "hi_open": False,
                                                "lo_tex": "-2", "hi_tex": "5"}
    fig = k.evaluate(line([SPAN("-inf", "sqrt(2)", (False, True))])).fig
    s = fig.sets["span"][0]
    assert (s.lo, s.lo_open, s.hi_open, s.hi_tex) == (None, True, False, r"\sqrt{2}")
    check_window(fig)


def test_whole_line_and_single_point(k):
    fig = k.evaluate(line([SPAN("-inf", "inf", (False, False))])).fig
    assert fig.sets["span"][0].lo is None and fig.sets["span"][0].hi is None
    assert fig.window[0] < -4 and fig.window[1] > 4
    fig = k.evaluate(line([SPAN("2", "2")])).fig
    check_window(fig)


def test_step_is_nice_and_the_window_one_step_out(k):
    fig = k.evaluate(line([SPAN("0", "1000")])).fig
    vs = [t.v for t in fig.ticks]
    steps = {round(b - a, 9) for a, b in zip(vs, vs[1:])}
    assert steps == {200.0} and fig.window == (-200.0, 1200.0)
    fig = k.evaluate(line([SPAN("1/3", "1/2")])).fig  # fractional content: decimal grid + exact ends
    texs = {t.v: t.tex for t in fig.ticks}
    assert texs[round(1 / 3, 9)] == r"\dfrac{1}{3}" and texs[0.5] == r"\dfrac{1}{2}"
    check_window(fig)


def test_nice_step():
    assert [int(ld.nice_step(w)) if ld.nice_step(w) >= 1 else float(ld.nice_step(w)) for w in (5, 7, 10, 30, 0.4)] == \
        [1, 1, 2, 5, 0.05]
    assert ld.nice_step(2, whole=True) == 1


@pytest.mark.parametrize("text, want", [
    ("Interval.open(-1, 4)", "Interval.open(-1, 4)"),
    ("Interval(-1, 4)", "Interval(-1, 4)"),
    ("Interval.Lopen(-oo, 2)", "Interval(-oo, 2)"),
    ("Interval.Ropen(1, 3)", "Interval.Ropen(1, 3)"),
    ("Union(Interval.open(-oo, -sqrt(2)), Interval(2*sqrt(6)/3, oo))", "Union(Interval.open(-oo, -sqrt(2)), Interval(2*sqrt(6)/3, oo))"),
    ("{1, 3}", "{1, 3}"),
    ("{-1/2, E, log(2)}", "{-1/2, E, log(2)}"),
    ("EmptySet", "EmptySet"),
    ("Reals", "Interval(-oo, oo)"),
])
def test_read_set(text, want):
    assert str(ld.read_set(text)) == want


@pytest.mark.parametrize("text", ["ImageSet(Lambda(n, 2*n*pi), Integers)", "__import__('os')", "{x, 1}",
                                  "Complement(Reals, {0})", "Interval(0, open(1))"])
def test_read_set_refuses_anything_else(text):
    with pytest.raises(KernelError):
        ld.read_set(text)


@pytest.mark.parametrize("sc, line_no, words", [
    (line([SPAN("5", "-2")]), 1, "大于右端"),
    (line([SPAN("2", "2", (True, False))]), 1, "闭区间"),
    (line([FROM("s", "W.zz")]), 1, "不存在"),
    (line([FROM("s", "W.s")], [("A", "W.s", 1, None)]), 2, "是区间"),
    (line([FROM("r", "W.r")], [("A", "W.r", 3, None)]), 2, "没有第 3 个"),
    (line([FROM("r", "W.r")], [("A", "W.r", None, None)]), 2, "第几个"),
])
def test_errors(k, given, sc, line_no, words):
    sc["given"] = given if "W.zz" not in str(sc) else {}
    with pytest.raises(KernelError) as e:
        k.evaluate(sc)
    assert e.value.line == line_no and words in e.value.msg


def test_holds_is_refused(k, call):
    with pytest.raises(KernelError, match="关系"):
        k.holds(line([SPAN("0", "1")]), call("eq(1, 1)"))


def test_parser_output_with_given(k, given):
    bs = pytest.importorskip("boardscript")
    s = bs.parse("fig N line1d\n  from W.s\n  pt A = W.r:1\n  pt B = 3/2\n")
    sc = s.scenes[0].model_copy(update={"given": {"W.s": given["W.s"], "W.r": given["W.r"]}})
    fig = k.evaluate(sc).fig
    assert fig.pts["A"].x == 1.0 and fig.sets["s"][0].lo == -1.0
    check_window(fig)
