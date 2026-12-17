"""V13-FIX2 item 6: the deterministic judge reads the 根 shorthand for 根号 (V13-FIX1 left 「根二」 read as 2, so it was
graded wrong). 根 counts as √ only right before a number; otherwise it stays a word, and a fragment stays unclear,
never wrong (docs/handoff/V13-FIX2.md §6)."""

from __future__ import annotations

import pytest

from tutor.agentic import judging

RIGHT = [
    (r"\sqrt{2}", "根二"),
    (r"\sqrt{2}", "根2"),
    (r"\sqrt{2}", "根下二"),
    (r"\sqrt{3}", "根三"),
    (r"2\sqrt{2}", "二根二"),
    (r"2\sqrt{2}", "2根2"),
    (r"2\sqrt{2}", "二倍根二"),
    (r"2\sqrt{2}", "根八"),
    (r"\frac{\sqrt{3}}{3}", "三分之根三"),
    (r"\frac{\sqrt{3}}{3}", "3分之根3"),
    (r"\frac{\sqrt{3}}{3}", "根三分之一"),  # √(1/3), as 根号三分之一 is read
    (r"\frac{\sqrt{2}}{2}", "二分之根二"),
    (r"-\sqrt{2}", "负根二"),
    (r"\sqrt{6}", "根二乘根三"),
    ("2", "根是二"),  # 根 before 是 is the word (the root is 2), not √
]


@pytest.mark.parametrize(("expected", "answer"), RIGHT)
def test_the_root_shorthand_reads_as_a_value(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == "right", (answer, v)


@pytest.mark.parametrize(("expected", "answer"), [
    (r"\sqrt{2}", "根"),
    (r"\frac{\sqrt{3}}{3}", "三分之根"),
    (r"2\sqrt{2}", "二根"),
    (r"\sqrt{2}", "根下"),
])
def test_a_root_without_its_number_stays_unclear(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == "unclear", (answer, v)


@pytest.mark.parametrize(("expected", "answer"), [
    (r"\sqrt{2}", "根三"),
    (r"2\sqrt{2}", "根二"),
    (r"\frac{\sqrt{3}}{3}", "根三"),
    (r"\sqrt{2}", "负根二"),
])
def test_a_different_value_in_shorthand_is_wrong(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == "wrong", (answer, v)
