"""Prompt files (docs/V04-ARCH.md §4.4): ``<name>.v<version>.md`` next to this module.

    p = prompt("fig")                     # newest version of fig
    system = p.render(cheatsheet=..., example=...)
    req.prompt = p.id                     # "fig@v1": part of the model response cache key

A file is a small header between ``---`` lines (``name``, ``version``, ``role``, ``inputs``) and a
Chinese body whose ``{{placeholders}}`` are the header's ``inputs``. ``render`` refuses a missing
or an unknown placeholder, so a prompt and its caller cannot drift apart silently.

The cheat sheet (templates, constructors, measures, verbs, slot syntax) is generated from the
parser's whitelists in ``boardscript.parser``, not copied by hand (§4.4).

v0.5 (docs/V05-ARCH.md §2.6, §3.2): ``fig@v2`` (template / calc / ``!unsupported``), ``scheme@v1`` (the
scheme as strict JSON), ``dual@v1`` (the second, independent reading of what the problem asks),
``script@v2`` (two modes, ``exact`` and ``general``, see ``SCRIPT_MODE``) and ``repair@v2``. The cheat sheet
gains the calc / line1d / diagram statements and the v0.5 presentation verbs; ``cheatsheet("calc")`` is the
calc part alone (for ``dual@v1``). Every prompt carries one fixed phrase that the scripted mock models key
on (``MARKERS``); keep them when writing a new version.

v0.6 (docs/V05-ARCH.md §3.3, §9.2; this registry belongs to WP6-K): ``live@v2`` (role ``answerer``) replaces
``live@v1`` as the newest ``live``: the tier of the lesson (``LIVE_MODE``: exact = every number a slot, general = literal
formulas in ``jot $…$`` that the vet layer checks), ``% <calc statement>`` lines the kernel evaluates on the spot (block
``Z``, ``% let t = F.x`` imports a fact), a first sentence of at most twenty characters, and the user message's
``<brief>`` / ``<poll>`` / ``<last>`` parts (the interrupted stanza's brief, the poll the student is answering, the
reason code of the last dropped answer). ``cheatsheet("live")`` is the qa part of the presentation layer plus the calc
statements. ``script@v2`` gains polls and ``swap`` / ``wipe`` / ``page`` in its own file (WP6-B); its id stays.
``live`` joins ``MARKERS`` with the phrase ``live@v1`` already had (「讲到一半」).

讲法修订 (2026-12-12, docs/V05-ARCH.md §3.2, §3.2.1): ``scheme@v2`` makes verify optional (only for a real check; a
verify part still cites a checked ask or a proof) and gives an option that needs real calculation its own solve part;
``script@v3`` asks for the equation behind every computed result (spoken and written as one board line), bans
「列出方程，解得…」-style hand waves, repeated clauses and circular sentences. Same inputs and markers as the versions
before; ``scheme@v1`` and ``script@v2`` stay readable (``prompt(name, version)``).

读题只看关键 (2026-12-12): ``scheme@v3`` and ``script@v4`` make the read part (审题) pick out only what matters: the
givens that decide the method (each marked on the problem card), what is asked and, for multiple choice, what each option
asks in a few words. No reading of the stem: the verbatim reading is the deterministic stanza ``b0`` (``reading.py``),
which the learner may skip (``lt.pref.readFirst``). ``teaching.py`` flags a read stanza that still reads the problem out
(``[讲法] 照读``). Same inputs and markers; ``scheme@v2`` and ``script@v3`` stay readable.

展开图 (2026-12): ``fig@v3``, ``scheme@v4``, ``script@v5`` and ``stanza@v4`` make a shortest path on a solid's surface (or
any 「把侧面展开」 step) draw the net: the model layer adds a plane2d block ``net F EBC ECD h=…`` (the kernel lays the
faces out from the solid's lengths, moved vertices are primed: ``D'``), the scheme's solve part says which faces unfold
about which edge, and the stanza shows ``F.net(EBC,ECD)`` (the faces turning flat in the 3D view) before drawing the flat
net, the segment and its marks, so the ``eq`` / ``jot`` lines that follow refer to something on the board. The cheat
sheet gains the ``net`` line, primed point names and the ``net(…)`` entity. Same inputs and markers; the older files stay
readable.

讲法 2026-12 (the re-prep of lb85c40b0f2 with the 展开图 prompts): ``scheme@v5``, ``script@v6`` and ``stanza@v5``. A
false option gets a decisive reason (a contradiction with a given or a concrete counterexample), never 「不一定」 /
「推不出」; the net (and values that hold only under one option's extra condition) appears only in the stanza that
unfolds, not in 审题 / 思路; angles are said and written in degrees (a slot of an angle without a format is in degrees
now, ``:rad`` asks for radians; the cheat sheet says so). ``teaching.py`` checks the first two (``[讲法] 留余地``,
``[讲法] 展开图太早``) and ``scheme.check_scheme`` refuses a read / idea part citing the net. Same inputs and markers; the
older files stay readable.

Prep harness (docs/PREP-HARNESS.md §4.2, phase 1): ``stanza@v1`` (one stanza and its poll per request; the 讲法, poll and
swap / wipe / page rules of ``script@v4`` word for word) and ``qa@v1`` (the qa branches alone), split from ``script@v4``,
same inputs. Used only when ``LT_PREP_ENGINE`` is ``harness`` / ``harness+fallback``. ``stanza@v2`` / ``qa@v2`` (same
inputs and markers): the stanza request's task now carries the board (live tagged blocks with their content, formulas so
far, tag names taken), the poll id to use, the answers of later polls and the asks not yet written, and the prompt says
how to use them; qa tags start with ``qa_`` (tags are unique per lesson and the stanzas are written at the same time).

Prep harness, phase 2 (docs/PREP-HARNESS.md §3 step A, §11): ``analyze@v1`` (role ``task``: a small model reads the
problem into a ``ProblemCard`` JSON: givens quoted word for word, what each part / option asks and its method families,
the quantities the lesson names with their meanings, the figure kind; no answers, no verdicts, no computed numbers).
``fig@v4`` and ``scheme@v6`` are ``fig@v3`` / ``scheme@v5`` word for word plus a ``{{card_rules}}`` slot: empty without a
card (the rendered system prompt is then byte for byte the old one), ``CARD_RULES[name]`` with a card (which the user
message carries as ``<problem_card>``). The card's rules: a reading aid, never a fact; one ``ask`` per named quantity
even when two are equal (``AO`` and the height ``hc`` both √2: two asks, two slots); each part has an ask or a prove;
the method families lead to the net block and the solid3d measures; the scheme's facts use each quantity's own slot.
Changing ``CARD_RULES`` changes ``fig@v4`` / ``scheme@v6``: add a new version instead.

Repair causes, 2026-12-13 (docs/PREP-HARNESS.md §11 item 19): ``stanza@v6``, ``script@v7`` and ``qa@v4`` are the files
before word for word; what changed is ``SCRIPT_MODE["general"]`` (their ``{{mode}}``): 先写后说 (the sentence that says a
computed number carries the eq that writes it; ``2:said_early``), an intermediate result said aloud is written in the
same eq (the old line said 「简单的算术口头带过」, which rule G2 then refused: ``2:number_unsourced``), and numbers in
board text are written where the vet layer can check them (a jot's conclusion as a slot, a given as a formula; a number
alone in prose is open / text). ``scheme@v7``: a brief is shown to the student in the scheme rail, so no computed number
(results, intermediate results, exponents, term counts) with an example of each (``scheme:number``).
Changing ``SCRIPT_MODE`` changes every prompt with ``{{mode}}``: add new versions of the newest ones.

Repair causes, round 2, 2026-12-13 (docs/PREP-HARNESS.md §11 item 20): ``qa@v5`` is ``qa@v4`` plus two lines: the eq
of the ``{{mode}}`` (先写后说, 一步一个 eq) is for the stanzas, a qa branch writes the same formula as
``@n jot derive := $…$`` (qa allows no ``eq``: ``qa_shape:verb``, also fixed in code, ``normalize`` ``qa_eq_jot``), and
more formulas go into jots of one sentence, never a fourth sentence (``qa_shape:says``). ``fig@v5`` is ``fig@v4`` plus one
rule: every intermediate quantity the board will write (a counting problem's total ``n`` and favourable ``m``, ``m1`` /
``m2`` per case, a term found first …) gets its own ``ask`` named as the board writes it, so the stanzas cite it as a slot
and the vet layer can check the formulas that use it (g07: only ``p`` was asked, every count was open).

Prep harness, phase 4 (docs/PREP-HARNESS.md §3 step F, §11 item 23): ``review@v1`` (role ``task``): one stanza that passed
its checks, its scheme part and the stanza before it → ``{skip, repeat, off_brief, unclear}``, each a short remark or empty.
Record-only (``harness/review.py``): never a repair, never in front of a push.

圆柱、圆锥 (2026-12, docs/V05-ARCH.md §2.3.4): ``fig@v6``, ``scheme@v8``, ``stanza@v7`` and ``script@v8`` are the files
before plus the solids of revolution: ``solid cylinder|cone|frustum`` with the points on the rims (``rim=A(0)``), their
measures (``lateral`` ``slant`` ``arc``, ``area`` / ``volume`` of ``body``), the lateral net ``net F side PA`` (a sector,
a rectangle or an annular sector; the cut's points twice, A and A'), the scheme's solve part saying along which
generatrix it is cut and where the sector angle / the rectangle's length come from, and the stanza showing
``F.net(PA)`` (the surface unrolling in the 3D view) before the flat net. The cheat sheet gains the same. Same inputs and
markers; the older files stay readable.

圆锥的弧长 (2026-12-13, docs/PREP-HARNESS.md §11 item 28): ``fig@v7`` (a shortest path on a lateral surface asks no
``lateral(body)``; a cone's sector also asks its radius and arc, ``val(apa*pa)``), ``scheme@v9`` (the sector angle from
the arc, θ = 2πr / l, never from the lateral area) and ``stanza@v8`` (the board line for it; squares, ``2 pi`` and the 2 of
the law of cosines may be written) are the files before plus one or two rules each. ``CARD_RULES["fig"]``: two card
quantities named only by case (``l`` / ``L``) keep the capital one capital.

qa reads the stanzas' cached prefix (2026-12-14, docs/PREP-HARNESS.md §11 item 32): ``qa@v6`` is no system prompt. The
qa request sends the **stanza** system prompt and the shared prefix (both byte for byte a stanza request's, so the
provider cache entry the first stanza wrote is read), then ``qa@v6`` rendered as the second user message: the qa rules
of ``qa@v5`` (output format, 讲法) word for word, a first paragraph saying which sections of the system prompt are for
the stanzas and do not apply this time, and the task line last (``QA_TASK``). No inputs; it carries the qa marker.
``LT_PREP_QA_SHARED=off`` sends the ``qa@v5`` layout again.

v1.0 (docs/V10-ARCH.md §5.1, WP10-D): ``live@v3`` (role ``answerer``) is ``live@v2`` word for word plus one section on
the user message's optional ``<learner>`` block (``tutor.learner.recall``): untrusted data that only adjusts how the
answer is told, never a fact to say, never a reason to give a poll's answer, a past stuck point mentioned only when
the student asks about that place. Same inputs and marker; ``live@v2`` stays readable. ``live`` is not a writing
prompt (``pipeline.CACHE_PROMPTS``): no learner data ever reaches prep.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
_FILE = re.compile(r"^([a-z]+)\.v(\d+)\.md$")
_SLOT = re.compile(r"\{\{(\w+)\}\}")

# The hand-written lesson shown as the example for each figure kind.
KIND_EXAMPLE = {"solid3d": "p01", "plot2d": "p03", "chem": "p04", "pedigree": "p05", "mol3d": "p06"}
# v0.5: the hand-written general-tier lessons (WP5-H); a built-in sketch stands in while a file is missing.
GENERAL_EXAMPLE = {"calc": "p08", "line1d": "p09"}
# The fixed phrase of each prompt (v0.5). Scripted mock models tell the steps apart by these.
MARKERS = {
    "fig": "这一步只做一件事",
    "scheme": "这一步只写课纲",
    "dual": "第二次独立读题",
    "script": "这一步写**呈现层**",
    "repair": "没有通过编译",
    "live": "讲到一半",  # live@v1, live@v2 (v0.6) and live@v3 (v1.0)
    "stanza": "这一步只写一段讲稿",  # prep harness (docs/PREP-HARNESS.md §4.2)
    "qa": "这一步只写问答分支",
    "analyze": "这一步只读题",  # prep harness step A (docs/PREP-HARNESS.md §3)
    "review": "这一步只审稿",  # prep harness step F (docs/PREP-HARNESS.md §3, phase 4)
}
# Guessing the kind of figure from the problem text, before the model has written a fig line.
_KIND_WORDS = (
    ("pedigree", ("遗传", "系谱", "基因", "患病", "显性", "隐性", "杂交", "自交", "配子")),
    ("mol3d", ("分子", "杂化", "空间构型", "键角", "价层电子对", "VSEPR", "孤电子对")),
    ("chem", ("配平", "氧化", "还原", "化学方程式", "反应", "电子转移", "离子")),
    ("plot2d", ("函数", "f(x)", "导数", "单调", "极值", "最大值", "最小值", "零点", "图像")),
    ("solid3d", ("棱锥", "棱柱", "正方体", "长方体", "二面角", "平面", "垂直", "四面体", "体积")),
    # v0.5: no template fits; the example is a calc lesson (only picks the example, never the tier)
    ("calc", ("数列", "等差", "等比", "通项", "前n项", "不等式", "解集", "概率", "排列", "组合", "恒等")),
)


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    role: str
    inputs: tuple[str, ...]
    body: str

    @property
    def id(self) -> str:
        return f"{self.name}@v{self.version}"

    def render(self, **values: str) -> str:
        missing = set(self.inputs) - set(values)
        extra = set(values) - set(self.inputs)
        if missing or extra:
            raise KeyError(f"prompt {self.id}: missing {sorted(missing)}, unknown {sorted(extra)}")
        return _SLOT.sub(lambda m: str(values[m.group(1)]), self.body)


def _parse(path: Path) -> Prompt:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: no header")
    head: dict[str, str] = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        head[key.strip()] = value.strip()
    inputs = tuple(x.strip() for x in head.get("inputs", "").strip("[]").split(",") if x.strip())
    body = text[m.end():].strip() + "\n"
    used = set(_SLOT.findall(body))
    if used != set(inputs):
        raise ValueError(f"{path.name}: placeholders {sorted(used)} != inputs {sorted(inputs)}")
    return Prompt(head["name"], int(head["version"]), head.get("role", ""), inputs, body)


@cache
def prompt(name: str, version: int | None = None) -> Prompt:
    """The prompt ``name`` at ``version`` (default: the newest file)."""
    found = {int(m.group(2)): p for p in HERE.glob(f"{name}.v*.md") if (m := _FILE.match(p.name)) and m.group(1) == name}
    if not found:
        raise FileNotFoundError(f"no prompt file {name}.v*.md in {HERE}")
    v = version if version is not None else max(found)
    if v not in found:
        raise FileNotFoundError(f"no prompt file {name}.v{v}.md")
    p = _parse(found[v])
    if p.name != name or p.version != v:
        raise ValueError(f"{found[v].name}: header says {p.id}")
    return p


def guess_kind(problem: str) -> str:
    for kind, words in _KIND_WORDS:
        if any(w in problem for w in words):
            return kind
    return "solid3d"


def example(examples_dir: Path, kind: str, figs_only: bool = False) -> str:
    """The hand-written lesson for ``kind`` (comments dropped), or only its header and fig blocks.
    ``calc`` / ``line1d`` (v0.5) show the general-tier lesson, or a built-in sketch until it exists."""
    if kind in GENERAL_EXAMPLE:
        path = Path(examples_dir) / f"{GENERAL_EXAMPLE[kind]}.bs"
        if not path.is_file():
            return _cut_figs(GENERAL_SKETCH, figs_only)
    else:
        path = Path(examples_dir) / f"{KIND_EXAMPLE.get(kind, 'p01')}.bs"
    if not path.is_file():
        return "（没有例子）"
    return _cut_figs(path.read_text(encoding="utf-8"), figs_only)


def _cut_figs(text: str, figs_only: bool) -> str:
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    if figs_only:
        cut = next((i for i, ln in enumerate(lines) if ln.startswith(("stanza ", "qa "))), len(lines))
        lines = lines[:cut]
    return "\n".join(ln for i, ln in enumerate(lines) if ln.strip() or (i and lines[i - 1].strip())).strip()


@cache
def cheatsheet(layer: str = "all") -> str:
    """``layer``: "model" (fig blocks), "present" (stanza / qa), "all", or "calc" (v0.5: the calc
    statements alone, for ``dual@v1``)."""
    from boardscript import parser as p
    from boardscript.compiler import QA_VERBS

    j = lambda xs: " ".join(sorted(xs))  # noqa: E731
    calc = [
        "  calc（演算，求解先行）：var <名> <定义域> [条件]，定义域：" + " ".join(p.VAR_DOMAINS)
        + "（例：var n int > 0）；func a(n) = 2 + 3*(n - 1)；let a1 = 2；ask <名> = <算子>(…)；"
        "prove <名> = holds(<关系>)；check <ask名> == <式子>",
        "    ask 右边最外层的算子：" + j(p.CALC_TOP) + "（value(a, 10) 是函数 a 在 10 处的值；"
        "右边不是这些算子时就是这个式子的精确值，例：ask p = choose(5, 2) / 2^5）",
        "    式子里可用的函数：" + j(p.CALC_FNS) + "；常数 pi e；乘号写 *，乘方写 ^",
        "    关系一律写成调用：" + j(p.CALC_RELS) + "（例：solve(eq(x^2 - 4*x + 3, 0), x)、solve(lt(x^2 - 3*x - 4, 0), x)、"
        "holds(gt(s10, 100))），只能写在 solve / roots / holds 的参数里",
        "    例：sum(a(k), k, 1, 10) 前十项和；solve(…, x) 得有限解集或区间并；名字不能用保留字："
        + j(p.CALC_RESERVED - p.CALC_FNS - p.CALC_TOP - p.CALC_RELS - p.CALC_PREDICATES),
    ]
    if layer == "calc":
        return "\n".join(calc)
    if layer == "live":
        return "\n".join([
            "【临场回答】先写可选的 % 行，再写一到三句讲稿，每句下面可以跟动作行：",
            "  > 讲稿，@n 写在要触发动作的那个字前面（@0 指句首），可含槽位",
            "  @n <动词> <对象…> [键=值…] [:= 文本或 LaTeX]；动词只许：" + j(QA_VERBS),
            "  jot 的角色：" + j(p.ROLES - {"quote"}) + "（quote 由系统写，你不要写）；材料标注样式：" + j(p.STYLES),
            "  行内强调（只在 jot 正文里，$…$ 里面不认）：**关键** 着重、==条件== 底色、__结论__ 下划线",
            "  槽位：{=F.x} 取内核算出的值（讲稿里念成中文读法；角默认是角度制，读作「一百二十度」、写 120°，"
            "{=F.x:rad} 才取弧度），{?F.c1} 念出一条已证的断言",
            "  引用：F.P、F.PC、F.face(P,A,C)、F.ang(B,E,D)、F.rt(B,E,P)（直角在中间那个点）、F.body、"
            "F.net(EBC,ECD)（立体图上这几个面绕公共棱转平）、F.net(PA)（圆柱、圆锥的侧面沿母线 PA 剪开摊平）、展开图 N.BD'；"
            "材料 D1.q1.L2 ~\"引文\"（引文与该行原文一字不差）",
            "【当场演算】% 行，语句与 calc 块相同，块名固定 Z：% let t = F.be（导入事实的精确值）；"
            "% ask u = sqrt(t)；% 行里只能写 0、1 和题目原文里的数；讲稿和板书用 {=Z.u}",
            *calc,
        ])
    model = [
        "【模型层】fig <名> <种类>，种类：" + j(p.FIG_KINDS) + "；每种图可用的语句（按顺序）：",
        *[f"  {kind}：{' / '.join(heads)}（必需：{p.REQUIRED[kind]}）" for kind, heads in p.KIND_HEADS.items()],
        "  模板图（精确档）：" + j(p.TEMPLATE_KINDS) + "；calc / line1d / diagram 两档都能用",
        "  solid3d 模板：" + j(p.TEMPLATES) + "；底面：" + j(p.BASES) + "；模板参数键：" + j(p.SOLID_KEYS),
        "  圆柱 / 圆锥 / 圆台：solid cylinder base=circle(O; r=1) top=O1 height=h；solid cone base=circle(O; r=1) apex=P "
        "slant=3（或 height=）；solid frustum base=circle(O; r=2) top=circle(O1; r=1) height=h；圆周上的点 rim=A(0),B(180)"
        "（下底面）、rim2=A1(0)（上底面），括号里是角度（度，从上往下看逆时针，不受规则 2 限制）；度量 lateral(body) 侧面积、"
        "area(body) 表面积、volume(body)、slant(body) 母线长、arc(A, B) 劣弧长；轴、母线、半径不写 seg 也能 show",
        "  solid3d 构造子（let）：" + j(p.CONSTRUCTORS) + "；度量（ask）：" + j(p.MEASURES)
        + "；关系（prove）：" + j(p.PREDICATES) + "；对象：" + j(p.OBJECTS),
        "  plot2d 度量：" + j(p.PLOT_MEASURES) + "；关系：" + j(p.PLOT_PREDICATES) + "；函数体可用：" + j(p.FUNC_FNS),
        "  chem 度量：" + j(p.CHEM_MEASURES) + "；关系：" + j(p.CHEM_PREDICATES),
        "  pedigree 度量：" + j(p.PED_MEASURES) + "；关系：" + j(p.PED_PREDICATES) + "；遗传方式：" + " ".join(p.MODES)
        + "；性别：" + " ".join(p.SEXES) + "；表型：" + " ".join(p.PHENOS) + "；个体编号如 I1 II2 III1",
        "  mol3d 度量：" + j(p.MOL_MEASURES) + "；关系：" + j(p.MOL_PREDICATES) + "；构型：" + " ".join(p.SHAPES),
        *calc,
        "  line1d（数轴）：from W.s（取 calc 的区间 / 解集事实）；span [-2, 5]（无穷端写 inf / -inf，用圆括号）；"
        "pt A = W.r:1（有限解集按从小到大的第 1 个）、pt B = W.a10、pt C = -3/2",
        "  diagram（示意图，只示意不精确）：pt A (0, 1.5)；条目 " + " ".join(p.DIAGRAM_ITEMS)
        + "，例：box car (0,0) (4,2) \"小车\"、arrow f (4,1) (7,1) \"$F$\"、line ground (-1,0) (9,0)、"
        "arc a A 1 0 90、angle th B A C right、label \"光滑水平面\" at (4,-0.6)；整图一个坐标系，y 向上；"
        "diagram 里不能 prove",
        "  plane2d 展开图（表面上的最短路程、把侧面展开）：第一行 net F EBC ECD h=W.hc：立体图 F 的面按展开顺序写，"
        "相邻两个面共一条棱；第一个面的点名不变，后面的面转下来带来的点加撇（D'，再转出一次是 D''）；立体图的 param "
        "要给值（h=sqrt(2) 或 calc 的事实 h=W.hc）；坐标由内核从棱长算出，有 net 的图不写 pt。之后照常 seg BD'、"
        "angle t B E D'、ask bd = len(B, D')、ask a = ang(B, E, D')；面是多边形实体 N.EBC、N.ECD'；"
        "圆柱、圆锥、圆台的侧面写 net F side PA（side 后面写剪开的母线：圆锥 PA、圆柱和圆台 AA1；laps=2 绕两圈）：圆锥是扇形 "
        "N.PAA'，圆柱是矩形、圆台是扇环 N.AA'A1'A1，剪开处的点出现两次（A、A'），侧面上的其他点按位置放好",
        "  点名：一个大写字母加可选数字（A、A1），展开图里转下来的点带撇（D'、A1'）；两个点名连写是线段（PC、A1M、BD'）；"
        "坐标字面量只许写在 diagram 块里，模板图里没有坐标字面量。",
    ]
    present = [
        "【脚本头】lesson <id> <标题>；use D1；tier general（只在通用档写，精确档不写）；aim <核心问题>",
        "【呈现层】stanza <id> <标题> 或 qa <id> <触发短语1> | <触发短语2> …，下面是讲稿和动作：",
        "  brief <一句话>（写在 stanza 下面，概括这一段）",
        "  > 讲稿，@n 写在要触发动作的那个字前面（@0 指句首），可含槽位",
        "  @n <动词> <对象…> [键=值…] [:= 文本或 LaTeX]",
        "  动词：" + j(p.VERBS) + "；qa 分支里只许：" + j(QA_VERBS),
        "  jot 的角色：" + j(p.ROLES) + "（quote 只给临场回答用）；材料标注样式：" + j(p.STYLES),
        "  块标签：@1 jot derive #k1 := …、@1 eq #c1 := …（#标签唯一，先定义后引用）；eq 可写 chain=L2 分开推导链；"
        "以 = 开头的 eq 接着上一条写",
        "  行内强调（只在 jot 正文里，$…$ 里面不认）：**关键** 着重、==条件== 底色、__结论__ 下划线、[[3]] 圈出",
        "  术语签：@1 jot term := 公差 | 相邻两项的差",
        "  表格：@1 tab #t := n | 1 | 2 | 3 / a_n | {=W.a1} | {=W.a2} | {=W.a3}（行用两边带空格的 / 分开，格用 | 分开）；"
        "两栏对照：@1 tab pair := 甲 | 乙 / …",
        "  标注已写的块：@2 mark #k1 ~\"公差\" " + "|".join(p.MARK_STYLES) + "，可加 := 一小句批注；"
        "题图裁切：@1 pic D1.q1.fig1",
        "  槽位：{=F.x} 取内核算出的值（讲稿里念成中文读法；角默认是角度制，读作「一百二十度」、写 120°，"
        "{=F.x:rad} 才取弧度），{?F.c1} 念出一条已证的断言",
        "  引用：F.P、F.PC、F.face(P,A,C)、F.ang(B,E,D)、F.rt(B,E,P)（直角在中间那个点）、F.body、"
        "F.net(EBC,ECD)（立体图上这几个面绕公共棱转下来摊平，面的顺序和 net 行一样）、F.net(PA)（圆柱、圆锥、圆台的侧面"
        "沿母线 PA 剪开、卷开摊平）；展开图 N.EBC、N.BD'、N.D'、N.PAA'；"
        "材料 D1.q1.L2 ~\"引文\"（引文与该行原文一字不差）",
        "  保留的问答分支：qa _fallback（兜底，不带触发短语）、qa _filler（垫话，不带触发短语）",
    ]
    return "\n".join({"model": model, "present": present}.get(layer, model + present))


RULES = """1. 引用的图、点、线、面、事实、断言、材料锚点必须存在且类型相符；不能新增脚本里没有的实体或事实。
2. 讲稿、jot、eq 里的阿拉伯数字，要么写成槽位，要么原样出现在题目原文里；汉字数词也一样（「三分之二」这种算出来的值必须用槽位）。
3. mark 的关系标记（直角、平行、相等）要内核确认成立；{?F.c} 只能用状态为「已证」的断言。
4. 材料引文 ~"…" 必须和锚点那一行的原文一字不差（去空格、统一全半角后）。
5. $…$ 和 eq 的公式里不能有中文。
6. 每个 ask 至少被引用一次；check 写的是你自己算的答案，内核会核对。"""

# v0.5 general tier (docs/V05-ARCH.md §2.5): rule 2 is replaced by 2G; the other rules stay.
RULES_GENERAL = """1. 引用的图、事实、断言、材料锚点、#标签必须存在且类型相符；#标签先定义后引用。
2G. 可以在 eq、jot、tab 里直接写式子和数，但每条式子都会被符号计算核验：核对不成立的（带 [核验] 的诊断）必须改对，不许留；核对不了的会标「未核验」。能写成 calc 槽位的量尽量用槽位 {=W.x}，槽位天然是「已核验」。
   讲稿里说出的每个数，必须是题目原文里的数、槽位，或者本句提示点写出的块、上一句写出的块里已经核验过的式子里的数；不要说板上和题目里都没有的数。
   结论那一行要和 calc 的答案对上（用槽位最稳）；坐标字面量只许写在 diagram 块里。
   式子写成标准 LaTeX；已知量写进 calc。
