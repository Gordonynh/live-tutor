"""Layout rules on synthetic input (no OCR): figures, labels, reading order, question blocks."""

import numpy as np
from PIL import Image, ImageDraw

from ingest.index import _blocks
from ingest.layout import find_figures, layout_page, starts_question
from ingest.ocr import RawChar, RawLine, _split

W, H, LH = 1000, 1400, 40


def line(text: str, x: float, y: float) -> RawLine:
    box = np.array([[x, y], [x + 30.0 * len(text), y], [x + 30.0 * len(text), y + LH], [x, y + LH]])
    return RawLine(0.99, box, [RawChar(c, 0.99, b) for c, b in zip(text, _split(box, text))])


def page(*shapes) -> Image.Image:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    for kind, xy in shapes:
        (d.polygon if kind == "poly" else d.line)(xy, **({"outline": "black"} if kind == "poly" else {"fill": "black"}),
                                                   width=3)
    return img


def ids(blocks):
    return [(b.id, b.kind, [ln.text for ln in b.lines]) for b in blocks]


def test_question_starts():
    for s in ("17.已知函数", "3、如图", "1．设集合", "例2 求证", "第5题"):
        assert starts_question(s), s
    for s in ("(1)求证", "（2）求值", "2.5米", "3、4、5是勾股数", "PA=2", "2026年高考"):
        assert not starts_question(s), s


def test_single_unnumbered_question_is_q1():
    raw = [line("如图，在四棱锥中", 60, 100), line("(1)求证", 60, 160), line("(2)求二面角", 60, 220)]
    blocks = _blocks(0, (W, H), layout_page(page(), raw), {"q": 0, "t": 0})
    assert ids(blocks) == [("q1", "question", ["如图，在四棱锥中", "(1)求证", "(2)求二面角"])]
    assert [ln.id for ln in blocks[0].lines] == ["q1.L1", "q1.L2", "q1.L3"]


def test_numbered_questions_header_and_same_row_order():
    raw = [
        line("18.已知数列", 60, 400), line("数学试题", 300, 40), line("17.如图", 60, 160),
        line("B.2", 400, 222), line("A.1", 60, 220),  # one visual row, detected right to left
        line("(1)求通项", 60, 460),
    ]
    blocks = _blocks(0, (W, H), layout_page(page(), raw), {"q": 0, "t": 0})
    assert ids(blocks) == [
        ("t1", "text", ["数学试题"]),
        ("q1", "question", ["17.如图", "A.1", "B.2"]),
        ("q2", "question", ["18.已知数列", "(1)求通项"]),
    ]


def test_figure_goes_to_the_question_above_it_and_takes_its_labels():
    tri = ("poly", [(500, 620), (880, 900), (460, 900)])
    rule = ("line", [(60, 1000), (940, 1000)])  # a long thin rule is not a figure
    raw = [
        line("17.如图，在三角形ABC中", 60, 100), line("(1)求证", 60, 160),
        line("A", 480, 570), line("B", 420, 890), line("图1", 640, 930),
        line("18.已知数列", 60, 1100),
    ]
    img = page(tri, rule)
    assert len(find_figures(img, raw)) == 1
    blocks = _blocks(0, (W, H), layout_page(img, raw), {"q": 0, "t": 0})
    assert [(b.id, b.kind) for b in blocks] == [("q1", "question"), ("q1.fig1", "figure"), ("q2", "question")]
    assert [ln.text for ln in blocks[0].lines] == ["17.如图，在三角形ABC中", "(1)求证"]
    x0, y0, x1, y1 = (blocks[1].quad[0] * W, blocks[1].quad[1] * H, blocks[1].quad[4] * W, blocks[1].quad[5] * H)
    assert x0 <= 420 and y0 <= 570 and x1 >= 880 and y1 >= 930 + LH  # triangle + A, B, 图1
    assert y1 < 1000  # but not the rule
    q = blocks[0].quad
    assert q[5] * H >= y1  # the question block spans its figure


def test_blank_page_and_figure_only_page():
    assert layout_page(page(), []) == []
    blocks = _blocks(0, (W, H), layout_page(page(("poly", [(300, 300), (700, 300), (500, 700)])), []), {"q": 0, "t": 0})
    assert [(b.id, b.kind) for b in blocks] == [("q1", "question"), ("q1.fig1", "figure")]
