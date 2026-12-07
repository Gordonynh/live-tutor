"""RapidOCR wrapper: one page image -> text lines with per-character boxes (pixel coordinates)."""

from __future__ import annotations

import threading
import unicodedata
from dataclasses import dataclass

import numpy as np
from PIL import Image

Box = np.ndarray  # shape (4, 2): top-left, top-right, bottom-right, bottom-left, pixels


@dataclass
class RawChar:
    c: str
    conf: float
    box: Box


@dataclass
class RawLine:
    conf: float
    box: Box
    chars: list[RawChar]

    @property
    def text(self) -> str:
        return "".join(ch.c for ch in self.chars)

    @property
    def height(self) -> float:
        b = self.box
        return float(np.linalg.norm(b[3] - b[0]) + np.linalg.norm(b[2] - b[1])) / 2

    @property
    def center(self) -> np.ndarray:
        return self.box.mean(axis=0)


_engine = None
_lock = threading.Lock()  # guards both the lazy load and inference (one page at a time)


def get_engine():
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr import RapidOCR

            _engine = RapidOCR(params={"Global.log_level": "warning"})
        return _engine


def _advance(c: str) -> float:
    return 1.0 if unicodedata.east_asian_width(c) in "WF" else 0.55


def _split(box: Box, text: str) -> list[Box]:
    """Cut a box along its reading direction, one piece per character, by nominal glyph width."""
    w = np.cumsum([0.0] + [_advance(c) for c in text])
    w /= w[-1]
    tl, tr, br, bl = box
    return [np.array([tl + (tr - tl) * a, tl + (tr - tl) * b, bl + (br - bl) * b, bl + (br - bl) * a])
            for a, b in zip(w[:-1], w[1:])]


def _chars(text: str, score: float, box: Box, words) -> list[RawChar]:
    """Per-character boxes. RapidOCR gives them directly with return_single_char_box; a multi-letter
    word box, or a line without word boxes at all, is split evenly as a fallback."""
    out: list[RawChar] = []
    for word in words or ():
        if not isinstance(word, (tuple, list)) or len(word) < 3:
            continue
        w_txt, w_conf, w_box = word[0], word[1], word[2]
        if not isinstance(w_txt, str) or not w_txt.strip() or w_box is None:
            continue
        w_txt = "".join(w_txt.split())
        w_box = np.asarray(w_box, dtype=float).reshape(4, 2)
        pieces = [w_box] if len(w_txt) == 1 else _split(w_box, w_txt)
        out += [RawChar(c, float(w_conf), b) for c, b in zip(w_txt, pieces)]
    if not out:
        txt = "".join(text.split())
        out = [RawChar(c, float(score), b) for c, b in zip(txt, _split(box, txt))] if txt else []
    return out


def ocr_page(img: Image.Image) -> list[RawLine]:
    engine = get_engine()
    with _lock:  # the flags are sticky inside RapidOCR, so always pass all of them
        res = engine(img, use_det=True, use_cls=True, use_rec=True,
                     return_word_box=True, return_single_char_box=True)
    if getattr(res, "txts", None) is None or getattr(res, "boxes", None) is None:
        return []
    words = res.word_results if res.word_results is not None else ()
    lines = []
    for i, (box, txt, score) in enumerate(zip(res.boxes, res.txts, res.scores)):
        box = np.asarray(box, dtype=float).reshape(4, 2)
        chars = _chars(txt, score, box, words[i] if i < len(words) else None)
        if chars:
            lines.append(RawLine(float(score), box, chars))
    return lines


def ocr_line(img: Image.Image) -> str:
    """Recognise an image that is already one upright text line (no detection), e.g. a crop."""
    engine = get_engine()
    with _lock:
        res = engine(img, use_det=False, use_cls=False, use_rec=True,
                     return_word_box=False, return_single_char_box=False)
    return "".join("".join(res.txts or ()).split())
