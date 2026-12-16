"""Polls: the tutor asks and waits (v0.6, docs/V05-ARCH.md §3.4, §3.5; contracts: docs/handoff/V06-A.md §2).

``compile_polls`` is called by ``compiler._Compiler.run`` once every stanza and qa branch is compiled. Each
``poll`` block becomes a ``contracts.Poll``: its four sentence groups are compiled like any other sentences
(section kind ``poll``, utterance ids ``poll.<id>.<ask|right|hint|reveal>.u<n>``), the answer goes into
``Poll.key`` (server only) and a choice poll gets its card op ``OpPoll`` as the first op of its first question
sentence. The rules (errors in a model-written lesson, as everything else the compiler reports):

* **P1** the expected answer is a value slot of a number / set / interval fact, or (general tier) a literal equal
  to a fact or to the value of an ``ok`` claim of the lesson; a fact that is open (its dual reading differed) is
  never an expected answer.
* **P2** the question (``>``) and the hint (``-``) never state the expected value (the slot, or an equal number in
  any spelling: 29, 二十九, ``\\frac{2}{5}``, 五分之二 …); the reveal (``=``) does (a choice poll: the value or the
  right option's letter).
* **P3** the expected value is not stated anywhere a student sees before the question: the narration and board
  of every stanza up to and including the ``after`` stanza, the ``aim``, and the titles and briefs of all stanzas
  (the scheme rail shows them from the start).
* **P4** (choice) 2–4 options, all slots (general tier: or values the compiler can read exactly); exactly one equals
  the expected value, the others differ pairwise; every wrong option has ``why=``, with no number in it; the right
  one has none.
* ``after`` names a stanza; 1–4 polls a lesson (at most 4; the lower bound only binds through the scheme); with a
  scheme, every scheme part with a ``poll`` has exactly one poll after it (same kind, same expected slot) and a
  poll follows its stanza directly in the file (revision 11: a streamed lesson pushes them together).

Values are compared without symbolic algebra (the compiler does no mathematics): two facts are equal when the
kernel wrote the same exact form, a literal is read only when it is a rational number.

``trim_answers`` is the export the server applies at every exit towards a page (``GET /api/lessons/{id}``, the
speed packages, SSE): it drops ``key``, ``right`` and ``reveal`` of every poll. ``answer_leaks`` checks a page copy.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from contracts import Lesson, LessonScheme, Poll, PollValue

from . import general as gen
from .nodes import Cue, PollBlock, Say, Script, Section, Slot, slot_form

if TYPE_CHECKING:
    from .compiler import _Compiler

POLL_MAX = 4
WAIT_S = 30  # seconds when the script writes no wait=
GROUPS = ("ask", "right", "hint", "reveal")
GROUP_ZH = {"ask": "问题句（>）", "right": "答对句（+）", "hint": "提示句（-）", "reveal": "揭晓句（=）"}
# fact kinds a student can answer with a value (P1): one number, a finite set, an interval (union)
VALUE_KINDS = frozenset({"length", "angle", "scalar", "area", "volume", "count", "oxstate", "bondangle",
                         "set", "interval", "points"})
FREE = frozenset({"0", "1"})  # an expected 0 or 1 is not looked for among the plain numbers of a formula
_FAR = 10 ** 9  # a poll comes after every sentence of its stanza
_RATIONAL = (re.compile(r"(-?)(\d+(?:\.\d+)?)"), re.compile(r"(-?)\\[dt]?frac\{(\d+)\}\{(\d+)\}"),
             re.compile(r"(-?)(\d+)/(\d+)"))
_SPACES = re.compile(r"\\left|\\right|\\[,;:! ]|\s+")


# ---------------------------------------------------------------- values


@dataclass
class Value:
    """An expected answer or an option, as the compiler knows it."""

    pv: PollValue
    key: str | None  # "W.a10" when the value is a fact (a slot, or a literal equal to one)
    num: str | None  # numval of the value when it is one rational number ("29", "-1", "2/5"); else None
    norm: str  # normalised LaTeX (``_norm``)
    line: int
    literal: bool = False  # a general-tier literal equal to no fact: P1 wants an ok claim with this value

    def same(self, other: "Value") -> bool:
        if self.key is not None and self.key == other.key and self.pv.deg == other.pv.deg:
            return True
        if self.num is not None or other.num is not None:
            return self.num == other.num
        return _squash(self.pv.exact) == _squash(other.pv.exact) and self.pv.deg == other.pv.deg


def _squash(s: str) -> str:
    return "".join(s.split())


def _norm(tex: str) -> str:
    """LaTeX without spacing commands, ``\\left`` / ``\\right`` and white space, ``\\dfrac`` / ``\\tfrac`` as ``\\frac``."""
    tex = unicodedata.normalize("NFKC", tex or "")
    return _SPACES.sub("", tex.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac"))


def _numval(exact: str) -> str | None:
    try:
        return str(Fraction(exact.replace(" ", "")))
    except (ValueError, ZeroDivisionError):
        return None


def _unbrace(s: str) -> str:
    return s[1:-1] if len(s) > 1 and s[0] == "{" and s[-1] == "}" else s


def rational(tex: str) -> Fraction | None:
    """The value of a literal that is one rational number (``29``, ``-1``, ``0.82``, ``\\frac{2}{5}``, ``-3/4``)."""
    s = _unbrace(_norm(tex))
    for rx in _RATIONAL:
        m = rx.fullmatch(s)
        if m is None:
            continue
        minus, *nums = m.groups()
        try:
            v = Fraction(nums[0]) if len(nums) == 1 else Fraction(int(nums[0]), int(nums[1]))
        except (ValueError, ZeroDivisionError):
            return None
        return -v if minus else v
    return None


_ZH_DIGITS = "零一二三四五六七八九"


def _zh_int(n: int) -> str:
    """Reading of a non-negative integer below 10^8 (二十九, 一百零五, 一万二千)."""
    if n < 10:
        return _ZH_DIGITS[n]
    if n < 20:
        return "十" + (_ZH_DIGITS[n - 10] if n > 10 else "")

    def four(k: int, lead: bool) -> str:
        out, zero = "", False
        for value, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
            d = k // value % 10
            if d == 0:
                zero = bool(out) or lead
                continue
            if zero:
                out += "零"
                zero = False
            out += _ZH_DIGITS[d] + unit
        return out

    if n < 10000:
        return four(n, False)
    hi, lo = divmod(n, 10000)
    return four(hi, False) + "万" + (("零" if lo < 1000 else "") + four(lo, False) if lo else "")


def zh_reading(tex: str) -> str:
    """Chinese reading of a rational literal (负二十九, 三分之二, 零点八二), for ``PollValue.spoken``."""
    s = _unbrace(_norm(tex))
    neg = s.startswith("-")
    s = s.lstrip("-")
    if re.fullmatch(r"\d+\.\d+", s):
        whole, frac = s.split(".")
        out = _zh_int(int(whole)) + "点" + "".join(_ZH_DIGITS[int(d)] for d in frac)
    else:
        v = abs(rational(tex) or Fraction(0))
        out = _zh_int(v.numerator) if v.denominator == 1 else f"{_zh_int(v.denominator)}分之{_zh_int(v.numerator)}"
    return ("负" if neg else "") + out


def _fact_value(c: "_Compiler", slot: Slot, line: int, what: str) -> Value | None:
    fig = c._figctx(slot.fig, line)
    if fig is None:
        return None
    fact = fig.result.facts.get(slot.name)
    if fact is None:
        c.err(line, 1, f"事实 {slot.fig}.{slot.name} 不存在；可用的事实：{'、'.join(fig.result.facts) or '无'}")
        return None
    fig.used.add(slot.name)
    if fact.kind not in VALUE_KINDS:
        c.err(line, None, f"[规则P1] {what} {slot} 是 {fact.kind}，不是一个值：期望答案和选项要是数、有限集合或区间")
        return None
    form, deg = slot_form(fact, slot.fmt)
    if form is None:
        c.err(line, 1, f"{slot.fig}.{slot.name} 不是角（{fact.kind}），不能用 :deg")
        return None
    pv = PollValue(kind=fact.kind, exact=form.exact, latex=form.latex, spoken=form.spoken, deg=deg)
    num = _numval(form.exact) if fact.kind not in ("set", "interval", "points") else None
    return Value(pv, f"{slot.fig}.{slot.name}", num, _norm(form.latex), line)


def _literal_value(c: "_Compiler", tex: str, line: int, what: str) -> Value | None:
    """A literal ``$…$`` (general tier): a fact with the same value if there is one, else a rational number."""
    n, r = _norm(tex), rational(tex)
    for name, fig in c.figs.items():
        for fname, fact in fig.result.facts.items():
            if fact.kind not in VALUE_KINDS:
                continue
            for form, deg in ((fact, False), (fact.deg, True)):
                if form is None:
                    continue
                num = _numval(form.exact) if fact.kind not in ("set", "interval", "points") else None
                if _norm(form.latex) == n or (r is not None and num is not None and num == str(r)):
                    pv = PollValue(kind=fact.kind, exact=form.exact, latex=form.latex, spoken=form.spoken, deg=deg)
                    return Value(pv, f"{name}.{fname}", num, _norm(form.latex), line)
    if r is None:
        c.err(line, None, f"[规则P1] {what} ${tex}$ 读不出精确值：字面值只能是有理数（如 29、-1、\\frac{{2}}{{5}}）；"
                          "其余的值写进 calc，用槽位 {=W.x}")
        return None
    pv = PollValue(kind="scalar", exact=str(r), latex=tex, spoken=zh_reading(tex))
    return Value(pv, None, str(r), n, line, literal=True)


def _value(c: "_Compiler", v: Slot | str, line: int, what: str, rule: str) -> Value | None:
    if isinstance(v, Slot):
        got = _fact_value(c, v, line, what)
    elif not c.general:
        c.err(line, None, f"[规则{rule}] 精确档的{what}要写槽位 {{=F.x}}（内核算出的值），不能写字面值 ${v}$")
        return None
    else:
        got = _literal_value(c, v, line, what)
    if got is not None and got.key is not None and c.general:
        fig_name, _, fname = got.key.partition(".")
        fig = c.figs[fig_name]
        fact = fig.result.facts[fname]
        answer = c.scheme.answer if c.scheme is not None else None
        if fact.vet == "open" or (getattr(fig.result.fig, "dual", None) in ("differ", "skipped") and got.key == answer):
            c.err(line, None, f"[规则P1] {what} {got.key} 没有被独立确认（两次理解题目的答案不一致，显示为「未核验」）："
                              "判错一个算对了的学生比不问更糟，换一个已核验的量来问")
            return None
    return got


# ---------------------------------------------------------------- where a value is stated


def _hit_text(v: Value, text: str) -> str | None:
    """Spelling of ``v`` in prose (narration, a text run, a title), or None."""
    if not text:
        return None
    from .compiler import fold_numerals  # (compiler imports this module)

    text = fold_numerals(text)  # FIX6 #10: 负壹 is 负一 (the reading must keep its minus)
    if v.num is not None:
        for word, val in gen.GeneralTier.spoken_values(text)[0]:
            if val == v.num:
                return word
        return None
    if len(v.pv.spoken) >= 3 and v.pv.spoken in text:
        return v.pv.spoken
    if len(v.norm) >= 3 and v.norm in _norm(text):
        return v.pv.latex
    return None


def _hit_tex(v: Value, tex: str) -> str | None:
    """Spelling of ``v`` in a formula, or None: the value as a signed whole (``-1``, ``\\frac{2}{5}``), or the
    value's LaTeX (sets, intervals, irrational numbers)."""
    if not tex:
        return None
    if v.num is not None:
        if v.num in FREE:
            return None
        return next((val for val in gen._ordered_numbers(tex) if val == v.num), None)
    if len(v.norm) >= 2 and v.norm in _norm(tex):
        return v.pv.latex
    return None