3. 关系结论（垂直、平行、相等……）要么用 {?F.c} 槽位，要么写成能核验的式子；只用文字推理也可以，讲稿里把理由讲清楚。
4. 材料引文 ~"…" 必须和锚点那一行的原文一字不差（去空格、统一全半角后）。
5. $…$ 和 eq 的公式里不能有中文（单位、文字放在公式外面）。
6. 每个 ask 至少被引用一次。"""

# live@v2's two modes (``{{mode}}``, v0.6): what the tier of the lesson lets a live answer write.
LIVE_MODE = {
    "exact": """## 这节课的档位：精确档（数从哪里来）
- 讲稿和板书里的每一个算出来的数都必须写成下面「内核事实」里的槽位，比如 `{=F.be}`、`{=F.phi:deg}`，或者用 `%` 行当场算出的 `{=Z.u}`；关系结论写 `{?F.c1}`（只能用「已证」的）。
- 不许自己写任何数：阿拉伯数字、汉字数词（「三分之二」「七」「叁」「廿」）、罗马数字、英文数词都不行，题目原文里的数也要用槽位或者不说。写了，整段回答会被丢掉。
- 说「垂直」「平行」「直角」「相等」「全等」这类关系时，句子里必须有对应的「已证」槽位 `{?F.c1}`；「等于」后面必须紧跟槽位。不许说选哪个选项。
- 只能指着下面「实体」里列出的对象，不能新增点、线、面或事实。""",
    "general": """## 这节课的档位：通用档（式子要能核验）
