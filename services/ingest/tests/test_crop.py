"""Question materials (V09-ARCH §3.5; acceptance item 6): a question running from the bottom of page 1's right column
to the top of page 2's left column becomes one stitched image whose anchors map back to the right glyphs."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from ingest import paper
from ingest.crop import crop_question
from ingest.resolve import resolve


def _synth():
    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def cross_page_doc():
    d = _synth().Doc(cols=2)
    d.line("一、解答题：本题共4小题。")
    d.line("1.（10分）已知函数f(x)=x^2-2x+3，")
    for k in range(20):
        d.line(f"第一题正文第{k + 1}行，求f(x)的最小值。")
    d.next_col()
    d.line("2.（10分）已知数列{a_n}满足a_1=1，")
    for k in range(17):
        d.line(f"第二题正文第{k + 1}行，a_{{n+1}}=2a_n+1。")
    d.line("3.（12分）如图，在三棱锥P-ABC中，PA⊥平面ABC，")
    d.line("AB⊥BC，PA=AB=BC=2，点E为PC的中点。")
    d.new_page()
    d.line("(1) 求证：平面PAB⊥平面PBC；")
    d.line("(2) 求直线AE与平面PBC所成角的正弦值。")
    d.figure(h=100)
    d.line("【答案】(1)略 (2)√6/3")
    d.line("4.（12分）已知椭圆x^2/4+y^2=1，求离心率。")
    return d


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    return _synth().run_paper(data, [cross_page_doc().pdf()])


def _images(run):
    out = {}
    for n in run.layouts:
        with Image.open(run.papers.page_image(run.pid, n)) as im:
            out[n] = im.convert("RGB")
    return out


def test_cross_page_question_is_one_image_with_continuous_anchors(run):
    q3 = next(q for q in run.plan.questions if q.label == "3")
    assert [r.page for r in q3.regions] == [0, 1] and "cross_page" in q3.flags
    assert q3.figures == ["p1.fig1"] and len(q3.answer_lines) == 1
    cropped = crop_question(q3, run.layouts, _images(run))
    block = cropped.index.blocks[0]
    assert block.id == "q1" and [ln.id for ln in block.lines] == [f"q1.L{k}" for k in range(1, 5)]
    assert [b.id for b in cropped.index.blocks[1:]] == ["q1.fig1"]
    assert cropped.text == q3.text and "答案" not in cropped.text
    img = Image.open(io.BytesIO(cropped.png))
    assert img.size == (cropped.index.pages[0].w, cropped.index.pages[0].h)
    assert [p.page for p in cropped.pieces] == [0, 1]
    ys = [ln.quad[1] for ln in block.lines]
    assert ys == sorted(ys)  # stacked top to bottom in reading order


def _expected_box(run, cropped, line_id, c0, c1, page_images):
    """Where chars [c0, c1) of a source line land in the stitched image, computed from the page layout."""
    n = int(line_id[1:line_id.index(".")])
    ln = next(x for x in run.layouts[n].lines if x.id == line_id)
    W, H = page_images[n].size
    piece = next(p for p in cropped.pieces if p.page == n)
    xs = [v * W for ch in ln.chars[c0:c1] for v in ch.q[0::2]]
    ys = [v * H for ch in ln.chars[c0:c1] for v in ch.q[1::2]]
    s = cropped.scale
    return ((min(xs) - piece.x0) * s, (min(ys) - piece.y0 + piece.oy) * s,
            (max(xs) - piece.x0) * s, (max(ys) - piece.y0 + piece.oy) * s), (min(xs), min(ys), max(xs), max(ys)), n


@pytest.mark.parametrize("k,quote", [(1, "三棱锥P-ABC"), (2, "PA=AB=BC=2"), (3, "平面PAB⊥平面PBC"),
                                     (4, "所成角的正弦值")])
def test_resolve_lands_on_the_same_glyphs(run, k, quote):
    q3 = next(q for q in run.plan.questions if q.label == "3")
    images = _images(run)
    cropped = crop_question(q3, run.layouts, images)
    res = resolve(cropped.index, f"q1.L{k}", quote)
    assert not res.coarse
    w, h = cropped.index.pages[0].w, cropped.index.pages[0].h
    qd = res.quads[0]
    got = (min(qd[0::2]) * w, min(qd[1::2]) * h, max(qd[0::2]) * w, max(qd[1::2]) * h)
    own = [lid for r in q3.regions for lid in r.lines if lid not in q3.answer_lines]
    src = own[k - 1]
    c0, c1 = (int(v) for v in res.src[res.src.index("[") + 1:-1].split(":"))
    want, page_box, n = _expected_box(run, cropped, src, c0, c1, images)
    assert max(abs(a - b) for a, b in zip(got, want)) <= 2.0
    # and the pixels there are the pixels of the page at the quoted glyphs
    canvas = np.asarray(Image.open(io.BytesIO(cropped.png)).convert("L"), dtype=float)
    page = np.asarray(images[n].convert("L"), dtype=float)
    gx0, gy0 = int(round(got[0])), int(round(got[1]))
    px0, py0 = int(round(page_box[0])), int(round(page_box[1]))
    hh, ww = int(page_box[3] - page_box[1]) - 1, int(page_box[2] - page_box[0]) - 1
    a = canvas[gy0:gy0 + hh, gx0:gx0 + ww]
    b = page[py0:py0 + hh, px0:px0 + ww]
    assert a.shape == b.shape and a.min() < 128  # ink is there
    assert np.abs(a - b).mean() < 12


def test_same_question_same_material_and_resolve_through_the_store(run):
    q3 = next(q for q in run.plan.questions if q.label == "3")
    first = paper.crop(run.papers, run.materials, run.pid, q3)
    again = paper.crop(run.papers, run.materials, run.pid, q3)
    assert first == again and first.material_id.startswith("m") and len(first.material_id) == 13
    index, kind = run.materials.load(first.material_id)
    assert kind == "photo" and index.sha256 and index.material == first.material_id
    meta = json.loads((run.materials.dir(first.material_id) / "meta.json").read_text())
    assert meta == {"kind": "photo", "paper": run.pid, "question": "q3"}
    png = run.materials.page_path(first.material_id, 0).read_bytes()
    import hashlib

    assert "m" + hashlib.sha256(png).hexdigest()[:12] == first.material_id  # id from the stored bytes
    assert not resolve(index, "q1.L2", "AB⊥BC").coarse


def test_answer_line_inside_the_region_is_white_in_the_material(run):
    q3 = next(q for q in run.plan.questions if q.label == "3")
    images = _images(run)
    cropped = crop_question(q3, run.layouts, images)
    canvas = np.asarray(Image.open(io.BytesIO(cropped.png)).convert("L"))
    ans = next(x for x in run.layouts[1].lines if x.id == q3.answer_lines[0])
    W, H = images[1].size
    piece = next(p for p in cropped.pieces if p.page == 1)
    x0, x1 = min(ans.quad[0::2]) * W, max(ans.quad[0::2]) * W
    y0, y1 = min(ans.quad[1::2]) * H, max(ans.quad[1::2]) * H
    if y0 < piece.y1:  # the answer is under the figure, inside the crop's reach only if the crop got that far
        s = cropped.scale
        top = int((max(y0, piece.y0) - piece.y0 + piece.oy) * s)
        bottom = int((min(y1, piece.y1) - piece.y0 + piece.oy) * s)
        r = canvas[top:bottom, int((x0 - piece.x0) * s):int((x1 - piece.x0) * s)]
        assert r.size == 0 or r.min() >= 250
    # the page itself still has the answer ink (only the material is whitened)
    page = np.asarray(images[1].convert("L"))
    assert page[int(y0):int(y1), int(x0):int(x1)].min() < 128


def test_a_question_without_regions_is_refused(run):
    q = run.plan.questions[0].model_copy(update={"regions": []})
    with pytest.raises(paper.PaperError) as e:
        paper.crop(run.papers, run.materials, run.pid, q)
    assert e.value.status == 422 and e.value.reason == "no_regions"