def _runs_hit(v: Value, runs: Iterable[Any]) -> str | None:
    for r in runs or []:
        t, s = (r["t"], r["s"]) if isinstance(r, dict) else (r.t, r.s)
        hit = _hit_tex(v, s) if t == "math" else _hit_text(v, s)
        if hit:
            return hit
    return None


def _op_hit(c: "_Compiler", v: Value, op: dict) -> str | None:
    k = op.get("k")
    if k == "poll":  # the card the compiler made: it shows every option by design
        return None
    if k in ("text", "line.mark"):
        return _runs_hit(v, [*(op.get("runs") or []), *(op.get("gloss") or [])])
    if k == "math" or k == "fig.meas":
        return _hit_tex(v, op.get("tex", ""))
    if k == "swap":
        return _runs_hit(v, op.get("runs") or []) or _hit_tex(v, op.get("tex") or "")
    if k == "tab":
        return next((h for row in op.get("rows") or [] for cell in row if (h := _runs_hit(v, cell))), None)
    fig = c.figs.get(op.get("fig", ""))
    if fig is None:
        return None
    if k == "fig.grid":
        table = fig.result.fig.tables.get(op.get("table", ""))
        if table is None:
            return None
        for r, col in op.get("cells") or []:
            if (h := _runs_hit(v, table.rows[r].cells[col])):
                return h
        return None
    if k == "fig.show" and fig.kind == "line1d":
        f = fig.result.fig
        for ent in op.get("ents") or []:
            texts = [f.pts[ent].tex] if ent in f.pts else []
            if ent.startswith("set(") and ent[4:-1] in f.sets:
                texts = [t for seg in f.sets[ent[4:-1]] for t in (seg.lo_tex, seg.hi_tex) if t]
            if (h := next((x for t in texts if (x := _hit_tex(v, t))), None)):
                return h
    return None


