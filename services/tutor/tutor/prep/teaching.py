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

* ``[讲法] 展开图太早`` (展开图, 2026-12; lesson lb85c40b0f2 showed ``F.net(EBC,ECD)`` in 审题 and said the net's angle
  in 思路): a stanza before the one that unfolds uses the net. "The net" is a plane2d figure with a ``net`` line (any
  entity ``N.…`` or slot ``{=N.…}`` of it), the solid3d entity ``F.net(…)`` of its solid, and the facts its ``net`` line
  folds in (``h=W.hc``: ``{=W.hc}``); such values often hold only under that option's extra condition (「当 AB=AE 时」).
  "Before" is a read / idea stanza (without a scheme: titled 审题 / 读题 / 思路 / 分析), and every stanza in front of the
  first other stanza whose brief (or title) says 展开 / 摊平 when there is one. Read off the script (``boardscript.parse``),
  so a slot counts although it reads out as plain words.
* ``[讲法] 留余地`` (2026-12): a sentence that gives an option its verdict (选项 B 错, C 对) hedges: 不一定, 未必, 推不出,
  无法确定, 可能 (not 不可能 / 只可能 / 可能性), 也许, 大概, 应该是 …. A false option needs a decisive reason (a contradiction
  with a given, or a concrete counterexample), a true one a proof; hedged words are what a student cannot check.
  Only verdict sentences are looked at (``_VERDICT``), so 「x 可能取的值」 in a probability lesson is never flagged.

All are ``ScriptError`` diagnostics on the line of the ``>`` sentence, so they go into the repair round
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
EARLY_KINDS = frozenset({"read", "idea"})
EARLY_TITLES = ("读题", "审题", "思路", "分析")
_UNFOLDS = re.compile(r"展开|摊平|展成|铺平")
CROSS_MIN = 8  # letters / digits / CJK a clause needs before a repeat across stanzas counts (tuned on the corpus, §11)
CROSS_CLAUSES = 2  # repeated clauses that make a sentence a repeat
CROSS_SHARE = 0.6  # or the share of the sentence's clause characters they cover
RECAP_KINDS = frozenset({"recap"})
RECAP_TITLES = ("小结", "总结", "回顾")
_TAIL = re.compile(r"(?:了|吧|呢|啊|呀|哦|嘛)+$")
_FACT_KEY = re.compile(r"(?<![\w.])([A-Z]\w*)\.([A-Za-z_]\w*)")
# an option's verdict: 「选项 B 错」「C 对」「B 项不正确」「正确的是 A」. The letter stands alone (not the C of BC) and the
# verdict word ends the clause, so 「A 对 B 的压力」 (physics) and 「B 对应的点」 are not verdicts
_VERDICT = re.compile(
    r"(?:选项\s*|(?<![A-Za-z']))[A-D](?![A-Za-z'])\s*(?:项)?\s*"
    r"(?:应该|应当|大概|可能|也许|或许|恐怕|不一定|未必)?(?:是|也|就|就是|也是|还是)?\s*"
    r"(?:不对|不正确|不成立|错误|正确|成立|错|对)(?=\s*(?:[，,。；;！!？?、：:）)]|$|的|了|吗|呢|啊|吧))"
    r"|(?:正确|错误|对|错)的(?:选项)?(?:是|有)\s*(?:选项\s*)?[A-D](?![A-Za-z'])")
HEDGES = ("不一定", "未必", "不能保证", "不能确定", "无法确定", "不确定", "推不出", "得不出", "说不准", "也许", "或许",
          "大概", "恐怕", "应该是", "可能")
_HEDGE = re.compile(r"不一定|未必|不能保证|不能确定|无法确定|不确定|推不出|得不出|说不准|也许|或许|大概|恐怕|应该是|"
                    r"(?<![不只])可能(?!性)")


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


def hedged_verdict(say: str) -> str | None:
    """The hedge word of a sentence that gives an option its verdict (「…不一定垂直，所以选项 B 错」 → 不一定), or None."""
    if not _VERDICT.search(say):
        return None
    m = _HEDGE.search(say)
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


# ---------------------------------------------------------------- the net, too early


def net_figs(scenes: Iterable[Any]) -> tuple[set[str], set[str], set[str]]:
    """``(nets, solids, folded)`` of a script's scenes: the plane2d figures with a ``net`` line (``N``), the solids they
    unfold (``F``) and the facts their ``net`` lines fold in (``h=W.hc`` → ``W.hc``)."""
    nets: set[str] = set()
    solids: set[str] = set()
    folded: set[str] = set()
    for sc in scenes:
        net = getattr(sc, "net", None)
        if getattr(sc, "kind", None) != "plane2d" or net is None:
            continue
        nets.add(sc.name)
        solids.add(net.solid)
        for value in (net.given or {}).values():
            folded.update(f"{a}.{b}" for a, b in _FACT_KEY.findall(str(value)))
    return nets, solids, folded


