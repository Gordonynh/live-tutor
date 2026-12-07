"""Render the v0.2 "photo of a printed exam question" images (text only, no figure) and their
anchor indexes: fixtures/golden/d3.png (p03, function) and d4.png (p04, redox balancing).

    scripts/py-ingest python fixtures/tools/make_materials_v02.py

Same paper, font, tilt, lighting and noise as ``make_materials.py`` (d1 / d2). Two differences:

* a line is a list of runs, so exponents and formula subscripts are typeset the way a printed
  paper shows them (raised / lowered small digits);
* the index is built by the real ingest (``ingest.index.build``: RapidOCR + layout), so the
  fixture is exactly what an upload of the same PNG produces. Only ``material`` and the page
  image name are rewritten to the fixture names.

The recognised lines are printed next to the text that was drawn. Scripts quote the *recognised*
text (``fixtures/scripts/p03.bs``, ``p04.bs``), whatever OCR made of exponents and subscripts.
"""

from __future__ import annotations

import importlib.util
import sys
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from contracts import AnchorIndex

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("make_materials", HERE / "make_materials.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

GOLDEN, W, H, PAPER, INK, ANGLE = base.GOLDEN, base.W, base.H, base.PAPER, base.INK, base.ANGLE
TIMES = "/System/Library/Fonts/Supplemental/Times New Roman.ttf"
SIZE, SMALL = 46, 30

# A run is plain text, or ("sup" | "sub", text). Latin letters and digits are set in Times (upright,
# as chemical formulas and digits are printed), everything else in Songti.
Run = str | tuple[str, str]
MATERIALS: dict[str, dict] = {
    "d3": {
        "seed": 3,
        "lines": [
            ["已知函数f(x)=x", ("sup", "3"), "-3x+1。"],
            ["(1)求f(x)的单调区间；"],
            ["(2)求f(x)在区间[-2,2]上的最大值和最小值。"],
        ],
        # what the drawing says, exponent / subscripts flattened (the problem file writes x^3)
        "plain": ["已知函数f(x)=x3-3x+1。", "(1)求f(x)的单调区间；", "(2)求f(x)在区间[-2,2]上的最大值和最小值。"],
    },
    "d4": {
        "seed": 4,
        "lines": [
            ["配平：KMnO", ("sub", "4"), "+HCl(浓)→KCl+MnCl", ("sub", "2"), "+Cl", ("sub", "2"), "↑+H", ("sub", "2"), "O，"],
            ["并用双线桥标出电子转移。"],
        ],
        "plain": ["配平：KMnO4+HCl(浓)→KCl+MnCl2+Cl2↑+H2O，", "并用双线桥标出电子转移。"],
    },
}


def _is_latin(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch in "+-=()[],.")


def draw_line(d: ImageDraw.ImageDraw, x: float, y: float, runs: list[Run]) -> None:
    cjk = ImageFont.truetype(base.SONGTI, SIZE, index=6)
    latin = ImageFont.truetype(TIMES, SIZE)
    small = ImageFont.truetype(TIMES, SMALL)
    for run in runs:
        kind, text = ("normal", run) if isinstance(run, str) else run
        for ch in text:
            if kind == "normal":
                font = latin if _is_latin(ch) else cjk
                d.text((x, y + (4 if font is latin else 0)), ch, font=font, fill=INK)
            else:
                font = small
                d.text((x + 1, y + (-4 if kind == "sup" else 26)), ch, font=font, fill=INK)
            x += font.getlength(ch) + (1 if kind != "normal" else 0)


def render(mid: str) -> Image.Image:
    spec = MATERIALS[mid]
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    x0, y0, lead = 96, 150, 96
    for i, runs in enumerate(spec["lines"]):
        draw_line(d, x0, y0 + i * lead, runs)
    img = img.rotate(ANGLE, resample=Image.Resampling.BICUBIC, fillcolor=PAPER)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    rng = np.random.default_rng(20261207 + spec["seed"])
    arr = np.asarray(img).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    light = 1.0 - 0.10 * ((xx / W - 0.35) ** 2 + (yy / H - 0.3) ** 2)
    arr = arr * light[..., None] + rng.normal(0, 2.5, (H, W, 1))
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def main() -> int:
    from ingest.index import build

    ok = True
    for mid, spec in MATERIALS.items():
        png = GOLDEN / f"{mid}.png"
        render(mid).save(png, optimize=True)
        index = build(png.read_bytes(), mid).index.model_dump(mode="json")
        index["pages"][0]["img"] = png.name
        AnchorIndex.model_validate(index)
        got = [ln["text"] for b in index["blocks"] for ln in b["lines"]]
        print(f"{mid}: blocks {[(b['id'], b['kind'], len(b['lines'])) for b in index['blocks']]}")
        for want, have in zip(spec["plain"], got):
            same = nfkc(want) == nfkc(have)
            ok &= same
            print(f"  {'ok  ' if same else 'DIFF'} {have!r}" + ("" if same else f"   drawn {want!r}"))
        ok &= len(got) == len(spec["plain"])
        (GOLDEN / f"{mid}.index.json").write_text(base.dump_index(index), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