def utt_hit(c: "_Compiler", v: Value, utt: dict) -> str | None:
    """Where a compiled sentence states ``v``: in what it says, or on the board it writes."""
    return _hit_text(v, utt.get("say", "")) or next((h for op in utt.get("ops") or [] if (h := _op_hit(c, v, op))), None)


# ---------------------------------------------------------------- compiling


def _stem(c: "_Compiler", say: Say) -> list[dict]:
    """The card's question: the first question sentence, value slots as formulas (nothing is reported here)."""
    runs: list[dict] = []

    def add(t: str, s: str) -> None:
        if not s:
            return
        if runs and runs[-1]["t"] == t:
            runs[-1]["s"] += s
        else:
            runs.append({"t": t, "s": s})

    for part in say.parts:
        if isinstance(part, Cue):
            continue
        if isinstance(part, Slot):
            fig = c.figs.get(part.fig)
            if fig is None:
                continue
            if part.kind == "=":
                fact = fig.result.facts.get(part.name)
                if fact is not None:
                    add("math", (slot_form(fact, part.fmt)[0] or fact).latex)
            elif (proof := fig.result.proofs.get(part.name)) is not None and proof.status == "proved":
                for i, seg in enumerate(proof.board.split("$")):
                    add("math" if i % 2 else "text", seg)
            continue
        for i, seg in enumerate(part.split("$")):
            add("math" if i % 2 else "text", seg)
    if runs and runs[0]["t"] == "text":
        runs[0]["s"] = runs[0]["s"].lstrip()
    return [r for r in runs if r["s"]]


def _has_number(text: str) -> bool:
    return any(val not in FREE for _, val in gen.GeneralTier.spoken_values(text)[0])


def _say_line(c: "_Compiler", sec_index: int, utt_index: int) -> int:
    says = c.script.stanzas[sec_index].says
    return says[utt_index].line if utt_index < len(says) else c.script.stanzas[sec_index].line


