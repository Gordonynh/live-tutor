import pytest

from ingest.ocr import ocr_line
from ingest.resolve import crop, find_quote, normalize, resolve

D1_QUOTES = [
    ("q1.L1", "边长为2的正方形"), ("q1.L2", "PA⊥底面ABCD"), ("q1.L2", "PA=2"), ("q1.L4", "二面角B-PC-D"),
    ("q1.L3", "BD⊥平面PAC"), ("q1.L1", "四棱锥P-ABCD"), ("q1.L4", "大小"),
]
D2_QUOTES = [
    ("q1.L1", "AB=AC=AA1=2"), ("q1.L1", "直三棱柱ABC-A1B1C1"), ("q1.L1", "AB⊥AC"), ("q1.L2", "M为BC的中点"),
    ("q1.L3", "AM⊥平面BCC1B1"), ("q1.L4", "直线A1M"), ("q1.L4", "正弦值"),
]


def _bounds(q):
    return min(q[0::2]), min(q[1::2]), max(q[0::2]), max(q[1::2])


def test_exact_quote(d1):
    r = resolve(d1.index, "q1.L1", "边长为2的正方形")
    assert (r.mat, r.page, r.src, r.coarse) == ("d1", 0, "q1.L1[22:30]", False)
    assert len(r.quads) == 1 and len(r.quads[0]) == 8
    line = d1.index.blocks[0].lines[0]
    x0, y0, x1, y1 = _bounds(r.quads[0])
    lx0, ly0, lx1, ly1 = _bounds(line.quad)
    assert lx0 < x0 < x1 < lx1 and ly0 - 0.01 <= y0 < y1 <= ly1 + 0.01
    # it covers exactly those 8 character boxes
    cx0, _, cx1, _ = _bounds([v for ch in line.chars[22:30] for v in ch.q])
    assert abs(x0 - cx0) < 0.002 and abs(x1 - cx1) < 0.002
    # the photo is tilted 0.6 degrees anticlockwise; the quad follows the line
    assert r.quads[0][3] < r.quads[0][1]


def test_whitespace_and_width_are_ignored(d1):
    assert resolve(d1.index, "q1.L2", " ＰＡ ＝ ２ ").src == "q1.L2[10:14]"
    assert resolve(d1.index, "q1.L3", "（1）求证：").src == "q1.L3[0:6]"  # OCR read a half-width colon
    assert resolve(d1.index, "D1.q1.L4", "二面角B-PC-D").src == "q1.L4[4:13]"  # script form with alias


def test_miss_is_coarse_whole_line_never_fuzzy(d1):
    line = d1.index.blocks[0].lines[1]
    for quote in ("PA=3", "PB⊥底面ABCD", "pa=2", "底面ABCD是"):
        r = resolve(d1.index, "q1.L2", quote)
        assert (r.coarse, r.src, r.quads) == (True, "q1.L2", [list(line.quad)]), quote


def test_no_quote_is_the_whole_line(d1):
    r = resolve(d1.index, "q1.L2", None)
    assert (r.coarse, r.src, r.quads) == (False, "q1.L2", [list(d1.index.blocks[0].lines[1].quad)])


def test_unknown_line(d1):
    with pytest.raises(KeyError):
        resolve(d1.index, "q1.L9", "PA=2")
    with pytest.raises(KeyError):
        resolve(d1.index, "q1.fig1", "PA=2")


def test_find_quote_maps_back_through_nfkc():
    assert find_quote("边长为５㎝的正方形", "5cm") == (3, 5)  # "㎝" is one character, two after NFKC
    assert find_quote("边长为５㎝的正方形", "5c") == (3, 5)
    assert find_quote("PA=2", "") is None
    assert find_quote("ABAB", "AB") == (0, 2)  # first occurrence


@pytest.mark.parametrize("mid,line,quote", [("d1", *q) for q in D1_QUOTES] + [("d2", *q) for q in D2_QUOTES])
def test_crop_of_resolved_quad_reads_back_the_quote(samples, mid, line, quote):
    s = samples[mid]
    r = resolve(s.index, line, quote)
    assert not r.coarse
    # character boxes are good to a few pixels, so read the crop with a 4 px margin (7% of a line)
    piece = crop(s.built.images[r.page], r.quads[0], pad=4)
    assert normalize(ocr_line(piece)) == normalize(quote)
