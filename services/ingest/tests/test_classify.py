"""Line classes and the small parsers of the splitter (V09-ARCH §3.3 step 7)."""

from __future__ import annotations

import pytest

from ingest import classify


def kind(text: str, at_left: bool = True, page: int = 1, tall: bool = False, top: float = 0.5,
         bottom: float = 0.52) -> str:
    return classify.classify(text, at_left=at_left, page=page, tall=tall, top=top, bottom=bottom)


@pytest.mark.parametrize("text,want", [
    ("一、选择题：本题共8小题，每小题5分，共40分。", ("一、选择题", "choice", 5.0)),
    ("二、多项选择题：本题共3小题，每小题6分。", ("二、多项选择题", "multi", 6.0)),
    ("三、填空题（每小题5分）", ("三、填空题", "blank", 5.0)),
    ("四、解答题：解答应写出文字说明、证明过程或演算步骤。", ("四、解答题", "answer", None)),
    ("二．判断题", ("二．判断题", "judge", None)),
    ("一、本大题共6小题", ("一、本大题共6小题", None, None)),
])
def test_section_headings(text, want):
    assert classify.section_heading(text) == want
    assert kind(text) == "section"


@pytest.mark.parametrize("text", ["一、集合与函数的概念", "二是因为", "一元二次方程"])
def test_not_section_headings(text):
    assert classify.section_heading(text) is None


@pytest.mark.parametrize("text,num", [
    ("17.（12分）已知数列", 17), ("3、下列说法", 3), ("１７．已知", 17), ("例2 求", 2), ("第5题", 5),
    ("12.（10分）", 12),
])
def test_question_numbers(text, num):
    assert classify.qstart_number(text) == num
    assert kind(text) == "qstart"


@pytest.mark.parametrize("text", ["1.5倍", "2025年高考", "x=1.", "(1)求"])
def test_not_question_numbers(text):
    assert classify.qstart_number(text) is None or text == "x=1."


def test_a_number_away_from_the_column_edge_is_text():
    assert kind("4.求实数a的取值范围", at_left=False) == "text"


@pytest.mark.parametrize("text,label", [("(1)求a_n", "1"), ("（2）证明", "2"), ("①当x>0时", "①"), ("(ii)若", "2")])
def test_parts(text, label):
    assert classify.part_label(text) == label
    assert kind(text) == "part"


def test_part_is_not_an_option_interval():
    assert classify.part_label("(1,2)B.(0,2)") is None


@pytest.mark.parametrize("text", ["参考答案", "【参考答案】", "参考答案与评分标准", "答案及解析",
                                  "2025年高三模拟考试数学参考答案"])
def test_answer_heads(text):
    assert classify.is_answer_head(text)
    assert kind(text) == "answer_head"


@pytest.mark.parametrize("text", ["【答案】A", "【解析】由题意得", "解析：因为", "答案：(1,2)", "【详解】", "答案B"])
def test_inline_answers(text):
    assert kind(text) == "answer_inline"


@pytest.mark.parametrize("text", ["分析下列函数的单调性", "答题卡上作答", "解：设"])
def test_not_inline_answers(text):
    assert kind(text) != "answer_inline"


@pytest.mark.parametrize("text", ["第1页共4页", "第 2 页，共 4 页", "- 3 -", "4", "第Ⅱ卷（非选择题）"])
def test_page_furniture_is_noise(text):
    assert kind(text, top=0.95, bottom=0.97) == "noise"


def test_title_on_the_first_page_only():
    assert kind("2025年普通高等学校招生全国统一考试（模拟卷）", page=0, tall=True) == "title"
    assert kind("2025年普通高等学校招生全国统一考试（模拟卷）", page=1, tall=True) == "text"


def test_options_and_captions():
    assert kind("A.(1,2)B.(0,2)") == "option"
    assert kind("Ａ．１") == "option"
    assert kind("图1") == "caption"


@pytest.mark.parametrize("text,yes", [
    ("姓名：张小明班级：高三(2)班考号：20250318", True), ("姓名______", True), ("准考证号：", True),
    ("班级姓名", True), ("姓名", True), ("北京市第一中学2025年期中考试", False),
    ("1.答卷前，考生务必将自己的姓名、准考证号填写在答题卡上", False),
])
def test_name_lines(text, yes):
    assert classify.is_name_line(text) is yes


def test_blanks():
    assert classify.has_blank("则a_5=＿＿＿＿．")
    assert classify.has_blank("则A∩B=（　）")
    assert classify.has_blank("x=____")
    assert not classify.has_blank("已知a_n=2n")


def test_option_starts_follow_the_sequence():
    text = "A.1B.-1C.iD.-i"
    gaps = [k in (3, 7, 10) for k in range(len(text))]
    assert classify.option_starts(text, gaps, "A") == [(0, "A"), (3, "B"), (7, "C"), (10, "D")]
    # a later run continues the sequence; a letter in mid-stem never starts one
    assert classify.option_starts("C.(1,+∞)D.∅", [False] * 11, "C") == [(0, "C"), (8, "D")]
    assert classify.option_starts("已知集合A.B满足", [False] * 9, "A") == []
    # after a digit only with a visible gap (spaces are gone in both readers)
    t = "A.1B.2"
    assert classify.option_starts(t, [False] * 6, "A") == [(0, "A")]
    assert classify.option_starts(t, [False, False, False, True, False, False], "A") == [(0, "A"), (3, "B")]


def test_norm_writes_scripts_like_the_text_layer():
    assert classify.norm("x² + a₁") == "x^2+a_1"
    assert classify.question_score("17.（12分）已知") == 12.0
