"""``flat`` in the compiler (v1.1, docs/V11-ARCH.md §3.4, §4.3; WP11-2): ``plane.flat_pts`` checks a ``flat F BDE O``
line against the solid figure F (the points exist, the polygon is not collinear and is coplanar, the single points
lie in its plane, every param the points use has a value), ``plane.flat_fold`` fills ``coords`` and folds ``given``,
``check_scene`` counts the polygon and its points as defined and its edges as drawn, ``rule2_numbers`` reads the param
values. All through the real compiler and kernel; the last test splices the §3.7 answer into p01 with the tutor's own
``splice`` and compiles it with the real toolchain."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import sympy as sp

from contracts import AnchorIndex, Lesson

from boardscript import ScriptError, compile_detailed, parse
from boardscript.plane import rule2_numbers

kernel_mod = pytest.importorskip("kernel")

ROOT = Path(__file__).resolve().parents[3]
P01 = (ROOT / "fixtures" / "scripts" / "p01.bs").read_text(encoding="utf-8")

# §3.7: the answer to 「为什么 PC 垂直于平面 BDE」 in stanza b3 of p01, the block right after the first sentence
ANSWER = """
qa live1 现场回答
> 好问题，我们把截面单独画出来看。
% on F
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% flat F BDE O
% seg EO
% angle t B E D
% prove zc2 = perp(EO, BD)
> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {?F.zc1}。
@1 pulse F.BE F.DE
@2 show Y.all
> @1在截面里，角 BED 就是我们要的平面角，@2{?Y.zc2}。
@1 mark Y.ang(B,E,D)
@2 pulse Y.EO
"""
SAYS = ["好问题，我们把截面单独画出来看。", "BE、DE 都和 PC 垂直，又在平面 BDE 里相交，所以 PC 垂直于平面 BDE。",
        "在截面里，角 BED 就是我们要的平面角，EO 垂直于 BD。"]

# the octahedron of test_net.py: a solid with a param
OCTA = """lesson t 八面体截面
fig F solid3d
  solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) over=center height=h
  param h > 0
  ask ae = len(A,E)
fig W calc
  ask hc = sqrt(2^2 - (sqrt(2))^2)
