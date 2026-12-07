"""resolve(line id, quote) -> page quads (MVP-ARCH §4.1 rule 4).

The quote must match exactly inside the line after removing whitespace and unifying full- and
half-width forms (NFKC). Letters and digits are never fuzzy-matched: a miss falls back to the
whole line with coarse=True, which the client draws as a side bar.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

from PIL import Image

from contracts import AnchorBlock, AnchorIndex, AnchorLine, Page


@dataclass
class Resolved:
    mat: str
    page: int
    quads: list[list[float]]
    src: str  # "q1.L1[22:30]" for an exact hit, "q1.L1" for a whole line
    coarse: bool


def normalize(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s).split())


def find_line(index: AnchorIndex, line_id: str) -> tuple[AnchorBlock, AnchorLine]:
    """Accepts the material-relative id ("q1.L2") or the script form with an alias ("D1.q1.L2")."""
    for lid in (line_id, line_id.partition(".")[2]):
        for b in index.blocks:
            for ln in b.lines:
                if ln.id == lid:
                    return b, ln
    raise KeyError(line_id)


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Character range [c0, c1) of the first exact occurrence of quote in text, both normalised."""
    norm, owner = [], []  # owner[k] = index in text of the character that produced norm[k]
    for i, c in enumerate(text):
        for n in normalize(c):
            norm.append(n)
            owner.append(i)
    q = normalize(quote)
    k = "".join(norm).find(q) if q else -1
    return (owner[k], owner[k + len(q) - 1] + 1) if k >= 0 else None


def _span_quad(line: AnchorLine, c0: int, c1: int, page: Page) -> list[float]:
    """Box around chars[c0:c1], aligned with the line's own direction (photos are rarely level)."""
    w, h = page.w, page.h
    lq = line.quad
    ux, uy = (lq[2] - lq[0]) * w, (lq[3] - lq[1]) * h
    n = math.hypot(ux, uy) or 1.0
    ux, uy = ux / n, uy / n
    us, vs = [], []
    for ch in line.chars[c0:c1]:
        for x, y in zip(ch.q[0::2], ch.q[1::2]):
            us.append(x * w * ux + y * h * uy)
            vs.append(-x * w * uy + y * h * ux)
    out: list[float] = []
    for u, v in ((min(us), min(vs)), (max(us), min(vs)), (max(us), max(vs)), (min(us), max(vs))):
        out += [round(min(max((u * ux - v * uy) / w, 0.0), 1.0), 5),
                round(min(max((u * uy + v * ux) / h, 0.0), 1.0), 5)]
    return out


def resolve(index: AnchorIndex, line_id: str, quote: str | None = None) -> Resolved:
    """Raises KeyError when the line does not exist. An empty quote means the whole line."""
    block, line = find_line(index, line_id)
    if not quote or not normalize(quote):
        return Resolved(index.material, block.page, [list(line.quad)], line.id, False)
    hit = find_quote(line.text, quote)
    if hit is None:
        return Resolved(index.material, block.page, [list(line.quad)], line.id, True)
    quad = _span_quad(line, hit[0], hit[1], index.pages[block.page])
    return Resolved(index.material, block.page, [quad], f"{line.id}[{hit[0]}:{hit[1]}]", False)


def crop(img: Image.Image, quad: list[float], pad: float = 0.0) -> Image.Image:
    """Cut a page-normalised quad out of the page image, rectified; pad is in pixels."""
    w, h = img.size
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = [(quad[i] * w, quad[i + 1] * h) for i in range(0, 8, 2)]
    cw, ch = math.hypot(x1 - x0, y1 - y0), math.hypot(x3 - x0, y3 - y0)
    ux, uy = ((x1 - x0) / cw, (y1 - y0) / cw) if cw else (1.0, 0.0)
    vx, vy = ((x3 - x0) / ch, (y3 - y0) / ch) if ch else (0.0, 1.0)

    def at(x: float, y: float, du: float, dv: float) -> tuple[float, float]:
        return x + du * ux + dv * vx, y + du * uy + dv * vy

    src = (*at(x0, y0, -pad, -pad), *at(x3, y3, -pad, pad), *at(x2, y2, pad, pad), *at(x1, y1, pad, -pad))
    size = (max(round(cw + 2 * pad), 1), max(round(ch + 2 * pad), 1))
    return img.transform(size, Image.Transform.QUAD, src, Image.Resampling.BICUBIC)
