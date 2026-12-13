"""The request of step E, all qa branches in one call (docs/PREP-HARNESS.md §3 E): ``qa@v1`` as system, the lesson's
``stanza.shared_prefix`` as the first user message (the same text the stanza calls send), the task last. Asked when the
stanza writing starts, in parallel with it (§4.3); repaired in the whole-lesson compile (``stream._Run.whole``).
"""

from __future__ import annotations

import re

from ...modelport import ModelRequest, Msg
from ..prompts import prompt
from .stanza import EFFORT

QA_MAX_TOKENS = 10_000
QA_TASK = "请按课纲写出这节课的问答分支：至少四条 qa，最后是 qa _fallback 和 qa _filler。不要写 stanza 和 poll。"


def qa_request(system: str, prefix: str, *, timeout_s: float) -> ModelRequest:
    return ModelRequest(role="script", prompt=prompt("qa").id, step="qa", effort=EFFORT, max_tokens=QA_MAX_TOKENS,
                        timeout_s=timeout_s, system=system,
                        messages=[Msg(role="user", content=prefix), Msg(role="user", content=QA_TASK)])


def qa_range(src: str) -> tuple[int, int] | None:
    lines = src.splitlines()
    at = next((i for i, ln in enumerate(lines) if re.match(r"^qa\s", ln)), None)
    return None if at is None else (at + 1, len(lines) + 1)


__all__ = ["QA_MAX_TOKENS", "QA_TASK", "qa_range", "qa_request"]
