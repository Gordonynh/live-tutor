"""Whole-paper import, the ingest side (V09-ARCH §3.1, §9.4): rasterise a source file, lay out one page, split a
paper, crop a question. The tutor drives these one call at a time; everything lives under data/papers/<pid>/.

Logs carry ids, page numbers, counts, timings and reason codes only: never text, answers, names or file names.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import uuid
from pathlib import Path
from io import BytesIO

import numpy as np
from PIL import Image

from contracts import LayoutFigure, LayoutLine, PageLayout, RasterPage, RasterResult, SplitPlan, SplitQuestion
from contracts.anchor import AnchorChar
from contracts.library import CropResult, ProbeQuestion, ProbeResult

from . import classify, redact, render, textlayer
from .columns import Box, deskew_box, estimate_skew, reading_order, reskew_box
from .crop import crop_question
from .layout import find_figures, split_figure_labels
from .ocr import RawLine, ocr_page
from .split import split as split_paper
from .store import PaperStore, Store, write_atomic

log = logging.getLogger("ingest.paper")
WEBP_QUALITY = 90

_locks: dict[tuple, threading.Lock] = {}
_locks_guard = threading.Lock()


def lock_for(*key) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


class PaperError(Exception):
    """An HTTP-facing failure: ``status`` and a reason code (no user text)."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


def _save_webp(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, format="WEBP", quality=WEBP_QUALITY, method=4)
    return buf.getvalue()


# ---------------------------------------------------------------- rasterise


