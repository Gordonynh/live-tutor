#!/usr/bin/env python3
"""Synthetic exam papers for the whole-paper import (V09-ARCH §10.5): text-layer PDFs, scanned variants and the
ground truth of how each one splits into questions.

    scripts/py-ingest python fixtures/tools/make_papers.py                 # every spec, cached
    scripts/py-ingest python fixtures/tools/make_papers.py s2-double-cross  # some of them
    scripts/py-ingest python fixtures/tools/make_papers.py --force --songti # rebuild; add a Songti variant (macOS)
    scripts/py-ingest python fixtures/tools/make_papers.py --list           # names and what each covers

Inputs are ``fixtures/papers/specs/*.json`` (format in ``fixtures/papers/README.md``). For each spec the generator

1. turns the spec into paragraphs and figures (Python, below): question numbers, scores, options, sub-questions,
   【答案】【解析】 lines, the 「参考答案」 zone, the header with the student's name line, running header / footer;
2. lays them out in local Chrome (playwright-core from ``node_modules``, ``channel: 'chrome'``) with the OFL font
   LXGW WenKai Screen from ``node_modules/lxgw-wenkai-screen-web``: greedy line breaking by measured widths, columns
   (1–3), bands for spanning headers and figures, questions flowing over columns and pages; then measures every
   line and figure on the page and prints a PDF with a text layer;
3. writes the truth ``<name>.truth.json`` whose ``plan`` is a valid ``contracts.SplitPlan`` (line ids refer to the
   truth's own ``pages[].lines``) so ``split_score.py`` compares like with like;
4. rasterises the PDF with pypdfium2 (200 dpi, long edge ≤ 2400 px), adds paper tint, uneven light, noise and a
   0.3°–1.5° rotation: ``<name>-scan.pdf`` (image only) and the same pages as a photo group
   ``<name>-scan/page-<k>.jpg``, with ``<name>-scan.truth.json`` (coordinates rotated with the page).

Outputs go to ``fixtures/papers/.gen/<name>/`` (``LT_PAPERS_DIR`` overrides); that directory carries its own
``.gitignore`` (``*``), nothing generated is committed. A paper is rebuilt only when its spec, this file, the font
version or a quoted fixture problem changed (``stamp``). Generation holds a file lock, so parallel test runs wait
instead of racing.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import html
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPECS = ROOT / "fixtures" / "papers" / "specs"
PROBLEMS = ROOT / "fixtures" / "problems"
GEN = Path(os.environ.get("LT_PAPERS_DIR") or ROOT / "fixtures" / "papers" / ".gen")
FORMAT = "lt-paper-truth@1"
FAMILY = "LXGW WenKai Screen"
NAMES = ["张小明"]  # the fake student's name every header uses; must never survive an import
SCAN_DPI = 200
SCAN_LONG_EDGE = 2400
MM = 96 / 25.4  # CSS px per mm

SIZES = {"A4": (210.0, 297.0), "A3": (297.0, 420.0), "B5": (176.0, 250.0)}


class Unavailable(RuntimeError):
    """Chrome, playwright-core or the font is missing on this machine: tests that need papers skip."""


# ---------------------------------------------------------------- local tools


def _first(paths) -> Path | None:
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    return None


def font_css() -> Path:
    rel = "lxgw-wenkai-screen-web/lxgwwenkaiscreen/result.css"
    found = _first([ROOT / "apps/web/node_modules" / rel, ROOT / "node_modules/.pnpm/node_modules" / rel,
                    *sorted((ROOT / "node_modules/.pnpm").glob(f"lxgw-wenkai-screen-web@*/node_modules/{rel}"))])
    if not found:
        raise Unavailable("lxgw-wenkai-screen-web is not in node_modules (run pnpm install)")
    return found


def font_version() -> str:
    v = font_css().parents[1] / "VERSION"
    return v.read_text().strip() if v.exists() else "?"


def playwright_core() -> Path:
    found = _first([ROOT / "node_modules/.pnpm/node_modules/playwright-core",
                    *sorted((ROOT / "node_modules/.pnpm").glob("playwright-core@*/node_modules/playwright-core"))])
    if not found:
        raise Unavailable("playwright-core is not in node_modules (run pnpm install)")
    return found


def node() -> str:
    exe = shutil.which("node")
    if not exe:
        raise Unavailable("node is not on PATH")
    return exe


# ---------------------------------------------------------------- inline markup → atoms
#
# Spec text uses the contract notation of restored scripts: x^2, a_n, a_{n+1}, SO_4^{2-}. ``^`` and ``_`` are only
# markup (blanks are written with the full-width ＿). A literal { } elsewhere stays text (数列{a_n}).

CLOSE = set("，。；：、！？）》」』】．｡,.;:!?)]}%’”…·")
OPEN = set("（《「『【“‘([")
FORMULA_EXTRA = set("°′″")


def parse_markup(s: str) -> list[tuple[str, str | None]]:
    out: list[tuple[str, str | None]] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c in "^_" and i + 1 < len(s):
            script = "sup" if c == "^" else "sub"
            if s[i + 1] == "{":
                j = s.index("}", i + 2)
                if any(ch in "^_{" for ch in s[i + 2:j]):
                    raise ValueError(f"nested scripts are not supported: {s!r}")
                out.extend((ch, script) for ch in s[i + 2:j])
                i = j + 1
            else:
                out.append((s[i + 1], script))
                i += 2
            continue
        if c in "^_":
            raise ValueError(f"dangling script marker in {s!r}")
        out.append((c, None))
        i += 1
    return out


def contract_text(chars: list[tuple[str, str | None]]) -> str:
    """The text a text-layer reader should restore: ``x^2``, ``a_{n+1}`` (braces for runs of two or more)."""
    out, i = [], 0
    while i < len(chars):
        c, sc = chars[i]
        if sc is None:
            out.append(c)
            i += 1
            continue
        j = i
        while j < len(chars) and chars[j][1] == sc:
            j += 1
        run = "".join(ch for ch, _ in chars[i:j])
        out.append(("^" if sc == "sup" else "_") + (run if len(run) == 1 else "{" + run + "}"))
        i = j
    return "".join(out)


def chars_html(chars: list[tuple[str, str | None]]) -> str:
    out, i = [], 0
    while i < len(chars):
        c, sc = chars[i]
        j = i
        while j < len(chars) and chars[j][1] == sc:
            j += 1
        run = html.escape("".join(ch for ch, _ in chars[i:j]))
        out.append(run if sc is None else f"<{sc}>{run}</{sc}>")
        i = j
    return "".join(out)


def _formula(c: str, sc: str | None) -> bool:
    """Part of a formula run (kept on one line): scripts, ASCII, Greek, math and other symbols."""
    if sc is not None:
        return True
    if c.isascii():
        return not c.isspace()
    return (unicodedata.category(c) in ("Sm", "So") or "\u0370" <= c <= "\u03ff" or c in FORMULA_EXTRA
            or c in "ⅠⅡⅢⅣ")


@dataclass
class Atom:
    html: str
    text: str
    space: bool = False
    owner: str | None = None  # answer-key atoms: the question key the answer belongs to


def atoms(s: str, owner: str | None = None) -> list[Atom]:
    """Unbreakable pieces of a paragraph: one CJK character, one formula run (ASCII / math symbols with their
    scripts), one blank 「（　　）」 / 「＿＿＿」, or a space (a break opportunity, trimmed at line ends).
    Closing punctuation sticks to what precedes it, opening punctuation to what follows."""
    chars = parse_markup(s)
    groups: list[tuple[list, bool]] = []
    i = 0
    while i < len(chars):
        c, sc = chars[i]
        if c == " " and sc is None:
            groups.append(([chars[i]], True))
            i += 1
            continue
        if c == "（" and sc is None:  # a blank 「（　　）」 is one piece
            m = re.match(r"（[　 ]+）", "".join(ch for ch, _ in chars[i:i + 12]))
            if m:
                groups.append((chars[i:i + len(m.group())], False))
                i += len(m.group())
                continue
        if c == "＿":
            j = i
            while j < len(chars) and chars[j][0] == "＿":
                j += 1
            groups.append((chars[i:j], False))
            i = j
            continue
        if _formula(c, sc):
            j = i
            while j < len(chars) and chars[j][0] != " " and (chars[j][0].isascii() or _formula(*chars[j])):
                j += 1
            groups.append((chars[i:j], False))
            i = j
            continue
        groups.append(([chars[i]], False))
        i += 1
    merged: list[tuple[list, bool]] = []
    glue_next = False
    for g, sp in groups:
        first = g[0][0]
        if merged and not sp and not merged[-1][1] and (glue_next or (len(g) == 1 and first in CLOSE)):
            merged[-1] = (merged[-1][0] + g, False)
        else:
            merged.append((list(g), sp))
        glue_next = not sp and g[-1][0] in OPEN and g[-1][1] is None
    return [Atom(chars_html(g), " " if sp else contract_text(g), sp, owner) for g, sp in merged]


# ---------------------------------------------------------------- figures (SVG, rasterised in the page)

_LBL = 'font-family="Times New Roman, serif" font-style="italic" font-size="{s}"'


def _svg(w: float, h: float, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'fill="none" stroke="#111" stroke-width="1.4" stroke-linejoin="round">{body}</svg>')


def _label(x, y, t, s=15, anchor="middle"):
    return f'<text x="{x:.1f}" y="{y:.1f}" {_LBL.format(s=s)} text-anchor="{anchor}" fill="#111" stroke="none">{t}</text>'


def _poly(pts, dash=False, close=False):
    d = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    tag = "polygon" if close else "polyline"
    return f'<{tag} points="{d}"{" stroke-dasharray=\"5 4\"" if dash else ""}/>'


def fig_svg(kind: str, w: float, h: float, a: dict) -> str:
    L = a.get("labels")
    if kind == "triangle":
        A, B, C = (w * 0.38, h * 0.12), (w * 0.08, h * 0.86), (w * 0.92, h * 0.86)
        D = (A[0], C[1])
        lab = L or ["A", "B", "C", "D"]
        body = _poly([A, B, C], close=True) + _poly([A, D], dash=True)
        body += _label(A[0], A[1] - 4, lab[0]) + _label(B[0] - 8, B[1] + 6, lab[1]) + _label(C[0] + 8, C[1] + 6, lab[2])
        body += _label(D[0], D[1] + 16, lab[3])
        return _svg(w, h, body)
    if kind == "pyramid":  # P-ABCD, PA ⊥ base, oblique view
        A, B, C, D = (w * .22, h * .70), (w * .48, h * .90), (w * .86, h * .80), (w * .60, h * .60)
        P = (A[0], h * .10)
        body = _poly([P, A], dash=False) + _poly([A, B, C]) + _poly([C, D, A], dash=True) + _poly([P, D], dash=True)
        body += _poly([P, B]) + _poly([P, C]) + _poly([B, D], dash=True)
        for pt, t, dx, dy in ((P, "P", 0, -5), (A, "A", -10, 4), (B, "B", 0, 17), (C, "C", 11, 5), (D, "D", 9, -5)):
            body += _label(pt[0] + dx, pt[1] + dy, t)
        return _svg(w, h, body)
    if kind == "prism":  # ABC-A1B1C1
        A, B, C = (w * .18, h * .82), (w * .48, h * .94), (w * .82, h * .80)
        top = [(x, y - h * .62) for x, y in (A, B, C)]
        body = _poly([A, B, C]) + _poly([A, C], dash=True) + _poly(top, close=True)
        body += "".join(_poly([p, q]) for p, q in zip((A, B, C), top))
        body += _poly([top[0], ((B[0] + C[0]) / 2, (B[1] + C[1]) / 2)], dash=True)
        names = ["A", "B", "C"]
        for (x, y), t in zip((A, B, C), names):
            body += _label(x + (-9 if t == "A" else 9), y + 14, t)
        for (x, y), t in zip(top, names):
            body += _label(x + (-12 if t == "A" else 12), y - 4, t + '<tspan baseline-shift="sub" font-size="10">1</tspan>')
        return _svg(w, h, body)
    if kind == "plot":
        fn = a.get("fn", "cubic")
        ox, oy = w * a.get("ox", .45), h * a.get("oy", .55)
        body = (f'<line x1="8" y1="{oy:.1f}" x2="{w - 6:.1f}" y2="{oy:.1f}"/>'
                f'<line x1="{ox:.1f}" y1="{h - 6:.1f}" x2="{ox:.1f}" y2="8"/>'
                + _poly([(w - 14, oy - 4), (w - 6, oy), (w - 14, oy + 4)])
                + _poly([(ox - 4, 16), (ox, 8), (ox + 4, 16)])
                + _label(w - 10, oy + 16, "x") + _label(ox + 10, 18, "y") + _label(ox - 9, oy + 15, "O"))
        sx = (w - 30) / 7.0
        sy = (h - 30) / 7.0
        f = {"cubic": lambda x: (x ** 3 - 3 * x) / 1.2, "sin": lambda x: 1.8 * math.sin(1.3 * x),
             "quad": lambda x: 0.45 * x * x - 2, "exp": lambda x: math.exp(0.6 * x) - 1.5,
             "abs": lambda x: abs(x) - 1.5, "line": lambda x: 0.6 * x + 0.5}[fn]
        pts = []
        for k in range(121):
            x = -3.4 + 6.8 * k / 120
            y = f(x)
            px, py = ox + x * sx, oy - y * sy
            if 6 < py < h - 4 and 4 < px < w - 4:
                pts.append((px, py))
        body += f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" stroke-width="1.8"/>'
        return _svg(w, h, body)
    if kind == "table":
        rows = a.get("rows") or [["x", "1", "2", "3", "4"], ["y", "2.1", "3.9", "6.2", "7.8"]]
        nr, nc = len(rows), len(rows[0])
        cw, rh = (w - 4) / nc, (h - 4) / nr
        body = f'<rect x="2" y="2" width="{w - 4:.1f}" height="{h - 4:.1f}"/>'
        body += "".join(f'<line x1="{2 + c * cw:.1f}" y1="2" x2="{2 + c * cw:.1f}" y2="{h - 2:.1f}"/>' for c in range(1, nc))
        body += "".join(f'<line x1="2" y1="{2 + r * rh:.1f}" x2="{w - 2:.1f}" y2="{2 + r * rh:.1f}"/>' for r in range(1, nr))
        for r, row in enumerate(rows):
            for c, t in enumerate(row):
                body += (f'<text x="{2 + (c + .5) * cw:.1f}" y="{2 + (r + .5) * rh + 5:.1f}" font-family="Times New Roman, serif" '
                         f'font-size="15" text-anchor="middle" fill="#111" stroke="none">{html.escape(t)}</text>')
        return _svg(w, h, body)
    if kind == "incline":
        th = math.radians(a.get("angle", 30))
        x0, y0 = w * .06, h * .90
        x1 = w * .94
        y1 = y0 - (x1 - x0) * math.tan(th)
        body = _poly([(x0, y0), (x1, y0), (x1, y1)], close=True)
        mx, my = x0 + (x1 - x0) * .55, y0 - (x1 - x0) * .55 * math.tan(th)
        s = min(w, h) * .16
        c, sn = math.cos(th), math.sin(th)
        box = [(mx, my), (mx + s * c, my - s * sn), (mx + s * c - s * sn, my - s * sn - s * c), (mx - s * sn, my - s * c)]
        body += _poly(box, close=True)
        body += f'<path d="M {x0 + 34:.1f} {y0:.1f} A 34 34 0 0 0 {x0 + 34 * c:.1f} {y0 - 34 * sn:.1f}"/>'
        body += _label(x0 + 44, y0 - 6, "θ", 14)
        return _svg(w, h, body)
    if kind == "circuit":
        x0, y0, x1, y1 = w * .1, h * .15, w * .9, h * .85
        body = f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}"/>'
        rx = (x0 + x1) / 2
        body += f'<rect x="{rx - 26:.1f}" y="{y0 - 9:.1f}" width="52" height="18" fill="#fff"/>' + _label(rx, y0 - 14, "R")
        body += f'<circle cx="{x1:.1f}" cy="{(y0 + y1) / 2:.1f}" r="14" fill="#fff"/>' + _label(x1, (y0 + y1) / 2 + 5, "A", 14)
        bx = (x0 + x1) / 2
        body += (f'<line x1="{bx - 6:.1f}" y1="{y1 - 14:.1f}" x2="{bx - 6:.1f}" y2="{y1 + 14:.1f}" stroke-width="2.4"/>'
                 f'<line x1="{bx + 6:.1f}" y1="{y1 - 8:.1f}" x2="{bx + 6:.1f}" y2="{y1 + 8:.1f}" stroke-width="4"/>'
                 f'<rect x="{bx - 5:.1f}" y="{y1 - 2:.1f}" width="10" height="4" fill="#fff" stroke="none"/>')
        body += _label(bx, y1 + 30, "E", 14)
        return _svg(w, h, body)
    if kind == "bars":
        vals = a.get("values") or [3, 5, 2, 6]
        n = len(vals)
        bw = (w - 40) / (n * 1.6)
        body = f'<line x1="24" y1="{h - 18:.1f}" x2="{w - 6:.1f}" y2="{h - 18:.1f}"/><line x1="24" y1="{h - 18:.1f}" x2="24" y2="6"/>'
        top = max(vals)
        for k, v in enumerate(vals):
            bh = (h - 30) * v / top
            x = 32 + k * bw * 1.6
            body += f'<rect x="{x:.1f}" y="{h - 18 - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="#bbb"/>'
        return _svg(w, h, body)
    if kind == "pedigree":
        def sq(x, y, fill):
            return f'<rect x="{x - 9:.1f}" y="{y - 9:.1f}" width="18" height="18" fill="{"#111" if fill else "#fff"}"/>'

        def ci(x, y, fill):
            return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9.5" fill="{"#111" if fill else "#fff"}"/>'
        y1, y2 = h * .25, h * .72
        body = f'<line x1="{w * .3:.1f}" y1="{y1:.1f}" x2="{w * .7:.1f}" y2="{y1:.1f}"/>'
        body += f'<line x1="{w * .5:.1f}" y1="{y1:.1f}" x2="{w * .5:.1f}" y2="{(y1 + y2) / 2:.1f}"/>'
        body += f'<line x1="{w * .3:.1f}" y1="{(y1 + y2) / 2:.1f}" x2="{w * .7:.1f}" y2="{(y1 + y2) / 2:.1f}"/>'
        body += "".join(f'<line x1="{w * x:.1f}" y1="{(y1 + y2) / 2:.1f}" x2="{w * x:.1f}" y2="{y2:.1f}"/>' for x in (.3, .7))
        body += sq(w * .3, y1, False) + ci(w * .7, y1, False) + ci(w * .3, y2, True) + sq(w * .7, y2, False)
        body += _label(w * .12, y1 + 5, "Ⅰ", 14) + _label(w * .12, y2 + 5, "Ⅱ", 14)
        return _svg(w, h, body)
    raise ValueError(f"unknown figure kind {kind!r}")


# ---------------------------------------------------------------- spec → paragraphs


@dataclass
class Para:
    role: str  # title subtitle notice name section stem part option answer key_head key
    kind: str  # LineKind of the first line (later lines are "text"; option lines "option")
    owner: str | None = None
    atoms: list[Atom] = field(default_factory=list)
    opts: list[list[Atom]] | None = None
    span: bool = False
    align: str = "left"
    size: float = 14.5
    lead: float = 1.8
    bold: bool = False
    before: float = 0.0
    keep: bool = False
    brk: str | None = None
    hang: float = 0.0

    def model(self) -> dict:
        d = {"span": self.span, "align": self.align, "size": self.size, "lead": self.lead, "bold": self.bold,
             "before": self.before, "keep": self.keep, "brk": self.brk, "hang": self.hang}
        if self.opts is not None:
            d["opts"] = [[[a.html, a.space] for a in o] for o in self.opts]
        else:
            d["atoms"] = [[a.html, a.space] for a in self.atoms]
        return d


@dataclass
class Fig:
    owner: str | None
    kind: str
    w: float
    h: float
    svg: str
    span: bool = False
    before: float = 0.0
    brk: str | None = None

    def model(self) -> dict:
        return {"fig": True, "svg": self.svg, "w": self.w, "h": self.h, "span": self.span, "before": self.before,
                "brk": self.brk}


@dataclass
class QInfo:
    key: str
    label: str
    section: int | None
    qtype: str
    score: float | None
    options: list[tuple[str, str]]
    answer: str | None
    fixture: str | None
    part_labels: list[str]


def fixture_body(fid: str) -> list[str]:
    """Problem lines of ``fixtures/problems/<fid>_*.md`` exactly as the replay model reads them (problem_body)."""
    path = next(PROBLEMS.glob(f"{fid}_*.md"))
    md = path.read_text(encoding="utf-8")
    return [ln for ln in md.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "答案"))]


def fixture_answer(fid: str) -> str:
    path = next(PROBLEMS.glob(f"{fid}_*.md"))
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.lstrip().startswith("答案"):
            return re.sub(r"^\s*答案[:：]\s*", "", ln)
    return ""


_PART = re.compile(r"^\s*[（(]\s*(\d{1,2}|[ⅰⅱⅲⅳ]|i{1,3}|iv)\s*[)）]")


def section_label(title: str) -> str:
    return re.split(r"[：:（(]", title, maxsplit=1)[0].strip()


def infer_qtype(q: dict) -> str:
    if q.get("qtype"):
        return q["qtype"]
    if len(q.get("options") or []) >= 2:
        return "choice"
    if ("＿" in q.get("stem", "") or "（　" in q.get("stem", "")) and not q.get("parts"):
        return "blank"
    return "answer"


def build(spec: dict, family: str = FAMILY) -> tuple[list, list[QInfo], dict]:
    pg = spec.get("page", {})
    size = float(pg.get("font", 14.5))
    lead = float(pg.get("lead", 1.8))
    pitch = size * lead
    blocks: list[Para | Fig] = []
    style = {"qnum": "{n}．", "opt": "{L}．", "score": "（{s}分）", **spec.get("style", {})}
    answers_mode = spec.get("answers", "key")
    qs: list[QInfo] = []
    spacer = 0.0  # writing space left after an answer question, added to the next block's ``before``

    def add(b, before=0.0):
        nonlocal spacer
        b.before = before + spacer
        spacer = 0.0
        blocks.append(b)
        return b

    def para(role, kind, text, owner=None, **kw) -> Para:
        p = Para(role, kind, owner, atoms(text), size=kw.pop("size", size), lead=kw.pop("lead", lead), **kw)
        return p

    if spec.get("title"):
        add(para("title", "title", spec["title"], span=True, align="center", size=size * 1.55, lead=1.45, bold=True))
    if spec.get("title2"):
        add(para("title", "title", spec["title2"], span=True, align="center", size=size * 1.35, lead=1.5, bold=True))
    if spec.get("subtitle"):
        add(para("subtitle", "text", spec["subtitle"], span=True, align="center"))
    if spec.get("student"):
        add(para("name", "text", spec["student"], span=True, align=spec.get("student_align", "center")),
            before=pitch * 0.2)
    for line in spec.get("notice", []):
        add(para("notice", "text", line, span=True, size=size * 0.92))
    first_body = True
    counter = 0
    qi = 0
    for s_ord, sec in enumerate(spec["sections"]):
        if spec.get("numbering") == "restart":
            counter = 0
        if sec.get("title"):
            add(para("section", "section", sec["title"], bold=True, keep=True, span=sec.get("span", False),
                     brk=sec.get("break")), before=pitch * (0.9 if first_body else 0.7))
            first_body = False
        sec_ord = s_ord if sec.get("title") else None
        for q in sec["questions"]:
            counter += 1
            qi += 1
            label = str(q.get("n", counter))
            key = f"q{qi}"
            qtype = sec.get("qtype") or infer_qtype(q)
            score = q.get("score", sec.get("score_each"))
            fixture = q.get("fixture")
            stem_lines: list[str]
            parts: list[str]
            if fixture:
                body = fixture_body(fixture)
                stem_lines = [ln for ln in body if not _PART.match(ln)]
                parts = [ln for ln in body if _PART.match(ln)]
                answer = q.get("answer", fixture_answer(fixture))
            else:
                stem_lines = q["stem"].split("\n")
                parts = [f"({k + 1}){t}" if not _PART.match(t) else t for k, t in enumerate(q.get("parts", []))]
                answer = q.get("answer")
            prefix = style["qnum"].format(n=label)
            if q.get("score") is not None and q.get("show_score", True):
                prefix += style["score"].format(s=_num(q["score"]))
            first = True
            for k, ln in enumerate(stem_lines):
                p = para("stem", "qstart" if first else "text", (prefix if first else "") + ln, key,
                         brk=q.get("break") if first else None)
                add(p, before=(pitch * 0.35 if first else 0.0) + q.get("gap", 0))
                first = False
            fig = q.get("figure")
            if fig and fig.get("at", "stem") == "stem":
                _add_fig(add, fig, key, pitch)
            options = q.get("options") or []
            labels = "ABCDEFGH"
            if options:
                ol = Para("option", "option", key, size=size, lead=lead)
                ol.opts = [atoms(style["opt"].format(L=labels[k]) + t) for k, t in enumerate(options)]
                _glue_label(ol.opts)
                add(ol)
            part_labels = []
            for t in parts:
                m = _PART.match(t)
                part_labels.append(m.group(1))
                add(para("part", "part", t, key))
            if fig and fig.get("at") == "end":
                _add_fig(add, fig, key, pitch)
            if answers_mode in ("inline", "both") and answer:
                for k, t in enumerate(answer.split("\n")):
                    add(para("answer", "answer_inline" if k == 0 else "text", ("【答案】" if k == 0 else "") + t, key))
                for k, t in enumerate((q.get("analysis") or "").split("\n") if q.get("analysis") else []):
                    add(para("answer", "answer_inline" if k == 0 else "text", ("【解析】" if k == 0 else "") + t, key))
            spacer = float(q.get("space", 0))
            qs.append(QInfo(key, label, sec_ord, qtype, score, [(labels[k], _plain(t)) for k, t in enumerate(options)],
                            answer, fixture, part_labels))
    spacer = 0.0
    if answers_mode in ("key", "both"):
        _add_key(spec, add, para, qs, pitch, size)
    pages = {"size": pg.get("size", "A4"), "landscape": pg.get("landscape", False), "columns": pg.get("columns", 1)}
    w_mm, h_mm = SIZES[pages["size"]]
    if pages["landscape"]:
        w_mm, h_mm = h_mm, w_mm
    m = pg.get("margin", [62, 54, 62, 54])
    model = {
        "family": family,
        "page": {"w_mm": w_mm, "h_mm": h_mm, "w": w_mm * MM, "h": h_mm * MM, "m": m, "cols": pages["columns"],
                 "gap": pg.get("gap", 30), "band_gap": pitch * 0.5, "size": size, "lead": lead},
        "running": {"header": spec.get("running", {}).get("header"), "footer": spec.get("running", {}).get("footer"),
                    "size": size * 0.85},
        "blocks": [b.model() for b in blocks],
    }
    model["alltext"] = "".join(_all_text(spec)) + "0123456789第页共（）"
    return blocks, qs, model


def _num(v) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def _plain(t: str) -> str:
    return contract_text(parse_markup(t))


def _glue_label(opts: list[list[Atom]]) -> None:
    """「A．」 / 「A. 」 never ends a line on its own: the label, its spaces and the first piece are one atom."""
    for o in opts:
        while len(o) > 1:
            nxt = o[1]
            o[0:2] = [Atom(o[0].html + nxt.html, o[0].text + nxt.text)]
            if not nxt.space:
                break


def _add_fig(add, fig: dict, key: str | None, pitch: float) -> None:
    w, h = float(fig.get("w", 170)), float(fig.get("h", 120))
    f = Fig(key, fig["kind"], w, h, fig_svg(fig["kind"], w, h, fig), span=fig.get("span", False),
            brk=fig.get("break"))
    add(f, before=pitch * 0.25)


def _add_key(spec, add, para, qs: list[QInfo], pitch: float, size: float) -> None:
    key = spec.get("key", {})
    add(para("key_head", "answer_head", key.get("title", "参考答案"), bold=True, span=key.get("span", False),
             brk="page" if key.get("newpage") else None, align=key.get("align", "left"), keep=True),
        before=pitch * 0.9)
    groups: list[tuple[int | None, list[QInfo]]] = []
    for q in qs:
        if not q.answer:
            continue
        if not groups or groups[-1][0] != q.section:
            groups.append((q.section, []))
        groups[-1][1].append(q)
    titles = {i: s.get("title") for i, s in enumerate(spec["sections"])}
    for sec, items in groups:
        if key.get("by_section") and sec is not None and titles.get(sec):
            add(para("key", "section", section_label(titles[sec]), bold=True), before=pitch * 0.3)
        short = [q for q in items if q.qtype != "answer"]
        long = [q for q in items if q.qtype == "answer"]
        if short:
            p = Para("key", "qstart", None, size=size, lead=spec.get("page", {}).get("lead", 1.8))
            for k, q in enumerate(short):
                if k:
                    p.atoms.append(Atom("　　", " ", True))
                p.atoms.extend(_one(atoms(f"{q.label}．{q.answer}", q.key)))
            add(p, before=pitch * 0.2)
        for q in long:
            for k, t in enumerate(q.answer.split("\n")):
                add(para("key", "qstart" if k == 0 else "text", (f"{q.label}．" if k == 0 else "") + t, q.key),
                    before=pitch * 0.2 if k == 0 else 0.0)


def _one(at: list[Atom]) -> list[Atom]:
    """A short answer 「3．B」 is one unbreakable piece."""
    return [Atom("".join(a.html for a in at), "".join(a.text for a in at), False, at[0].owner)]


def _all_text(spec) -> list[str]:
    out = []

    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(spec)
    for f in re.findall(r'"fixture":\s*"(p\d\d)"', json.dumps(spec)):
        out.extend(fixture_body(f))
        out.append(fixture_answer(f))
    out.append("【答案】【解析】参考答案．")
    return out


# ---------------------------------------------------------------- layout engine (runs in Chrome)

PAGE_JS = r"""
window.layoutPaper = async function (M) {
  const P = M.page, fam = `"${M.family}", serif`;
  await document.fonts.load(`${P.size}px "${M.family}"`, M.alltext);
  await document.fonts.ready;
  const warnings = [];
  const meas = document.getElementById('meas');
  meas.style.fontFamily = fam;
  const cache = new Map();
  function W(h, size, bold) {
    const k = size + '|' + (bold ? 1 : 0) + '|' + h;
    let v = cache.get(k);
    if (v === undefined) {
      meas.style.fontSize = size + 'px'; meas.style.fontWeight = bold ? 700 : 400; meas.innerHTML = h;
      v = meas.getBoundingClientRect().width; cache.set(k, v);
    }
    return v;
  }
  const contentW = P.w - P.m[1] - P.m[3];
  const colW = (contentW - (P.cols - 1) * P.gap) / P.cols;
  const top = P.m[0], bottom = P.h - P.m[2];
  function wrap(atoms, size, bold, avail, hang, where) {
    const ws = atoms.map(a => W(a[0], size, bold));
    const lines = []; let i = 0;
    while (i < atoms.length) {
      while (i < atoms.length && atoms[i][1]) i++;
      if (i >= atoms.length) break;
      const ind = lines.length ? hang : 0, lim = (avail - ind) * 0.985;
      let w = 0, j = i, end = i, wend = 0;
      while (j < atoms.length && w + ws[j] <= lim) { w += ws[j]; j++; if (!atoms[j - 1][1]) { end = j; wend = w; } }
      if (j === i) { j = i + 1; end = j; wend = ws[i]; warnings.push(`overlong piece in ${where}: ${atoms[i][0]}`); }
      lines.push({a: [i, end], w: wend, ind});
      i = j;
    }
    return lines;
  }
  // ---- paragraphs → flow items
  const items = [];
  M.blocks.forEach((b, bi) => {
    if (b.fig) { items.push({kind: 'fig', b: bi, h: b.h, w: b.w, span: b.span, before: b.before, brk: b.brk}); return; }
    const avail = b.span ? contentW : colW, pitch = b.size * b.lead;
    let lines;
    if (b.opts) {
      const cw = b.opts.map(o => o.reduce((s, a) => s + W(a[0], b.size, b.bold), 0));
      const gapMin = b.size * 1.2;
      let per = [4, 2, 1].find(n => b.opts.length % n === 0 || n === 1 ? cw.every(x => x + gapMin <= avail / n) : false);
      if (per === undefined) per = 1;
      if (per > b.opts.length) per = b.opts.length;
      lines = [];
      for (let k = 0; k < b.opts.length; k += per) {
        if (per === 1 && cw[k] > avail * 0.985) {
          const hang = W(b.opts[k][0][0].replace(/^(.{2}).*$/, '$1'), b.size, b.bold);
          for (const ln of wrap(b.opts[k], b.size, b.bold, avail, hang, 'option'))
            lines.push({chunks: [[k, ln.a[0], ln.a[1], ln.ind]], w: ln.w + ln.ind});
        } else {
          const chunks = [];
          for (let c = 0; c < per && k + c < b.opts.length; c++) chunks.push([k + c, 0, b.opts[k + c].length, c * avail / per]);
          lines.push({chunks, w: (per - 1) * avail / per + cw[k + per - 1]});
        }
      }
    } else {
      lines = wrap(b.atoms, b.size, b.bold, avail, b.hang, 'block ' + bi);
    }
    lines.forEach((ln, li) => items.push({kind: 'line', b: bi, li, ln, h: pitch, span: b.span,
      before: li ? 0 : b.before, brk: li ? null : b.brk, keep: b.keep && li === lines.length - 1}));
  });
  // ---- flow: pages of bands; a band is either one spanning item or columns filled top to bottom
  const pages = [];
  let pg = null, pending = [];
  function newPage() { pg = {y: top, bands: [], placed: []}; pages.push(pg); }
  function fill(list, avail, cols) {
    let col = 0, y = 0; const out = [];
    for (let k = 0; k < list.length; k++) {
      const it = list[k];
      if (it.brk === 'column' && y > 0) { col++; y = 0; if (col >= cols) return null; }
      let b = y > 0 ? it.before : 0, need = b + it.h;
      if (it.keep && k + 1 < list.length) need += list[k + 1].before + list[k + 1].h;
      if (y + need > avail + 0.01 && y > 0) { col++; y = 0; b = 0; if (col >= cols) return null; }
      if (b + it.h > avail + 0.01) return null;
      out.push({col, y: y + b}); y += b + it.h;
    }
    return out;
  }
  function closeBand(balanced) {
    if (!pending.length) return;
    const avail = bottom - pg.y;
    let H = avail;
    if (balanced && P.cols > 1) {
      let lo = Math.max(...pending.map(i => i.h)), hi = avail;
      if (fill(pending, hi, P.cols)) {
        for (let n = 0; n < 24; n++) { const mid = (lo + hi) / 2; if (fill(pending, mid, P.cols)) hi = mid; else lo = mid; }
        H = hi;
      }
    }
    const pl = fill(pending, H, P.cols) || fill(pending, avail, P.cols);
    const band = {y: pg.y, cols: P.cols, idx: pg.bands.length};
    let used = 0;
    pending.forEach((it, k) => {
      const c = pl[k];
      const x = P.m[3] + c.col * (colW + P.gap);
      pg.placed.push({it, x, y: pg.y + c.y, col: c.col, band: band.idx, colW});
      used = Math.max(used, c.y + it.h);
    });
    band.h = used; pg.bands.push(band);
    pg.y += used + P.band_gap;
    pending = [];
  }
  newPage();
  for (const it of items) {
    if (it.brk === 'page' && (pending.length || pg.placed.length)) { closeBand(false); newPage(); }
    if (it.span) {
      closeBand(true);
      const b = pg.placed.length ? it.before : 0;
      if (pg.y + b + it.h > bottom + 0.01 && pg.placed.length) newPage();
      const y = pg.y + (pg.placed.length ? it.before : 0);
      const band = {y, cols: 1, idx: pg.bands.length, h: it.h, span: true};
      pg.bands.push(band);
      pg.placed.push({it, x: P.m[3], y, col: null, band: band.idx, colW: contentW});
      pg.y = y + it.h + P.size * 0.35;
      continue;
    }
    pending.push(it);
    if (!fill(pending, bottom - pg.y, P.cols)) {
      const carry = [pending.pop()];
      while (pending.length && pending[pending.length - 1].keep) carry.unshift(pending.pop());
      closeBand(false); newPage();
      pending = carry;
      if (!fill(pending, bottom - pg.y, P.cols)) warnings.push('item taller than a page');
    }
  }
  closeBand(false);
  // ---- render
  const root = document.getElementById('root');
  root.style.fontFamily = fam;
  const figs = await Promise.all(M.blocks.map(async b => b.fig ? raster(b) : null));
  const N = pages.length;
  const out = [];
  pages.forEach((p, n) => {
    const div = document.createElement('div'); div.className = 'pg'; root.appendChild(div);
    const rec = {items: []};
    const run = (tpl, role, y) => {
      if (!tpl) return;
      const t = tpl.replace('{n}', n + 1).replace('{N}', N);
      const el = line(div, P.m[3], y, M.running.size, 1.4, false, esc(t), contentW, 'center');
      rec.items.push({t: 'run', role, text: t, el});
    };
    run(M.running.header, 'header', P.m[0] - M.running.size * 2.6);
    for (const pl of p.placed) {
      const it = pl.it, b = M.blocks[it.b];
      if (it.kind === 'fig') {
        const f = figs[it.b];
        const img = document.createElement('img');
        img.src = f.url; img.style.cssText = `position:absolute;left:${pl.x + (pl.colW - it.w) / 2}px;top:${pl.y}px;width:${it.w}px;height:${it.h}px`;
        div.appendChild(img);
        rec.items.push({t: 'fig', b: it.b, col: pl.col, band: pl.band, el: img, ink: f.ink});
        continue;
      }
      let h;
      if (it.ln.chunks) {
        h = it.ln.chunks.map(([k, a0, a1, x]) => `<span style="position:absolute;left:${x}px;top:0">${b.opts[k].slice(a0, a1).map(a => a[0]).join('')}</span>`).join('');
      } else {
        h = b.atoms.slice(it.ln.a[0], it.ln.a[1]).map(a => a[0]).join('');
      }
      const x0 = pl.x + (it.ln.ind || 0);
      const el = line(div, x0, pl.y, b.size, b.lead, b.bold, h, pl.colW - (it.ln.ind || 0), b.align, !!it.ln.chunks);
      rec.items.push({t: 'line', b: it.b, li: it.li, a: it.ln.a || null, chunks: it.ln.chunks || null, col: pl.col, band: pl.band, el,
                      over: it.ln.w > pl.colW + 0.5});
    }
    run(M.running.footer, 'footer', P.h - P.m[2] + M.running.size * 1.6);
    rec.bands = p.bands.map(b => ({y0: b.y / P.h, y1: (b.y + b.h) / P.h, span: !!b.span, cols: b.cols}));
    rec.colW = colW / P.w; rec.colX = [...Array(P.cols).keys()].map(c => (P.m[3] + c * (colW + P.gap)) / P.w);
    out.push({div, rec});
  });
  meas.remove();
  // ---- measure
  const result = {pages: [], warnings, w: P.w, h: P.h};
  for (const {div, rec} of out) {
    const R = div.getBoundingClientRect();
    const norm = r => [(r.left - R.left) / R.width, (r.top - R.top) / R.height, (r.right - R.left) / R.width, (r.bottom - R.top) / R.height];
    const items = rec.items.map(i => {
      const o = {...i}; delete o.el;
      if (i.t === 'fig') {
        const r = i.el.getBoundingClientRect();
        o.box = norm(r);
        o.rect = norm({left: r.left + i.ink[0], top: r.top + i.ink[1], right: r.left + i.ink[2], bottom: r.top + i.ink[3]});
        delete o.ink;
      } else {
        const rg = document.createRange(); rg.selectNodeContents(i.el);
        o.rect = norm(rg.getBoundingClientRect());
      }
      return o;
    });
    result.pages.push({items, bands: rec.bands, colW: rec.colW, colX: rec.colX});
  }
  return result;

  function esc(s) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;'); }
  function line(div, x, y, size, lead, bold, h, width, align, abs) {
    const el = document.createElement('div');
    el.className = 'l';
    el.style.cssText = `left:${x}px;top:${y}px;font-size:${size}px;line-height:${size * lead}px;height:${size * lead}px;` +
      `font-weight:${bold ? 700 : 400};` + (align === 'center' ? `width:${width}px;text-align:center;` : '') +
      (abs ? `width:${width}px;` : '');
    if (abs) {  // options: absolutely placed chunks; measure their union through an inline wrapper
      el.innerHTML = h;
    } else {
      el.innerHTML = align === 'center' ? `<span>${h}</span>` : h;
    }
    div.appendChild(el);
    return el;
  }
  async function raster(b) {
    const img = new Image();
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(b.svg);
    await img.decode();
    const s = 3, c = document.createElement('canvas');
    c.width = Math.round(b.w * s); c.height = Math.round(b.h * s);
    const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
    g.drawImage(img, 0, 0, c.width, c.height);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    let x0 = c.width, y0 = c.height, x1 = -1, y1 = -1;
    for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
      const k = (y * c.width + x) * 4;
      if (d[k] + d[k + 1] + d[k + 2] < 600) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
    }
    return {url: c.toDataURL('image/png'), ink: [x0 / s, y0 / s, (x1 + 1) / s, (y1 + 1) / s]};
  }
};
"""

RENDER_MJS = r"""
import { createRequire } from 'module';
import fs from 'fs';
import { pathToFileURL } from 'url';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.LT_PLAYWRIGHT_CORE);
const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let browser;
try {
  browser = await chromium.launch({ channel: 'chrome', headless: true });
} catch (e) {
  console.error('LT_NO_CHROME ' + String(e.message || e).split('\n')[0]);
  process.exit(3);
}
for (const it of job.items) {
  const page = await browser.newPage();
  await page.goto(pathToFileURL(it.html).href);
  const model = JSON.parse(fs.readFileSync(it.model, 'utf8'));
  const res = await page.evaluate(m => window.layoutPaper(m), model);
  await page.pdf({ path: it.pdf, preferCSSPageSize: true, printBackground: true });
  fs.writeFileSync(it.measure, JSON.stringify(res));
  await page.close();
}
await browser.close();
"""


def page_html(model: dict) -> str:
    p = model["page"]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="{font_css().as_uri()}">
<style>
@page {{ size: {p['w_mm']}mm {p['h_mm']}mm; margin: 0 }}
html, body {{ margin: 0; padding: 0; background: #fff; color: #111 }}
.pg {{ position: relative; width: {p['w_mm']}mm; height: {p['h_mm']}mm; overflow: hidden; page-break-after: always;
       break-after: page }}
.pg:last-child {{ page-break-after: auto; break-after: auto }}
.l {{ position: absolute; white-space: nowrap }}
sup, sub {{ font-size: 0.68em; line-height: 0 }}
#meas {{ position: absolute; left: -9999px; top: 0; white-space: pre; visibility: hidden }}
</style></head><body><span id="meas"></span><div id="root"></div>
<script>{PAGE_JS}</script></body></html>"""


