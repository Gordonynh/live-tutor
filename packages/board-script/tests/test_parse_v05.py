"""v0.5 grammar (docs/V05-ARCH.md §2.3; handoff docs/handoff/V05-A.md): the script header ``tier`` /
``aim``, ``brief``, the model layer of ``calc`` / ``line1d`` / ``diagram``, the verbs ``tab`` / ``pic``,
``mark #tag``, ``jot term`` / ``quote``, ``#tag``, ``chain=`` and inline emphasis. Parse only: compiling
these is WP5-D's work."""

from __future__ import annotations

import pytest

from boardscript import FIG_KINDS, ScriptError, parse
from boardscript.nodes import Marked, Ref, Slot
from boardscript.parser import (CALC_TOP, KIND_HEADS, MARK_STYLES, REQUIRED, ROLES, TAB_STYLES, TEMPLATE_KINDS, TIERS,
                                VERBS)

CALC = """lesson p08 等差数列
tier general
aim 第十项和前十项和怎么求？
fig W calc
  var n int > 0
  var x real
  func a(n) = 2 + 3*(n - 1)          # 复用 plot2d 的 func 行
  let a1 = 2
  let d = 3
  ask a10 = value(a, 10)
  ask s10 = sum(a(k), k, 1, 10)
  ask r   = solve(eq(x^2 - 4*x + 3, 0), x)
  ask s   = solve(lt(x^2 - 3*x - 4, 0), x)
  ask p   = choose(5, 2) / 2^5
  prove q = holds(gt(s10, 100))
  check a10 == 29
"""


def errors(src: str) -> list[tuple[int, str]]:
    with pytest.raises(ScriptError) as e:
        parse(src)
    return [(d.line, d.msg) for d in e.value.diags]


def one_error(src: str, line: int, *words: str) -> None:
    errs = errors(src)
    assert len(errs) == 1 and errs[0][0] == line, errs
    assert all(w in errs[0][1] for w in words), errs[0][1]


def actions(body: str, header: str = "lesson x t\n"):
    """Action lines under one say line of stanza b1."""
    return parse(f"{header}stanza b1 t\n> 好@1。\n{body}").stanzas[0].says[0].actions


# ------------------------------------------------------------------ whitelists


def test_new_kinds_heads_and_words():
    assert {"calc", "line1d", "diagram"} <= FIG_KINDS and TEMPLATE_KINDS == FIG_KINDS - {"calc", "line1d", "diagram"}
    assert KIND_HEADS["calc"] == ("var", "func", "let", "ask", "prove", "check")
    assert KIND_HEADS["line1d"] == ("from", "span", "pt")
    assert KIND_HEADS["diagram"] == ("pt", "box", "oval", "line", "arrow", "poly", "arc", "angle", "label")
    assert (REQUIRED["calc"], REQUIRED["line1d"]) == ("ask", "from 或 span")
    assert {"tab", "pic"} <= VERBS and {"term", "quote"} <= ROLES
    assert MARK_STYLES == ("stress", "shade", "rule", "ring") and TAB_STYLES == ("table", "pair")
    assert TIERS == ("exact", "general") and "sum" in CALC_TOP


# ------------------------------------------------------------------ header and brief


def test_tier_aim_and_brief():
    s = parse(CALC + "stanza b1 审题\nbrief 读懂已知和所求\n> 好。\nstanza b2 求解\n> 好。\n")
    assert (s.tier, s.tier_line, s.aim, s.aim_line) == ("general", 2, "第十项和前十项和怎么求？", 3)
    assert (s.stanzas[0].brief, s.stanzas[0].brief_line, s.stanzas[1].brief) == ("读懂已知和所求", 18, None)
    plain = parse("lesson x t\nstanza b1 t\n> 好。\n")
    assert (plain.tier, plain.tier_line, plain.aim) == ("exact", None, None)
    assert parse("tier exact\nstanza b1 t\n> 好。\n").tier == "exact"


