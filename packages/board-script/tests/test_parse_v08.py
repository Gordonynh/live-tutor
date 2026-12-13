"""v0.8 grammar and compiler hooks (WP8-0; docs/V05-ARCH.md §2.3, §9.4; handoff docs/handoff/V08-0.md): the figure kind
``plane2d`` (parse, the compiler's dispatch to ``boardscript/plane.py``, the kernel's dispatch to ``kernel/plane.py``),
the plot2d slider ``param a in [lo, hi] step s [= v]``, units after a calc value and ``pic gen := 图注``.

The kernels of WP8-C (plane), WP8-E (slider families) and WP8-H (units) do not exist yet: compile tests use a stub
kernel that answers plane2d and slider scenes from the contracts alone, so these tests do not change when the real
modules arrive."""

from __future__ import annotations

import re

import pytest

from contracts import CalcScene, KernelResult, Lesson, PlaneFig, PlaneScene, PlotScene

from boardscript import ScriptError, bake, compile, compile_detailed, parse
from boardscript.parser import (KIND_HEADS, PLANE_CONSTRUCTORS, PLANE_MEASURES, PLANE_PREDICATES, REQUIRED, TEMPLATE_KINDS,
                                UNIT_WORDS, FIG_KINDS, split_unit, unit_form)


def errors(src: str) -> list[tuple[int, str]]:
    with pytest.raises(ScriptError) as e:
        parse(src)
    return [(d.line, d.msg) for d in e.value.diags]


def one_error(src: str, line: int, *words: str) -> None:
    errs = errors(src)
    assert len(errs) == 1, errs
    assert errs[0][0] == line, errs
    for w in words:
        assert w in errs[0][1], errs


def fig(body: str, kind: str = "plane2d", name: str = "P"):
    return parse(f"lesson x t\nfig {name} {kind}\n{body}stanza b1 t\n> 好。\n").figs[0].scene


# ------------------------------------------------------------------ tables


def test_kind_tables():
    assert "plane2d" in FIG_KINDS and "plane2d" in TEMPLATE_KINDS
    assert TEMPLATE_KINDS == FIG_KINDS - {"calc", "line1d", "diagram"}
    assert KIND_HEADS["plane2d"][:3] == ("axes", "pt", "net") and REQUIRED["plane2d"] == "pt 或 net"  # net: 2026-12 展开图
    assert "param" in KIND_HEADS["plot2d"]
    assert {"mid", "foot", "meet", "divide", "touch"} == PLANE_CONSTRUCTORS
    assert {"len", "ang", "area", "slope", "xof", "yof"} <= PLANE_MEASURES
    assert {"perp", "parallel", "collinear", "concyclic", "tangent"} <= PLANE_PREDICATES
    assert "t" not in UNIT_WORDS and {"m", "s", "kg", "N", "mol", "ohm"} <= UNIT_WORDS


# ------------------------------------------------------------------ plane2d


PLANE = """  axes
  pt A (0, 0)
  pt B (4, 0)
  pt C (1, 2*sqrt(2))
  tri ABC
  let M = mid(B, C)
  let H = foot(A, BC)
  let D = divide(A, B; t=1/3)
  seg AH AM
  line BC
  circ c1 = circle(M; r=2)
  circ c2 = circle(A, B, C)
  let X = meet(c1, AB; other=B)
  let T = touch(c2, D; pick=1)
  curve k = implicit(x^2/4 + y^2 - 1)
  poly ABHC
  angle th A H B right
  angle al B A C
  ask a = len(AH)
  ask s = area(A, B, C)
  ask r = radius(c2)
  prove q = perp(AH, BC)
  prove o = on(X, c1)
  check a == 2
"""


