"""§7 WP4 acceptance on the golden photos: real OCR, no mocks."""

import re

import pytest

from contracts import AnchorIndex
from ingest.index import material, summary
from ingest.resolve import normalize


def _bounds(q):
    return min(q[0::2]), min(q[1::2]), max(q[0::2]), max(q[1::2])


def _iou(a, b):
    a, b = _bounds(a), _bounds(b)
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    inter = max(iw, 0) * max(ih, 0)
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def test_d1_has_the_exact_line(d1):
    lines = [ln for b in d1.index.blocks for ln in b.lines]
    assert [ln.id for ln in lines] == ["q1.L1", "q1.L2", "q1.L3", "q1.L4"]
    assert lines[1].text == "PA⊥底面ABCD，PA=2。"
    assert sum("PA⊥底面ABCD" in ln.text for ln in lines) == 1
    assert all(ln.conf > 0.9 for ln in lines)


@pytest.mark.parametrize("mid", ["d1", "d2"])
def test_matches_golden_index(samples, mid):
    got, want = samples[mid].index, samples[mid].golden
    AnchorIndex.model_validate(got.model_dump())  # text == chars, quads are 8 numbers in 0..1
    assert got.sha256 == want.sha256
    assert [(p.n, p.w, p.h) for p in got.pages] == [(p.n, p.w, p.h) for p in want.pages]
    assert [(b.id, b.kind, b.page) for b in got.blocks] == [(b.id, b.kind, b.page) for b in want.blocks]
    for gb, wb in zip(got.blocks, want.blocks):
        assert [(ln.id, ln.text) for ln in gb.lines] == [(ln.id, ln.text) for ln in wb.lines]
        for gl, wl in zip(gb.lines, wb.lines):
            assert max(abs(a - b) for a, b in zip(gl.quad, wl.quad)) < 0.005
            for gc, wc in zip(gl.chars, wl.chars):
                assert max(abs(a - b) for a, b in zip(gc.q, wc.q)) < 0.005


@pytest.mark.parametrize("mid", ["d1", "d2"])
def test_figure_region_found_and_labels_kept_out_of_text(samples, mid):
    got, want = samples[mid].index, samples[mid].golden
    fig, wfig = got.blocks[1], want.blocks[1]
    assert (fig.id, fig.kind, fig.lines) == ("q1.fig1", "figure", [])
    # the golden box is the drawing canvas, ours is the ink plus labels: same place, a bit tighter
    assert _iou(fig.quad, wfig.quad) > 0.6
    q = _bounds(got.blocks[0].quad)
    f = _bounds(fig.quad)
    assert q[0] <= f[0] and q[1] <= f[1] and q[2] >= f[2] and q[3] >= f[3]
    assert all(len(ln.text) > 3 for ln in got.blocks[0].lines)  # no stray vertex letters


def test_summary_format(d1):
    rows = summary(d1.index, d1.built.kind, alias="D1").split("\n")
    assert rows[0] == "材料 D1（照片，1 页）"
    assert len(rows) == 6
    for i, row in enumerate(rows[1:5], 1):
        assert re.fullmatch(rf"\[D1\.q1\.L{i}\] \S+ {{3,}}[01]\.\d\d", row), row
    assert rows[2].startswith("[D1.q1.L2] PA⊥底面ABCD，PA=2。")
    assert rows[5] == "[D1.q1.fig1] 题图"
    assert summary(d1.index, "photo", alias="D2").startswith("材料 D2（照片，1 页）\n[D2.q1.L1] ")


def test_material(d1):
    m = material(d1.index, d1.built.kind)
    assert (m.id, m.kind) == ("d1", "photo")
    assert m.pages[0].img == "pages/0.png"
    assert normalize(m.text.split("\n")[2]) == normalize("(1)求证：BD⊥平面PAC；")


def test_under_8_seconds_per_page(samples):
    for s in samples.values():
        assert s.seconds < 8, s.seconds