def test_header_errors():
    one_error("tier loose\n", 1, "exact 或 general")
    one_error("tier general\ntier general\n", 2, "只能写一次")
    one_error("aim\n", 1, "核心问题")
    one_error("stanza b1 t\n> 好。\naim 晚了\n", 3, "第一个 stanza 之前")
    one_error("stanza b1 t\n> 好。\ntier general\n", 3, "第一个 stanza 之前")
    one_error("brief 不在段里\n", 1, "stanza 下面")
    one_error("stanza b1 t\nbrief a\nbrief b\n> 好。\n", 3, "只能写一次")
    one_error("qa q1 为什么\nbrief 问答里不写\n> 好。\n", 2, "stanza 下面")
    one_error("stanza b1 t\nbrief\n> 好。\n", 2, "一句话")


# ------------------------------------------------------------------ calc


def test_calc_model_layer():
    scene = parse(CALC).scenes[0]
    raw = scene.model_dump(mode="json")
    assert raw["kind"] == "calc" and raw["name"] == "W"
    assert raw["vars"] == [{"name": "n", "domain": "int", "cond": "> 0", "line": 5},
                           {"name": "x", "domain": "real", "cond": None, "line": 6}]
    assert raw["funcs"] == [{"name": "a", "var": "n", "expr": "2+3*(n-1)", "line": 7}]
    assert raw["lets"] == [{"name": "a1", "expr": "2", "line": 8}, {"name": "d", "expr": "3", "line": 9}]
    asks = {a["name"]: (a["expr"]["fn"], a["expr"]["args"]) for a in raw["asks"]}
    assert asks == {"a10": ("value", ["a", "10"]), "s10": ("sum", ["a(k)", "k", "1", "10"]),
                    "r": ("solve", ["eq(x**2-4*x+3,0)", "x"]), "s": ("solve", ["lt(x**2-3*x-4,0)", "x"]),
                    "p": ("value", ["choose(5,2)/2**5"])}  # a bare expression is value(<expression>)
    assert raw["proves"] == [{"name": "q", "expr": {"fn": "holds", "args": ["gt(s10,100)"], "kw": {}}, "line": 15}]
    assert raw["checks"] == [{"name": "a10", "expr": "29", "line": 16}]


def test_calc_functions_and_names():
    scene = parse("fig W calc\n  var t pos\n  func S(t) = asin(t) + floor(t) + fact(3)\n  func g(t) = S(t) + 1\n"
                  "  ask u = value(g(1) * gcd(4, 6))\n  ask v = limit(g(t), t, 0)\n").scenes[0]
    assert [f.expr for f in scene.funcs] == ["asin(t)+floor(t)+fact(3)", "S(t)+1"]
    assert scene.asks[0].expr.args == ["g(1)*gcd(4,6)"] and scene.asks[1].expr.fn == "limit"


@pytest.mark.parametrize("line, words", [
    ("var n natural", ("real / int / pos / nonneg",)),
    ("var N int", ("小写字母",)),
    ("var e real", ("e 除外",)),
    ("let d = sum(k, k, 1, 3)", ("sum(…)", "最外层")),
    ("ask a = value(sum(k, k, 1, 3), 1)", ("sum(…)", "最外层")),
    ("ask a = mystery(3)", ("mystery",)),
    ("ask a = solve(eq(x, 0); x=1)", ("命名参数",)),
    ("prove q = gt(1, 0)", ("holds",)),
    ("prove q = holds(1)", ("恰好写一个关系",)),
    ("func f(x) = f(x) + 1", ("f(…)",)),
    ("func ab(x) = x", ("一个字母",)),
    ("let sin = 2", ("保留名",)),
    ("let d = lt(1, 2)", ("lt(…)",)),
])
def test_calc_errors(line, words):
    one_error(f"fig W calc\n  ask z = value(1)\n  {line}\n", 3, *words)


