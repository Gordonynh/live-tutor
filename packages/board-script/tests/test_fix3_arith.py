"""FIX3 §5: the arithmetic a line states with slots is evaluated (``boardscript.arith``).

Rule 2 makes every number a kernel value; these tests are about true numbers in a false statement:
½(5 − 4×1) = 0, 109°28′ < 107°, 「三分之二乘四分之一，等于六分之五」."""

from fractions import Fraction as F

import pytest

from boardscript import compile_detailed, lint
from boardscript.arith import Opaque, Val, check_board, check_spoken, number


def v(x, text="{=F.x}") -> Val:
    return Val(F(x) if not isinstance(x, float) else x, text)


def errors(src, kernel, index):
    return [(d.line, d.rule) for d in lint(src, kernel, index) if d.severity == "error"]


# ---------------------------------------------------------------- the checker by itself

@pytest.mark.parametrize("parts, bad", [
    (["$", v(4), "+", v(0), "=", v(4), "$"], 0),
    (["$", v(4), "+", v(1), "=", v(4), "$"], 1),
    (["价层电子对数：$", v(3), "+", v(1), "=", v(4), "$"], 0),
    (["$\\dfrac{1}{2}(", v(4), "-", v(4), "\\times", v(1), ")=", v(0), "$"], 0),
    (["$\\dfrac{1}{2}(", v(5), "-", v(4), "\\times", v(1), ")=", v(0), "$"], 1),  # ½(5 − 4×1) is ½
    (["$\\dfrac{1}{2}(", v(5), "-", v(3), "\\times", v(1), ")=", v(1), "$"], 0),
    (["孤电子对数 $", v(0), "<", v(1), "<", v(2), "$，键角 $", v(109.47), ">", v(107), ">", v(105), "$"], 0),
    (["键角 $", v(109.47), "<", v(107), "<", v(105), "$"], 2),
    (["$", v(2), "\\times", v(5), "=", v(10), "=", v(1), "\\times", v(10), "$"], 0),
    (["$", v("2/3"), "\\times", v("1/4"), "=", v("1/6"), "$"], 0),
    (["$", v("2/3"), "\\times", v("1/4"), "=", v("5/6"), "$"], 1),
    (["$", v(16), "-", v(10), "=", v(6), "$ 个"], 0),
    (["$-", v(1), "<", v(3), "$"], 0),
    (["$", v(3), "\\le", v(3), "$，$", v(3), "\\ne", v(3), "$"], 1),
    (["$1+1=2$"], 0), (["$1+1=3$"], 1),  # literal numbers count too
    # not arithmetic, or next to something that is not: never judged
    (["$f(", v(-2), ")=", v(-1), "$"], 0),
    (["$x_1=$", v(-1)], 0),
    (["$f'(x)=3x^2-3$"], 0),
    (["$P=", v("2/3"), "\\times", v("1/4"), "$"], 0),
    (["$", Opaque("{=R.Cl}"), "$：$", v(-1), "\\to", v(0), "$，每个原子失 $", v(1), "e^-$"], 0),
    (["$(-2)^3-3\\times(-2)+1=", v(-1), "$"], 0),  # a power: the side is left alone
    (["$\\dfrac{", v(2), "}{", v(0), "}=", v(1), "$"], 0),  # division by zero is not a value
    (["价层电子对数 $=\\sigma$ 键电子对数 $+$ 孤电子对数"], 0),
])
def test_board_statements(parts, bad):
    wrong, _ = check_board(parts)
    assert len(wrong) == bad, wrong


def test_a_line_that_begins_with_a_relation_continues_the_one_before():
    wrong, running = check_board(["$P=", v("2/3"), "\\times", v("1/4"), "$"])
    assert wrong == [] and running == F(1, 6)
    assert check_board(["$=$", v("1/6")], running) == ([], F(1, 6))
    wrong, _ = check_board(["$=$", v("5/6")], running)
    assert len(wrong) == 1 and "1/6" in wrong[0] and "5/6" in wrong[0]
    assert check_board(["$=$", v("5/6")], None)[0] == []  # nothing to continue: not judged
    # a line that does not end in arithmetic leaves nothing
    assert check_board(["被氧化：$", v(10), "$ 个"])[1] is None
    assert check_board(["$", Opaque("{=R.Cl}"), "$：$", v(2), "+", v(4), "+", v(10), "$"])[1] == F(16)


