"""The general tier of the compiler (``tier general``; docs/V05-ARCH.md §2.1, §2.4, §2.5).

A general-tier lesson may write literal numbers and formulas on the board. Nothing a model writes reaches a
student unchecked: the compiler collects every checkable claim (``claims.py``), sends them in one call to
``KernelPort.vet`` (``contracts.VetPort``), and

* turns every ``bad`` verdict into a line-numbered diagnostic (``[核验] … 不成立：…``) for the repair loop
  (rule G1; a lesson with a ``bad`` claim is never produced);
* composes a vet mark per board block (revision 4) and writes it on the op that writes the block
  (``Op.vet`` / ``Op.vet_why``; for a figure the first op that places it):

  1. ``ok`` only if the block has at least one claim (a value slot is a claim checked by construction), every
     claim is ok, and every number of the block's own text outside its claims equals a number of the problem
     text, of a slot of the block, of an ok claim of the block or of an earlier ok block;
  2. any open claim makes the block open, ``vet_why`` = the first open reason;
  3. a relation word (垂直, 单调, 最大 … ``claims.RELATION_WORDS``) in the block's own text makes it open
     (``text``);
  4. a block with numbers or relation words but no claim is open (``text``); plain words get no mark, and so does a
     restatement of the problem (2026-12-13, ``_restates``: every number is the problem's, prose numbers written with
     the problem's own measure word, no relation word); the relation words of a ``jot term`` (a definition) do not count;

* 2026-12-13: a relation followed by 时 (or between 当 / 若 and 时 / ， / 则), or a bracket after a relation
  (``(n\\geq2)``), is no claim but the condition of the claims after it in the block (``Claim.when``, up to the end of the
  sentence); a relation a sentence asks about (「检验 $n=1$ 是否适用」) is no claim; a condition no claim is stated under
  keeps its numbers in the block;
* checks the narration (rules G2, G8) and writes ``Utt.vet = "open"`` where a sentence says a number or a
  property only backed by open claims, or a number written only far away (G2 "nearby", revision 8);
* applies the lesson-wide rules G4 (share of open claims), G5 (the conclusion matches the kernel's answer)
  and G7 (plain numbers in a table).

Rule G6 (coordinates only inside a ``diagram``) and the scheme rules (``check_scheme``, both tiers) are here
too. Everything else (rules 1, 3–6, tags, the new ops) is in ``compiler.py``; the exact tier never comes here.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import TYPE_CHECKING

from contracts import Claim, LessonScheme, VetBasis, VetPort, VetVerdict

from . import claims as cl
from .nodes import Action, FigBlock, Say, Section, Slot, slot_form

if TYPE_CHECKING:
    from .compiler import _Compiler

OPEN_LIMIT = 0.4  # rule G4
FREE = frozenset({"0", "1"})  # numbers a sentence or a block may state without a source (一般, 统一, x^1 …)
PREP_BUDGET_MS = 20000
_BOUND_ARGS = {"sum": 1, "prod": 1, "limit": 1, "integral": 1, "deriv": 1}  # position of a bound variable
_CMD_RE = re.compile(r"\\[A-Za-z]+")
_EQ_NUM_RE = re.compile(r"(?<![A-Za-z])(?<![A-Za-z]_)(?<![A-Za-z]_\{)(?<![\d.])\d+(?:\.\d+)?")
_PLAIN_CELL = re.compile(r"[A-Za-z0-9_{}^+\-*/().,=<>|'\s\\]*")
_LIVE_QA = re.compile(r"live\d+")
_ZHN = "零〇一二两三四五六七八九十百千万"
_TERM = rf"(?:\d+(?:\.\d+)?|[{_ZHN}]+(?:点[零〇一二三四五六七八九]+)?)"
# FIX5 #8: numbers whose minus or fraction is said in words: 负二, 三分之一, 百分之二十, 负五分之二
_SIGNED_RE = re.compile(rf"(负\s*)?(?:({_TERM})\s*分之\s*({_TERM})|百分之\s*({_TERM}))|负\s*({_TERM})")
COUNT_MEASURES = "种个类组对次"
WAYS = "种"  # 「五种排法」: a count of ways is a result of the lesson, never a number copied from the problem
_COUNTING_RE = re.compile(r"概率|排列|组合|多少种|几种|方法数|不同的.{0,6}(?:方法|排法|取法|选法)")
_ENDS_REL = re.compile(r"(?:=|<|>|[≤≥≠＝＜＞]|\\(?:le|ge|leq|geq|ne|neq|lt|gt|approx))\s*$")
_TERM_RE = re.compile(r"第\s*(\d+|[零〇一二两三四五六七八九十百千]+)\s*项")  # 第十一项: which term the prose means


# 2026-12-13: relations the board states as a condition or asks about, not as a claim (「$n\ge2$ 时，$a_n=…$」,
# 「若 $x>0$，则 …」, 「检验 $n=1$ 是否适用」)
_SHI_RE = re.compile(r"^\s*(?:时|的时候)")
_LEAD_RE = re.compile(r"(?:当|若|如果|假如|倘若)\s*$")
_LEAD_END_RE = re.compile(r"^\s*(?:时|的时候|[，,]|则)")
_ASK_RE = re.compile(r"(?:检验|验证|判断|检查|看看|看)\s*$")
_ASK_END_RE = re.compile(r"^\s*(?:是否|能否|是不是|对不对|成不成立)")
_SENTENCE_END = re.compile(r"[。；;！？!?]")


def _then_shi(pieces: list["Piece"], i: int) -> bool:
    """Is the math piece ``i`` followed by 时 / 的时候: the condition of what comes after it?"""
    return i + 1 < len(pieces) and not pieces[i + 1].math and bool(_SHI_RE.match(pieces[i + 1].own))


def _lead_condition(pieces: list["Piece"], i: int) -> bool:
    """当 / 若 / 如果 $x>0$ 时 / ， / 则: a condition opened by a word before it."""
    return (i > 0 and not pieces[i - 1].math and bool(_LEAD_RE.search(pieces[i - 1].own))
            and i + 1 < len(pieces) and not pieces[i + 1].math and bool(_LEAD_END_RE.match(pieces[i + 1].own)))


def _asked(pieces: list["Piece"], i: int) -> bool:
    """检验 / 验证 $n=1$ 是否 …: the relation is what the sentence asks about."""
    return (i > 0 and not pieces[i - 1].math and bool(_ASK_RE.search(pieces[i - 1].own))
            and i + 1 < len(pieces) and not pieces[i + 1].math and bool(_ASK_END_RE.match(pieces[i + 1].own)))


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def plain_math_cell(parts: list[str | Slot]) -> bool:
    """A table cell written without ``$`` that is nothing but a short formula (``n``, ``a_n``, ``-3``, ``f(x)``,
    a slot): typeset as one math run."""
    strs = [p for p in parts if isinstance(p, str)]
    return bool(parts) and not any("$" in s for s in strs) and all(_PLAIN_CELL.fullmatch(s) for s in strs) \
        and any(p.strip() if isinstance(p, str) else True for p in parts)


# ---------------------------------------------------------------- records


@dataclass
class Piece:
    """A stretch of a board text: math (a ``$…$`` segment or a value slot, slots expanded to LaTeX) or text.
    ``own`` is the part the author wrote (not the board text of a ``{?F.c}`` slot)."""

    math: bool
    s: str
    own: str
    slots: list[Slot] = field(default_factory=list)


@dataclass
class ClaimRec:
    claim: Claim
    block: "Block"
    where: str
    verdict: VetVerdict | None = None

    @property
    def state(self) -> str:
        return self.verdict.state if self.verdict is not None else "open"

    @property
    def why(self) -> str:
        return (self.verdict.why if self.verdict is not None else None) or "parse"

    @property
    def nums(self) -> set[str]:
        """Numbers this claim puts on the board: the values of its sides and every number written in it."""
        out = {n for part in [*self.claim.parts, *self.claim.when] for n in cl.digits(part) | signed_literals(part)}
        if self.verdict is not None:
            out |= {cl.numval(s) for s in self.verdict.sides}
        return out


@dataclass
class Implicit:
    """A slot in a block: a claim checked by construction, unless its fact is open (dual reading differed)."""

    key: str
    ok: bool
    why: str | None
    values: set[str]


@dataclass
class Block:
    kind: str  # text | math | tab | fig | mark
    line: int
    op: dict | None
    sec: int | None = None
    say: int | None = None
    sec_kind: str = "stanza"
    claims: list[ClaimRec] = field(default_factory=list)
    implicit: list[Implicit] = field(default_factory=list)
    nums: list[tuple[str, str]] = field(default_factory=list)  # (as written, numval) of numbers no claim covers
    prose: list[tuple[str, str]] = field(default_factory=list)  # those of them said in words / prose (FIX5 #7)
    prose_texts: list[str] = field(default_factory=list)  # the block's own prose stretches (problem quotes)
    term: bool = False  # a ``jot term``: the definition of a word (its relation words describe the notion)
    relword: str | None = None
    cmpword: str | None = None  # FIX5 #7: a comparison word in the prose (counts only next to claims)
    unread: bool = False  # FIX5 #2: a relation the claim walk could not hand to the kernel (nested, wrapped)
    loose_condition: bool = False  # a condition (「$n\ge2$ 时相减」) no claim is stated under: never a restatement
    fixed: tuple[str, str | None] | None = None  # (state, why) decided without the kernel
    lesson_wide: bool = False  # tab, rule G7: an ok claim anywhere in the lesson accounts for a plain number
    state: str | None = None
    why: str | None = None
    ok_nums: set[str] = field(default_factory=set)
    open_nums: set[str] = field(default_factory=set)


@dataclass
class UttRec:
    utt: dict
    line: int
    sec: int
    say: int
    sec_kind: str
    said: list[tuple[str, str]]  # (as said, numval)
    relword: str | None
    proof_slot: bool
    open_slot: bool
    blocks: list[Block] = field(default_factory=list)
    own: str = ""  # the author's text of the sentence (slots left out)
    slot_vals: set[str] = field(default_factory=set)  # values of the {=…} slots spoken in this sentence
    counts: set[str] = field(default_factory=set)  # values said only as a small count (三种, 五个): FIX5 #8
    ways: set[str] = field(default_factory=set)  # of those, counts of ways (五种排法): a problem number is no source


# ---------------------------------------------------------------- the tier


class GeneralTier:
    """Collects blocks, claims and sentences while ``_Compiler`` builds the ops, then ``finish`` vets."""

    def __init__(self, c: "_Compiler"):
        self.c = c
        self.blocks: list[Block] = []
        self.recs: list[ClaimRec] = []
        self.utts: list[UttRec] = []
        self.fig_blocks: dict[str, Block] = {}
        self.sec = 0
        self.say = 0
        self.sec_kind = "stanza"
        self._n = 0
        self._chain: ClaimRec | None = None  # last claim of the default eq chain of this section (None: broken)
        self._last_eq: ClaimRec | None = None  # last eq claim of this section (continuations link to it)
        self._last_tex: str | None = None  # last eq formula of this section (continuations extend it)
        self._last_when: list[str] = []  # the conditions of its last claim (a continuation is stated under them too)
        self._named: dict[str, ClaimRec] = {}  # chain=<name> → its last claim
        self.problem_nums: set[str] = set()
        self.problem = ""  # the problem text, spaces removed (problem quotes)
        self._counting: str | None = None
        self.fact_ok: set[str] = set()
        self.fact_open: set[str] = set()

    # ---------------------------------------------------------------- positions

    def begin_section(self, idx: int, sec: Section) -> None:
        self.sec, self.say, self.sec_kind = idx, 0, sec.kind
        self._chain = self._last_eq = None
        self._last_tex = None
        self._last_when = []

    def begin_say(self, idx: int) -> None:
        self.say = idx

    def _block(self, kind: str, line: int, op: dict | None) -> Block:
        b = Block(kind, line, op, self.sec, self.say, self.sec_kind)
        self.blocks.append(b)
        return b

    def _claim(self, b: Block, kind: str, parts: list[str], where: str, *, join: str = "all",
               prev: ClaimRec | None = None, ref: str | None = None, when: list[str] | None = None) -> ClaimRec:
        self._n += 1
        rec = ClaimRec(Claim(id=f"c{self._n}", line=b.line, kind=kind, parts=parts, join=join,
                             prev=prev.claim.id if prev is not None else None, ref=ref, when=list(when or [])), b, where)
        b.claims.append(rec)
        self.recs.append(rec)
        return rec

    # ---------------------------------------------------------------- slots and pieces

    def _fact(self, slot: Slot):
        fig = self.c.figs.get(slot.fig)
        if fig is None:
            return None
        return fig.result.facts.get(slot.name) if slot.kind == "=" else fig.result.proofs.get(slot.name)

    def _slot_text(self, slot: Slot, mode: str) -> str:
        """A slot expanded without reporting anything (``_Compiler._slot`` has reported it already)."""
        got = self._fact(slot)
        if got is None:
            return ""
        if slot.kind == "?":
            return got.board if got.status == "proved" and mode != "tex" else ""
        form, _ = slot_form(got, slot.fmt)
        return (form or got).latex

    def _implicit(self, b: Block, parts) -> None:
        for p in parts:
            if not isinstance(p, Slot):
                continue
            got = self._fact(p)
            if got is None:
                continue
            key = f"{p.fig}.{p.name}"
            if p.kind == "?":
                b.implicit.append(Implicit(key, got.status == "proved", None, set()))
            else:
                b.implicit.append(Implicit(key, got.vet != "open", got.vet_why or "model", self._values(got)))

    @staticmethod
    def _values(fact) -> set[str]:
        from .compiler import spoken_numbers

        out = set()
        for form in (fact, fact.deg):
            if form is not None:
                out |= cl.digits(_nfkc(f"{form.exact} {form.latex}"))
                out |= {cl.numval(v) for _, v in spoken_numbers(form.spoken)}
                out |= {cl.numval(form.exact)} | signed_literals(form.latex)  # FIX5 #8: 2/5, -1/4 as wholes
                out |= {v for _, v in GeneralTier.spoken_values(form.spoken or "")[0]}
        return out

    def pieces(self, parts) -> list[Piece]:
        """Mirror of ``_Compiler._runs_of``: the same text / math cut, with where each piece came from."""
        out: list[Piece] = []
        st = {"math": False, "buf": "", "own": "", "slots": []}

        def flush(math: bool) -> None:
            if st["buf"]:
                if out and out[-1].math == math:
                    out[-1].s += st["buf"]
                    out[-1].own += st["own"]
                    out[-1].slots += st["slots"]
                else:
                    out.append(Piece(math, st["buf"], st["own"], list(st["slots"])))
            st.update(buf="", own="", slots=[])

        def feed(src: str, own: bool) -> None:
            for i, piece in enumerate(src.split("$")):
                if i:
                    flush(st["math"])
                    st["math"] = not st["math"]
                st["buf"] += piece
                if own:
                    st["own"] += piece

        for part in parts:
            if isinstance(part, str):
                feed(part, True)
            elif st["math"]:
                st["buf"] += self._slot_text(part, "tex")
                st["slots"].append(part)
            elif part.kind == "=":
                if not st["math"] and not st["buf"].strip() and out and out[-1].math and _ENDS_REL.search(out[-1].s):
                    st.update(buf="", own="")  # 「$C_5^3=$ {=W.m}」: the space does not cut the relation from its value
                flush(False)
                st["buf"], st["slots"] = self._slot_text(part, "tex"), [part]
                flush(True)
            else:
                st["slots"].append(part)
                feed(self._slot_text(part, "board"), False)
        flush(st["math"])
        return out

    # ---------------------------------------------------------------- numbers and words of the author's text

    @staticmethod
    def said_numbers(text: str) -> list[tuple[str, str]]:
        """Every number a piece of free text states: Arabic (after NFKC), Chinese, English, symbols."""
        from .compiler import NUM_RE, english_numbers, spoken_numbers, symbol_numbers

        found = [(m.group(), m.group()) for m in NUM_RE.finditer(_nfkc(text))]
        found += [*spoken_numbers(text), *english_numbers(text), *symbol_numbers(text)]
        return [(w, cl.numval(v)) for w, v in dict.fromkeys(found)]

    def _fill(self, b: Block, pieces: list[Piece], where: str, coords_ok: bool = False) -> None:
        """Claims, own numbers and relation words of one stretch of board text (jot, cell, label, gloss).
        ``coords_ok``: a diagram label may hold a coordinate pair (rule G6 does not apply inside a diagram)."""
        for p in pieces:
            if p.math:  # FIX5 #2: \boxed{…}, {…}, \color{…}{…} only change the look; claims see what is inside
                p.s = cl.unwrap(p.s)
        rel = [i for i, p in enumerate(pieces) if p.math and cl.has_relation(p.s)]
        used: set[int] = set()
        lead = {i for i in rel if _lead_condition(pieces, i)}  # 当 / 若 $x>0$ ，/ 则 / 时
        asked = {i for i in rel if _asked(pieces, i)}  # 检验 $n=1$ 是否适用: a question, not a claim
        when: list[str] = []  # the condition the claims of the block are stated under, until a sentence ends
        cond_nums: list[str] = []
        taken = False
        last = -1

        def drop_condition() -> None:
            nonlocal when, cond_nums, taken
            if when and not taken:  # a condition no claim is stated under: its numbers are the block's own
                b.nums += [(n, n) for n in cond_nums]
                b.loose_condition = True
            when, cond_nums, taken = [], [], False

        k = 0
        while k < len(rel):  # neighbouring relations joined by 或 / 且 / ， are one claim
            if when and any(not pieces[j].math and _SENTENCE_END.search(pieces[j].own) for j in range(last + 1, rel[k])):
                drop_condition()
            if rel[k] in asked or rel[k] in lead:
                i = rel[k]
                used.add(i)
                last, k = i, k + 1
                if i in asked:
                    b.nums += [(n, n) for n in self._math_numbers(pieces[i].s)]
                    continue
                drop_condition()
                when, cond_nums = [pieces[i].s.strip()], self._math_numbers(pieces[i].s)
                continue
            group, mode = [rel[k]], None
            while k + 1 < len(rel) and rel[k + 1] == group[-1] + 2 and rel[k + 1] not in lead | asked:
                j = cl.joiner(pieces[group[-1] + 1].own) if not pieces[group[-1] + 1].math else None
                if j is None or (mode is not None and j != mode):
                    break
                mode = j
                group.append(rel[k + 1])
                k += 1
            k += 1
            last = group[-1]
            used.update(group)
            used.update(i + 1 for i in group[:-1])
            if _then_shi(pieces, group[-1]):  # 「$n\ge2$ 时」「$x>1$ 或 $x<0$ 时」: the condition of what follows
                drop_condition()
                texts = [pieces[i].s.strip() for i in group]
                when = [" \\text{或} ".join(texts)] if mode == "any" else texts
                cond_nums = [n for i in group for n in self._math_numbers(pieces[i].s)]
                continue
            if len(group) > 1:
                self._claim(b, "rel", [pieces[i].s.strip() for i in group], where, join=mode or "all", when=when)
                taken = taken or bool(when)
                continue
            prev: ClaimRec | None = None
            mine: list[ClaimRec] = []
            for seg, step in cl.split_eq(pieces[group[0]].s):
                head, extra = cl.split_when(seg)
                if extra and not head and mine:  # 「…\quad (n\ge2)」: the condition of this formula's claims
                    for rec in mine:
                        rec.claim.when = [*rec.claim.when, *extra]
                    continue
                if cl.has_relation(head):
                    prev = self._claim(b, "rel", [head], where, prev=prev if step else None, when=[*when, *extra])
                    mine.append(prev)
                    taken = taken or bool(when)
                else:
                    b.unread = b.unread or cl.nested_relation(seg)
                    b.nums += [(n, n) for n in self._math_numbers(seg)]
        drop_condition()
        for i, p in enumerate(pieces):
            self._implicit(b, p.slots)
            if i in used:
                continue
            if p.math:
                b.unread = b.unread or cl.nested_relation(p.s)
                b.nums += [(n, n) for n in self._math_numbers(p.s)]
                continue
            if p.own:
                said = self.said_numbers(p.own)
                b.nums += said
                b.prose += said + self._term_numbers(p.own)
                b.prose_texts.append(p.own)
                if b.relword is None and (words := cl.relation_words(p.own)):
                    b.relword = words[0]
                if b.cmpword is None and (words := cl.compare_words(p.own)):
                    b.cmpword = words[0]
                if b.cmpword is None and (m := _CHOICE_RE.search(_nfkc(p.own))):
                    b.cmpword = m.group()  # 「选 A」: which option is right is not something the vet can read
                if not coords_ok and (m := cl.COORD_RE.search(_nfkc(p.own))):
                    self.c.err(b.line, None, f"[规则G6] 坐标字面量「{m.group()}」只许出现在 diagram 块里；"
                                             "点的坐标或区间是数学，请写进 $…$")

    @staticmethod
    def _term_numbers(text: str) -> list[tuple[str, str]]:
        """「第十一项」「第 3 项」: the index of a term named in prose (an ordinal, so ``said_numbers`` skips it)."""
        from .compiler import zh_number

        out = []
        for m in _TERM_RE.finditer(_nfkc(text)):
            v = m.group(1) if m.group(1).isdigit() else zh_number(m.group(1))
            if v is not None:
                out.append((m.group(), cl.numval(v)))
        return out

    @staticmethod
    def _math_numbers(tex: str) -> list[str]:
        """Numbers of a formula that are values, not the index of a name (x_1, a_{10}); FIX5 #8: also the
        signed whole of a fraction or a negative literal (``-\\frac{1}{4}`` → -1/4)."""
        bare = re.sub(r"\\[dt]?frac\s*(\d)\s*(\d)", r"\\frac{\1}{\2}", _nfkc(tex))
        bare = _CMD_RE.sub(lambda m: " " * len(m.group()), bare)  # 「n\ge2」: the 2 is no index of a name
        return [cl.numval(m.group()) for m in _EQ_NUM_RE.finditer(bare)] + sorted(signed_literals(tex))

    def _break_chain(self) -> None:
        self._chain = None

    # ---------------------------------------------------------------- blocks

    def jot(self, act: Action, op: dict) -> None:
        if act.role == "quote":  # the student's own question: nothing to check, never a claim
            return
        b = self._block("text", act.line, op)
        b.term = act.role == "term"
        self._fill(b, self.pieces(act.text or []), "jot")
        if act.gloss:
            self._fill(b, self.pieces(act.gloss), "术语释义")
        self._break_chain()

    def eq(self, act: Action, op: dict) -> None:
        b = self._block("math", act.line, op)
        tex = cl.unwrap("".join(p if isinstance(p, str) else self._slot_text(p, "tex") for p in act.text or []))
        self._implicit(b, act.text or [])
        cont = cl.continues(tex)
        if cont and self._last_tex is None:
            self.c.err(act.line, None, "以「=」等关系符开头的 eq 是接着上一条公式写的，但本段前面没有公式可接")
            return
        full = cl.last_side(self._last_tex) + " " + tex.strip() if cont else tex
        if act.chain is not None:
            link = self._named.get(act.chain)
        elif cont:
            link = self._last_eq
        else:
            link = self._chain
        prev, first, last = link, True, None
        inherited = list(self._last_when) if cont else []  # 「=2n+1」 after 「a_n=S_n-S_{n-1}\ (n\ge2)」: same condition
        mine: list[ClaimRec] = []
        for seg, step in cl.split_eq(full):
            head, extra = cl.split_when(seg)
            if extra and not head and mine:  # 「a_n=2n+1\quad(n\ge2)」: the condition of this line's claims
                for rec in mine:
                    rec.claim.when = [*rec.claim.when, *extra]
                continue
            if not cl.has_relation(head):
                b.unread = b.unread or cl.nested_relation(seg)
                b.nums += [(n, n) for n in self._math_numbers(seg)]
                continue
            last = self._claim(b, "rel", [head], "eq", prev=prev if (first or step) else None, when=[*inherited, *extra])
            mine.append(last)
            prev, first = last, False
        self._last_tex = cl.strip_when(full)
        self._last_when = list(last.claim.when) if last is not None else []
        if last is not None:
            self._last_eq = last
            if act.chain is not None:
                self._named[act.chain] = last
            else:
                self._chain = last

    def tab(self, act: Action, op: dict) -> None:
        b = self._block("tab", act.line, op)
        b.lesson_wide = True
        rows = act.rows or []
        funcs = {f.name: f.var for fb in self.c.script.figs if fb.scene.kind == "calc" for f in fb.scene.funcs}
        heads: list[list[str]] = []
        values: list[list[str | None]] = []
        for row in rows:
            heads.append(["".join(p if isinstance(p, str) else self._slot_text(p, "tex") for p in cell) for cell in row])
            values.append([None if not cell or any(isinstance(p, Slot) for p in cell)
                           or cl.relation_words("".join(cell)) or re.search(r"[⺀-鿿]", "".join(cell))
                           else "".join(cell).replace("$", "").strip() for cell in row])
        bound = set()
        for cc in cl.table_bindings(heads, values, funcs):
            bound.add((cc.row, cc.col))
            self._claim(b, "rel", [cc.tex], f"表格第{cc.row + 1}行第{cc.col + 1}格")
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                if (r, c) in bound:
                    self._implicit(b, cell)
                    continue
                if plain_math_cell(cell) and not any(cl.has_relation(p) for p in cell if isinstance(p, str)):
                    tex = "".join(p if isinstance(p, str) else self._slot_text(p, "tex") for p in cell)
                    self._implicit(b, cell)
                    b.nums += [(n, n) for n in self._math_numbers(tex)]
                    continue
                pieces = self.pieces(["$" + "".join(p for p in cell if isinstance(p, str)) + "$"]) \
                    if plain_math_cell(cell) and all(isinstance(p, str) for p in cell) else self.pieces(cell)
                self._fill(b, pieces, f"表格第{r + 1}行第{c + 1}格")
        self._break_chain()

    def mark(self, act: Action, op: dict) -> None:
        if not act.gloss:
            return
        b = self._block("mark", act.line, op)
        self._fill(b, self.pieces(act.gloss), "标注")

    def figure(self, fb: FigBlock, result) -> None:
        """The vet block of a figure, decided when the figure is solved; placed on its first op."""
        sc = fb.scene
        b = Block("fig", fb.line, None)
        if sc.kind == "plot2d":
            calc = {f.name: fig.scene.name for fig in self.c.script.figs if fig.scene.kind == "calc"
                    for f in fig.scene.funcs}
            mine = [f for f in sc.funcs if isinstance(f.expr, str)]
            if not mine:
                return
            if any(f.name not in calc for f in mine):
                b.fixed = ("open", "plot")
            else:
                for f in mine:
                    self._claim(b, "func", [f.expr], f"函数图 {sc.name} 的 func {f.name}", ref=f"{calc[f.name]}.{f.name}")
        elif sc.kind == "line1d":
            srcs = [s.src for s in sc.sets if s.src]
            for s in sc.sets:
                if s.src is not None:
                    self._given(b, s.src)
                    continue
                ref = srcs[0] if srcs else self._only_set_fact()
                self._claim(b, "set", [_interval_tex(s.lo, s.hi, s.closed)], f"数轴 {sc.name} 的 span", ref=ref)
            for p in sc.pts:
                if p.src is not None:
                    self._given(b, p.src)
                elif p.expr is not None:
                    b.nums += [(p.expr, cl.numval(p.expr))]
            if not b.claims and not b.implicit and not b.nums:
                return
        elif sc.kind == "diagram":
            for item in sc.items:
                if item.label:
                    self._fill(b, self.pieces([item.label]), f"示意图 {sc.name} 的标签", coords_ok=True)
            if not b.claims and not b.nums and b.relword is None:
                return
        else:
            return
        self.fig_blocks[sc.name] = b

    def _given(self, b: Block, src: str) -> None:
        fig, _, name = src.partition(".")
        self._implicit(b, [Slot("=", fig, name)])

    def _only_set_fact(self) -> str | None:
        keys = [f"{n}.{k}" for n, f in self.c.figs.items() if f.kind == "calc"
                for k, fact in f.result.facts.items() if fact.kind in ("interval", "set")]
        return keys[0] if len(keys) == 1 else None

    def fig_op(self, name: str, op: dict) -> None:
        b = self.fig_blocks.get(name)
        if b is None or b.op is not None:
            return
        b.op, b.sec, b.say, b.sec_kind = op, self.sec, self.say, self.sec_kind
        self.blocks.append(b)
        self._break_chain()

    def utt(self, say: Say, utt: dict) -> None:
        own = " ".join(p for p in say.parts if isinstance(p, str))  # a slot between two texts is a gap
        slots = [p for p in say.parts if isinstance(p, Slot)]
        open_slot = any(p.kind == "=" and (f := self._fact(p)) is not None and f.vet == "open" for p in slots)
        words = cl.relation_words(own)
        blocks = [b for b in self.blocks if b.sec == self.sec and b.say == self.say]
        measures = self._count_words()
        said, counts = self.spoken_values(own, measures)
        ways = self.spoken_values(own, WAYS)[1] & counts if measures else set()
        slot_vals = {v for p in slots if p.kind == "=" and (f := self._fact(p)) is not None for v in self._values(f)}
        self.utts.append(UttRec(utt, say.line, self.sec, self.say, self.sec_kind, said,
                                words[0] if words else None, any(p.kind == "?" for p in slots), open_slot, blocks,
                                own, slot_vals, counts, ways))

    def _count_words(self) -> str:
        """Measure words whose small counts are numbers of the lesson (FIX5 #8): in a counting lesson (a calc
        that counts with choose / perm / fact, or a problem about 概率 / 排列 / 组合 / 多少种) 「五种排法」「三个
        对象」 are results to check, not words of the explanation."""
        if self._counting is None:
            counting = any(fb.scene.kind == "calc" and re.search(r"\b(?:choose|binomial|perm|fact|factorial)\b",
                                                                  " ".join(a.expr.model_dump_json() for a in fb.scene.asks))
                           for fb in self.c.script.figs)
            counting = counting or bool(_COUNTING_RE.search(self.c.problem_string() or ""))
            self._counting = COUNT_MEASURES if counting else ""
        return self._counting

    @classmethod
    def spoken_values(cls, text: str, keep_counts: str = "") -> tuple[list[tuple[str, str]], set[str]]:
        """The numbers a sentence says, as signed exact values (FIX5 #8): 「负二」 → -2, 「三分之一」 → 1/3,
        「百分之二十」 → 1/5, then every other number as ``said_numbers``. Returns ((as said, numval) …, values
        that were only a small count before one of ``keep_counts``)."""
        from .compiler import english_numbers, spoken_numbers, symbol_numbers

        out: list[tuple[str, str]] = []
        rest = list(_nfkc(text))
        for m in _SIGNED_RE.finditer(_nfkc(text)):
            v = _signed_value(m)
            if v is None:
                continue
            out.append((m.group(), v))
            rest[m.start():m.end()] = " " * (m.end() - m.start())
        left = "".join(rest)
        from .compiler import NUM_RE

        out += [(m.group(), cl.numval(m.group())) for m in NUM_RE.finditer(left)]
        plain = spoken_numbers(left)
        out += [(w, cl.numval(v)) for w, v in [*plain, *english_numbers(left), *symbol_numbers(left)]]
        counts: set[str] = set()
        if keep_counts:
            rest_plain = Counter(plain)
            extra = []
            for item in spoken_numbers(left, keep_counts):
                if rest_plain[item]:
                    rest_plain[item] -= 1
                else:
                    extra.append((item[0], cl.numval(item[1])))
            counts = {v for _, v in extra} - {v for _, v in out}
            out += extra
        return list(dict.fromkeys(out)), counts

    # ---------------------------------------------------------------- finish

    def finish(self) -> list[tuple[Claim, VetVerdict]]:
        c = self.c
        from .compiler import spoken_numbers

        problem = c.problem_string()
        self.problem = re.sub(r"\s+", "", _nfkc(problem))
        self.problem_nums = {cl.numval(n) for n in c.numbers} | {cl.numval(v) for _, v in spoken_numbers(problem)} \
            | signed_literals(problem) | {v for _, v in self.spoken_values(problem, self._count_words())[0]}
        for fig in c.figs.values():
            for fact in fig.result.facts.values():
                (self.fact_open if fact.vet == "open" else self.fact_ok).update(self._values(fact))
        if not self._vet(problem):
            return []
        for rec in self.recs:
            if rec.state == "bad":
                text = (" 或 " if rec.claim.join == "any" else " 且 ").join(rec.claim.parts)
                text = text if len(text) <= 48 else text[:46] + "…"
                c.err(rec.claim.line, None, f"[核验] {rec.where}「{text}」不成立：{rec.verdict.counter or '内核判定不成立'}"
                                            "；请改正，或把这一步写进 calc 让内核算")
        self._compose()
        self._narration()
        self._g4()
        if not any(r.state == "bad" for r in self.recs):  # a wrong step is the root cause; G5 would only echo it
            self._g5()
        return [(r.claim, r.verdict) for r in self.recs if r.verdict is not None]

    def _vet(self, problem: str) -> bool:
        """One ``vet`` call for every claim of the lesson; False when the kernel cannot vet at all."""
        c = self.c
        if not isinstance(c.kernel, VetPort):
            c.err(c.script.tier_line or c.script.line, None,
                  "通用档（tier general）要核验板书，但这个内核没有 vet（KernelPort.vet）；请换用支持核验的内核")
            return False
        if not self.recs:
            return True
        basis = VetBasis(problem=problem, numbers=sorted(c.numbers),
                         scenes=[c.folded.get(fb.scene.name, fb.scene) for fb in c.script.figs],  # v0.6: imports folded
                         facts={f"{n}.{k}": fact for n, f in c.figs.items() for k, fact in f.result.facts.items()})
        try:
            got = c.kernel.vet(basis, [r.claim for r in self.recs], c.vet_budget_ms)
        except Exception as e:  # noqa: BLE001 - a broken vet call leaves everything open, never ok
            c.warn(c.script.tier_line or c.script.line, None, f"核验层出错，本课的断言全部记为未核验（{type(e).__name__}）")
            got = []
        by_id = {}
        for v in got or []:
            v = v if isinstance(v, VetVerdict) else VetVerdict.model_validate(v)
            by_id.setdefault(v.claim, v)
        for rec in self.recs:
            rec.verdict = by_id.get(rec.claim.id) or VetVerdict(claim=rec.claim.id, state="open", why="timeout")
            if rec.verdict.state == "bad" and not rec.verdict.counter:
                rec.verdict = rec.verdict.model_copy(update={"counter": "内核判定不成立"})
        return True

    def _unconfirmed(self) -> None:
        """An ok claim that states the value of an unconfirmed fact is at most open (``model``).

        When the second reading of the problem differed (``CalcFig.dual = differ / skipped``) the answer
        fact is open; the vet can still confirm ``S_{10}=155`` through the calc function ``S``, which only
        shows the formalisation is self-consistent, not that it read the problem right (V05 §2.3.1, §2.4.4:
        "依据的解来自 dual = differ 的 ask → 最多 open"). Errs on the side of more marks, never fewer:

        * FIX5 #6: the fact's whole value (``2/5``, the set ``{1, 3}``) against the values of the claim's sides
          (``\\frac{3+1}{10}=\\frac{2}{5}`` has the side 2/5) — problem numbers are not taken out here, an answer
          may well equal one of them;
        * any other number the open fact writes (its digits) that is not a number of the problem text, 0 or 1."""
        whole: list[tuple[str, frozenset[str]]] = []
        for fig in self.c.figs.values():
            for fact in fig.result.facts.values():
                if fact.vet != "open":
                    continue
                if fact.kind in ("set", "interval", "points"):
                    vals = frozenset(cl.set_values(fact.exact))
                    if vals:
                        whole.append(("set", vals))
                else:
                    whole.append(("one", frozenset({cl.numval(fact.exact)})))
        unsure = self.fact_open - self.problem_nums - FREE
        if not unsure and not whole:
            return
        for rec in self.recs:
            if rec.state != "ok":
                continue
            sides = {cl.numval(x) for x in rec.verdict.sides} | set(cl.set_values(" ".join(rec.claim.parts))) \
                if rec.verdict is not None else set()
            hit = bool(rec.nums & unsure) or any((vals & sides) if kind == "one" else vals <= sides
                                                 for kind, vals in whole)
            if hit:
                rec.verdict = rec.verdict.model_copy(update={"state": "open", "why": "model"})

    def _compose(self) -> None:
        self._unconfirmed()
        stanza_ok: set[str] = set()  # numbers of ok blocks so far (stanzas)
        local_ok: dict[int, set[str]] = {}  # per qa: its own ok blocks so far
        lesson_ok = {n for r in self.recs if r.state == "ok" for n in r.nums}
        for b in self.blocks:
            earlier = stanza_ok | (local_ok.setdefault(b.sec, set()) if b.sec_kind == "qa" else set())
            b.state, b.why = self._state(b, earlier, lesson_ok)
            claim_ok = {n for r in b.claims if r.state == "ok" for n in r.nums} \
                | {v for i in b.implicit if i.ok for v in i.values}
            claim_open = {n for r in b.claims if r.state == "open" for n in r.nums} \
                | {v for i in b.implicit if not i.ok for v in i.values}
            own = {v for _, v in b.nums}
            b.ok_nums = claim_ok | (own if b.state == "ok" else set())
            b.open_nums = claim_open | (own if b.state == "open" else set())
            if b.state == "ok":
                (local_ok[b.sec] if b.sec_kind == "qa" else stanza_ok).update(b.ok_nums)
            if b.op is not None and b.state is not None:
                b.op["vet"] = b.state
                if b.state == "open":
                    b.op["vet_why"] = b.why

    def _state(self, b: Block, earlier: set[str], lesson_ok: set[str]) -> tuple[str | None, str | None]:
        if any(r.state == "bad" for r in b.claims):
            return "open", "parse"  # never shown: the lesson does not compile
        if b.fixed is not None:
            return b.fixed
        if b.unread:
            return "open", "parse"
        relword = b.relword if not b.term else None  # a definition's relation words describe the word it defines
        if not b.claims and not b.implicit:
            if not any(v not in FREE for _, v in b.nums) and not relword:
                return None, None  # plain words
            if not relword and self._restates(b):
                return None, None  # the problem's own data, said again: nothing derived, nothing to check
            return "open", "text"
        first_open = next((r for r in b.claims if r.state == "open"), None)
        if first_open is not None:
            return "open", first_open.why
        imp_open = next((i for i in b.implicit if not i.ok), None)
        if imp_open is not None:
            return "open", imp_open.why or "model"
        if relword is not None or b.cmpword is not None:
            return "open", "text"
        mine = {v for i in b.implicit for v in i.values} | {n for r in b.claims for n in r.nums}
        known = self.problem_nums | FREE | earlier | mine | (lesson_ok if b.lesson_wide else set())
        if any(v not in known for _, v in b.nums):
            return "open", "text"
        # FIX5 #7: words around a checked formula are not checked. A number said in the prose of the block
        # must be one the block's own claims / slots write (「$a_{10}=29$，公差是 2」: 2 is a₁, not d → open);
        # a number of the problem text or of an earlier block says nothing about what the prose attaches it to
        if any(v not in FREE and v not in mine and not self._quoted(b, w, v, 2) for w, v in b.prose):
            return "open", "text"
        return "ok", None

    def _restates(self, b: Block) -> bool:
        r"""2026-12-13: a block without claims that only says the problem's data again (「已知抛 5 次，每次正面概率为
        $\frac{1}{2}$」, 「所求：$\cos^2\frac{\pi}{8}-\sin^2\frac{\pi}{8}$ 的值」, 「通项公式求第十项」): every number is a number
        of the problem text, and every number in its prose is a quote of the problem (``_quoted``: written with the
        problem's own measure word, 「5 次」 where the problem says 「5次」). It asserts nothing the lesson derived, so
        like plain words it gets no mark; a number the problem does not have (「同为奇数：13，15，35」), a number in
        prose the problem does not write that way (「奇数：1，3，5」), or a relation word keeps it open."""
        if b.loose_condition or any(v not in FREE and v not in self.problem_nums for _, v in b.nums):
            return False
        return all(v in FREE or self._quoted(b, w, v, 1) for w, v in b.prose)

    def _quoted(self, b: Block, word: str, value: str, k: int) -> bool:
        """Is the prose number ``word`` (value ``value``) of block ``b`` a quote of the problem text: followed by the
        same ``k`` Chinese characters as there (「恰好 3 次正面」 and 「恰好出现3次正面朝上」 with k = 2), the number
        written as in the block or as its digits? A term index (「第十项」) is a quote when the problem names the same
        term. In a block with claims (FIX5 #7) the test uses k = 2, a claimless restatement k = 1."""
        if not self.problem:
            return False
        w = re.sub(r"\s+", "", _nfkc(word))
        if not w:
            return False
        if w.startswith("第"):
            m = _TERM_RE.fullmatch(w)
            return bool(m) and any(f"第{f}项" in self.problem for f in {m.group(1), value})
        forms = {w, value}
        for text in b.prose_texts:
            t = re.sub(r"\s+", "", _nfkc(text))
            for m in re.finditer(re.escape(w), t):
                if m.start() and (t[m.start() - 1].isdigit() or t[m.start() - 1] in _ZHN):
                    continue
                after = t[m.end():m.end() + k]
                if len(after) < k or not all("\u4e00" <= ch <= "\u9fff" for ch in after):
                    continue
                for f in forms:
                    if re.search(rf"(?<![\d.{_ZHN}]){re.escape(f + after)}", self.problem):
                        return True
        return False

    def _narration(self) -> None:
        """Rules G2 (numbers, with "nearby") and G8 (properties) on every sentence.

        FIX5 #8: numbers are signed exact values (负二 → -2, 三分之一 → 1/3); a kernel value said in words needs
        the same nearby ok block as any other number (or a slot of this sentence); a small count is a number in
        a counting lesson (unsourced → open, not an error); a sentence that names two computed values in an
        order the board does not, or a comparison (大于 / 小于 / 之间 / 两侧 …) with a number that no nearby ok
        claim states, is open."""
        stanza_blocks = [b for b in self.blocks if b.sec_kind == "stanza"]
        for u in self.utts:
            near = [b for b in self.blocks if b.sec == u.sec and b.say == u.say - 1] + u.blocks
            before = [b for b in self.blocks if b.sec == u.sec and b.sec_kind == u.sec_kind and b.say <= u.say]
            far = [b for b in stanza_blocks if (b.sec < u.sec if u.sec_kind == "stanza" else True)]
            near_ok = {n for b in near for n in b.ok_nums}
            seen_ok = {n for b in before for n in b.ok_nums} | {n for b in far for n in b.ok_nums}
            seen_open = {n for b in before + near for n in b.open_nums} | self.fact_open | self.fact_ok
            vet_open = u.open_slot
            for word, v in u.said:
                count = v in u.counts  # a count in a counting lesson: unsourced → open, not an error
                if v in FREE or (v in self.problem_nums and v not in u.ways) or v in near_ok or v in u.slot_vals:
                    continue
                if v in seen_ok or v in seen_open or count:
                    vet_open = True
                    continue
                parts = cl.digits(word) | {cl.numval(x) for _, x in self.said_numbers(word)}
                if "/" in v or v.startswith("-"):
                    known = FREE | self.problem_nums | near_ok | seen_ok | seen_open
                    if parts and parts <= known:
                        vet_open = True  # 负二 / 三分之一 made of known digits: said, but not as the board has it
                        continue
                if v in self._written_after(u):  # said a sentence (or more) before the block that writes it
                    self.c.err(u.line, 2, f"讲稿说了『{word}』，板上和题目里都没有这个数：它在这一段后面的句子才写上板"
                                          "（通用档规则 G2：先写后说。把写它的 eq 挂到这一句上，动作的 @n 放在说出这个数之前；"
                                          "或者这一句先不说这个数）")
                    continue
                self.c.err(u.line, 2, f"讲稿说了『{word}』，板上和题目里都没有这个数"
                                      "（通用档规则 G2：讲稿里的数要先写上板、核验通过，或用槽位）")
            if _CHOICE_RE.search(_nfkc(u.own)):
                vet_open = True  # 「所以选 A」: the option letter is never checked against the answer
            if _SCALE_RE.search(u.own) and any(v not in FREE and v not in self.problem_nums for _, v in u.said):
                vet_open = True  # 「一百五十五的一半」: a number scaled in words
            ok_near = [b for b in near if b.state == "ok"]
            if self._order_differs(u, ok_near) or self._comparison_unbacked(u, ok_near):
                vet_open = True
            if u.relword is not None and not u.proof_slot and not (u.blocks and all(b.state == "ok" for b in u.blocks)):
                vet_open = True  # G8: a property said without a proof slot and without an ok block under it
            if vet_open:
                u.utt["vet"] = "open"

    def _written_after(self, u: UttRec) -> set[str]:
        """The numbers the blocks of later sentences of ``u``'s section write (claims and plain numbers alike)."""
        out: set[str] = set()
        for b in self.blocks:
            if b.sec == u.sec and b.sec_kind == u.sec_kind and b.say is not None and b.say > u.say:
                out |= b.ok_nums | b.open_nums | {v for _, v in b.nums} | {n for r in b.claims for n in r.nums}
        return out

    def _order_differs(self, u: UttRec, ok_near: list[Block]) -> bool:
        """Two computed values said in the order opposite to the nearby board (「第十项是一百五十五，前十项和是
        二十九」 under ``a_{10}=29，S_{10}=155``): the words attach them to the wrong quantities."""
        computed = []
        for word, v in u.said:
            if v not in FREE and v not in self.problem_nums and v not in u.slot_vals and v not in computed:
                computed.append((u.own.find(word), v))
        if len(computed) < 2:
            return False
        seq: list[str] = []
        for b in ok_near:
            for r in b.claims:
                for part in r.claim.parts:
                    seq += _ordered_numbers(part)
                seq += [cl.numval(x) for x in (r.verdict.sides if r.verdict is not None else [])]
            seq += [v for _, v in b.nums]
        first = {}
        for k, v in enumerate(seq):
            first.setdefault(v, k)
        said = [v for _, v in sorted(computed) if v in first]
        return any(first[said[i]] > first[said[j]] for i in range(len(said)) for j in range(i + 1, len(said)))

    def _comparison_unbacked(self, u: UttRec, ok_near: list[Block]) -> bool:
        """A comparison said with a number (「x 大于二」「小于零」「在二和三之间」「在两根外侧」 with the roots
        said) must be one a nearby ok claim states, same direction, same number."""
        pairs = {p for b in ok_near for r in b.claims for part in r.claim.parts for p in board_comparisons(part)}
        for m in _SAY_CMP_RE.finditer(_nfkc(u.own)):
            vals = self.spoken_values(m.group("num"))[0]
            if not vals or vals[0][1] in FREE:
                continue  # 「大于零」「小于一」: a polarity or a bound in general, not a value of this problem
            v = vals[0][1]
            if not any((op, v) in pairs for op in _SAY_CMP_OK[_SAY_CMP[m.group("word")]]):
                return True
        for m in _RANGE_RE.finditer(_nfkc(u.own)):  # 「在二和三之间」「负一到四以内」「二、三两侧」
            got = [self.spoken_values(m.group(k))[0] for k in ("a", "b")]
            if not all(got) or not all(_is_rational(g[0][1]) for g in got):
                continue
            lo, hi = sorted((Fraction(got[0][0][1]), Fraction(got[1][0][1])))
            lo_s, hi_s = str(lo), str(hi)
            if lo_s in FREE and hi_s in FREE:
                continue  # 「在零和一之间」: a sanity bound, like 「大于零」
            if _BETWEEN_RE.fullmatch(m.group("w")):
                want = ({"gt", "ge"}, lo_s), ({"lt", "le"}, hi_s)
            else:
                want = ({"lt", "le"}, lo_s), ({"gt", "ge"}, hi_s)
            if not all(any((op, v) in pairs for op in ops) for ops, v in want):
                return True
        return False

    def _g4(self) -> None:
        # a claim open only because the second reading of the answer differed (``model``) is not a fault of the
        # script: no repair round can fix it, so it does not count toward the share (FIX5 #10)
        judged = [r for r in self.recs if r.state == "ok" or (r.state == "open" and r.why != "model")]
        opened = [r for r in judged if r.state == "open"]
        if not judged or len(opened) / len(judged) <= OPEN_LIMIT:
            return
        mine = ""
        line = self.c.script.tier_line or opened[0].claim.line
        s = self.c.script
        if self.c.partial and s.stanzas:
            # a streamed lesson checks its last stanza (with its polls); the ones before were accepted and can no
            # longer change, so the share only faults a stanza whose own claims are over the limit too, on its own
            # line (a repair of that stanza can fix it; one under the limit could only be sent back for nothing)
            start, end = s.stanzas[-1].line, (s.qas[0].line if s.qas else 1 << 30)
            own = [r for r in judged if start <= r.claim.line < end]
            own_open = [r for r in own if r.state == "open"]
            if not own or len(own_open) / len(own) <= OPEN_LIMIT:
                return
            mine, line = f"（这一段 {len(own_open)}/{len(own)} 条）", own_open[0].claim.line
        msg = (f"[规则G4] 板书的数学断言有 {len(opened)}/{len(judged)} 条未核验（超过 {int(OPEN_LIMIT * 100)}%）{mine}："
               "请把已知量写进 calc，或者把式子写成标准 LaTeX")
        (self.c.err if self.c.open_rule == "error" else self.c.warn)(line, None, msg)

    def _g5(self) -> None:
        """The conclusion matches the kernel's answer: a checked calc ask, or the scheme's answer."""
        c = self.c
        targets: dict[str, int] = {}
        for name, fig in c.figs.items():
            if fig.kind != "calc":
                continue
            for chk in fig.block.scene.checks:
                got = fig.result.checks.get(chk.name)
                if got is not None and got.ok and chk.name in fig.result.facts:
                    targets.setdefault(f"{name}.{chk.name}", chk.line)
        scheme = c.scheme
        if scheme is not None and scheme.answer:
            fig_name, _, ask = scheme.answer.partition(".")
            fig = c.figs.get(fig_name)
            if fig is not None and fig.kind == "calc" and ask in fig.result.facts:
                line = next((a.line for a in fig.block.scene.asks if a.name == ask), fig.block.line)
                targets.setdefault(scheme.answer, line)
        if not targets:
            return
        secs = set(range(len(c.script.stanzas)))
        if scheme is not None:
            ids = [s.id for s in c.script.stanzas]
            kinds = {p.id: p.kind for p in scheme.parts}
            solves = [i for i, sid in enumerate(ids) if kinds.get(sid) == "solve"]
            picked = {i for i, sid in enumerate(ids) if kinds.get(sid) == "recap"} | set(solves[-1:])
            secs = picked or secs
        for key, line in targets.items():
            fig_name, _, ask = key.partition(".")
            fig = c.figs[fig_name]
            fact = fig.result.facts[ask]
            unsure = fact.vet == "open" or getattr(fig.result.fig, "dual", None) in ("differ", "skipped")
            want = cl.set_values(fact.exact) if fact.kind in ("set", "interval", "points") else [cl.numval(fact.exact)]
            if not self._concluded(key, want, secs, unsure):
                where = "recap 段或最后一个 solve 段" if scheme is not None else "讲解"
                need = "显示为「未核验」的结论（两次理解题目的答案不一致）" if unsure else "核验通过的结论"
                report = c.err if c.strict_checks else c.warn  # a lenient compile (after a vet cut) lets it pass
                report(line, None, f"[规则G5] 结论没有和内核答案对上：{where}里要有一条写出 {key}（{fact.latex}）的{need}")

    def _concluded(self, key: str, want: list[str], secs: set[int], unsure: bool) -> bool:
        for b in self.blocks:
            if b.sec_kind != "stanza" or b.sec not in secs or b.state is None:
                continue
            if b.state != "ok" and not unsure:
                continue
            if any(i.key == key for i in b.implicit):
                return True
            states = ("ok", "open") if unsure else ("ok",)
            nums = {n for r in b.claims if r.state in states for n in r.nums}
            if want and all(v in nums for v in want):
                return True
        return False


_SAY_CMP = {"大于等于": "ge", "小于等于": "le", "不小于": "ge", "不大于": "le", "不低于": "ge", "不高于": "le",
            "不超过": "le", "不少于": "ge", "不多于": "le", "至少": "ge", "至多": "le", "大于": "gt", "小于": "lt",
            "超过": "gt", "高于": "gt", "低于": "lt"}
_SAY_CMP_OK = {"gt": ("gt",), "lt": ("lt",), "ge": ("ge", "gt"), "le": ("le", "lt")}
_SAY_CMP_RE = re.compile(
    "(?P<word>" + "|".join(sorted(_SAY_CMP, key=len, reverse=True)) + r")\s*(?:等于\s*)?"
    + rf"(?P<num>负?\s*(?:{_TERM}\s*分之\s*{_TERM}|百分之\s*{_TERM}|{_TERM}))")
_BETWEEN_RE = re.compile(r"之间|中间|以内")
_SAY_NUM = rf"负?\s*(?:{_TERM}\s*分之\s*{_TERM}|百分之\s*{_TERM}|{_TERM})"
_RANGE_RE = re.compile(rf"(?P<a>{_SAY_NUM})\s*(?:和|与|到|至|、)\s*(?P<b>{_SAY_NUM})\s*(?:的)?\s*"
                       r"(?P<w>之间|中间|以内|外侧|两侧|两边|之外|以外)")
_CHOICE_RE = re.compile(r"选\s*[A-H](?![A-Za-z])|[A-H]\s*选项|选项\s*[A-H](?![A-Za-z])|答案(?:是|为|选)\s*[A-H](?![A-Za-z])")
_SCALE_RE = re.compile(r"一半|倍(?!根号)")  # 二倍根号五 is 2√5, a coefficient, not a scaling
_OUTSIDE_RE = re.compile(r"外侧|两侧|两边|之外|以外")
_REL_OP = {"<": "lt", ">": "gt", "=": "eq", "＜": "lt", "＞": "gt", "＝": "eq", "≤": "le", "≥": "ge", "≠": "ne",
           "\\le": "le", "\\leq": "le", "\\leqslant": "le", "\\ge": "ge", "\\geq": "ge", "\\geqslant": "ge",
           "\\lt": "lt", "\\gt": "gt", "\\ne": "ne", "\\neq": "ne"}
_FLIP = {"lt": "gt", "gt": "lt", "le": "ge", "ge": "le", "eq": "eq", "ne": "ne"}
_IV = r"(?:\\left)?\s*([\[(])\s*([^,\[\]()]+?)\s*,\s*([^,\[\]()]+?)\s*(?:\\right)?\s*([\])])"
_IV_RE = re.compile(_IV)
_IN_IV_RE = re.compile(r"(?:\\in|∈)\s*((?:" + _IV + r"\s*(?:\\cup|∪)?\s*)+)")
_CONST_RE = re.compile(r"\s*(-?)\s*(?:(\d+(?:\.\d+)?)|\\[dt]?frac\{(\d+)\}\{(\d+)\})\s*")
_LIT_RE = re.compile(r"(-\s*)?(?:\\[dt]?frac\{(\d+)\}\{(\d+)\}|(?<![\d.])(\d+)\s*/\s*(\d+)(?![\d.])|(?<![\d.])(\d+(?:\.\d+)?)(?![\d.]))")
_MINUS_AFTER = set("=([{,，<>:：;；") | {" ", "\t"}


def _lit_value(text: str, m: re.Match) -> str | None:
    """The signed value of one ``_LIT_RE`` match in ``text`` (None: an unsigned plain number)."""
    neg, a, b, c, d, plain = m.groups()
    if neg:
        k = m.start() - 1
        while k >= 0 and text[k] == " ":
            k -= 1
        if k < 0 or text[k] in _MINUS_AFTER:
            neg = True
        elif text[k].isalpha() and text[k].isascii():  # after a command (\le -2, \in -3) but not x-2
            j = k
            while j >= 0 and text[j].isascii() and text[j].isalpha():
                j -= 1
            neg = j >= 0 and text[j] == "\\"
        else:
            neg = False
    try:
        if a is not None:
            v = Fraction(int(a), int(b))
        elif c is not None:
            v = Fraction(int(c), int(d))
        elif neg:
            v = Fraction(plain)
        else:
            return None  # a plain unsigned number is already in ``digits``
    except (ValueError, ZeroDivisionError):
        return None
    return str(-v if neg else v)


def signed_literals(text: str) -> set[str]:
    """Signed whole values written in a formula or text: ``\\frac{2}{5}`` → 2/5, ``1/2`` → 1/2, ``-4`` → -4 and
    ``-\\frac{1}{4}`` → -1/4 (a minus counts only at the start or after ``=`` ``(`` ``,`` ``<`` …, not in ``6-4``)."""
    text = _nfkc(text or "")
    return {v for m in _LIT_RE.finditer(text) if (v := _lit_value(text, m)) is not None}


def _ordered_numbers(tex: str) -> list[str]:
    """The values of a formula in the order they are written: a signed fraction / negative literal as one
    value at its place (``(\\frac{5}{2})^2…=-\\frac{1}{4}`` → 5/2, 2, 5, 5/2, 6, -1/4), else plain numbers."""
    tex = _nfkc(tex)
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for m in _LIT_RE.finditer(tex):
        v = _lit_value(tex, m)
        if v is not None:
            found.append((m.start(), v))
            taken.append((m.start(), m.end()))
    for m in _EQ_NUM_RE.finditer(tex):
        if not any(a <= m.start() < b for a, b in taken):
            found.append((m.start(), cl.numval(m.group())))
    return [v for _, v in sorted(found)]


def _is_rational(v: str) -> bool:
    try:
        Fraction(v)
        return True
    except (ValueError, ZeroDivisionError):
        return False


def _const(side: str) -> str | None:
    m = _CONST_RE.fullmatch(side)
    if m is None:
        return None
    minus, num, a, b = m.groups()
    v = Fraction(num) if num is not None else Fraction(int(a), int(b))
    return str(-v if minus else v)


def board_comparisons(tex: str) -> set[tuple[str, str]]:
    """(op, constant) for every relation of a board formula with a plain number on one side, as the number's
    side reads it: ``x<2`` → (lt, 2); ``-1<x<4`` → (gt, -1), (lt, 4); ``-4<0`` → (gt, -4), (lt, 0)."""
    tex = cl.unwrap(tex)
    out: set[tuple[str, str]] = set()
    for m in _IN_IV_RE.finditer(tex):  # x\in(-1,4), x\in(-\infty,2)\cup(3,+\infty)
        for iv in _IV_RE.finditer(m.group(1)):
            lo, hi = _const(iv.group(2)), _const(iv.group(3))
            if lo is not None:
                out.add(("ge" if iv.group(1) == "[" else "gt", lo))
            if hi is not None:
                out.add(("le" if iv.group(4) == "]" else "lt", hi))
    for seg, _ in cl.split_eq(tex):
        rels = cl.relation_positions(seg)
        if not rels:
            continue
        cuts = [0] + [x for m in rels for x in (m.start(), m.end())] + [len(seg)]
        sides = [seg[cuts[k]:cuts[k + 1]] for k in range(0, len(cuts), 2)]
        for k, m in enumerate(rels):
            op = _REL_OP.get(m.group())
            if op is None:
                continue
            lhs, rhs = _const(sides[k]), _const(sides[k + 1])
            if rhs is not None:
                out.add((op, rhs))
            if lhs is not None:
                out.add((_FLIP[op], lhs))
    return out


def _term_value(term: str) -> Fraction | None:
    from .compiler import zh_number

    v = term if term[:1].isdigit() else zh_number(term)
    try:
        return Fraction(v) if v is not None else None
    except (ValueError, ZeroDivisionError):
        return None


def _signed_value(m: re.Match) -> str | None:
    """The value of a ``_SIGNED_RE`` match as ``numval``: 负二 → -2, 三分之一 → 1/3, 百分之二十 → 1/5."""
    neg, den, num, pct, plain = m.groups()
    if den is not None:
        d, n = _term_value(den), _term_value(num)
        if d is None or n is None or d == 0:
            return None
        v = n / d
    elif pct is not None:
        p = _term_value(pct)
        if p is None:
            return None
        v = p / 100
    else:
        p = _term_value(plain)
        if p is None:
            return None
        v, neg = p, "负"
    return str(-v if neg else v)


def _interval_tex(lo: str | None, hi: str | None, closed) -> str:
    def end(x: str | None) -> str:
        if x in ("-inf", None):
            return "-\\infty"
        if x == "inf":
            return "+\\infty"
        return _scalar_tex(x)

    l_br = "[" if closed and closed[0] else "("
    r_br = "]" if closed and closed[1] else ")"
    return f"{l_br}{end(lo)},{end(hi)}{r_br}"


def _scalar_tex(expr: str) -> str:
    """A scalar expression of the parser (``3/2``, ``sqrt(2)``, ``-pi/2``, ``2**3``) as LaTeX."""
    tex = re.sub(r"sqrt\(([^()]*)\)", r"\\sqrt{\1}", expr)
    tex = re.sub(r"\bpi\b", r"\\pi", tex)
    return tex.replace("**", "^").replace("*", "\\cdot ")


# ---------------------------------------------------------------- scheme (both tiers)


def check_scheme(c: "_Compiler", scheme: LessonScheme) -> None:
    """The stanzas of a model-written lesson follow its scheme (V05-ARCH §3.2): same ids in the same order,
    same titles and briefs. A mismatch is an error (the prep pipeline passes the scheme only for lessons a
    model wrote); a different ``aim`` is a warning."""
    def same(a: str | None, b: str | None) -> bool:
        return " ".join((a or "").split()) == " ".join((b or "").split())

    s = c.script
    ids, want = [st.id for st in s.stanzas], [p.id for p in scheme.parts]
    if ids != want:
        c.err(s.stanzas[0].line if s.stanzas else s.line, None,
              f"stanza 和课纲对不上：脚本是 {' '.join(ids) or '（无）'}，课纲是 {' '.join(want)}；请按课纲的段落顺序写")
    parts = {p.id: p for p in scheme.parts}
    for st in s.stanzas:
        part = parts.get(st.id)
        if part is None:
            continue
        if not same(st.title, part.title):
            c.err(st.line, None, f"stanza {st.id} 的标题「{st.title}」和课纲的「{part.title}」不一致")
        if not same(st.brief, part.brief):
            c.err(st.brief_line or st.line, None,
                  f"stanza {st.id} 的 brief「{st.brief or '（没写）'}」和课纲的「{part.brief}」不一致")
    if s.aim is not None and not same(s.aim, scheme.aim):
        c.warn(s.aim_line or s.line, None, f"aim「{s.aim}」和课纲的核心问题「{scheme.aim}」不一致")


def is_live_qa(sec: Section) -> bool:
    """A ``qa live<k>`` branch: a live answer compiled together with the lesson (``jot quote`` lives here)."""
    return sec.kind == "qa" and bool(_LIVE_QA.fullmatch(sec.id))


def bound_positions(fn: str, nargs: int) -> set[int]:
    """Argument positions of a calc top-level operator that name a bound variable (``sum(a(k), k, 1, 10)``:
    position 1); ``solve`` / ``roots`` take the unknowns from position 1 on."""
    if fn in ("solve", "roots"):
        return set(range(1, nargs))
    return {_BOUND_ARGS[fn]} if fn in _BOUND_ARGS and nargs > _BOUND_ARGS[fn] else set()