def test_plane2d_scene():
    sc = fig(PLANE)
    assert isinstance(sc, PlaneScene) and sc.axes is True
    assert [(p.name, p.at) for p in sc.pts] == [("A", ("0", "0")), ("B", ("4", "0")), ("C", ("1", "2*sqrt(2)"))]
    lets = {d.name: d.expr for d in sc.lets}
    assert lets["M"].fn == "mid" and lets["M"].args == ["B", "C"]
    assert lets["H"].args == ["A", "BC"]
    assert lets["D"].kw == {"t": "1/3"}
    assert lets["X"].args == ["c1", "AB"] and lets["X"].kw == {"other": "B"}
    assert lets["T"].kw == {"pick": "1"}
    items = {i.name: i for i in sc.items}
    assert list(items) == ["ABC", "AH", "AM", "BC", "c1", "c2", "k", "ABHC", "th", "al"]
    assert (items["ABC"].kind, items["ABC"].pts) == ("poly", ["A", "B", "C"])
    assert (items["BC"].kind, items["AH"].kind) == ("line", "seg")
    assert items["c1"].expr.fn == "circle" and items["c1"].expr.kw == {"r": "2"}
    assert items["c2"].expr.args == ["A", "B", "C"]
    assert items["k"].expr.args == ["x**2/4+y**2-1"]
    assert (items["th"].pts, items["th"].right, items["al"].right) == (["A", "H", "B"], True, False)
    assert [a.name for a in sc.asks] == ["a", "s", "r"] and [p.name for p in sc.proves] == ["q", "o"]
    assert sc.checks[0].name == "a"


def test_plane2d_scene_json_has_no_v08_noise_for_other_kinds():
    calc = fig("  let a1 = 2\n  ask b = value(a1)\n", "calc", "W")
    assert "unit" not in calc.model_dump_json()
    plot = fig("  func f(x) = x^2\n  ask m = min(f)\n", "plot2d", "G")
    assert "sliders" not in plot.model_dump_json()


@pytest.mark.parametrize("line, words", [
    ("  tri AB", ("tri", "恰好三个")),
    ("  poly AB", ("至少三个",)),
    ("  tri ABA", ("不同",)),
    ("  seg AA", ("两个不同的点名",)),
    ("  let m = mid(A, B)", ("let 定义的是点",)),
    ("  let M = centre(A, B)", ("centre", "mid")),
    ("  let M = mid(A, B; t=2)", ("不带命名参数",)),
    ("  let M = meet(AB, CD; foo=1)", ("foo", "pick")),
    ("  circ c1 = circle(A)", ("circle(O; r=2)",)),
    ("  circ c1 = circle(A, B; r=2)", ("circle(O, A)",)),
    ("  circ C1 = circle(A, B)", ("小写字母",)),
    ("  curve k = implicit(x, y)", ("implicit",)),
    ("  angle th A B", ("angle <名字> P V Q",)),
    ("  ask x = len(AB)", ("小写字母",)),
    ("  ask a = perp(AB, CD)", ("perp", "len")),
    ("  prove q = len(AB)", ("len",)),
    ("  axes 1", ("axes 单独一行",)),
    ("  pt a (0, 0)", ("大写字母",)),
])
def test_plane2d_errors(line, words):
    one_error(f"lesson x t\nfig P plane2d\n  pt A (0, 0)\n  pt B (1, 0)\n{line}\nstanza b1 t\n> 好。\n", 5, *words)


def test_plane2d_duplicates():
    one_error("lesson x t\nfig P plane2d\n  pt A (0, 0)\n  pt A (1, 0)\nstanza b1 t\n> 好。\n", 4, "两次")
    one_error("lesson x t\nfig P plane2d\n  pt A (0, 0)\n  pt B (1, 0)\n  seg AB\n  line AB\nstanza b1 t\n> 好。\n", 6, "两次")
    one_error("lesson x t\nfig P plane2d\n  pt A (0, 0)\n  axes\n  axes\nstanza b1 t\n> 好。\n", 5, "一行 axes")
    one_error("lesson x t\nfig P plane2d\n  axes\nstanza b1 t\n> 好。\n", 2, "缺少 pt")


