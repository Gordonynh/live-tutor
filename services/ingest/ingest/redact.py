"""Painting things white: the header name fields of a paper (V09-ARCH §3.3 step 4, §8) and, in question materials,
answer lines and everything that is not the question (§3.5).

The name fields are found on the first page of a paper, above the first 大题 heading or question number: a line that
names a field (姓名 / 班级 / 学号 / 考号 / 准考证号 / 座位号 / 学校 followed by a colon or a blank) is dropped, and so
is every other line on the same row above that point (a handwritten name is often its own OCR box). Their text never
reaches a ``PageLayout`` and their pixels are painted white on the stored page image, a little generously, so that
OCR run again on the page finds nothing.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from . import classify
from .columns import Box

PAD = 0.25  # of the line height, around a redacted line


def name_lines(texts: list[str], boxes: list[Box], order: list[int]) -> set[int]:
    """Indices (into texts / boxes) of the header lines to drop. ``order`` is the reading order."""
    stop_y = None
    for i in order:
        if classify.section_heading(texts[i]) is not None or classify.qstart_number(texts[i]) is not None \
                or classify.is_notice(texts[i]):
            stop_y = boxes[i].y0
            break
    head = [i for i in order if stop_y is None or boxes[i].y1 <= stop_y + 0.25 * max(boxes[i].h, 1.0)]
    if stop_y is None:  # no question on this page: only the top third can be a header
        page_bottom = max((b.y1 for b in boxes), default=0.0)
        head = [i for i in head if boxes[i].y1 <= page_bottom / 3]
    hits = {i for i in head if classify.is_name_line(texts[i])}
    for i in list(hits):  # the rest of the row: the name itself may be a separate box
        b = boxes[i]
        for j in head:
            o = boxes[j]
            if j not in hits and min(b.y1, o.y1) - max(b.y0, o.y0) >= 0.5 * min(b.h, o.h):
                hits.add(j)
    return hits


def paint(img: Image.Image, quads: list[np.ndarray], pad: float = 0.0) -> Image.Image:
    """Fill each 4×2 pixel quad (grown by ``pad`` pixels on every side) with white, in place."""
    if not quads:
        return img
    d = ImageDraw.Draw(img)
    for q in quads:
        q = np.asarray(q, dtype=float).reshape(4, 2)
        c = q.mean(axis=0)
        pts = [tuple(p + np.sign(p - c) * pad) for p in q]  # names-ok: NumPy API member
        d.polygon(pts, fill="white")
    return img


def paint_rects(img: Image.Image, rects: list[tuple[float, float, float, float]], pad: float = 0.0) -> Image.Image:
    if not rects:
        return img
    d = ImageDraw.Draw(img)
    for x0, y0, x1, y1 in rects:
        d.rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad], fill="white")
    return img
