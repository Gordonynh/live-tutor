"""Deterministic checks of how a model-written lesson teaches (``script@v3`` / ``script@v4``; docs/V05-ARCH.md §3.2.1).

The compiler checks that a lesson is *correct* (rules 1–6, the kernel, the vet layer). These checks catch three ways a
correct lesson still teaches badly, all seen in real prepared lessons:

* ``[讲法] 重复``: one sentence says the same clause twice. The usual cause is a slot that already reads out the
  conclusion (``{?F.p}`` reads 「AB 垂直于平面 PCD」) right after the writer said it in its own words. The check runs on
  the compiled sentence (``Utt.say``, slots expanded), so this is caught although the script line looks different.
* ``[讲法] 跳步``: a sentence says 解得 / 可得 / 求得 / 列出方程 / 列方程, or 代入 followed by a result (得 / 等于 /
  就是 / 是 / 为), but neither it nor the next sentence of the same stanza (or qa branch) writes an equation on the
  board: the decisive step was waved through (「列出方程，解得 x 等于二」). "An equation" is a board block (``eq`` / ``jot`` / ``swap`` / ``tab``) whose text has
  a relation (``=``, ``<``, ``\\le``, ``\\parallel`` …); a ``jot`` that only names the result (「二面角为 $\\frac{2\\pi}{3}$」)
  is not one. With a scheme the check covers solve / verify stanzas (read, idea and recap may name a method without
  doing it) and every qa branch except the reserved ones; without a scheme every stanza.

* ``[讲法] 照读`` (读题只看关键, ``script@v4``): the read stanza (scheme kind ``read``; without a scheme a stanza titled
  读题 / 审题) reads the problem out instead of picking out what matters: its sentences, joined, cover at least
  ``VERBATIM_SHARE`` of the problem text (the lesson's material text, read the way ``reading.speakable_zh`` says it) with
  runs of ``VERBATIM_RUN`` characters or more, or quote one run of ``VERBATIM_LONG`` characters. The verbatim reading is
  the stanza ``b0``, which the script does not write; the hand-written lessons stay below 0.45 and 16 characters.

All three are ``ScriptError`` diagnostics on the line of the ``>`` sentence, so they go into the repair round
(``repair@v2``) like a compile error. Prep runs them only on strict compiles: the last repair round is not strict, so a
lesson is never failed or cut over how it teaches. Diagnostics quote the sentence in 「」 (``public_detail`` masks
that before a progress event); nothing here logs text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .reading import speakable_zh

TAG = "[讲法]"
MIN_CLAUSE = 4  # characters (spaces dropped) a clause needs before a repeat counts: 「A 对，C 对」 is not one
HAND_WAVE = ("列出方程", "列方程", "解得", "可得", "求得", "代入")
# 代入 alone also names a method (「代入数据前先换单位」「思路：先代入求项」): it counts when the sentence goes on to a result
_HAND_WAVE = re.compile(r"列出方程|列方程|解得|可得|求得|代入(?=[^。！？!?]*?(?:得|等于|就是|是|为))")
STEP_KINDS = frozenset({"solve", "verify"})
READ_KINDS = frozenset({"read"})
READ_TITLES = ("读题", "审题")
VERBATIM_RUN = 6  # characters (letters, digits, CJK) a shared run needs before it counts as quoted
VERBATIM_SHARE = 0.6  # share of the problem text a read stanza may not cover with quoted runs
VERBATIM_LONG = 30  # one quoted run this long is a stem read out
MIN_PROBLEM = 20  # a shorter problem text is not checked
_CLAUSE_SPLIT = re.compile(r"[，,。；;！!？?：:、\n]+")
_LEAD = re.compile(r"^(?:所以|因此|因而|于是|那么|也就是说|也就是|就是|即|而且|并且|又|而|则|故)")
_RELATION = re.compile(
    r"=|<|>|[≤≥≠≈∥⊥∈⊆]|\\(?:le|ge|leq|geq|leqslant|geqslant|ne|neq|lt|gt|approx|equiv|parallel|perp|sim|cong|in|"
    r"subset|subseteq|Rightarrow|Leftrightarrow)(?![A-Za-z])")
_BOARD = frozenset({"math", "text", "swap", "tab"})


# ---------------------------------------------------------------- the two findings


def _clauses(say: str) -> list[str]:
    out = []
    for part in _CLAUSE_SPLIT.split(say):
        norm = _LEAD.sub("", "".join(part.split()))
        if len(norm) >= MIN_CLAUSE:
            out.append(norm)
    return out


def repeated_clause(say: str) -> str | None:
    """The first clause of ``say`` that comes again later in the same sentence (spaces and a leading 所以 / 因此 …
    ignored), or None."""
    seen: set[str] = set()
    for c in _clauses(say):
        if c in seen:
            return c
        seen.add(c)
    return None


def hand_wave(say: str) -> str | None:
    """The first hand-wave phrase in ``say`` (解得, 列出方程 …), or None."""
    m = _HAND_WAVE.search(say)
    return m.group(0) if m else None


def _texts(op: Any) -> Iterable[str]:
    tex = getattr(op, "tex", None)
    if isinstance(tex, str):
        yield tex
    for run in getattr(op, "runs", None) or []:
        yield run.s
    for row in getattr(op, "rows", None) or []:
        for cell in row:
            for run in cell:
                yield run.s


def writes_equation(utt: Any) -> bool:
    """Does the sentence write a board block that states a relation (an equation, an inequality, ∥, ⊥ …)?"""
    return any(op.k in _BOARD and any(_RELATION.search(t) for t in _texts(op)) for op in utt.ops)


def _plain(text: str) -> str:
    """Letters, digits and CJK only, symbols read out (``reading.speakable_zh``): 「AB=2」 and 「AB 等于 2」 match."""
    return "".join(ch for ch in speakable_zh(text).lower() if ch.isalnum())


def verbatim(problem: str, spoken: str) -> tuple[float, int]:
    """How much of ``problem`` ``spoken`` reads out word for word: (share of the problem's characters inside runs of at
    least ``VERBATIM_RUN`` characters that ``spoken`` also says, longest such run). Both are compared as ``_plain``."""
    p, s = _plain(problem), _plain(spoken)
    n = VERBATIM_RUN
    if len(p) < n or len(s) < n:
        return 0.0, 0
    grams = {s[i:i + n] for i in range(len(s) - n + 1)}
    covered = [False] * len(p)
    longest = run = 0
    for i in range(len(p) - n + 1):
        if p[i:i + n] in grams:
            covered[i:i + n] = [True] * n
            run += 1
            longest = max(longest, run + n - 1)
        else:
            run = 0
    return sum(covered) / len(p), longest


def problem_text(lesson: Any) -> str:
    """The text of the lesson's materials (the problem as the learner sees it)."""
    mats = getattr(lesson, "materials", None) or {}
    return "\n".join(getattr(m, "text", None) or "" for m in mats.values())