def _p3(c: "_Compiler", pb: PollBlock, v: Value, stanzas: list[dict], upto: int) -> None:
    """P3: nothing a student sees before the question states the expected value."""
    s = c.script
    heads = [(s.aim_line or s.line, "aim", s.aim or "")]
    heads += [(st.line, f"stanza {st.id} 的标题", st.title) for st in s.stanzas]
    heads += [(st.brief_line or st.line, f"stanza {st.id} 的 brief", st.brief or "") for st in s.stanzas]
    for line, where, text in heads:
        if (hit := _hit_text(v, text)):
            c.err(pb.line, None, f"[规则P3] poll {pb.id} 的期望答案「{hit}」写在{where}里（第{line}行），"
                                 "课纲侧栏一开始就显示它：提问之前不能先给出答案")
            return
    for i, st in enumerate(stanzas[:upto + 1]):
        for j, utt in enumerate(st["utts"]):
            if (hit := utt_hit(c, v, utt)):
                c.err(pb.line, None, f"[规则P3] poll {pb.id} 跟在 stanza {pb.after} 后面，可期望答案「{hit}」在提问之前"
                                     f"就已经出现了（第{_say_line(c, i, j)}行，stanza {st['id']}）：要么把 poll 提前，"
                                     "要么把说出答案的那几句挪到 poll 后面的段里")
                return


def _p2(c: "_Compiler", pb: PollBlock, v: Value, groups: dict[str, list[dict]], letter: str | None) -> None:
    for group in ("ask", "hint"):
        for say, utt in zip(getattr(pb, group), groups[group]):
            if (hit := utt_hit(c, v, utt)):
                c.err(say.line, None, f"[规则P2] poll {pb.id} 的{GROUP_ZH[group]}说出了期望答案「{hit}」："
                                      "问题和提示里不能有答案（也不能有和它相等的数）")
    reveal = list(zip(pb.reveal, groups["reveal"]))
    if not reveal:
        return
    said = any(utt_hit(c, v, utt) for _, utt in reveal)
    if not said and letter is not None:
        said = any(re.search(rf"(?<![A-Za-z]){letter}(?![A-Za-z])", unicodedata.normalize("NFKC", utt["say"]))
                   for _, utt in reveal)
    if not said:
        need = f"期望答案（{v.pv.latex}）或对的选项 {letter}" if letter else f"期望答案（{v.pv.latex}，写槽位最稳）"
        c.err(pb.reveal[0].line, None, f"[规则P2] poll {pb.id} 的{GROUP_ZH['reveal']}要说出{need}")


def _choice(c: "_Compiler", pb: PollBlock, expect: Value | None) -> tuple[Value, str, list[tuple[str, Value]], dict[str, str]] | None:
    """P4. Returns (expected value, right letter, [(letter, value)], why by letter) or None."""
    n0 = len([d for d in c.diags if d.severity == "error"])
    opts: list[tuple[str, Value]] = []
    for opt in pb.opts:
        got = _value(c, opt.value, opt.line, f"选项 {opt.letter}", "P4") if opt.value != "?" else None
        if got is not None:
            opts.append((opt.letter, got))
    if len(pb.opts) < 2 or len(pb.opts) > 4:
        c.err(pb.line, None, f"[规则P4] choice 要有 2 到 4 个选项，poll {pb.id} 有 {len(pb.opts)} 个")
    if len(opts) != len(pb.opts):
        return None
    for i, (la, va) in enumerate(opts):
        for lb, vb in opts[i + 1:]:
            if va.same(vb):
                c.err(pb.opts[i].line, None, f"[规则P4] poll {pb.id} 的选项 {la} 和 {lb} 是同一个值（{va.pv.latex}）：选项要两两不同")
    if expect is None:
        plain = [opt for opt in pb.opts if opt.why is None]
        scheme_part = next((p for p in (c.scheme.parts if c.scheme else []) if p.id == pb.after), None)
        if len(plain) == 1:
            expect = dict(opts)[plain[0].letter]
        elif scheme_part is not None and scheme_part.poll is not None:
            fig, _, name = scheme_part.poll.expect.partition(".")
            expect = _value(c, Slot("=", fig, name), pb.line, "期望答案", "P1")
        else:
            c.err(pb.line, None, f"[规则P4] poll {pb.id} 看不出哪个选项是对的：写 expect=，或者只让对的那个选项不带 why=")
            return None
        if expect is None:
            return None
    right = [(letter, v) for letter, v in opts if v.same(expect)]
    if len(right) != 1:
        what = "没有一个选项等于期望答案" if not right else f"有 {len(right)} 个选项都等于期望答案（{'、'.join(l for l, _ in right)}）"
        c.err(pb.line, None, f"[规则P4] poll {pb.id} {what}（{expect.pv.latex}）：恰好一个选项是对的")
        return None
    letter = right[0][0]
    why: dict[str, str] = {}
    for opt in pb.opts:
        if opt.letter == letter:
            if opt.why is not None:
                c.err(opt.line, None, f"[规则P4] 选项 {letter} 是对的，不要写 why=（why= 写错项代表的错误）")
            continue
        if opt.why is None:
            c.err(opt.line, None, f"[规则P4] 选项 {opt.letter} 是错项，要写 why=<这个错项代表的错误>，判错后讲解用")
        elif _has_number(opt.why):
            c.err(opt.line, None, f"[规则P4] 选项 {opt.letter} 的 why= 里不能有数（「{opt.why}」）：只说错在哪一步")
        else:
            why[opt.letter] = opt.why
    if len([d for d in c.diags if d.severity == "error"]) > n0:
        return None
    return expect, letter, opts, why