def test_calc_names_are_one_namespace():
    one_error("fig W calc\n  var n int\n  let n = 2\n  ask z = value(n)\n", 3, "已经用过")


def test_required_statement_of_the_new_kinds():
    one_error("fig W calc\n  let a = 1\n", 1, "缺少 ask")
    one_error("fig N line1d\n  pt A = 1\n", 1, "缺少 from 或 span")
    one_error("fig S diagram\n  pt A (0,0)\n", 1, "缺少 box 或 oval")
    one_error("fig W calc\n  ask z = mystery(1)\n", 2, "mystery")  # the bad ask is reported, not also "缺少 ask"


# ------------------------------------------------------------------ line1d


def test_line1d_model_layer():
    scene = parse("fig N line1d\n  from W.s\n  span (-inf, 5]\n  pt A = W.r:1\n  pt B = W.a10\n  pt C = -3/2\n"
                  "  pt D = sqrt(2)\n").scenes[0]
    raw = scene.model_dump(mode="json")
    assert raw["sets"] == [{"name": "s", "src": "W.s", "lo": None, "hi": None, "closed": None, "line": 2},
                           {"name": "span", "src": None, "lo": "-inf", "hi": "5", "closed": [False, True], "line": 3}]
    assert [(p["name"], p["src"], p["index"], p["expr"]) for p in raw["pts"]] == [
        ("A", "W.r", 1, None), ("B", "W.a10", None, None), ("C", None, None, "-3/2"), ("D", None, None, "sqrt(2)")]
    assert raw["given"] == {}  # filled by the compiler from the earlier figures


@pytest.mark.parametrize("line, words", [
    ("from W.s:1", ("from <图>.<事实>",)),
    ("from s", ("from <图>.<事实>",)),
    ("span [-inf, 2]", ("圆括号",)),
    ("span (inf, 2)", ("左端不能是 inf",)),
    ("span [a, 2]", ("只能写数", "a")),
    ("span [inf+1, 2]", ("单独写成",)),
    ("pt a = 1", ("pt <点名>",)),
    ("pt A = x", ("只能写数",)),
    ("pt A = inf", ("无穷远",)),
])
def test_line1d_errors(line, words):
    one_error(f"fig N line1d\n  from W.t\n  {line}\n", 3, *words)


def test_line1d_duplicates():
    one_error("fig N line1d\n  span [0, 1]\n  span [0, 2]\n", 3, "只能有一行 span")
    one_error("fig N line1d\n  from W.s\n  from V.s\n", 3, "两次")
    one_error("fig N line1d\n  span [0, 1]\n  pt A = 1\n  pt A = 2\n", 4, "两次")


# ------------------------------------------------------------------ diagram


DIAGRAM = """fig S diagram
  pt B (0,0)
  pt A (2, 0)
  pt C (0,2.5)
  box car (0,0) (4,2) "小车"
  arrow f (4,1) (7,1) "$F$"
  line ground (-1,0) (9,0)
  oval w1 (0.5,-0.4) (1.3,0.4)
  poly roof A B C
  arc a O1 1 0 90
  angle th B A C            # 三个已命名点；可加 right
  angle rt A B C right "直角"
  label "光滑水平面" at (4,-0.6)
  label tip "支点" at A
  label "第二个" at B
"""


