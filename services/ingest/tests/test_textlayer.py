"""PDF text layer (V09-ARCH §3.3 step 1; acceptance item 5): scripts restored from char boxes, symbols kept.

This module also holds ``Doc``, a tiny writer of synthetic exam PDFs *with a text layer*, used by the other paper
tests (they load this file by path). It writes the PDF by hand: one Type0 font (the non-embedded Adobe standard
font STSong-Light with the UniGB-UTF16-H CMap, which PDFium maps back to Unicode), explicit glyph positions, scripts
as smaller runs with a text rise, figures as stroked paths. No browser, no font file, no new dependency.

Text markup accepted by ``Doc.line``: ``x^2``, ``a_n``, ``x^{10}``, ``a_{n+1}``; spaces are kept on the page and
dropped from the expected text (the text layer and OCR both drop them).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import pytest

from ingest.textlayer import dump_lines, extract, load_lines

# ---------------------------------------------------------------- synthetic PDF writer (shared with other tests)

SUP, SUB = 0.62, 0.62  # script size as a share of the font size
RISE_SUP, RISE_SUB = 0.38, -0.18


def _adv(c: str) -> float:
    """Advance in ems: the font's widths give ASCII half an em, everything else a full em."""
    return 0.5 if ord(c) < 0x7F else 1.0


def runs(markup: str) -> list[tuple[str, int]]:
    """'x^{10}+a_n' -> [('x', 0), ('10', 1), ('+a', 0), ('n', -1)]."""
    out: list[tuple[str, int]] = []
    i = 0
    buf = ""
    while i < len(markup):
        c = markup[i]
        if c in "^_" and i + 1 < len(markup):
            if buf:
                out.append((buf, 0))
                buf = ""
            s = 1 if c == "^" else -1
            if markup[i + 1] == "{":
                j = markup.index("}", i)
                out.append((markup[i + 2:j], s))
                i = j + 1
            else:
                out.append((markup[i + 1], s))
                i += 2
            continue
        buf += c
        i += 1
    if buf:
        out.append((buf, 0))
    return out


def plain(markup: str) -> str:
    """The text a reader should give back for a markup line: spaces dropped, scripts as written."""
    return "".join(markup.split())


def width(markup: str, size: float) -> float:
    return sum(sum(_adv(c) for c in t) * size * (1 if s == 0 else SUP) for t, s in runs(markup))


@dataclass
class Item:
    page: int
    kind: str  # line | fig
    text: str = ""
    rect: tuple[float, float, float, float] = (0, 0, 0, 0)  # points, y down
    col: int | None = 0