- 板上可以直接写式子：`@1 jot derive := $a_{10}=3\\times10-1=29$`。每条式子都会被符号计算当场核验：核验不成立的，整段回答会被换掉；核对不了的标「未核验」。一个 `$…$` 只写一步，写标准 LaTeX。
- 能用槽位就用槽位（`{=W.a10}` 天然已核验）；课里没有的新数优先用 `%` 行让内核算。
- 讲稿说出来的数必须在题目原文里、是槽位，或者就写在这一句、上一句板上的式子里；不要说板上和题目里都没有的数。
- 文字推理得出的结论照常讲清理由，语气肯定，不说「不一定」「我们验证一下」「不能保证」。不许说选哪个选项。
- 只能指着「实体」里列出的对象，不能新增实体或事实；课里各段的 #标签在回答里引用不到。""",
}

# script@v2's two modes (``{{mode}}``): what changes between the exact and the general tier.
SCRIPT_MODE = {
    "exact": """## 这节课的档位：精确档
- 不要写 tier 行。每一个算出来的数都写槽位：{=F.be}、{=F.phi:deg}；每一条关系结论都写 {?F.c1}。不要自己写数，不管是阿拉伯数字还是汉字数词。只用下面「内核事实」里列出的槽位和「实体」里列出的对象。
- 讲稿里提到图上的东西时，用 @n 配一个 show / pulse / mark / meas 动作；先 show 再 pulse。
- 表格、术语签、行内强调、#标签都可以用，但表格里的数也必须是槽位。""",
    "general": """## 这节课的档位：通用档
- 脚本头已经有 tier general，不要改。这道题不在模板里：板上可以直接写式子和数（eq、jot 里的 $…$、tab 的格子），式子会在后台用符号计算核对，写错的会退回给你改；核对不了的照常显示，不影响讲课。
- 能用槽位就用槽位：calc 算出的量写 {=W.a10}（天然已核验）；板上只写关键的几步（一步一个 eq），简单的算术并进同一条 eq（`S=\\frac{1}{2}\\times6\\times4=12`），不要每一小步各写一条。讲稿里说出的中间结果（「六乘四是二十四」）也必须写在这一句或上一句的式子里，不写就不要说出这个数。
- 表格的表头写成 n | 1 | 2 | 3 / a_n | … 这样能对上 calc 里 func a(n) 的形式，内核会逐格核对。
- 讲稿说出来的数必须在题目原文、槽位，或者这一句、上一句写上板的式子里出现过。先写后说：说出一个算出来的数的那一句，就挂上写它的 eq（动作的 @n 放在说出这个数之前），不要等到下一句才写。
- 板书文字里的数也要核对得了：jot 的结论写槽位（「所求的值为 {=W.v}」），已知条件写成式子（「已知 $x+y=5$」）；只在文字里写一个数（「值为 $7$」「边长等于 **4**」）核对不了，会标「未核验」。
- 文字推理得出的结论（「所以数列递增」）照常讲清理由，语气肯定；不说「不一定」「我们再验证一下」「不能保证」这类留余地的话。""",
}

