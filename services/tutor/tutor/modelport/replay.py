"""ReplayModel: answers a prep request with the hand-written script of the matching fixture.

A fixture is ``<problems_dir>/<id>_<slug>.md`` (the problem) plus ``<scripts_dir>/<id>.bs``.
The request matches by the id carried in the prompt (``<problem id="p01">``) or by the problem text
being *the same problem* as a fixture: equal ``problem_key``s (FIX3 §1). A problem that only
resembles a fixture is not that fixture. One changed letter (``Aa`` → ``aa``), minus or word gives a
different answer, and a hand-written lecture cannot follow it, so it is refused by name instead
of being answered with the fixture's lecture. ``text_similarity`` is only used to say which
fixture a refused problem looked like.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import AsyncIterator

from . import ModelNotConfigured, ModelRequest

_PROBLEM = re.compile(r'<problem(?: id="([^"]*)")?>\n?(.*?)\n?</problem>', re.S)


def normalize_text(s: str) -> str:
    """NFKC, lower case, keep letters / digits / math symbols (drops spaces and punctuation)."""
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(c for c in s if c.isalnum() or unicodedata.category(c) == "Sm")


_SUPER = str.maketrans({"⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "⁶": "^6",
                        "⁷": "^7", "⁸": "^8", "⁹": "^9", "⁺": "^+", "⁻": "^-", "ⁿ": "^n"})
_DASHES = str.maketrans({c: "-" for c in "−–—‐‑‒﹣－"})
_KEPT = set("-^/%[](){}<>|")  # besides letters, digits and math symbols (category Sm)
_BETWEEN_DIGITS = set(".,:")  # a decimal point, the comma of [-2,2], a ratio; elsewhere punctuation
_GAP = "\x00"
# A printed question label in front of the problem: "7．", "17、", "第5题", each optionally followed by its score
# "（18分）" / "(本小题满分12分)". It numbers the problem on one paper and is not part of it (the same problem on
# another paper, typed into the chat or in a fixture has another number or none). Matched after NFKC; a number
# followed by a digit ("3.5 kg", "1、2、3") is the problem itself and stays.
_LABEL = re.compile(r"^\s*(?:\d{1,3}\s*[.、](?!\s*\d)|第\s*\d{1,3}\s*题[.、:]?)\s*"
                    r"(?:\(\s*(?:本小?题)?(?:满分)?\s*\d{1,3}\s*分\s*\))?")


def problem_key(s: str) -> str:
    """What must be equal for two texts to be the same problem.

    Tolerant of how a text was typed or read off a photo: full / half width forms (NFKC), spaces,
    line breaks and sentence punctuation. Strict about everything that carries meaning: letter
    case (``Aa`` is not ``aa``), every digit, plus and minus, exponents (``x³`` is ``x^3``, not ``x3``),
    brackets, and the boundaries between formula tokens (``CH4、NH3`` is not ``CH4NH3``). A leading printed
    question label and score (``7．（18分）``) are not part of the problem (``_LABEL``)."""
    s = unicodedata.normalize("NFKC", s.translate(_SUPER).translate(_DASHES))
    s = _LABEL.sub("", s, count=1)
    marks = []
    for i, c in enumerate(s):
        if c.isalnum() or c in _KEPT or unicodedata.category(c) == "Sm":
            marks.append(c)
        elif c in _BETWEEN_DIGITS and 0 < i < len(s) - 1 and s[i - 1].isdigit() and s[i + 1].isdigit():
            marks.append(c)
        elif not marks or marks[-1] != _GAP:
            marks.append(_GAP)
    out = []
    for i, c in enumerate(marks):
        if c != _GAP:
            out.append(c)
        elif 0 < i < len(marks) - 1 and _latin(marks[i - 1]) and _latin(marks[i + 1]):
            out.append(" ")  # a dropped separator between two formula tokens keeps them apart
    return "".join(out)


def _latin(c: str) -> bool:
    return c.isascii() and c.isalnum()


def same_problem(a: str, b: str) -> bool:
    key = problem_key(a)
    return bool(key) and key == problem_key(b)


def key_difference(a: str, b: str, limit: int = 3) -> str:
    """The first few places where two problem keys differ, as ``「Aa」→「aa」``, for a message."""
    ka, kb = problem_key(a), problem_key(b)
    parts = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        i1, j1 = max(i1 - 2, 0), max(j1 - 2, 0)  # a little context: "为Aa" reads better than "A"
        parts.append(f"「{ka[i1:i2 + 2]}」→「{kb[j1:j2 + 2]}」")
        if len(parts) == limit:
            break
    return "、".join(parts)


def problem_body(md: str) -> str:
    """The problem statement of a fixture file: without the ``#`` heading and the answer line."""
    keep = [ln for ln in md.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "答案"))]
    return "\n".join(keep)