# ------------------------------------------------------------------ slider


def test_slider():
    sc = fig("  func f(x) = a*x^2 + 1\n  param a in [-2, 2] step 1/2 = 1\n  ask m = min(f)\n", "plot2d", "G")
    assert isinstance(sc, PlotScene)
    (s,) = sc.sliders
    assert (s.name, s.lo, s.hi, s.step, s.default, s.line) == ("a", "-2", "2", "1/2", "1", 4)
    s2 = fig("  func f(x) = k*x\n  param k in [0, 3] step 1\n", "plot2d", "G").sliders[0]
    assert s2.default is None and "default" not in s2.model_dump_json()


@pytest.mark.parametrize("line, words", [
    ("  param a in [-2, 2]", ("step",)),
    ("  param a in (-2, 2) step 1", ("param <名> in",)),
    ("  param x in [-2, 2] step 1", ("x、e",)),
    ("  param f in [-2, 2] step 1", ("函数名",)),
])
def test_slider_errors(line, words):
    one_error(f"lesson x t\nfig G plot2d\n  func f(x) = x\n{line}\nstanza b1 t\n> 好。\n", 4, *words)


def test_one_slider_per_figure():
    one_error("lesson x t\nfig G plot2d\n  func f(x) = a*x+b\n  param a in [0, 1] step 1\n  param b in [0, 1] step 1\n"
              "stanza b1 t\n> 好。\n", 5, "一行 param")


def test_param_is_still_a_solid_statement():
    sc = parse("lesson x t\nfig F solid3d\n  solid pyramid apex=P base=square(A,B,C,D; side=2) height=a\n  param a > 0\n"
               "stanza b1 t\n> 好。\n").figs[0].scene
    assert sc.params[0].name == "a" and sc.params[0].cond == "> 0"


# ------------------------------------------------------------------ units


@pytest.mark.parametrize("text, want", [
    ("20 m/s", ("20", "m/s")),
    ("2*pi m", ("2*pi", "m")),
    ("3 m / s^2", ("3", "m/s^2")),
    ("9.8 kg·m/s^2", ("9.8", "kg*m/s^2")),
    ("1/2 s^-1", ("1/2", "s^-1")),
    ("m*g", ("m*g", None)),
    ("a1 + b", ("a1 + b", None)),
    ("20 mps", ("20 mps", None)),
    ("20 t", ("20 t", None)),
])
def test_split_unit(text, want):
    assert split_unit(text) == want


def test_unit_form():
    assert unit_form("km / h") == "km/h" and unit_form("N*m") == "N*m" and unit_form("ohm") == "ohm"
    for bad in ("", "m//s", "/s", "m/", "m^0", "m^x", "furlong"):
        assert unit_form(bad) is None, bad


def test_calc_units():
    sc = fig("  var t pos > 0 s\n  var u nonneg m/s\n  var n int > 0\n  let v0 = 20 m/s\n  let g = 10 m/s^2\n"
             "  let k = 2\n  ask h = value(v0*t - g*t^2/2)\n  check h == 15 m\n", "calc", "W")
    assert isinstance(sc, CalcScene)
    assert [(v.name, v.cond, v.unit) for v in sc.vars] == [("t", "> 0", "s"), ("u", None, "m/s"), ("n", "> 0", None)]
    assert [(c.name, c.expr, c.unit) for c in sc.lets] == [("v0", "20", "m/s"), ("g", "10", "m/s^2"), ("k", "2", None)]
    assert (sc.checks[0].expr, sc.checks[0].unit) == ("15", "m")


def test_calc_unit_errors():
    one_error("lesson x t\nfig W calc\n  var t pos sec\n  ask a = value(t)\nstanza b1 t\n> 好。\n", 3, "单位")
    errs = errors("lesson x t\nfig W calc\n  let v = 20 mps\n  ask a = value(v)\nstanza b1 t\n> 好。\n")
    assert errs and errs[0][0] == 3


