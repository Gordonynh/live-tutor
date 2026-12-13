"""WP5-D: the text side of claim extraction (``boardscript.claims``)."""

from __future__ import annotations

import pytest

from boardscript import claims as cl
from boardscript.general import _interval_tex, bound_positions, plain_math_cell
from boardscript.nodes import Slot


@pytest.mark.parametrize("tex, rel", [
    ("a_{10}=29", True), ("1<x<3", True), ("x\\le 2", True), ("x\\leq 2", True), ("x\\in(1,3)", True),
    ("x\\approx 1.41", True), ("S_{10}", False), ("\\left(x+1\\right)", False), ("x^{a=b}", False),
    ("\\text{x=1}", False), ("\\lefteqn{x}", False), ("x\\neq 0", True), ("\\{x\\mid x>0\\}", False),
])
def test_has_relation(tex, rel):
    assert cl.has_relation(tex) is rel


def test_split_eq_steps_and_separators():
    assert cl.split_eq("x^2=4 \\Rightarrow x=2") == [("x^2=4", False), ("x=2", True)]
    assert cl.split_eq("a=1，b=2") == [("a=1", False), ("b=2", False)]
    assert cl.split_eq("a=1\\quad b=2 \\therefore c=3") == [("a=1", False), ("b=2", False), ("c=3", True)]
    assert cl.split_eq("f(x)=\\frac{1}{x}，x\\ne 0") == [("f(x)=\\frac{1}{x}", False), ("x\\ne 0", False)]
    assert cl.split_eq("\\{1，2\\}=A") == [("\\{1，2\\}=A", False)]  # inside braces: not a separator
    assert cl.split_eq("⇒ x=1") == [("x=1", False)]
    assert cl.split_eq("x=1，\\therefore y=2") == [("x=1", False), ("y=2", True)]



def test_a_list_of_relations_cut_by_ascii_commas_is_one_claim_each():
    """2026-12-13 (g02: ``a_1=3,\\quad a_2=6`` was one unreadable claim): ASCII commas and semicolons at the top level cut a
    list of relations; inside brackets, or when a piece is not a relation, they do not."""
    assert cl.split_eq("2^6=64,\\quad 64-1=63") == [("2^6=64", False), ("64-1=63", False)]
    assert cl.split_eq("a_1=3, a_2=6; a_3=12") == [("a_1=3", False), ("a_2=6", False), ("a_3=12", False)]
    assert cl.split_eq("\\sin\\alpha=\\frac{2}{\\sqrt{5}},\\ \\cos\\alpha=\\frac{1}{\\sqrt{5}}") == \
        [("\\sin\\alpha=\\frac{2}{\\sqrt{5}}", False), ("\\cos\\alpha=\\frac{1}{\\sqrt{5}}", False)]
    assert cl.split_eq("x\\in(1,2)") == [("x\\in(1,2)", False)]
    assert cl.split_eq("x=1,2") == [("x=1,2", False)]
    assert cl.split_eq("x^2=4 \\Rightarrow x=2,") == [("x^2=4", False), ("x=2", True)]


def test_a_bracketed_condition_after_a_relation():
    """2026-12-13 (g03: ``a_n=S_n-S_{n-1}\\ (n\\geq2)`` was one unreadable claim): a bracket at the end of a relation that
    holds relations in one unknown is its condition; a factor, a point, an interval or a bracket that is a side is not."""
    assert cl.split_when(r"a_n=S_n-S_{n-1}\ (n\geq2)") == ("a_n=S_n-S_{n-1}", [r"n\geq2"])
    assert cl.split_when(r"a_n=2n+1\quad(n\ge2,\ n\in\mathbb{N}^*)") == ("a_n=2n+1", [r"n\ge2", r"n\in\mathbb{N}^*"])
    assert cl.split_when(r"(n\ge2)") == ("", [r"n\ge2"])
    assert cl.split_when(r"\cos\alpha=\frac45\left(0<\alpha<\frac{\pi}{2}\right)") == (r"\cos\alpha=\frac45", [r"0<\alpha<\frac{\pi}{2}"])
    for keep in (r"y=(x-1)(x-3)", r"x\in(1,2)", r"P(X=2)", r"x>(y>2)", r"a=(x>y)", r"x+1"):
        assert cl.split_when(keep) == (keep, [])
    assert cl.strip_when(r"a_n=S_n-S_{n-1}\ (n\geq2)") == "a_n=S_n-S_{n-1}"


