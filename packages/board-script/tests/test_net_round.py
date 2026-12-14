"""Solids of revolution and their lateral nets (2026-12): ``solid cylinder|cone|frustum`` with points on the rims,
``net F side PA [laps=2]`` in a plane2d block (the lateral surface cut open along one generatrix, laid out exactly by
the kernel) and the solid3d entity ``F.net(PA)`` (the surface unrolling in the 3D view).

Classic problems: a cylinder r = 1, h = pi, from A on the base to B on the top circle half a turn away the shortest
path on the side is sqrt(pi^2 + pi^2); an ant on a cone r = 1, l = 3 going once round from A back to A walks 3*sqrt(3)
(the sector angle is 120 degrees)."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, compile_detailed, parse
from boardscript import net as nets

kernel_mod = pytest.importorskip("kernel")

CYL_PROBLEM = "圆柱的底面半径为1，高为π，A在下底面圆周上，B在上底面圆周上，AB与轴不共面且B与A的位置相对，求从A沿侧面到B的最短路程。"
CYL = """lesson t 圆柱侧面
fig F solid3d
  solid cylinder base=circle(O; r=1) top=O1 height=pi rim=A(0) rim2=A1(0),B(180)
  ask lat = lateral(body)
  ask arcb = arc(A1, B)
fig N plane2d
  net F side AA1
  seg AB
  ask ab = len(A, B)
  check ab == sqrt(pi^2 + pi^2)
"""
CYL_BODY = """stanza b1 展开
brief 沿母线剪开
> 侧面积是{=F.lat}，B 到 A1 的弧长是{=F.arcb}。@1沿母线 AA1 剪开，@2侧面展开成一个矩形，@3连接 A 和 B。
@1 show F.body F.AA1 F.net(AA1)
@2 show N.AA'A1'A1 N.A N.B N.A1
@3 show N.AB
> @1最短路程是{=N.ab}。
@1 meas N.AB = {=N.ab}
qa _fallback
> 这个问题我们课后再看。
"""

CONE_PROBLEM = "圆锥的底面半径为1，母线长为3，一只蚂蚁从底面圆周上的点A出发，沿侧面爬行一周回到A，求最短路程。"
CONE = """lesson t 圆锥侧面
fig F solid3d
  solid cone base=circle(O; r=1) apex=P slant=3 rim=A(0)
  ask lat = lateral(body)
  ask l = slant(body)
