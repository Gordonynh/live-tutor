"""Uploaded bytes -> page images. PDFs are rasterised with pypdfium2; photos are EXIF-rotated.

``raster_paper`` is the library-import variant (V09-ARCH §3.1): up to 200 pages, one page at a time (a page that
fails does not stop the others) and, for PDFs, the page's text layer read at the same time.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError

PDF_DPI = 200
MAX_SIDE = 2400  # px; larger pages are scaled down (keeps OCR time and PNG size bounded)
MAX_PAGES = 20

Kind = Literal["photo", "pdf"]


class RenderError(ValueError):
    """The upload is not a readable image / PDF, or has too many pages."""


def _fit(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    side = max(img.size)
    if side > MAX_SIDE:
        s = MAX_SIDE / side
        img = img.resize((round(img.width * s), round(img.height * s)), Image.Resampling.LANCZOS)
    return img


def _pdf_pages(data: bytes) -> list[Image.Image]:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise RenderError(f"unreadable PDF: {e}") from e
    try:
        if len(pdf) == 0:
            raise RenderError("PDF has no pages")
        if len(pdf) > MAX_PAGES:
            raise RenderError(f"PDF has {len(pdf)} pages, the limit is {MAX_PAGES}")
        pages = []
        for page in pdf:
            w, h = page.get_size()  # points
            scale = min(PDF_DPI / 72, MAX_SIDE / max(w, h))
            pages.append(_fit(page.render(scale=scale).to_pil()))
        return pages
    finally:
        pdf.close()


def load_pages(data: bytes) -> tuple[Kind, list[Image.Image]]:
    """Return ("pdf" | "photo", RGB page images)."""
    if b"%PDF-" in data[:1024]:
        return "pdf", _pdf_pages(data)
    try:
        img = Image.open(BytesIO(data))
        img = ImageOps.exif_transpose(img) or img
        return "photo", [_fit(img)]
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise RenderError(f"unreadable image: {e}") from e


@dataclass
class RasterOut:
    file_page: int
    image: Image.Image | None
    text_lines: list | None  # textlayer RawLines in image pixels, None = no usable text layer
    reason: str | None = None


def _render(page) -> Image.Image:
    w, h = page.get_size()  # points
    scale = min(PDF_DPI / 72, MAX_SIDE / max(w, h))
    return _fit(page.render(scale=scale).to_pil())


def page_count(path: Path) -> tuple[Kind, int]:
    """("pdf" | "photo", pages); RenderError when the file is neither."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" in head:
        import pypdfium2 as pdfium

        try:
            pdf = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as e:
            raise RenderError("unreadable PDF") from e
        try:
            return "pdf", len(pdf)
        finally:
            pdf.close()
    try:
        with Image.open(path) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as e:
        raise RenderError("unreadable image") from e
    return "photo", 1


def raster_paper(path: Path, max_pages: int) -> Iterator[RasterOut]:
    """Page images of one source file of a paper. RenderError when the file cannot be opened at all or has more
    than ``max_pages`` pages; a single bad page is yielded with ``reason`` set."""
    from . import textlayer

    kind, n = page_count(path)
    if n == 0:
        raise RenderError("no pages")
    if n > max_pages:
        raise RenderError(f"too many pages: {n} > {max_pages}")
    if kind == "photo":
        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img) or img
                yield RasterOut(0, _fit(img), None)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
            yield RasterOut(0, None, None, "render_failed")
        return
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        for i in range(n):
            try:
                page = pdf[i]
                img = _render(page)
            except Exception:  # noqa: BLE001 — one bad page must not stop the file
                yield RasterOut(i, None, None, "render_failed")
                continue
            try:
                lines = textlayer.extract(page, img.width, img.height)
            except Exception:  # noqa: BLE001 — an unreadable text layer just means OCR
                lines = None
            yield RasterOut(i, img, lines)
    finally:
        pdf.close()
