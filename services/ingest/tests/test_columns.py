"""Columns and reading order (V09-ARCH §3.3 steps 2, 5; acceptance item 1): single, double and triple (A3) columns,
full-width titles, a figure across the columns, an option grid inside a column, a skewed scan."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np

from ingest.columns import Box, deskew_box, estimate_skew, reading_order
from ingest.paper import analyse


def _synth():
    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


W, H, LH = 1654.0, 2339.0, 34.0


def col_lines(x0: float, x1: float, y0: float, n: int, tag: str, short_every: int = 4) -> list[tuple[str, Box]]:
    """n lines of one column (every few a short last line of a paragraph)."""
    out = []
    for k in range(n):
        w = (x1 - x0) * (0.35 if k % short_every == short_every - 1 else 0.97)
        y = y0 + k * LH * 1.6
        out.append((f"{tag}{k}", Box(x0, y, x0 + w, y + LH)))
    return out


def order_of(items: list[tuple[str, Box]], figs: list[Box] | None = None, w: float = W, h: float = H) -> list[str]:
    o = reading_order([b for _, b in items], figs or [], w, h)
    return [items[i][0] for i in o.order]


def test_single_column_reads_top_to_bottom():
    items = col_lines(100, 1550, 200, 30, "L")
    assert order_of(items) == [t for t, _ in items]
    assert len(reading_order([b for _, b in items], [], W, H).columns) == 1


def test_two_columns_with_full_width_title_and_footer():
    title = [("title", Box(560, 80, 1100, 130)), ("exam", Box(700, 150, 960, 185))]
    left = col_lines(100, 780, 260, 22, "a")
    right = col_lines(870, 1550, 260, 20, "b")
    footer = [("foot", Box(680, 2250, 980, 2280))]
    items = right + footer + left + title  # input order must not matter
    assert order_of(items) == [t for t, _ in title + left + right + footer]
    o = reading_order([b for _, b in items], [], W, H)
    assert len(o.columns) == 2
    assert o.line_col[items.index(footer[0])] is None


def test_three_columns_of_an_a3_landscape_page():
    w, h = 2400.0, 1700.0
    cols = [col_lines(80 + k * 790, 80 + k * 790 + 700, 220, 18, "abc"[k]) for k in range(3)]
    head = [("title", Box(700, 80, 1700, 140))]
    items = cols[2] + head + cols[0] + cols[1]
    assert order_of(items, w=w, h=h) == [t for t, _ in head + cols[0] + cols[1] + cols[2]]
    assert len(reading_order([b for _, b in items], [], w, h).columns) == 3


def test_a_figure_across_the_columns_cuts_the_page_into_bands():
    top_l, top_r = col_lines(100, 780, 200, 8, "a"), col_lines(870, 1550, 200, 8, "b")
    fig = Box(300, 700, 1300, 1100)
    low_l, low_r = col_lines(100, 780, 1150, 10, "c"), col_lines(870, 1550, 1150, 10, "d")
    items = low_r + top_r + low_l + top_l
    assert order_of(items, [fig]) == [t for t, _ in top_l + top_r + low_l + low_r]


def test_an_option_grid_inside_a_column_is_not_a_third_column():
    left: list[tuple[str, Box]] = []
    y = 250.0
    for q in range(6):
        left.append((f"q{q}", Box(100, y, 770, y + LH)))
        y += LH * 1.6
        left.append((f"q{q}A", Box(100, y, 260, y + LH)))
        left.append((f"q{q}B", Box(450, y, 600, y + LH)))
        y += LH * 1.6
        left.append((f"q{q}C", Box(100, y, 260, y + LH)))
        left.append((f"q{q}D", Box(450, y, 610, y + LH)))
        y += LH * 1.6
    right = col_lines(870, 1550, 250, 25, "r")
    items = right + left
    assert order_of(items) == [t for t, _ in left + right]
    assert len(reading_order([b for _, b in items], [], W, H).columns) == 2


def test_option_rows_on_a_single_column_page_stay_one_column():
    items: list[tuple[str, Box]] = []
    y = 200.0
    for q in range(8):
        items.append((f"s{q}", Box(100, y, 1500, y + LH)))
        y += LH * 1.6
        for k, x in enumerate((100, 460, 820, 1180)):
            items.append((f"s{q}{'ABCD'[k]}", Box(x, y, x + 140, y + LH)))
        y += LH * 1.6
    assert order_of(items) == [t for t, _ in items]


def _rot(b: Box, deg: float, w: float = W, h: float = H) -> np.ndarray:
    """The 4×2 quad of a box rotated counter-clockwise by deg about the page centre."""
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    pts = np.array([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]]) - [w / 2, h / 2]
    return np.stack([pts[:, 0] * c + pts[:, 1] * s, -pts[:, 0] * s + pts[:, 1] * c], axis=1) + [w / 2, h / 2]


def test_a_skewed_scan_is_read_in_order_after_deskewing_coordinates():
    left, right = col_lines(100, 780, 260, 24, "a"), col_lines(870, 1550, 260, 24, "b")
    items = left + right
    quads = [_rot(b, 1.4) for _, b in items]
    skew = estimate_skew(quads)
    assert abs(skew - 1.4) < 0.1
    boxes = [deskew_box(q, skew, W, H) for q in quads]
    o = reading_order(boxes, [], W, H)
    assert [items[i][0] for i in o.order] == [t for t, _ in left + right]


def test_text_layer_page_with_a_spanning_figure_reads_like_the_truth():
    s = _synth()
    d = s.Doc(cols=2)
    d.full("2025年高二数学期中测试", size=16, center=True)
    for k in range(1, 6):
        d.line(f"{k}. 左栏上半第{k}行，已知x^2+y^2=1。")
    d.next_col()
    for k in range(1, 6):
        d.line(f"右栏上半第{k}行，a_n=2n+1。")
    d.figure(h=120, full=True)
    for k in range(1, 5):
        d.line(f"左栏下半第{k}行，求f(x)的最小值。")
    d.next_col()
    for k in range(1, 5):
        d.line(f"右栏下半第{k}行，b_{{n+1}}=b_n+3。")
    pdf = d.pdf()
    import pypdfium2 as pdfium

    from ingest.textlayer import extract

    page = pdfium.PdfDocument(pdf)[0]
    img = page.render(scale=200 / 72).to_pil().convert("RGB")
    lay, _, _ = analyse(img, extract(page, img.width, img.height), 0, "pdf_text", True)
    assert [ln.text for ln in lay.lines] == d.lines_of(0)
    assert len(lay.columns) == 2
    assert lay.lines[0].column is None and lay.lines[0].kind == "title"
    assert len(lay.figures) == 1 and lay.figures[0].column is None


def test_an_empty_page_has_no_columns():
    o = reading_order([], [], W, H)
    assert o.order == [] and o.columns == []
