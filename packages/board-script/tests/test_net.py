"""Unfolded nets (2026-12, 展开图): ``net F EBC ECD`` in a plane2d block and the solid3d entity ``F.net(EBC,ECD)``.

The chain and the names are pure (``boardscript.net``); the compile tests run the real kernel (solid3d + plane2d):
the octahedron of lesson lb85c40b0f2 (two square pyramids on base ABCD, side 2, AE = AB) unfolded along EC gives
∠BED' = 120° and BD' = 2√3, the shortest path of option C."""

from __future__ import annotations

import pytest

from boardscript import ScriptError, compile_detailed, parse
from boardscript import net as nets
from boardscript.plane import rule2_numbers

kernel_mod = pytest.importorskip("kernel")

OCTA = [["E", "A", "B"], ["E", "B", "C"], ["E", "C", "D"], ["E", "D", "A"],
        ["F", "B", "A"], ["F", "C", "B"], ["F", "D", "C"], ["F", "A", "D"]]
CUBE = [["A", "D", "C", "B"], ["A1", "B1", "C1", "D1"], ["A", "B", "B1", "A1"], ["B", "C", "C1", "B1"],
        ["C", "D", "D1", "C1"], ["D", "A", "A1", "D1"]]

PROBLEM = ("如图，两个共底面的正四棱锥组成一个八面体EABCDF，AB=2,AE=AF。"
           "当AB=AE时，从B点出发沿着该八面体表面到D点的最短路程为2√3")
HEAD = """lesson t 八面体展开
fig F solid3d
  solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=h
  param h > 0
  ask ae = len(A,E)
fig W calc
  ask hc = sqrt(2^2 - (sqrt(2))^2)
"""
NET = """fig N plane2d
  net F EBC ECD h=W.hc
  seg BD'
  angle t B E D'
  ask bed = ang(B, E, D')
  ask bdn = len(B, D')
  check bdn == 2*sqrt(3)
"""
BODY = """stanza b1 展开
brief 把两个侧面展开
> 侧棱是{=F.ae}，高是{=W.hc}。@1把侧面 ECD 绕 EC 转下来，@2画出展开图，@3连接 B 和 D 撇。
@1 show F.net(EBC,ECD)
@2 show N.EBC N.ECD' N.E N.B N.C N.D'
@3 show N.BD' N.t
> 角 B E D 撇是{=N.bed:deg}，@1 BD 撇等于{=N.bdn}。
@1 meas N.BD' = {=N.bdn}
@1 mark N.eq(EB,ED')
qa _fallback
> 这个问题我们课后再看。
"""


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


# ------------------------------------------------------------------ chain and names (pure)


def test_chain_keeps_the_solid_order_and_checks_shared_edges():
    faces, why = nets.chain(OCTA, [["E", "B", "C"], ["E", "C", "D"]])
    assert why is None and faces == [["E", "B", "C"], ["E", "C", "D"]]
    faces, why = nets.chain(OCTA, [["B", "C", "E"], ["D", "E", "C"]])  # any start, any direction
    assert why is None and faces == [["B", "C", "E"], ["D", "E", "C"]]
    assert "不是这个立体的面" in nets.chain(OCTA, [["E", "B", "D"], ["E", "C", "D"]])[1]
    assert "没有公共棱" in nets.chain(OCTA, [["E", "A", "B"], ["E", "C", "D"]])[1]  # only E in common
    assert "写了两次" in nets.chain(OCTA, [["E", "B", "C"], ["C", "B", "E"]])[1]
    assert "至少要两个面" in nets.chain(OCTA, [["E", "B", "C"]])[1]


def test_names_prime_every_moved_vertex():
    assert nets.names([["E", "B", "C"], ["E", "C", "D"]]) == [["E", "B", "C"], ["E", "C", "D'"]]
    # a fan round the apex: every later face brings one moved vertex
    fan = nets.names([["E", "A", "B"], ["E", "B", "C"], ["E", "C", "D"]])
    assert fan == [["E", "A", "B"], ["E", "B", "C'"], ["E", "C'", "D'"]]
    # the lateral strip of a cube coming back round: A and A1 come again as A' and A1'
    strip, why = nets.chain(CUBE, [["A", "B", "B1", "A1"], ["B", "C", "C1", "B1"], ["C", "D", "D1", "C1"],
                                   ["D", "A", "A1", "D1"]])
    assert why is None
    assert nets.points(strip) == ["A", "B", "B1", "A1", "C'", "C1'", "D'", "D1'", "A'", "A1'"]


# ------------------------------------------------------------------ parser


def test_parse_net_line():
    s = parse(HEAD + NET + BODY)
    sc = next(f.scene for f in s.figs if f.scene.name == "N")
    assert sc.net is not None and sc.net.solid == "F" and sc.net.faces == [["E", "B", "C"], ["E", "C", "D"]]
    assert sc.net.given == {"h": "W.hc"} and sc.net.names == [] and sc.net.coords == {}
    assert [i.name for i in sc.items] == ["BD'", "t"] and sc.items[1].pts == ["B", "E", "D'"]
    assert sc.asks[1].expr.args == ["B", "D'"]


