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
AFTER_COUNT = re.compile(r"\s*(?:半|倍|打|成|分之|折)")
RELATION = re.compile(r"垂直|平行|直角|相等|全等|相似|共线|共面|相切|相交于|中点|重合|互补|互余|异面|正交|⊥|∥|≅|∽")
EQUALS = re.compile(r"(?:等于|等於|[=＝])(?!\s*" + HOLE + ")")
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
        count = "." not in value and int(value) < 10 and rest[:1] != "" and rest[0] in ZH_MEASURE \
            and not rest.startswith("根号")
        if count and (value == "1" or not COUNT_VERB.search(before)):
            continue  # 一条线, 这两个平面, 分三步
        if value == "1" and not count and not ONE_VERB.search(before):
            continue  # 看一看, 再说一遍
        out.append("数")
    return out


def problems(line: str) -> list[str]:
    """Why a model-written line (``> …`` sentence or an action payload) may not be spoken."""
    body = line.lstrip()
    body = body[1:] if body.startswith(">") else body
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
    if RELATION.search(plain) and not has_relation_slot:
        out.append("关系结论没有 {?} 槽位")
    if ANSWER.search(plain):
        out.append("选项答案")
    return list(dict.fromkeys(out))


__all__ = ["problems", "chinese_problems"]