def test_live_calc_line_takes_units():
    src = "lesson x t\nstanza b1 t\n> 好。\nqa live1 为什么\n% let v0 = 20 m/s\n% ask d = value(2*v0)\n> 答。\n"
    sc = parse(src).figs[0].scene
    assert (sc.lets[0].expr, sc.lets[0].unit) == ("20", "m/s")


# ------------------------------------------------------------------ pic gen


def test_pic_gen_parse():
    act = parse("lesson x t\nstanza b1 t\n> 看图@1。\n@1 pic gen := 一辆小车在光滑水平面上\n").stanzas[0].says[0].actions[0]
    assert (act.verb, act.caption, act.refs) == ("pic", "一辆小车在光滑水平面上", [])


@pytest.mark.parametrize("line, word", [
    ("@1 pic gen :=", "pic gen := 一句图注"),
    ("@1 pic gen 一辆小车", "pic gen := 一句图注"),
    ("@1 pic gen := 速度 $v$ 的小车", "不写公式"),
    ("@1 pic gen := 速度{=W.v}的小车", "不写公式"),
    ("@1 pic gen := " + "长" * 41, "最多 40 个字"),
])
def test_pic_gen_errors(line, word):
    one_error(f"lesson x t\nstanza b1 t\n> 好@1。\n{line}\n", 4, word)


# ------------------------------------------------------------------ compiler hooks (stub kernel)


class StubKernel:
    """A KernelPort for the v0.8 kinds that do not exist yet: plane2d answered from the scene's free points (laid out
    with scale 50, labels ne), plot2d sliders by evaluating at the default with the real kernel; everything else is
    the real kernel. ``holds`` on plane2d: perp(HC, HB) true, anything else unknown."""

    def __init__(self):
        from kernel.engine import Kernel

        self.real = Kernel()
        self.scenes: list = []

    def evaluate(self, scene):
        self.scenes.append(scene)
        if scene.kind == "plot2d" and scene.sliders:
            s = scene.sliders[0]
            val = s.default or s.lo
            funcs = [f.model_copy(update={"expr": re.sub(rf"\b{s.name}\b", f"({val})", f.expr)}) if isinstance(f.expr, str)
                     else f for f in scene.funcs]
            return self.real.evaluate(scene.model_copy(update={"sliders": [], "funcs": funcs}))
        if scene.kind != "plane2d":
            return self.real.evaluate(scene)
        pts = {p.name: (float(p.at[0]), float(p.at[1])) for p in scene.pts}
        pts.update({d.name: (1.0, 1.0) for d in scene.lets})
        f = {"kind": "plane2d", "w": 200.0, "h": 150.0, "scale": 50.0, "window": {"x0": 0, "x1": 4, "y0": 0, "y1": 3},
             "axes": scene.axes, "xticks": [], "yticks": [],
             "pts": {k: {"x": x * 50, "y": y * 50, "tex": k, "side": "ne", "xtex": f"{x:g}", "ytex": f"{y:g}"}
                     for k, (x, y) in pts.items()},
             "items": {i.name: {"kind": i.kind, "pts": i.pts, "path": [], "r": None, "right": i.right, "label": None,
                                "at": None, "side": None} for i in scene.items}}
        facts = {a.name: {"name": a.name, "kind": "length", "expr": "len(AH)", "exact": "2", "latex": "2", "spoken": "二",
                          "float": 2.0, "deg": None} for a in scene.asks}
        return KernelResult.model_validate({"name": scene.name, "fig": f, "pts_exact": {}, "params": {}, "facts": facts,
                                            "proofs": {}, "checks": {}, "warnings": [], "elapsed_ms": 0})

    def holds(self, scene, rel):
        if scene.kind != "plane2d":
            return self.real.holds(scene, rel)
        return True if rel.fn == "perp" and rel.args == ["HC", "HB"] else None


