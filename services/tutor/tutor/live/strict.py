"""The stricter number and relation rules of a live model answer (FIX4 #4).

A lesson's narration may say a number of the problem text or of a kernel fact in words: an author
wrote it and the compiler checks it. A live answer is written by a model nobody reviews before the
student hears it, so it may not state any quantity or relation except through a slot:

* no bare number at all, not even one from the problem text: Arabic digits (after NFKC, so ⑦, ７
  and ² count), Chinese numerals (financial ones, 廿 / 卅 too), Roman and other number symbols,
  English number words. Free: the digits of a name (A1, AA1, x_1, CH4, Ⅱ-2), ordinals (第二问),
  words that only contain a numeral (三角形, 二面角, 一样, 一下), a small count before a measure
  word (两条线, 分三步) unless a quantity verb comes before it (「等于五个单位」「长九根」);
* ``等于`` / ``=`` must be followed by a slot (「PA 等于 BE」 is a claim nobody checked);
* relation words (垂直, 平行, 直角, 相等, 全等, 相似, 共线, 共面, 相切, 中点, 重合…) only in a
  sentence that states a verified relation with a ``{?F.x}`` slot;
* never a multiple-choice answer (「答案选 D」).

``problems(line)`` takes a model line as written (``> …`` or an action payload) and returns the
reasons it breaks a rule (short Chinese, no text of the line). An empty list lets it go on to the
compiler, which checks everything else.

v0.6 (docs/V05-ARCH.md §3.3, WP6-K):

* ``problems(line, tier="general")``: a general-tier lesson's live answer may write literal formulas and say
  their numbers; rule 2G and the vet layer check those in the compiler (a ``bad`` claim, a number neither on the
  board nor in the problem). Only the multiple-choice rule stays here.
* ``calc_problems(line, given)``: a ``% <calc statement>`` line (the kernel computes a new number on the spot) may
  write no number except 0, 1 and the numbers of the problem text (``given``): the compiler checks that for a
  ``let`` only, and a constant the model makes up inside an ``ask`` changes what the kernel computes.
* ``number_free(text)``: True when a text states no quantity in any spelling (the student's question is quoted on
  the board only then in the exact tier, where rule 2 checks every jot).

V11-FIX1 (docs/V11-ARCH.md §15 item 3, from the real-model eval of 2026-12-15): 「异面直线所成角」 as the name of a
notion (a topic, a method: 「异面直线所成角是高频考点」「求异面直线所成的角」) states no relation, so it is not a relation
word when it starts a clause (or follows 求 / 考 / 讲 / 找) **and the sentence names no point or line at all** (no Latin
capital): then no two lines of the figure are said to be skew. 「这两条异面直线所成的角」, 「AC 与 BC₁ 是异面直线」, 「异面直线
所成的角就是角 A₁BC₁」 still need a slot. The other relation words flagged in that eval were claims in context (「O 是
AC 的中点」「BD 垂直于这个三角形所在的平面」「直角三角形」), so nothing else changed.
"""

from __future__ import annotations

import re
import unicodedata

from boardscript.compiler import (
    EN_NUMBER_RE, ZH_MEASURE, ZH_NUM_RE, ZH_WORD_RE, fold_numerals, symbol_numbers, zh_number,
)

SLOT = re.compile(r"\{[=?][^{}]*\}")  # {=F.x}, {=F.x:deg}, {?F.c1}; LaTeX braces are not slots
CUE = re.compile(r"@\d+")
HOLE = "□"  # a slot, once its text is gone
# Names whose digits are not numbers: points (A1, AA1, A_1, A_{1}), formulas (CH4, Fe3+, x2 from x²),
# pedigree individuals (II-2 from Ⅱ-2, Ⅲ1), slot-like references (F.c1).
NAME = re.compile(r"[A-Za-z][A-Za-z.]*_?\{?\d+\}?|\b[IVX]+\s*[-－‐–—]?\s*\d+")
DIGIT = re.compile(r"\d")
# Words with a numeral in them that state no quantity, on top of the compiler's list.
LIVE_WORDS = re.compile(
    r"一般|一样|一定|一起|一直|一下|一点儿?|一边|一些|一旦|一致|一切|一会儿?|一方面|一步步|一眼|一遍遍|一模一样|一一"
    r"|唯一|统一|同一|万一|之一|一元二次|二次|一次函数|二元|三元|一阶|二阶|三维|二维|一维|三视图|一般地"
)
# A count after one of these states a value (「等于五个单位」「长九根」); 「因为两条」「作为一个」 do not.
_VERB = r"等于|等於|约为|大约|约|(?<![因作认成称视以])为|共|总共|长|高|宽|厚|深|乘以?|除以|得到|求得|算得|解得"
COUNT_VERB = re.compile(rf"(?:{_VERB})\s*$")
# 「一」 after these is the number one (「等于一」「一加一」), not 「一下」 or 「看一看」.
ONE_VERB = re.compile(rf"(?:{_VERB}|加上?|减去?|比|是)\s*$")
SIGNED = re.compile(r"(?:负|正)\s*$")
AFTER_COUNT = re.compile(r"\s*(?:半|倍|打|成|分之|折)")
RELATION = re.compile(r"垂直|平行|直角|相等|全等|相似|共线|共面|相切|相交于|中点|重合|互补|互余|异面|正交|⊥|∥|≅|∽")
EQUALS = re.compile(r"(?:等于|等於|[=＝])(?!\s*" + HOLE + ")")
# V11-FIX1: the notion name, at the start of a clause or after a verb of studying it (never after 这两条 / 是)
NOTION = re.compile(r"(?:^|(?<=[\s，。、；：！？,.;:!?（(“「求考讲找]))异面直线所成的?角")
CAPITAL = re.compile(r"[A-Z]")
ANSWER = re.compile(r"答案|选\s*[A-DＡ-Ｄ](?![A-Za-z])|[A-DＡ-Ｄ]\s*选项|选项\s*[A-DＡ-Ｄ]")