def compile_polls(c: "_Compiler", stanzas: list[dict]) -> list[dict]:
    """Every poll of the script as a ``Poll`` dict (server copy), in the order of their ``after`` stanzas. Errors
    go to ``c``. ``stanzas`` are the compiled stanzas (P3 reads them)."""
    s = c.script
    if not s.polls:
        _scheme_rules(c, [])
        return []
    ids = [st.id for st in s.stanzas]
    if not c.partial and len(s.polls) > POLL_MAX:
        c.err(s.polls[POLL_MAX].line, None, f"[规则P] 一课最多 {POLL_MAX} 个 poll，这里写了 {len(s.polls)} 个")
    base = len(s.stanzas) + len(s.qas)
    order = sorted(enumerate(s.polls), key=lambda ip: (ids.index(ip[1].after) if ip[1].after in ids else len(ids), ip[0]))
    out: list[dict] = []
    for k, (_, pb) in enumerate(order):
        if pb.after not in ids:
            c.err(pb.line, None, f"[规则P] poll {pb.id} 的 after={pb.after} 不是任何 stanza；"
                                 f"有：{' '.join(ids) or '（无）'}")
            continue
        upto = ids.index(pb.after)
        n0 = len([d for d in c.diags if d.severity == "error"])
        groups: dict[str, list[dict]] = {}
        ask_index = base + 4 * k
        for g, group in enumerate(GROUPS):
            index = ask_index + g
            c.poll_scope[index] = (upto, ask_index)
            sec = Section(kind="poll", id=f"{pb.id}.{group}", line=pb.line, says=getattr(pb, group))
            groups[group] = c._utts(sec, f"poll.{pb.id}.{group}", index)
        if pb.kind == "open":
            expect = _value(c, pb.expect, pb.line, "期望答案", "P1") if pb.expect is not None else None
            if expect is None:
                continue
            letter, opts, why = None, [], {}
        else:
            given = _value(c, pb.expect, pb.line, "期望答案", "P1") if pb.expect is not None else None
            if pb.expect is not None and given is None:
                continue
            got = _choice(c, pb, given)
            if got is None:
                continue
            expect, letter, opts, why = got
        if expect.literal:
            c.poll_literals.append((expect, pb.id, pb.line))
        _p2(c, pb, expect, groups, letter)
        _p3(c, pb, expect, stanzas, upto)
        key: dict[str, Any] = {"expect": expect.pv}
        if expect.key is not None:
            key["slot"] = expect.key
        page_opts = []
        if pb.kind == "choice":
            key.update(letter=letter, opts={la: v.pv for la, v in opts}, why=why)
            page_opts = [{"letter": la, "tex": v.pv.latex, "spoken": v.pv.spoken} for la, v in opts]
            first = groups["ask"][0] if groups["ask"] else None
            if first is not None:
                card = {"id": "", "at": 0, "t": 0, "dur": 0, "k": "poll", "poll": pb.id,
                        "stem": _stem(c, pb.ask[0]), "opts": page_opts}
                first["ops"].insert(0, card)
                for n, op in enumerate(first["ops"], 1):
                    op["id"] = f"{first['id']}.{n}"
        if len([d for d in c.diags if d.severity == "error"]) > n0:
            continue
        poll = {"id": pb.id, "after": pb.after, "kind": pb.kind, "wait_ms": (pb.wait or WAIT_S) * 1000,
                "ask": groups["ask"], "hint": groups["hint"], "right": groups["right"], "reveal": groups["reveal"],
                "key": key}
        if page_opts:
            poll["opts"] = page_opts
        out.append(poll)
    _scheme_rules(c, out)
    return out


def finish(c: "_Compiler") -> None:
    """After vetting (general tier): a literal expected answer must be the value of an ok claim (P1)."""
    if not c.poll_literals:
        return
    ok: set[str] = set()
    for rec in (c.gen.recs if c.gen is not None else []):
        if rec.state == "ok" and rec.verdict is not None:
            ok |= {v for x in rec.verdict.sides if (v := _numval(x)) is not None}
    for v, pid, line in c.poll_literals:
        if v.num not in ok:
            c.err(line, None, f"[规则P1] poll {pid} 的期望答案 ${v.pv.latex}$ 不是任何核验通过的式子的值：写成槽位 {{=W.x}}，"
                              "或者在揭晓句、后面的段里写出核验通过、等于它的式子")


