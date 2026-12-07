"""ReplayModel: answers a prep request with the hand-written script of the matching fixture.

A fixture is ``<problems_dir>/<id>_<slug>.md`` (the problem) plus ``<scripts_dir>/<id>.bs``.
The request matches by the id carried in the prompt (``<problem id="p01">``) or by character
similarity of the normalised problem text against the fixture text (threshold 0.8, §9.1).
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


def problem_body(md: str) -> str:
    """The problem statement of a fixture file: without the ``#`` heading and the answer line."""
    keep = [ln for ln in md.splitlines() if ln.strip() and not ln.startswith(("#", "答案"))]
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

    def __init__(self, scripts_dir: Path, problems_dir: Path, threshold: float = 0.8):
        self.scripts_dir = Path(scripts_dir)
        self.threshold = threshold
        self.problems: dict[str, str] = {}  # fixture id -> problem body
        for path in sorted(Path(problems_dir).glob("*.md")):
            self.problems[fixture_id(path.stem)] = problem_body(path.read_text(encoding="utf-8"))

    def match(self, text: str = "", hint: str | None = None) -> str | None:
        """Fixture id of a problem, by id first, then by text similarity. None when unknown."""
        if hint and fixture_id(hint) in self.problems:
            return fixture_id(hint)
        text = problem_body(text)
        best = max(self.problems, key=lambda k: text_similarity(text, self.problems[k]), default=None)
        if best is not None and text_similarity(text, self.problems[best]) >= self.threshold:
            return best
        return None

    def script_for(self, text: str = "", hint: str | None = None) -> str:
        fid = self.match(text, hint)
        if fid is None:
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
