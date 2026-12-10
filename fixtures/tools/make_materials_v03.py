"""Render the v0.3 "photo of a printed exam question" images and their anchor indexes:
fixtures/golden/d5.png (p05, pedigree: the problem text plus a drawn pedigree chart) and d6.png
(p06, molecular shapes: text only), and the picture of a problem nobody has a lesson for
(apps/web/e2e/assets/unknown-p07.png, no index).

    scripts/py-ingest python fixtures/tools/make_materials_v03.py

Same paper, fonts, tilt, lighting and noise as ``make_materials.py`` / ``make_materials_v02.py``,
whose line renderer is followed. The indexes are built by the real ingest (``ingest.index.build``:
RapidOCR + layout), so each fixture is exactly what an upload of the same PNG produces; only
``material`` and the page image name are rewritten to the fixture names.

The pedigree chart of d5 is drawn here with PIL from ``PEDIGREE`` (the same family as
``fixtures/scripts/p05.bs``): squares and circles, a filled symbol for the affected daughter, a
diamond with a question mark for the child asked about, marriage and descent lines, generation
numerals, individual numbers and a legend. The ingest must find it as the figure ``q1.fig1`` and
keep its labels out of the text lines; that is asserted below.

The recognised lines are printed next to the text that was drawn. Scripts quote the *recognised*
text (``fixtures/scripts/p05.bs``, ``p06.bs``), whatever OCR made of numerals and subscripts.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from contracts import AnchorIndex

HERE = Path(__file__).resolve().parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = _load("make_materials")
v02 = _load("make_materials_v02")

GOLDEN, W, H, PAPER, INK, ANGLE = base.GOLDEN, base.W, base.H, base.PAPER, base.INK, base.ANGLE
ASSETS = HERE.parents[1] / "apps" / "web" / "e2e" / "assets"
TIMES = v02.TIMES

# The family of p05, as the chart shows it. x is in chart units, row is the generation.
PEDIGREE = {
    "inds": [  # id, generation, number, x, sex, phenotype
        ("I1", 1, 1, 0.0, "male", "normal"),
        ("I2", 1, 2, 1.0, "female", "normal"),
        ("II1", 2, 1, 0.0, "female", "affected"),
        ("II2", 2, 2, 1.0, "male", "normal"),
        ("II3", 2, 3, 2.0, "female", "normal"),
        ("III1", 3, 1, 1.5, "unknown", "unknown"),
    ],
    "couples": [("I1", "I2", ["II1", "II2"]), ("II2", "II3", ["III1"])],
}
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

MATERIALS: dict[str, dict] = {
    "d5": {
        "seed": 5,
        "top": 96, "lead": 80,
        "lines": [
            ["某常染色体隐性遗传病，Ⅰ-1与Ⅰ-2表现正常，生有患病女儿Ⅱ-1和"],
            ["正常儿子Ⅱ-2。Ⅱ-2与一个基因型为Aa的正常女性结婚，"],
            ["求他们生一个患病孩子的概率。"],
        ],
        # the page prints the generation numerals as Ⅰ / Ⅱ (one character each); NFKC makes them I / II
        "plain": ["某常染色体隐性遗传病，Ⅰ-1与Ⅰ-2表现正常，生有患病女儿Ⅱ-1和",
                  "正常儿子Ⅱ-2。Ⅱ-2与一个基因型为Aa的正常女性结婚，", "求他们生一个患病孩子的概率。"],
        "pedigree": True,
    },
    "d6": {
        "seed": 6,
        "top": 130, "lead": 96,
        "lines": [
            ["CH", ("sub", "4"), "、NH", ("sub", "3"), "、H", ("sub", "2"), "O分子的键角依次为109°28′、107°、105°。"],
            ["(1)用价层电子对互斥模型判断这三种分子的空间结构，"],
            ["并指出中心原子的杂化类型；"],
            ["(2)解释这三种分子的键角依次减小的原因；"],
            ["(3)判断CO", ("sub", "2"), "分子的空间结构和碳原子的杂化类型。"],
        ],
        "plain": ["CH4、NH3、H2O分子的键角依次为109°28′、107°、105°。", "(1)用价层电子对互斥模型判断这三种分子的空间结构，",
                  "并指出中心原子的杂化类型；", "(2)解释这三种分子的键角依次减小的原因；", "(3)判断CO2分子的空间结构和碳原子的杂化类型。"],
    },
}

# A problem without a hand-written lesson (fixtures/problems/p07_bio_dihybrid.md): the "unknown
# problem" picture of the e2e suite. No index: the test uploads it.
UNKNOWN = {
    "seed": 7,
    "top": 150, "lead": 96,
    "lines": [
        ["豌豆的黄色(Y)对绿色(y)为显性，圆粒(R)对皱粒(r)为显性，"],
        ["两对基因独立遗传。基因型为YyRr的植株自交，"],
        ["求子代中绿色皱粒所占的比例。"],
    ],
}

# ---------------------------------------------------------------- the pedigree chart (PIL)

UNIT, HALF = 240, 28  # px per chart unit; half the side of a symbol
X0, ROWS = 430, {1: 425, 2: 585, 3: 745}  # x of chart unit 0; y of the three generations
STROKE = 3
LABEL_DX = 72  # generation numerals: this far left of chart unit 0 (close enough for the ingest to attach them)


def _xy(ind: tuple) -> tuple[float, float]:
    return X0 + ind[3] * UNIT, ROWS[ind[1]]


def draw_symbol(d: ImageDraw.ImageDraw, x: float, y: float, sex: str, pheno: str, half: float = HALF) -> None:
    """Square = male, circle = female, diamond = sex not known; filled = affected; ``?`` = not known."""
    fill = INK if pheno == "affected" else None
    box = [x - half, y - half, x + half, y + half]
    if sex == "male":
        d.rectangle(box, outline=INK, fill=fill, width=STROKE)
    elif sex == "female":
        d.ellipse(box, outline=INK, fill=fill, width=STROKE)
    else:
        r = half * 1.18
        d.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], outline=INK, fill=fill, width=STROKE)
    if pheno == "unknown":
        font = ImageFont.truetype(TIMES, 38)
        d.text((x - font.getlength("?") / 2, y - 22), "?", font=font, fill=INK)


def draw_pedigree(d: ImageDraw.ImageDraw, ped: dict) -> tuple[int, int, int, int]:
    """Draw the chart; returns its ink box in pixels (before the page is tilted)."""
    inds = {i[0]: i for i in ped["inds"]}
    num = ImageFont.truetype(TIMES, 30)
    gen = ImageFont.truetype(TIMES, 40)
    for a, b, kids in ped["couples"]:
        (xa, ya), (xb, _) = _xy(inds[a]), _xy(inds[b])
        d.line([(xa + HALF, ya), (xb - HALF, ya)], fill=INK, width=STROKE)  # marriage line
        mid = (xa + xb) / 2
        tops = [(_xy(inds[k])[0], _xy(inds[k])[1] - HALF * (1.18 if inds[k][4] == "unknown" else 1)) for k in kids]
        if len(kids) == 1:
            d.line([(mid, ya), (mid, tops[0][1])], fill=INK, width=STROKE)
            continue
        bar = ya + 82  # sibship bar between the two generations
        d.line([(mid, ya), (mid, bar)], fill=INK, width=STROKE)
        d.line([(min(x for x, _ in tops), bar), (max(x for x, _ in tops), bar)], fill=INK, width=STROKE)
        for x, top in tops:
            d.line([(x, bar), (x, top)], fill=INK, width=STROKE)
    for ind in ped["inds"]:
        x, y = _xy(ind)
        draw_symbol(d, x, y, ind[4], ind[5])
        d.text((x + HALF + 8, y + 6), str(ind[2]), font=num, fill=INK)
    for g, y in ROWS.items():
        label = ROMAN[g]
        d.text((X0 - LABEL_DX - gen.getlength(label) / 2, y - 24), label, font=gen, fill=INK)
    # legend, inside the box of the chart so that the ingest attaches its words to the figure
    cjk = ImageFont.truetype(base.SONGTI, 30, index=6)
    lx, ly = X0 + 1.42 * UNIT, ROWS[1] - 26
    for row, (pheno, word) in enumerate((("normal", "正常"), ("affected", "患病"))):
        y = ly + row * 50 + 14
        draw_symbol(d, lx + 14, y, "male", pheno, 13)
        draw_symbol(d, lx + 52, y, "female", pheno, 13)
        d.text((lx + 78, y - 17), word, font=cjk, fill=INK)
    xs = [_xy(i)[0] for i in ped["inds"]]
    return int(X0 - LABEL_DX - 36), int(ROWS[1] - HALF - 6), int(max(xs) + HALF + 40), int(ROWS[3] + HALF * 1.18 + 6)


# ---------------------------------------------------------------- pages


def draw_line(d: ImageDraw.ImageDraw, x: float, y: float, runs: list) -> None:
    """``make_materials_v02.draw_line`` with the degree and minute marks set in Times as well (the
    full-width glyphs of the CJK font would leave a gap after every angle)."""
    cjk = ImageFont.truetype(base.SONGTI, v02.SIZE, index=6)
    latin = ImageFont.truetype(TIMES, v02.SIZE)
    small = ImageFont.truetype(TIMES, v02.SMALL)
    for run in runs:
        kind, text = ("normal", run) if isinstance(run, str) else run
        for ch in text:
            if kind == "normal":
                font = latin if v02._is_latin(ch) or ch in "°′" else cjk
                d.text((x, y + (4 if font is latin else 0)), ch, font=font, fill=INK)
            else:
                font = small
                d.text((x + 1, y + (-4 if kind == "sup" else 26)), ch, font=font, fill=INK)
            x += font.getlength(ch) + (1 if kind != "normal" else 0)


def render(spec: dict) -> Image.Image:
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    for i, runs in enumerate(spec["lines"]):
        draw_line(d, 96, spec["top"] + i * spec["lead"], runs)
    if spec.get("pedigree"):
        draw_pedigree(d, PEDIGREE)
    img = img.rotate(ANGLE, resample=Image.Resampling.BICUBIC, fillcolor=PAPER)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    rng = np.random.default_rng(20261207 + spec["seed"])
    arr = np.asarray(img).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    light = 1.0 - 0.10 * ((xx / W - 0.35) ** 2 + (yy / H - 0.3) ** 2)
    arr = arr * light[..., None] + rng.normal(0, 2.5, (H, W, 1))
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def chart_box() -> tuple[float, float, float, float]:
    """The chart's ink box on the tilted page, normalised (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = draw_pedigree(ImageDraw.Draw(Image.new("RGB", (W, H), PAPER)), PEDIGREE)
    pts = [base.rot(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return (min(p[0] for p in pts) / W, min(p[1] for p in pts) / H, max(p[0] for p in pts) / W, max(p[1] for p in pts) / H)


def fold(s: str) -> str:
    """Width-folded text for comparing drawn and recognised lines. OCR returns the minute mark of
    109°28′ as an apostrophe; the scripts quote what was recognised."""
    return v02.nfkc(s).replace("′", "'")


def main() -> int:
    from ingest.index import build

    ok = True
    for mid, spec in MATERIALS.items():
        png = GOLDEN / f"{mid}.png"
        render(spec).save(png, optimize=True)
        index = build(png.read_bytes(), mid).index.model_dump(mode="json")
        index["pages"][0]["img"] = png.name
        AnchorIndex.model_validate(index)
        got = [ln["text"] for b in index["blocks"] for ln in b["lines"]]
        print(f"{mid}: blocks {[(b['id'], b['kind'], len(b['lines'])) for b in index['blocks']]}")
        for want, have in zip(spec["plain"], got):
            same = fold(want) == fold(have)
            ok &= same
            print(f"  {'ok  ' if same else 'DIFF'} {have!r}" + ("" if same else f"   drawn {want!r}"))
        if len(got) != len(spec["plain"]):
            ok = False
            print(f"  DIFF {len(got)} lines recognised, {len(spec['plain'])} drawn: {got[len(spec['plain']):]}")
        if spec.get("pedigree"):
            figs = [b for b in index["blocks"] if b["kind"] == "figure"]
            want = chart_box()
            if len(figs) != 1:
                ok = False
                print(f"  DIFF the chart was found as {len(figs)} figures")
            else:
                q = figs[0]["quad"]
                have = (min(q[0::2]), min(q[1::2]), max(q[0::2]), max(q[1::2]))
                near = all(abs(a - b) < 0.05 for a, b in zip(want, have))
                ok &= near
                print(f"  {'ok  ' if near else 'DIFF'} figure {figs[0]['id']} at {[round(v, 3) for v in have]}, drawn at {[round(v, 3) for v in want]}")
        (GOLDEN / f"{mid}.index.json").write_text(base.dump_index(index), encoding="utf-8")
    ASSETS.mkdir(parents=True, exist_ok=True)
    render(UNKNOWN).save(ASSETS / "unknown-p07.png", optimize=True)
    print(f"wrote {(ASSETS / 'unknown-p07.png').relative_to(HERE.parents[1])}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