def _reads(stanza: Any, kinds: Mapping[str, str]) -> bool:
    if kinds:
        return kinds.get(stanza.id) in READ_KINDS
    return any(t in (stanza.title or "") for t in READ_TITLES)


# ---------------------------------------------------------------- script lines


def utt_lines(src: str, lesson: Any) -> dict[str, int]:
    """Script line of the ``>`` sentence of every stanza / qa utterance of ``lesson`` compiled from ``src`` (``b3.u4``
    → 61). Utterances the script did not write (the reading stanza ``b0``) are absent; so is everything when the
    script does not parse."""
    try:
        import boardscript

        script = boardscript.parse(src)
    except Exception:  # noqa: BLE001 - the check must never crash prep
        return {}
    lines: dict[str, int] = {}
    for sec in script.stanzas:
        lines.update((f"{sec.id}.u{i}", say.line) for i, say in enumerate(sec.says, 1))
    for sec in script.qas:
        lines.update((f"qa.{sec.id}.u{i}", say.line) for i, say in enumerate(sec.says, 1))
    return lines


# ---------------------------------------------------------------- the check


def teaching_problems(lesson: Any, lines: Mapping[str, int], kinds: Mapping[str, str] | None = None) -> list[str]:
    """Diagnostics ``第N行 [讲法] …`` of a compiled lesson, in line order. ``lines``: ``utt_lines``; an utterance with
    no line is not checked. ``kinds``: stanza id → scheme kind (``scheme.kinds_of``); empty or None = no scheme."""
    kinds = kinds or {}
    sections: list[tuple[list[Any], bool]] = []
    for st in lesson.stanzas:
        sections.append((st.utts, not kinds or kinds.get(st.id) in STEP_KINDS))
    for qa in lesson.qas:
        if not qa.id.startswith("_"):
            sections.append((qa.utts, True))
    out: list[tuple[int, str]] = []
    for utts, steps in sections:
        for i, utt in enumerate(utts):
            line = lines.get(utt.id)
            if line is None:
                continue
            again = repeated_clause(utt.say)
            if again:
                out.append((line, f"第{line}行 {TAG} 这一句把「{again}」说了两遍：删掉重复的那一半。"
                                  "槽位 {?…} / {=…} 读出来就是那个结论本身，前面不要再用自己的话说一遍"))
            phrase = hand_wave(utt.say) if steps else None
            if phrase and not writes_equation(utt) and not (i + 1 < len(utts) and writes_equation(utts[i + 1])):
                out.append((line, f"第{line}行 {TAG} 这一句说「{phrase}」，可是这一句和下一句都没有把式子写上板：把这一步的"
                                  "方程或关系式用口语说出来，同一句用 @n eq（问答分支里用 jot $…$）写上板，一步一条，再说结果；"
                                  "式子里的数只用题目原文里的数或槽位，写不出数就先用字母写出关系。"
                                  "不能只说「列出方程，解得…」「代入可得…」"))
    problem = problem_text(lesson)
    if len(_plain(problem)) >= MIN_PROBLEM:
        for st in lesson.stanzas:
            line = next((lines[u.id] for u in st.utts if u.id in lines), None)
            if line is None or not _reads(st, kinds):
                continue
            share, longest = verbatim(problem, "".join(u.say for u in st.utts))
            if share >= VERBATIM_SHARE or longest >= VERBATIM_LONG:
                out.append((line, f"第{line}行 {TAG} 照读：「{st.title}」这一段把题目原文照着念了（约 {round(share * 100)}%）。"
                                  "逐句念题由系统的读题段负责，这一段只挑关键：决定解法的已知条件（说到一个就用 @n mark 在题目卡上"
                                  "标出位置）、题目要求什么；选择题每个选项用几个字点出要判断什么，不念原文"))
    return [d for _, d in sorted(out, key=lambda x: x[0])]


def check_teaching(src: str, lesson: Any, kinds: Mapping[str, str] | None = None) -> list[str]:
    """``teaching_problems`` of ``lesson`` compiled from ``src``."""
    lines = utt_lines(src, lesson)
    return teaching_problems(lesson, lines, kinds) if lines else []


__all__ = ["HAND_WAVE", "TAG", "check_teaching", "hand_wave", "problem_text", "repeated_clause", "teaching_problems",
           "utt_lines", "verbatim", "writes_equation"]
