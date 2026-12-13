"""What sent a draft back to the model: the rule ids / categories of a repair round's diagnostics
(docs/PREP-HARNESS.md §11). Counts only, never the diagnostic text: diagnostics quote the problem, the script and poll
answers, so ``meta.json`` ``calls[].causes`` and the eval report keep the ids alone.

    repair_causes(["第12行 [规则P3] poll k1 …", "第9行 [讲法] 这一句说「…」，可是这一句和下一句都没有把式子写上板…",
                   "第9行 [规则1] 标签 #e1 重复定义（…）"])
    → {"P3": 1, "讲法:跳步": 1, "1:tag_dup": 1}

Ids: ``规则X`` diagnostics give ``X`` (``P``, ``P1`` … ``P4``, ``G2`` … ``G6``, ``F``), a numbered rule with the kind
of error when ``_PLAIN`` knows it (``2:number_unsourced``, ``2:said_early``); rule 1 always has a kind (``_RULE1``:
``1:tag_dup``, ``1:tag_wiped``, ``1:cue_missing``, ``1:slot_unknown``, ``1:fig_unknown`` …, ``1:other`` for the rest); a
``[讲法]`` finding gives ``讲法:重复`` / ``讲法:跳步`` / ``讲法:照读`` / ``讲法:留余地`` / ``讲法:展开图太早``; ``[核验]``
gives ``核验:<kind>`` (``_VET``: ``核验:arith``, ``核验:step``, ``核验:solutions`` …; plain ``核验`` when the counter is
none of them); ``[课纲]`` gives the kind of the scheme check's finding (``_SCHEME``: ``scheme:long``,
``scheme:ask_unused``, ``scheme:number`` …) or, for the stanza ids against the scheme, ``scheme_id``; the compiler's
plain-text errors fall into the categories of ``_PLAIN`` (first match); anything else is ``other``.

2026-12-13 (§11 item 20): ``qa_shape`` has a kind (``_QA``: ``qa_shape:verb`` for an eq / tab / swap … in a qa
branch, ``qa_shape:says`` for more than three sentences, ``:triggers``, ``:reserved``, ``:fallback``); the dual reading's
diagnostic is ``dual``, the board lint's ``[版面]`` is ``版面:math`` / ``版面:long`` / ``版面:table`` / ``版面:wide``;
the parser's and compiler's messages without a rule that used to be ``other`` fall into ``syntax``, ``placement``,
``dup``, ``poll_shape``, ``verb_use``, ``kernel``, ``no_fig``, ``scheme_order``, ``say_busy``, ``say_long``,
``vet_error``.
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
    ("anchor", r"^锚点 |材料锚点|^引文|锚点索引"),
    ("said_early", r"后面的句子才写上板"),
    ("number_unsourced", r"没有出现在题目原文里|板上和题目里都没有这个数"),
    ("eq_continuation", r"以「=」等关系符开头的 eq"),
    ("qa_shape", r"^qa |_fallback|_filler|下划线开头的 qa"),
    ("empty_section", r"下面没有讲稿|脚本里没有任何 stanza"),
    ("compiler_crash", r"编译器处理不了"),
    ("no_diagnostic", r"编译失败（没有诊断）"),
    # 2026-12-13 (item 20): what used to fall into ``other``
    ("kernel", r"^内核无法求解|^内核给图"),
    ("no_fig", r"^没有 fig 块|模型层必须把图画出来"),
    ("scheme_order", r"^stanza 和课纲对不上|和课纲的"),
    ("vet_error", r"核验层出错|没有 vet"),
    ("poll_shape", r"^poll |poll 的句子里|^选项 \S+ 的|^after=|^wait="),
    ("say_busy", r"块板书同时在写"),
    ("say_long", r"烘焙后长"),
    ("verb_use", r"^meas |^view|^grid |^pic |pic gen|生成插图|关系标记|术语签|jot quote|^% |% 行"),
    ("placement", r"必须写在|要写在|只能写在|必须跟在|是脚本头|写在它跟着的|写在 stanza 下面"),
    ("dup", r"写了两次|重复|已经用过|用了两次|画了两次|定义了两次|只能写一次|只能有一行|出现了两次|只能出现一次"),
    ("syntax", r"未知的动词|不认识|要写成|不成对|读不出|语法|写法|看不懂|而不是「|是空的|强调记号|格式只能|只能写数|不合法|"
               r"后面写|后面是|后面要|后面不写|后面先写|不能写|要写参数|要大于|至少要|不能在|只支持|未知的|不完整|不能用「|不能当作|保留名|"
               r"已经是函数名|必须是一个|恰好|不能是|圆括号|没有用 pt 声明|写在所有|只能用于|不行|要相同|最多|不是槽位|不是一种|都要有|"
               r"不是一个数|不能放进公式"),
))

# ``qa_shape``: the compiler's checks of the qa part's structure (compiler.py ``_structure`` and the qa verbs), one kind
# each, the first match wins.
_QA: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("verb", r"^qa 分支里不能用"),
    ("says", r"问答分支只能有"),
    ("triggers", r"至少要有一个触发短语"),
    ("reserved", r"下划线开头的 qa"),
    ("fallback", r"缺少 qa _fallback"),
))

# ``[版面]``: the board lint's findings (toolchain.py ``lint_diagnostics``), one kind each.
_LAYOUT: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("math", r"排不出来"),
    ("table", r"表格太宽"),
    ("long", r"太长"),
    ("wide", r"不能断开"),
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

# ``[核验]``: the kind of the vet layer's counter (kernel/vet/claims.py, units.py), told apart by its fixed words; the
# first match wins (a chain step before an arithmetic one: 「和上一步不等价」 also names values).
_VET: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("unit", r"量纲不一致"),
    ("step", r"和上一步不等价"),
    ("rewrite", r"不是恒等变形"),
    ("solutions", r"这里的解是|丢掉了解|这里画的是"),
    ("approx", r"精确值约为"),
    ("set", r"不在这个集合里"),
    ("arith", r"左边等于 .*右边等于"),
))

# ``[课纲]``: the scheme step's own findings (``scheme.parse_scheme`` / ``check_scheme``), one kind each, the first match
# wins; what is left (the stanza ids against the scheme, ``scheme.script_diagnostics``) stays ``scheme_id``.
_SCHEME: tuple[tuple[str, re.Pattern[str]], ...] = tuple((k, re.compile(p)) for k, p in (
    ("parts", r"^parts 要有"),
    ("ids", r"^段的 id 要依次是"),
    ("kinds", r"^讲题课的这四类段都要有"),
    ("empty", r"要写一句话，不能为空"),
    ("long", r"不能超过 \d+ 个字"),
    ("number", r"里有题目原文没有的数"),
    ("fact_unknown", r"\.facts：.* 不在内核事实里"),
    ("poll", r"poll\.expect"),
    ("ask_unused", r"^这些 ask 没有被任何一段用到"),
    ("net_early", r"是展开图里的量"),
    ("verify", r"verify"),
    ("answer", r"^answer"),
    ("json", r"JSON|缺少这个键|多了这个键|取值不在允许的范围里|应该是(字符串|数组)|格式不对"),
))


def cause_of(diag: str) -> str:
    """The rule id / category of one diagnostic (never any of its text)."""
    d = _LINE.sub("", diag.strip())
    if d.startswith("[讲法]"):
        return next((f"讲法:{k}" for k, pat in _TEACH if pat.search(d)), "讲法")
    if d.startswith("[核验]"):
        return next((f"核验:{k}" for k, pat in _VET if pat.search(d)), "核验")
    if d.startswith("[版面]"):
        return next((f"版面:{k}" for k, pat in _LAYOUT if pat.search(d)), "版面")
    if d.startswith("[双路]"):
        return "dual"
    if d.startswith("[课纲]"):
        body = d[len("[课纲]"):].strip()
        return next((f"scheme:{k}" for k, pat in _SCHEME if pat.search(body)), "scheme_id")
    rule = next((m.group(1) for m in _RULE.finditer(d) if m.group(1)), None)
    body = _BRACKET.sub("", d)
    if rule == "1":
        return "1:" + next((name for name, pat in _RULE1 if pat.search(body)), "other")
    plain = next((name for name, pat in _PLAIN if pat.search(body)), None)
    if plain == "qa_shape":
        plain += next((f":{k}" for k, pat in _QA if pat.search(body)), "")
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