def net_keys(src: str) -> set[str]:
    """``net_figs`` of a script (or a model layer) as one set for ``scheme.check_scheme``: the net figures' names and the
    folded facts (``{"N", "W.hc"}``); empty when it does not parse or has no net."""
    script = _parse(src)
    if script is None:
        return set()
    nets, _, folded = net_figs(script.scenes)
    return nets | folded


def _early(seq: list[tuple[str, str | None, str, str]], schemed: bool) -> set[str]:
    """Ids of the stanzas that come before the net may: ``seq`` is (id, scheme kind, brief, title) in lesson order."""
    early: set[str] = set()
    before: list[str] = []
    for sid, kind, brief, title in seq:
        if (kind in EARLY_KINDS) if schemed else any(t in title for t in EARLY_TITLES):
            early.add(sid)
            continue
        if _UNFOLDS.search(brief) or _UNFOLDS.search(title):
            return early | set(before)
        before.append(sid)
    return early  # no stanza says it unfolds: only the read / idea ones are known to come too early


def _slots(parts: Iterable[Any] | None) -> Iterable[Any]:
    for p in parts or []:
        if hasattr(p, "fig") and hasattr(p, "kind"):
            yield p


def _net_uses(say: Any, nets: set[str], solids: set[str], folded: set[str]) -> list[str]:
    """What a sentence (its words and its action lines) shows or says of the net, as written in the script."""
    out: list[str] = []
    slots = list(_slots(say.parts))
    for act in say.actions:
        for ref in act.refs:
            if ref.head in nets or (ref.head in solids and ref.path[:1] == ("net",)):
                out.append(str(ref))
        slots += _slots(act.text)
        slots += _slots(act.gloss)
        for row in act.rows or []:
            for cell in row:
                slots += _slots(cell)
    for sl in slots:
        if sl.fig in nets or f"{sl.fig}.{sl.name}" in folded:
            out.append(str(sl))
    return list(dict.fromkeys(out))


def early_net(script: Any, kinds: Mapping[str, str] | None = None,
              order: Iterable[tuple[str, str, str]] | None = None) -> list[tuple[int, str]]:
    """``(line, diagnostic)`` of every sentence that uses the net before the stanza that unfolds (see the module doc).
    ``order``: (id, kind, brief) of the scheme's parts, so a unit checked before the unfolding stanza is written still
    knows where that stanza is; without it the script's own stanzas (titles, briefs) decide."""
    nets, solids, folded = net_figs(script.scenes)
    if not nets:
        return []
    titles = {st.id: st.title or "" for st in script.stanzas}
    if order is not None:
        seq = [(sid, kind, brief or "", titles.get(sid, "")) for sid, kind, brief in order]
    else:
        seq = [(st.id, (kinds or {}).get(st.id), st.brief or "", st.title or "") for st in script.stanzas]
    early = _early(seq, bool(kinds) or order is not None)
    out: list[tuple[int, str]] = []
    for st in script.stanzas:
        if st.id not in early:
            continue
        for say in st.says:
            uses = _net_uses(say, nets, solids, folded)
            if uses:
                out.append((say.line, f"第{say.line}行 {TAG} 展开图出现得太早：「{st.title}」这一段用了展开图（{'、'.join(uses)}）。"
                                      "展开图、它上面的点线角和算出的量（还有画展开图用到的量）只在讲把侧面展开的那一段出现："
                                      "它们常常要用那个选项才给的条件（比如「当 AB=AE 时」定出的高）。审题段只点出这个选项问什么，"
                                      "思路段只说方法（「要把侧面展开成平面图」可以说），都不 show / mark 展开图、不说展开图里的数"))
    return out


# ---------------------------------------------------------------- script lines


def _parse(src: str) -> Any:
    try:
        import boardscript

        return boardscript.parse(src)
    except Exception:  # noqa: BLE001 - the check must never crash prep
        return None


def utt_lines(src: str, lesson: Any, script: Any = None) -> dict[str, int]:
    """Script line of the ``>`` sentence of every stanza / qa utterance of ``lesson`` compiled from ``src`` (``b3.u4``
    → 61). Utterances the script did not write (the reading stanza ``b0``) are absent; so is everything when the
    script does not parse."""
    script = script if script is not None else _parse(src)
    if script is None:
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
            hedge = hedged_verdict(utt.say)
            if hedge:
                out.append((line, f"第{line}行 {TAG} 留余地：这一句判断选项对错，却说「{hedge}」。判断要给出决定性的理由："
                                  "说「错」就给出矛盾（假设它成立，推出和已知条件矛盾的结论，比如三角形里斜边比直角边还短）"
                                  "或者一个具体的反例（取哪个值、哪个位置时它不成立）；说「对」就给出证明。不说「不一定」"
                                  "「可能」「推不出」「无法确定」这类留余地的话"))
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


