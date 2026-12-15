# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/memory/consolidator/guards.py (BANNED_PHRASES, quote stripping, per-run budgets). Kept the
# Chinese and English absolutes, added words that judge the person; a hit rejects the whole batch instead of dropping it.
"""Guards of the model's memory ops (docs/V10-ARCH.md §6.1 step 4; WP10-C).

``banned(text)`` → the first absolute or judging phrase outside quotes (「…」 / "…": the learner's own words may say
「总是」), or None. ``clean(text, limit)``: text a model or a learner wrote, made safe to store and to show to a model
later (no control or direction characters, angle brackets full width, no ``!`` / ``@`` line starts, one line, at most
``limit`` characters). Budgets: ``MAX_OPS`` per batch, ``MAX_MODEL_ENTRIES`` model entries per learner,
``ENTRY_TEXT_MAX`` characters per entry.
"""

from __future__ import annotations

import re

from contracts.learner import ENTRY_TEXT_MAX

MAX_OPS = 8  # operations in one consolidation batch
MAX_MODEL_ENTRIES = 30  # model entries per learner after a batch

BANNED_PHRASES: tuple[str, ...] = (
    # English absolutes (DeepTutor)
    "deeply", "truly", "mastered", "expert in", "passionate", "loves", "hates", "always", "never",
    "fully understands",
    # Chinese absolutes (DeepTutor)
    "深刻", "彻底", "完美掌握", "完美理解", "完全理解", "完全掌握", "专家", "热爱", "总是", "从来不",
    # live-tutor: more absolutes
    "从不", "永远", "一定会", "肯定会", "完全不会", "根本不", "彻头彻尾", "每次都", "一直都",
    # live-tutor: words that judge the person instead of describing what happened (§12.1 R3)
    "天赋", "天才", "笨", "聪明", "愚蠢", "懒", "粗心大意", "智商", "脑子", "没救", "差生", "学渣", "学霸",
    "不适合学", "数学差", "物理差", "化学差", "生物差", "基础差", "能力差", "能力不行",
)

_QUOTED = re.compile(r"「[^」]*」|\"[^\"]*\"|“[^”]*”")
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def banned(text: str) -> str | None:
    """The first banned phrase in ``text`` outside quoted regions, or None."""
    stripped = _QUOTED.sub("", text or "").lower()
    for phrase in BANNED_PHRASES:
        if phrase in stripped:
            return phrase
    return None


def clean(text: str | None, limit: int = ENTRY_TEXT_MAX) -> str:
    """Data, never markup: control and direction characters dropped, ``<`` ``>`` full width, lines joined with a
    space after their leading ``!`` / ``@`` / ``>`` are dropped, at most ``limit`` characters."""
    text = _CONTROL.sub("", str(text or "")).replace("<", "＜").replace(">", "＞")
    text = " ".join(ln.strip().lstrip("!@＞>").strip() for ln in text.splitlines() if ln.strip())
    return text[:limit].strip()


__all__ = ["BANNED_PHRASES", "ENTRY_TEXT_MAX", "MAX_MODEL_ENTRIES", "MAX_OPS", "banned", "clean"]