TRI = """lesson t10 三角形的高
fig P plane2d
  pt A (0, 0)
  pt B (4, 0)
  pt C (1, 3)
  tri ABC
  let H = foot(C, AB)
  seg CH
  angle th C H B right
  ask h = len(CH)
stanza b1 高
> 看三角形@1，高@2是{=P.h}。@3
{actions}
qa _fallback
> 我们接着讲。
"""


def build(actions: str, **kw) -> Lesson:
    return compile(TRI.replace("{actions}", actions), StubKernel(), problem_text="三角形 ABC 中 AB=4", **kw)


def test_plane2d_compiles_through_the_hooks():
    lesson = build("@1 show P.ABC P.A P.B P.C\n@2 show P.CH P.H P.th\n@3 pulse P.AB\n@3 meas P.CH = {=P.h}")
    assert isinstance(lesson.figs["P"], PlaneFig)
    ops = [o.model_dump(mode="json", exclude={"id", "at", "t", "dur"}) for o in lesson.stanzas[0].utts[0].ops]
    assert ops[0] == {"k": "fig.show", "fig": "P", "ents": ["ABC", "A", "B", "C"]}
    assert ops[1]["ents"] == ["CH", "H", "th"] and ops[2]["ents"] == ["AB"]
    assert ops[3] == {"k": "fig.meas", "fig": "P", "ents": ["CH"], "tex": "2"}
    baked = bake(lesson)  # the op kinds are the shared fig.* ones: the bake needs nothing new
    assert baked.stanzas[0].utts[0].ops[0].dur > 0


@pytest.mark.parametrize("act, words", [
    ("@1 show P.BH", ("线段 BH",)),
    ("@1 show P.Q", ("不是图中的实体",)),
    ("@1 show P.h", ("事实",)),
    ("@1 meas P.ABC = {=P.h}", ("meas 只能标在点、线段或角旁边",)),
    ("@1 view P spin=20", ("view",)),
    ("@1 grid P.trend", ("grid",)),
])
def test_plane2d_entity_errors(act, words):
    with pytest.raises(ScriptError) as e:
        build(act + "\n@3 show P.ABC")
    msgs = [d.msg for d in e.value.diags]
    assert any(all(w in m for w in words) for m in msgs), msgs


def test_plane2d_relation_marks_need_the_kernel():
    lesson = build("@1 show P.ABC P.CH\n@2 mark P.ang(C,H,A)\n@3 mark P.rt(C,H,B)")
    marks = [o for o in lesson.stanzas[0].utts[0].ops if o.k == "fig.mark"]
    assert [(m.rel, m.pts) for m in marks] == [("arc", ["C", "H", "A"]), ("right", ["C", "H", "B"])]
    with pytest.raises(ScriptError) as e:
        build("@1 show P.ABC\n@3 mark P.par(AB,CH)")
    assert any("[规则3]" in str(d) or d.rule == 3 for d in e.value.diags)


def test_plane2d_rule1_and_rule2():
    with pytest.raises(ScriptError) as e:
        compile("lesson t t\nfig P plane2d\n  pt A (0, 0)\n  seg AB\nstanza b1 t\n> 好。\nqa _fallback\n> 好。\n",
                StubKernel(), problem_text="AB")
    assert any("点 B 还没有定义" in d.msg for d in e.value.diags)
    src = ("lesson t t\nfig P plane2d\n  axes\n  pt A (0, 0)\n  pt B (7, 0)\n  seg AB\nstanza b1 t\n> 看@1。\n"
           "@1 show P.AB\nqa _fallback\n> 好。\n")
    with pytest.raises(ScriptError) as e:
        compile(src, StubKernel(), problem_text="A(0,0)")
    assert any("7" in d.msg and d.rule == 2 for d in e.value.diags)
    compile(src, StubKernel(), problem_text="A(0,0), B(7,0)")  # with the number in the text it passes
    compile(src.replace("  axes\n", ""), StubKernel(), problem_text="AB")  # without axes coordinates are layout