def test_diagram_model_layer():
    scene = parse(DIAGRAM.replace("arc a O1", "arc a B")).scenes[0]
    raw = scene.model_dump(mode="json")
    assert raw["pts"] == [{"name": "B", "at": [0.0, 0.0], "line": 2}, {"name": "A", "at": [2.0, 0.0], "line": 3},
                          {"name": "C", "at": [0.0, 2.5], "line": 4}]
    items = {i["name"]: i for i in raw["items"]}
    assert list(items) == ["car", "f", "ground", "w1", "roof", "a", "th", "rt", "label1", "tip", "label2"]
    assert items["car"] == {"name": "car", "kind": "box", "pts": [[0.0, 0.0], [4.0, 2.0]], "r": None, "deg": None,
                            "right": False, "label": "小车", "line": 5}
    assert items["f"]["label"] == "$F$" and items["ground"]["label"] is None
    assert items["roof"]["pts"] == ["A", "B", "C"]
    assert (items["a"]["pts"], items["a"]["r"], items["a"]["deg"]) == (["B"], 1.0, [0.0, 90.0])
    assert (items["th"]["pts"], items["th"]["right"], items["rt"]["right"], items["rt"]["label"]) == (
        ["B", "A", "C"], False, True, "直角")
    assert (items["label1"]["kind"], items["label1"]["pts"], items["label1"]["label"]) == ("label", [[4.0, -0.6]], "光滑水平面")
    assert items["tip"]["pts"] == ["A"] and items["label2"]["label"] == "第二个"


@pytest.mark.parametrize("line, words", [
    ("box b1 (0,0) Z", ("点 Z 没有用 pt 声明",)),
    ("box b1 (0,0)", ("两个对角",)),
    ("line l1 (0,0) (1,1) (2,2)", ("起点和终点",)),
    ("poly p1 (0,0) (1,1)", ("至少要三个顶点",)),
    ("arc a1 (0,0) -1 0 90", ("半径要大于 0",)),
    ("arc a1 (0,0) 1 0", ("arc 要写成",)),
    ("angle t1 (0,0) A A", ("三个声明过的点名",)),
    ("label \"x\" (1,1)", ("label 要写成",)),
    ("box Car (0,0) (1,1)", ("小写字母开头",)),
    ("box all (0,0) (1,1)", ("all 除外",)),
    ("box car (0,0) (1,1)", ("用了两次",)),
    ("pt A (1,1)", ("两次",)),
    ("pt D 1 1", ("pt <点名> (x, y)",)),
    ("box b2 (0,0) (1,1) \"\"", ("标签文字是空的",)),
    ("box b3 (0,0) (1；1)", ("看不懂",)),
])
def test_diagram_errors(line, words):
    one_error(f"fig S diagram\n  pt A (0,0)\n  box car (0,0) (1,1)\n  {line}\n", 4, *words)


def test_coordinates_need_a_diagram():
    one_error("fig N line1d\n  span [0, 1]\n  box car (0,0) (1,1)\n", 3, "line1d 的图里不能写「box」")
    one_error("lesson x t\nbox car (0,0) (1,1)\n", 2, "只能写在 fig 块里")


# ------------------------------------------------------------------ presentation layer: jot, eq, tags, chains


def test_jot_tag_roles_term_and_quote():
    acts = actions("@1 jot derive #k1 := 已知 $a_1=2$\n@1 jot term := 公差 | 相邻两项的差 $|d|$\n"
                   "@1 jot term #t1 := **公差** ｜ 差\n@1 jot quote := 为什么是 n-1？\n@1 jot headline := 标题\n")
    assert [(a.role, a.tag) for a in acts] == [("derive", "k1"), ("term", None), ("term", "t1"), ("quote", None),
                                               ("headline", None)]
    assert acts[0].text == ["已知 $a_1=2$"] and acts[0].gloss is None
    assert (acts[1].text, acts[1].gloss) == (["公差"], ["相邻两项的差 $|d|$"])  # | inside $…$ does not split
    assert acts[2].pieces == [Marked("stress", ("公差",))] and acts[2].gloss == ["差"]
    assert acts[4].pieces == [Marked(None, ("标题",))]


def test_eq_tag_and_chain():
    acts = actions("@1 eq #c1 chain=L2 := a_n=a_1+(n-1)d\n@1 eq := =3n-1\n@1 eq chain=L3 := x=1\n")
    assert [(a.tag, a.chain, a.text) for a in acts] == [("c1", "L2", ["a_n=a_1+(n-1)d"]), (None, None, ["=3n-1"]),
                                                        (None, "L3", ["x=1"])]