# ---------------------------------------------------------------- across stanzas (a warning, never an error)


def _cross_key(clause: str) -> str:
    """A clause as the cross-stanza check compares it: letters, digits and CJK only (symbols read out), a trailing
    particle dropped, so 「AB 垂直于 PCD 了」 and 「AB垂直于PCD」 match."""
    return _TAIL.sub("", _plain(clause))


def _sums_up(stanza: Any, kinds: Mapping[str, str]) -> bool:
    if kinds:
        return kinds.get(stanza.id) in RECAP_KINDS
    return any(t in (stanza.title or "") for t in RECAP_TITLES)


def cross_repeats(lesson: Any, lines: Mapping[str, int],
                  kinds: Mapping[str, str] | None = None) -> list[tuple[int, str, str, str]]:
    """``(line, stanza, first stanza, clause)`` of every sentence that says again what an earlier stanza said
    (docs/PREP-HARNESS.md §3, §9 phase 4): clauses of at least ``CROSS_MIN`` letters / digits / CJK (``_cross_key``:
    symbols read out, a trailing particle dropped) that an earlier stanza said, either ``CROSS_CLAUSES`` of them in the
    sentence or covering ``CROSS_SHARE`` of its clauses. One clause taken up again while the sentence goes on to
    something new (「水有两对孤电子对，挤得更厉害，键角只有一百零五度」 after the stanza that said it) is how a lesson
    reasons, not a repeat. Compared on the compiled sentences (slots expanded). Left alone: the summary stanza (scheme
    kind ``recap``; without a scheme a title with 小结 / 总结 / 回顾), which restates the conclusions on purpose; the qa
    branches (each is an alternative answer, never heard after the stanzas in order); utterances without a script line
    (``b0``). ``clause`` is the first repeated one."""
    kinds = kinds or {}
    first: dict[str, str] = {}
    out: list[tuple[int, str, str, str]] = []
    for st in lesson.stanzas:
        recap = _sums_up(st, kinds)
        own: dict[str, str] = {}
        for utt in st.utts:
            line = lines.get(utt.id)
            if line is None:
                continue
            clauses = [(c, _cross_key(c)) for c in _clauses(utt.say)]
            size = sum(len(k) for _, k in clauses) or 1
            again = [(c, k) for c, k in clauses if len(k) >= CROSS_MIN and k in first and k not in own]
            if again and not recap and (len(again) >= CROSS_CLAUSES or sum(len(k) for _, k in again) / size >= CROSS_SHARE):
                out.append((line, st.id, first[again[0][1]], again[0][0]))
            for _, k in clauses:
                if len(k) >= CROSS_MIN:
                    own.setdefault(k, st.id)
        for key, sid in own.items():
            first.setdefault(key, sid)
    return out


def cross_stanza_repeats(src: str, lesson: Any, kinds: Mapping[str, str] | None = None) -> list[str]:
    """``cross_repeats`` of ``lesson`` compiled from ``src`` as ``第N行 [讲法] 跨段重复`` warnings (recorded in meta.json
    as counts, never sent to a repair round, never a failure: §10 item 4 decides that after the data)."""
    script = _parse(src)
    if script is None:
        return []
    lines = utt_lines(src, lesson, script)
    return [f"第{line}行 {TAG} 跨段重复：{sid} 又说了「{clause}」，{first} 已经说过"
            for line, sid, first, clause in cross_repeats(lesson, lines, kinds)]


def check_teaching(src: str, lesson: Any, kinds: Mapping[str, str] | None = None,
                   order: Iterable[tuple[str, str, str]] | None = None) -> list[str]:
    """``teaching_problems`` of ``lesson`` compiled from ``src``, and ``early_net`` of the script. ``order``: the
    scheme's parts as (id, kind, brief), when there is a scheme."""
    script = _parse(src)
    if script is None:
        return []
    lines = utt_lines(src, lesson, script)
    found = [(int(d[1:d.index("行")]), d) for d in teaching_problems(lesson, lines, kinds)] if lines else []
    found += early_net(script, kinds, order)
    return [d for _, d in sorted(found, key=lambda x: x[0])]


__all__ = ["EARLY_KINDS", "HAND_WAVE", "HEDGES", "TAG", "check_teaching", "early_net", "hand_wave", "hedged_verdict",
           "net_figs", "net_keys", "problem_text", "repeated_clause", "teaching_problems", "utt_lines", "verbatim",
           "writes_equation"]
