"""Page layout: figure regions, reading order, question blocks. Everything here is in pixels.

v0.1 handles a single column. A figure is a large connected ink region that is not OCR text;
short label-like OCR hits on or next to it (vertex letters, "图1") belong to the figure.
"""

from __future__ import annotations

import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .ocr import RawLine

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1

# "17." "3、" "例2" "第5题" start a question; "(1)" is a part of the current one.
_QSTART = re.compile(r"^(?:\d{1,3}[.、](?!\d)|例\d{1,2}|第\d{1,3}题)")
_LABEL = re.compile(r"^(?:图.{0,3}|[^一-鿿]{1,3})$")


@dataclass
class Block:
    kind: str  # question | text | figure
    lines: list[RawLine] = field(default_factory=list)
    rect: Rect | None = None  # figures only
    figures: list["Block"] = field(default_factory=list)


def _rect_of(line: RawLine) -> Rect:
    b = line.box
    return float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max())


def _grow(r: Rect, d: float) -> Rect:
    return r[0] - d, r[1] - d, r[2] + d, r[3] + d


def _union(a: Rect, b: Rect) -> Rect:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _touch(a: Rect, b: Rect) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _holds(r: Rect, x: float, y: float) -> bool:
    return r[0] <= x <= r[2] and r[1] <= y <= r[3]


def line_height(lines: list[RawLine], page_h: int) -> float:
    return float(np.median([ln.height for ln in lines])) if lines else page_h / 30


def _ink(img: Image.Image) -> np.ndarray:
    """Pixels clearly darker than the local paper colour (robust to uneven lighting)."""
    g = img.convert("L")
    w, h = g.size
    small = g.resize((max(w // 8, 1), max(h // 8, 1)), Image.Resampling.BOX).filter(ImageFilter.MaxFilter(9))
    paper = np.asarray(small.resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)
    return np.asarray(g, dtype=np.float32) < paper * 0.72


def find_figures(img: Image.Image, lines: list[RawLine]) -> list[Rect]:
    """Bounding boxes of large non-text ink regions, before labels are attached."""
    w, h = img.size
    lh = line_height(lines, h)
    ink = _ink(img)
    text = Image.new("1", (w, h), 0)
    d = ImageDraw.Draw(text)
    for ln in lines:  # erase recognised text, a little generously
        c = ln.center
        d.polygon([tuple(p + np.sign(p - c) * 0.15 * lh) for p in ln.box], fill=1)  # names-ok: NumPy API member
    ink &= ~np.asarray(text, dtype=bool)

    cell = max(4, round(lh / 5))
    gh, gw = h // cell, w // cell
    if gh < 3 or gw < 3:
        return []
    counts = ink[: gh * cell, : gw * cell].reshape(gh, cell, gw, cell).sum(axis=(1, 3))
    on = counts >= 2
    pad = np.pad(on, 1)
    fat = np.zeros_like(on)  # 3x3 dilation bridges dashed lines
    for dy in range(3):
        for dx in range(3):
            fat |= pad[dy : dy + gh, dx : dx + gw]

    seen = np.zeros_like(fat)
    rects: list[Rect] = []
    for y0, x0 in zip(*np.nonzero(fat)):
        if seen[y0, x0]:
            continue
        seen[y0, x0] = True
        todo = deque([(y0, x0)])
        ys, xs = [], []
        while todo:
            y, x = todo.popleft()
            if on[y, x]:
                ys.append(y)
                xs.append(x)
            for ny in range(max(y - 1, 0), min(y + 2, gh)):
                for nx in range(max(x - 1, 0), min(x + 2, gw)):
                    if fat[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        todo.append((ny, nx))
        if not ys:
            continue
        r = (min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell)
        if r[2] - r[0] < 2.5 * lh or r[3] - r[1] < 2.5 * lh:
            continue  # rules, stray strokes, text the OCR skipped
        inside = sum(len(ln.chars) for ln in lines if len(ln.chars) >= 6 and _holds(r, *ln.center))
        if inside > 40:
            continue  # a page frame or a table around running text, not a figure
        rects.append(r)

    merged = True
    while merged:  # parts of one drawing that are not connected by ink
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                if _touch(_grow(rects[i], lh / 2), rects[j]):
                    rects[i] = _union(rects[i], rects.pop(j))
                    merged = True
                    break
            if merged:
                break
    return rects


def split_figure_labels(lines: list[RawLine], figs: list[Rect], lh: float) -> tuple[list[RawLine], list[Rect]]:
    """Move OCR hits that belong to a figure out of the text; grow the figure to cover them."""
    text: list[RawLine] = []
    figs = list(figs)
    for ln in lines:
        cx, cy = ln.center
        for i, r in enumerate(figs):
            near = _holds(_grow(r, lh), cx, cy) and _LABEL.match(ln.text) is not None
            if near or (_holds(r, cx, cy) and len(ln.chars) < 6):
                figs[i] = _union(r, _rect_of(ln))
                break
        else:
            text.append(ln)
    return text, figs


def reading_order(lines: list[RawLine], lh: float) -> list[RawLine]:
    rows: list[list[RawLine]] = []
    for ln in sorted(lines, key=lambda l: l.center[1]):
        if rows and abs(ln.center[1] - rows[-1][0].center[1]) < 0.6 * lh:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    return [ln for row in rows for ln in sorted(row, key=lambda l: l.center[0])]


def starts_question(text: str) -> bool:
    return _QSTART.match(unicodedata.normalize("NFKC", text[:8])) is not None


def layout_page(img: Image.Image, raw: list[RawLine]) -> list[Block]:
    """Blocks of one page in reading order; each question / text block carries its figures."""
    w, h = img.size
    lh = line_height(raw, h)
    lines, figs = split_figure_labels(raw, find_figures(img, raw), lh)
    lines = reading_order(lines, lh)
    figs = [(max(r[0] - lh / 4, 0), max(r[1] - lh / 4, 0), min(r[2] + lh / 4, w), min(r[3] + lh / 4, h))
            for r in sorted(figs, key=lambda r: (r[1], r[0]))]

    blocks: list[Block] = []
    numbered = any(starts_question(ln.text) for ln in lines)
    for ln in lines:
        if starts_question(ln.text) or not blocks:
            blocks.append(Block("question" if starts_question(ln.text) or not numbered else "text"))
        blocks[-1].lines.append(ln)
    if figs and not blocks:
        blocks.append(Block("question"))

    # A figure belongs to the block whose stretch of the page (its first line down to the next
    # block's first line) it overlaps most: beside the text or below it, before the next question.
    tops = [0.0] + [_rect_of(b.lines[0])[1] for b in blocks[1:]] + [float(h)]
    for r in figs:
        overlap = [min(r[3], tops[i + 1]) - max(r[1], tops[i]) for i in range(len(blocks))]
        blocks[int(np.argmax(overlap))].figures.append(Block("figure", rect=r))
    return blocks
