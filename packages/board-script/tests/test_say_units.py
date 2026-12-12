"""FIX8 #5: unit words said right after a value slot (boardscript/say_units.py)."""

from fractions import Fraction

import pytest

from boardscript.say_units import check_after_slot, spoken_unit, unit_value


@pytest.mark.parametrize("text,words,scale,dim", [
    ("米。", "米", 1, (1, 0, 0, 0, 0, 0)),
    ("米每秒", "米每秒", 1, (1, 0, -1, 0, 0, 0)),
    ("米每二次方秒", "米每二次方秒", 1, (1, 0, -2, 0, 0, 0)),
    ("米每秒平方", "米每秒平方", 1, (1, 0, -2, 0, 0, 0)),
    ("千米每小时", "千米每小时", Fraction(5, 18), (1, 0, -1, 0, 0, 0)),
    ("平方米", "平方米", 1, (2, 0, 0, 0, 0, 0)),
    ("分钟落回", "分钟", 60, (0, 0, 1, 0, 0, 0)),
])
def test_spoken_units(text, words, scale, dim):
    assert spoken_unit(text) == (words, (Fraction(scale), dim))


@pytest.mark.parametrize("text", ["时候", "，单位是秒", "", "分之一", "倍"])
def test_not_a_unit(text):
    assert spoken_unit(text) is None


def test_check_after_slot():
    assert check_after_slot("s", "秒落回") is None
    assert check_after_slot("s", "分钟落回") == "分钟"
    assert check_after_slot("m/s", "米每秒") is None
    assert check_after_slot("m/s", "千米每小时") == "千米每小时"
    assert check_after_slot("km/h", "千米每小时") is None
    assert check_after_slot("m/s^2", "米每二次方秒") is None
    assert check_after_slot("m", "，") is None
    assert check_after_slot(None, "分钟") is None
    assert unit_value("m/s^2") == (Fraction(1), (1, 0, -2, 0, 0, 0))
