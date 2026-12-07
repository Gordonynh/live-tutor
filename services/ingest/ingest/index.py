"""Build the anchor index (MVP-ARCH §4.5) and the text digest the model sees."""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass

import numpy as np
from PIL import Image

from contracts import AnchorBlock, AnchorChar, AnchorIndex, AnchorLine, Material, Page

from .layout import Block, layout_page
from .ocr import RawLine, ocr_page
from .render import Kind, load_pages

KIND_ZH = {"photo": "照片", "pdf": "PDF", "text": "文字"}


@dataclass
class Built:
    index: AnchorIndex
    kind: Kind
    images: list[Image.Image]


def page_img(n: int) -> str:
    return f"pages/{n}.png"


def material_id_for(sha256: str) -> str:
    return "m" + sha256[:12]


def _quad(box: np.ndarray, w: int, h: int) -> list[float]:
    out: list[float] = []
    for x, y in np.asarray(box, dtype=float).reshape(4, 2):
        out += [round(min(max(x / w, 0.0), 1.0), 5), round(min(max(y / h, 0.0), 1.0), 5)]
    return out


def _rect_quad(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [x0, y0, x1, y0, x1, y1, x0, y1]


def _bounds(quads: list[list[float]]) -> list[float]:
    xs = [v for q in quads for v in q[0::2]]
    ys = [v for q in quads for v in q[1::2]]
    return _rect_quad(min(xs), min(ys), max(xs), max(ys))


def _line(ln: RawLine, lid: str, w: int, h: int) -> AnchorLine:
    chars = [AnchorChar(c=ch.c, q=_quad(ch.box, w, h), conf=round(ch.conf, 4)) for ch in ln.chars]
    return AnchorLine(id=lid, text=ln.text, conf=round(ln.conf, 4), quad=_quad(ln.box, w, h), chars=chars)


def _blocks(page: int, size: tuple[int, int], laid: list[Block], counter: dict[str, int]) -> list[AnchorBlock]:
    w, h = size
    out: list[AnchorBlock] = []
    for b in laid:
        prefix = "q" if b.kind == "question" else "t"
        counter[prefix] += 1
        bid = f"{prefix}{counter[prefix]}"
        lines = [_line(ln, f"{bid}.L{j}", w, h) for j, ln in enumerate(b.lines, 1)]
        figs = [
            AnchorBlock(id=f"{bid}.fig{m}", page=page, kind="figure", lines=[],
                        quad=_quad(np.array(_rect_quad(*f.rect)), w, h))
            for m, f in enumerate(b.figures, 1)
        ]
        quad = _bounds([ln.quad for ln in lines] + [f.quad for f in figs])
        out += [AnchorBlock(id=bid, page=page, kind=b.kind, quad=quad, lines=lines), *figs]
    return out


def build(data: bytes, material_id: str | None = None) -> Built:
    """Uploaded file bytes -> index + page images. Raises render.RenderError on bad input."""
    sha = hashlib.sha256(data).hexdigest()
    kind, images = load_pages(data)
    counter = {"q": 0, "t": 0}
    pages, blocks = [], []
    for n, img in enumerate(images):
        pages.append(Page(n=n, w=img.width, h=img.height, img=page_img(n)))
        blocks += _blocks(n, img.size, layout_page(img, ocr_page(img)), counter)
    index = AnchorIndex(material=material_id or material_id_for(sha), sha256=sha, pages=pages, blocks=blocks)
    return Built(index, kind, images)


def material(index: AnchorIndex, kind: str) -> Material:
    text = "\n".join(ln.text for b in index.blocks for ln in b.lines)
    return Material(id=index.material, kind=kind, pages=index.pages, text=text)


def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def summary(index: AnchorIndex, kind: str, alias: str = "D1") -> str:
    """The text-only digest for the model: one `[alias.line id] text   conf` row per line."""
    rows: list[tuple[str, str]] = []
    for b in index.blocks:
        if b.kind == "figure":
            rows.append((f"[{alias}.{b.id}] 题图", ""))
        rows += [(f"[{alias}.{ln.id}] {ln.text}", f"{ln.conf:.2f}") for ln in b.lines]
    col = max((_width(r) for r, c in rows if c), default=0) + 3
    out = [f"材料 {alias}（{KIND_ZH.get(kind, kind)}，{len(index.pages)} 页）"]
    out += [r + " " * (col - _width(r)) + c if c else r for r, c in rows]
    return "\n".join(out)