@dataclass
class Doc:
    """Pages of A4 (595 × 842 pt) with ``cols`` columns. ``items`` records every line and figure in the intended
    reading order, with its page and box (points, y from the top)."""

    cols: int = 1
    size: tuple[float, float] = (595.0, 842.0)
    margin: float = 50.0
    gutter: float = 28.0
    fs: float = 11.0
    lead: float = 1.75
    items: list[Item] = field(default_factory=list)
    _pages: list[list[str]] = field(default_factory=list)
    _col: int = 0
    _y: list[float] = field(default_factory=list)

    def __post_init__(self):
        self.new_page()

    @property
    def n(self) -> int:
        return len(self._pages) - 1

    @property
    def col_w(self) -> float:
        return (self.size[0] - 2 * self.margin - (self.cols - 1) * self.gutter) / self.cols

    def col_x(self, k: int) -> float:
        return self.margin + k * (self.col_w + self.gutter)

    def new_page(self) -> None:
        self._pages.append([])
        self._col = 0
        self._y = [self.margin] * self.cols

    def next_col(self) -> None:
        if self._col + 1 < self.cols:
            self._col += 1
        else:
            self.new_page()

    def _text(self, x: float, base: float, markup: str, size: float) -> float:
        for t, s in runs(markup):
            fs = size if s == 0 else size * SUP
            rise = 0 if s == 0 else size * (RISE_SUP if s > 0 else RISE_SUB)
            hexs = t.encode("utf-16-be").hex().upper()
            self._pages[-1].append(f"BT /F1 {fs:.2f} Tf {rise:.2f} Ts 1 0 0 1 {x:.2f} {self.size[1] - base:.2f} Tm "
                                   f"<{hexs}> Tj ET")
            x += sum(_adv(c) for c in t) * fs
        return x

    def line(self, markup: str, size: float | None = None, indent: float = 0.0, x: float | None = None) -> None:
        """One line in the current column (``x``: absolute, for a second run on the same row)."""
        size = size or self.fs
        y = self._y[self._col] + size
        x0 = (self.col_x(self._col) + indent) if x is None else x
        x1 = self._text(x0, y, markup, size)
        self.items.append(Item(self.n, "line", plain(markup), (x0, y - size, x1, y + 0.2 * size), self._col))
        self._y[self._col] += size * self.lead

    def full(self, markup: str, size: float | None = None, center: bool = False) -> None:
        """A full-width line below everything on the page so far; all columns continue below it."""
        size = size or self.fs
        top = max(self._y)
        y = top + size
        w = width(markup, size)
        x0 = (self.size[0] - w) / 2 if center else self.margin
        self._text(x0, y, markup, size)
        self.items.append(Item(self.n, "line", plain(markup), (x0, y - size, x0 + w, y + 0.2 * size), None))
        self._y = [top + size * self.lead] * self.cols

    def figure(self, h: float = 110.0, full: bool = False, labels: bool = True) -> None:
        """A triangle with an altitude (and vertex letters), in the column or across the page."""
        top = max(self._y) if full else self._y[self._col]
        x0 = self.margin if full else self.col_x(self._col)
        w = (self.size[0] - 2 * self.margin) if full else self.col_w
        fx0, fx1 = x0 + w * 0.2, x0 + w * 0.2 + min(w * 0.6, 260)
        Y = lambda v: self.size[1] - v  # noqa: E731
        b, t = top + h - 14, top + 6
        apex = fx0 + (fx1 - fx0) * 0.65
        self._pages[-1].append(f"1.2 w {fx0:.1f} {Y(b):.1f} m {fx1:.1f} {Y(b):.1f} l {apex:.1f} {Y(t):.1f} l h S "
                               f"{apex:.1f} {Y(t):.1f} m {apex:.1f} {Y(b):.1f} l S")
        if labels:
            for lab, lx, ly in (("A", fx0 - 10, b + 4), ("B", fx1 + 3, b + 4), ("C", apex - 3, t - 1)):
                self._text(lx, ly, lab, 9)
        self.items.append(Item(self.n, "fig", rect=(fx0, t, fx1, b), col=None if full else self._col))
        if full:
            self._y = [top + h + 6] * self.cols
        else:
            self._y[self._col] += h + 6

    def space(self, dy: float) -> None:
        self._y[self._col] += dy

    def pdf(self) -> bytes:
        objs: list[bytes] = []

        def add(b: bytes | None) -> int:
            objs.append(b or b"")
            return len(objs)

        cat, pages_id, font, cid, desc = add(None), add(None), add(None), add(None), add(None)
        objs[font - 1] = (b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H "
                          b"/DescendantFonts [%d 0 R] >>" % cid)
        objs[cid - 1] = (b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << "
                         b"/Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /FontDescriptor %d 0 R /DW 1000 "
                         b"/W [1 95 500] >>" % desc)
        objs[desc - 1] = (b"<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 /FontBBox [-25 -254 1000 880] "
                          b"/ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 >>")
        kids = []
        for ops in self._pages:
            data = "\n".join(ops).encode()
            cs = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
            kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 %d 0 R "
                            b">> >> /Contents %d 0 R >>" % (pages_id, self.size[0], self.size[1], font, cs)))
        objs[cat - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
        objs[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
            b" ".join(b"%d 0 R" % k for k in kids), len(kids))
        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        x = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offs)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
        return bytes(out)

    def lines_of(self, page: int) -> list[str]:
        return [it.text for it in self.items if it.page == page and it.kind == "line"]


def scan(pdf: bytes, angle: float = 0.0, dpi: int = 200) -> list[bytes]:
    """The pages of a PDF as PNG photos (no text layer), optionally rotated by ``angle`` degrees."""
    from io import BytesIO

    doc = pdfium.PdfDocument(pdf)
    out = []
    for page in doc:
        img = page.render(scale=dpi / 72).to_pil().convert("RGB")
        if angle:
            img = img.rotate(angle, expand=False, fillcolor="white", resample=3)
        buf = BytesIO()
        img.save(buf, format="PNG")
        out.append(buf.getvalue())
    return out


@dataclass
class Run:
    """A paper put through the ingest steps directly (no HTTP)."""

    pid: str
    papers: object  # PaperStore
    materials: object  # Store
    layouts: dict
    plan: object  # SplitPlan


def run_paper(data_dir, files: list[bytes], pid: str = "pp0123456789ab", redact: bool = True) -> Run:
    """Raster every file (in order, pages numbered across files), lay out every page, split."""
    from ingest import paper
    from ingest.store import PaperStore, Store

    ps, st = PaperStore(data_dir / "papers"), Store(data_dir / "materials")
    src = ps.dir(pid, create=True) / "in"
    src.mkdir(exist_ok=True)
    start, pages = 0, []
    for k, data in enumerate(files):
        (src / str(k)).write_bytes(data)
        res = paper.raster(ps, pid, str(k), start, 200, redact)
        pages += [p.n for p in res.pages if p.reason is None]
        start += len(res.pages)
    layouts = {n: paper.layout(ps, pid, n, redact) for n in pages}
    return Run(pid, ps, st, layouts, paper.split(ps, pid, pages, 1))