def _scheme_rules(c: "_Compiler", polls: list[dict]) -> None:
    """With a scheme (a model-written lesson): polls and scheme parts correspond one to one, and a poll is written
    right after its stanza (revision 11)."""
    if c.scheme is None:
        return
    s = c.script
    parts = {p.id: p for p in c.scheme.parts}
    lines = {pb.id: pb.line for pb in s.polls}
    seen: dict[str, str] = {}
    starts = sorted([st.line for st in s.stanzas] + [qa.line for qa in s.qas])
    for pb in s.polls:
        st = next((x for x in s.stanzas if x.id == pb.after), None)
        if st is None:
            continue
        nxt = next((ln for ln in starts if ln > st.line), None)
        between = [x for x in s.polls if x is not pb and st.line < x.line < pb.line]
        if pb.line < st.line or (nxt is not None and pb.line > nxt) or any(x.after != pb.after for x in between):
            c.err(pb.line, None, f"[规则P] poll {pb.id} 要紧跟在 stanza {pb.after} 后面写（这一段讲完就问，"
                                 "边备边播时它和这一段一起推出）")
    for poll in polls:
        part = parts.get(poll["after"])
        line = lines[poll["id"]]
        if part is None:
            continue
        if part.poll is None:
            c.err(line, None, f"[规则P] 课纲里 {part.id} 段后面没有提问：删掉 poll {poll['id']}，或者按课纲写")
            continue
        if poll["after"] in seen:
            c.err(line, None, f"[规则P] 课纲里 {part.id} 段后面只问一次，已经有 poll {seen[poll['after']]}")
            continue
        seen[poll["after"]] = poll["id"]
        if part.poll.kind != poll["kind"]:
            c.err(line, None, f"[规则P] poll {poll['id']} 是 {poll['kind']}，课纲里 {part.id} 段的提问是 {part.poll.kind}")
        slot = poll["key"].get("slot")
        if slot != part.poll.expect:
            c.err(line, None, f"[规则P] poll {poll['id']} 问的是 {slot or poll['key']['expect'].latex}，"
                              f"课纲里 {part.id} 段要问的是 {part.poll.expect}")
    if c.partial:
        return
    present = {st.id for st in s.stanzas}
    written = {pb.after for pb in s.polls}
    for p in c.scheme.parts:
        if p.poll is not None and p.id in present and p.id not in written:
            st = next(x for x in s.stanzas if x.id == p.id)
            c.err(st.line, None, f"[规则P] 课纲要求 {p.id} 段讲完后提问（{p.poll.kind}，期望 {p.poll.expect}），"
                                 f"在 stanza {p.id} 后面紧接着写 poll 块")


def scheme_prefix(scheme: LessonScheme, stanza_ids: list[str]) -> LessonScheme:
    """For a partial compile: the scheme cut to the stanzas written so far, when they are its first parts."""
    want = [p.id for p in scheme.parts]
    if want[:len(stanza_ids)] != stanza_ids:
        return scheme
    return scheme.model_copy(update={"parts": scheme.parts[:len(stanza_ids)]})


def drop_polls(script: Script, ids: Iterable[str]) -> Script:
    """The script without the named polls (a streamed lesson drops a poll that does not compile, ``poll_dropped``).
    Pass the scheme through ``scheme_without_polls`` too, or the scheme rules ask for the poll again."""
    gone = set(ids)
    return replace(script, polls=[pb for pb in script.polls if pb.id not in gone])


def scheme_without_polls(scheme: LessonScheme, after: Iterable[str]) -> LessonScheme:
    """The scheme with ``poll = null`` on the named parts."""
    gone = set(after)
    return scheme.model_copy(update={"parts": [p.model_copy(update={"poll": None}) if p.id in gone else p
                                               for p in scheme.parts]})


# ---------------------------------------------------------------- the page copy


def trim_poll(poll: Poll) -> Poll:
    """A poll as a page may see it: no ``key``, no ``right`` / ``reveal`` sentences (revision 10)."""
    return poll.model_copy(update={"key": None, "right": [], "reveal": []}, deep=True)


def trim_answers(lesson: Lesson, closed: Iterable[str] = ()) -> Lesson:
    """The lesson every exit towards a page gives (``GET /api/lessons/{id}``, ``…/speed/{x}``, SSE
    ``LessonState.lesson`` and ``stanza.ready.lesson``): each poll without its answer and its right / reveal
    sentences. The server keeps the full lesson; the trimmed one still validates as ``Lesson``.

    FIX6 #4: the copy is also trimmed for every poll with a key that is not in ``closed`` (the polls a session
    has finished; none for a plain GET or SSE): a figure label (``tex``, a table cell …) that states such a poll's
    expected value is blanked, an option of another poll that states it is blanked (also on that poll's card op),
    and a qa branch is cut before its first sentence that states it (or names a choice poll's right option); a
    branch with nothing left is left out. A session lets its page fetch the copy again with its closed polls
    (``GET /api/lessons/{id}?session=…``), which brings the labels and options back. The narration of the stanzas
    after a poll is not trimmed: it is the lesson itself (P3 only covers what comes before the question)."""
    if not lesson.polls:
        return lesson
    page = lesson.model_copy(update={"polls": [trim_poll(p) for p in lesson.polls]}, deep=True)
    pending = [p for p in lesson.polls if p.key is not None and p.id not in set(closed)]
    return trim_pending(page, pending) if pending else page


_FIG_KEEP = frozenset({"kind", "on", "dir", "key", "id", "fn", "name", "t", "role", "style", "color", "of", "at"})


def _trim_labels(node: Any, values: list[Value], key: str | None = None) -> Any:
    """``node`` (a figure's JSON) with every label string that states one of ``values`` blanked. A run
    (``{"t": "text", "s": …}``) is read as prose, every other string as LaTeX."""
    if isinstance(node, dict):
        if set(node) >= {"t", "s"} and node.get("t") in ("text", "math") and isinstance(node.get("s"), str):
            hit = any((_hit_text(v, node["s"]) if node["t"] == "text" else _hit_tex(v, node["s"])) for v in values)
            return {**node, "s": ""} if hit else node
        return {k: _trim_labels(v, values, k) for k, v in node.items()}
    if isinstance(node, list):
        return [_trim_labels(v, values, key) for v in node]
    if isinstance(node, str) and key not in _FIG_KEEP and any(_hit_tex(v, node) for v in values):
        return ""
    return node