stanza b1 看图
> 侧棱是{=F.ae}，高是{=W.hc}。
qa _fallback
> 这个问题我们课后再看。
"""
PROBLEM = "如图，两个共底面的正四棱锥组成一个八面体EABCDF，AB=2,AE=AF。当AB=AE时，求截面EBFD的形状"


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


@pytest.fixture(scope="module")
def anchors():
    return AnchorIndex.model_validate_json((ROOT / "fixtures" / "golden" / "d1.index.json").read_text(encoding="utf-8"))


def line_of(src: str, start: str) -> int:
    return [i for i, ln in enumerate(src.splitlines(), 1) if ln.strip().startswith(start)][0]


def draw(flat: str, rest: str = "", say: str = "> 好，看这个截面。") -> str:
    """A ``qa live1`` answer that draws ``% fig Y plane2d`` from ``flat`` (plus ``rest``) and says one sentence."""
    return f"\nqa live1 现场回答\n% fig Y plane2d\n% {flat}\n{rest}{say}\n"


def compile_errors(src: str, kernel, anchors=None, **kw) -> list[tuple[int, int | None, str]]:
    with pytest.raises(ScriptError) as e:
        compile_detailed(src, kernel, anchors, **kw)
    return [(d.line, d.rule, d.msg) for d in e.value.diags]


def one_error(src: str, kernel, anchors, *words: str, rule: int | None = 1, **kw) -> None:
    errs = compile_errors(src, kernel, anchors, **kw)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% flat"), rule)], errs
    assert all(w in errs[0][2] for w in words), errs[0][2]


# ------------------------------------------------------------------ p01: the section BDE


def test_p01_flat_bde_has_the_solids_lengths_and_angle(real, anchors):
    src = P01 + draw("flat F BDE O", "% ask zbe = len(B, E)\n% ask zang = ang(B, E, D)\n% ask zbd = len(B, D)\n",
                     "> 截面里 BE 是{=Y.zbe}，角 BED 是{=Y.zang:deg}。")
    out = compile_detailed(src, real, anchors)
    y, f = out.results["Y"], out.results["F"]
    assert y.facts["zbe"].exact == f.facts["be"].exact == "2*sqrt(6)/3"
    assert y.facts["zang"].exact == f.facts["phi"].exact == "2*pi/3"
    assert y.facts["zbd"].exact == f.facts["bd"].exact
    # the solid's own angle BED, measured in 3D, is the same exact value
    b, d, e = (sp.Matrix([sp.sympify(c) for c in f.pts_exact[p]]) for p in "BDE")
    assert sp.simplify(sp.acos((b - e).dot(d - e) / sp.sqrt((b - e).dot(b - e) * (d - e).dot(d - e)))
                       - sp.sympify(y.facts["zang"].exact)) == 0
    assert y.pts_exact == {"B": ("0", "0"), "D": ("2*sqrt(2)", "0"), "E": ("sqrt(2)", "sqrt(6)/3"), "O": ("sqrt(2)", "0")}
    fig = out.lesson.figs["Y"]
    assert fig.kind == "plane2d" and list(fig.items) == ["BDE"] and set(fig.pts) == {"B", "D", "E", "O"}


def test_the_fold_fills_coords_from_the_solid(real, anchors):
    from boardscript.compiler import _compiler

    src = P01 + draw("flat F BDE O", "% seg EO\n")
    c = _compiler(src, real, anchors, None, None, True, False, None, "warn", 1000, False, False)
    c.run()
    assert not c.diags, c.diags
    flat = c.figs["Y"].block.scene.flat
    assert flat.coords == {"B": ("2", "0", "0"), "D": ("0", "2", "0"), "E": ("4/3", "4/3", "2/3"), "O": ("1", "1", "0")}
    # the parsed scene is left as it was (coords empty): only the kernel's copy is folded
    assert next(fb for fb in parse(src).figs if fb.scene.name == "Y").scene.flat.coords == {}


def test_the_polygon_and_its_edges_are_drawn(real, anchors):
    src = P01 + draw("flat F BDE O", "% seg EO\n% ask zt = len(E, O)\n",
                     "> @1这是截面，@2EO 是{=Y.zt}。\n@1 show Y.BDE Y.DB Y.O\n@2 meas Y.EO = {=Y.zt}")
    out = compile_detailed(src, real, anchors)
    ops = [op for q in out.lesson.qas if q.id == "live1" for u in q.utts for op in u.ops]
    assert [(op.k, op.fig, op.ents) for op in ops][0] == ("fig.show", "Y", ["BDE", "DB", "O"])
    # an edge of the polygon drawn again is the duplicate-segment error of check_scene
    src = P01 + draw("flat F BDE O", "% seg BD\n")
    errs = compile_errors(src, real, anchors)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% seg BD"), 1)] and "flat 的多边形 BDE" in errs[0][2]
    # a point the flat line does not bring is still undefined
    src = P01 + draw("flat F BDE", "% seg EO\n")
    errs = compile_errors(src, real, anchors)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% seg EO"), 1)] and "点 O 还没有定义" in errs[0][2]


def test_points_drawn_on_f_in_the_same_answer_can_be_laid_flat(real, anchors):
    """``% on F`` comes before Y: a point it builds (the midpoint M of PC) is one of F's when ``flat`` is checked."""
    src = P01 + """
qa live1 现场回答
% on F
% let M = mid(B, D)
% fig Y plane2d
% flat F BDE M
% seg EM
% ask zem = len(E, M)
> 截面里 EM 是{=Y.zem}。
"""
    out = compile_detailed(src, real, anchors)
    assert out.results["Y"].facts["zem"].exact == "sqrt(6)/3"


# ------------------------------------------------------------------ one error each


@pytest.mark.parametrize("flat, words", [
    ("flat F BDEP", ("多边形 BDEP 的顶点不在同一个平面上",)),  # PC ⊥ BDE: P is off that plane
    ("flat F BOD", ("BOD 的点都在一条直线上", "摊不成多边形")),  # O is the midpoint of BD
    ("flat F BDX", ("没有点 X",)),
    ("flat F BDE P", ("点 P 不在平面 BDE 上",)),
    ("flat F BDE h=2", ("没有参数 h", "它没有 param")),
    ("flat G BDE", ("立体图「G」还没有定义",)),
])
def test_bad_flat_lines_give_one_error(real, anchors, flat, words):
    one_error(P01 + draw(flat), real, anchors, *words)


def test_a_param_the_points_use_needs_a_value(real):
    src = OCTA + draw("flat F EBFD")
    one_error(src, real, None, "参数 h", "摊平的图要给出它的值", "flat F EBFD h=…", problem_text=PROBLEM)


def test_a_fact_value_that_does_not_exist(real):
    src = OCTA + draw("flat F EBFD h=W.zz")
    one_error(src, real, None, "flat 的参数 h=W.zz", "图 W 里没有事实 zz", problem_text=PROBLEM)


def test_not_a_solid(real):
    src = OCTA + draw("flat W EBFD")
    one_error(src, real, None, "flat 摊平的是立体图（solid3d），图「W」是 calc", problem_text=PROBLEM)


