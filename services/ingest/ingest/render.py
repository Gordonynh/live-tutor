"""Uploaded bytes -> page images. PDFs are rasterised with pypdfium2; photos are EXIF-rotated."""

from __future__ import annotations

from io import BytesIO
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