def _label_hit(node: Any, values: list[Value], key: str | None = None) -> bool:
    """``_trim_labels`` as a test: some label string of ``node`` states one of ``values``."""
    if isinstance(node, dict):
        if set(node) >= {"t", "s"} and node.get("t") in ("text", "math") and isinstance(node.get("s"), str):
            return any((_hit_text(v, node["s"]) if node["t"] == "text" else _hit_tex(v, node["s"])) for v in values)
        return any(_label_hit(v, values, k) for k, v in node.items())
    if isinstance(node, (list, tuple)):
        return any(_label_hit(v, values, key) for v in node)
    return isinstance(node, str) and key not in _FIG_KEEP and any(_hit_tex(v, node) for v in values)


def labels_state(fig: Any, polls: Iterable[Poll]) -> str | None:
    """v1.1 (docs/V11-ARCH.md §5.4): the id of the first of ``polls`` whose expected value a label of ``fig`` states,
    or None. ``fig`` is a figure (or a live figure's additions) as JSON or as a model; the test is the one
    ``trim_pending`` blanks labels by (a run read as prose or LaTeX, every other string but the structural keys as
    LaTeX, so a plane point's ``xtex`` / ``ytex`` and an item's ``label`` count). It only judges, it never rewrites:
    a live answer's figure that states such a value is not sent at all."""
    data = fig.model_dump(mode="json") if hasattr(fig, "model_dump") else fig
    for p in polls:
        if p.key is not None and _label_hit(data, [_value_of(p.key.expect)]):
            return p.id
    return None


def _opt_hit(opt: Mapping[str, Any], values: list[Value]) -> bool:
    return any(_hit_tex(v, opt.get("tex") or "") or _hit_text(v, opt.get("spoken") or "") for v in values)


def utt_states(utt: Mapping[str, Any], poll: Poll) -> str | None:
    """Where a page-side sentence states ``poll``'s answer (its expected value in any spelling, or a choice poll's
    right option by letter / ordinal), or None."""
    if poll.key is None:
        return None
    v = _value_of(poll.key.expect)
    hit = _hit_text(v, utt.get("say", "")) or next(
        (h for op in utt.get("ops") or [] for h in [_page_op_hit(v, op)] if h), None)
    if hit:
        return hit
    texts = [utt.get("say", "")] + ["".join(str(r.get("s", "")) for r in [*(op.get("runs") or []), *(op.get("gloss") or [])]
                                            if isinstance(r, Mapping)) for op in utt.get("ops") or []]
    return next((t for t in texts if t and letter_leak(t, poll)), None)


def trim_pending(page: Lesson, pending: list[Poll]) -> Lesson:
    """The second half of ``trim_answers`` (see there): what states the answer of a ``pending`` poll."""
    data = page.model_dump(mode="json")
    values = {p.id: _value_of(p.key.expect) for p in pending if p.key is not None}
    allv = list(values.values())
    data["figs"] = {name: _trim_labels(fig, allv) for name, fig in (data.get("figs") or {}).items()}
    for p in data.get("polls") or []:
        others = [v for pid, v in values.items() if pid != p.get("id")]
        if not others:
            continue
        blank = {o.get("letter") for o in p.get("opts") or [] if _opt_hit(o, others)}
        if not blank:
            continue
        p["opts"] = [{**o, "tex": "", "spoken": ""} if o.get("letter") in blank else o for o in p["opts"]]
        for u in p.get("ask") or []:
            for op in u.get("ops") or []:
                if op.get("k") == "poll":
                    op["opts"] = [{**o, "tex": "", "spoken": ""} if o.get("letter") in blank else o
                                  for o in op.get("opts") or []]
    qas = []
    for qa in data.get("qas") or []:
        keep = []
        for u in qa.get("utts") or []:
            if any(utt_states(u, p) for p in pending):
                break
            keep.append(u)
        if keep or not qa.get("utts"):
            qas.append({**qa, "utts": keep})
    data["qas"] = qas
    return Lesson.model_validate(data)


_ORD_ZH = "一二三四"


def letter_leak(text: str, poll: Poll) -> bool:
    """FIX6 #9: ``text`` names the right option of a choice poll: its letter (A / Ａ / a) or its ordinal (第一个,
    选项一, 一号) next to a word that picks or approves an option (选, 是, 为, 答案, 正确, 对, 选项). 「A 点在 D 点的
    左边」 names a point, not an option, and passes; 「正确的是 A」「A 对」「选第一个」 do not."""
    key = poll.key
    if poll.kind != "choice" or key is None or not key.letter:
        return False
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))
    letter = key.letter.upper()
    n = "ABCD".find(letter)
    L = f"(?:{letter}|{letter.lower()})"
    pick = r"(?:选择?|是|为|答案|正确|对|应该|应当|就|选项)"
    approve = r"(?:选项|项|对|正确|是对|是正确|才对|没错|是答案)"
    pats = [rf"{pick}{L}(?![A-Za-z])", rf"(?<![A-Za-z]){L}{approve}"]
    if n >= 0:
        o = f"(?:{_ORD_ZH[n]}|{n + 1})"
        pats += [rf"第{o}(?:个|项|种)", rf"选项{o}", rf"(?<![\d一二三四五六七八九十]){o}号(?:选项)?",
                 rf"选{o}(?![\d十百千分点倍])"]
    return any(re.search(p, s) for p in pats)