@pytest.mark.parametrize("line, words", [
    ("@1 jot derive chain=L1 := x", ("只有 eq 能写 chain=",)),
    ("@1 jot derive #a #b := x", ("重复",)),
    ("@1 jot derive extra := x", ("看不懂「extra」",)),
    ("@1 jot #k1 := x", ("角色「#k1」",)),
    ("@1 jot caption := x", ("角色「caption」",)),
    ("@1 eq derive := x", ("看不懂「derive」",)),
    ("@1 eq #c1 #c2 := x", ("重复",)),
    ("@1 eq #1c := x", ("看不懂「#1c」",)),
    ("@1 jot term := 只有术语", ("恰好一个 |",)),
    ("@1 jot term := a | b | c", ("恰好一个 |",)),
    ("@1 jot term :=  | 释义", ("恰好一个 |",)),
])
def test_jot_eq_head_errors(line, words):
    one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n{line}\n", 4, *words)


# ------------------------------------------------------------------ inline emphasis


def test_inline_emphasis():
    act = actions("@1 jot derive := 已知 $a_1=2$，**公差** $d=3$，==条件==、__结论__ 和 [[3]]\n")[0]
    assert act.pieces == [Marked(None, ("已知 $a_1=2$，",)), Marked("stress", ("公差",)), Marked(None, (" $d=3$，",)),
                          Marked("shade", ("条件",)), Marked(None, ("、",)), Marked("rule", ("结论",)),
                          Marked(None, (" 和 ",)), Marked("ring", ("3",))]
    assert act.text == ["已知 $a_1=2$，公差 $d=3$，条件、结论 和 3"]  # markers removed, one string as before


def test_emphasis_around_math_and_slots():
    act = actions("@1 jot derive := 所以 **$a_{10}={=W.a10}$** 成立，$x==1$ 与 $a__1$ 不动\n")[0]
    w = Slot("=", "W", "a10")
    assert act.pieces == [Marked(None, ("所以 ",)), Marked("stress", ("$a_{10}=", w, "$")),
                          Marked(None, (" 成立，$x==1$ 与 $a__1$ 不动",))]
    assert act.text == ["所以 $a_{10}=", w, "$ 成立，$x==1$ 与 $a__1$ 不动"]


def test_jot_without_markers_is_unchanged():
    act = actions("@1 jot conclusion := 二面角为 {=F.phi:deg}，即 $\\angle BED$\n")[0]
    assert act.text == ["二面角为 ", Slot("=", "F", "phi", "deg"), "，即 $\\angle BED$"]
    assert act.pieces == [Marked(None, tuple(act.text))]


@pytest.mark.parametrize("text, words", [
    ("**没有收尾", ("没有配对", "**")),
    ("[[没有收尾", ("没有配对", "]]")),
    ("**外 ==里== 外**", ("不能嵌套",)),
    ("空的 **** 强调", ("中间是空的",)),
    ("多出 ]] 一个", ("前面没有",)),
])
def test_emphasis_errors(text, words):
    one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n@1 jot derive := {text}\n", 4, *words)


# ------------------------------------------------------------------ tab


def test_tab_rows_cells_and_styles():
    acts = actions("@1 tab #t := n | 1 | 2 | 3 / a_n | {=W.a1} | {=W.a2} | {=W.a3}\n"
                   "@1 tab pair := 甲 | 乙 / $1/2$ | 20 m/s / $|x|$ |\n@1 tab table := 只有 | 一行\n")
    assert [(a.style, a.tag) for a in acts] == [("table", "t"), ("pair", None), ("table", None)]
    assert acts[0].rows == [[["n"], ["1"], ["2"], ["3"]],
                            [["a_n"], [Slot("=", "W", "a1")], [Slot("=", "W", "a2")], [Slot("=", "W", "a3")]]]
    assert acts[1].rows == [[["甲"], ["乙"]], [["$1/2$"], ["20 m/s"]], [["$|x|$"], []]]  # / without spaces and | in $…$ stay
    assert acts[2].rows == [[["只有"], ["一行"]]]