# ---------------------------------------------------------------- truth


def _union(rects):
    return [min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)]


def _r(v):
    return [round(float(x), 5) for x in v]


def assemble_truth(spec: dict, blocks: list, qs: list[QInfo], measured: dict) -> dict:
    """Reading order, line ids, question texts, parts, regions, answer zone → the truth (``plan`` is a SplitPlan)."""
    from contracts import SplitPlan

    qmap = {q.key: q for q in qs}
    pages = []
    body_lines: dict[str, list[tuple[int, dict]]] = {q.key: [] for q in qs}
    region_items: dict[str, list[tuple[int, dict]]] = {q.key: [] for q in qs}
    fig_ids: dict[str, list[str]] = {q.key: [] for q in qs}
    answer_line_ids: dict[str, list[str]] = {q.key: [] for q in qs}
    key_lines: dict[str, list[str]] = {}
    zone: list[tuple[int, dict]] = []
    section_line: dict[int, str] = {}
    ignored: list[str] = []
    for n, mp in enumerate(measured["pages"]):
        items = mp["items"]
        order = sorted(range(len(items)), key=lambda i: _order_key(items[i]))
        lines, figs, redact = [], [], []
        for i in order:
            it = items[i]
            if it["t"] == "fig":
                b: Fig = blocks[it["b"]]
                fid = f"p{n}.fig{len(figs) + 1}"
                figs.append({"id": fid, "rect": _r(it["rect"]), "box": _r(it["box"]), "column": it["col"],
                             "owner": b.owner, "kind": b.kind, "band": it["band"]})
                if b.owner:
                    fig_ids[b.owner].append(fid)
                    region_items[b.owner].append((n, {"rect": it["rect"], "col": it["col"], "band": it["band"], "id": None}))
                continue
            if it["t"] == "run":
                text, role, kind, owner, owners = it["text"], it["role"], "noise", None, None
            else:
                b: Para = blocks[it["b"]]
                role, owner = b.role, b.owner
                if it["chunks"]:
                    text = " ".join("".join(a.text for a in b.opts[k][a0:a1]) for k, a0, a1, _ in it["chunks"])
                    kind = "option" if it["chunks"][0][1] == 0 else "text"
                    owners = None
                else:
                    seg = b.atoms[it["a"][0]:it["a"][1]]
                    text = "".join(a.text for a in seg).strip()
                    kind = b.kind if it["li"] == 0 else "text"
                    owners = sorted({a.owner for a in seg if a.owner}, key=lambda k: int(k[1:])) or None
            if role == "name":
                redact.append({"text": text, "rect": _r(it["rect"])})
                continue
            col = it.get("col")
            if it.get("over") or (col is not None and it["rect"][2] > mp["colX"][col] + mp["colW"] + 0.004):
                raise ValueError(f"{spec['name']}: a line overflows its column on page {n}: {text}")
            lid = f"p{n}.L{len(lines) + 1}"
            rec = {"id": lid, "text": text, "rect": _r(it["rect"]), "column": it.get("col"), "kind": kind,
                   "role": role, "owner": owner, "band": it.get("band")}
            if role == "key":
                own = owners or ([owner] if owner else [])
                rec["owner"] = own[0] if own else None
                if len(own) > 1:
                    rec["owners"] = own
                for k in own:
                    key_lines.setdefault(k, []).append(lid)
            lines.append(rec)
            if role in ("stem", "part", "option"):
                body_lines[owner].append((n, rec))
                region_items[owner].append((n, {"rect": it["rect"], "col": it.get("col"), "band": it.get("band"), "id": lid}))
            elif role == "answer":
                answer_line_ids[owner].append(lid)
                region_items[owner].append((n, {"rect": it["rect"], "col": it.get("col"), "band": it.get("band"), "id": lid}))
            elif role in ("key", "key_head"):
                zone.append((n, {"rect": it["rect"], "col": it.get("col"), "band": it.get("band"), "id": lid}))
            elif role == "section" and kind == "section":
                sec = _section_of(blocks, it["b"], spec)
                section_line.setdefault(sec, lid)
            elif role in ("subtitle", "notice"):
                ignored.append(lid)
        cols = _columns(mp)
        pages.append({"n": n, "w": round(measured["w"], 2), "h": round(measured["h"], 2), "columns": cols,
                      "lines": lines, "figures": figs, "redact": redact})
    sections = []
    for s_ord, sec in enumerate(spec["sections"]):
        if not sec.get("title"):
            continue
        sections.append({"ord": s_ord, "label": section_label(sec["title"]), "qtype": sec.get("qtype"),
                         "score_each": sec.get("score_each"), "line": section_line.get(s_ord)})
    questions = []
    replay = []
    for q in qs:
        bl = [rec for _, rec in body_lines[q.key]]
        text = "\n".join(r["text"] for r in bl)
        parts, offs, pos = [], [], 0
        for r in bl:
            offs.append(pos)
            pos += len(r["text"]) + 1
        starts = [k for k, r in enumerate(bl) if r["role"] == "part" and r["kind"] == "part"]
        for j, k in enumerate(starts):
            end_k = k
            while end_k + 1 < len(bl) and bl[end_k + 1]["role"] == "part" and bl[end_k + 1]["kind"] != "part":
                end_k += 1
            c0, c1 = offs[k], offs[end_k] + len(bl[end_k]["text"])
            parts.append({"label": q.part_labels[j], "c0": c0, "c1": c1})
        regions = _regions(region_items[q.key])
        ans = None
        if q.answer:
            if answer_line_ids[q.key]:
                ans = {"text": q.answer, "source": "inline", "lines": answer_line_ids[q.key]}
            elif key_lines.get(q.key):
                ans = {"text": q.answer, "source": "key_section", "lines": key_lines[q.key]}
        flags = ["cross_page"] if len(regions) > 1 else []
        questions.append({"key": q.key, "label": q.label, "section": q.section, "qtype": q.qtype, "score": q.score,
                          "text": text, "regions": regions, "figures": fig_ids[q.key], "parts": parts,
                          "options": [{"label": lb, "text": t} for lb, t in q.options],
                          "answer_lines": answer_line_ids[q.key], "masks": [], "answer": ans, "confidence": 1.0,
                          "flags": flags})
        if q.fixture:
            replay.append({"key": q.key, "label": q.label, "fixture": q.fixture, "text": text})
    plan = {"paper_id": spec["name"], "rev": 1, "author": "user",
            "pages": [{"n": p["n"], "confidence": 1.0, "flags": []} for p in pages],
            "sections": sections, "questions": questions, "ignored": ignored, "answer_zone": _regions(zone)}
    SplitPlan.model_validate(plan)
    pg = spec.get("page", {})
    return {"format": FORMAT, "name": spec["name"], "variant": "pdf", "acceptance": spec.get("acceptance", True),
            "covers": spec.get("covers", []), "text_layer": True, "scan": None,
            "paper": {"title": " ".join(t for t in (spec.get("title"), spec.get("title2")) if t),
                      "subject": spec.get("subject", "other"), "pages": len(pages), "size": pg.get("size", "A4"),
                      "landscape": pg.get("landscape", False), "columns": pg.get("columns", 1)},
            "names": NAMES if spec.get("student") else [],
            "pages": pages, "plan": plan, "replay": replay}