def _strings(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def _value_of(pv: PollValue) -> Value:
    num = _numval(pv.exact) if pv.kind not in ("set", "interval", "points") else None
    return Value(pv, None, num, _norm(pv.latex), 0)


def answer_leaks(page: Lesson | Mapping[str, Any] | str, server: Lesson, closed: Iterable[str] = ()) -> list[str]:
    """What a page copy gives away (empty: nothing). ``page`` is the lesson JSON a page receives (a ``Lesson``, its
    dump or its text); ``server`` the full lesson. Checked: no poll carries ``key`` / ``right`` / ``reveal``; no
    expected value, option letter mapping, ``why`` text, right / reveal sentence (id, words, audio) appears anywhere;
    and up to each question (the stanzas until its ``after`` and the poll's own question and hint) the expected
    value is not stated in any spelling (digits, Chinese reading, LaTeX). FIX6 #4: for every poll not in ``closed``,
    also nowhere in the figures' labels, the qa branches, or the options, questions and hints of the other polls
    (a choice poll's own card shows every option by design)."""
    if isinstance(page, Lesson):
        data = page.model_dump(mode="json")
    elif isinstance(page, str):
        data = json.loads(page)
    else:
        data = json.loads(json.dumps(page, ensure_ascii=False, default=str))
    out: list[str] = []
    for p in data.get("polls") or []:
        for field in ("key", "right", "reveal"):
            if field in p:
                out.append(f"poll {p.get('id')} carries {field}")
        for opt in p.get("opts") or []:
            extra = set(opt) - {"letter", "tex", "spoken"}
            if extra:
                out.append(f"poll {p.get('id')} option {opt.get('letter')} carries {sorted(extra)}")
    text = json.dumps(data, ensure_ascii=False)
    if '"expect"' in text:
        out.append('the page copy has an "expect" field')
    strings = list(_strings(data))
    poll_strings = list(_strings(data.get("polls") or []))
    stanza_ids = [st.get("id") for st in data.get("stanzas") or []]
    for poll in server.polls:
        mine = next((p for p in data.get("polls") or [] if p.get("id") == poll.id), None)
        upto = stanza_ids.index(poll.after) + 1 if poll.after in stanza_ids else 0
        seen = [u for st in (data.get("stanzas") or [])[:upto] for u in st.get("utts") or []]
        seen += [u for g in ("ask", "hint") for u in ((mine or {}).get(g) or [])]
        before = poll_strings + [s for u in seen for s in _strings(u)]
        for u in [*poll.right, *poll.reveal]:
            # ids and audio names are unique: nowhere; the words: not before the question (a later stanza may
            # well say the same sentence once the answer is out)
            for what, s, where in (("id", u.id, strings), ("audio", u.audio or "", strings), ("words", u.say, before)):
                if s and any(s in x for x in where):
                    out.append(f"poll {poll.id}: the {what} of {u.id} is in the page copy")
        if poll.key is not None:
            for la, why in poll.key.why.items():
                if why and any(why in x for x in strings):
                    out.append(f"poll {poll.id}: the why of option {la} is in the page copy")
            v = _value_of(poll.key.expect)  # (a choice card shows every option: only its stem is read)
            for u in seen:
                hit = _hit_text(v, u.get("say", "")) or next(
                    (h for op in u.get("ops") or [] for h in [_page_op_hit(v, op)] if h), None)
                if hit:
                    out.append(f"poll {poll.id}: the expected value ({hit}) is stated in {u.get('id')} before the question")
            if poll.id in set(closed):
                continue
            for name, fig in (data.get("figs") or {}).items():
                if _trim_labels(fig, [v]) != fig:
                    out.append(f"poll {poll.id}: the expected value is stated in a label of figure {name}")
            for qa in data.get("qas") or []:
                for u in qa.get("utts") or []:
                    if (hit := utt_states(u, poll)):
                        out.append(f"poll {poll.id}: the answer ({hit}) is stated in qa {qa.get('id')} ({u.get('id')})")
            for other in data.get("polls") or []:
                if other.get("id") == poll.id:
                    continue
                if any(_opt_hit(o, [v]) for o in other.get("opts") or []):
                    out.append(f"poll {poll.id}: the expected value is stated in an option of poll {other.get('id')}")
                for g in ("ask", "hint"):
                    for u in other.get(g) or []:
                        u2 = {**u, "ops": [op for op in u.get("ops") or [] if op.get("k") != "poll"]}
                        if (hit := utt_states(u2, poll)):
                            out.append(f"poll {poll.id}: the answer ({hit}) is stated in {u.get('id')}")
    return out


def _page_op_hit(v: Value, op: Mapping[str, Any]) -> str | None:
    k = op.get("k")
    if k == "poll":
        return _runs_hit(v, op.get("stem") or [])
    if k in ("text", "line.mark"):
        return _runs_hit(v, [*(op.get("runs") or []), *(op.get("gloss") or [])])
    if k in ("math", "fig.meas"):
        return _hit_tex(v, op.get("tex") or "")
    if k == "swap":
        return _runs_hit(v, op.get("runs") or []) or _hit_tex(v, op.get("tex") or "")
    if k == "tab":
        return next((h for row in op.get("rows") or [] for cell in row if (h := _runs_hit(v, cell))), None)
    return None


__all__ = ["GROUPS", "POLL_MAX", "VALUE_KINDS", "WAIT_S", "Value", "answer_leaks", "compile_polls", "drop_polls",
           "finish", "labels_state", "letter_leak", "rational", "scheme_prefix", "scheme_without_polls", "trim_answers",
           "trim_pending", "trim_poll", "utt_hit", "utt_states", "zh_reading"]