@pytest.mark.parametrize("line, words", [
    ("@1 tab := a | b / c", ("单元数要相同", "2、1")),
    ("@1 tab pair := a | b | c", ("恰好两个单元",)),
    ("@1 tab := a | b /  |  ", ("全是空的",)),
    ("@1 tab grid := a | b", ("看不懂「grid」",)),
    ("@1 tab chain=L1 := a", ("只有 eq",)),
    ("@1 tab", ("tab [pair] [#标签]",)),
])
def test_tab_errors(line, words):
    one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n{line}\n", 4, *words)


# ------------------------------------------------------------------ mark #tag, pic


def test_mark_tag():
    acts = actions('@1 mark #k1 ~"公差" ring\n@1 mark #c1 ~"(n-1)d" shade := 注意是 n 减一\n@1 mark #c1\n'
                   '@1 mark #c1 stress\n@1 mark D1.q1.L2 ~"PA=2" ring\n')
    assert [(a.tag, a.quote, a.style, a.gloss, a.refs) for a in acts[:4]] == [
        ("k1", "公差", "ring", None, []), ("c1", "(n-1)d", "shade", ["注意是 n 减一"], []),
        ("c1", None, "shade", None, []), ("c1", None, "stress", None, [])]
    assert (acts[4].tag, acts[4].refs, acts[4].quote, acts[4].style) == (None, [Ref("D1", ("q1", "L2"))], "PA=2", "ring")


@pytest.mark.parametrize("line, words", [
    ('@1 mark #k1 ~"公差" frame', ("frame", "stress、shade、rule、ring")),
    ('@1 mark #k1 ~"" ring', ("引文是空的",)),
    ('@1 mark #k1 ~"公差" ring :=  ', ("后面是空的",)),
    ('@1 mark #k1 公差 ring', ("mark #标签",)),
])
def test_mark_tag_errors(line, words):
    one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n{line}\n", 4, *words)


def test_pic():
    act = actions("@1 pic D1.q1.fig1\n")[0]
    assert (act.verb, act.refs) == ("pic", [Ref("D1", ("q1", "fig1"))])
    # v0.8 (WP8-0): `pic gen := 图注` is now a generated picture, see test_parse_v08.py
    for line, word in (("@1 pic D1", "题图"), ("@1 pic D1.q1.fig1 D1.q2.fig1", "题图"),
                       ("@1 pic D1.q1.fig1 := 图注", "pic gen")):
        one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n{line}\n", 4, word)


# ------------------------------------------------------------------ a whole general-tier script


def test_whole_general_script():
    src = CALC + """fig N line1d
  from W.s
stanza b1 审题
brief 读懂已知和所求
> 先看已知@1，再看公差@2。
@1 jot derive #k1 := 已知 $a_1=2$，**公差** $d=3$
@2 mark #k1 ~"公差" ring
stanza b2 求通项
brief 由首项和公差写通项
> 通项是@1这样，列表@2看看，解集@3在数轴上。
@1 eq #c1 := a_n=a_1+(n-1)d
@1 eq := =3n-1
@2 tab #t := n | 1 | 2 / a_n | {=W.a1} | 5
@3 show N.axis N.set(s)
qa _fallback
> 我们接着讲。
"""
    s = parse(src)
    assert [sc.kind for sc in s.scenes] == ["calc", "line1d"]
    assert [b.brief for b in s.stanzas] == ["读懂已知和所求", "由首项和公差写通项"]
    show = s.stanzas[1].says[0].actions[3]
    assert show.refs == [Ref("N", ("axis",)), Ref("N", ("set",), ("s",))]
