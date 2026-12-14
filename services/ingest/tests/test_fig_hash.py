"""The dHash of a question's figure (WP9 integration): ``CropResult.fig_hash`` is what tutor stores in
``questions.fig_hash``, and its same-question test reads it (tutor's ``library/dedup.py``, no PIL there).

* the hash function agrees with tutor's on a fixed vector (the same vector is asserted in tutor's test_dedup);
* a real crop of a generated sample paper: a text-layer figure and its scan are close, two different figures far;
* two questions with the same text and a different figure get hashes more than 6 bits apart."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ingest import paper

# dhash_gray of this array, written down once in tutor's test_dedup.py::VECTOR as well
VECTOR_HASH = "d993b29292b6246d"


def vector_array() -> np.ndarray:
    ys, xs = np.mgrid[0:64, 0:90]
    return (128 + 100 * np.sin(xs / 5.0 + (ys // 9) * 1.3) * np.cos(ys / 17.0)).astype(np.float64)


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def test_the_hash_function_matches_the_fixed_vector():
    from ingest.crop import dhash_gray

    got = dhash_gray(vector_array())
    assert got == VECTOR_HASH, got


def test_flat_white_noise_does_not_flip_bits():
    from ingest.crop import dhash_gray

    rng = np.random.default_rng(3)
    page = np.full((300, 400), 250.0)
    assert dhash_gray(page + rng.normal(0, 1.0, page.shape)) == dhash_gray(page)


def _figure(kind: str) -> Image.Image:
    im = Image.new("L", (300, 220), 245)
    d = ImageDraw.Draw(im)
    if kind == "triangle":
        d.polygon([(40, 190), (260, 190), (190, 30)], outline=20, width=4)
        d.line([(190, 30), (190, 190)], fill=20, width=3)
    else:
        for i, h in enumerate((60, 140, 100, 170)):
            d.rectangle([40 + i * 60, 200 - h, 80 + i * 60, 200], fill=40)
    return im


def test_two_drawings_are_far_apart_and_a_rescan_is_close():
    from ingest.crop import dhash_gray

    tri = dhash_gray(np.asarray(_figure("triangle")))
    bars = dhash_gray(np.asarray(_figure("bars")))
    assert hamming(tri, bars) > 6
    rng = np.random.default_rng(1)
    scan = np.asarray(_figure("triangle"), dtype=np.float64)
    scan = np.roll(np.clip(scan + rng.normal(0, 6, scan.shape), 0, 255), 2, axis=1)
    assert hamming(tri, dhash_gray(scan)) <= 6


@pytest.fixture(scope="module")
def sample_hashes(papers, tmp_path_factory):
    """fig_hash by question label for the text-layer and the scanned version of one generated paper."""
    import importlib.util
    import sys
    from pathlib import Path

    name = "_ingest_paper_synth"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_textlayer.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    synth = sys.modules[name]
    p = papers["s07-replay-math"]
    out = {}
    for tag, pdf in (("text", p.pdf), ("scan", p.scan_pdf)):
        run = synth.run_paper(tmp_path_factory.mktemp(tag), [Path(pdf).read_bytes()])
        got = {}
        for q in run.plan.questions:
            if q.figures:
                res = paper.crop(run.papers, run.materials, run.pid, q)
                got[q.label] = res.fig_hash
        out[tag] = got
    return out


def test_a_generated_paper_gives_figure_hashes_that_tell_the_figures_apart(sample_hashes):
    text, scan = sample_hashes["text"], sample_hashes["scan"]
    assert text and all(len(v) == 16 for v in text.values()), text
    labels = sorted(text)
    assert labels == sorted(scan), (text, scan)
    for lab in labels:  # the same question from the scan: the same figure
        assert hamming(text[lab], scan[lab]) <= 6, (lab, text[lab], scan[lab])
    for a in labels:  # different questions: different figures
        for b in labels:
            if a < b:
                assert hamming(text[a], text[b]) > 6, (a, b, text[a], text[b])