def _blank(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: " " * len(m.group()), text)


def chinese_problems(text: str) -> list[str]:
    """Chinese numerals that state a quantity in a live answer."""
    text = _blank(_blank(fold_numerals(text), ZH_WORD_RE), LIVE_WORDS)
    out = []
    for m in ZH_NUM_RE.finditer(text):
        run = m.group()
        value = zh_number(run)
        before, rest = text[:m.start()], text[m.end():]
        if AFTER_COUNT.match(rest):
            out.append("数")  # 两倍, 一半, 一打, 三分之二
            continue
        if value is None:  # 三四个: an estimate, not a value
            continue
        if SIGNED.search(before):  # FIX6 #10: 负一, 正三 are numbers whatever follows (「较小的根是负一」)
            out.append("数")
            continue
        count = "." not in value and int(value) < 10 and rest[:1] != "" and rest[0] in ZH_MEASURE \
            and not rest.startswith("根号")
        if count and (value == "1" or not COUNT_VERB.search(before)):
            continue  # 一条线, 这两个平面, 分三步
        if value == "1" and not count and not ONE_VERB.search(before):
            continue  # 看一看, 再说一遍
        out.append("数")
    return out


NUMBER_REASONS = ("数字", "数字符号", "英文数词", "汉字数词")
_CALC_HEAD = re.compile(r"^\s*%\s*")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)?")  # a name or a fact (W.a10): its digits are no number
_CALC_NUM = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")
CALC_FREE = frozenset({"0", "1"})


def problems(line: str, tier: str = "exact") -> list[str]:
    """Why a model-written line (``> …`` sentence or an action payload) may not be spoken. ``tier="general"``
    (v0.6): only the multiple-choice rule; the compiler's rules 2G and the vet layer check the rest."""
    body = line.lstrip()
    body = body[1:] if body.startswith(">") else body
    if tier == "general":
        return ["选项答案"] if ANSWER.search(SLOT.sub(HOLE, CUE.sub("", body)).replace(HOLE, " ")) else []
    holes = SLOT.sub(HOLE, CUE.sub("", body))
    has_relation_slot = any(s.startswith("{?") for s in SLOT.findall(body))
    plain = holes.replace(HOLE, " ")
    out: list[str] = []
    folded = unicodedata.normalize("NFKC", plain)
    if DIGIT.search(_blank(folded, NAME)):
        out.append("数字")
    if symbol_numbers(plain):
        out.append("数字符号")
    if EN_NUMBER_RE.search(plain):
        out.append("英文数词")
    if chinese_problems(plain):
        out.append("汉字数词")
    if EQUALS.search(unicodedata.normalize("NFKC", holes)):
        out.append("等于后面不是槽位")
    if RELATION.search(_notions_blank(plain)) and not has_relation_slot:
        out.append("关系结论没有 {?} 槽位")
    if ANSWER.search(plain):
        out.append("选项答案")
    return list(dict.fromkeys(out))


def _notions_blank(plain: str) -> str:
    """``plain`` with the notion name 「异面直线所成角」 blanked when the sentence names no point or line (V11-FIX1)."""
    if CAPITAL.search(unicodedata.normalize("NFKC", plain)):
        return plain
    return _blank(plain, NOTION)


def number_free(text: str) -> bool:
    """No quantity in any spelling (Arabic digits outside names, number symbols, English number words, Chinese
    numerals that state a value)."""
    return not [w for w in problems(text) if w in NUMBER_REASONS]


def given_numbers(problem: str) -> frozenset[str]:
    """The numbers of the problem text (NFKC, as the compiler's rule 2 reads them)."""
    return frozenset(re.findall(r"\d+(?:\.\d+)?", unicodedata.normalize("NFKC", problem or "")))


def calc_problems(line: str, given: frozenset[str] | set[str]) -> list[str]:
    """Why a ``% <calc statement>`` line may not go to the kernel: a number other than 0, 1 and the numbers of the
    problem text. The names (``t``, ``W.a10``, ``x_1``) are skipped; the reasons never quote the line."""
    body = _IDENT.sub(" ", _CALC_HEAD.sub("", unicodedata.normalize("NFKC", line)))
    bad = [n for n in _CALC_NUM.findall(body) if n not in CALC_FREE and n not in given]
    return ["演算里的数不在题目原文里"] if bad else []


__all__ = ["NUMBER_REASONS", "calc_problems", "chinese_problems", "given_numbers", "number_free", "problems"]
