"""``compile(script, kernel, anchors) -> Lesson`` (unbaked). MVP-ARCH §4.1–§4.3, §9.2;
figure kinds ``plot2d`` and ``chem``: docs/V02-ARCH.md §2; ``pedigree`` and ``mol3d``:
docs/V03-ARCH.md §2.

The compiler never does geometry, calculus, chemistry or genetics itself: coordinates, values,
readings, tables, coefficients, genotypes, shapes and relation checks all come from the
``KernelPort``. It enforces the six rules of §4.1 (per figure kind: V02-ARCH §2.4, V03-ARCH §2.4)
and reports every violation with its source line (``ScriptError``); non-fatal findings end up in
``Lesson.warnings``.

Rule 2 (every number comes from the problem text or from a kernel slot) covers, as errors, the
Arabic numbers of the narration, of ``jot`` / ``meas`` payloads and of ``eq`` lines (there 0 and 1
and the index of a name are free), and the numbers on ``solid`` / ``func`` / ``span`` / ``rxn`` /
``mol`` lines (not those of ``ind`` / ``mate`` / ``let``: the digits of an individual are its name).
Numbers the narration or a ``jot`` writes as Chinese numerals (「最大值是五」) are checked
against the problem text and the facts of the lesson's figures and reported as warnings: that scan
reads free text (``spoken_numbers``), so it advises and does not stop the build.

Unbaked means: every ``Utt`` has ``audio=None, dur=0, timing="interp", times=[]`` and every op
``t=0, dur=0``. ``bake`` fills those in.

v0.5 (docs/V05-ARCH.md §2): figure kinds ``calc``, ``line1d`` (the compiler fills ``LineScene.given``
before the kernel sees it) and ``diagram``; the ops ``tab``, ``pic``, ``line.mark`` (``mark #tag``, rule 4:
the quote must match the block exactly), inline emphasis (``Run.mark``), ``jot term`` / ``quote``, ``#tag``
(unique, defined before ``mark`` uses it), ``aim`` / ``brief``, and the scheme rules when a scheme is given.
A ``tier general`` script relaxes rule 2 into rules G1–G8: the board may carry literal numbers and
formulas, and every checkable claim goes through ``KernelPort.vet`` (``general.py``). The exact tier is
unchanged: p01–p06 compile to the same bytes as in v0.4.

v0.6 (docs/V05-ARCH.md §3.4, §4.4; docs/handoff/V06-A.md, V06-B.md): ``poll`` blocks (rules P1–P4 and the page copy
are in ``poll.py``; their sentences are compiled here as sections of kind ``poll``), the ops ``swap #tag`` /
``wipe #tag`` / ``page`` (the tag must be on the board at that moment: defined before, not wiped, not left on an
earlier page; ``swap`` rewrites a ``jot`` or ``eq`` block, never a table), the imported names of a live answer's
``% `` calc block (``FigBlock.imports``, folded into ``let`` lines with ``parser.fold_imports``), and
``partial=True`` for a streamed lesson compiled stanza by stanza (no rule 6, no qa structure, no G5, the scheme cut
to the stanzas written so far).

v0.8 (docs/handoff/V08-0.md): the figure kind ``plane2d`` is dispatched to ``boardscript/plane.py`` (rule 1 inside
the block, the numbers rule 2 checks, entity strings, which entities ``meas`` may write at; WP8-D fills it); its
relation marks (``mark P.rt(A,H,B)`` …) use the same kernel checks as solid3d (rule 3). A plot2d ``param`` (slider)
name may be used in the function bodies. ``pic gen := 图注`` makes an ``OpPic`` with ``gen`` when the compile option
``pic_gen`` is on (default off: the line is dropped with a warning, so a model that writes one is not sent back to
repair); at most ``PIC_GEN_MAX`` per lesson, stanzas only.

v1.1 (docs/V11-ARCH.md §4.3): drawing in a live answer. The asks a live answer drew (``FigBlock.live_lines``: under
``% on F`` or in the new figure ``Y``) are free of rule 6, those of the calc block ``Z`` are not; every other rule is
unchanged. A plane2d figure that begins with ``flat F BDE …`` is checked by ``plane.flat_pts`` and folded by
``plane.flat_fold`` (next to ``_fold_net``); both are looked up on ``boardscript.plane`` at compile time
(``_plane_hook``), and while that module has none the line is reported as not supported.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from contracts import (
    COLUMN_W,
    CONTRACT_VERSION,
    AnchorBlock,
    AnchorIndex,
    AnchorLine,
    Call,
    Claim,
    KernelPort,
    KernelResult,
    Lesson,
    LessonScheme,
    Material,
    PIC_GEN_MAX,
    PIC_GEN_QUAD,
    VetVerdict,
)

from .errors import Diag, ScriptError
from .nodes import Action, Cue, FigBlock, Ref, Say, Script, Section, Slot, slot_form
from .parser import (
    ANGLE_SOURCES,
    CALC_FNS,
    CALC_RELS,
    EVENT_WORDS,
    FACT_REF_RE,
    FUNC_FNS,
    IDENT_RE,
    IND_ID_RE,
    MODELS,
    MODES,
    MOL_SIG,
    PED_SIG,
    RIM_KEYS,
    ROUND_TEMPLATES,
    SCALAR_FNS,
    SHAPES,
    emphasis,
    fold_imports,
    formula_elements,
    parse,
    species_id,
    split_points,
)
from . import arith
from . import claims as cl
from . import general as gen
from . import net as nets
from . import plane as planes
from . import poll as polls
from . import say_units
from .quote import find_quote, normalize, span_quad

QA_VERBS = {"pulse", "mark", "show", "jot", "meas", "grid"}  # §9.2, V02-ARCH §2.3
# v0.6: a poll's sentences write like a qa answer, plus formulas and tables (no swap / wipe / page: the main
# board stays a function of the clock whatever the student answers)
POLL_VERBS = QA_VERBS | {"eq", "tab"}
LINE_ENTS = "axis、set(集合名)、点名"
DIAGRAM_ENTS = "图形名、点名、all"
SET_FACT_KINDS = ("interval", "set", "points")  # what `from W.s` of a line1d may take
OPEN_RULES = ("error", "warn")
RESERVED_QA = {"_fallback", "_filler"}
FULL_PAGE = (0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0)

CJK_RE = re.compile(r"[⺀-鿿豈-﫿＀-￯]")
# fact kinds that are one number (FIX3 §5: the arithmetic a line states with them is evaluated)
NUMERIC_KINDS = frozenset({"length", "angle", "scalar", "area", "volume", "count", "oxstate", "bondangle"})
# which asks may be written under an individual / beside a bond angle (FIX3 §5): the fact must be about that one
PED_MEAS_FNS = ("geno", "prob", "cond")
FACT_CALL_RE = re.compile(r"\s*([A-Za-z_]\w*)\(\s*([^,()\s]+)")
_LATIN_OR_DIGIT = re.compile(r"[A-Za-z0-9]")  # in an NFKC-folded quote (strict_quotes)
# a number that is not the digits of a point name (A1, A_1, A_{1}) and not the tail of another number
NUM_RE = re.compile(r"(?<![A-Z])(?<![A-Z]_)(?<![A-Z]_\{)(?<![\d.])\d+(?:\.\d+)?")


# a number of a scalar expression (not the digits of a name such as x1)
EXPR_NUM_RE = re.compile(r"(?<![A-Za-z_\d.])\d+(?:\.\d+)?")
# a number written by hand on an `eq` line: as NUM_RE, and the index of a variable (x_1, x_{2}) is a name too
EQ_NUM_RE = re.compile(r"(?<![A-Z])(?<![A-Za-z]_)(?<![A-Za-z]_\{)(?<![\d.])\d+(?:\.\d+)?")
EQ_FREE = frozenset({"0", "1"})  # f'(x)=0, x^2+1: structure of a formula, not a computed value
# Structural numbers of a formula, free like 0 and 1 (PREP-HARNESS §11 item 28): a square or cube written as a power
# (AB^2, PA^{2}, r^3), the full turn 2\pi (C=2\pi r, \theta=\frac{2\pi r}{l}) and the 2 of the law of cosines (2ab\cos C,
# \frac{b^2+c^2-a^2}{2bc} beside a \cos). Without them a problem whose text has no 2 could never write a^2+b^2=c^2, the
# arc of a lateral net or the law of cosines; the numbers themselves still come from the problem or from slots.
POWER_RE = re.compile(r"\^(?:[23](?![\d.])|\{[23]\})|(?<![\d.])2(?=\s*(?:\\pi(?![A-Za-z])|π))")
_SIDES = r"\s*(?:\\cdot|\\times)?\s*[A-Za-z][A-Za-z'_\s]*(?:(?:\\cdot|\\times)\s*[A-Za-z][A-Za-z'_\s]*)*"
COS_TWO_RE = re.compile(rf"(?<![\d.])2(?={_SIDES}\\cos)|(?<=\{{)2(?={_SIDES}\}})")


def _no_powers(text: str) -> str:
    """``text`` with the free structural numbers above taken out (a square / cube exponent, the 2 of 2 pi and of the
    law of cosines)."""
    out = POWER_RE.sub(lambda m: "^{}" if m.group().startswith("^") else "", text)
    return COS_TWO_RE.sub("", out) if "\\cos" in out else out

# ---- Chinese numerals in the narration (rule 2 at warning level, see ``_check_spoken``)
_ZH_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_UNIT = {"十": 10, "百": 100, "千": 1000}
_ZH = "零〇一二两三四五六七八九十百千万亿"
ZH_NUM_RE = re.compile(rf"[{_ZH}]+(?:点[零〇一二三四五六七八九]+)?")
# Words that contain a numeral but state no quantity; they are blanked before the scan.
ZH_WORD_RE = re.compile(
    rf"第[{_ZH}]+"  # ordinals: 第二问, 第一步
    rf"|[{_ZH}]+(?:角形|角函数|角板|角锥|角双锥|棱柱|棱锥|棱台|边形|面角|面体|视图|象限|等分|线合一|元酸|元碱)"  # 三角形, 四棱锥, 二面角, 三角锥形
    rf"|[{_ZH}]+倍角"  # 二倍角（公式）, 三倍角: the name of a formula
    r"|[一二三四五六七八九十]+(?:氧|氯|硫|氟|溴|碘|氮|氢|硼|碳)化(?:[一二三四五六七八九十]+(?=[一-鿿]))?"  # 二氧化锰, 四氧化三铁
    r"|[一二三四五六七八九十]+水合|过二硫酸|四舍五入|十字|十分(?!之)|千万|万一|万能|百分(?:比|之)"  # 百分之二十: the 20 is the value
)
# A small count followed by a measure word counts things in the explanation (两个零点, 分三步, 这四个值);
# it is not a value of the problem. Counts of ten and more, and counts of particles, are checked.
ZH_MEASURE = "个条种段步样项次张句道问类组对遍行列边侧端点处层份根只位名块片头件批套颗粒滴支把本页章节题式者弯圈轮回趟眼声口面角线数部方极岸旁级环格元阶维"
ZH_PARTICLE_RE = re.compile(r"个.{0,3}(?:电子|原子|分子|离子|质子|中子)")


def zh_number(run: str) -> str | None:
    """Value of a run of Chinese numerals as the string rule 2 compares (``十六`` -> ``16``,
    ``一点五`` -> ``1.5``, ``二零二五`` -> ``2025``); None when it is not one number (``三四`` 个)."""
    head, _, frac = run.partition("点")
    if frac:
        frac = "".join(str(_ZH_DIGIT[ch]) for ch in frac)
    if all(ch in _ZH_DIGIT for ch in head):  # digit by digit: 二, 二零二五
        if len(head) > 1 and not head.startswith(("零", "〇")) and "零" not in head and "〇" not in head and not frac:
            return None  # 三四 (three or four), 一一: not a number
        whole = int("".join(str(_ZH_DIGIT[ch]) for ch in head))
    else:
        whole = section = digit = 0
        seen_digit = False
        for ch in head:
            if ch in _ZH_DIGIT:
                if seen_digit and _ZH_DIGIT[ch] and digit:
                    return None  # 十三四: two digits in a row
                digit, seen_digit = _ZH_DIGIT[ch], True
            elif ch in _ZH_UNIT:
                section += (digit if seen_digit and digit else 1 if not seen_digit else 0) * _ZH_UNIT[ch]
                digit, seen_digit = 0, False
            else:  # 万, 亿
                whole = (whole + section + digit or 1) * (10 ** 4 if ch == "万" else 10 ** 8)
                section = digit = 0
                seen_digit = False
        whole += section + digit
    return f"{whole}.{frac}" if frac else str(whole)


# FIX4 #4: financial numerals (叁、玖、捌…) and 廿 / 卅 / 卌 read as the plain ones; the words that
# merely contain such a character are blanked first.
_FIN_WORDS = re.compile(r"大陆|陆地|着陆|陆续|队伍|收拾|拾取|放肆|肆意")
_FIN = {"壹": "一", "贰": "二", "貳": "二", "叁": "三", "參": "三", "叄": "三", "肆": "四", "伍": "五", "陆": "六",
        "陸": "六", "柒": "七", "捌": "八", "玖": "九", "拾": "十", "佰": "百", "仟": "千", "廿": "二十", "卅": "三十",
        "卌": "四十"}
_FIN_RE = re.compile("|".join(_FIN))
# English number words (FIX4 #4); a point is one capital letter, so a word never clashes with a name.
EN_NUMBERS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "thousand": 1000, "million": 10 ** 6,
    "billion": 10 ** 9, "dozen": 12, "half": 0.5, "twice": 2, "thrice": 3, "double": 2, "triple": 3,
}
EN_NUMBER_RE = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted(EN_NUMBERS, key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
# A Roman numeral that names a generation of a pedigree (Ⅱ-2, Ⅲ1, Ⅱ代) is a name, not a number.
_ROMAN_NAME = re.compile(r"\s*[-－‐–—]?\s*\d|\s*代")


def fold_numerals(text: str) -> str:
    """``text`` with financial numerals and 廿 / 卅 / 卌 written as plain Chinese numerals."""
    text = _FIN_WORDS.sub(lambda m: " " * len(m.group()), text)
    return _FIN_RE.sub(lambda m: _FIN[m.group()], text)


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def english_numbers(text: str) -> list[tuple[str, str]]:
    """(word, value) for every English number word (``seven``, ``nine hundred`` gives two)."""
    return [(m.group(), _num(EN_NUMBERS[m.group().lower()])) for m in EN_NUMBER_RE.finditer(text)]


def symbol_numbers(text: str) -> list[tuple[str, str]]:
    """(character, value) for every number symbol that NFKC does not turn into Arabic digits: Roman
    numerals (Ⅶ), negative circled numbers (❼) and the like. ①, ⑦, ² and fullwidth digits become
    Arabic digits under NFKC and are checked as such. A Roman numeral that names a pedigree
    generation (Ⅱ-2) is skipped."""
    out = []
    for i, ch in enumerate(text):
        if ch.isascii() or unicodedata.category(ch) not in ("No", "Nl"):
            continue
        if any(c.isdigit() and c.isascii() for c in _nfkc(ch)):
            continue
        value = unicodedata.numeric(ch, None)
        if value is None:
            continue
        if "\u2160" <= ch <= "\u2188" and _ROMAN_NAME.match(text, i + 1):
            continue
        out.append((ch, _num(value)))
    return out


def spoken_numbers(text: str, keep_counts: str = "") -> list[tuple[str, str]]:
    """(numeral as written, its value) for every Chinese numeral in ``text`` that states a
    quantity: not part of a word (三角形, 第二问, 二氧化锰), not a small count before a measure word.
    Financial numerals and 廿 / 卅 count too (FIX4 #4). ``keep_counts``: measure words whose small counts
    are kept anyway (the general tier's counting lessons, FIX5 #8: 「其余的人有五种排法」)."""
    text = ZH_WORD_RE.sub(lambda m: " " * len(m.group()), fold_numerals(text))
    out = []
    for m in ZH_NUM_RE.finditer(text):
        value = zh_number(m.group())
        if value is None:
            continue
        rest = text[m.end():]
        small = "." not in value and int(value) < 10
        if small and rest[:1] and rest[0] in ZH_MEASURE and not ZH_PARTICLE_RE.match(rest) and not rest.startswith("根号") \
                and rest[0] not in keep_counts:
            continue  # (三根号二 is 3√2, not three roots)
        out.append((m.group(), value))
    return out

# Argument kinds of the v0.2 operators, for rule 1 inside the fig block ("defined before used").
# F function, P point, I interval (`span` or an earlier ask), S scalar expression, N an index;
# E element, M species id, D species id or a side (left / right). Only the positions listed are
# checked; the number of arguments and what they mean is the kernel's business.
PLOT_SIG = {
    "deriv": "F", "at": "FS",
    "expr": "F", "factored": "F", "incr": "F", "decr": "F", "root": "FN", "piece": "FN", "value": "FS", "val": "S",
    "interval": "I", "max": "FI", "min": "FI", "argmax": "FI", "argmin": "FI",
    "pos": "FI", "neg": "FI", "rising": "FI", "falling": "FI", "localmax": "FP", "localmin": "FP", "eq": "SS",
}
CHEM_SIG = {
    "ox": "EM", "gain": "EM", "loss": "EM", "lcm": "SS", "coef": "M", "transfer": "", "atoms": "ED", "val": "S",
    "equation": "",
    "reduced": "E", "oxidized": "E", "oxidant": "M", "reductant": "M", "conserved": "", "balanced": "", "eq": "SS",
}
PLOT_ENTS = "axes、函数名、点名、span、arc(f,i)、zone(f,i)、drop(A)、tan(A)、level(A)"
CHEM_ENTS = "eqn、物质 id、coef(物质)、coefs、eqsign、ox(元素)、ox(元素,物质)、bridge(元素)、wire"
PED_ENTS = "chart、gen(n)、个体编号、pair(甲,乙)、kids(甲,乙)、ring(个体)、legend"
MOL_ENTS = "mol(分子)、lp(分子)、ang(分子)、cage(分子)、shape(分子)"
MOL_PARTS = ("mol", "lp", "ang", "cage", "shape")
TABLE_KINDS = ("plot2d", "pedigree")  # figures whose kernel result carries tables (`grid`)
TURN_KINDS = ("solid3d", "mol3d")  # figures drawn through the 3D camera (`view`)
MARK_KINDS = ("solid3d", "plane2d")  # figures with relation marks (`mark F.rt(…)`; plane2d from v0.8)
PIC_GEN_W, PIC_GEN_H = 1024, 768  # v0.8 `pic gen`: the image size asked for (TEACH §11.4); the card keeps this aspect


def genotypes(alleles: Sequence[str]) -> frozenset[str]:
    """Every way to write a genotype with these allele letters (V03-ARCH §2.1): autosomal ``AA``
    ``Aa`` ``aa`` (dominant letter first), X-linked ``XAXA`` ``XAXa`` ``XaXa`` ``XAY`` ``XaY``.
    Which of them make sense under the mode of the chart is the kernel's business."""
    d, r = alleles
    return frozenset({d + d, d + r, r + r, f"X{d}X{d}", f"X{d}X{r}", f"X{r}X{r}", f"X{d}Y", f"X{r}Y"})


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def _plane_hook(name: str):
    """``plane.flat_pts`` / ``plane.flat_fold`` (v1.1, written by WP11-2 in ``boardscript/plane.py``), or None while
    that module has no such function. Looked up at every call, so a ``plane.py`` that brings them needs no change
    here."""
    fn = getattr(planes, name, None)
    return fn if callable(fn) else None


@dataclass
class _Fig:
    block: FigBlock
    result: KernelResult
    edges: set[frozenset[str]]  # solid3d: the segments that exist (edges and declared segs)
    used: set[str] = field(default_factory=set)  # asks referenced by slots

    @property
    def kind(self) -> str:
        return self.block.scene.kind


@dataclass
class _Tag:
    """A block that defines a ``#tag`` (v0.5), for ``mark #tag``."""

    kind: str  # text | math | tab
    src: str  # text block: its runs' ``s`` joined; formula: its tex
    sec: int
    say: int
    at: int
    line: int
    history: list[tuple[tuple[int, int, int], str]] = field(default_factory=list)  # v0.6 swap: (when, new src)

    def src_at(self, here: tuple[int, int, int]) -> str:
        """The block's source at a moment of the main track (after the swaps up to it)."""
        return next((src for when, src in reversed(self.history) if when <= here), self.src)


@dataclass
class Compiled:
    lesson: Lesson
    results: dict[str, KernelResult]  # figure name -> kernel output
    diags: list[Diag]  # warnings (errors raise)
    vet: list[tuple[Claim, VetVerdict]] = field(default_factory=list)  # general tier: every claim and its verdict


class _Compiler:
    def __init__(self, script: Script, kernel: KernelPort, anchors, problem_text: str | None,
                 materials: Mapping[str, Material] | None, strict_checks: bool, strict_quotes: bool = False,
                 scheme: LessonScheme | None = None, open_rule: str = "warn", vet_budget_ms: int = gen.PREP_BUDGET_MS,
                 partial: bool = False, pic_gen: bool = False):
        self.script, self.kernel = script, kernel
        self.partial = partial
        self.pic_gen = pic_gen  # v0.8: generated pictures are switched on (OFF by default)
        self.pic_count = 0
        self.poll_scope: dict[int, tuple[int, int]] = {}  # poll section index -> (its after stanza, its ask section)
        self.poll_literals: list = []  # (Value, poll id, line): general-tier literal answers, checked after vetting
        self._wipes: dict[str, list[tuple[tuple[int, int, int], int]]] = {}  # tag -> [(when, line)]
        self._pages: list[tuple[tuple[int, int, int], int]] = []  # [(when, line)] of every `page`
        self.problem_text, self.strict_checks = problem_text, strict_checks
        self.strict_quotes = strict_quotes
        if open_rule not in OPEN_RULES:
            raise ValueError(f"open_rule must be one of {OPEN_RULES}, not {open_rule!r}")
        self.scheme, self.open_rule, self.vet_budget_ms = scheme, open_rule, vet_budget_ms
        self.general = script.tier == "general"
        self.gen = gen.GeneralTier(self) if self.general else None
        self.tags: dict[str, _Tag] = {}
        self.vet_log: list[tuple[Claim, VetVerdict]] = []
        self._pos = (0, 0, 0)  # (section index, say index, cue offset) of the action being compiled
        self._sec: Section | None = None
        self.diags: list[Diag] = []
        self.figs: dict[str, _Fig] = {}
        self.broken: set[str] = set()  # figures already reported; do not cascade "unknown figure"
        self.folded: dict[str, object] = {}  # v0.6: live calc blocks as the kernel saw them (imports folded in)
        self.kernel_warnings: list[str] = []
        self.numbers: set[str] = set()
        self._running: arith.Number | None = None  # what the last board line left for a line that begins with "="
        self._known: set[str] | None = None  # numbers of the problem text and of every kernel fact (lazy)
        if isinstance(anchors, Mapping):  # a parsed index.json
            anchors = AnchorIndex.model_validate(anchors)
        indexes = [anchors] if isinstance(anchors, AnchorIndex) else list(anchors or [])
        self.aliases = [alias for alias, _ in script.uses]
        self.index: dict[str, AnchorIndex] = {  # in `use` order; None = a material without anchors
            alias: ix if isinstance(ix, AnchorIndex) else AnchorIndex.model_validate(ix)
            for alias, ix in zip(self.aliases, indexes) if ix is not None}
        self.materials: dict[str, Material] = {}
        for alias in self.aliases:
            if materials and alias in materials:
                self.materials[alias] = materials[alias]
            elif alias in self.index:
                ix = self.index[alias]
                text = "\n".join(ln.text for b in ix.blocks for ln in b.lines)
                self.materials[alias] = Material(id=ix.material, kind="photo" if ix.pages else "text",
                                                 pages=ix.pages, text=text)

    def err(self, line: int, rule: int | None, msg: str) -> None:
        self.diags.append(Diag(line, rule, msg))

    def warn(self, line: int, rule: int | None, msg: str) -> None:
        self.diags.append(Diag(line, rule, msg, "warning"))

    # ------------------------------------------------------------ driver

    def run(self) -> Lesson:
        s = self.script
        for fb in s.figs:
            self._fig(fb)
        self._numbers()
        if s.aim is not None:
            self._head_text(s.aim, s.aim_line or s.line, "aim ")
        sections = list(s.stanzas) + list(s.qas)
        stanzas = [{"id": sec.id, "title": sec.title, "utts": self._utts(sec, sec.id, i), "brief": sec.brief}
                   for i, sec in enumerate(s.stanzas)]
        qas = [{"id": sec.id, "triggers": sec.triggers, "utts": self._utts(sec, f"qa.{sec.id}", len(s.stanzas) + i)}
               for i, sec in enumerate(s.qas)]
        poll_list = polls.compile_polls(self, stanzas)
        for sec in sections:
            if sec.brief is not None:
                self._head_text(sec.brief, sec.brief_line or sec.line, "brief ")
        if self.general:  # FIX5 #13: titles are shown in the scheme rail too (exact tier: unchanged)
            for sec in s.stanzas:
                if sec.title:
                    self._head_text(sec.title, sec.line, "stanza 标题")
        self._structure()
        if not self.partial:  # a streamed lesson: the asks of later stanzas are not written yet
            self._rule6()
        if self.scheme is not None:
            scheme = polls.scheme_prefix(self.scheme, [st.id for st in s.stanzas]) if self.partial else self.scheme
            gen.check_scheme(self, scheme)
        if self.gen is not None:
            self.vet_log = self.gen.finish()
            if self.partial:  # rule G5 reads the recap, which a streamed lesson writes last
                self.diags = [d for d in self.diags if "[规则G5]" not in d.msg]
        polls.finish(self)
        errors = [d for d in self.diags if d.severity == "error"]
        if errors:
            raise ScriptError(errors)
        warnings = [f"第{line}行 !unsupported：{why}（本课不带图）" for why, line in s.unsupported]
        warnings += self.kernel_warnings + [str(d) for d in self.diags]
        lesson = {
            "v": CONTRACT_VERSION, "id": s.id or "lesson", "title": s.title, "column_w": COLUMN_W,
            "warnings": warnings, "materials": self.materials,
            "figs": {name: f.result.fig for name, f in self.figs.items()},
            "stanzas": stanzas, "qas": qas, "tier": s.tier, "aim": s.aim,
        }
        if poll_list:
            lesson["polls"] = poll_list
        return Lesson.model_validate(lesson)

    def problem_string(self) -> str:
        """The problem text as the lesson knows it (rule 2's text; the vet basis)."""
        if self.problem_text is not None:
            return self.problem_text
        return "\n".join(m.text for m in self.materials.values() if m.text)

    def _head_text(self, text: str, line: int, where: str) -> None:
        """``aim`` / ``brief``: rule 2 in the exact tier; in the general tier a number that is neither in the
        problem text nor a kernel value is reported as a warning (these lines carry no vet mark)."""
        if not self.general:
            self._check_numbers(text, line, where)
            return
        self._check_spoken(text, line, where)
        known = self._known_numbers()
        for num in sorted({m.group() for m in NUM_RE.finditer(_nfkc(text))} - known):
            self.warn(line, 2, f"{where}里的数 {num} 既不在题目原文里，也不是内核算出的值")

    def _structure(self) -> None:
        s = self.script
        if not s.stanzas:
            self.err(s.line, None, "脚本里没有任何 stanza")
        for sec in s.stanzas + s.qas:
            if not sec.says:
                self.err(sec.line, None, f"{sec.kind} {sec.id} 下面没有讲稿（>）")
        if self.partial:  # V05-ARCH §3.5: the qa branches are written last; a streamed stanza has a temporary _fallback
            return
        for qa in s.qas:
            if qa.id.startswith("_"):
                if qa.id not in RESERVED_QA or qa.triggers:
                    self.err(qa.line, None, "下划线开头的 qa 只有 _fallback 和 _filler，且不带触发短语")
            elif not qa.triggers:
                self.err(qa.line, None, f"qa {qa.id} 至少要有一个触发短语")
            elif len(qa.says) > 3:
                self.err(qa.line, None, f"qa {qa.id} 有 {len(qa.says)} 句，问答分支只能有 1–3 句")
        if not any(qa.id == "_fallback" for qa in s.qas):
            self.err(s.line, None, "缺少 qa _fallback（每课必须有一条兜底回答）")

    # ------------------------------------------------------------ model layer

    def _fig(self, fb: FigBlock) -> None:
        sc = fb.scene
        if not self._model_ok(fb):
            self.broken.add(sc.name)
            return
        if fb.imports:  # v0.6 live calc block: `% let t = W.a10` becomes `let t = <exact value>` for the kernel
            facts = {f"{name}.{k}": fact for name, fig in self.figs.items() for k, fact in fig.result.facts.items()}
            try:
                sc = fold_imports(fb, facts)
            except ScriptError as e:
                self.diags += e.diags
                self.broken.add(fb.scene.name)
                return
            for imp in fb.imports:
                head, _, name = imp.src.partition(".")
                self.figs[head].used.add(name)  # rule 6: an imported fact is used
            self.folded[sc.name] = sc
        if sc.kind == "plane2d" and getattr(sc, "net", None) is not None:  # 2026-12: an unfolded net of a solid
            sc = self._fold_net(sc)
            fb = replace(fb, scene=sc)  # marks (rule 3) re-solve the scene the kernel saw
        elif sc.kind == "plane2d" and getattr(sc, "flat", None) is not None:  # v1.1: points of a solid laid flat
            sc = _plane_hook("flat_fold")(self, sc)  # present: _plane_ok has checked
            fb = replace(fb, scene=sc)
        try:
            res = self.kernel.evaluate(sc)
        except Exception as e:  # KernelError lives in the kernel package; only its .line is used
            self.err(getattr(e, "line", None) or fb.line, None, f"内核无法求解图「{sc.name}」：{e}")
            self.broken.add(sc.name)
            return
        if res.fig.kind != sc.kind:
            self.err(fb.line, None, f"内核给图「{sc.name}」返回的是 {res.fig.kind}，脚本写的是 {sc.kind}")
            self.broken.add(sc.name)
            return
        self.kernel_warnings += [f"图 {sc.name}：{w}" for w in res.warnings]
        for chk in getattr(sc, "checks", []):
            got = res.checks.get(chk.name)
            if got is not None and not got.ok:
                msg = f"check {chk.name}：脚本写的是 {got.expected}，内核算出的是 {got.got}"
                if self.strict_checks:
                    self.err(chk.line, 6, msg + "；请改正")
                else:
                    self.warn(chk.line, 6, msg + "；以内核值为准")
        edges: set[frozenset[str]] = set()
        if sc.kind == "solid3d":
            edges = {frozenset(pair) for pair in res.fig.segs.values()}
            for face in res.fig.faces:
                edges |= {frozenset((a, b)) for a, b in zip(face, face[1:] + face[:1])}
        self.figs[sc.name] = _Fig(fb, res, edges)
        if self.gen is not None:
            self.gen.figure(fb, res)

    def _fold_net(self, sc):
        """``net F EBC ECD h=…`` → the scene the kernel reads: the chain in the solid's vertex order, the 2D names, the
        solid's exact coordinates of the chain's vertices and every param value as an exact expression (a fact
        ``W.x`` folded to its value, which counts as a use for rule 6). ``plane.check_scene`` has checked it all."""
        net = sc.net
        solid = self.figs[net.solid]
        given = {}
        for key, val in net.given.items():
            if FACT_REF_RE.fullmatch(val):
                head, _, name = val.partition(".")
                self.figs[head].used.add(name)
                val = self.figs[head].result.facts[name].exact
            given[key] = val
        body = solid.result.fig.round
        if net.cut and body is not None:  # the lateral surface of a cylinder / cone / frustum
            cut, _ = nets.side_cut(body, solid.result.fig.pts, net.cut)
            names = nets.side_names(body, solid.result.fig.pts, cut, net.laps or 1)
            coords = {v: tuple(x) for v, x in solid.result.pts_exact.items()}
            return sc.model_copy(update={"net": net.model_copy(update={
                "cut": cut, "names": [names], "given": given, "coords": coords,
                "axis": [body.bottom, body.top, body.kind]})})
        faces, _ = nets.chain(solid.result.fig.faces, net.faces)
        coords = {v: tuple(solid.result.pts_exact[v]) for f in faces for v in f}
        return sc.model_copy(update={"net": net.model_copy(update={
            "faces": faces, "names": nets.names(faces), "given": given, "coords": coords})})

    def _model_ok(self, fb: FigBlock) -> bool:
        """Rule 1 inside the fig block: every point and name is defined before it is used."""
        n0 = len(self.diags)
        {"solid3d": self._solid_ok, "plot2d": self._plot_ok, "chem": self._chem_ok,
         "pedigree": self._ped_ok, "mol3d": self._mol_ok, "calc": self._calc_ok, "line1d": self._line_ok,
         "diagram": self._diagram_ok, "plane2d": self._plane_ok}[fb.scene.kind](fb)
        return len(self.diags) == n0

    def _plane_ok(self, fb: FigBlock) -> None:
        """plane2d: ``plane.check_scene``; v1.1, a ``flat`` line first: ``plane.flat_pts`` checks its points against
        the solid figure (it reports and returns None when they are not F's, not coplanar or collinear, or a param has
        no value), and only then the rest of the block is checked."""
        flat = getattr(fb.scene, "flat", None)
        if flat is not None:
            flat_pts = _plane_hook("flat_pts")
            if flat_pts is None or _plane_hook("flat_fold") is None:
                self.err(flat.line, None, "flat 这一版还不支持（编译器里没有摊平立体图的功能）；另画平面图请改用 net 展开图，"
                                          "或者在课里的图上接着画")
                return
            if flat_pts(self, flat, flat.line) is None:
                return
        planes.check_scene(self, fb)

    def _calc_ok(self, fb: FigBlock) -> None:
        """calc (V05-ARCH §2.3.1): statements count from their line on. A name is a ``var``, a ``let``, an
        earlier ``ask`` or a function (where a function is an argument: ``value(a, 10)``); a top-level operator
        may bind a variable of its own (``sum(a(k), k, 1, 10)``). The parser has checked the namespace and the
        calls; the meaning is the kernel's."""
        sc = fb.scene
        scalars: set[str] = {imp.name for imp in fb.imports}  # vars, lets, asks; v0.6: names a live block imports
        funcs: set[str] = set()
        proves: set[str] = set()
        leaves = {"pi", "e", "inf"} | CALC_FNS | CALC_RELS

        def names(text: str, line: int, allowed: set[str]) -> None:
            for ident in dict.fromkeys(IDENT_RE.findall(text)):
                if ident in allowed or ident in leaves:
                    continue
                what = "是一条 prove，不是一个数" if ident in proves else "还没有定义（先写 var / let / ask 行）"
                self.err(line, 1, f"名字 {ident} {what}")

        stmts = [("var", d) for d in sc.vars] + [("func", d) for d in sc.funcs] + [("let", d) for d in sc.lets] \
            + [("ask", d) for d in sc.asks] + [("prove", d) for d in sc.proves]
        for head, d in sorted(stmts, key=lambda hd: hd[1].line):
            if head == "var":
                if d.cond:
                    names(d.cond, d.line, scalars | {d.name})
                scalars.add(d.name)
            elif head == "func":
                names(d.expr, d.line, scalars | funcs | {d.var})
                funcs.add(d.name)
            elif head == "let":
                names(d.expr, d.line, scalars | funcs)
                scalars.add(d.name)
            elif head == "ask":
                args = d.expr.args
                bound = {a for i, a in enumerate(args) if i in gen.bound_positions(d.expr.fn, len(args))
                         and isinstance(a, str) and IDENT_RE.fullmatch(a)}
                for a in args:
                    if isinstance(a, str):
                        names(a, d.line, scalars | funcs | bound)
                scalars.add(d.name)
            else:
                for a in d.expr.args:
                    if isinstance(a, str):
                        names(a, d.line, scalars | funcs)
                proves.add(d.name)
        asks = {a.name for a in sc.asks}
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            names(chk.expr, chk.line, scalars | funcs)

    def _line_ok(self, fb: FigBlock) -> None:
        """line1d (V05-ARCH §2.3.2): ``from W.s`` / ``pt A = W.x`` name a fact of an earlier figure. The
        facts are copied into ``LineScene.given`` (the kernel reads only that) and count as used (rule 6)."""
        sc = fb.scene
        given = {}
        for decl, what in [*((s, "from") for s in sc.sets), *((p, "pt") for p in sc.pts)]:
            if decl.src is None:
                continue
            head, _, name = decl.src.partition(".")
            fig = self.figs.get(head)
            if fig is None:
                if head not in self.broken:
                    later = any(f.scene.name == head for f in self.script.figs)
                    self.err(decl.line, 1, f"图「{head}」{'要写在这条数轴前面' if later else '不存在'}"
                                           "（数轴取的是前面 calc 块算出的事实）")
                continue
            fact = fig.result.facts.get(name)
            if fact is None:
                self.err(decl.line, 1, f"事实 {decl.src} 不存在；可用的事实：{'、'.join(fig.result.facts) or '无'}")
                continue
            if what == "from" and fact.kind not in SET_FACT_KINDS:
                self.err(decl.line, 1, f"from 取的是区间或有限解集，{decl.src} 是 {fact.kind}")
                continue
            if what == "pt":
                want = ("set", "points") if decl.index is not None else NUMERIC_KINDS
                if fact.kind not in want:
                    hint = "（有限解集要写 :第几个）" if fact.kind in ("set", "points") else ""
                    self.err(decl.line, 1, f"pt 取的是一个数，{decl.src} 是 {fact.kind}{hint}")
                    continue
            fig.used.add(name)
            given[decl.src] = fact
        sc.given = given

    def _diagram_ok(self, fb: FigBlock) -> None:
        """diagram (V05-ARCH §2.3.3): the parser has checked names and points. A label is board text: its
        ``$…$`` must pair up and hold no Chinese (rule 5)."""
        for item in fb.scene.items:
            if item.label is None:
                continue
            if item.label.count("$") % 2:
                self.err(item.line, None, "标签里的 $ 不成对")
                continue
            for i, piece in enumerate(item.label.split("$")):
                if i % 2:
                    self._no_cjk(piece, item.line)

    def _scalar_names(self, text: str, line: int, asks: set[str], others: set[str]) -> None:
        """A scalar expression of a v0.3 figure: arithmetic over earlier asks."""
        for ident in dict.fromkeys(IDENT_RE.findall(text)):
            if ident not in asks and ident not in SCALAR_FNS:
                what = "不是一个数，不能写在算式里" if ident in others else "还没有定义"
                self.err(line, 1, f"名字 {ident} {what}")

    def _ped_ok(self, fb: FigBlock) -> None:
        """pedigree (V03-ARCH §2.1, §2.4): statements are evaluated in source order, so an
        individual, a cross table and an ask count from their line on. Who can be whose parent,
        which mode fits the chart and which genotypes that mode admits is left to the kernel."""
        sc = fb.scene
        genos = genotypes(sc.alleles)
        inds: set[str] = set()
        tables: set[str] = set()
        asks: set[str] = set()
        proves: set[str] = set()
        letters = "、".join(sorted(genos, key=lambda g: (len(g), g)))

        def person(iid: str, line: int) -> None:
            if iid not in inds:
                self.err(line, 1, f"个体 {iid} 还没有定义（先写它的 ind 行）")

        def geno(text: str, line: int) -> None:
            if text not in genos:
                self.err(line, 1, f"「{text}」不是这张图的基因型；可写：{letters}（字母由 gene 行定，缺省 A a）")

        def args(call: Call, line: int) -> None:
            fixed, tail = PED_SIG[call.fn]
            for what, arg in zip(fixed + tail[:1] * len(call.args), call.args):
                arg = arg if isinstance(arg, str) else ""
                if what == "I":
                    person(arg, line)
                elif what == "G":
                    geno(arg, line)
                elif what == "E" and arg not in EVENT_WORDS and arg not in genos:
                    self.err(line, 1, f"「{arg}」不是一个事件；可写 {' / '.join(EVENT_WORDS)} 或一个基因型（{letters}）")
                elif what == "T" and arg not in tables:
                    self.err(line, 1, f"棋盘格 {arg} 还没有定义（先写 let {arg} = cross(…)）")
                elif what == "W" and arg not in MODES:
                    self.err(line, 1, f"「{arg}」不是一种遗传方式；可写 {' / '.join(MODES)}")
                elif what == "S":
                    self._scalar_names(arg, line, asks, inds | tables | proves)

        def define(name: str, line: int, into: set[str]) -> None:
            if name in tables or name in asks or name in proves:
                self.err(line, 1, f"名字 {name} 重复定义")
            into.add(name)

        stmts = [("ind", d) for d in sc.inds] + [("mate", d) for d in sc.mates] + [("let", d) for d in sc.lets] \
            + [("ask", d) for d in sc.asks] + [("prove", d) for d in sc.proves]
        for head, d in sorted(stmts, key=lambda hd: hd[1].line):
            if head == "ind":
                for parent in d.parents or ():
                    person(parent, d.line)
                if d.geno is not None:
                    geno(d.geno, d.line)
                if d.id in inds:
                    self.err(d.line, 1, f"个体 {d.id} 重复定义")
                inds.add(d.id)
            elif head == "mate":
                person(d.a, d.line)
                person(d.b, d.line)
            else:
                args(d.expr, d.line)
                define(d.name, d.line, {"let": tables, "ask": asks, "prove": proves}[head])
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            self._scalar_names(chk.expr, chk.line, asks, inds | tables | proves)

    def _mol_ok(self, fb: FigBlock) -> None:
        """mol3d (V03-ARCH §2.2, §2.4): a molecule id counts from its ``mol`` line on, an ask from
        its own line. Whether a formula is an AXn molecule the kernel can count is its business."""
        sc = fb.scene
        mols: set[str] = set()
        asks: set[str] = set()
        proves: set[str] = set()

        def args(call: Call, line: int) -> None:
            fixed, tail = MOL_SIG[call.fn]
            for what, arg in zip(fixed + tail[:1] * len(call.args), call.args):
                arg = arg if isinstance(arg, str) else ""
                if what == "M" and arg not in mols:
                    have = "、".join(species_id(m.formula) for m in sc.mols if m.line < line) or "无"
                    self.err(line, 1, f"分子 {arg} 还没有定义（前面的 mol 行有：{have}）")
                elif what == "H" and arg not in SHAPES:
                    self.err(line, 1, f"「{arg}」不是形状的写法；可写 {' / '.join(SHAPES)}")
                elif what == "V" and arg not in MODELS:
                    hint = "（它是略去孤电子对以后的形状，要写 shape）" if arg in SHAPES else ""
                    self.err(line, 1, f"「{arg}」不是 VSEPR 模型的写法{hint}；可写 {' / '.join(MODELS)}")
                elif what == "K" and arg not in ANGLE_SOURCES:
                    self.err(line, 1, f"{call.fn} 的第二个参数只能是 {' / '.join(ANGLE_SOURCES)}，而不是「{arg}」")
                elif what == "A" and arg not in asks:
                    self.err(line, 1, f"{call.fn} 比较的是前面两个 ask（写名字，不写算式），「{arg}」不是")

        stmts = [("mol", d) for d in sc.mols] + [("ask", d) for d in sc.asks] + [("prove", d) for d in sc.proves]
        for head, d in sorted(stmts, key=lambda hd: hd[1].line):
            if head == "mol":
                mols.add(species_id(d.formula))
                continue
            args(d.expr, d.line)
            if d.name in asks or d.name in proves:
                self.err(d.line, 1, f"名字 {d.name} 重复定义")
            (asks if head == "ask" else proves).add(d.name)
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            self._scalar_names(chk.expr, chk.line, asks, mols | proves)

    def _plot_ok(self, fb: FigBlock) -> None:
        """plot2d: statements are evaluated in source order, so a name counts from its line on."""
        sc = fb.scene
        funcs: set[str] = set()
        pts: set[str] = set()
        asks: set[str] = set()
        proves: set[str] = set()
        state = {"span": False}

        def scalar(text: str, line: int, names: set[str]) -> None:
            for ident in dict.fromkeys(IDENT_RE.findall(text)):
                if ident in names or ident in FUNC_FNS:
                    continue
                if ident in ("lo", "hi"):
                    self.err(line, 1, f"{ident} 要在 span 行之后才能用")
                elif ident in funcs or ident in pts or ident == "span":
                    self.err(line, 1, f"{ident} 不是一个数，不能写在算式里")
                else:
                    self.err(line, 1, f"名字 {ident} 还没有定义")

        def values() -> set[str]:
            return {"pi", "e"} | asks | ({"lo", "hi"} if state["span"] else set())

        def args(call: Call, line: int) -> None:
            for what, arg in zip(PLOT_SIG.get(call.fn, ""), call.args):
                arg = arg if isinstance(arg, str) else ""
                if what == "F" and arg not in funcs:
                    self.err(line, 1, f"函数 {arg} 还没有定义")
                elif what == "P" and arg not in pts:
                    self.err(line, 1, f"点 {arg} 还没有定义")
                elif what == "I" and arg == "span" and not state["span"]:
                    self.err(line, 1, "span 要在 span 行之后才能用")
                elif what == "I" and arg != "span" and arg not in asks:
                    self.err(line, 1, f"区间 {arg} 还没有定义（写 span，或前面某个区间 ask 的名字）")
                elif what == "S" or (what == "N" and not arg.isdigit()):
                    scalar(arg, line, values())

        def define(name: str, line: int, into: set[str]) -> None:
            if name in funcs or name in asks or name in proves:
                self.err(line, 1, f"名字 {name} 重复定义")
            into.add(name)

        params = {d.name for d in sc.sliders}  # v0.8 slider: usable in every function body, nowhere else
        for d in sc.sliders:
            for text in (d.lo, d.hi, d.step, d.default):
                if text is not None:
                    scalar(text, d.line, {"pi", "e"})
        stmts = [("func", d) for d in sc.funcs] + [("let", d) for d in sc.lets] + [("ask", d) for d in sc.asks] \
            + [("prove", d) for d in sc.proves] + ([("span", sc.span)] if sc.span else [])
        for head, d in sorted(stmts, key=lambda hd: hd[1].line):
            if head == "span":
                scalar(d.lo, d.line, values())
                scalar(d.hi, d.line, values())
                state["span"] = True
            elif head == "func":
                if isinstance(d.expr, Call):
                    args(d.expr, d.line)
                else:
                    scalar(d.expr, d.line, {d.var, "pi", "e"} | params)
                define(d.name, d.line, funcs)
            elif head == "let":
                args(d.expr, d.line)
                if d.name in pts:
                    self.err(d.line, 1, f"点 {d.name} 重复定义")
                pts.add(d.name)
            else:
                args(d.expr, d.line)
                define(d.name, d.line, asks if head == "ask" else proves)
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            scalar(chk.expr, chk.line, values())

    def _chem_ok(self, fb: FigBlock) -> None:
        """chem: elements and species ids come from the ``rxn`` line; asks count from their line on."""
        sc = fb.scene
        species = [sp.formula for sp in [*sc.rxn.lhs, *sc.rxn.rhs]]
        ids = {species_id(f) for f in species}
        elements = {el for f in species for el in formula_elements(f) or []}
        asks: set[str] = set()
        proves: set[str] = set()

        def scalar(text: str, line: int) -> None:
            for ident in dict.fromkeys(IDENT_RE.findall(text)):
                if ident not in asks and ident not in SCALAR_FNS:
                    what = "不是一个数，不能写在算式里" if ident in ids | elements else "还没有定义"
                    self.err(line, 1, f"名字 {ident} {what}")

        for head, d in sorted([("ask", d) for d in sc.asks] + [("prove", d) for d in sc.proves], key=lambda hd: hd[1].line):
            for what, arg in zip(CHEM_SIG.get(d.expr.fn, ""), d.expr.args):
                arg = arg if isinstance(arg, str) else ""
                if what == "E" and arg not in elements:
                    self.err(d.line, 1, f"方程式里没有元素 {arg}；有：{'、'.join(sorted(elements))}")
                elif (what == "M" or (what == "D" and arg not in ("left", "right"))) and arg not in ids:
                    side = "（一侧的总数写 left / right）" if what == "D" else ""
                    self.err(d.line, 1, f"方程式里没有物质 {arg}；有：{'、'.join(species_id(f) for f in species)}{side}")
                elif what == "S":
                    scalar(arg, d.line)
            if d.name in asks or d.name in proves:
                self.err(d.line, 1, f"名字 {d.name} 重复定义")
            (asks if head == "ask" else proves).add(d.name)
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            scalar(chk.expr, chk.line)

    def _solid_ok(self, fb: FigBlock) -> None:
        sc = fb.scene
        pts: set[str] = set()
        for key, val in sc.solid.args.items():
            if isinstance(val, Call):
                pts.update(a for a in val.args if isinstance(a, str) and split_points(a))
            elif isinstance(val, list) or key in ("apex", "apex2") or (key == "top" and sc.solid.template in ROUND_TEMPLATES):
                pts.update(v.fn if isinstance(v, Call) else v for v in ([val] if isinstance(val, str) else val))
        names = {p.name for p in sc.params} | {"pi"}

        def need(term: str | Call, line: int) -> None:
            if isinstance(term, Call):
                for a in term.args:
                    need(a, line)
                return
            found = split_points(term)
            if found is not None:
                for p in found:
                    if p not in pts:
                        self.err(line, 1, f"点 {p} 还没有定义")
            elif term != "body":
                for ident in IDENT_RE.findall(term):
                    if ident not in names and ident not in SCALAR_FNS:
                        self.err(line, 1, f"名字 {ident} 还没有定义")

        for let in sc.lets:
            need(let.expr, let.line)
            if let.name in pts:
                self.err(let.line, 1, f"点 {let.name} 重复定义")
            pts.add(let.name)
        for seg in sc.segs:
            need(seg, fb.seg_lines.get(seg, fb.line))
        asks: set[str] = set()
        for ask in sc.asks:
            need(ask.expr, ask.line)
            if ask.name in names:
                self.err(ask.line, 1, f"名字 {ask.name} 重复定义")
            names.add(ask.name)
            asks.add(ask.name)
        proves: set[str] = set()
        for prove in sc.proves:
            need(prove.expr, prove.line)
            if prove.name in names or prove.name in proves:
                self.err(prove.line, 1, f"名字 {prove.name} 重复定义")
            proves.add(prove.name)
        for chk in sc.checks:
            if chk.name not in asks:
                self.err(chk.line, 1, f"check 的对象 {chk.name} 不是一个 ask")
            need(chk.expr, chk.line)

    def _numbers(self) -> None:
        """Rule 2 whitelist: the numbers of the problem text (or, without one, of the templates,
        function bodies, spans and formulas). The numbers written on ``solid`` / ``func`` /
        ``span`` / ``rxn`` / ``mol`` lines must be in that text too; a pedigree writes none (the
        digits of ``II2`` are a name)."""
        solids: list[tuple[int, str, set[str]]] = []  # (line, what, numbers written there)
        for fb in self.script.figs:
            sc = fb.scene
            if sc.kind == "calc":  # V05-ARCH §2.3.1: a constant comes from the problem text (0 and 1 are free)
                solids += [(d.line, "let 行", set(EXPR_NUM_RE.findall(d.expr)) - EQ_FREE) for d in sc.lets]
                continue
            if sc.kind == "line1d":  # literal ends and points: exact tier only (the general tier vets them)
                if not self.general:
                    solids += [(d.line, "span 行", set(EXPR_NUM_RE.findall(f"{d.lo},{d.hi}"))) for d in sc.sets if d.src is None]
                    solids += [(d.line, "pt 行", set(EXPR_NUM_RE.findall(d.expr))) for d in sc.pts if d.expr is not None]
                continue
            if sc.kind == "diagram":  # coordinates are layout; the numbers of a label obey rule 2 / 2G
                if not self.general:
                    solids += [(d.line, "标签", {m.group() for m in NUM_RE.finditer(_nfkc(d.label))})
                               for d in sc.items if d.label]
                continue
            if sc.kind == "plane2d":  # v0.8: free-point coordinates and constructor values (plane.py decides which)
                solids += planes.rule2_numbers(sc)
                continue
            if sc.kind == "plot2d" and self.general:  # rule G1: the functions are compared with calc instead
                continue
            if sc.kind == "plot2d":
                solids += [(f.line, "func 行", set(EXPR_NUM_RE.findall(f.expr))) for f in sc.funcs if isinstance(f.expr, str)]
                if sc.span is not None:
                    solids.append((sc.span.line, "span 行", set(EXPR_NUM_RE.findall(f"{sc.span.lo},{sc.span.hi}"))))
                continue
            if sc.kind == "chem":  # subscripts and charges
                formulas = " ".join(sp.formula for sp in [*sc.rxn.lhs, *sc.rxn.rhs])
                solids.append((sc.rxn.line, "rxn 行", set(re.findall(r"\d+", formulas))))
                continue
            if sc.kind == "mol3d":  # subscripts and charges, molecule by molecule
                solids += [(m.line, "mol 行", set(re.findall(r"\d+", m.formula))) for m in sc.mols]
                continue
            if sc.kind == "pedigree":
                continue
            flat: list[str] = []

            def walk(v) -> None:
                if isinstance(v, Call):
                    for a in [*v.args, *v.kw.values()]:
                        walk(a)
                elif isinstance(v, list):
                    for x in v:
                        walk(x)
                else:
                    flat.append(v)

            # the angles of points on the circles of a round solid (rim=A(0),B(180)) are positions, like the
            # coordinates of a plane figure without axes: what they mean is pinned by check lines
            walk([v for k, v in fb.scene.solid.args.items() if k not in RIM_KEYS])
            solids.append((fb.scene.solid.line, "模板", {m.group() for m in NUM_RE.finditer(" ".join(flat))}))
        text = self.problem_text
        if text is None and self.materials:
            text = "\n".join(m.text for m in self.materials.values())
        if text is None:
            self.numbers = set().union(*(nums for _, _, nums in solids))
            return
        self.numbers = set(re.findall(r"\d+(?:\.\d+)?", _nfkc(text)))
        for line, what, nums in solids:
            for num in sorted(nums - self.numbers):
                self.err(line, 2, f"{what}里的数 {num} 没有出现在题目原文里")

    def _check_numbers(self, text: str, line: int, where: str) -> None:
        # NFKC first (FIX4 #4): ⑦, fullwidth ７ and superscript ² are the digits they stand for
        for num in sorted({m.group() for m in NUM_RE.finditer(_no_powers(_nfkc(text)))} - self.numbers):
            self.err(line, 2, f"{where}里的数字 {num} 没有出现在题目原文里；算出来的值请用槽位 {{=F.x}}")

    def _check_eq(self, act: Action) -> None:
        """Rule 2 on an ``eq`` line (and a formula cell of a ``tab``): a number outside a slot must be in the
        problem text. 0 and 1 are free (``f'(x)=0``), and so are the index of a name (``x_1``, ``A_1``) and the structural
        numbers of ``_no_powers`` (a square or cube exponent, the 2 of 2 pi and of the law of cosines)."""
        for part in act.text:
            if isinstance(part, str):
                for num in sorted({_nfkc(m.group()) for m in EQ_NUM_RE.finditer(_no_powers(part))} - self.numbers - EQ_FREE):
                    self.err(act.line, 2, f"{act.verb} 里的数字 {num} 没有出现在题目原文里；算出来的值请用槽位 {{=F.x}}")

    def _known_numbers(self) -> set[str]:
        """What a hand-written Chinese numeral may state without a slot: a number of the problem
        text or one that some kernel fact of this lesson contains (in its exact, board or spoken
        form). Anything else was neither given nor computed."""
        if self._known is None:
            known = set(self.numbers) | {"0", "1"}
            for fig in self.figs.values():
                for fact in fig.result.facts.values():
                    for form in (fact, fact.deg):
                        if form is not None:
                            known.update(re.findall(r"\d+(?:\.\d+)?", _nfkc(f"{form.exact} {form.latex}")))
                            known.update(v for _, v in spoken_numbers(form.spoken))
            self._known = known
        return self._known

    def _check_spoken(self, text: str, line: int, where: str) -> None:
        """Rule 2 for numbers written in Chinese (「最大值是五」「高锰酸钾配三」), at warning level:
        the scan is a heuristic over free text, so it reports and does not stop the build."""
        known = self._known_numbers()
        found = [*spoken_numbers(text), *english_numbers(text), *symbol_numbers(text)]
        for word, value in dict.fromkeys(found):
            if value not in known:
                self.warn(line, 2, f"{where}里的数「{word}」既不在题目原文里，也不是内核算出的任何一个值；"
                                   f"算出来的值请用槽位 {{=F.x}}")

    def _rule6(self) -> None:
        for fig in self.figs.values():
            sc, used = fig.block.scene, set(fig.used)
            if sc.kind in ("line1d", "diagram"):
                continue

            def scan(term: str | Call) -> None:
                if isinstance(term, Call):
                    for a in term.args:
                        scan(a)
                else:
                    used.update(IDENT_RE.findall(term))

            sigs = {"pedigree": PED_SIG, "mol3d": MOL_SIG}.get(sc.kind)
            for decl in [*sc.asks, *sc.proves]:
                if sigs is None:
                    scan(decl.expr)
                    continue
                fixed, tail = sigs[decl.expr.fn]  # only the positions that take an ask: an event `aa` is not the ask `aa`
                for what, arg in zip(fixed + tail[:1] * len(decl.expr.args), decl.expr.args):
                    if what in "SA":
                        scan(arg)
            if sc.kind == "plane2d":  # v0.8: an ask a point is built on or placed at is used
                for decl in sc.lets:
                    scan(decl.expr)
                    for v in decl.expr.kw.values():
                        scan(v)
                for pt in sc.pts:
                    scan(pt.at[0])
                    scan(pt.at[1])
            if sc.kind in ("plot2d", "calc"):  # an ask a point, a derived function or the span is built on is used
                for decl in [*sc.lets, *sc.funcs]:
                    scan(decl.expr)
                if getattr(sc, "span", None) is not None:
                    scan(sc.span.lo)
                    scan(sc.span.hi)
            for chk in sc.checks:
                used.add(chk.name)
                scan(chk.expr)
            drawn = set(fig.block.live_lines)  # v1.1: what a live answer drew is a figure's quantity, not a claim
            for ask in sc.asks:
                if ask.name not in used and ask.line not in drawn:
                    self.err(ask.line, 6, f"ask {ask.name} 没有被引用过；请在讲稿或板书里用 {{={sc.name}.{ask.name}}}，或者删掉它")

    # ------------------------------------------------------------ utterances

    def _utts(self, sec: Section, prefix: str, index: int = 0) -> list[dict]:
        out = []
        self._running = None
        self._sec = sec
        if self.gen is not None:
            self.gen.begin_section(index, sec)
        for i, say in enumerate(sec.says, 1):
            uid = f"{prefix}.u{i}"
            text, cues = self._say(say)
            if self.gen is not None:
                self.gen.begin_say(i)
            ops: list[dict] = []
            for act in say.actions:
                if act.cue not in cues:
                    self.err(act.line, 1, f"提示点 @{act.cue} 没有出现在上面那句讲稿里")
                elif sec.kind == "qa" and act.verb not in QA_VERBS:
                    self.err(act.line, None, f"qa 分支里不能用 {act.verb}，只能用 {' / '.join(sorted(QA_VERBS))}")
                elif sec.kind == "poll" and act.verb not in POLL_VERBS:
                    self.err(act.line, None, f"poll 的句子里不能用 {act.verb}，只能用 {' / '.join(sorted(POLL_VERBS))}"
                                             "（改写、擦除、换页只写在 stanza 里）")
                else:
                    self._pos = (index, i, cues[act.cue])
                    if (body := self._op(act)) is not None:
                        op = {"id": f"{uid}.{len(ops) + 1}", "at": cues[act.cue], "t": 0, "dur": 0, **body}
                        ops.append(op)
                        self._after_op(act, op)
            utt = {"id": uid, "say": text, "audio": None, "dur": 0, "timing": "interp", "times": [], "ops": ops}
            if self.gen is not None:
                self.gen.utt(say, utt)
            out.append(utt)
        return out

    def _after_op(self, act: Action, op: dict) -> None:
        """Bookkeeping once an op exists: the ``#tag`` it defines (v0.5) and the general tier's vet blocks."""
        sec, say, at = self._pos
        if op["k"] in ("text", "math", "tab") and act.tag is not None:
            if act.tag in self.tags:
                self.err(act.line, 1, f"标签 #{act.tag} 重复定义（第{self.tags[act.tag].line}行已经用过）；每个标签全课唯一")
            else:
                src = "".join(r["s"] for r in op["runs"]) if op["k"] == "text" else op.get("tex", "")
                self.tags[act.tag] = _Tag(op["k"], src, sec, say, at, act.line)
        if self.gen is None:
            return
        if op["k"] == "text":
            self.gen.jot(act, op)
        elif op["k"] == "math":
            self.gen.eq(act, op)
        elif op["k"] == "tab":
            self.gen.tab(act, op)
        elif op["k"] == "line.mark":
            self.gen.mark(act, op)
        elif op["k"] == "swap":
            self._vet_swap(act, op)
        elif op["k"].startswith("fig."):
            self.gen.fig_op(op["fig"], op)

    def _say(self, say: Say) -> tuple[str, dict[int, int]]:
        """Final spoken text and the character offset of every cue in it (``@0`` = 0). In the general tier the
        numbers of the narration are checked after vetting (rule G2, ``general.py``), not here."""
        out, cues = "", {0: 0}
        for k, part in enumerate(say.parts):
            if isinstance(part, Cue):
                cues[part.n] = len(out)
            elif isinstance(part, Slot):
                out += self._slot(part, "say", say.line)
                self._check_slot_unit(part, say.parts[k + 1:], say.line)
            else:
                if not self.general:
                    self._check_numbers(part, say.line, "讲稿")
                    self._check_spoken(part, say.line, "讲稿")
                out += part
        for wrong in arith.check_spoken([None if isinstance(p, Cue) else self._arith_part(p) for p in say.parts]):
            self.err(say.line, 2, f"讲稿里的算式不成立：{wrong}")
        return out, cues

    def _check_slot_unit(self, slot: Slot, rest: Sequence, line: int) -> None:
        """FIX8 #5: a value with a unit is spoken as its bare magnitude; the unit word said right after the slot
        must be that unit (「{=W.t1}分钟」 for a fact of 4 s would say four minutes)."""
        if slot.kind != "=":
            return
        fig = self.figs.get(slot.fig)
        fact = fig.result.facts.get(slot.name) if fig is not None else None
        if fact is not None and slot_form(fact, slot.fmt)[1]:
            return  # an angle read in degrees: 「度」 is its unit word, not the fact's
        unit = getattr(fact, "unit", None) if fact is not None else None
        if not unit:
            return
        after = ""
        for p in rest:
            if isinstance(p, Cue):
                continue
            if isinstance(p, str):
                after = p
            break
        wrong = say_units.check_after_slot(unit, after)
        if wrong:
            self.err(line, 2, f"讲稿在 {slot} 后面说了『{wrong}』，这个值的单位是 {unit}；"
                              "单位词要和内核的单位一致（或者不说单位）")

    def _arith_part(self, part: str | Slot) -> str | arith.Val | arith.Opaque:
        """A piece of a line for ``arith``: text as it is, a slot as its number when it is one."""
        if isinstance(part, str):
            return part
        fig = self.figs.get(part.fig)
        fact = fig.result.facts.get(part.name) if fig is not None and part.kind == "=" else None
        if fact is None or fact.kind not in NUMERIC_KINDS:
            return arith.Opaque(str(part))
        form = slot_form(fact, part.fmt)[0] or fact
        value = arith.number(form.exact, form.float)
        return arith.Opaque(str(part)) if value is None else arith.Val(value, str(part))

    def _check_arith(self, act: Action) -> None:
        """FIX3 §5: the equalities and inequalities a board line states with numeric slots must hold."""
        wrong, self._running = arith.check_board([self._arith_part(p) for p in act.text or []], self._running)
        for msg in wrong:
            self.err(act.line, 2, f"{act.verb} 这一行的算式不成立：{msg}；每个数都是内核给的，但凑不成这个式子")

    def _check_meas(self, fig: _Fig, act: Action, ents: list[str | None]) -> None:
        """FIX3 §5: what ``meas`` writes at an entity must be a fact about that entity, from a slot: a
        value by hand, or the value of something else, is refused. Under an individual: ``geno`` /
        ``prob`` / ``cond`` of that individual; beside a bond angle: the angle of that molecule; beside
        a segment of a solid: a length equal to that segment's (so ``meas F.DE = {=F.be}`` passes when
        DE = BE); at a point of a graph: one of its coordinates (``y={=G.fmax}`` at a maximum)."""
        kind = fig.kind
        what = {"pedigree": "个体", "mol3d": "键角", "solid3d": "线段", "plot2d": "点"}[kind]
        slots = [p for p in act.text or [] if isinstance(p, Slot)]
        if any(s.kind != "=" for s in slots):
            return  # {?…} in a value is already an error
        literal = _nfkc("".join(p for p in act.text or [] if isinstance(p, str)))
        by_hand = re.search(r"\d", literal) if kind in ("pedigree", "mol3d") else EXPR_NUM_RE.search(literal)
        if not slots or by_hand:
            self.err(act.line, 1, f"meas 标在{what}上的值必须整个来自内核槽位（{{={act.refs[0].head}.…}}），不能手写")
            return
        res = fig.result
        close = lambda a, b: abs(a - b) <= 1e-5 * max(1.0, abs(a), abs(b))  # noqa: E731 (pts are rounded to 6 places)
        for ent in ents:
            if ent is None:
                continue
            if kind == "solid3d":
                a, b = (res.fig.pts[p] for p in split_points(ent))
                length = sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5
                want = f"长度等于 {ent} 的 length 槽位（如 len({','.join(split_points(ent))})）"
                ok = lambda f: f.kind == "length" and f.float is not None and close(f.float, length)  # noqa: E731
            elif kind == "plot2d":
                pt = res.fig.pts[ent]
                want = f"{ent} 的横坐标或纵坐标的槽位"
                ok = lambda f: f.kind in NUMERIC_KINDS and f.float is not None and (close(f.float, pt.x) or close(f.float, pt.y))  # noqa: E731
            else:
                target = ent if kind == "pedigree" else ent[4:-1]  # ang(NH3) → NH3
                want = f"geno({target})、prob({target}, …) 或 cond({target}, …)" if kind == "pedigree" else f"angle({target})"

                def ok(f, target=target):
                    m = FACT_CALL_RE.match(f.expr)
                    fn, arg = (m.group(1), m.group(2)) if m else ("", "")
                    return (fn in PED_MEAS_FNS if kind == "pedigree" else f.kind == "bondangle" and fn == "angle") and arg == target
            for s in slots:
                fact = res.facts.get(s.name) if s.fig == act.refs[0].head else None
                if fact is None:
                    if s.fig != act.refs[0].head:
                        self.err(act.line, 1, f"meas {act.refs[0].head}.{ent} 的值 {s} 来自另一张图")
                    continue  # an unknown fact is reported by the slot itself
                if not ok(fact):
                    self.err(act.line, 1, f"meas {act.refs[0].head}.{ent} 的值 {s} 是 {fact.expr}，不是这个{what}的；"
                                          f"这里只能写 {want}")

    def _slot(self, slot: Slot, mode: str, line: int) -> str:
        """Expand a slot. mode: "say" (Chinese reading), "tex" (LaTeX), "board" (jot source)."""
        fig = self._figctx(slot.fig, line)
        if fig is None:
            return ""
        facts, proofs = fig.result.facts, fig.result.proofs
        if slot.kind == "=":
            fact = facts.get(slot.name)
            if fact is None:
                hint = f"它是断言，要写成 {{?{slot.fig}.{slot.name}}}" if slot.name in proofs else \
                    f"可用的事实：{'、'.join(facts) or '无'}"
                self.err(line, 1, f"事实 {slot.fig}.{slot.name} 不存在；{hint}")
                return ""
            fig.used.add(slot.name)
            form, _ = slot_form(fact, slot.fmt)
            if form is None:
                self.err(line, 1, f"{slot.fig}.{slot.name} 不是角（{fact.kind}），不能用 :deg")
                return ""
            return form.spoken if mode == "say" else form.latex
        proof = proofs.get(slot.name)
        if proof is None:
            hint = f"它是事实，要写成 {{={slot.fig}.{slot.name}}}" if slot.name in facts else \
                f"可用的断言：{'、'.join(proofs) or '无'}"
            self.err(line, 1, f"断言 {slot.fig}.{slot.name} 不存在；{hint}")
        elif proof.status != "proved":
            self.err(line, 3, f"断言 {slot.fig}.{slot.name}（{proof.expr}）没有证成（{proof.status}），这句话不能说")
        elif mode == "tex":
            self.err(line, None, f"{slot} 是一句话，不能放进公式里")
        else:
            return proof.spoken if mode == "say" else proof.board
        return ""

    # ------------------------------------------------------------ actions

    def _op(self, act: Action) -> dict | None:
        if act.verb == "swap":
            return self._swap(act)
        if act.verb == "wipe":
            return self._wipe(act)
        if act.verb == "page":
            self._pages.append((self._here(), act.line))
            return {"k": "page"}
        if act.verb == "jot":
            return self._jot(act)
        if act.verb == "eq":
            if not self.general:  # rule G1: literal numbers are allowed and vetted instead
                self._check_eq(act)
                self._check_arith(act)
            op = {"k": "math", "tex": self._tex(act)}
            return {**op, "tag": act.tag} if act.tag is not None else op
        if act.verb == "grid":
            return self._grid(act)
        if act.verb == "tab":
            return self._tab(act)
        if act.verb == "pic":
            return self._pic(act)
        if act.verb == "mark" and act.tag is not None:
            return self._line_mark(act)
        if act.verb in ("show", "pulse", "meas"):
            if len({r.head for r in act.refs}) != 1:
                self.err(act.line, None, "一条动作只能指向同一张图")
                return None
            fig = self._figctx(act.refs[0].head, act.line)
            if fig is None:
                return None
            if act.verb == "meas" and fig.kind in ("line1d", "diagram"):
                self.err(act.line, None, f"meas 不能用在{'数轴' if fig.kind == 'line1d' else '示意图'}上；要写数请用 jot 或 eq")
                return None
            if act.verb == "meas" and fig.kind == "chem":
                self._tex(act)  # still expand the value: its slots count as used, its errors are reported
                self.err(act.line, None, "meas 只用于立体图的线段和函数图像上的点，方程式（chem）上不能用；"
                                         "要写数请用 jot 或 show …coef(…)")
                return None
            ents = [self._ent(fig, r, act.line) for r in act.refs]
            op = {"k": f"fig.{act.verb}", "fig": act.refs[0].head, "ents": ents}
            if act.verb == "meas":
                if fig.kind == "plot2d":
                    for k, ent in enumerate(ents):
                        if ent is not None and ent not in fig.result.fig.pts:
                            self.err(act.line, 1, f"函数图像上 meas 只能标点，{act.refs[0].head}.{ent} 不是点")
                            ents[k] = None
                    self._check_meas(fig, act, ents)
                elif fig.kind == "solid3d":  # beside a segment (the client writes it at the segment's middle)
                    for k, ent in enumerate(ents):
                        if ent is not None and len(split_points(ent) or []) != 2:
                            self.err(act.line, 1, f"立体图上 meas 只能标在线段旁边，{act.refs[0].head}.{ent} 不是线段")
                            ents[k] = None
                    self._check_meas(fig, act, ents)
                elif fig.kind in ("pedigree", "mol3d"):  # V03-ARCH §2.3: under an individual, beside an angle arc
                    people = {i.id for i in fig.result.fig.inds} if fig.kind == "pedigree" else set()
                    for k, ent in enumerate(ents):
                        if ent is not None and not (ent in people if fig.kind == "pedigree" else ent.startswith("ang(")):
                            where = "系谱图上 meas 只能标在个体下面" if fig.kind == "pedigree" else \
                                "分子模型上 meas 只能标在键角的弧旁边（ang(分子)）"
                            self.err(act.line, None, f"{where}，{act.refs[0].head}.{ent} 不行")
                            ents[k] = None
                    self._check_meas(fig, act, ents)
                elif fig.kind == "plane2d":
                    ents = planes.meas_entities(self, fig, act, ents)
                self._check_numbers("".join(p for p in act.text if isinstance(p, str)), act.line, "meas ")
                op["tex"] = self._tex(act)
            return None if None in ents else op
        target = act.refs[0]
        if target.head in self.aliases:
            return self._mat_mark(act) if act.verb == "mark" else self._mat_view(act)
        fig = self._figctx(target.head, act.line)
        if fig is None:
            return None
        # V02-ARCH §2.3, V03-ARCH §2.3: relation marks exist on solids only; solids and molecules can be turned
        if act.verb == "view" and fig.kind not in TURN_KINDS:
            self.err(act.line, None, f"view（转动）只用于立体图（solid3d）和分子模型（mol3d），图 {target.head} 是 {fig.kind}")
            return None
        if act.verb == "mark" and fig.kind not in MARK_KINDS:
            self.err(act.line, None, f"关系标记（mark …rt / ang / eq / par）只用于立体图（solid3d）和平面构图（plane2d），"
                                     f"图 {target.head} 是 {fig.kind}")
            return None
        if act.verb == "view":
            bad = [k for k, v in act.opts.items() if k not in ("yaw", "pitch", "spin") or not isinstance(v, float)]
            if bad or not act.opts:
                self.err(act.line, None, "view <图> 后面要有 yaw=、pitch=、spin= 中的至少一个，值是度数")
                return None
            return {"k": "fig.view", "fig": target.head, **{k: act.opts.get(k) for k in ("yaw", "pitch", "spin")}}
        if act.quote is not None or act.style is not None:
            self.err(act.line, None, "图上的关系标记不带引文和样式")
        rel = self._rel(fig, target, act.line)
        return {"k": "fig.mark", "fig": target.head, "rel": rel[0], "pts": rel[1]} if rel else None

    def _tex(self, act: Action) -> str:
        tex = "".join(p if isinstance(p, str) else self._slot(p, "tex", act.line) for p in act.text)
        self._no_cjk(tex, act.line)
        return tex

    def _no_cjk(self, tex: str, line: int) -> None:
        if m := CJK_RE.search(tex):
            self.err(line, 5, f"公式里不能有中文「{m.group()}」（{tex[:30]}）；把中文移到 $…$ 外面")

    def _jot(self, act: Action) -> dict | None:
        """``jot``: runs (with inline emphasis, v0.5), and for ``term`` the explanation in ``gloss``."""
        if act.role == "quote" and not (self._sec is not None and gen.is_live_qa(self._sec)):
            self.err(act.line, None, "jot quote 只用在临场回答（qa live<k>）里，引用学生的问题")
            return None
        runs = self._runs(act)
        if not self.general:
            self._check_arith(act)
        if not runs:
            return None
        op = {"k": "text", "role": act.role, "runs": runs}
        if act.tag is not None:
            op["tag"] = act.tag
        if act.role == "term":
            gloss = self._runs_of(act.gloss or [], act.line)
            if not gloss:
                self.err(act.line, None, "术语签的释义是空的")
                return None
            op["gloss"] = gloss
        return op

    def _runs(self, act: Action) -> list[dict]:
        """A jot payload as runs; a stretch with inline emphasis (``**…**`` …) gets ``mark`` on its runs.
        Without emphasis this is exactly the v0.4 cut (``_runs_of``)."""
        if not act.pieces or all(p.mark is None for p in act.pieces):
            return self._runs_of(act.text, act.line)
        out: list[dict] = []
        for piece in act.pieces:
            for run in self._runs_of(list(piece.parts), act.line):
                if piece.mark is not None:
                    run["mark"] = piece.mark
                if out and out[-1]["t"] == run["t"] and out[-1].get("mark") == run.get("mark"):
                    out[-1]["s"] += run["s"]
                else:
                    out.append(run)
        return out

    def _runs_of(self, parts: Sequence[str | Slot], line: int, where: str = "jot ") -> list[dict]:
        """Split a jot payload into text / math runs. A value slot outside ``$…$`` is math; a
        proof slot outside math is spliced in as board source. Math that follows math with
        nothing in between is one run (``$x_1=${=G.x1}`` -> ``x_1=-1``): typeset apart, the
        ``=`` would get its space on one side only. Rule 2 is checked here in the exact tier; the
        general tier checks the numbers after vetting."""
        runs: list[dict] = []
        math = False
        buf = ""

        def flush(kind: str) -> None:
            nonlocal buf
            if buf and kind == "math":
                self._no_cjk(buf, line)
            if buf and runs and runs[-1]["t"] == kind:
                runs[-1]["s"] += buf
            elif buf:
                runs.append({"t": kind, "s": buf})
            buf = ""

        def feed(src: str, written: bool = False) -> None:
            nonlocal math, buf
            for i, piece in enumerate(src.split("$")):
                if i:
                    flush("math" if math else "text")
                    math = not math
                if written and not math and not self.general:  # the author's own words (not a proof the kernel worded)
                    self._check_spoken(piece, line, where)
                buf += piece

        for part in parts:
            if isinstance(part, str):
                if not self.general:
                    self._check_numbers(part, line, where)
                feed(part, written=True)
            elif math:
                buf += self._slot(part, "tex", line)
            elif part.kind == "=":
                flush("text")
                buf = self._slot(part, "tex", line)
                flush("math")
            else:
                feed(self._slot(part, "board", line))
        if math:
            self.err(line, None, f"{where.strip()} 里的 $ 不成对")
        flush("text")
        return runs

    def _cell_runs(self, cell: list[str | Slot], line: int) -> list[dict]:
        """One table cell. A cell written without ``$`` that is only a short formula (``n``, ``a_n``, ``-3``, a
        slot) is one math run; anything else is cut like a jot (``$…$`` math, the rest text)."""
        if not gen.plain_math_cell(cell):
            return self._runs_of(cell, line, "tab ")
        if not self.general:  # rule 2 as on an eq line: 0, 1 and the index of a name are free
            self._check_eq(Action(line=line, cue=0, verb="tab", text=list(cell)))
        tex = "".join(p.strip() if isinstance(p, str) else self._slot(p, "tex", line) for p in cell)
        return [{"t": "math", "s": tex}] if tex else []

    def _tab(self, act: Action) -> dict | None:
        """``tab`` (v0.5): a table the script writes; every row has the same number of cells (parser)."""
        rows = [[self._cell_runs(cell, act.line) for cell in row] for row in act.rows or []]
        if not rows:
            return None
        op = {"k": "tab", "rows": rows, "style": act.style or "table"}
        return {**op, "tag": act.tag} if act.tag is not None else op

    def _pic(self, act: Action) -> dict | None:
        """``pic D1.q1.fig1`` (v0.5): a picture card cropped from an anchor block of a material. v0.8 ``pic gen := 图注``:
        a generated illustration (``OpPic.gen``, state pending; the prep pipeline generates it, WP8-G)."""
        if act.caption is not None:
            return self._pic_gen(act)
        ref = act.refs[0]
        alias, aid = ref.head, ".".join(ref.path)
        if alias not in self.aliases:
            what = "是图，不是材料" if alias in self.figs or alias in self.broken else "不是 use 声明过的材料"
            self.err(act.line, 1, f"pic 的「{alias}」{what}；pic 裁切的是材料里的题图，如 pic D1.q1.fig1")
            return None
        if self._no_index(alias, act.line) or (found := self._anchor(alias, aid, act.line)) is None:
            return None
        block, ln = found
        if ln is not None:
            self.err(act.line, 1, f"pic 裁切的是一个锚点块（如 {alias}.{block.id}），{alias}.{aid} 是其中的一行")
            return None
        return {"k": "pic", "material": alias, "page": block.page, "quad": block.quad, "src": aid}

    def _pic_gen(self, act: Action) -> dict | None:
        """``pic gen := 图注`` (v0.8, OPS §13.3, TEACH §11). Off unless the compile option ``pic_gen`` is set: the line is
        then dropped with a warning (no repair round). Stanzas only (a live answer or a poll cannot wait 15 s for a
        picture); at most ``PIC_GEN_MAX`` per lesson; the caption is board text (rule 2 / its general-tier warning)."""
        if not self.pic_gen:
            self.warn(act.line, None, "生成插图没有开启，这一行 pic gen 不上板")
            return None
        if self._sec is None or self._sec.kind != "stanza":
            self.err(act.line, None, "pic gen 只能写在 stanza 里（临场回答和提问等不了生成插图）")
            return None
        if self.pic_count >= PIC_GEN_MAX:
            self.err(act.line, None, f"每节课最多 {PIC_GEN_MAX} 张生成插图")
            return None
        self.pic_count += 1
        self._head_text(act.caption, act.line, "图注")
        n = self.pic_count
        return {"k": "pic", "material": "", "page": 0, "quad": PIC_GEN_QUAD, "src": f"gen.{n}",
                "gen": {"caption": act.caption, "n": n, "w": PIC_GEN_W, "h": PIC_GEN_H,
                        "state": "pending", "img": None}}

    def _line_mark(self, act: Action) -> dict | None:
        """``mark #tag ~"quote" style := gloss`` (v0.5) → ``line.mark``. The block must have been written
        before (rule 1: same lesson order, not later in the same sentence; a qa branch only marks its own
        blocks) and the quote must be in it exactly (rule 4; white space does not count). ``[c0, c1)`` index
        the block's source: a text block's runs joined, a formula's tex."""
        tag = self._tag_ref(act, "mark")
        if tag is None:
            return None
        src = tag.src_at(self._here())
        if act.quote is None:
            c0, c1 = 0, len(src)
        else:
            hit = _find_exact(src, act.quote)
            if hit is None:
                where = "公式（按 LaTeX 源码）" if tag.kind == "math" else "这一行"
                self.err(act.line, 4, f"引文「{act.quote}」在 #{act.tag} 的{where}里没有精确匹配；"
                                      f"mark 的引文必须和块里写的一字不差（块的内容：{src[:40]}）")
                return None
            c0, c1 = hit
        op = {"k": "line.mark", "tag": act.tag, "c0": c0, "c1": c1, "style": act.style or "shade"}
        if act.gloss:
            gloss = self._runs_of(act.gloss, act.line, "mark 批注 ")
            if gloss:
                op["gloss"] = gloss
        return op

    # ------------------------------------------------------------ v0.6: rewrite, wipe, page

    def _here(self) -> tuple[int, int, int]:
        """The moment of the action being compiled on the main track: (stanza, sentence, cue offset); a poll's
        sentences come after the last sentence of its ``after`` stanza."""
        sec, say, at = self._pos
        if self._sec is not None and self._sec.kind == "poll":
            return self.poll_scope[sec][0], polls._FAR, 0
        return sec, say, at

    _TAG_VERB = {"mark": "mark 只能指向前面已经写出的、带 #{t} 的 jot 或 eq",
                 "swap": "swap 只能改写前面已经写出的、带 #{t} 的 jot 或 eq",
                 "wipe": "wipe 只能擦掉前面已经写出的、带 #{t} 的块"}

    def _tag_ref(self, act: Action, verb: str) -> _Tag | None:
        """The block ``#tag`` names, if ``verb`` may use it here (rule 1): defined before (same lesson order, not
        later in the same sentence); a qa branch only uses its own blocks; a poll uses the blocks of its stanza and
        the ones before, and its own question's; on the main track the block must still be on the board (not wiped,
        not on an earlier page)."""
        tag = self.tags.get(act.tag)
        sec, say, at = self._pos
        if tag is None:
            self.err(act.line, 1, f"标签 #{act.tag} 还没有定义：" + self._TAG_VERB[verb].format(t=act.tag))
            return None
        if tag.kind == "tab" and verb != "wipe":
            self.err(act.line, 1, f"#{act.tag} 是表格；{verb} 只能{'标' if verb == 'mark' else '改写'} jot 或 eq 写出的块")
            return None
        kind = self._sec.kind if self._sec is not None else "stanza"
        n_stanzas = len(self.script.stanzas)
        if kind == "qa" and tag.sec != sec:
            self.err(act.line, 1, f"qa 分支里的 {verb} 只能指向本分支写出的块，#{act.tag} 写在第{tag.line}行")
            return None
        if kind == "poll":
            upto, ask = self.poll_scope[sec]
            if not (tag.sec <= upto or tag.sec in (ask, sec)):
                self.err(act.line, 1, f"poll 的句子里的 {verb} 只能指向它跟着的那一段及以前写出的块、或这个 poll 的问题句写出的块，"
                                      f"#{act.tag} 写在第{tag.line}行")
                return None
        if (tag.sec, tag.say) == (sec, say) and tag.at > at:
            self.err(act.line, 1, f"{verb} #{act.tag} 的提示点在这个块写出之前；把 {verb} 的提示点放到块的后面")
            return None
        if kind == "qa" or tag.sec >= n_stanzas:
            return tag
        here, born = self._here(), (tag.sec, tag.say, tag.at)
        for when, line in self._wipes.get(act.tag, []):
            if born <= when <= here:
                self.err(act.line, 1, f"#{act.tag} 在第{line}行已经擦掉了（wipe），{verb} 不能再用它")
                return None
        for when, line in self._pages:
            if born < when <= here:
                self.err(act.line, 1, f"#{act.tag} 写在第{line}行换页（page）之前，那一页已经翻过去了，{verb} 不能再用它")
                return None
        return tag

    def _swap(self, act: Action) -> dict | None:
        """``swap #tag := …``: new content for a ``jot`` block (read as text, with inline emphasis) or an ``eq``
        block (read as LaTeX); exact tier: rule 2 as on the line it replaces."""
        tag = self._tag_ref(act, "swap")
        if tag is None:
            return None
        saved, self._running = self._running, None  # a rewrite is no continuation of the line above
        try:
            if tag.kind == "math":
                if not self.general:
                    self._check_eq(act)
                    self._check_arith(act)
                tex = self._tex(act)
                if cl.continues(tex):
                    self.err(act.line, None, f"swap 的新内容要写完整的式子，不能以「=」等关系符开头（它替换的是 #{act.tag} 整块）")
                    return None
                op = {"k": "swap", "tag": act.tag, "tex": tex}
                src = tex
            else:
                try:
                    pieces = emphasis(act.text or [])
                except ValueError as e:
                    self.err(act.line, None, str(e))
                    return None
                runs = self._runs(self._as_jot(act, pieces))
                if not self.general:
                    self._check_arith(self._as_jot(act, pieces))
                if not runs:
                    return None
                op = {"k": "swap", "tag": act.tag, "runs": runs}
                src = "".join(r["s"] for r in runs)
        finally:
            self._running = saved
        tag.history.append((self._here(), src))
        return op

    @staticmethod
    def _as_jot(act: Action, pieces) -> Action:
        return replace(act, verb="jot", role="derive", tag=None, text=[p for pc in pieces for p in pc.parts], pieces=pieces)

    def _wipe(self, act: Action) -> dict | None:
        tag = self._tag_ref(act, "wipe")
        if tag is None:
            return None
        self._wipes.setdefault(act.tag, []).append((self._here(), act.line))
        return {"k": "wipe", "tag": act.tag}

    def _vet_swap(self, act: Action, op: dict) -> None:
        """General tier: the new content of a ``swap`` is vetted as the block it stands for (a formula on its own,
        outside the derivation chain around it)."""
        g = self.gen
        g._break_chain()
        if "tex" in op:
            g.eq(replace(act, verb="eq", tag=None, chain=None), op)
        else:
            g.jot(self._as_jot(act, emphasis(act.text or [])), op)
        g._break_chain()

    # ------------------------------------------------------------ figure references

    def _figctx(self, name: str, line: int) -> _Fig | None:
        if name not in self.figs and name not in self.broken:
            what = "是材料，不是图" if name in self.aliases else "不存在"
            hint = "；!unsupported 的课不能引用图" if self.script.unsupported else ""
            self.err(line, 1, f"图「{name}」{what}{hint}")
        return self.figs.get(name)

    def _pts_ok(self, fig: _Fig, names: Sequence[str], line: int) -> bool:
        missing = [p for p in names if p not in fig.result.fig.pts]
        for p in missing:
            self.err(line, 1, f"图 {fig.block.scene.name} 里没有点 {p}")
        return not missing

    def _holds(self, fig: _Fig, rel: Call, line: int, what: str) -> bool:
        try:
            verdict = self.kernel.holds(fig.block.scene, rel)
        except Exception as e:
            verdict, what = None, f"{what}（{e}）"
        if verdict is not True:
            self.err(line, 3, f"{what}：内核{'判定不成立' if verdict is False else '无法确认'}，不能标注")
        return verdict is True

    def _ent(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """Entity string for show / pulse / meas (rule 1: it must exist and be an entity)."""
        if fig.kind == "plot2d":
            return self._ent_plot(fig, ref, line)
        if fig.kind == "chem":
            return self._ent_chem(fig, ref, line)
        if fig.kind == "pedigree":
            return self._ent_ped(fig, ref, line)
        if fig.kind == "mol3d":
            return self._ent_mol(fig, ref, line)
        if fig.kind in ("calc", "line1d", "diagram"):
            return self._ent_v05(fig, ref, line)
        if fig.kind == "plane2d":
            return planes.entity(self, fig, ref, line)
        name = ref.path[0] if len(ref.path) == 1 else ""
        res = fig.result
        if ref.args is None:
            pts = split_points(name)
            if name == "body":
                return name
            if pts and len(pts) == 1:
                return name if self._pts_ok(fig, pts, line) else None
            if pts and len(pts) == 2:
                if not self._pts_ok(fig, pts, line):
                    return None
                if frozenset(pts) not in fig.edges:
                    self.err(line, 1, f"线段 {name} 既不是立体的棱，也没有用 seg 声明；呈现层不能新增实体")
                    return None
                return name
            kind = "事实" if name in res.facts else "断言" if name in res.proofs else None
            self.err(line, 1, f"{ref} 是{kind}，不是图中的实体" if kind else f"{ref} 不是图中的实体（点、线段、face(…)、ang(…)、body）")
            return None
        if name == "net" and res.fig.round is not None:  # 2026-12: the lateral surface unrolling (net.py)
            run = split_points(ref.args[0]) if len(ref.args) == 1 else None
            cut, why = nets.side_cut(res.fig.round, res.fig.pts, run or []) if run else (None, None)
            if cut is None:
                self.err(line, 1, f"{ref}：{why or '圆柱、圆锥、圆台的 net(…) 写剪开的那条母线，如 F.net(PA)、F.net(AA1)'}")
                return None
            return f"net({''.join(cut)})"
        if name == "net":  # 2026-12: the faces flattening about their shared edges (net.py)
            runs = [split_points(a) or [] for a in ref.args]
            if any(len(r) < 3 for r in runs):
                self.err(line, 1, f"{ref}：net(…) 的每一项是一个面的顶点连写，如 F.net(EBC,ECD)")
                return None
            faces, why = nets.chain(res.fig.faces, runs)
            if why:
                self.err(line, 1, f"{ref}：{why}")
                return None
            return f"net({','.join(''.join(f) for f in faces)})"
        pts = [p for a in ref.args for p in (split_points(a) or ["?"])]
        if name not in ("face", "ang") or len(pts) != len(ref.args) or "?" in pts:
            hint = "关系标记只能跟在 mark 后面" if name in ("rt", "eq", "par") else "可用 face(…)、ang(…)、net(…)"
            self.err(line, 1, f"{ref} 不是图中的实体；{hint}")
            return None
        if (name == "ang" and len(pts) != 3) or len(pts) < 3:
            self.err(line, 1, f"{ref}：face 至少三个点，ang 恰好三个点")
            return None
        if not self._pts_ok(fig, pts, line):
            return None
        if len(pts) > 3 and not self._holds(fig, Call(fn="coplanar", args=pts), line, f"{ref} 的点不共面"):
            return None
        return f"{name}({','.join(pts)})"

    def _not_ent(self, fig: _Fig, ref: Ref, line: int, ents: str, hint: str = "") -> None:
        name = ref.path[0] if len(ref.path) == 1 and ref.args is None else ""
        kind = "事实" if name in fig.result.facts else "断言" if name in fig.result.proofs else None
        if kind and not hint:
            self.err(line, 1, f"{ref} 是{kind}，不是图中的实体（{ents}）")
        else:
            self.err(line, 1, f"{ref} 不是图中的实体{hint}（{ents}）")

    def _ent_plot(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """plot2d entities (V02-ARCH §2.3): axes, a curve, a point, span, arc / zone (f,i),
        drop / tan / level (A). Everything is looked up in the kernel's figure."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        f, args, where = fig.result.fig, ref.args, f"图 {ref.head} "
        if args is None:
            if name == "axes" or name in f.curves or name in f.pts:
                return name
            if name == "span":
                if f.span is None:
                    self.err(line, 1, f"{where}没有 span（模型层没有写 span 行）")
                    return None
                return name
            self._not_ent(fig, ref, line, PLOT_ENTS)
            return None
        if name in ("arc", "zone") and len(args) == 2:
            fn, i = args
            if fn not in f.pieces:
                self.err(line, 1, f"{where}里没有函数 {fn}")
                return None
            if not i.isdigit() or not 1 <= int(i) <= len(f.pieces[fn]):
                self.err(line, 1, f"{ref}：函数 {fn} 有 {len(f.pieces[fn])} 个单调区间，序号从 1 起")
                return None
            return f"{name}({fn},{int(i)})"
        if name in ("drop", "tan", "level") and len(args) == 1:
            pt = f.pts.get(args[0])
            if pt is None:
                self.err(line, 1, f"{where}里没有点 {args[0]}")
                return None
            if name == "tan" and pt.slope is None:
                self.err(line, 1, f"{ref}：点 {args[0]} 处没有切线斜率")
                return None
            return f"{name}({args[0]})"
        self._not_ent(fig, ref, line, PLOT_ENTS)
        return None

    def _ent_chem(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """chem entities (V02-ARCH §2.3): eqn, a species, coef(species), coefs, eqsign, ox(El),
        ox(El,species), bridge(El), wire."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        f, args = fig.result.fig, ref.args
        els_of = {t.id: {p.el for p in t.parts if p.el} for t in f.terms}
        elements = set().union(*els_of.values()) if els_of else set()
        bridges = [b.id for b in f.bridges]
        no_species = "方程式里没有物质 {}；有：" + "、".join(els_of)
        def refused(ent: str) -> str | None:  # the kernel left this bridge out and says why
            return next((w for w in fig.result.warnings if w.startswith(f"{ent}: not drawn")), None)

        if args is None:
            if name in ("eqn", "coefs", "eqsign") or name in els_of:
                return name
            if name == "wire":
                if "wire" not in bridges:
                    why = refused("wire")
                    self.err(line, 1, f"图 {ref.head} 的单线桥画不出来：变价的原子分在几种反应物里，起点或终点定不下来（内核：{why}）"
                             if why else f"图 {ref.head} 没有单线桥")
                    return None
                return name
            hint = f"；元素要写成 ox({name}) 或 bridge({name})" if name in elements else ""
            self._not_ent(fig, ref, line, CHEM_ENTS, hint)
            return None
        if name == "coef" and len(args) == 1:
            if args[0] not in els_of:
                self.err(line, 1, no_species.format(args[0]))
                return None
            return f"coef({args[0]})"
        if name == "ox" and len(args) in (1, 2):
            el = args[0]
            if len(args) == 2 and args[1] not in els_of:
                self.err(line, 1, no_species.format(args[1]))
                return None
            if el not in (els_of[args[1]] if len(args) == 2 else elements):
                self.err(line, 1, f"{'物质 ' + args[1] + ' ' if len(args) == 2 else '方程式'}里没有元素 {el}")
                return None
            return f"ox({','.join(args)})"
        if name == "bridge" and len(args) == 1:
            if f"bridge({args[0]})" not in bridges:
                have = "、".join(b for b in bridges if b != "wire") or "无"
                if why := refused(f"bridge({args[0]})"):
                    self.err(line, 1, f"元素 {args[0]} 的线桥画不出来：变价的原子分在几种物质里，线桥只能有一个起点和一个终点"
                                      f"（内核：{why}）；有：{have}")
                else:
                    self.err(line, 1, f"元素 {args[0]} 没有线桥（它的化合价没有变，或不在方程式里）；有：{have}")
                return None
            return f"bridge({args[0]})"
        self._not_ent(fig, ref, line, CHEM_ENTS)
        return None

    def _ent_ped(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """pedigree entities (V03-ARCH §2.3): chart, gen(n), an individual, pair(a,b), kids(a,b),
        ring(individual), legend; all looked up in the kernel's chart. A couple is written out in
        the order of ``fig.unions`` whichever way the script names it."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        f, args = fig.result.fig, ref.args
        people = {i.id for i in f.inds}
        nobody = f"图 {ref.head} 里没有个体 {{}}；有：{'、'.join(i.id for i in f.inds)}"
        if args is None:
            if name in ("chart", "legend") or name in people:
                return name
            if IND_ID_RE.fullmatch(name):
                self.err(line, 1, nobody.format(name))
            else:
                self._not_ent(fig, ref, line, PED_ENTS)
            return None
        if name == "gen" and len(args) == 1:
            if not args[0].isdigit() or not 1 <= int(args[0]) <= len(f.gens):
                self.err(line, 1, f"{ref}：图 {ref.head} 有 {len(f.gens)} 代，代次从 1 起")
                return None
            return f"gen({int(args[0])})"
        if name == "ring" and len(args) == 1:
            if args[0] not in people:
                self.err(line, 1, nobody.format(args[0]))
                return None
            return f"ring({args[0]})"
        if name in ("pair", "kids") and len(args) == 2:
            union = next((u for u in f.unions if {u.a, u.b} == set(args)), None)
            if union is None:
                have = "、".join(f"{u.a} 和 {u.b}" for u in f.unions) or "无"
                self.err(line, 1, f"{ref}：{args[0]} 和 {args[1]} 不是图上的一对夫妻；有：{have}")
                return None
            if name == "kids" and not union.kids:
                self.err(line, 1, f"{ref}：{union.a} 和 {union.b} 在图上没有孩子，没有亲子线")
                return None
            return f"{name}({union.a},{union.b})"
        self._not_ent(fig, ref, line, PED_ENTS)
        return None

    def _ent_mol(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """mol3d entities (V03-ARCH §2.3), all written with brackets: mol / lp / ang / cage /
        shape (molecule id). ``lp`` needs a molecule that has lone pairs."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        mols = {m.id: m for m in fig.result.fig.mols}
        if ref.args is None or name not in MOL_PARTS or len(ref.args) != 1:
            hint = f"；分子要写成 mol({name})" if ref.args is None and name in mols else ""
            self._not_ent(fig, ref, line, MOL_ENTS, hint)
            return None
        mol = mols.get(ref.args[0])
        if mol is None:
            self.err(line, 1, f"图 {ref.head} 里没有分子 {ref.args[0]}；有：{'、'.join(mols)}")
            return None
        if name == "lp" and not mol.lobes:
            self.err(line, 1, f"{ref}：{mol.id} 的中心原子上没有孤电子对，没有东西可画")
            return None
        return f"{name}({mol.id})"

    def _ent_v05(self, fig: _Fig, ref: Ref, line: int) -> str | None:
        """Entities of the v0.5 figures (the module docstring of contracts/lesson.py). line1d: ``axis``, ``set(s)``, a
        point; diagram: an item, a point, ``all``; calc has none (it takes no room on the board)."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        f, args = fig.result.fig, ref.args
        if fig.kind == "calc":
            self.err(line, 1, f"图 {ref.head} 是演算块（calc），板上不占位置、没有实体；它的值用槽位 {{={ref.head}.x}} 写出来")
            return None
        if fig.kind == "line1d":
            if args is None and (name == "axis" or name in f.pts):
                return name
            if name == "set" and args is not None and len(args) == 1 and args[0] in f.sets:
                return f"set({args[0]})"
            if name == "set" and args is not None and len(args) == 1:
                self.err(line, 1, f"数轴 {ref.head} 上没有集合 {args[0]}；有：{'、'.join(f.sets) or '无'}")
                return None
            self._not_ent(fig, ref, line, LINE_ENTS)
            return None
        if args is None and (name == "all" or name in f.items or name in f.pts):
            return name
        self._not_ent(fig, ref, line, DIAGRAM_ENTS)
        return None

    def _grid(self, act: Action) -> dict | None:
        """``grid G.trend [row=<key>] [col=<n> [to=<m>]]`` → ``fig.grid`` with explicit cells: the
        selected rows × columns plus the header cell of every selected row (V02-ARCH §2.3). The
        tables are the kernel's: ``trend`` of a plot2d figure, the cross tables of a pedigree."""
        ref = act.refs[0]
        if ref.head in self.aliases:
            self.err(act.line, None, f"grid 揭示的是图里的表格，{ref.head} 是材料")
            return None
        fig = self._figctx(ref.head, act.line)
        if fig is None:
            return None
        if fig.kind not in TABLE_KINDS:
            self.err(act.line, None, f"grid 只用于函数图像（plot2d）的表格和系谱图（pedigree）的棋盘格，"
                                     f"图 {ref.head} 是 {fig.kind}，没有表")
            return None
        if bad := sorted(set(act.opts) - {"row", "col", "to"}):
            self.err(act.line, None, f"grid 只接受 row=、col=、to=，不认识「{bad[0]}=」")
            return None
        tables = fig.result.fig.tables
        if len(ref.path) != 1 or ref.args is not None:
            self.err(act.line, 1, f"grid 后面要写「<图>.<表>」（如 {ref.head}.{next(iter(tables), 'trend')}），而不是 {ref}")
            return None
        table = tables.get(ref.path[0])
        if table is None:
            self.err(act.line, 1, f"图 {ref.head} 里没有表 {ref.path[0]}；有：{'、'.join(tables) or '无'}")
            return None
        keys = [row.key for row in table.rows]
        ncol = len(table.rows[0].cells) if table.rows else 0
        rows = list(range(len(keys)))
        if "row" in act.opts:
            if act.opts["row"] not in keys:
                self.err(act.line, 1, f"表 {ref} 里没有行 {_optstr(act.opts['row'])}；有：{'、'.join(keys)}")
                return None
            rows = [keys.index(act.opts["row"])]
        cols = list(range(ncol))
        if "col" in act.opts or "to" in act.opts:
            if "col" not in act.opts:
                self.err(act.line, 1, "grid 的 to= 要和 col= 一起写（col=n to=m）")
                return None
            lo, hi = act.opts["col"], act.opts.get("to", act.opts["col"])
            if not all(isinstance(v, float) and v == int(v) for v in (lo, hi)) or not 1 <= lo <= hi <= ncol - 1:
                self.err(act.line, 1, f"表 {ref} 的列号是 1 到 {ncol - 1}（第 0 列是行表头），"
                                      f"而不是 col={_optstr(lo)}" + (f" to={_optstr(hi)}" if "to" in act.opts else ""))
                return None
            cols = list(range(int(lo), int(hi) + 1))
        cells = sorted({(r, c) for r in rows for c in cols} | {(r, 0) for r in rows})
        return {"k": "fig.grid", "fig": ref.head, "table": ref.path[0], "cells": cells}

    def _rel(self, fig: _Fig, ref: Ref, line: int) -> tuple[str, list[str]] | None:
        """Relation mark (rule 3: the kernel must confirm it)."""
        name = ref.path[0] if len(ref.path) == 1 else ""
        args = list(ref.args or [])
        if name in ("rt", "ang") and len(args) == 3 and all(len(split_points(a) or []) == 1 for a in args):
            if not self._pts_ok(fig, args, line):
                return None
            if len(set(args)) != 3:
                self.err(line, 1, f"{ref} 的三个点必须互不相同")
                return None
            if name == "ang":
                return "arc", args
            x, v, y = args
            ok = self._holds(fig, Call(fn="perp", args=[v + x, v + y]), line, f"{ref}：角 {x}{v}{y} 不是直角")
            return ("right", args) if ok else None
        if name in ("eq", "par") and len(args) == 2 and all(len(split_points(a) or []) == 2 for a in args):
            (a, b), (c, d) = (split_points(s) for s in args)
            if not self._pts_ok(fig, [a, b, c, d], line):
                return None
            if name == "par":
                ok = self._holds(fig, Call(fn="parallel", args=args), line, f"{ref}：{args[0]} 与 {args[1]} 不平行")
                return ("parallel", [a, b, c, d]) if ok else None
            rel = Call(fn="eq", args=[Call(fn="len", args=[a, b]), Call(fn="len", args=[c, d])])
            ok = self._holds(fig, rel, line, f"{ref}：{args[0]} 与 {args[1]} 不相等")
            return ("equal", [a, b, c, d]) if ok else None
        self.err(line, 1, f"mark 后面要么是关系标记 {ref.head}.rt(X,V,Y) / ang(X,V,Y) / eq(AB,CD) / par(AB,CD)，"
                          f"要么是材料锚点，而不是 {ref}")
        return None

    # ------------------------------------------------------------ material references

    def _anchor(self, alias: str, aid: str, line: int) -> tuple[AnchorBlock, AnchorLine | None] | None:
        ids = []
        for block in self.index[alias].blocks:
            if block.id == aid:
                return block, None
            for ln in block.lines:
                if ln.id == aid:
                    return block, ln
            ids += [block.id, *(ln.id for ln in block.lines)]
        self.err(line, 1, f"锚点 {alias}.{aid} 不存在；可用：{'、'.join(ids)}")
        return None

    def _no_index(self, alias: str, line: int) -> bool:
        if alias not in self.index:
            self.warn(line, None, f"材料 {alias} 没有锚点索引，这条材料动作已省略")
        return alias not in self.index

    def _mat_mark(self, act: Action) -> dict | None:
        ref = act.refs[0]
        alias, aid = ref.head, ".".join(ref.path)
        if ref.args is not None or not ref.path:
            self.err(act.line, 1, f"材料锚点要写成 {alias}.q1.L2，而不是 {ref}")
            return None
        if self._no_index(alias, act.line) or (found := self._anchor(alias, aid, act.line)) is None:
            return None
        block, ln = found
        op = {"k": "mat.mark", "mat": alias, "page": block.page, "style": act.style or "rule",
              "quads": [(ln or block).quad], "src": aid, "coarse": False}
        if act.quote is None or not normalize(act.quote):
            return op
        pages = self.index[alias].pages
        page = next((p for p in pages if p.n == block.page), None)
        for cand in [ln] if ln else block.lines:
            if hit := find_quote(cand, act.quote):
                quad = span_quad(cand, *hit, page.w if page else 1, page.h if page else 1)
                return {**op, "quads": [quad], "src": f"{cand.id}[{hit[0]}:{hit[1]}]"}
        if self.strict_quotes and _LATIN_OR_DIGIT.search(normalize(act.quote)):
            # the script quotes a letter or a number the material does not have there: it was
            # written for another problem (Aa for aa, PA=2 for PA=3), not merely typeset differently
            self.err(act.line, 4, f"引文「{act.quote}」在 {alias}.{aid} 里没有精确匹配；带字母或数字的引文必须和材料一字不差"
                                  "（这份讲稿写的不是这份材料上的题）")
            return None
        self.warn(act.line, 4, f"引文「{act.quote}」在 {alias}.{aid} 里没有精确匹配，已退为整行侧边条（coarse）")
        return {**op, "style": "bar", "coarse": True}

    def _mat_view(self, act: Action) -> dict | None:
        alias, focus = act.refs[0].head, act.opts.get("focus")
        if set(act.opts) - {"focus"} or (focus is not None and not isinstance(focus, str)):
            self.err(act.line, None, f"view {alias} 只接受 focus=<锚点>")
            return None
        if self._no_index(alias, act.line):
            return None
        if focus is None:
            return {"k": "mat.view", "mat": alias, "page": 0, "quad": FULL_PAGE}
        if (found := self._anchor(alias, focus, act.line)) is None:
            return None
        block, ln = found
        return {"k": "mat.view", "mat": alias, "page": block.page, "quad": (ln or block).quad}


def _optstr(v: float | str) -> str:
    return v if isinstance(v, str) else f"{v:g}"


def _find_exact(src: str, quote: str) -> tuple[int, int] | None:
    """``[c0, c1)`` of the first occurrence of ``quote`` in ``src``; white space is ignored on both sides
    (``(n-1)d`` finds ``(n - 1)d``), nothing else is. None when it is not there."""
    i = src.find(quote)
    if i >= 0:
        return i, i + len(quote)
    want = "".join(quote.split())
    if not want:
        return None
    keep = [k for k, ch in enumerate(src) if not ch.isspace()]
    packed = "".join(src[k] for k in keep)
    j = packed.find(want)
    if j < 0:
        return None
    return keep[j], keep[j + len(want) - 1] + 1


def _compiler(source: str | Script, kernel: KernelPort, anchors, problem_text, materials, strict_checks,
              strict_quotes: bool = False, scheme: LessonScheme | None = None, open_rule: str = "warn",
              vet_budget_ms: int = gen.PREP_BUDGET_MS, partial: bool = False, pic_gen: bool = False) -> _Compiler:
    script = parse(source) if isinstance(source, str) else source
    return _Compiler(script, kernel, anchors, problem_text, materials, strict_checks, strict_quotes,
                     scheme, open_rule, vet_budget_ms, partial, pic_gen)


def compile_detailed(source: str | Script, kernel: KernelPort,
                     anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
                     problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
                     strict_checks: bool = True, strict_quotes: bool = False, scheme: LessonScheme | None = None,
                     open_rule: str = "warn", vet_budget_ms: int = gen.PREP_BUDGET_MS, partial: bool = False,
                     pic_gen: bool = False) -> Compiled:
    """Like ``compile`` but also returns the kernel results, the warning diagnostics and (general tier)
    every claim with its verdict."""
    c = _compiler(source, kernel, anchors, problem_text, materials, strict_checks, strict_quotes,
                  scheme, open_rule, vet_budget_ms, partial, pic_gen)
    lesson = c.run()
    return Compiled(lesson, {name: f.result for name, f in c.figs.items()}, c.diags, c.vet_log)


def compile(source: str | Script, kernel: KernelPort,  # noqa: A001 - the documented name
            anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
            problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
            strict_checks: bool = True, strict_quotes: bool = False, scheme: LessonScheme | None = None,
            open_rule: str = "warn", vet_budget_ms: int = gen.PREP_BUDGET_MS, partial: bool = False,
            pic_gen: bool = False) -> Lesson:
    """Compile a ``.bs`` source (or a parsed ``Script``) into an unbaked ``Lesson``.

    ``anchors``: the anchor index of the lesson's material(s), in ``use`` order; without it,
    material actions are dropped with a warning. ``problem_text``: the text rule 2 checks numbers
    against (default: the anchor lines). ``strict_checks=False`` turns a failed ``check`` into a
    warning (the kernel value wins). ``strict_quotes=True`` (the prep pipeline) makes a material
    quote that has a Latin letter or a digit in it and does not match its anchor an error instead
    of a coarse side bar: such a miss means the script is about another problem (FIX3 §1).

    v0.5: ``scheme`` (a model-written lesson's ``LessonScheme``) turns on the scheme rules (stanza ids,
    titles and briefs as in the scheme) and names the answer of rule G5. General tier only:
    ``open_rule`` is what rule G4 (more than 40 % of the claims open) does, ``"error"`` in the early
    repair rounds and ``"warn"`` (default) in the last one and for hand-written lessons;
    ``vet_budget_ms`` bounds the one ``KernelPort.vet`` call (prep 20000, a live answer 800 per
    sentence). The kernel must satisfy ``contracts.VetPort`` for a ``tier general`` script.

    v0.6: ``partial=True`` compiles a streamed lesson stanza by stanza (V05-ARCH §3.5): the model layer, the
    stanzas written so far (each with the polls that follow it) and a temporary ``qa _fallback``. Rule 6, the qa
    structure, rule G5, the "1–4 polls" bound and the scheme's polls of unwritten parts are not checked, and the
    scheme rules only look at the parts written so far; everything else (P1–P4 included) is.

    v0.8: ``pic_gen=True`` (the user switched generated pictures on) compiles ``pic gen := 图注`` into an ``OpPic``
    with ``gen`` (state pending); off (default), such a line is dropped with a warning.
    Raises ``ScriptError`` listing every violation with its line.
    """
    return compile_detailed(source, kernel, anchors, problem_text=problem_text, materials=materials,
                            strict_checks=strict_checks, strict_quotes=strict_quotes, scheme=scheme,
                            open_rule=open_rule, vet_budget_ms=vet_budget_ms, partial=partial, pic_gen=pic_gen).lesson


def lint(source: str | Script, kernel: KernelPort,
         anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
         problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
         strict_checks: bool = True, strict_quotes: bool = False, scheme: LessonScheme | None = None,
         open_rule: str = "warn", vet_budget_ms: int = gen.PREP_BUDGET_MS, partial: bool = False,
         pic_gen: bool = False) -> list[Diag]:
    """Every error and warning of a script, without raising."""
    try:
        c = _compiler(source, kernel, anchors, problem_text, materials, strict_checks, strict_quotes,
                      scheme, open_rule, vet_budget_ms, partial, pic_gen)
    except ScriptError as e:  # syntax errors
        return e.diags
    try:
        c.run()
    except ScriptError:
        pass
    return sorted(c.diags, key=lambda d: d.line)