fig N plane2d
  net F side PA
  seg AA'
  angle t A P A'
  ask apa = ang(A, P, A')
  ask aa = len(A, A')
  check aa == 3*sqrt(3)
"""
CONE_BODY = """stanza b1 展开
brief 沿母线剪开
> 母线长{=F.l}，侧面积{=F.lat}。@1沿 PA 剪开，@2侧面展开成扇形，@3连接 A 和 A 撇。
@1 show F.body F.PA F.net(PA)
@2 show N.PAA' N.P N.A N.A' N.t
@3 show N.AA'
> 圆心角是{=N.apa:deg}，@1最短路程是{=N.aa}。
@1 meas N.AA' = {=N.aa}
qa _fallback
> 这个问题我们课后再看。
"""


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


# ------------------------------------------------------------------ parser


def test_parse_round_solid_and_side_net():
    s = parse(CONE + CONE_BODY)
    f = next(fb.scene for fb in s.figs if fb.scene.name == "F")
    assert f.solid.template == "cone" and f.solid.args["apex"] == "P" and f.solid.args["slant"] == "3"
    assert f.solid.args["base"].fn == "circle" and f.solid.args["base"].kw == {"r": "1"}
    assert [(c.fn, c.args) for c in f.solid.args["rim"]] == [("A", ["0"])]
    n = next(fb.scene for fb in s.figs if fb.scene.name == "N")
    assert n.net.cut == ["P", "A"] and n.net.faces == [] and n.net.laps is None
    c = next(fb.scene for fb in parse(CYL.replace("side AA1", "side AA1 laps=2") + CYL_BODY).figs if fb.scene.name == "N")
    assert c.net.cut == ["A", "A1"] and c.net.laps == 2
    fr = parse(CYL.replace("solid cylinder base=circle(O; r=1) top=O1 height=pi",
                           "solid frustum base=circle(O; r=2) top=circle(O1; r=1) height=pi") + CYL_BODY)
    assert fr.figs[0].scene.solid.args["top"].fn == "circle"


@pytest.mark.parametrize("line, msg", [
    ("net F side P", "剪开的那条母线"),
    ("net F side PA PB", "剪开的那条母线"),
    ("net F side PA laps=5", "laps="),
    ("net F side", "net 要写成"),
])
def test_parse_side_net_errors(line, msg):
    with pytest.raises(ScriptError) as e:
        parse(CONE.replace("net F side PA", line) + CONE_BODY)
    assert msg in str(e.value)


def test_parse_rim_errors():
    with pytest.raises(ScriptError) as e:
        parse(CONE.replace("rim=A(0)", "rim=A") + CONE_BODY)
    assert "点名(角度)" in str(e.value)


# ------------------------------------------------------------------ compile with the real kernel


def test_cylinder_half_turn_is_root_of_two_pi_squared(real):
    out = compile_detailed(CYL + CYL_BODY, real, problem_text=CYL_PROBLEM)
    n = out.results["N"]
    assert n.facts["ab"].exact == "sqrt(2)*pi" and n.checks["ab"].ok
    assert n.pts_exact["A'"] == ("2*pi", "0") and n.pts_exact["B"] == ("pi", "pi")
    assert out.results["F"].facts["lat"].exact == "2*pi**2" and out.results["F"].facts["arcb"].exact == "pi"
    fig = out.lesson.figs["N"]
    assert list(fig.items) == ["AA'A1'A1", "AB"] and fig.items["AA'A1'A1"].kind == "poly"
    solid = out.lesson.figs["F"]
    assert solid.round.kind == "cylinder" and solid.faces == [] and solid.round.pts == ["O", "O1", "A", "A1", "B"]
    shows = [(op.fig, op.ents) for st in out.lesson.stanzas for u in st.utts for op in u.ops if op.k == "fig.show"]
    assert ("F", ["body", "AA1", "net(AA1)"]) in shows


def test_cone_lap_is_three_root_three_at_120_degrees(real):
    out = compile_detailed(CONE + CONE_BODY, real, problem_text=CONE_PROBLEM)
    n = out.results["N"]
    assert n.facts["apa"].exact == "2*pi/3" and n.facts["apa"].deg.exact == "120"
    assert n.facts["aa"].exact == "3*sqrt(3)" and n.checks["aa"].ok
    assert out.results["F"].facts["lat"].exact == "3*pi" and out.results["F"].facts["l"].exact == "3"
    fig = out.lesson.figs["N"]
    sector = fig.items["PAA'"]
    assert sector.kind == "sector" and sector.pts == ["P", "A", "A'"] and sector.arcs == [1]
    assert len(sector.path[0]) > 20 and sector.path[0][0] == sector.path[0][-1]


def test_cone_point_on_the_cut_and_laps(real):
    # B the midpoint of PA: on the cut, so B (on PA) and B' (on PA'); from A once round to B is AB'
    src = CONE.replace("  ask l = slant(body)\n", "  ask l = slant(body)\n  let B = mid(P, A)\n") \
        .replace("check aa == 3*sqrt(3)", "check aa == 3*sqrt(3)\n  ask ab = len(A, B')")
    out = compile_detailed(src + CONE_BODY.replace("qa _fallback", "> 到中点是{=N.ab}。\nqa _fallback"), real, problem_text=CONE_PROBLEM)
    n = out.results["N"]
    assert set(n.pts_exact) == {"P", "A", "A'", "B", "B'"}
    assert n.facts["ab"].exact == "3*sqrt(7)/2"  # 3^2 + 1.5^2 - 2*3*1.5*cos(120deg) = 63/4


def test_cylinder_wound_twice(real):
    src = CYL.replace("side AA1", "side AA1 laps=2").replace("seg AB", "seg AA1''") \
        .replace("ask ab = len(A, B)\n  check ab == sqrt(pi^2 + pi^2)", "ask ab = len(A, A1'')")
    body = CYL_BODY.replace("N.AA'A1'A1", "N.AA''A1''A1").replace("N.AB", "N.AA1''").replace("@1 meas N.AA1'' = {=N.ab}\n", "")
    out = compile_detailed(src + body, real, problem_text=CYL_PROBLEM)
    n = out.results["N"]
    assert set(n.pts_exact) == {"A", "A'", "A''", "A1", "A1'", "A1''", "B", "B'"}
    assert n.facts["ab"].exact == "sqrt(17)*pi"  # width 4pi, height pi


def test_frustum_net_is_an_annular_sector(real):
    src = """lesson t 圆台
fig F solid3d
  solid frustum base=circle(O; r=2) top=circle(O1; r=1) slant=2 rim=A(0) rim2=A1(0)
  ask lat = lateral(body)
fig N plane2d
  net F side AA1
  ask s = area(AA'A1'A1)
"""
    body = """stanza b1 展开
brief 圆台
> 侧面积是{=F.lat}，@1展开图的面积也是{=N.s}。
@1 show N.AA'A1'A1
qa _fallback
> 这个问题我们课后再看。
"""
    out = compile_detailed(src + body, real, problem_text="圆台上底半径1，下底半径2，母线长2")
    assert out.results["F"].facts["lat"].exact == "6*pi" and out.results["N"].facts["s"].exact == "6*pi"
    item = out.lesson.figs["N"].items["AA'A1'A1"]
    assert item.kind == "sector" and item.arcs == [0, 2]


@pytest.mark.parametrize("old, new, msg", [
    ("net F side PA", "net F side PO", "不在底面圆周上"),
    ("net F side PA", "net F side OA", "不是圆锥的母线"),
    ("net F side PA", "net F side PB", "没有点 B"),
    ("net F side PA", "net F EBC ECD", "侧面展开写 net F side"),
    ("seg AA'", "seg AA''", "还没有定义"),
])
def test_side_net_errors(real, old, new, msg):
    with pytest.raises(ScriptError) as e:
        compile_detailed(CONE.replace(old, new) + CONE_BODY, real, problem_text=CONE_PROBLEM)
    assert msg in str(e.value)


def test_side_entity_must_be_a_generatrix(real):
    with pytest.raises(ScriptError) as e:
        compile_detailed(CONE + CONE_BODY.replace("F.net(PA)", "F.net(OA)"), real, problem_text=CONE_PROBLEM)
    assert "不是圆锥的母线" in str(e.value)


def test_rim_angles_are_not_rule2_numbers(real):
    # 180 is nowhere in the problem text: an angle on a rim is a position, pinned by the check
    out = compile_detailed(CYL + CYL_BODY, real, problem_text=CYL_PROBLEM)
    assert not [d for d in out.diags if d.rule == 2]


def test_side_names_and_outline_are_shared():
    from contracts import RoundBody

    body = RoundBody(kind="cone", bottom="O", top="P", r=1, r2=0, pts=["O", "P", "A", "B"])
    pts = {"O": (0, 0, 0), "P": (0, 0, 2.828427), "A": (1, 0, 0), "B": (-0.5, 0.866025, 0), "M": (0.5, 0, 1.414214)}
    assert nets.side_cut(body, pts, ["A", "P"]) == (["P", "A"], None)
    assert nets.side_names(body, pts, ["P", "A"]) == ["P", "A", "M", "B", "A'", "M'"]
    assert nets.side_names(body, pts, ["P", "A"], 2) == ["P", "A", "M", "B", "A'", "M'", "B'", "A''", "M''"]
    assert nets.side_outline("cone", ["P", "A"]) == (["P", "A", "A'"], [1])
    assert nets.side_outline("cylinder", ["A", "A1"], 2) == (["A", "A''", "A1''", "A1"], [])


# ------------------------------------------------------------------ §11 item 28: the chord of a cone net


CONE4_PROBLEM = "已知圆锥的底面半径为1，母线长为4，A为底面圆周上一点。一只小虫从A出发，沿圆锥侧面绕一周回到A，求小虫爬行的最短路程。"
CONE4 = """lesson t 圆锥侧面
fig F solid3d
  solid cone base=circle(O; r=1) apex=P slant=4 rim=A(0)
  ask l = slant(body)
fig N plane2d
  net F side PA
  seg AA'
  angle t A P A'
  ask apa = ang(A, P, A')
  ask pa = len(P, A)
  ask hu = val(apa*pa)
  ask aa = len(A, A')
  check aa == 4*sqrt(2)
"""


def _cone4(*eqs: str) -> str:
    lines = "\n".join(f"@1 eq := {e}" for e in eqs)
    return CONE4 + f"""stanza b1 连线
brief 连 AA'
> 弧长是{{=N.hu}}，圆心角是{{=N.apa}}，@1连接 A 和 A 撇，最短路程是{{=N.aa}}。
@1 show N.PAA' N.AA'
{lines}
qa _fallback
> 这个问题我们课后再看。
"""


def test_the_chord_of_a_cone_net_can_be_written_without_a_2_in_the_problem(real):
    # le3c927b2a7: the text has only 1 and 4, so every b4 draft writing Pythagoras (AA'^2 = PA^2 + PA'^2) was refused
    # by rule 2 for the exponent 2; the arc 2πr and the law of cosines have the same structural 2
    src = _cone4(r"AA'^2=PA^2+PA'^2", r"AA'=\sqrt{({=F.l})^2+({=F.l})^2}={=N.aa}", r"C=2\pi r",
                 r"\theta=\frac{2\pi r}{l}=\frac{{=N.hu}}{{=N.pa}}={=N.apa:rad}", r"\theta=\frac{2\pi\times1}{4}",
                 r"AA'^{2}=PA^2+PA'^2-2\cdot PA\cdot PA'\cos\angle APA'",
                 r"\cos\angle APA'=\dfrac{PA^2+PA'^2-AA'^2}{2\cdot PA\cdot PA'}")
    out = compile_detailed(src, real, problem_text=CONE4_PROBLEM)
    assert not [d for d in out.diags if d.rule == 2]


@pytest.mark.parametrize("eq", [r"AA'=4\sqrt{2}", r"AA'^4=1024", r"y=2x", r"S=\frac{1}{2}ab", r"x=22\pi"])
def test_computed_numbers_stay_rule2_errors(real, eq):
    with pytest.raises(ScriptError) as e:
        compile_detailed(_cone4(eq), real, problem_text=CONE4_PROBLEM)
    assert "[规则2]" in str(e.value)