@pytest.mark.parametrize("line, msg", [
    ("net F EBC", "net 要写成"),
    ("net F EBC h=2", "至少要两个面"),
    ("net F EB ECD", "三个以上不同的顶点"),
    ("net F EBC ECD' ", "不带撇"),
    ("net F EBC h=2 ECD", "写在所有的面后面"),
    ("net F EBC ECD H=2", "名字=值"),
])
def test_parse_net_errors(line, msg):
    with pytest.raises(ScriptError) as e:
        parse(HEAD + "fig N plane2d\n  " + line + "\n" + BODY)
    assert msg in str(e.value)


def test_rule2_reads_the_written_param_values():
    sc = next(f.scene for f in parse(HEAD + NET.replace("h=W.hc", "h=sqrt(7)") + BODY).figs if f.scene.name == "N")
    assert ("net 的参数", {"7"}) in [(what, nums) for _, what, nums in rule2_numbers(sc)]
    sc = next(f.scene for f in parse(HEAD + NET + BODY).figs if f.scene.name == "N")
    assert all(what != "net 的参数" for _, what, _ in rule2_numbers(sc))  # a fact is not a literal


# ------------------------------------------------------------------ compile with the real kernel


def test_octahedron_net_gives_120_degrees_and_two_root_three(real):
    out = compile_detailed(HEAD + NET + BODY, real, problem_text=PROBLEM)
    n = out.results["N"]
    assert n.facts["bed"].exact == "2*pi/3" and n.facts["bed"].deg.exact == "120"
    assert n.facts["bdn"].exact == "2*sqrt(3)" and n.checks["bdn"].ok
    assert {k: v for k, v in n.pts_exact.items()} == {
        "C": ("0", "0"), "E": ("0", "2"), "B": ("-sqrt(3)", "1"), "D'": ("sqrt(3)", "1")}
    fig = out.lesson.figs["N"]
    assert fig.pts["D'"].tex == "D'" and list(fig.items) == ["EBC", "ECD'", "BD'", "t"]
    ops = [op for st in out.lesson.stanzas for u in st.utts for op in u.ops]
    shows = [(op.fig, op.ents) for op in ops if op.k == "fig.show"]
    assert ("F", ["net(EBC,ECD)"]) in shows and ("N", ["BD'", "t"]) in shows
    assert any(op.k == "fig.meas" and op.ents == ["BD'"] for op in ops)
    assert any(op.k == "fig.mark" and op.fig == "N" and op.pts == ["E", "B", "E", "D'"] for op in ops)


def test_the_fold_fills_names_coords_and_the_fact_value(real):
    from boardscript.compiler import _compiler

    c = _compiler(HEAD + NET + BODY, real, None, PROBLEM, None, True, False, None, "warn", 1000, False, False)
    c.run()
    sc = c.figs["N"].block.scene
    assert sc.net.names == [["E", "B", "C"], ["E", "C", "D'"]]
    assert sc.net.given == {"h": "sqrt(2)"} and set(sc.net.coords) == {"E", "B", "C", "D"}
    assert "hc" in c.figs["W"].used  # rule 6: the fact the net folds in counts as used


@pytest.mark.parametrize("old, new, msg", [
    ("net F EBC ECD h=W.hc", "net F EBC ECD", "参数 h 决定这几个面的形状"),
    ("net F EBC ECD h=W.hc", "net F EBC EBD h=W.hc", "不是这个立体的面"),
    ("net F EBC ECD h=W.hc", "net F EAB ECD h=W.hc", "没有公共棱"),
    ("net F EBC ECD h=W.hc", "net F EBC ECD k=2", "没有参数 k"),
    ("net F EBC ECD h=W.hc", "net F EBC ECD h=W.zz", "没有事实 zz"),
    ("net F EBC ECD h=W.hc", "net G EBC ECD h=W.hc", "还没有定义"),
    ("seg BD'", "seg BD", "点 D 还没有定义"),
])
def test_net_errors(real, old, new, msg):
    with pytest.raises(ScriptError) as e:
        compile_detailed(HEAD + NET.replace(old, new) + BODY, real, problem_text=PROBLEM)
    assert msg in str(e.value)


def test_solid_net_entity_must_be_a_chain(real):
    with pytest.raises(ScriptError) as e:
        compile_detailed(HEAD + NET + BODY.replace("F.net(EBC,ECD)", "F.net(EAB,ECD)"), real, problem_text=PROBLEM)
    assert "没有公共棱" in str(e.value)
    with pytest.raises(ScriptError) as e:
        compile_detailed(HEAD + NET + BODY.replace("F.net(EBC,ECD)", "F.net(EB,ECD)"), real, problem_text=PROBLEM)
    assert "面的顶点连写" in str(e.value)


def test_net_entity_is_baked_as_a_turn(real):
    from boardscript import bake

    out = compile_detailed(HEAD + NET + BODY, real, problem_text=PROBLEM)
    lesson = bake(out.lesson)
    turn = next(op for st in lesson.stanzas for u in st.utts for op in u.ops
                if op.k == "fig.show" and op.ents == ["net(EBC,ECD)"])
    assert turn.dur >= 1400  # an unfolding is a slow move, not a 400 ms flash
