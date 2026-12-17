"""V13-FIX1: the deterministic judge (``live/judge.py`` through ``agentic.judging.judge_value``) reads common spoken
Chinese math: 几分之几 with 根号 on either side, 根号几, 负, 几点几, 百分之, 几倍根号几, π said as 派 or 圆周率, simple
几分之几π. Fragments and words that only contain a math character stay unclear."""

from __future__ import annotations

import pytest

from tutor.agentic import judging

RIGHT = [
    # 几分之几 with 根号 in the numerator or the denominator, 根号几
    (r"\frac{\sqrt{2}}{2}", "二分之根号二"),
    (r"\frac{\sqrt2}{2}", "二分之根号二"),
    (r"\frac{\sqrt{2}}{2}", "2分之根号2"),
    (r"\frac{\sqrt{2}}{2}", "二分之根号下二"),
    (r"\frac{\sqrt{3}}{3}", "三分之根号三"),
    (r"\frac{\sqrt{3}}{3}", "根号三分之一"),
    (r"\frac{\sqrt{6}}{2}", "根号二分之根号三"),
    (r"\frac{\sqrt{10}}{5}", "五分之根号十"),
    (r"\sqrt{3}", "根号三"),
    (r"\sqrt{3}", "根号3"),
    (r"2\sqrt{3}", "根号十二"),
    # 负, 几点几, 百分之
    ("-3", "负三"),
    (r"-\frac{1}{2}", "负二分之一"),
    (r"-\frac{\sqrt{2}}{2}", "负二分之根号二"),
    (r"-\sqrt{2}", "负根号二"),
    ("2.5", "二点五"),
    ("-0.5", "负零点五"),
    ("0.25", "百分之二十五"),
    ("0.125", "百分之十二点五"),
    ("-0.05", "负百分之五"),
    # 几倍根号几
    (r"2\sqrt{3}", "二倍根号三"),
    (r"2\sqrt{3}", "两倍根号三"),
    (r"2\sqrt{3}", "二根号三"),
    (r"3\sqrt{2}", "三倍的根号二"),
    (r"-2\sqrt{3}", "负二倍根号三"),
    (r"\frac{3\sqrt{2}}{2}", "二分之三倍根号二"),
    (r"\frac{2\sqrt{5}}{5}", "五分之二根号五"),
    # π as 派 or 圆周率, 几分之几π
    (r"\pi", "派"),
    (r"\pi", "圆周率"),
    (r"2\pi", "二派"),
    (r"2\pi", "两倍圆周率"),
    (r"-\pi", "负派"),
    (r"\frac{\pi}{3}", "三分之派"),
    (r"\frac{\pi}{3}", "三分之一派"),
    (r"\frac{\pi}{3}", "三分之π"),
    (r"\frac{\pi}{3}", "三分之圆周率"),
    (r"\frac{2\pi}{3}", "三分之二派"),
    (r"\frac{3\pi}{4}", "四分之三圆周率"),
    (r"-\frac{\pi}{3}", "负三分之派"),
]


@pytest.mark.parametrize(("expected", "answer"), RIGHT)
def test_spoken_forms_are_read(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == "right", (answer, v)


@pytest.mark.parametrize(("expected", "answer"), [
    (r"\frac{\sqrt{2}}{2}", "二分之根号"),  # the radicand is missing
    (r"\frac{\sqrt{2}}{2}", "根号"),
    (r"\frac{\sqrt{2}}{2}", "二分之"),
    (r"\frac{\pi}{3}", "三分之"),
    (r"2\sqrt{3}", "二倍"),
    (r"2\sqrt{3}", "倍根号三"),
    ("-3", "负"),
    (r"\pi", "圆周"),
    (r"\pi", "派对"),  # 派 inside an ordinary word is no π
    (r"\pi", "一派胡言"),
    (r"\frac{\sqrt{2}}{2}", "大概零点七"),  # one significant figure: ask again
])
def test_fragments_stay_unclear(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == "unclear", (answer, v)


@pytest.mark.parametrize(("expected", "answer"), [
    (r"\frac{\sqrt{2}}{2}", "根号二"),
    (r"\frac{\sqrt{2}}{2}", "根号二分之二"),  # 2 / √2 = √2
    (r"\frac{\pi}{3}", "三分之二派"),
    (r"\pi", "三点一四"),  # π itself is wanted (approximations of π are a decimal answer, not π)
    ("0.25", "百分之二十"),
])
def test_wrong_spoken_values_stay_wrong(expected: str, answer: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result in ("wrong", "unclear"), (answer, v)
    if answer != "三点一四":
        assert v.result == "wrong", (answer, v)