def raster(ps: PaperStore, pid: str, k: str, start: int, max_pages: int, redact_names: bool = True) -> RasterResult:
    """Page images of ``in/<k>``. The first page of a paper is redacted *before* its image is first written (the
    text layer's lines, else one OCR pass): an unredacted page never reaches the disk, even if the layout step
    never runs (import cancelled, process killed). When that OCR fails the page is not written (``ocr_failed``)."""
    try:
        path = ps.source(pid, k)
    except KeyError:
        raise PaperError(404, "file_not_found") from None
    t0 = time.perf_counter()
    ps.sub(pid, "pages")
    out: list[RasterPage] = []
    try:
        for r in render.raster_paper(path, max_pages):
            n = start + r.file_page
            if r.image is None:
                out.append(RasterPage(n=n, file_page=r.file_page, w=0, h=0, text_layer=False, reason=r.reason))
                continue
            meta_p, img_p = ps.page_meta(pid, n), ps.page_image(pid, n)
            if meta_p.is_file() and img_p.is_file() and ps.layout(pid, n).is_file():
                # already laid out (and possibly redacted): keep it, a re-render would bring the header back
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                if meta.get("file") == k and meta.get("file_page") == r.file_page:
                    out.append(RasterPage(n=n, file_page=r.file_page, w=meta["w"], h=meta["h"],
                                          text_layer=meta["text_layer"]))
                    continue
            text_lines, redacted = r.text_lines, 0
            if redact_names and n == 0:
                try:
                    raw = text_lines if text_lines is not None else ocr_page(r.image)
                except Exception:  # noqa: BLE001 — cannot find the names: do not write the page at all
                    out.append(RasterPage(n=n, file_page=r.file_page, w=0, h=0, text_layer=False,
                                          reason="ocr_failed"))
                    continue
                kept, redacted = redact_page(r.image, raw, "pdf_text" if text_lines is not None else "ocr")
                if text_lines is not None:
                    text_lines = kept
            meta = {"file": k, "file_page": r.file_page, "w": r.image.width, "h": r.image.height,
                    "text_layer": text_lines is not None, "redacted": redacted,
                    "lines": textlayer.dump_lines(text_lines) if text_lines is not None else None}
            with lock_for(pid, n):
                write_atomic(img_p, _save_webp(r.image))
                write_atomic(meta_p, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
                ps.layout(pid, n).unlink(missing_ok=True)
            out.append(RasterPage(n=n, file_page=r.file_page, w=r.image.width, h=r.image.height,
                                  text_layer=r.text_lines is not None))
    except render.RenderError as e:
        reason = "too_many_pages" if "too many" in str(e) else "unreadable"
        raise PaperError(413 if reason == "too_many_pages" else 400, reason) from None
    log.info("paper %s file %s: %d pages rasterised in %.0f ms", pid, k, len(out), (time.perf_counter() - t0) * 1e3)
    return RasterResult(pages=out)


# ---------------------------------------------------------------- one page's layout


def _quad(box: np.ndarray, w: int, h: int) -> list[float]:
    out: list[float] = []
    for x, y in np.asarray(box, dtype=float).reshape(4, 2):
        out += [round(min(max(x / w, 0.0), 1.0), 5), round(min(max(y / h, 0.0), 1.0), 5)]
    return out


def _rect_box(b: Box) -> np.ndarray:
    return np.array([[b.x0, b.y0], [b.x1, b.y0], [b.x1, b.y1], [b.x0, b.y1]], dtype=float)


def redact_page(img: Image.Image, raw: list[RawLine], source: str) -> tuple[list[RawLine], int]:
    """Paint the header name lines of a paper's first page white (in place) and drop them from ``raw``: the lines
    kept and how many were dropped (§3.3 step 4)."""
    if not raw:
        return raw, 0
    w, h = img.size
    skew = estimate_skew([ln.box for ln in raw]) if source == "ocr" else 0.0
    boxes = [deskew_box(ln.box, skew, w, h) for ln in raw]
    first = reading_order(boxes, [], w, h)
    hits = redact.name_lines([ln.text for ln in raw], boxes, first.order)
    if not hits:
        return raw, 0
    redact.paint(img, [raw[i].box for i in hits], redact.PAD * first.lh)
    return [ln for i, ln in enumerate(raw) if i not in hits], len(hits)


def analyse(img: Image.Image, raw: list[RawLine], n: int, source: str, redact_names: bool
            ) -> tuple[PageLayout, list[RawLine], int]:
    """Lay out one page image whose lines are already read. Returns the layout, the lines kept (name lines removed)
    and how many were redacted; ``img`` is painted white in place where names were."""
    w, h = img.size
    redacted = 0
    if redact_names and n == 0 and raw:
        raw, redacted = redact_page(img, raw, source)
    skew = estimate_skew([ln.box for ln in raw]) if source == "ocr" else 0.0
    boxes = [deskew_box(ln.box, skew, w, h) for ln in raw]

    figs_px = find_figures(img, raw)
    lh0 = float(np.median([b.h for b in boxes])) if boxes else h / 30
    # option rows 「B.2」 and numbers 「3.」 right under a figure look like vertex labels; they stay text
    protected = [ln for ln in raw if classify.protected_from_figure(ln.text)]
    lines, figs_px = split_figure_labels([ln for ln in raw if not classify.protected_from_figure(ln.text)], figs_px,
                                         lh0)
    keep = {id(ln) for ln in lines} | {id(ln) for ln in protected}
    boxes = [b for ln, b in zip(raw, boxes) if id(ln) in keep]
    lines = [ln for ln in raw if id(ln) in keep]
    fig_boxes = [deskew_box(_rect_box(Box(*r)), skew, w, h) for r in figs_px]
    starts = [classify.section_heading(ln.text) is not None for ln in lines]
    order = reading_order(boxes, fig_boxes, w, h, starts)

    lh = order.lh
    hs = sorted(b.h for b in boxes)
    med_h = hs[len(hs) // 2] if hs else lh
    col_left: dict[int | None, float] = {}
    for k in set(order.line_col):
        xs = sorted(b.x0 for b, c in zip(boxes, order.line_col) if c == k)
        # the left edge is where many lines start: the smallest x0 shared (within half a line height) by a fifth
        # of the column, so a centred page number or an outdented stray line does not move it
        need = max(1, len(xs) // 5)
        col_left[k] = next((x for x in xs if sum(1 for y in xs if abs(y - x) <= 0.5 * lh) >= need),
                           xs[0] if xs else 0.0)
    if None in col_left:
        col_left[None] = min(b.x0 for b in boxes)

    out_lines: list[LayoutLine] = []
    for k, i in enumerate(order.order, 1):
        ln, b, col = lines[i], boxes[i], order.line_col[i]
        left = col_left.get(col, 0.0) if col is not None else min(col_left.values())
        kind = classify.classify(ln.text, at_left=b.x0 - left <= 1.5 * lh, page=n, tall=b.h >= 1.2 * med_h,
                                 top=b.y0 / h, bottom=b.y1 / h)
        chars = [AnchorChar(c=ch.c, q=_quad(ch.box, w, h), conf=round(ch.conf, 4)) for ch in ln.chars]
        out_lines.append(LayoutLine(id=f"p{n}.L{k}", text=ln.text, quad=_quad(ln.box, w, h), chars=chars,
                                    conf=round(ln.conf, 4), column=col, kind=kind))
    fig_order = sorted(range(len(figs_px)), key=lambda i: (order.fig_col[i] if order.fig_col[i] is not None else -1,
                                                           fig_boxes[i].y0))
    figures = []
    for m, i in enumerate(fig_order, 1):
        x0, y0, x1, y1 = figs_px[i]
        figures.append(LayoutFigure(id=f"p{n}.fig{m}", rect=(round(max(x0 / w, 0), 5), round(max(y0 / h, 0), 5),
                                                             round(min(x1 / w, 1), 5), round(min(y1 / h, 1), 5)),
                                    column=order.fig_col[i]))
    columns = []
    for c in order.columns:
        r = reskew_box(c, skew, w, h)
        columns.append((round(max(r.x0 / w, 0), 5), round(max(r.y0 / h, 0), 5), round(min(r.x1 / w, 1), 5),
                        round(min(r.y1 / h, 1), 5)))
    conf = float(np.mean([ch.conf for ln in lines for ch in ln.chars])) if lines else 1.0
    layout = PageLayout(page=n, w=w, h=h, source=source, skew=skew, columns=columns, lines=out_lines,
                        figures=figures, redacted=redacted, confidence=round(conf, 4))
    return layout, raw, redacted


def layout(ps: PaperStore, pid: str, n: int, redact_names: bool = True) -> PageLayout:
    try:
        meta_p, img_p = ps.page_meta(pid, n), ps.page_image(pid, n)
    except KeyError:
        raise PaperError(404, "paper_not_found") from None
    if not meta_p.is_file() or not img_p.is_file():
        raise PaperError(404, "page_not_found")
    with lock_for(pid, n):
        t0 = time.perf_counter()
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        with Image.open(img_p) as im:
            img = im.convert("RGB")
        if meta.get("lines") is not None:
            raw, source = textlayer.load_lines(meta["lines"]), "pdf_text"
        else:
            try:
                raw, source = ocr_page(img), "ocr"
            except Exception:  # noqa: BLE001
                raise PaperError(500, "ocr_failed") from None
        lay, kept, redacted = analyse(img, raw, n, source, redact_names)
        if redact_names and meta.get("redacted"):  # painted out when the page was rasterised
            lay = lay.model_copy(update={"redacted": lay.redacted + int(meta["redacted"])})
        if redacted:
            write_atomic(img_p, _save_webp(img))
            if meta.get("lines") is not None:  # the sidecar must not keep the name either
                meta["lines"] = textlayer.dump_lines(kept)
                write_atomic(meta_p, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
        ps.sub(pid, "layout")
        write_atomic(ps.layout(pid, n), lay.model_dump_json().encode("utf-8"))
        log.info("paper %s page %d: %s, %d lines, %d figures, %d redacted, %.0f ms", pid, n, source, len(lay.lines),
                 len(lay.figures), redacted, (time.perf_counter() - t0) * 1e3)
        return lay


# ---------------------------------------------------------------- split, crop


def load_layout(ps: PaperStore, pid: str, n: int) -> PageLayout:
    p = ps.layout(pid, n)
    if not p.is_file():
        raise PaperError(409, "layout_missing")
    return PageLayout.model_validate_json(p.read_text(encoding="utf-8"))


def split(ps: PaperStore, pid: str, pages: list[int], rev: int) -> SplitPlan:
    try:
        ps.dir(pid)
    except KeyError:
        raise PaperError(404, "paper_not_found") from None
    t0 = time.perf_counter()
    layouts = [load_layout(ps, pid, n) for n in pages]
    plan = split_paper(layouts, pid, rev)
    write_atomic(ps.split(pid), plan.model_dump_json().encode("utf-8"))
    log.info("paper %s split: %d pages, %d questions, %.0f ms", pid, len(pages), len(plan.questions),
             (time.perf_counter() - t0) * 1e3)
    return plan


def crop(ps: PaperStore, st: Store, pid: str, q: SplitQuestion) -> CropResult:
    try:
        ps.dir(pid)
    except KeyError:
        raise PaperError(404, "paper_not_found") from None
    if not q.regions:
        raise PaperError(422, "no_regions")
    pages = sorted({r.page for r in q.regions})
    layouts = {n: load_layout(ps, pid, n) for n in pages}
    images = {}
    for n in pages:
        p = ps.page_image(pid, n)
        if not p.is_file():
            raise PaperError(409, "page_missing")
        with Image.open(p) as im:
            images[n] = im.convert("RGB")
    from .crop import CropError

    try:
        cropped = crop_question(q, layouts, images)
    except CropError:
        raise PaperError(422, "crop_failed") from None
    mid = cropped.index.material
    with lock_for("material", mid):
        if not (st.has(mid) and st.load(mid)[0].sha256 == cropped.index.sha256):
            st.save_png(cropped.index, cropped.png, {"kind": "photo", "paper": pid, "question": q.key})
    log.info("paper %s question %s cropped: %s", pid, q.key, mid)
    return CropResult(material_id=mid, text=cropped.text, fig_hash=cropped.fig_hash)


def probe(st: Store, data: bytes, redact_names: bool = True) -> ProbeResult:
    """How one picture splits, without a paper: the page is rasterised, read and split in a temporary directory that
    is removed on return (nothing of the paper stays), and each question found is cropped into the materials store, as
    a chat upload would be. Only the first page is read."""
    if not data:
        raise PaperError(400, "empty_upload")
    with tempfile.TemporaryDirectory(prefix="lt-probe-") as tmp:
        ps = PaperStore(Path(tmp))
        pid = "pp" + uuid.uuid4().hex[:12]
        src = ps.sub(pid, "in")
        write_atomic(src / "0", data)
        res = raster(ps, pid, "0", 0, 1, redact_names)
        pages = [p.n for p in res.pages if p.reason is None]
        if not pages:
            reason = next((p.reason for p in res.pages if p.reason), "unreadable")
            raise PaperError(422, reason)
        for n in pages:
            layout(ps, pid, n, redact_names)
        plan = split(ps, pid, pages, 1)
        out: list[ProbeQuestion] = []
        for q in plan.questions:
            material_id = None
            if q.regions:
                try:
                    material_id = crop(ps, st, pid, q).material_id
                except PaperError:
                    material_id = None
            out.append(ProbeQuestion(label=q.label, text=q.text, material_id=material_id, confidence=q.confidence))
    conf = min((p.confidence for p in plan.pages), default=None)
    log.info("probe: %d page(s), %d question(s)", len(pages), len(out))
    return ProbeResult(questions=out, pages=len(pages), confidence=conf)