# fig@v4 / scheme@v6 ``{{card_rules}}`` when the prep harness's step A produced a card (docs/PREP-HARNESS.md §3, §11);
# without a card the slot is empty and the rendered prompt is fig@v3 / scheme@v5 byte for byte.
CARD_INTRO = ("user 消息里的 `<problem_card>` 是读题助手先整理好的题目卡片（JSON）：givens 是已知条件的原文摘录，parts 是每一问"
              "（每个选项）问什么（kind 是答案的形式，methods 是这一问要用的方法），quantities 是讲题时要单独说到的量和它的含义，"
              "figure 是该画的图。卡片只是读题的提示：没有经过核验，里面没有答案，也不能当事实引用；和题目原文不一致的地方一律以原文为准。")
CARD_RULES = {
    "fig": "\n\n## 题目卡片\n" + CARD_INTRO + """
- 图：先按卡片的 figure 选写法（solid3d、plane2d、plot2d、chem、pedigree、mol3d 是模板图，calc、line1d 是算式，general 表示没有合适的模板）；题目有图时下面「一定要画图」的规则照旧。
- 量：quantities 里的每个量都写一个自己的 `ask`，名字用这个量的名字改成小写、去掉下划线和撇（`AO` → `ask ao = len(A, O)`，`h_c` → `ask hc = …`，`S_10` → `ask s10 = …`）。两个量的值碰巧相等也各写一个（AO 和高 hc 都等于 √2 时写 `ask ao` 和 `ask hc` 两条）：讲稿说到哪个量就引用哪个量的事实，不能借用值相同的别的事实。名字只差大小写的两个量（母线 `l` 和路程 `L`、半径 `r` 和 `R`）改成小写会重名，大写的那个保留大写（`ask L = …`）。
- 每一问：parts 里的每一问（每个选项）在模型层里都要有对应的 `ask` 或 `prove`。methods 里有「展开图」的那一问按下面的规则再写展开图块；有「二面角」「线面角」「异面直线所成角」「点到平面距离」「体积」的，用 solid3d 的度量（dihedral、line_plane、line_line、dist、volume）直接问出来，不要自己写坐标去算。""",
    "scheme": """
- 题目卡片：""" + CARD_INTRO + """
- read 段的 brief 可以照卡片的 parts 点出每一问（每个选项）各问什么，几个字一项。
- 卡片 quantities 里的量在内核事实里有自己的槽位时，讲到它的那一段 facts 写它自己的槽位，不借用值相同的别的量（AO 和高 hc 都等于 √2 时，讲 AO 的段写 AO 的槽位，不写 hc 的）。
- 卡片 methods 写了「展开图」「二面角」这类方法的那一问，它的 solve 段 brief 写出这个方法怎么用（展开哪几个面、哪个角是二面角的平面角）。""",
}


