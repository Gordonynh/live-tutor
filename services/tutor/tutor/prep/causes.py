"""What sent a draft back to the model: the rule ids / categories of a repair round's diagnostics
(docs/PREP-HARNESS.md §11). Counts only, never the diagnostic text: diagnostics quote the problem, the script and poll
answers, so ``meta.json`` ``calls[].causes`` and the eval report keep the ids alone.

    repair_causes(["第12行 [规则P3] poll k1 …", "第9行 [讲法] 这一句说「…」，可是这一句和下一句都没有把式子写上板…",
                   "第9行 [规则1] 标签 #e1 重复定义（…）"])
    → {"P3": 1, "讲法:跳步": 1, "1:tag_dup": 1}

Ids: ``规则X`` diagnostics give ``X`` (``P``, ``P1`` … ``P4``, ``G2`` … ``G6``, ``F``), a numbered rule with the kind
of error when ``_PLAIN`` knows it (``2:number_unsourced``); rule 1 always has a kind (``_RULE1``: ``1:tag_dup``,
``1:tag_wiped``, ``1:cue_missing``, ``1:slot_unknown``, ``1:fig_unknown`` …, ``1:other`` for the rest); a ``[讲法]`` finding gives
``讲法:重复`` / ``讲法:跳步`` / ``讲法:照读`` / ``讲法:留余地`` / ``讲法:展开图太早``; ``[核验]`` gives ``核验``; ``[课纲]`` (stanza ids against the scheme) gives
``scheme_id``; the compiler's plain-text errors fall into the categories of ``_PLAIN`` (first match); anything else is ``other``.
"""

from __future__ import annotations

import re
from collections import Counter

_LINE = re.compile(r"^第\d+行\s*")
_BRACKET = re.compile(r"^\[规则[^\]]*\]\s*")
_RULE = re.compile(r"规则\s*([A-Z]?\d*[A-Z]?\d?)")
# teaching.py's findings, told apart by the fixed words of their messages
_TEACH = (("重复", re.compile(r"说了两遍")), ("跳步", re.compile(r"没有把式子写上板")), ("照读", re.compile(r"^\[讲法\]\s*照读")),
          ("留余地", re.compile(r"^\[讲法\]\s*留余地")), ("展开图太早", re.compile(r"展开图出现得太早")))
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

# Rule 1 (every name, tag, cue, slot, figure and anchor must exist and be used where it may), one kind per message of
# boardscript (compiler.py, plane.py, poll.py; the stanza-side ones first); the first match wins, ``other`` is the rest
# (model-layer messages, which a stanza check never raises).
_RULE1: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("tag_dup", r"^标签 #\w+ 重复定义"),
    ("tag_unknown", r"^标签 #\w+ 还没有定义"),
    ("tag_wiped", r"已经擦掉了（wipe）"),
    ("tag_paged", r"换页（page）之前"),
    ("tag_table", r"^#\w+ 是表格"),
    ("tag_qa_scope", r"^qa 分支里的 \w+ 只能指向本分支"),
    ("tag_poll_scope", r"^poll 的句子里的 \w+ 只能指向"),
    ("cue_order", r"的提示点在这个块写出之前"),
    ("cue_missing", r"^提示点 @\d+ 没有出现在"),
    ("slot_unknown", r"^(事实|断言) \S+ 不存在"),
    ("slot_deg", r"不能用 :deg"),
    ("fig_unknown", r"^图「[^」]*」|没有坐标轴|是演算块（calc）"),
    ("meas", r"^meas |上 meas 只能"),
    ("mark_ref", r"^mark 后面要么是"),
    ("anchor", r"^锚点 |^材料锚点|^pic "),
    ("grid", r"^grid |^表 \S+ (里没有行|的列号)|^图 \S+ 里没有表"),
    ("entity_unknown", r"不是图中的实体|呈现层不能新增实体|^图 \S+ 里没有|^\S+：|线桥|不是图上的一对夫妻"),
    ("name_dup", r"重复定义"),
    ("name_unknown", r"还没有定义|不是一个 ask|不是一个数|不是数|之后才能用"),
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
    if rule == "1":
        return "1:" + next((name for name, pat in _RULE1 if pat.search(body)), "other")
    plain = next((name for name, pat in _PLAIN if pat.search(body)), None)
    if rule and rule.isdigit() and plain:  # a numbered rule covers several kinds of error: keep the kind too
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
