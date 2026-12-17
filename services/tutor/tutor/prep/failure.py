"""What the student reads when a lesson was not prepared (docs/COPY-STYLE.md, 「错误和空状态」).

A failed ``LessonState`` carries a short sentence in ``message``: what happened and what to do next, never a compiler
diagnostic, an exception repr, a model id or an address. What went wrong in detail goes to the debug view only: the
first diagnostics, masked like a progress event's (``generate.public_detail``: no quotes, no run of problem text, nothing
about a poll, whose diagnostics quote the answer), in ``progress.detail`` of the failed state, which the page shows only
with its debug switch on. The log gets the reason and the repair causes (ids and counts, ``causes.repair_causes``),
never the text: diagnostics quote the problem.
"""
from __future__ import annotations

import re

from . import generate
from .causes import repair_causes

#: The fixed sentence of each failure reason. A reason not listed keeps the server's text only where that text is
#: written for the student (``model_not_configured`` near a sample, ``cancelled``); anything else gets ``DEFAULT``.
STUDENT: dict[str, str] = {
    "script_error": "讲稿写了几遍都没写对，这次先不讲。可以换个说法再发一次，或者先聊聊。",
    "model_error": "调用模型没成功，去模型设置检查一下，再重新备课。",
    "model_auth": "模型的密钥不对，去模型设置检查一下，再重新备课。",
    "model_unreachable": "连不上模型，去模型设置检查一下，再重新备课。",
    "model_timeout": "模型太久没回，这次没备成。稍后重新备课。",
    "model_rate_limited": "模型那边太忙了，这次没备成。稍后重新备课。",
    "model_truncated": "讲稿太长，模型没写完。稍后重新备课，或者把题目拆小一点再发。",
    "ingest_unavailable": "题目图片没读出来，这次没备成。稍后再试，或者换张清楚点的图。",
    "ingest_error": "题目图片没读出来，这次没备成。稍后再试，或者换张清楚点的图。",
    "material_not_found": "找不到这道题的原图，回首页重新发一次题。",
    "internal_error": "后台出了点问题，这次没备成。稍后重新备课。",
}
NOT_CONFIGURED = "还没接上大模型，这道题先讲不了。去模型设置接一个模型，再重新备课。"
DEFAULT = "这次没备成，稍后重新备课。"
#: A problem that only resembles a sample is told so, and what differs (modelport.replay): meant for the student.
NEAR_SAMPLE = re.compile(r"^这道题和样例 \S+ 很像")
DETAIL_MAX = 200


def student_message(reason: str, raw: str) -> str:
    """The sentence a failed lesson shows for ``reason`` (``raw`` is the exception's own text)."""
    if reason in STUDENT:
        return STUDENT[reason]
    if reason == "model_not_configured":
        return raw if NEAR_SAMPLE.match(raw or "") else NOT_CONFIGURED
    if reason == "cancelled":
        return raw or "这次备课取消了。"
    return DEFAULT


def _lines(raw: str) -> list[str]:
    """The diagnostic lines of a failure text (the heading line 「…仍未通过编译：」 dropped)."""
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    if len(lines) > 1 and lines[0].endswith(("：", ":")):
        lines = lines[1:]
    return lines


def debug_detail(raw: str, problem: str = "") -> str | None:
    """What went wrong, for the debug view: the first diagnostics, masked, at most ``DETAIL_MAX`` characters."""
    safe = [generate.public_detail(ln, problem) for ln in _lines(raw) if not ("poll" in ln or "[规则P" in ln)]
    text = "\n".join(s for s in safe if s)[:DETAIL_MAX]
    return text or None


def log_causes(raw: str) -> dict[str, int]:
    """Ids and counts of the failure's diagnostics, for the log (never their text)."""
    return repair_causes(_lines(raw))
