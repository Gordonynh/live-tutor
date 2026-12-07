"""``compile(script, kernel, anchors) -> Lesson`` (unbaked). MVP-ARCH §4.1–§4.3, §9.2;
figure kinds ``plot2d`` and ``chem``: docs/V02-ARCH.md §2.

The compiler never does geometry, calculus or chemistry itself: coordinates, values, readings,
tables, coefficients and relation checks all come from the ``KernelPort``. It enforces the six
rules of §4.1 (per figure kind: V02-ARCH §2.4) and reports every violation with its source line
(``ScriptError``); non-fatal findings end up in ``Lesson.warnings``.

Rule 2 (every number comes from the problem text or from a kernel slot) covers, as errors, the
Arabic numbers of the narration, of ``jot`` / ``meas`` payloads and of ``eq`` lines (there 0 and 1
and the index of a name are free), and the numbers on ``solid`` / ``func`` / ``span`` / ``rxn``
lines. Numbers the narration or a ``jot`` writes as Chinese numerals (「最大值是五」) are checked
against the problem text and the facts of the lesson's figures and reported as warnings: that scan
reads free text (``spoken_numbers``), so it advises and does not stop the build.

Unbaked means: every ``Utt`` has ``audio=None, dur=0, timing="interp", times=[]`` and every op
``t=0, dur=0``. ``bake`` fills those in.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from contracts import (
    COLUMN_W,
    CONTRACT_VERSION,
    AnchorBlock,
    AnchorIndex,
    AnchorLine,
    Call,
    KernelPort,
    KernelResult,
    Lesson,
    Material,
)

from .errors import Diag, ScriptError
from .nodes import Action, Cue, FigBlock, Ref, Say, Script, Section, Slot
from .parser import FUNC_FNS, IDENT_RE, SCALAR_FNS, formula_elements, parse, species_id, split_points
from .quote import find_quote, normalize, span_quad

QA_VERBS = {"pulse", "mark", "show", "jot", "meas", "grid"}  # §9.2, V02-ARCH §2.3
RESERVED_QA = {"_fallback", "_filler"}
FULL_PAGE = (0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0)

CJK_RE = re.compile(r"[⺀-鿿豈-﫿＀-￯]")
# a number that is not the digits of a point name (A1, A_1, A_{1}) and not the tail of another number
NUM_RE = re.compile(r"(?<![A-Z])(?<![A-Z]_)(?<![A-Z]_\{)(?<![\d.])\d+(?:\.\d+)?")


# a number of a scalar expression (not the digits of a name such as x1)
EXPR_NUM_RE = re.compile(r"(?<![A-Za-z_\d.])\d+(?:\.\d+)?")
# a number written by hand on an `eq` line: as NUM_RE, and the index of a variable (x_1, x_{2}) is a name too
EQ_NUM_RE = re.compile(r"(?<![A-Z])(?<![A-Za-z]_)(?<![A-Za-z]_\{)(?<![\d.])\d+(?:\.\d+)?")
EQ_FREE = frozenset({"0", "1"})  # f'(x)=0, x^2+1: structure of a formula, not a computed value

# ---- Chinese numerals in the narration (rule 2 at warning level, see ``_check_spoken``)
_ZH_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_UNIT = {"十": 10, "百": 100, "千": 1000}
_ZH = "零〇一二两三四五六七八九十百千万亿"
ZH_NUM_RE = re.compile(rf"[{_ZH}]+(?:点[零〇一二三四五六七八九]+)?")
# Words that contain a numeral but state no quantity; they are blanked before the scan.
ZH_WORD_RE = re.compile(
    rf"第[{_ZH}]+"  # ordinals: 第二问, 第一步
    rf"|[{_ZH}]+(?:角形|角函数|角板|棱柱|棱锥|棱台|边形|面角|面体|视图|象限|等分|线合一|元酸|元碱)"  # 三角形, 四棱锥, 二面角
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


def spoken_numbers(text: str) -> list[tuple[str, str]]:
    """(numeral as written, its value) for every Chinese numeral in ``text`` that states a
    quantity: not part of a word (三角形, 第二问, 二氧化锰), not a small count before a measure word."""
    text = ZH_WORD_RE.sub(lambda m: " " * len(m.group()), text)
    out = []
    for m in ZH_NUM_RE.finditer(text):
        value = zh_number(m.group())
        if value is None:
            continue
        rest = text[m.end():]
        small = "." not in value and int(value) < 10
        if small and rest[:1] and rest[0] in ZH_MEASURE and not ZH_PARTICLE_RE.match(rest) and not rest.startswith("根号"):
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


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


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
class Compiled:
    lesson: Lesson
    results: dict[str, KernelResult]  # figure name -> kernel output
    diags: list[Diag]  # warnings (errors raise)


class _Compiler:
    def __init__(self, script: Script, kernel: KernelPort, anchors, problem_text: str | None,
                 materials: Mapping[str, Material] | None, strict_checks: bool):
        self.script, self.kernel = script, kernel
        self.problem_text, self.strict_checks = problem_text, strict_checks
        self.diags: list[Diag] = []
        self.figs: dict[str, _Fig] = {}
        self.broken: set[str] = set()  # figures already reported; do not cascade "unknown figure"
        self.kernel_warnings: list[str] = []
        self.numbers: set[str] = set()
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
        stanzas = [{"id": sec.id, "title": sec.title, "utts": self._utts(sec, sec.id)} for sec in s.stanzas]
        qas = [{"id": sec.id, "triggers": sec.triggers, "utts": self._utts(sec, f"qa.{sec.id}")} for sec in s.qas]
        self._structure()
        self._rule6()
        errors = [d for d in self.diags if d.severity == "error"]
        if errors:
            raise ScriptError(errors)
        warnings = [f"第{line}行 !unsupported：{why}（本课不带图）" for why, line in s.unsupported]
        warnings += self.kernel_warnings + [str(d) for d in self.diags]
        return Lesson.model_validate({
            "v": CONTRACT_VERSION, "id": s.id or "lesson", "title": s.title, "column_w": COLUMN_W,
            "warnings": warnings, "materials": self.materials,
            "figs": {name: f.result.fig for name, f in self.figs.items()},
            "stanzas": stanzas, "qas": qas,
        })

    def _structure(self) -> None:
        s = self.script
        if not s.stanzas:
            self.err(s.line, None, "脚本里没有任何 stanza")
        for sec in s.stanzas + s.qas:
            if not sec.says:
                self.err(sec.line, None, f"{sec.kind} {sec.id} 下面没有讲稿（>）")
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
        for chk in sc.checks:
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

    def _model_ok(self, fb: FigBlock) -> bool:
        """Rule 1 inside the fig block: every point and name is defined before it is used."""
        n0 = len(self.diags)
        {"solid3d": self._solid_ok, "plot2d": self._plot_ok, "chem": self._chem_ok}[fb.scene.kind](fb)
        return len(self.diags) == n0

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
                    scalar(d.expr, d.line, {d.var, "pi", "e"})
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
            elif isinstance(val, list) or key == "apex":
                pts.update([val] if isinstance(val, str) else val)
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
        ``span`` / ``rxn`` lines must be in that text too."""
        solids: list[tuple[int, str, set[str]]] = []  # (line, what, numbers written there)
        for fb in self.script.figs:
            sc = fb.scene
            if sc.kind == "plot2d":
                solids += [(f.line, "func 行", set(EXPR_NUM_RE.findall(f.expr))) for f in sc.funcs if isinstance(f.expr, str)]
                if sc.span is not None:
                    solids.append((sc.span.line, "span 行", set(EXPR_NUM_RE.findall(f"{sc.span.lo},{sc.span.hi}"))))
                continue
            if sc.kind == "chem":  # subscripts and charges
                formulas = " ".join(sp.formula for sp in [*sc.rxn.lhs, *sc.rxn.rhs])
                solids.append((sc.rxn.line, "rxn 行", set(re.findall(r"\d+", formulas))))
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

            walk(list(fb.scene.solid.args.values()))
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
        for num in sorted({_nfkc(m.group()) for m in NUM_RE.finditer(text)} - self.numbers):
            self.err(line, 2, f"{where}里的数字 {num} 没有出现在题目原文里；算出来的值请用槽位 {{=F.x}}")

    def _check_eq(self, act: Action) -> None:
        """Rule 2 on an ``eq`` line: a number outside a slot must be in the problem text. 0 and 1
        are free (``f'(x)=0``), and so is the index of a name (``x_1``, ``A_1``)."""
        for part in act.text:
            if isinstance(part, str):
                for num in sorted({_nfkc(m.group()) for m in EQ_NUM_RE.finditer(part)} - self.numbers - EQ_FREE):
                    self.err(act.line, 2, f"eq 里的数字 {num} 没有出现在题目原文里；算出来的值请用槽位 {{=F.x}}")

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
        for word, value in dict.fromkeys(spoken_numbers(text)):
            if value not in known:
                self.warn(line, 2, f"{where}里的数「{word}」既不在题目原文里，也不是内核算出的任何一个值；"
                                   f"算出来的值请用槽位 {{=F.x}}")

    def _rule6(self) -> None:
        for fig in self.figs.values():
            sc, used = fig.block.scene, set(fig.used)

            def scan(term: str | Call) -> None:
                if isinstance(term, Call):
                    for a in term.args:
                        scan(a)
                else:
                    used.update(IDENT_RE.findall(term))

            for decl in [*sc.asks, *sc.proves]:
                scan(decl.expr)
            if sc.kind == "plot2d":  # an ask a point, a derived function or the span is built on is used
                for decl in [*sc.lets, *sc.funcs]:
                    scan(decl.expr)
                if sc.span is not None:
                    scan(sc.span.lo)
                    scan(sc.span.hi)
            for chk in sc.checks:
                used.add(chk.name)
                scan(chk.expr)
            for ask in sc.asks:
                if ask.name not in used:
                    self.err(ask.line, 6, f"ask {ask.name} 没有被引用过；请在讲稿或板书里用 {{={sc.name}.{ask.name}}}，或者删掉它")

    # ------------------------------------------------------------ utterances

    def _utts(self, sec: Section, prefix: str) -> list[dict]:
        out = []
        for i, say in enumerate(sec.says, 1):
            uid = f"{prefix}.u{i}"
            text, cues = self._say(say)
            ops: list[dict] = []
            for act in say.actions:
                if act.cue not in cues:
                    self.err(act.line, 1, f"提示点 @{act.cue} 没有出现在上面那句讲稿里")
                elif sec.kind == "qa" and act.verb not in QA_VERBS:
                    self.err(act.line, None, f"qa 分支里不能用 {act.verb}，只能用 {' / '.join(sorted(QA_VERBS))}")
                elif (body := self._op(act)) is not None:
                    ops.append({"id": f"{uid}.{len(ops) + 1}", "at": cues[act.cue], "t": 0, "dur": 0, **body})
            out.append({"id": uid, "say": text, "audio": None, "dur": 0, "timing": "interp", "times": [], "ops": ops})
        return out

    def _say(self, say: Say) -> tuple[str, dict[int, int]]:
        """Final spoken text and the character offset of every cue in it (``@0`` = 0)."""
        out, cues = "", {0: 0}
        for part in say.parts:
            if isinstance(part, Cue):
                cues[part.n] = len(out)
            elif isinstance(part, Slot):
                out += self._slot(part, "say", say.line)
            else:
                self._check_numbers(part, say.line, "讲稿")
                self._check_spoken(part, say.line, "讲稿")
                out += part
        return out, cues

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
            form = fact
            if slot.fmt == "deg":
                if fact.deg is None:
                    self.err(line, 1, f"{slot.fig}.{slot.name} 不是角（{fact.kind}），不能用 :deg")
                    return ""
                form = fact.deg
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
        if act.verb == "jot":
            runs = self._runs(act)
            return {"k": "text", "role": act.role, "runs": runs} if runs else None
        if act.verb == "eq":
            self._check_eq(act)
            return {"k": "math", "tex": self._tex(act)}
        if act.verb == "grid":
            return self._grid(act)
        if act.verb in ("show", "pulse", "meas"):
            if len({r.head for r in act.refs}) != 1:
                self.err(act.line, None, "一条动作只能指向同一张图")
                return None
            fig = self._figctx(act.refs[0].head, act.line)
            if fig is None:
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
                    for ent in ents:
                        if ent is not None and ent not in fig.result.fig.pts:
                            self.err(act.line, 1, f"函数图像上 meas 只能标点，{act.refs[0].head}.{ent} 不是点")
                            ents[ents.index(ent)] = None
                self._check_numbers("".join(p for p in act.text if isinstance(p, str)), act.line, "meas ")
                op["tex"] = self._tex(act)
            return None if None in ents else op
        target = act.refs[0]
        if target.head in self.aliases:
            return self._mat_mark(act) if act.verb == "mark" else self._mat_view(act)
        fig = self._figctx(target.head, act.line)
        if fig is None:
            return None
        if fig.kind != "solid3d":  # V02-ARCH §2.3: turning and relation marks exist on solids only
            what = "view（转动）" if act.verb == "view" else "关系标记（mark …rt / ang / eq / par）"
            self.err(act.line, None, f"{what}只用于立体图（solid3d），图 {target.head} 是 {fig.kind}")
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

    def _runs(self, act: Action) -> list[dict]:
        """Split a jot payload into text / math runs. A value slot outside ``$…$`` is math; a
        proof slot outside math is spliced in as board source. Math that follows math with
        nothing in between is one run (``$x_1=${=G.x1}`` -> ``x_1=-1``): typeset apart, the
        ``=`` would get its space on one side only."""
        runs: list[dict] = []
        math = False
        buf = ""

        def flush(kind: str) -> None:
            nonlocal buf
            if buf and kind == "math":
                self._no_cjk(buf, act.line)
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
                if written and not math:  # the author's own words (not a proof the kernel worded)
                    self._check_spoken(piece, act.line, "jot ")
                buf += piece

        for part in act.text:
            if isinstance(part, str):
                self._check_numbers(part, act.line, "jot ")
                feed(part, written=True)
            elif math:
                buf += self._slot(part, "tex", act.line)
            elif part.kind == "=":
                flush("text")
                buf = self._slot(part, "tex", act.line)
                flush("math")
            else:
                feed(self._slot(part, "board", act.line))
        if math:
            self.err(act.line, None, "jot 里的 $ 不成对")
        flush("text")
        return runs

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
        pts = [p for a in ref.args for p in (split_points(a) or ["?"])]
        if name not in ("face", "ang") or len(pts) != len(ref.args) or "?" in pts:
            hint = "关系标记只能跟在 mark 后面" if name in ("rt", "eq", "par") else "可用 face(…)、ang(…)"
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

    def _grid(self, act: Action) -> dict | None:
        """``grid G.trend [row=<key>] [col=<n> [to=<m>]]`` → ``fig.grid`` with explicit cells: the
        selected rows × columns plus the header cell of every selected row (V02-ARCH §2.3)."""
        ref = act.refs[0]
        if ref.head in self.aliases:
            self.err(act.line, None, f"grid 揭示的是图里的表格，{ref.head} 是材料")
            return None
        fig = self._figctx(ref.head, act.line)
        if fig is None:
            return None
        if fig.kind != "plot2d":
            self.err(act.line, None, f"grid 只用于函数图像（plot2d）的表格，图 {ref.head} 是 {fig.kind}，没有表")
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