def _order_key(it):
    if it["t"] == "run":
        return (0 if it["role"] == "header" else 9, 0, 0, 0)
    col = it.get("col")
    return (1, it["band"], col if col is not None else 0, it["rect"][1])


def _section_of(blocks, bi, spec) -> int:
    k = -1
    for b in blocks[:bi + 1]:
        if isinstance(b, Para) and b.role == "section" and b.kind == "section":
            k += 1
    titled = [i for i, s in enumerate(spec["sections"]) if s.get("title")]
    return titled[k]


def _columns(mp) -> list:
    bands = [b for b in mp["bands"] if not b["span"]]
    if not bands:
        bands = mp["bands"]
    y0, y1 = min(b["y0"] for b in bands), max(b["y1"] for b in bands)
    return [_r([x, y0, x + mp["colW"], y1]) for x in mp["colX"]]


def _regions(items: list[tuple[int, dict]]) -> list[dict]:
    """Consecutive pieces on the same page and in the same column band (or the same run of spanning bands) become
    one region."""
    out: list[dict] = []
    last = None
    for n, it in items:
        k = (n, None, None) if it["col"] is None else (n, it["col"], it["band"])
        if out and k == last:
            out[-1]["rects"].append(it["rect"])
            if it["id"]:
                out[-1]["lines"].append(it["id"])
        else:
            out.append({"page": n, "rects": [it["rect"]], "lines": [it["id"]] if it["id"] else []})
        last = k
    return [{"page": r["page"], "rect": _r(_union(r["rects"])), "lines": r["lines"]} for r in out]


