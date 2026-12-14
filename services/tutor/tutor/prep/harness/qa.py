"""The request of step E, all qa branches in one call (docs/PREP-HARNESS.md §3 E, §11 item 32).

``qa@v6`` (the default, ``LT_PREP_QA_SHARED`` on): the **stanza** request's system prompt and the lesson's
``stanza.shared_prefix`` as the first user message, byte for byte what every stanza call sends, so the provider's
prompt-cache entry written by the first stanza is read instead of written again; the qa instructions and the task are the
second user message (``qa@v6`` rendered). The pipeline sends it once the first stanza's request is back (the cache entry
exists then), never in front of it.

``qa@v5`` (``LT_PREP_QA_SHARED=off``, the layout before item 32): ``qa@v5`` as the system prompt, the same first user
message, ``QA_TASK`` last; asked at once, beside the first stanza. Repaired in the whole-lesson compile
(``stream._Run.whole``) either way.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

from ...modelport import ModelRequest, Msg
from ..prompts import prompt
from .stanza import EFFORT

QA_MAX_TOKENS = 10_000
QA_TASK = "请按课纲写出这节课的问答分支：至少四条 qa，最后是 qa _fallback 和 qa _filler。不要写 stanza 和 poll。"
OLD_VERSION = 5  # qa@v5: its own system prompt (LT_PREP_QA_SHARED=off)


def shared(env: Mapping[str, str] | None = None) -> bool:
    """``LT_PREP_QA_SHARED`` (default on; ``off`` / ``0`` turns it off): qa sends the stanza system prompt and waits
    for the first stanza's answer (§11 item 32); off is the qa@v5 layout, asked beside the first stanza."""
    v = (os.environ if env is None else env).get("LT_PREP_QA_SHARED", "on").strip().lower()
    return v not in ("0", "off", "no", "false")


def qa_task(on: bool = True) -> str:
    """The last user message: qa@v6 rendered (its instructions and the task), or ``QA_TASK`` for qa@v5."""
    return prompt("qa").render() if on else QA_TASK


def qa_prompt(on: bool = True):  # noqa: ANN201 (prompts.Prompt)
    return prompt("qa") if on else prompt("qa", OLD_VERSION)


def qa_request(system: str, prefix: str, *, timeout_s: float, on: bool = True) -> ModelRequest:
    """``system``: the stanza system prompt (``on``) or qa@v5 rendered (off)."""
    return ModelRequest(role="script", prompt=qa_prompt(on).id, step="qa", effort=EFFORT, max_tokens=QA_MAX_TOKENS,
                        timeout_s=timeout_s, system=system,
                        messages=[Msg(role="user", content=prefix), Msg(role="user", content=qa_task(on))])


def qa_range(src: str) -> tuple[int, int] | None:
    lines = src.splitlines()
    at = next((i for i, ln in enumerate(lines) if re.match(r"^qa\s", ln)), None)
    return None if at is None else (at + 1, len(lines) + 1)


__all__ = ["OLD_VERSION", "QA_MAX_TOKENS", "QA_TASK", "qa_prompt", "qa_range", "qa_request", "qa_task", "shared"]