def test_engine_routes_plane2d(monkeypatch):
    from kernel import plane
    from kernel.engine import Kernel

    seen = []
    monkeypatch.setattr(plane, "evaluate", lambda sc, t: seen.append(("evaluate", sc.name, t)) or "R")
    monkeypatch.setattr(plane, "holds", lambda sc, rel, t: seen.append(("holds", rel.fn)) or None)
    sc = fig("  pt A (0, 0)\n")
    k = Kernel(op_timeout_s=1.5)
    assert k.evaluate(sc) == "R" and k.evaluate(sc.model_dump()) == "R"
    assert k.holds(sc, {"fn": "perp", "args": ["AB", "AC"]}) is None
    assert seen == [("evaluate", "P", 1.5), ("evaluate", "P", 1.5), ("holds", "perp")]


def test_slider_names_are_known_to_rule1():
    src = ("lesson t t\nfig G plot2d\n  func f(x) = a*x^2 - 2\n  param a in [1, 3] step 1 = 2\n  ask m = value(f, 1)\n"
           "stanza b1 t\n> 最小值是{=G.m}。@1\n@1 show G.axes G.f\nqa _fallback\n> 好。\n")
    k = StubKernel()
    lesson = compile(src, k, problem_text="f(x)=ax^2-2")
    assert lesson.figs["G"].kind == "plot2d" and k.scenes[0].sliders[0].default == "2"
    with pytest.raises(ScriptError) as e:
        compile(src.replace("a*x^2", "b*x^2"), StubKernel(), problem_text="f(x)=bx^2-2")
    assert any("名字 b 还没有定义" in d.msg for d in e.value.diags)


GEN = """lesson t t
stanza b1 t
> 想象一下@1。
@1 pic gen := 一辆小车在光滑水平面上
qa _fallback
> 好。
"""


def test_pic_gen_is_off_by_default():
    out = compile_detailed(GEN, StubKernel(), problem_text="小车")
    assert out.lesson.stanzas[0].utts[0].ops == []
    assert any("生成插图没有开启" in str(d) for d in out.diags)


def test_pic_gen_on():
    lesson = compile(GEN, StubKernel(), problem_text="小车", pic_gen=True)
    (op,) = lesson.stanzas[0].utts[0].ops
    assert op.model_dump(mode="json", exclude={"id", "at", "t", "dur"}) == {
        "k": "pic", "material": "", "page": 0, "quad": [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0], "src": "gen.1",
        "gen": {"caption": "一辆小车在光滑水平面上", "n": 1, "w": 1024, "h": 768, "state": "pending", "img": None}}
    assert bake(lesson).stanzas[0].utts[0].ops[0].dur > 0


def test_pic_gen_limits():
    five = GEN.replace("@1 pic gen := 一辆小车在光滑水平面上\n", "@1 pic gen := 一辆小车在光滑水平面上\n" * 5)
    with pytest.raises(ScriptError) as e:
        compile(five, StubKernel(), problem_text="小车", pic_gen=True)
    assert [d.line for d in e.value.diags] == [8] and "最多 4 张" in e.value.diags[0].msg
    in_qa = "lesson t t\nstanza b1 t\n> 好。\nqa _fallback\n> 想象@1。\n@1 pic gen := 小车\n"
    with pytest.raises(ScriptError) as e:
        compile(in_qa, StubKernel(), problem_text="小车", pic_gen=True)
    assert any("qa 分支里不能用 pic" in d.msg for d in e.value.diags)
    with pytest.raises(ScriptError) as e:
        compile(GEN.replace("一辆小车在光滑水平面上", "3辆小车"), StubKernel(), problem_text="小车", pic_gen=True)
    assert any(d.rule == 2 and "3" in d.msg for d in e.value.diags)