def test_exact_values_are_compared_exactly_and_floats_with_tolerance():
    assert number("2/3", 0.6667) == F(2, 3) and number("-4", -4.0) == F(-4)
    assert number("2*sqrt(6)/3", 1.632993161855452) == pytest.approx(1.632993161855452)
    assert number("Aa", None) is None and number("1/0", None) is None
    root6 = 6 ** 0.5
    assert check_board(["$\\dfrac{", v(2), "}{", v(root6), "}=", v(root6 / 3), "$"])[0] == []
    assert len(check_board(["$\\dfrac{", v(2), "}{", v(root6), "}=", v(0.8165), "$"])[0]) == 1  # a rounded value is not it


@pytest.mark.parametrize("parts, bad", [
    (["概率相乘：", None, v("2/3"), "乘", v("1/4"), "，等于", None, v("1/6"), "。"], 0),
    (["概率相乘：", None, v("2/3"), "乘", v("1/4"), "，等于", None, v("5/6"), "。"], 1),
    ([v("1/2"), "除以", v("5/6"), "，等于", v("3/5")], 0),
    ([v("1/2"), "除以", v("5/6"), "，等于", v("1/2")], 1),
    ([v(2), "加", v(4), "加上", v(10), "，得", v(16)], 0),
    ([v(2), "加", v(4), "乘", v(10), "，得", v(42)], 0),  # 乘 before 加
    ([v(2), "加", v(4), "乘", v(10), "，得", v(60)], 1),
    # looser wordings are not judged
    ([v(6), "减去", v(2), "乘", v(1), "，再除以二，孤电子对数是", v(2)], 0),
    ([v("1/6"), "，所以正常的概率是", v("5/6")], 0),
    ([v(4), "就是 ", Opaque("{=M.h1}"), " 杂化，是", v(2)], 0),
])
def test_spoken_sums(parts, bad):
    assert len(check_spoken(parts)) == bad


# ---------------------------------------------------------------- through the compiler, on the fixtures

@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04", "p05", "p06"])
def test_the_fixture_lessons_state_no_false_arithmetic(source, kernel, anchors, pid):
    assert compile_detailed(source(pid), kernel(pid), anchors(pid)).diags == []


@pytest.mark.parametrize("pid, old, new", [
    # the reviewer's cases
    ("p06", "$\\dfrac{1}{2}({=M.a1}-{=M.x1}\\times{=M.b1})={=M.e1}$", "$\\dfrac{1}{2}({=M.a2}-{=M.x1}\\times{=M.b1})={=M.e1}$"),
    ("p06", "键角 ${=M.t1}>{=M.t2}>{=M.t3}$", "键角 ${=M.t1}<{=M.t2}<{=M.t3}$"),
    ("p05", "{=G.p2}乘{=G.s3}，等于@2{=G.pk}。", "{=G.p2}乘{=G.s3}，等于@2{=G.pn}。"),
    # the same kind elsewhere
    ("p06", "价层电子对数：${=M.x2}+{=M.e2}={=M.n2}$", "价层电子对数：${=M.x2}+{=M.e3}={=M.n2}$"),
    ("p06", "孤电子对数 ${=M.e1}<{=M.e2}<{=M.e3}$", "孤电子对数 ${=M.e1}<{=M.e3}<{=M.e2}$"),
    ("p05", "@2 jot derive := $=${=G.pk}", "@2 jot derive := $=${=G.pn}"),  # continues P = 2/3 × 1/4
    ("p05", "@2 jot derive := $=${=G.pboy}", "@2 jot derive := $=${=G.pk}"),
    ("p05", "{=G.pc}除以{=G.pn}，等于@1{=G.pcn}。", "{=G.pc}除以{=G.pk}，等于@1{=G.pcn}。"),
    ("p04", "@2 jot derive := $=${=R.clr}", "@2 jot derive := $=${=R.clox}"),  # 2 + 4 + 10
    ("p02", "@2 eq := ={=F.sintheta}", "@2 eq := ={=F.am}"),  # continues 2 / √6
])
def test_a_false_statement_made_of_true_numbers_is_an_error(source, kernel, anchors, mutate, pid, old, new):
    src, line = mutate(source(pid), old, new)
    assert (line, 2) in errors(src, kernel(pid), anchors(pid))
    assert "算式不成立" in "".join(str(d) for d in lint(src, kernel(pid), anchors(pid)))