def test_a_formula_name_is_no_number():
    from boardscript.compiler import spoken_numbers

    assert spoken_numbers("代入二倍角公式") == [] and spoken_numbers("三倍角") == []
    assert spoken_numbers("是它的二倍") == [("二", "2")]


def test_continuation_and_last_side():
    assert cl.continues("=3n-1") and cl.continues(" \\le 5") and not cl.continues("a_n=3n-1")
    assert not cl.continues("\\left(x\\right)")
    assert cl.last_side("a_n=a_1+(n-1)d") == "a_1+(n-1)d"
    assert cl.last_side("x=1 \\Rightarrow y=2") == "2"
    assert cl.last_side("x+1") == "x+1"


def test_joiners():
    assert cl.joiner(" 或 ") == "any" and cl.joiner("且") == "all" and cl.joiner("，") == "all"
    assert cl.joiner("所以") is None


def test_relation_words():
    assert cl.relation_words("所以 f(x) 在区间上单调递增，最大值为") == ["单调", "递增", "最大"]
    assert cl.relation_words("先写通项") == []


def test_numbers():
    assert cl.numval("1.5") == "3/2" and cl.numval("0.25") == "1/4" and cl.numval(" -4 ") == "-4"
    assert cl.numval("2*sqrt(6)/3") == "2*sqrt(6)/3"
    assert cl.same_number("3/2", "1.5")
    assert cl.digits("a_{10}=2+9\\times 3") == {"10", "2", "9", "3"}
    assert cl.set_values("{1, 3}") == ["1", "3"]
    assert cl.set_values("Interval.open(-1, 4)") == ["-1", "4"]
    assert cl.set_values("Union(Interval.open(-oo, -1), Interval.open(4, oo))") == ["-1", "4"]


def test_coordinates():
    assert cl.COORD_RE.search("点 (1, 2) 在直线上") and cl.COORD_RE.search("（-1.5，2）")
    assert not cl.COORD_RE.search("f(x) 在 (a, b) 上")


def test_head_func():
    funcs = {"a": "n", "f": "x", "S": "n"}
    assert cl.head_func("a_n", funcs) == ("a", "n", "sub")
    assert cl.head_func("$a_{n}$", funcs) == ("a", "n", "sub")
    assert cl.head_func("f(x)", funcs) == ("f", "x", "call")
    assert cl.head_func("a_k", funcs) is None and cl.head_func("g(x)", funcs) is None


def test_table_bindings_rows_and_columns():
    heads = [["n", "1", "2"], ["a_n", "2", "5"], ["S_n", "2", "7"]]
    values = [[None, "1", "2"], [None, "2", "5"], [None, "2", None]]
    got = cl.table_bindings(heads, values, {"a": "n", "S": "n"})
    assert [(c.row, c.col, c.tex) for c in got] == [(1, 1, "a_{1}=2"), (1, 2, "a_{2}=5"), (2, 1, "S_{1}=2")]
    heads = [["x", "f(x)"], ["0", "1"], ["2", "5"]]
    values = [[None, None], ["0", "1"], ["2", "5"]]
    got = cl.table_bindings(heads, values, {"f": "x"})
    assert [c.tex for c in got] == ["f(0)=1", "f(2)=5"]
    assert cl.table_bindings([["甲", "乙"]], [[None, None]], {"f": "x"}) == []


def test_helpers_of_general():
    assert plain_math_cell(["a_n"]) and plain_math_cell(["-3"]) and plain_math_cell([Slot("=", "W", "a")])
    assert not plain_math_cell(["甲"]) and not plain_math_cell(["$x$ 与 y"]) and not plain_math_cell([])
    assert _interval_tex("-inf", "5", (False, True)) == "(-\\infty,5]"
    assert _interval_tex("sqrt(2)", "inf", (True, False)) == "[\\sqrt{2},+\\infty)"
    assert bound_positions("sum", 4) == {1} and bound_positions("solve", 2) == {1} and bound_positions("value", 2) == set()
