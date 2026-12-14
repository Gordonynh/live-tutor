"""Columns and reading order of a page (V09-ARCH §3.3 steps 2 and 5), in pixels.

A simplified XY cut, written here rather than taken from a library:

1. Deskew in coordinates only: the median angle of the OCR line tops; above 0.5° every box is rotated back before the
   analysis. Stored boxes stay those of the original image.
2. A gutter is the x in the middle 30–70% of a range that the fewest narrow lines (< 0.6 of the range) cover. It
   counts when at most 5% of the narrow lines cross it while sharing a row with column text (a centred title or
   footer on a row of its own is a full-width line, not a reason to doubt the gutter, but only a few such lines may
   cross: prose around an option grid is not a column layout), narrow lines are the majority, both sides hold lines
   and an actual gap separates them. Each side is searched once more (three columns of an A3 landscape paper).
3. Lines and figures that cross a gutter are full-width (通栏), and so is a blank strip across every column right
   above a section heading. They cut the page into horizontal bands; the reading order is band by band, and inside
   a band column by column, top to bottom. On a plain two-column page that is: full-width lines above the columns,
   the left column, the right column, full-width lines below.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

MIN_SKEW = 0.5  # degrees


@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2


def estimate_skew(quads: list[np.ndarray]) -> float:
    """Degrees, counter-clockwise positive, from the top edges of long line boxes (4×2 pixel arrays)."""
    angles = []
    for q in quads:
        (x0, y0), (x1, y1) = q[0], q[1]
        w = math.hypot(x1 - x0, y1 - y0)
        h = math.hypot(*(q[3] - q[0]))
        if w >= 4 * max(h, 1.0):
            angles.append(math.degrees(math.atan2(-(y1 - y0), x1 - x0)))
    if len(angles) < 3:
        return 0.0
    a = float(np.median(angles))
    return round(a, 3) if abs(a) > MIN_SKEW else 0.0


def deskew_box(points: np.ndarray, skew: float, w: float, h: float) -> Box:
    """Axis-aligned box of the points after undoing a counter-clockwise rotation of ``skew`` degrees about the page
    centre (image coordinates, y down)."""
    p = np.asarray(points, dtype=float).reshape(-1, 2)
    if skew:
        t = math.radians(skew)
        c, s = math.cos(t), math.sin(t)
        dx, dy = p[:, 0] - w / 2, p[:, 1] - h / 2
        p = np.stack([dx * c - dy * s + w / 2, dx * s + dy * c + h / 2], axis=1)
    return Box(float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))


def reskew_box(b: Box, skew: float, w: float, h: float) -> Box:
    """Inverse of ``deskew_box`` for a box: the axis-aligned bounds of its corners in the original image."""
    pts = np.array([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]], dtype=float)
    return deskew_box(pts, -skew, w, h) if skew else b


def line_height(boxes: list[Box], page_h: float) -> float:
    hs = [b.h for b in boxes if b.h > 0]
    return float(np.median(hs)) if hs else page_h / 30


def _gutter(lines: list[Box], x0: float, x1: float, lh: float, depth: int = 0) -> float | None:
    width = x1 - x0
    inside = [b for b in lines if x0 - lh <= b.cx <= x1 + lh]
    narrow = [b for b in inside if b.w < 0.6 * width]
    if len(narrow) < 4 or len(narrow) < 0.5 * len(inside):
        return None
    lo, hi = int(x0 + 0.3 * width), int(x0 + 0.7 * width)
    if hi - lo < 3:
        return None
    cov = np.zeros(hi - lo + 1, dtype=np.int32)
    for b in narrow:
        a, z = max(int(b.x0), lo), min(int(math.ceil(b.x1)), hi)
        if z >= a:
            cov[a - lo:z - lo + 1] += 1
    m = int(cov.min()) + max(1, int(0.05 * len(narrow)))  # a few centred titles may cross the real gap
    best, run, best_len, start = None, 0, 0, 0
    for i, v in enumerate(cov):  # the middle of the longest run near the minimum
        if v <= m:
            if run == 0:
                start = i
            run += 1
            if run > best_len:
                best_len, best = run, start + run // 2
        else:
            run = 0
    g = lo + (best or 0)
    left = [b for b in narrow if b.x1 <= g]
    right = [b for b in narrow if b.x0 >= g]
    # a line crossing the gutter is fine when it has a row of its own (a centred title, a page footer); it is a
    # problem when it shares its row with column text
    sides = left + right

    def shares_row(b: Box) -> bool:
        return any(min(b.y1, o.y1) - max(b.y0, o.y0) > 0.3 * min(b.h, o.h) for o in sides)

    crossing = [b for b in inside if b.x0 < g < b.x1]
    bad = [b for b in crossing if b.w < 0.6 * width and shares_row(b)]
    if len(bad) > 0.05 * len(narrow):
        return None
    # lines on rows of their own across the gap become full-width separators; a real column layout has few of
    # them, a column of prose with an option grid in it has many
    if len(crossing) - len(bad) > max(6, 0.15 * len(inside)):
        return None
    need = max(2, int(0.08 * len(narrow)))
    if len(left) < need or len(right) < need:
        return None
    # each side must be filled with text (an option grid is not): lines running most of the side, or at the top
    # level, where a side may hold two more columns, at least a third of it
    for side, a, z in ((left, x0, g), (right, g, x1)):
        span = max(b.x1 for b in side) - min(b.x0 for b in side)
        if depth:
            full = [b for b in side if b.w >= 0.7 * span]
            if span < 0.5 * (z - a):
                return None
        else:
            full = [b for b in side if b.w >= 0.35 * (z - a)]
        if len(full) < max(2, 0.2 * len(side)):
            return None
    if min(b.x0 for b in right) - max(b.x1 for b in left) < 0.5 * lh:
        return None
    return float(g)


def find_gutters(lines: list[Box], x0: float, x1: float, lh: float, depth: int = 0) -> list[float]:
    g = _gutter(lines, x0, x1, lh, depth)
    if g is None:
        return []
    if depth >= 1:
        return [g]
    left = [b for b in lines if b.cx < g]
    right = [b for b in lines if b.cx > g]
    return find_gutters(left, x0, g, lh, depth + 1) + [g] + find_gutters(right, g, x1, lh, depth + 1)


@dataclass
class Order:
    order: list[int]  # line indices in reading order
    line_col: list[int | None]  # per line (input order): column index, None = full width
    fig_col: list[int | None]  # per figure
    columns: list[Box]  # deskewed pixel boxes, left to right
    lh: float


def _column_of(b: Box, spans: list[tuple[float, float]], tol: float) -> int | None:
    for k, (a, z) in enumerate(spans):
        if b.x0 >= a - tol and b.x1 <= z + tol:
            return k
    return None


def _rows(idx: list[int], boxes: list[Box], lh: float) -> list[int]:
    """Top to bottom; lines whose centres are within 0.6 line heights form a row, read left to right."""
    rows: list[list[int]] = []
    for i in sorted(idx, key=lambda i: boxes[i].cy):
        if rows and abs(boxes[i].cy - boxes[rows[-1][0]].cy) < 0.6 * lh:
            rows[-1].append(i)
        else:
            rows.append([i])
    return [i for row in rows for i in sorted(row, key=lambda i: boxes[i].x0)]


def _soft_cuts(lines: list[Box], figures: list[Box], starts: list[bool], lh: float, line_col: list[int | None],
               fig_col: list[int | None], ncols: int) -> set[float]:
    """Blank strips across the whole page (every column empty for at least 1.5 line heights, and every column
    holding something further down) directly above a section heading: the layout starts a new band there even
    without a full-width line. A column that simply ended early is not such a strip; a gap above a question number
    is too common by chance to count."""
    spans = sorted([(b.y0, b.y1) for b in lines] + [(b.y0, b.y1) for b in figures])
    # what counts as "something further down" in a column: its own lines and figures, or a figure across the page
    # (not a full-width line: a page footer is below every column)
    items = [(b, c) for b, c in zip(lines, line_col) if c is not None] + list(zip(figures, fig_col))
    cuts: set[float] = set()
    end = -math.inf
    for y0, y1 in spans:
        if end > -math.inf and y0 - end >= 1.5 * lh:
            below = [i for i, b in enumerate(lines) if y0 - 0.5 * lh <= b.y0 <= y0 + 0.5 * lh]
            filled = all(any(b.y0 >= y0 - 0.5 * lh and (c is None or c == k) for b, c in items)
                         for k in range(ncols))
            if below and filled and starts[min(below, key=lambda i: lines[i].x0)]:
                cuts.add((end + y0) / 2)
        end = max(end, y1)
    return cuts


def reading_order(lines: list[Box], figures: list[Box], page_w: float, page_h: float,
                  starts: list[bool] | None = None) -> Order:
    """Columns and reading order of deskewed line and figure boxes. ``starts[i]``: line i is a section heading, used
    to find bands that have no full-width line between them."""
    lh = line_height(lines, page_h)
    if not lines:
        return Order([], [], [0] * len(figures), [], lh)
    gutters = find_gutters(lines, 0.0, page_w, lh)
    edges = [0.0, *gutters, page_w]
    spans = list(zip(edges[:-1], edges[1:]))
    if len(spans) == 1:
        idx = list(range(len(lines)))
        col = Box(min(b.x0 for b in lines), min(b.y0 for b in lines), max(b.x1 for b in lines),
                  max(b.y1 for b in lines))
        return Order(_rows(idx, lines, lh), [0] * len(lines), [0] * len(figures), [col], lh)

    line_col = [_column_of(b, spans, 0.5 * lh) for b in lines]
    fig_col = [_column_of(b, spans, lh) for b in figures]
    seps = sorted({lines[i].cy for i, c in enumerate(line_col) if c is None}
                  | {figures[i].cy for i, c in enumerate(fig_col) if c is None}
                  | (_soft_cuts(lines, figures, starts, lh, line_col, fig_col, len(spans)) if starts else set()))
    cuts = [-math.inf, *seps, math.inf]
    order: list[int] = []
    full = [i for i, c in enumerate(line_col) if c is None]
    for a, z in zip(cuts[:-1], cuts[1:]):
        for k in range(len(spans)):
            band = [i for i, c in enumerate(line_col) if c == k and a <= lines[i].cy < z]
            order += _rows(band, lines, lh)
        order += [i for i in sorted(full, key=lambda i: lines[i].x0) if lines[i].cy == z]
    columns = []
    for k, (a, z) in enumerate(spans):
        mine = [lines[i] for i, c in enumerate(line_col) if c == k]
        if mine:
            columns.append(Box(min(b.x0 for b in mine), min(b.y0 for b in mine), max(b.x1 for b in mine),
                               max(b.y1 for b in mine)))
        else:
            columns.append(Box(a, 0.0, z, page_h))
    return Order(order, line_col, fig_col, columns, lh)