def _compiler(source: str | Script, kernel: KernelPort, anchors, problem_text, materials, strict_checks) -> _Compiler:
    script = parse(source) if isinstance(source, str) else source
    return _Compiler(script, kernel, anchors, problem_text, materials, strict_checks)


def compile_detailed(source: str | Script, kernel: KernelPort,
                     anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
                     problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
                     strict_checks: bool = True) -> Compiled:
    """Like ``compile`` but also returns the kernel results and the warning diagnostics."""
    c = _compiler(source, kernel, anchors, problem_text, materials, strict_checks)
    lesson = c.run()
    return Compiled(lesson, {name: f.result for name, f in c.figs.items()}, c.diags)


def compile(source: str | Script, kernel: KernelPort,  # noqa: A001 - the documented name
            anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
            problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
            strict_checks: bool = True) -> Lesson:
    """Compile a ``.bs`` source (or a parsed ``Script``) into an unbaked ``Lesson``.

    ``anchors``: the anchor index of the lesson's material(s), in ``use`` order; without it,
    material actions are dropped with a warning. ``problem_text``: the text rule 2 checks numbers
    against (default: the anchor lines). ``strict_checks=False`` turns a failed ``check`` into a
    warning (the kernel value wins). Raises ``ScriptError`` listing every violation with its line.
    """
    return compile_detailed(source, kernel, anchors, problem_text=problem_text, materials=materials,
                            strict_checks=strict_checks).lesson


def lint(source: str | Script, kernel: KernelPort,
         anchors: AnchorIndex | Sequence[AnchorIndex] | None = None, *,
         problem_text: str | None = None, materials: Mapping[str, Material] | None = None,
         strict_checks: bool = True) -> list[Diag]:
    """Every error and warning of a script, without raising."""
    try:
        c = _compiler(source, kernel, anchors, problem_text, materials, strict_checks)
    except ScriptError as e:  # syntax errors
        return e.diags
    try:
        c.run()
    except ScriptError:
        pass
    return sorted(c.diags, key=lambda d: d.line)
