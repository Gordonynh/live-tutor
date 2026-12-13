"""What sent a draft back to the model: the rule ids / categories of a repair round's diagnostics
(docs/PREP-HARNESS.md §11). Counts only, never the diagnostic text: diagnostics quote the problem, the script and poll
answers, so ``meta.json`` ``calls[].causes`` and the eval report keep the ids alone.

    repair_causes(["第12行 [规则P3] poll k1 …", "第9行 [讲法] 这一句说「…」，可是这一句和下一句都没有把式子写上板…",
                   "第9行 [规则1] 标签 #e1 重复定义（…）"])
    → {"P3": 1, "讲法:跳步": 1, "1:tag_dup": 1}

Ids: ``规则X`` diagnostics give ``X`` (``P``, ``P1`` … ``P4``, ``G2`` … ``G6``, ``F``), a numbered rule with the kind
of error when ``_PLAIN`` knows it (``1:tag_dup``, ``1:slot_unknown``, ``2:number_unsourced``); a ``[讲法]`` finding gives
``讲法:重复`` / ``讲法:跳步`` / ``讲法:照读``; ``[核验]`` gives ``核验``; ``[课纲]`` (stanza ids against the scheme) gives
``scheme_id``; the compiler's plain-text errors fall into the categories of ``_PLAIN`` (first match); anything else is ``other``.
"""

from __future__ import annotations

import re
from collections import Counter

_LINE = re.compile(r"^第\d+行\s*")
_BRACKET = re.compile(r"^\[规则[^\]]*\]\s*")
_RULE = re.compile(r"规则\s*([A-Z]?\d*[A-Z]?\d?)")
# teaching.py's three findings, told apart by the fixed words of their messages
_TEACH = (("重复", re.compile(r"说了两遍")), ("跳步", re.compile(r"没有把式子写上板")), ("照读", re.compile(r"^\[讲法\]\s*照读")))
# (category, pattern) on the diagnostic without its line prefix; the first match wins.
_PLAIN: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("tag_dup", r"^标签 #\w+ 重复定义"),
    ("tag_unknown", r"^标签 #\w+ 还没有定义"),
    ("tag_scope", r"(mark|swap|wipe) .*#\w+|#\w+ 是表格|只能指向|提示点在这个块写出之前"),
    ("poll_id_dup", r"poll 的 id.*重复"),
    ("slot_unknown", r"^(事实|断言) \S+ 不存在|不是一个 ask|名字 \S+ 还没有定义"),
    ("entity_unknown", r"不是图中的实体|呈现层不能新增实体|^点 \S+ 还没有定义"),
    ("anchor", r"^锚点 |材料锚点|^引文"),
    ("number_unsourced", r"没有出现在题目原文里|板上和题目里都没有这个数"),
    ("eq_continuation", r"以「=」等关系符开头的 eq"),
    ("qa_shape", r"^qa |_fallback|_filler|下划线开头的 qa"),
    ("empty_section", r"下面没有讲稿|脚本里没有任何 stanza"),
    ("syntax", r"未知的动词|不认识|要写成|不成对|读不出|语法|写法"),
    ("compiler_crash", r"编译器处理不了"),
    ("no_diagnostic", r"编译失败（没有诊断）"),
))


def cause_of(diag: str) -> str:
    """The rule id / category of one diagnostic (never any of its text)."""
    d = _LINE.sub("", diag.strip())
    if d.startswith("[讲法]"):
        return next((f"讲法:{k}" for k, pat in _TEACH if pat.search(d)), "讲法")
    if d.startswith("[核验]"):
        return "核验"
    if d.startswith("[课纲]"):
        return "scheme_id"
    rule = next((m.group(1) for m in _RULE.finditer(d) if m.group(1)), None)
    body = _BRACKET.sub("", d)
    plain = next((name for name, pat in _PLAIN if pat.search(body)), None)
    if rule and rule.isdigit() and plain:  # rule 1 covers tags, slots, entities, anchors…: keep the kind too
        return f"{rule}:{plain}"
    return rule or plain or "other"


def repair_causes(diagnostics: list[str]) -> dict[str, int]:
    """Counts of ``cause_of`` over the diagnostics a repair round sends back."""
    return dict(Counter(cause_of(d) for d in diagnostics))


def top(counts: dict[str, int], n: int = 6) -> str:
    """``P3×5 tag_dup×3 …`` (most frequent first), or ``-``."""
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    return " ".join(f"{k}×{v}" for k, v in items) or "-"


__all__ = ["cause_of", "repair_causes", "top"]
