"""Material quote resolution (MVP-ARCH §4.1 rule 4, §4.5): find a quote inside one anchor line
by exact match after removing whitespace and NFKC-folding full/half-width forms, and turn the
matched character boxes into one page-normalised quad (same rules as ``ingest.resolve``, WP4). Letters and digits are never fuzzy-matched;
a quote that does not match is reported to the caller, which falls back to a coarse side bar."""

from __future__ import annotations

import math
import unicodedata

from contracts import AnchorLine, Quad


def normalize(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s).split())


def find_quote(line: AnchorLine, quote: str) -> tuple[int, int] | None:
    """Character range ``[i, j)`` of ``quote`` in ``line.chars``, or None."""
    flat, owner = "", []
    for k, ch in enumerate(line.chars):
        piece = normalize(ch.c)  # NFKC may expand one character into several
        flat += piece
        owner += [k] * len(piece)
    want = normalize(quote)
    pos = flat.find(want) if want else -1
    if pos < 0:
        return None
    return owner[pos], owner[pos + len(want) - 1] + 1


def span_quad(line: AnchorLine, i: int, j: int, page_w: int, page_h: int) -> Quad:
    """Box around characters ``[i, j)``, aligned with the line's own direction (photos are rarely
    level): the character corners are projected onto the line's axis and its normal, in pixels,
    and the extremes give the four corners. Same rule as ``ingest.resolve``."""
    ax, ay = (line.quad[2] - line.quad[0]) * page_w, (line.quad[3] - line.quad[1]) * page_h
    norm = math.hypot(ax, ay) or 1.0
    ax, ay = ax / norm, ay / norm
    corners = [(x * page_w, y * page_h) for ch in line.chars[i:j] for x, y in zip(ch.q[0::2], ch.q[1::2])]
    along = [x * ax + y * ay for x, y in corners]
    across = [y * ax - x * ay for x, y in corners]
    quad: list[float] = []
    for u, v in ((min(along), min(across)), (max(along), min(across)), (max(along), max(across)),
                 (min(along), max(across))):
        quad += [round(min(max((u * ax - v * ay) / page_w, 0.0), 1.0), 5),
                 round(min(max((u * ay + v * ax) / page_h, 0.0), 1.0), 5)]
    return tuple(quad)