def card_rules(name: str, card_text: str | None) -> str:
    """The ``{{card_rules}}`` of ``fig@v4`` / ``scheme@v6``: empty without a card."""
    return CARD_RULES[name] if card_text else ""


def card_block(card_text: str | None) -> str:
    """The ``<problem_card>`` part of the user message (after the problem block), or nothing."""
    return f"\n\n<problem_card>\n{card_text}\n</problem_card>" if card_text else ""


# Prep harness phase 5 (docs/PREP-HARNESS.md §9, §11 item 24): after ``!unsupported`` or a template that kept failing,
# one more fig request (same fig system prompt, a calc example) asks for a general model layer, so the answer is read
# twice before any stanza is written. The last line of its user message (instead of 「请写出这道题的 lesson、use 和 fig
# 块。」). Changing it changes that request (its answer-cache key), not a prompt file.
GENERAL_LAYER = ("模板图表达不了这道题（或者没能写对），这节课改走通用档。这一次不要写模板图（solid3d、plot2d、chem、pedigree、mol3d、"
                 "plane2d），用上面的第二种写法：只写 lesson、use 和一个 `fig W calc` 块（var、func、let、ask、prove、check），"
                 "讲题时要算出来、写上板的每个量各写一个 ask，你自己算出的最后答案写 check；可以再加 line1d 数轴，题目有图时加一个 "
                 "diagram 示意图。calc 也表达不了（例如只靠文字推理的证明）就只输出一行 `!unsupported <原因>`。")