def text_similarity(a: str, b: str) -> float:
    a, b = normalize_text(a), normalize_text(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def fixture_id(name: str) -> str:
    """``p01_pyramid_dihedral`` → ``p01``."""
    return name.split("_", 1)[0]


class ReplayModel:
    name = "replay"

    def __init__(self, scripts_dir: Path, problems_dir: Path, near: float = 0.8):
        self.scripts_dir = Path(scripts_dir)
        self.near = near  # similarity from which a refusal names the fixture the problem resembles
        self.problems: dict[str, str] = {}  # fixture id -> problem body
        for path in sorted(Path(problems_dir).glob("*.md")):
            self.problems[fixture_id(path.stem)] = problem_body(path.read_text(encoding="utf-8"))

    def match(self, text: str = "", hint: str | None = None) -> str | None:
        """Fixture id of a problem: by id first, then by being the same problem text
        (``problem_key``). None when unknown; a near-duplicate is unknown."""
        if hint and fixture_id(hint) in self.problems:
            return fixture_id(hint)
        if hint and self.variant(hint):
            return fixture_id(hint)
        text = problem_body(text)
        return next((fid for fid, body in self.problems.items() if same_problem(text, body)), None)

    def variant(self, name: str) -> bool:
        """v0.6: a hand-written variant of a fixture, ``<id>-<tag>.bs`` (``p03-poll``: p03 plus two polls). It is
        only chosen by id (the problem text is the base fixture's, which keeps replaying ``<id>.bs``)."""
        fid = fixture_id(name)
        base, sep, _ = fid.partition("-")
        return bool(sep) and base in self.problems and (self.scripts_dir / f"{fid}.bs").is_file()

    def nearest(self, text: str) -> tuple[str, float] | None:
        """The fixture a problem text resembles most and how much, for the refusal message."""
        text = problem_body(text)
        best = max(self.problems, key=lambda k: text_similarity(text, self.problems[k]), default=None)
        return (best, text_similarity(text, self.problems[best])) if best is not None else None

    def script_for(self, text: str = "", hint: str | None = None) -> str:
        fid = self.match(text, hint)
        if fid is None:
            close = self.nearest(text)
            if close and close[1] >= self.near:
                diff = key_difference(self.problems[close[0]], problem_body(text))
                raise ModelNotConfigured(
                    f"这道题和样例 {close[0]} 很像，但不是同一道题（{diff}）：改一个字母、一个数，答案就不一样，"
                    "预制的讲解不能照搬；未配置大模型。")
            raise ModelNotConfigured("题目没有匹配到预制脚本；v0.1 未配置大模型。")
        path = self.scripts_dir / f"{fid}.bs"
        if not path.is_file():
            raise ModelNotConfigured(f"题目 {fid} 还没有预制脚本；v0.1 未配置大模型。")
        return path.read_text(encoding="utf-8")

    async def complete(self, req: ModelRequest) -> str:
        if req.role == "live":
            raise ModelNotConfigured("live answers come from pre-authored qa branches in v0.1")
        content = req.messages[0].content if req.messages else ""
        m = _PROBLEM.search(content)
        hint, text = (m.group(1), m.group(2)) if m else (None, content)
        return self.script_for(text, hint)

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        for line in (await self.complete(req)).splitlines(keepends=True):
            yield line