# ---------------------------------------------------------------- scanned variant


def _rot(angle_deg: float, w: int, h: int):
    """Map of a page-normalised point under ``PIL.Image.rotate(angle_deg)`` (counter-clockwise, about the centre,
    same canvas)."""
    t = math.radians(angle_deg)
    c, s = math.cos(t), math.sin(t)
    cx, cy = w / 2, h / 2

    def f(x, y):
        px, py = x * w - cx, y * h - cy
        return ((cx + px * c + py * s) / w, (cy - px * s + py * c) / h)
    return f


def _rot_rect(f, r):
    pts = [f(r[0], r[1]), f(r[2], r[1]), f(r[2], r[3]), f(r[0], r[3])]
    quad = [round(v, 5) for p in pts for v in p]
    return _r([min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]), quad


def scan_variant(name: str, pdf: Path, truth: dict, out: Path) -> dict:
    import numpy as np
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    seed = int(hashlib.sha256(name.encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    doc = pdfium.PdfDocument(str(pdf))
    photos_dir = out / f"{name}-scan"
    photos_dir.mkdir()
    images, angles, sizes, dpis = [], [], [], []
    for k in range(len(doc)):
        page = doc[k]
        wpt, hpt = page.get_size()
        scale = min(SCAN_DPI / 72, SCAN_LONG_EDGE / max(wpt, hpt))
        dpis.append(scale * 72)
        img = page.render(scale=scale).to_pil().convert("L")
        page.close()
        a = np.asarray(img, dtype=np.float32) / 255.0
        h, w = a.shape
        yy, xx = np.mgrid[0:h, 0:w]
        cx, cy = rng.uniform(0.2, 0.8) * w, rng.uniform(0.2, 0.8) * h
        light = 1.0 - 0.10 * (((xx - cx) / w) ** 2 + ((yy - cy) / h) ** 2) * 2.2
        tint = rng.uniform(0.90, 0.95)
        a = (a * tint + (1 - a) * 0.10) * light
        a += rng.normal(0, 0.025, a.shape)
        img = Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(0.55))
        polarity = 1 if (seed >> k) & 1 else -1
        ang = round(polarity * rng.uniform(0.3, 1.5), 3)
        img = img.rotate(ang, resample=Image.BICUBIC, fillcolor=int(tint * 255))
        img = img.convert("RGB")
        images.append(img)
        angles.append(ang)
        sizes.append((w, h))
        img.save(photos_dir / f"page-{k + 1}.jpg", quality=86)
    images[0].save(out / f"{name}-scan.pdf", save_all=True, append_images=images[1:], resolution=dpis[0], quality=86)
    doc.close()
    st = json.loads(json.dumps(truth))
    st["variant"] = "scan"
    st["text_layer"] = False
    st["scan"] = {"angles": angles, "dpi": [round(d, 1) for d in dpis], "long_edge": SCAN_LONG_EDGE}
    st["files"] = {"pdf": f"{name}-scan.pdf", "photos": [f"{name}-scan/page-{k + 1}.jpg" for k in range(len(images))]}
    for p, ang, (w, h) in zip(st["pages"], angles, sizes):
        f = _rot(ang, w, h)
        p["w"], p["h"] = w, h
        for coll in (p["lines"], p["figures"], p["redact"]):
            for it in coll:
                it["rect"], it["quad"] = _rot_rect(f, it["rect"])
                if "box" in it:
                    it["box"], _ = _rot_rect(f, it["box"])
        p["columns"] = [_rot_rect(f, c)[0] for c in p["columns"]]
    plan = st["plan"]

    def fix(reg):
        n = reg["page"]
        reg["rect"] = _rot_rect(_rot(angles[n], *sizes[n]), reg["rect"])[0]
    for q in plan["questions"]:
        for reg in q["regions"]:
            fix(reg)
    for reg in plan["answer_zone"]:
        fix(reg)
    return st


# ---------------------------------------------------------------- driver


@dataclass
class Paper:
    """Files of one generated paper (paths absolute)."""

    name: str
    dir: Path
    pdf: Path
    truth_path: Path
    scan_pdf: Path | None
    scan_truth_path: Path | None
    photos: list[Path]
    acceptance: bool

    @property
    def truth(self) -> dict:
        return json.loads(self.truth_path.read_text(encoding="utf-8"))

    @property
    def scan_truth(self) -> dict:
        assert self.scan_truth_path
        return json.loads(self.scan_truth_path.read_text(encoding="utf-8"))


def spec_paths(names=None) -> list[Path]:
    paths = sorted(SPECS.glob("*.json"))
    if names:
        want = set(names)
        paths = [p for p in paths if p.stem in want]
        missing = want - {p.stem for p in paths}
        if missing:
            raise SystemExit(f"no spec named {', '.join(sorted(missing))}")
    return paths


def _stamp(spec_bytes: bytes, spec: dict, variants: tuple[str, ...]) -> str:
    h = hashlib.sha256()
    h.update(Path(__file__).read_bytes())
    h.update(spec_bytes)
    h.update(font_version().encode())
    h.update(",".join(variants).encode())
    for f in sorted(set(re.findall(r'"fixture":\s*"(p\d\d)"', json.dumps(spec)))):
        h.update(next(PROBLEMS.glob(f"{f}_*.md")).read_bytes())
    return h.hexdigest()


def _paper(out: Path, name: str, variants) -> Paper:
    d = out / name
    scan = "scan" in variants
    return Paper(name, d, d / f"{name}.pdf", d / f"{name}.truth.json",
                 d / f"{name}-scan.pdf" if scan else None, d / f"{name}-scan.truth.json" if scan else None,
                 sorted((d / f"{name}-scan").glob("page-*.jpg"), key=lambda p: int(p.stem.split("-")[1])) if scan else [],
                 json.loads((d / f"{name}.truth.json").read_text(encoding="utf-8"))["acceptance"])


def generate(names=None, out: Path | None = None, force: bool = False, scan: bool = True, songti: bool = False,
             log=print) -> dict[str, Paper]:
    """Generate (or reuse) the papers; returns name → ``Paper``. Raises ``Unavailable`` without Chrome / node /
    playwright-core / the font."""
    out = Path(out or GEN)
    variants = ("pdf",) + (("scan",) if scan else ()) + (("songti",) if songti else ())
    with _locked(out):
        (out / ".gitignore").write_text("*\n")
        _sweep(out)
        todo = []
        result: dict[str, Paper] = {}
        for path in spec_paths(names):
            raw = path.read_bytes()
            spec = json.loads(raw)
            if spec.get("name") != path.stem:
                raise ValueError(f"{path.name}: name must be {path.stem!r}")
            stamp = _stamp(raw, spec, variants)
            d = out / path.stem
            if not force and (d / "stamp").exists() and (d / "stamp").read_text() == stamp:
                result[path.stem] = _paper(out, path.stem, variants)
                continue
            todo.append((path.stem, spec, stamp))
        if todo:
            t0 = time.perf_counter()
            _render_all(todo, out, variants, log)
            log(f"generated {len(todo)} paper(s) in {time.perf_counter() - t0:.1f} s → {out}")
            for name, _, _ in todo:
                result[name] = _paper(out, name, variants)
    return dict(sorted(result.items()))


def _locked(out: Path):
    """Exclusive lock on ``out/.lock`` that stays valid if someone deletes the directory meanwhile (the lock is
    retaken until the locked file is the one at the path)."""
    import contextlib

    @contextlib.contextmanager
    def cm():
        while True:
            out.mkdir(parents=True, exist_ok=True)
            f = open(out / ".lock", "a+")
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                same = os.stat(out / ".lock").st_ino == os.fstat(f.fileno()).st_ino
            except FileNotFoundError:
                same = False
            if same:
                break
            f.close()
        try:
            yield
        finally:
            f.close()
    return cm()


def _sweep(out: Path) -> None:
    """Drop work directories of crashed runs and the 「<name> 2」 copies a syncing file system (iCloud Desktop) makes
    when a directory is replaced under it."""
    names = {p.stem for p in SPECS.glob("*.json")}
    for d in out.iterdir():
        m = re.fullmatch(r"(.+) \d+", d.name)
        if d.is_dir() and (d.name.startswith(".work-") or (m and m.group(1) in names)):
            shutil.rmtree(d, ignore_errors=True)


def _render_all(todo, out: Path, variants, log) -> None:
    pw, nd = playwright_core(), node()
    tmp = Path(tempfile.mkdtemp(prefix=".work-", dir=out))
    try:
        jobs, built = [], {}
        for name, spec, stamp in todo:
            wd = tmp / name
            wd.mkdir()
            fams = [("pdf", FAMILY)] + ([("songti", "Songti SC")] if "songti" in variants else [])
            for var, fam in fams:
                blocks, qs, model = build(spec, fam)
                stem = name if var == "pdf" else f"{name}-songti"
                (wd / f"{stem}.html").write_text(page_html(model), encoding="utf-8")
                (wd / f"{stem}.model.json").write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
                jobs.append({"html": str(wd / f"{stem}.html"), "model": str(wd / f"{stem}.model.json"),
                             "pdf": str(wd / f"{stem}.pdf"), "measure": str(wd / f"{stem}.measure.json")})
                built[(name, var)] = (blocks, qs)
        (tmp / "job.json").write_text(json.dumps({"items": jobs}))
        (tmp / "render.mjs").write_text(RENDER_MJS)
        env = {**os.environ, "LT_PLAYWRIGHT_CORE": str(pw)}
        r = subprocess.run([nd, str(tmp / "render.mjs"), str(tmp / "job.json")], env=env, capture_output=True,
                           text=True, timeout=600)
        if r.returncode == 3 or "LT_NO_CHROME" in r.stderr:
            raise Unavailable("local Chrome could not be launched: " + r.stderr.strip().splitlines()[-1])
        if r.returncode:
            raise RuntimeError(f"render failed:\n{r.stderr[-4000:]}")
        for name, spec, stamp in todo:
            wd = tmp / name
            for var in [v for v in variants if v != "scan"]:
                stem = name if var == "pdf" else f"{name}-songti"
                measured = json.loads((wd / f"{stem}.measure.json").read_text())
                for w in measured["warnings"]:
                    log(f"  {stem}: {w}")
                blocks, qs = built[(name, var)]
                truth = assemble_truth(spec, blocks, qs, measured)
                truth["variant"] = var
                truth["files"] = {"pdf": f"{stem}.pdf"}
                (wd / f"{stem}.truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
                if var == "pdf" and "scan" in variants:
                    st = scan_variant(name, wd / f"{stem}.pdf", truth, wd)
                    (wd / f"{name}-scan.truth.json").write_text(json.dumps(st, ensure_ascii=False, indent=1),
                                                               encoding="utf-8")
            for f in wd.glob("*.model.json"):
                f.unlink()
            for f in wd.glob("*.measure.json"):
                f.unlink()
            (wd / "stamp").write_text(stamp)
            dest = out / name
            if dest.exists():
                shutil.rmtree(dest)
            os.replace(wd, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("names", nargs="*", help="spec names (default: all)")
    ap.add_argument("--out", type=Path, default=None, help=f"output directory (default {GEN})")
    ap.add_argument("--force", action="store_true", help="rebuild even when the stamp matches")
    ap.add_argument("--no-scan", action="store_true", help="skip the scanned variants")
    ap.add_argument("--songti", action="store_true", help="also print each paper in the system Songti (macOS only)")
    ap.add_argument("--list", action="store_true", help="list the specs and what each covers")
    a = ap.parse_args(argv)
    if a.list:
        for p in spec_paths(a.names):
            s = json.loads(p.read_text(encoding="utf-8"))
            flag = "" if s.get("acceptance", True) else "  [not in acceptance]"
            print(f"{p.stem}{flag}\n    " + "；".join(s.get("covers", [])))
        return 0
    if a.songti and platform.system() != "Darwin":
        print("--songti needs macOS (system Songti SC); ignored", file=sys.stderr)
        a.songti = False
    t0 = time.perf_counter()
    try:
        papers = generate(a.names or None, a.out, force=a.force, scan=not a.no_scan, songti=a.songti)
    except Unavailable as e:
        print(f"cannot generate papers: {e}", file=sys.stderr)
        return 2
    for name, p in papers.items():
        t = p.truth
        qn = len(t["plan"]["questions"])
        print(f"{name:28s} pages {t['paper']['pages']}  questions {qn:2d}  {p.pdf.relative_to(p.dir.parent)}")
    print(f"{len(papers)} paper(s) ready in {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
