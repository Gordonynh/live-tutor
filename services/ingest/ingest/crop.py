"""A question of a paper → its question material (V09-ARCH §3.5): one stitched PNG plus an anchor index whose boxes
are the page's char boxes moved into the stitched image. OCR is not run again.

Per region (in order): the crop is the box around the question's own lines (answer lines left out) and its figures,
grown by 12 px. Inside it, before cutting, every line that is not one of the question's own lines (its answer
lines, a neighbour's lines, an answer-zone line) and every review mask is painted white: whatever the split got
wrong, no answer text is ever in a question material. The pieces are stacked top to bottom, left-aligned, 24 px
apart, and scaled down when the long side exceeds 2400 px.

Block ``q1`` holds the question lines (``q1.L1…``), ``q1.fig1…`` its figures. The material id comes from the PNG
bytes, so cropping the same question again gives the same material (and the same cached lesson).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO

import numpy as np
from PIL import Image

from contracts import AnchorBlock, AnchorChar, AnchorIndex, AnchorLine, Page
from contracts.library import PageLayout, SplitQuestion

from .index import material_id_for, page_img
from .redact import paint, paint_rects

PAD = 12  # px around a region
GAP = 24  # px between stacked regions
MAX_SIDE = 2400
LINE_PAD = 2  # px around a foreign line painted white


DHASH_DEAD_ZONE = 2.0  # gray levels: a smaller difference is noise (the same value as tutor's library/dedup.py)


def dhash_gray(gray: np.ndarray) -> str:
    """dHash of a 2-D gray array (0..255): area-average to 8 rows × 9 columns, bit = left cell brighter than its right
    neighbour by more than ``DHASH_DEAD_ZONE``; 16 hex digits. Tutor's ``library.dedup.dhash_gray`` is the same
    function (the tutor environment has no PIL, so the figure is hashed here); both are tested against the same
    vector, so a change in one fails the other."""
    arr = np.asarray(gray, dtype=np.float64)
    if arr.ndim == 3:
        arr = arr.mean(axis=2)
    if arr.ndim != 2 or arr.size == 0:
        raise ValueError("a figure needs a 2-D (or H×W×C) array")
    if arr.max() <= 1.0:
        arr = arr * 255.0
    h, w = arr.shape
    ys = np.linspace(0, h, 9).astype(int)
    xs = np.linspace(0, w, 10).astype(int)
    small = np.empty((8, 9), dtype=np.float64)
    for i in range(8):
        for j in range(9):
            small[i, j] = arr[ys[i]:max(ys[i + 1], ys[i] + 1), xs[j]:max(xs[j + 1], xs[j] + 1)].mean()
    value = 0
    for b in ((small[:, :-1] - small[:, 1:]) > DHASH_DEAD_ZONE).flatten():
        value = (value << 1) | int(b)
    return f"{value:016x}"


class CropError(ValueError):
    """The question cannot be cropped (no regions, unknown line or page)."""


@dataclass
class Placed:
    """Where a piece of a page went: page pixels (x0, y0, x1, y1) → stitched image at (0, oy) before scaling."""

    page: int
    x0: int
    y0: int
    x1: int
    y1: int
    oy: int


@dataclass
class Cropped:
    png: bytes
    index: AnchorIndex
    text: str
    pieces: list[Placed]
    scale: float  # stitched pixels = (page pixels - piece origin + (0, oy)) * scale
    fig_hash: str | None = None  # dHash of the question's largest figure (None: no figure)


def _px(quad, w: int, h: int) -> np.ndarray:
    return np.array(quad, dtype=float).reshape(4, 2) * [w, h]


def _bounds(rects: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)


def _rq(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [x0, y0, x1, y0, x1, y1, x0, y1]


def crop_question(q: SplitQuestion, layouts: dict[int, PageLayout], images: dict[int, Image.Image]) -> Cropped:
    """``layouts`` / ``images`` by page number (only the pages of the question's regions are needed)."""
    if not q.regions:
        raise CropError("question without regions")
    answer = set(q.answer_lines)
    fig_best: tuple[float, str] | None = None  # (area, dHash) of the largest figure
    pieces = []  # (image, region x0, y0, lines, figures, page w, page h)
    for reg in q.regions:
        lay = layouts.get(reg.page)
        img = images.get(reg.page)
        if lay is None or img is None:
            raise CropError(f"page {reg.page} missing")
        W, H = img.size
        by_id = {ln.id: ln for ln in lay.lines}
        missing = [i for i in reg.lines if i not in by_id]
        if missing:
            raise CropError(f"unknown line on page {reg.page}")
        own = [by_id[i] for i in reg.lines if i not in answer]
        own_ids = {ln.id for ln in own}
        figs = [f for f in lay.figures if f.id in q.figures and _overlaps(f.rect, reg.rect)]
        rects = [(min(ln.quad[0::2]) * W, min(ln.quad[1::2]) * H, max(ln.quad[0::2]) * W, max(ln.quad[1::2]) * H)
                 for ln in own]
        rects += [(f.rect[0] * W, f.rect[1] * H, f.rect[2] * W, f.rect[3] * H) for f in figs]
        if not rects:
            if reg.lines:  # only answer lines here: nothing of the question to show
                continue
            rects = [(reg.rect[0] * W, reg.rect[1] * H, reg.rect[2] * W, reg.rect[3] * H)]
        x0, y0, x1, y1 = _bounds(rects)
        x0, y0 = max(int(x0) - PAD, 0), max(int(y0) - PAD, 0)
        x1, y1 = min(int(np.ceil(x1)) + PAD, W), min(int(np.ceil(y1)) + PAD, H)
        if x1 <= x0 or y1 <= y0:
            continue
        page = img.convert("RGB").copy()
        foreign = [_px(ln.quad, W, H) for ln in lay.lines if ln.id not in own_ids
                   and _overlaps(_rect_px(ln.quad, W, H), (x0, y0, x1, y1))]
        paint(page, foreign, LINE_PAD)
        masks = [(m.rect[0] * W, m.rect[1] * H, m.rect[2] * W, m.rect[3] * H) for m in q.masks if m.page == reg.page]
        paint_rects(page, masks)
        for f in figs:
            fx0, fy0, fx1, fy1 = (max(int(f.rect[0] * W), 0), max(int(f.rect[1] * H), 0),
                                  min(int(np.ceil(f.rect[2] * W)), W), min(int(np.ceil(f.rect[3] * H)), H))
            if fx1 > fx0 and fy1 > fy0 and (fig_best is None or (fx1 - fx0) * (fy1 - fy0) > fig_best[0]):
                fig_best = ((fx1 - fx0) * (fy1 - fy0), dhash_gray(np.asarray(page.crop((fx0, fy0, fx1, fy1)).convert("L"))))
        pieces.append((page.crop((x0, y0, x1, y1)), x0, y0, own, figs, W, H, reg.page))
    if not pieces:
        raise CropError("nothing to crop")

    width = max(p[0].width for p in pieces)
    height = sum(p[0].height for p in pieces) + GAP * (len(pieces) - 1)
    canvas = Image.new("RGB", (width, height), "white")
    y = 0
    placed = []
    where: list[Placed] = []
    for img, rx, ry, own, figs, W, H, pg in pieces:
        canvas.paste(img, (0, y))
        placed.append((y, rx, ry, own, figs, W, H))
        where.append(Placed(pg, rx, ry, rx + img.width, ry + img.height, y))
        y += img.height + GAP
    s = min(1.0, MAX_SIDE / max(width, height))
    if s < 1.0:
        canvas = canvas.resize((max(round(width * s), 1), max(round(height * s), 1)), Image.Resampling.LANCZOS)
    cw, ch = canvas.size
    sx, sy = cw / width, ch / height

    def move(qd, W: int, H: int, rx: int, ry: int, oy: int) -> list[float]:
        out: list[float] = []
        for i in range(0, 8, 2):
            x = (qd[i] * W - rx) * sx / cw
            yy = (qd[i + 1] * H - ry + oy) * sy / ch
            out += [round(min(max(x, 0.0), 1.0), 5), round(min(max(yy, 0.0), 1.0), 5)]
        return out

    lines: list[AnchorLine] = []
    fig_blocks: list[AnchorBlock] = []
    for oy, rx, ry, own, figs, W, H in placed:
        for ln in own:
            k = len(lines) + 1
            chars = [AnchorChar(c=c.c, q=move(c.q, W, H, rx, ry, oy), conf=c.conf) for c in ln.chars]
            lines.append(AnchorLine(id=f"q1.L{k}", text=ln.text, conf=ln.conf, quad=move(ln.quad, W, H, rx, ry, oy),
                                    chars=chars))
        for f in figs:
            m = len(fig_blocks) + 1
            fig_blocks.append(AnchorBlock(id=f"q1.fig{m}", page=0, kind="figure", lines=[],
                                          quad=move(_rq(*f.rect), W, H, rx, ry, oy)))
    quads = [ln.quad for ln in lines] + [b.quad for b in fig_blocks]
    xs = [v for qd in quads for v in qd[0::2]] or [0.0, 1.0]
    ys = [v for qd in quads for v in qd[1::2]] or [0.0, 1.0]
    block = AnchorBlock(id="q1", page=0, kind="question", quad=_rq(min(xs), min(ys), max(xs), max(ys)), lines=lines)

    buf = BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    png = buf.getvalue()
    sha = hashlib.sha256(png).hexdigest()
    index = AnchorIndex(material=material_id_for(sha), sha256=sha, pages=[Page(n=0, w=cw, h=ch, img=page_img(0))],
                        blocks=[block, *fig_blocks])
    return Cropped(png, index, "\n".join(ln.text for ln in lines), where, s, fig_best[1] if fig_best else None)


def _rect_px(quad, W: int, H: int) -> tuple[float, float, float, float]:
    return min(quad[0::2]) * W, min(quad[1::2]) * H, max(quad[0::2]) * W, max(quad[1::2]) * H


def _overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
