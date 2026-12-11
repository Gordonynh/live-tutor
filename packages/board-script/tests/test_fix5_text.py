"""FIX5 (v0.5 review): the pure text helpers of the general tier — display wrappers (#2), signed spoken
values (#8), comparisons a board formula states (#8), prose words (#7)."""

from __future__ import annotations

import pytest

from boardscript import claims as cl
from boardscript.compiler import spoken_numbers
from boardscript.general import COUNT_MEASURES, GeneralTier, board_comparisons, signed_literals


@pytest.mark.parametrize("tex,want", [
    (r"\boxed{2<x<3}", "2<x<3"),
    (r"{2<x<3}", "2<x<3"),
    (r"\color{red}{x=1}", "x=1"),
    (r"{\color{red} x=1}", "x=1"),
    (r"\textcolor{blue}{S_{10}=155}", "S_{10}=155"),
    (r"\underline{\boxed{x>3}}", "x>3"),
    (r"(x-2)(x-3)>0 \Rightarrow \boxed{2<x<3}", r"(x-2)(x-3)>0 \Rightarrow 2<x<3"),
])
def test_unwrap_shows_the_relation_inside(tex, want):
    got = cl.unwrap(tex)
    assert " ".join(got.split()) == want and cl.has_relation(got)


@pytest.mark.parametrize("tex", [r"\frac{1}{2}", r"x^{2}+1", r"a_{10}=29", r"\sqrt[3]{8}", r"\text{或}"])
def test_unwrap_keeps_arguments_of_commands(tex):
    assert cl.unwrap(tex) == tex


def test_nested_relation_outside_text():
    assert cl.nested_relation(r"\left\{x\mid x>3\right\}") and not cl.has_relation(r"\left\{x\mid x>3\right\}")
    assert cl.nested_relation(r"P(X=2)")
    assert not cl.nested_relation(r"\text{当 x=1 时}") and not cl.nested_relation(r"\frac{1}{2}")


@pytest.mark.parametrize("text,want", [
    ("x 小于负二或者大于三", {"-2", "3"}),
    ("概率是三分之一", {"1/3"}),
    ("约分正好是五分之十六", {"16/5"}),
    ("第十项是负二十九", {"-29"}),
    ("百分之二十", {"1/5"}),
    ("负五分之二", {"-2/5"}),
])
def test_spoken_values_are_signed_exact(text, want):
    assert {v for _, v in GeneralTier.spoken_values(text)[0]} == want


def test_counts_are_kept_only_when_asked():
    assert GeneralTier.spoken_values("其余的人有五种排法")[0] == []
    said, counts = GeneralTier.spoken_values("其余的人有五种排法", COUNT_MEASURES)
    assert said == [("五", "5")] and counts == {"5"}
    assert spoken_numbers("两个因式") == [] and spoken_numbers("两个因式", "个") == [("两", "2")]


@pytest.mark.parametrize("text,want", [
    (r"-\frac{1}{4}", {"-1/4"}), (r"x=\frac{5}{2}", {"5/2"}), ("6-4", set()), ("=-4<0", {"-4"}),
    ("概率为1/2", {"1/2"}), (r"x\le -2", {"-2"}), ("x>-1", {"-1"}),
])
def test_signed_literals(text, want):
    assert signed_literals(text) == want


@pytest.mark.parametrize("tex,want", [
    ("x<2", {("lt", "2")}),
    ("-1<x<4", {("gt", "-1"), ("lt", "4")}),
    (r"x\in(-\infty,2)\cup(3,+\infty)", {("lt", "2"), ("gt", "3")}),
    (r"x\in[1,3]", {("ge", "1"), ("le", "3")}),
    (r"x\le -\frac{1}{2}", {("le", "-1/2")}),
    ("(x-2)(x-3)>0", {("gt", "0")}),
])
def test_board_comparisons(tex, want):
    assert board_comparisons(tex) == want


def test_comparison_words_are_separate_from_relation_words():
    assert cl.relation_words("开口向下，不等式不成立") == []
    assert cl.compare_words("开口向下，不等式不成立") == ["开口", "成立"]