def test_a_param_given_as_a_fact_is_folded_and_counts_as_used(real):
    from boardscript.compiler import _compiler

    src = OCTA.replace("高是{=W.hc}", "高是多少") + draw(
        "flat F EBFD h=W.hc", "% ask zeb = len(E, B)\n% ask zef = len(E, F)\n% prove zsq = perp(EB, BF)\n")
    out = compile_detailed(src, real, problem_text=PROBLEM)  # W.hc is cited only by the flat line (rule 6)
    y = out.results["Y"]
    assert out.results["F"].facts["ae"].exact == "sqrt(h**2 + 2)"  # with h = √2: 2
    assert y.facts["zeb"].exact == "2"
    assert y.facts["zef"].exact == "2*sqrt(2)" and y.proofs["zsq"].status == "proved"  # the axial section is a square
    c = _compiler(src, real, None, PROBLEM, None, True, False, None, "warn", 1000, False, False)
    c.run()
    assert c.figs["Y"].block.scene.flat.given == {"h": "sqrt(2)"} and "hc" in c.figs["W"].used
    assert c.figs["Y"].block.scene.flat.coords["E"] == ("1", "1", "h")  # the param stays a symbol


def test_rule2_reads_the_written_param_values(real):
    sc = next(fb.scene for fb in parse(OCTA + draw("flat F EBFD h=sqrt(7)")).figs if fb.scene.name == "Y")
    assert [(what, nums) for _, what, nums in rule2_numbers(sc)] == [("flat 的参数", {"7"})]
    sc = next(fb.scene for fb in parse(OCTA + draw("flat F EBFD h=W.hc")).figs if fb.scene.name == "Y")
    assert rule2_numbers(sc) == []  # a fact is not a literal
    src = OCTA + draw("flat F EBFD h=sqrt(7)")
    errs = compile_errors(src, real, problem_text=PROBLEM)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% flat"), 2)] and "flat 的参数里的数 7" in errs[0][2]


# ------------------------------------------------------------------ §3.7 end to end


def test_the_37_answer_compiles_with_the_real_compiler(real, anchors):
    src = P01 + ANSWER
    out = compile_detailed(src, real, anchors)
    assert list(out.lesson.figs) == ["F", "Y"]
    assert out.results["F"].proofs["zc1"].status == "proved" and out.results["Y"].proofs["zc2"].status == "proved"
    (qa,) = [q for q in out.lesson.qas if q.id == "live1"]
    assert [u.say for u in qa.utts] == SAYS
    marks = [op for u in qa.utts for op in u.ops if op.k == "fig.mark"]
    assert [(op.fig, op.pts) for op in marks] == [("Y", ["B", "E", "D"])]
    assert out.lesson.stanzas == compile_detailed(P01, real, anchors).lesson.stanzas


def test_the_37_answer_spliced_by_the_tutor_compiles_with_the_real_toolchain(tmp_path):
    """The tutor's ``splice`` (drawing lines right under ``qa live1``, §4.1) over the p01 package, compiled the way the
    answerer does: ``live_toolchain(load_toolchain(memo=True))``, the package's material and problem text, not strict.
    The second compile (the same drawing, one more sentence) gives the same Y."""
    pytest.importorskip("tutor")
    from tutor.live.answerer import load_package, splice
    from tutor.live.board import Sentence
    from tutor.live.vetlive import live_toolchain
    from tutor.prep.toolchain import load_toolchain

    golden = ROOT / "fixtures" / "golden"
    d = tmp_path / "p01"
    d.mkdir()
    shutil.copy(ROOT / "fixtures" / "scripts" / "p01.bs", d / "script.bs")
    shutil.copy(golden / "p01.kernel.json", d / "kernel.json")
    lesson = Lesson.model_validate_json((golden / "p01.lesson.json").read_text(encoding="utf-8"))
    (d / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    pkg = load_package(lesson, d)
    lines = ANSWER.strip("\n").splitlines()[1:]
    block = [ln for ln in lines if ln.startswith("% ")]
    sents: list[Sentence] = []
    for ln in lines:
        if ln.startswith("> "):
            sents.append(Sentence(ln))
        elif ln.startswith("@"):
            sents[-1].actions.append(ln)
    tc = live_toolchain(load_toolchain(memo=True))
    seen = []
    for k in (2, 3):
        src, _ = splice(pkg.script, 1, sents[:k], calc=block)
        out = tc.compile(src, {"D1": pkg.bundle}, problem_text=pkg.problem, strict=False)
        (qa,) = [q for q in out.lesson.qas if q.id == "live1"]
        assert [u.say for u in qa.utts] == SAYS[:k]
        seen.append(out.lesson.figs["Y"].model_dump_json())
        assert out.kernel["Y"].facts == {} and out.kernel["Y"].proofs["zc2"].status == "proved"
    assert seen[0] == seen[1]
