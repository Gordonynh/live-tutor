"""FIX4 #4: rule 2 also sees numbers written as financial numerals (叁), 廿 / 卅, Roman numerals (Ⅶ),
circled or fullwidth digits (⑦, ７, NFKC) and English words (seven); names (Ⅱ-2, A1) stay free."""

import pytest

from boardscript import lint
from boardscript.compiler import english_numbers, fold_numerals, spoken_numbers, symbol_numbers


def rule2(src, kernel, index):
    return [d for d in lint(src, kernel, index) if d.rule == 2]


def test_the_scanners():
    assert spoken_numbers("BE 是叁拾") == [("三十", "30")]
    assert fold_numerals("大陆的廿") == "  的二十"
    assert english_numbers("BE is Seven") == [("Seven", "7")]
    assert symbol_numbers("Ⅶ ❼ Ⅱ-2") == [("Ⅶ", "7"), ("❼", "7")]


@pytest.mark.parametrize("bad", ["所以 BE 等于玖拾。", "所以 BE 等于廿。", "所以 BE 等于Ⅶ。", "所以 BE 等于⑦。",
                                 "所以 BE 等于７。", "所以 BE 等于 seven。"])
def test_a_disguised_number_in_a_sentence_is_flagged(source, kernel, anchors, bad):
    src = source("p01").replace("> 先看题目。", "> 先看题目。" + bad, 1)
    assert src != source("p01")
    assert rule2(src, kernel("p01"), anchors("p01"))


@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04", "p05", "p06"])
def test_the_fixture_lessons_have_no_rule_2_finding(source, kernel, anchors, pid):
    assert rule2(source(pid), kernel(pid), anchors(pid)) == []
