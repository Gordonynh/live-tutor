"""PDF text layer -> text lines with per-character boxes, super / subscripts restored (V09-ARCH §3.3 step 1).

pypdfium2 (PDFium, BSD-3 / Apache-2.0) gives every character's unicode, its loose box and its origin (the point on
the baseline). Plain text extraction loses scripts: an HTML ``<sup>2</sup>`` comes out as a separate line "2" and a
subscript just runs on ("an"). Here a character is a superscript when its baseline sits clearly above the line's main
baseline (and it is set smaller), a subscript when it sits below. They are written ``x^2``, ``a_n``; a run of two or
more scripted characters is braced (``x^{10}``, ``a_{n+1}``). The markers ``^ _ { }`` are characters of their own
with a zero-width box at the left edge of the next glyph, so a line's text is always the concatenation of its chars
(the ``AnchorLine`` rule). Whitespace is dropped, as OCR drops it.

Everything returned is in pixels of the rendered page image (x right, y down), so text-layer lines and OCR lines go
through the same layout code.
"""

from __future__ import annotations

import ctypes
import statistics
import unicodedata
from dataclasses import dataclass

import numpy as np

from .ocr import RawChar, RawLine

MIN_CHARS = 30
"""A text layer with fewer visible characters is not trusted (a scan with a stray stamp, an empty page)."""
MIN_GOOD = 0.9
"""Share of printable, non-private-use characters a usable text layer needs (garbled fonts fail this)."""


@dataclass
class _Ch:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    base: float  # baseline y (pixels, y down)

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


def _good(c: str) -> bool:
    cat = unicodedata.category(c)
    return cat not in ("Co", "Cn", "Cs", "Cc") and c != "�"


def _page_chars(page, img_w: int, img_h: int) -> list[_Ch] | None:
    """Visible characters of one page in content order, or None when the page has no usable text layer."""
    import pypdfium2.raw as raw

    if page.get_rotation() % 360:
        return None  # rotated pages: let OCR read the rendered image
    left, bottom, right, top = page.get_cropbox()
    pw, ph = right - left, top - bottom
    if pw <= 0 or ph <= 0:
        return None
    sx, sy = img_w / pw, img_h / ph
    tp = page.get_textpage()
    try:
        n = tp.count_chars()
        out: list[_Ch] = []
        good = total = 0
        ox, oy = ctypes.c_double(), ctypes.c_double()
        for i in range(n):
            if raw.FPDFText_IsGenerated(tp, i):
                continue
            u = raw.FPDFText_GetUnicode(tp, i)
            try:
                c = chr(u)
            except ValueError:
                c = "�"
            if c.isspace() or not c:
                continue
            total += 1
            if _good(c) and not raw.FPDFText_HasUnicodeMapError(tp, i):
                good += 1
            x0, b, r, t = tp.get_charbox(i, loose=True)
            if r - x0 <= 0 or t - b <= 0:
                x0, b, r, t = tp.get_charbox(i, loose=False)
            raw.FPDFText_GetCharOrigin(tp, i, ox, oy)
            out.append(_Ch(c, (x0 - left) * sx, (top - t) * sy, (r - left) * sx, (top - b) * sy,
                           (top - oy.value) * sy))
        if total < MIN_CHARS or good < MIN_GOOD * total:
            return None
        return out
    finally:
        tp.close()


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _group(chars: list[_Ch]) -> list[list[_Ch]]:
    """Lines in content order: a char continues the current line when it sits in the line's band and to the right
    of the previous char without a wide gap. Producers that emit scripts out of order are handled afterwards."""
    lines: list[list[_Ch]] = []
    band = (0.0, 0.0)
    for ch in chars:
        if lines:
            prev = lines[-1][-1]
            bh = band[1] - band[0]
            v = _overlap(ch.y0, ch.y1, *band) / max(min(ch.h, bh), 1e-6)
            if v >= 0.5 and ch.x0 >= prev.x0 and ch.x0 - prev.x1 <= 2.5 * bh:
                lines[-1].append(ch)
                if ch.h > bh * 1.05:
                    band = (ch.y0, ch.y1)
                continue
        lines.append([ch])
        band = (ch.y0, ch.y1)
    return _merge_orphans(lines)


