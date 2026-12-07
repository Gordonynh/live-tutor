"""Diagnostics. Every problem found in a script carries its 1-based source line, so the text can
be sent back to whoever wrote the script (a model, or a person) for repair."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Diag:
    line: int
    rule: int | None  # 1–6 = the compiler rules of MVP-ARCH §4.1; None = syntax / kernel / structure
    msg: str
    severity: Literal["error", "warning"] = "error"

    def __str__(self) -> str:
        tag = f"[规则{self.rule}] " if self.rule else ""
        return f"第{self.line}行 {tag}{self.msg}"


class ScriptError(Exception):
    """Raised by ``parse`` and ``compile``; ``diags`` holds every error found, in line order."""

    def __init__(self, diags: list[Diag]):
        self.diags = sorted(diags, key=lambda d: d.line)
        super().__init__("\n".join(str(d) for d in self.diags))

    @property
    def lines(self) -> list[int]:
        return [d.line for d in self.diags]