# Built-in general-tier sketch shown until fixtures/scripts/p08.bs exists (an arithmetic sequence: calc + tab).
GENERAL_SKETCH = r"""lesson gen 等差数列求和
use D1
tier general
aim 已知首项和公差，求第十项和前十项的和

fig W calc
  var n int > 0
  func a(n) = 2 + 3*(n - 1)
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  check s10 == 155

stanza b1 审题
brief 读出首项和公差，明确要求的两个量
> 题目给了@1首项是二、公差是三。
@1 jot derive #k1 := 已知 $a_1=2$，**公差** $d=3$
> 要求的是@1第十项和前十项的和。
@1 jot headline := 求 $a_{10}$ 和 $S_{10}$

stanza b2 通项公式
brief 由首项和公差写出通项
> 等差数列的通项是@1首项加上 n 减一个公差。
@1 eq #c1 := a_n=a_1+(n-1)d
> 代进去，@1就是三 n 减一。
@1 eq := =3n-1
> 所以第十项是@1{=W.a10}。
@1 eq := a_{10}=3\times10-1={=W.a10}

stanza b3 列表检验
brief 列出前几项，看通项对不对
> 我们把前三项列出来@1对一下。
@1 tab #t := n | 1 | 2 | 3 / a_n | 2 | 5 | 8

stanza b4 求和
brief 用求和公式算前十项的和
> 前十项的和等于@1首项加末项，乘项数再除以二，@2结果是{=W.s10}。
@1 eq := S_{10}=\frac{10(a_1+a_{10})}{2}
@2 eq := S_{10}={=W.s10}

stanza b5 小结
brief 回顾通项与求和公式
> 所以前十项的和是@1{=W.s10}。
@1 jot conclusion := $S_{10}={=W.s10}$

qa q1 公差是什么 | 什么叫公差
> @1公差就是相邻两项的差。
@1 jot term := 公差 | 相邻两项的差

qa _fallback
> 这个问题我先记下来，我们接着往下讲。

qa _filler
> 嗯，我看一下。"""