# ---------------------------------------------------------------- tests


def _read(pdf: bytes, page: int = 0, scale: float = 200 / 72):
    doc = pdfium.PdfDocument(pdf)
    pg = doc[page]
    w, h = pg.get_size()
    return extract(pg, round(w * scale), round(h * scale)), (round(w * scale), round(h * scale))


@pytest.fixture(scope="module")
def scripted() -> Doc:
    d = Doc()
    d.line("1. 已知集合A={x|x^2-3x+2<0}，B={x|x>1}，则A∩B=（ ）")
    d.line("A. (1,2)   B. (0,2)   C. (1,+∞)   D. ∅")
    d.line("2. 已知数列{a_n}中，a_1=2，a_{n+1}=a_n+3，求a_{10}。")
    d.line("3. 函数f(x)=x³-3x+1，g(x)=2^{x+1}+x^{10}，（1）求f′(x)。")
    d.line("4. 设全集U＝R，集合M＝{x｜x≤3}，则∁_UM＝（　）")
    return d


def test_scripts_symbols_and_brackets_come_back(scripted):
    lines, _ = _read(scripted.pdf())
    got = [ln.text for ln in lines]
    assert got == scripted.lines_of(0)
    assert "x^2-3x+2" in got[0] and "∅" in got[1] and "a_{n+1}=a_n+3" in got[2] and "a_{10}" in got[2]
    assert "x³" in got[3] and "2^{x+1}" in got[3] and "x^{10}" in got[3] and "（1）" in got[3]
    assert "（）" in got[4] and "∁_UM" in got[4]


def test_text_is_the_concatenation_of_chars_and_markers_have_no_width(scripted):
    lines, (w, h) = _read(scripted.pdf())
    for ln, it in zip(lines, scripted.items):
        assert "".join(ch.c for ch in ln.chars) == ln.text
        markers = sum(1 + 2 * (len(t) > 1) for t, s in runs(it.text) if s)
        zero = [ch.c for ch in ln.chars if ch.box[:, 0].max() - ch.box[:, 0].min() == 0]
        assert len(zero) == markers and set(zero) <= set("^_{}")
        for ch in ln.chars:
            assert 0 <= ch.box[:, 0].min() <= w and 0 <= ch.box[:, 1].min() <= h
    sup = lines[0]
    k = sup.text.index("^")
    assert sup.chars[k].box[0, 0] == pytest.approx(sup.chars[k + 1].box[0, 0])  # at the next glyph's left edge
    assert sup.chars[k + 1].box[:, 1].max() < sup.chars[k - 1].box[:, 1].max()  # the 2 sits higher than the x


def test_char_boxes_cover_the_glyphs_in_page_pixels(scripted):
    lines, (w, h) = _read(scripted.pdf())
    first = scripted.items[0].rect
    s = w / scripted.size[0]
    box = lines[0].box
    assert box[0, 0] == pytest.approx(first[0] * s, abs=3)
    assert box[0, 1] == pytest.approx((first[1]) * s, abs=0.5 * scripted.fs * s)


def test_sidecar_roundtrip(scripted):
    lines, _ = _read(scripted.pdf())
    again = load_lines(dump_lines(lines))
    assert [ln.text for ln in again] == [ln.text for ln in lines]
    assert [len(ln.chars) for ln in again] == [len(ln.chars) for ln in lines]


def test_no_text_layer_means_ocr():
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (400, 300), "white").save(buf, format="PDF")
    lines, _ = _read(buf.getvalue())
    assert lines is None  # a scan: no characters at all
    short = Doc()
    short.line("第1页")
    assert _read(short.pdf())[0] is None  # fewer than 30 characters: not trusted


def test_two_columns_come_out_as_separate_lines():
    d = Doc(cols=2)
    for k in range(6):
        d.line(f"{k + 1}. 左栏第{k + 1}行文字内容x^2")
    d.next_col()
    for k in range(6):
        d.line(f"右栏第{k + 1}行，a_n的值")
    lines, _ = _read(d.pdf())
    assert sorted(ln.text for ln in lines) == sorted(d.lines_of(0))
    assert all(re.search("左栏|右栏", ln.text) and not ("左栏" in ln.text and "右栏" in ln.text) for ln in lines)