def _merge_orphans(lines: list[list[_Ch]]) -> list[list[_Ch]]:
    """A short run of small glyphs written separately (scripts emitted after their line) joins the line it sits in."""
    if len(lines) < 2:
        return lines
    med = statistics.median(ch.h for ln in lines for ch in ln)
    keep: list[list[_Ch]] = []
    orphans: list[list[_Ch]] = []
    for ln in lines:
        (orphans if len(ln) <= 4 and max(ch.h for ch in ln) < 0.9 * med else keep).append(ln)
    if not orphans or not keep:
        return lines
    order = {id(ln): k for k, ln in enumerate(lines)}
    for orphan in orphans:
        ox0, ox1 = min(c.x0 for c in orphan), max(c.x1 for c in orphan)
        oy0, oy1 = min(c.y0 for c in orphan), max(c.y1 for c in orphan)
        best, score = None, 0.0
        for ln in keep:
            y0, y1 = min(c.y0 for c in ln), max(c.y1 for c in ln)
            x0, x1 = min(c.x0 for c in ln), max(c.x1 for c in ln)
            v = _overlap(oy0, oy1, y0, y1) / max(oy1 - oy0, 1e-6)
            hgap = max(x0 - ox1, ox0 - x1, 0.0)
            if v >= 0.5 and hgap <= (y1 - y0) and v > score:
                best, score = ln, v
        if best is None:
            keep.append(orphan)
        else:
            best.extend(orphan)
            best.sort(key=lambda c: c.x0)
    keep.sort(key=lambda ln: order[id(ln)])
    return keep


def _scripts(line: list[_Ch]) -> list[int]:
    """Per char: 0 on the baseline, 1 superscript, -1 subscript."""
    hmax = max(ch.h for ch in line)
    main = [ch for ch in line if ch.h >= 0.92 * hmax]
    base = statistics.median(ch.base for ch in main)
    mh = statistics.median(ch.h for ch in main)
    out = []
    for ch in line:
        off = base - ch.base  # > 0: above the baseline
        small = ch.h < 0.9 * mh
        if off >= 0.15 * mh and (small or off >= 0.25 * mh):
            out.append(1)
        elif off <= -0.1 * mh and (small or off <= -0.25 * mh):
            out.append(-1)
        else:
            out.append(0)
    if all(s != 0 for s in out):
        return [0] * len(line)
    return out


def _box(x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float)


def _marker(c: str, at: _Ch) -> RawChar:
    """A zero-width char at the left edge of the next glyph."""
    return RawChar(c, 1.0, _box(at.x0, at.y0, at.x0, at.y1))


def _to_raw(line: list[_Ch]) -> RawLine:
    marks = _scripts(line)
    chars: list[RawChar] = []
    i = 0
    while i < len(line):
        s = marks[i]
        if s == 0:
            ch = line[i]
            chars.append(RawChar(ch.c, 1.0, _box(ch.x0, ch.y0, ch.x1, ch.y1)))
            i += 1
            continue
        j = i
        while j < len(line) and marks[j] == s:
            j += 1
        run = line[i:j]
        chars.append(_marker("^" if s > 0 else "_", run[0]))
        if len(run) > 1:
            chars.append(_marker("{", run[0]))
        chars += [RawChar(ch.c, 1.0, _box(ch.x0, ch.y0, ch.x1, ch.y1)) for ch in run]
        if len(run) > 1:
            nxt = line[j] if j < len(line) else None
            end = nxt if nxt is not None else _Ch("", run[-1].x1, run[-1].y0, run[-1].x1, run[-1].y1, run[-1].base)
            chars.append(_marker("}", end))
        i = j
    xs = [c.box[:, 0] for c in chars]
    ys = [c.box[:, 1] for c in chars]
    x0, x1 = float(min(v.min() for v in xs)), float(max(v.max() for v in xs))
    y0, y1 = float(min(v.min() for v in ys)), float(max(v.max() for v in ys))
    return RawLine(1.0, _box(x0, y0, x1, y1), chars)


def extract(page, img_w: int, img_h: int) -> list[RawLine] | None:
    """Text lines of a pypdfium2 page in pixel coordinates of its rendered image (img_w × img_h), or None when the
    page has no usable text layer (scan, garbled font, rotated page): the caller then OCRs the image."""
    chars = _page_chars(page, img_w, img_h)
    if chars is None:
        return None
    return [_to_raw(ln) for ln in _group(chars) if ln]


# ---------------------------------------------------------------- sidecar (pages/<n>.json) serialisation


def dump_lines(lines: list[RawLine]) -> list[list[list]]:
    """Lines as plain JSON: per line a list of [c, x0, y0, x1, y1] (axis-aligned char boxes, pixels)."""
    out = []
    for ln in lines:
        out.append([[ch.c, *(round(float(v), 2) for v in (ch.box[:, 0].min(), ch.box[:, 1].min(),
                                                          ch.box[:, 0].max(), ch.box[:, 1].max()))]
                    for ch in ln.chars])
    return out


def load_lines(data: list[list[list]]) -> list[RawLine]:
    lines = []
    for row in data:
        chars = [RawChar(c, 1.0, _box(x0, y0, x1, y1)) for c, x0, y0, x1, y1 in row]
        if not chars:
            continue
        x0 = min(float(c.box[:, 0].min()) for c in chars)
        x1 = max(float(c.box[:, 0].max()) for c in chars)
        y0 = min(float(c.box[:, 1].min()) for c in chars)
        y1 = max(float(c.box[:, 1].max()) for c in chars)
        lines.append(RawLine(1.0, _box(x0, y0, x1, y1), chars))
    return lines
