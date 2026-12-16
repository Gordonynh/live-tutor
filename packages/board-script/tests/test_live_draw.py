"""Drawing in a live answer (v1.1, docs/V11-ARCH.md §3, §4.1–4.3; WP11-1): the header lines ``% on F`` /
``% fig Y <kind>`` / ``% calc`` of a ``qa live<k>`` branch, the statements each may write (``LIVE_ADD_HEADS``,
``LIVE_NEW_KINDS``, ``LIVE_ONLY_HEADS``), the limits and the ``z`` names, ``FigBlock.live_lines``, rule 6 for drawn
asks, ``flat`` (parse; the compiler's ``plane.flat_pts`` / ``plane.flat_fold`` hook) and the spliced answer of §3.7
compiled end to end with the real kernel (``net`` in place of ``flat`` while ``plane.py`` has no ``flat_pts``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from contracts import AnchorIndex, FlatDecl, PlaneScene, Scene

from boardscript import ScriptError, compile_detailed, parse
from boardscript import compiler as compiler_mod
from boardscript import plane as planes
from boardscript.parser import (
    KIND_HEADS,
    LIVE_ADD_HEADS,
    LIVE_BLOCK_MAX,
    LIVE_DRAW_MAX,
    LIVE_FIG,
    LIVE_FIG_MAX,
    LIVE_NEW,
    LIVE_NEW_KINDS,
    LIVE_ONLY_HEADS,
    MODEL_HEADS,
)

ROOT = Path(__file__).resolve().parents[3]

HEAD = """lesson t 现场画图
fig F solid3d
  solid pyramid apex=P base=square(A,B,C,D; side=2) over=A height=2
  let O = meet(AC, BD)
  let E = foot(B, PC)
  seg AC BD BE DE
  ask be = len(B,E)
  prove c3 = perp(BE, PC)
fig Q plane2d
  pt A (0, 0)
  pt B (4, 0)
  pt C (1, 3)
  tri ABC
  ask ab = len(A, B)
fig W calc
  ask w = value(2)
stanza b1 看图
> 看图，BE 是{=F.be}，AB 是{=Q.ab}，w 是{=W.w}。
qa _fallback
> 我们课后再看。
"""

DRAW = """qa live1 现场回答
% on F
% let M = mid(P, C)
% seg OM
% ask zom = len(O, M)
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% net F PBC PCD
% seg BD'
% ask zbd = len(B, D')
% calc
% let t = F.be
% ask u = value(t)
> 好问题，我们把截面单独画出来看。
> @1BE、DE 都和 PC 垂直，@2所以 {?F.zc1}，算出来是{=Z.u}。
@1 pulse F.BE F.DE
@2 show Y.all
"""


def errors(src: str) -> list[tuple[int, str]]:
    with pytest.raises(ScriptError) as e:
        parse(src)
    return [(d.line, d.msg) for d in e.value.diags]


def one_error(src: str, line: int, *words: str) -> None:
    errs = errors(src)
    assert len(errs) == 1 and errs[0][0] == line, errs
    assert all(w in errs[0][1] for w in words), errs[0][1]


def line_of(src: str, start: str, nth: int = 0) -> int:
    return [i for i, ln in enumerate(src.splitlines(), 1) if ln.strip().startswith(start)][nth]


def live(body: str) -> str:
    """A ``qa live1`` answer: the ``% `` lines ``body`` before one sentence."""
    return HEAD + "qa live1 现场回答\n" + body + "> 好。\n"


def figs(script) -> dict:
    return {fb.scene.name: fb for fb in script.figs}


# ------------------------------------------------------------------ tables


def test_tables():
    assert "flat" not in MODEL_HEADS and all("flat" not in heads for heads in KIND_HEADS.values())  # prep prompts unchanged
    assert LIVE_ONLY_HEADS == {"plane2d": ("flat",)}
    assert set(LIVE_ADD_HEADS) == set(LIVE_NEW_KINDS) == {"solid3d", "plane2d"}
    for kind, heads in LIVE_ADD_HEADS.items():
        assert set(heads) <= set(KIND_HEADS[kind])
        assert not {"solid", "param", "check", "pt", "axes", "net", "curve"} & set(heads)
    assert LIVE_NEW_KINDS == {"plane2d": ("flat", "net"), "solid3d": ("solid",)}
    assert (LIVE_NEW, LIVE_FIG, LIVE_BLOCK_MAX, LIVE_DRAW_MAX, LIVE_FIG_MAX) == ("Y", "Z", 20, 16, 10)


# ------------------------------------------------------------------ the spliced shape (§4.1)


def test_spliced_answer():
    src = HEAD + DRAW
    s = parse(src)
    f = figs(s)
    assert [fb.scene.name for fb in s.figs] == ["F", "Q", "W", "Y", "Z"]
    lesson = figs(parse(HEAD))
    # on F: the lesson figure plus the drawn statements, which are the answer's lines
    on = [line_of(src, p) for p in ("% let M", "% seg OM", "% ask zom", "% prove zc1")]
    assert f["F"].live_lines == on and f["F"].live is None and f["F"].line == lesson["F"].line
    sc, base = f["F"].scene, lesson["F"].scene
    assert isinstance(sc, Scene)
    assert sc.lets[:2] == base.lets and [(d.name, d.line) for d in sc.lets[2:]] == [("M", on[0])]
    assert sc.segs == [*base.segs, "OM"] and f["F"].seg_lines["OM"] == on[1]
    assert [d.name for d in sc.asks] == ["be", "zom"] and [d.name for d in sc.proves] == ["c3", "zc1"]
    # the figures the answer does not draw on are exactly the lesson's (same scene, same key for MemoKernel)
    for name in ("Q", "W"):
        assert f[name].scene == lesson[name].scene and f[name].live_lines == []
    # Y: a new plane2d figure owned by the qa branch, every statement drawn
    y = f["Y"]
    assert y.live == "live1" and y.line == line_of(src, "% fig Y")
    assert y.live_lines == [line_of(src, p) for p in ("% net", "% seg BD'", "% ask zbd")]
    assert isinstance(y.scene, PlaneScene) and y.scene.net.solid == "F" and y.scene.flat is None
    # Z: the calc block, after Y, its asks not drawn
    z = f["Z"]
    assert z.live == "live1" and z.live_lines == [] and z.line == line_of(src, "% let t")
    assert [i.src for i in z.imports] == ["F.be"]


def test_block_right_after_the_first_sentence():
    before = parse(HEAD + DRAW)
    lines = DRAW.splitlines()
    first = lines.index("> 好问题，我们把截面单独画出来看。")
    after_src = HEAD + "\n".join([lines[0], lines[first], *lines[1:first], *lines[first + 1:]]) + "\n"
    after = parse(after_src)
    shift = lambda fb: [n - 1 for n in fb.live_lines]  # noqa: E731 - the block moved one line down
    assert [fb.scene.name for fb in after.figs] == [fb.scene.name for fb in before.figs]
    assert shift(figs(after)["F"]) == figs(before)["F"].live_lines
    assert shift(figs(after)["Y"]) == figs(before)["Y"].live_lines
    assert [len(sa.actions) for sa in after.qas[-1].says] == [0, 2]


def test_plain_calc_block_unchanged():
    """v0.6 answers (no header): the block is Z alone, no figure is drawn on."""
    src = live("% let t = F.be\n% ask u = value(t)\n")
    s = parse(src)
    assert [fb.scene.name for fb in s.figs] == ["F", "Q", "W", "Z"]
    assert all(fb.live_lines == [] for fb in s.figs)
    assert figs(s)["F"].scene == figs(parse(HEAD))["F"].scene


def test_solid_figure_y_and_drawing_without_calc():
    src = live("% fig Y solid3d\n% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n% seg AC1\n"
               "% ask zd = len(A, C1)\n% on Q\n% let H = foot(C, AB)\n% seg CH\n% angle zr C H A right\n")
    s = parse(src)
    f = figs(s)
    assert [fb.scene.name for fb in s.figs] == ["F", "Q", "W", "Y"]  # no Z: the block has no calc statement
    assert f["Y"].scene.solid.template == "cube" and len(f["Y"].live_lines) == 3
    assert [d.name for d in f["Q"].scene.lets] == ["H"] and [d.name for d in f["Q"].scene.items][-2:] == ["CH", "zr"]
    assert f["Q"].live_lines == [line_of(src, "% let H"), line_of(src, "% seg CH"), line_of(src, "% angle")]


def test_calc_first_then_y_keeps_y_before_z():
    src = live("% ask u = value(2)\n% fig Y plane2d\n% net F PBC PCD\n")
    assert [fb.scene.name for fb in parse(src).figs] == ["F", "Q", "W", "Y", "Z"]


# ------------------------------------------------------------------ position and headers


@pytest.mark.parametrize("body, bad, words", [
    # a headerless block after the first sentence stays wrong (v0.6)
    ("qa live1 现场回答\n> 先说。\n% ask u = value(2)\n", "% ask", ("第一句讲稿", "头行")),
    # after the second sentence
    ("qa live1 现场回答\n> 先说。\n> 再说。\n% on F\n% seg OC\n", "% on F", ("第一句讲稿",)),
    # not one block
    ("qa live1 现场回答\n% on F\n% seg OC\n> 先说。\n% fig Y plane2d\n% net F PBC PCD\n", "% fig Y", ("连续的一块",)),
    ("qa live1 现场回答\n> 先说。\n% on F\n% seg OC\n> 再说。\n% calc\n", "% calc", ("连续的一块",)),
])
def test_block_position(body, bad, words):
    src = HEAD + body
    one_error(src, line_of(src, bad), *words)


@pytest.mark.parametrize("head", ["% on F", "% fig Y plane2d", "% calc"])
def test_headers_only_in_a_live_answer(head):
    src = HEAD.replace("qa _fallback", f"qa q1 为什么 | 为什么\n{head}\n> 因为。\nqa _fallback")
    one_error(src, line_of(src, head), "qa live<k>", "备课")
    ok = HEAD + f"qa live7 现场回答\n{head}\n" + {"% on F": "% seg OC\n", "% fig Y plane2d": "% net F PBC PCD\n",
                                                "% calc": "% ask u = value(2)\n"}[head] + "> 好。\n"
    parse(ok)


def test_one_qa_branch_writes_the_block():
    src = HEAD + "qa live1 一\n% on F\n% seg OC\n> 好。\nqa live2 二\n% on F\n% seg PO\n> 好。\n"
    one_error(src, line_of(src, "% on F", 1), "只有一个")


@pytest.mark.parametrize("body, bad, words", [
    ("% on F\n% seg OC\n% on F\n% seg PO\n", ("% on F", 1), ("只能写一次", "一张")),
    ("% fig Y plane2d\n% net F PBC PCD\n% fig Y solid3d\n% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n",
     ("% fig Y", 1), ("只能写一次",)),
    ("% calc\n% ask u = value(2)\n% calc\n% ask v = value(2)\n", ("% calc", 1), ("只能写一次",)),
    ("% calc now\n% ask u = value(2)\n", "% calc", ("单独一行",)),
    ("% on\n% seg OC\n", "% on", ("图的名字",)),
    ("% on G\n% seg OC\n", "% on G", ("没有图「G」",)),
    ("% on W\n% ask zx = value(2)\n", "% on W", ("calc", "solid3d、plane2d")),
    ("% fig Y\n% net F PBC PCD\n", "% fig Y", ("% fig Y plane2d", "% fig Y solid3d")),
    ("% fig N plane2d\n% net F PBC PCD\n", "% fig N", ("固定是 Y",)),
    ("% fig Y plot2d\n% net F PBC PCD\n", "% fig Y", ("plot2d",)),
])
def test_bad_headers(body, bad, words):
    """One report per bad header; the statements under it are skipped, not reported one by one."""
    src = live(body)
    one_error(src, line_of(src, *bad) if isinstance(bad, tuple) else line_of(src, bad), *words)


def test_on_a_figure_of_the_answer_and_a_lesson_figure_named_y():
    src = live("% ask u = value(2)\n% on Z\n% seg OC\n")
    one_error(src, line_of(src, "% on Z"), "没有图「Z」")
    src = HEAD.replace("fig W calc", "fig Y calc").replace("W.w", "Y.w") + DRAW
    errs = errors(src)
    assert errs[0] == (line_of(src, "% fig Y plane2d"), errs[0][1]) and "已经有图「Y」" in errs[0][1]


def test_lesson_figure_named_z_only_matters_for_calc():
    head = HEAD.replace("fig W calc", "fig Z calc").replace("W.w", "Z.w")
    parse(head + "qa live1 现场回答\n% on F\n% seg OC\n> 好。\n")
    src = head + "qa live1 现场回答\n% on F\n% seg OC\n% calc\n% ask u = value(2)\n> 好。\n"
    one_error(src, line_of(src, "% ask u"), "已经有图「Z」")


# ------------------------------------------------------------------ statements per kind (§3.2, §3.3, §3.6)


@pytest.mark.parametrize("body, bad, words", [
    ("% on F\n% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n", "% solid", ("接着画", "solid")),
    ("% on F\n% param h > 0\n", "% param", ("接着画", "param")),
    ("% on F\n% check be == 1\n", "% check", ("接着画", "check")),
    ("% on Q\n% pt D (2, 2)\n", "% pt", ("接着画", "pt", "坐标系")),
    ("% on Q\n% axes\n", "% axes", ("接着画", "axes")),
    ("% on Q\n% curve zk = implicit(x^2 + y^2 - 1)\n", "% curve", ("接着画", "curve")),
    ("% on Q\n% net F PBC PCD\n", "% net", ("接着画", "net")),
    ("% on Q\n% flat F BDE\n", "% flat", ("接着画", "flat")),
    ("% fig Y plane2d\n% let M = mid(P, C)\n", "% let", ("第一条语句", "flat 或 net")),
    ("% fig Y plane2d\n% pt A (0, 0)\n", "% pt", ("第一条语句",)),
    ("% fig Y solid3d\n% seg AB\n", "% seg", ("第一条语句", "solid")),
    ("% fig Y plane2d\n% net F PBC PCD\n% pt A (0, 0)\n", "% pt", ("另画", "pt")),
    ("% fig Y plane2d\n% net F PBC PCD\n% check zbd == 1\n", "% check", ("另画", "check")),
    ("% fig Y plane2d\n% net F PBC PCD\n% flat F BDE\n", "% flat", ("另画", "flat")),
    ("% fig Y plane2d\n% net F PBC PCD\n% net F PAB PBC\n", ("% net", 1), ("另画", "net")),
    ("% fig Y solid3d\n% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n% param a > 0\n", "% param",
     ("另画", "param")),
    ("% fig Y solid3d\n% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n"
     "% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n", ("% solid", 1), ("另画", "solid")),
    ("% flat F BDE\n% ask u = value(2)\n", "% flat", ("calc 语句", "flat")),  # Z: a calc statement
])
def test_statement_not_allowed(body, bad, words):
    src = live(body)
    one_error(src, line_of(src, *bad) if isinstance(bad, tuple) else line_of(src, bad), *words)


@pytest.mark.parametrize("body, bad", [
    ("% on F\n% ask om = len(O, M)\n", "% ask"),
    ("% on F\n% prove c9 = perp(BD, AC)\n", "% prove"),
    ("% on Q\n% ask lab = len(A, B)\n", "% ask"),
    ("% fig Y plane2d\n% net F PBC PCD\n% prove p1 = perp(PB, BC)\n", "% prove"),
])
def test_drawn_names_begin_with_z(body, bad):
    src = live(body)
    one_error(src, line_of(src, bad), "z 开头", "zom")
    parse(src.replace("om =", "zom =").replace("c9 =", "zc9 =").replace("lab =", "zab =").replace("p1 =", "zp1 ="))


def test_calc_names_need_no_z():
    parse(live("% on F\n% ask zom = len(O, C)\n% calc\n% ask u = value(2)\n"))


def test_drawn_duplicates_are_reported():
    src = live("% on Q\n% let A = mid(B, C)\n")
    one_error(src, line_of(src, "% let A"), "定义了两次")
    src = live("% on Q\n% tri ABC\n")
    one_error(src, line_of(src, "% tri"), "画了两次")


def test_new_figure_needs_its_first_line():
    src = live("% fig Y plane2d\n% calc\n% ask u = value(2)\n")
    one_error(src, line_of(src, "% fig Y"), "要先写一行", "flat 或 net")
    src = live("% fig Y solid3d\n")
    one_error(src, line_of(src, "% fig Y"), "要先写一行", "solid")
    src = live("% fig Y plane2d\n% net F PBC\n")  # its own error, not also "needs its first line"
    one_error(src, line_of(src, "% net"), "net 要写成")


# ------------------------------------------------------------------ limits (§3.5)


def test_block_limit():
    calc = "% calc\n" + "".join(f"% ask u{i} = value(2)\n" for i in range(LIVE_BLOCK_MAX - 3))
    parse(live("% on F\n% seg OC\n" + calc))  # exactly the limit, headers counted
    src = live("% on F\n% seg OC\n" + calc + "% ask u99 = value(2)\n% ask u98 = value(2)\n")
    one_error(src, line_of(src, "% ask u99"), str(LIVE_BLOCK_MAX), "% 块")


def test_drawing_limits():
    on = "% on F\n" + "".join(f"% ask zf{i} = len(P, A)\n" for i in range(LIVE_FIG_MAX))
    y = "% fig Y plane2d\n% net F PBC PCD\n" + "".join(f"% ask zy{i} = len(P, B)\n" for i in range(LIVE_DRAW_MAX - LIVE_FIG_MAX - 1))
    parse(live(on + y))  # 10 + 6: both limits exactly
    src = live(on + "% ask zf99 = len(P, A)\n% ask zf98 = len(P, A)\n")
    one_error(src, line_of(src, "% ask zf99"), str(LIVE_FIG_MAX), "一张图")
    src = live(on + y + "% ask zy99 = len(P, B)\n")
    one_error(src, line_of(src, "% ask zy99"), str(LIVE_DRAW_MAX), "合计")


def test_limits_are_for_live_answers_only():
    calc = "".join(f"% ask u{i} = value(2)\n" for i in range(LIVE_BLOCK_MAX + 1))
    src = HEAD.replace("qa _fallback", "qa q1 为什么 | 为什么\n" + calc + "> 因为。\nqa _fallback")
    parse(src)  # a prepared qa branch's calc block (v0.6) has no limit here


# ------------------------------------------------------------------ flat (§3.4, parse)


def test_flat_parses():
    src = live("% fig Y plane2d\n% flat F BDE O h=sqrt(2) k=W.w\n% seg EO\n% angle zt B E D\n% prove zc2 = perp(EO, BD)\n")
    y = figs(parse(src))["Y"]
    flat = y.scene.flat
    assert isinstance(flat, FlatDecl)
    assert (flat.solid, flat.poly, flat.extra, flat.given, flat.coords, flat.line) == (
        "F", ["B", "D", "E"], ["O"], {"h": "sqrt(2)", "k": "W.w"}, {}, line_of(src, "% flat"))
    assert y.scene.pts == [] and y.scene.net is None and not y.scene.axes
    assert len(y.live_lines) == 4


@pytest.mark.parametrize("line, words", [
    ("% flat F", ("flat 要写成",)),
    ("% flat 1F BDE", ("flat 要写成",)),
    ("% flat F BD", ("三个以上",)),
    ("% flat F BDB", ("三个以上",)),
    ("% flat F BD'E", ("不带撇",)),
    ("% flat F BDE OM", ("单个点", "OM")),
    ("% flat F BDE D", ("写了两次",)),
    ("% flat F BDE O O", ("写了两次",)),
    ("% flat F BDE h=2 O", ("写在所有的点后面",)),
    ("% flat F BDE h=2 h=3", ("写了两次",)),
    ("% flat F BDE H=2", ("名字=值",)),
    ("% flat F BDE h=", ("名字=值",)),
])
def test_bad_flat(line, words):
    src = live(f"% fig Y plane2d\n{line}\n")
    one_error(src, line_of(src, "% flat"), *words)


def test_flat_points_are_names_of_the_figure():
    src = live("% fig Y plane2d\n% flat F BDE O\n% let B = mid(D, E)\n")
    one_error(src, line_of(src, "% let B"), "定义了两次")
    src = live("% fig Y plane2d\n% flat F BDE O\n% poly BDE\n")
    one_error(src, line_of(src, "% poly"), "画了两次")


def test_flat_in_a_prepared_figure_is_not_read():
    src = HEAD.replace("fig W calc", "fig N plane2d\n  pt A (0, 0)\n  flat F BDE\nfig W calc")
    one_error(src, line_of(src, "flat F"), "看不懂")


# ------------------------------------------------------------------ compile: rule 6, the flat hook (real kernel)

kernel_mod = pytest.importorskip("kernel")
P01 = (ROOT / "fixtures" / "scripts" / "p01.bs").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def real():
    return kernel_mod.Kernel()


@pytest.fixture(scope="module")
def anchors():
    return AnchorIndex.model_validate_json((ROOT / "fixtures" / "golden" / "d1.index.json").read_text(encoding="utf-8"))


ANSWER = """
qa live1 现场回答
% on F
% let M = mid(P, C)
% seg OM
% ask zom = len(O, M)
% prove zc1 = perp(PC, plane(B,D,E))
% fig Y plane2d
% net F PBC PCD
% seg BD'
% ask zbd = len(B, D')
> 好问题，我们把截面单独画出来看。
> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {?F.zc1}。
@1 pulse F.BE F.DE
@2 show Y.all
> @1把两个侧面展开，@2连接 B 和 D 撇。
@1 pulse F.OM
@2 show Y.BD'
"""


def compile_errors(src: str, kernel, anchors) -> list[tuple[int, int | None, str]]:
    with pytest.raises(ScriptError) as e:
        compile_detailed(src, kernel, anchors)
    return [(d.line, d.rule, d.msg) for d in e.value.diags]


def test_spliced_p01_answer_compiles_end_to_end(real, anchors):
    """§3.7 with ``net`` for ``flat`` (plane.py has no flat_pts yet), on F and a new figure Y, through the real
    compiler and kernel: the drawn asks are never cited and rule 6 lets them be."""
    src = P01 + ANSWER
    out = compile_detailed(src, real, anchors)
    lesson = out.lesson
    assert list(lesson.figs) == ["F", "Y"]
    plain = compile_detailed(P01, real, anchors).lesson
    assert set(plain.figs["F"].pts) < set(lesson.figs["F"].pts) and "M" in lesson.figs["F"].pts
    assert lesson.figs["Y"].kind == "plane2d" and {"P", "B", "C", "D'"} <= set(lesson.figs["Y"].pts)
    assert {"zom", "zc1"} <= set(out.results["F"].facts) | set(out.results["F"].proofs)
    assert out.results["F"].proofs["zc1"].status == "proved"
    (qa,) = [q for q in lesson.qas if q.id == "live1"]
    assert [u.say for u in qa.utts] == ["好问题，我们把截面单独画出来看。",
                                       "BE、DE 都和 PC 垂直，又在平面 BDE 里相交，所以 PC 垂直于平面 BDE。",
                                       "把两个侧面展开，连接 B 和 D 撇。"]
    assert [(op.k, op.fig, op.ents) for op in qa.utts[2].ops] == [("fig.pulse", "F", ["OM"]), ("fig.show", "Y", ["BD'"])]
    # the lesson's own sections compile as without the answer
    assert lesson.stanzas == plain.stanzas
    # the block written right after the first sentence compiles to the same sentences
    lines = ANSWER.strip("\n").splitlines()
    first = lines.index("> 好问题，我们把截面单独画出来看。")
    moved = "\n" + "\n".join([lines[0], lines[first], *lines[1:first], *lines[first + 1:]]) + "\n"
    again = compile_detailed(P01 + moved, real, anchors).lesson
    assert [u.model_dump() for q in again.qas if q.id == "live1" for u in q.utts] == [u.model_dump() for u in qa.utts]


def test_new_solid_figure_compiles(real, anchors):
    src = P01 + """
qa live1 现场回答
% fig Y solid3d
% solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1
% seg AC1
% ask zd = len(A, C1)
> 我们另画一个正方体看看。
> @1连接 A 和 C1，@2它的长度是{=Y.zd}。
@1 show Y.body Y.AC1
@2 pulse Y.AC1
"""
    lesson = compile_detailed(src, real, anchors).lesson
    assert lesson.figs["Y"].kind == "solid3d" and "C1" in lesson.figs["Y"].pts


def test_rule6_spares_drawn_asks_only(real, anchors):
    src = P01 + ANSWER.replace("% fig Y plane2d", "% calc\n% ask u = value(2)\n% fig Y plane2d")
    errs = compile_errors(src, real, anchors)
    assert errs == [(line_of(src, "% ask u"), 6, errs[0][2])] and "ask u 没有被引用过" in errs[0][2]


def test_rule6_still_holds_for_the_lesson_figure(real, anchors):
    """``% on F``: only the answer's lines are spared, F's own asks still need a use."""
    src = P01.replace("  ask pc     = len(P,C)\n", "  ask pc     = len(P,C)\n  ask pa = len(P,A)\n") + ANSWER
    errs = compile_errors(src, real, anchors)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "ask pa"), 6)]


def test_flat_reports_not_supported_without_the_hook(real, anchors, monkeypatch):
    monkeypatch.delattr(planes, "flat_pts", raising=False)
    monkeypatch.delattr(planes, "flat_fold", raising=False)
    src = P01 + ANSWER.replace("% net F PBC PCD\n% seg BD'\n% ask zbd = len(B, D')\n", "% flat F BDE O\n% seg EO\n") \
                      .replace("@2 show Y.BD'", "@2 show Y.EO")
    errs = compile_errors(src, real, anchors)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% flat"), None)]
    assert "不支持" in errs[0][2]


class _Recorder:
    def __init__(self, kernel):
        self.kernel, self.scenes = kernel, []

    def evaluate(self, scene):
        self.scenes.append(scene)
        return self.kernel.evaluate(scene)

    def holds(self, scene, rel):
        return self.kernel.holds(scene, rel)


def test_flat_goes_through_the_hook(real, anchors, monkeypatch):
    """With ``plane.flat_pts`` / ``plane.flat_fold`` present (WP11-2), the compiler calls the first with
    ``(compiler, flat, line)`` before checking the block and folds the scene with the second before the kernel."""
    seen = []

    def flat_pts(c, flat, line):
        seen.append(("pts", flat.poly, line))
        if flat.extra == ["Q"]:
            c.err(line, 1, "flat F：点 Q 不在立体图里")
            return None
        return [*flat.poly, *flat.extra]

    def flat_fold(c, sc):
        seen.append(("fold", sc.name))
        coords = {p: tuple(str(x) for x in c.figs[sc.flat.solid].result.pts_exact[p]) for p in sc.flat.poly + sc.flat.extra}
        return sc.model_copy(update={"flat": sc.flat.model_copy(update={"coords": coords})})

    monkeypatch.setattr(planes, "flat_pts", flat_pts, raising=False)
    monkeypatch.setattr(planes, "flat_fold", flat_fold, raising=False)
    body = ANSWER.replace("% net F PBC PCD\n% seg BD'\n% ask zbd = len(B, D')\n", "% flat F BDE O\n") \
                 .replace("@2 show Y.all\n", "").replace("@2 show Y.BD'\n", "").replace("@2所以", "所以") \
                 .replace("@2连接", "连接")
    src = P01 + body.replace("flat F BDE O", "flat F BDE Q")
    errs = compile_errors(src, real, anchors)
    assert [(n, r) for n, r, _ in errs] == [(line_of(src, "% flat"), 1)] and seen == [("pts", ["B", "D", "E"], errs[0][0])]
    seen.clear()
    rec = _Recorder(real)
    src = P01 + body
    try:  # the kernel's own plane2d evaluation of a flat scene is WP11-2's; only what reached it is checked here
        compile_detailed(src, rec, anchors)
    except ScriptError:
        pass
    assert seen == [("pts", ["B", "D", "E"], line_of(src, "% flat")), ("fold", "Y")]
    (y,) = [sc for sc in rec.scenes if sc.name == "Y"]
    assert set(y.flat.coords) == {"B", "D", "E", "O"} and y.flat.coords["O"] == ("1", "1", "0")


def test_hook_lookup(monkeypatch):
    monkeypatch.delattr(planes, "flat_fold", raising=False)
    assert compiler_mod._plane_hook("flat_fold") is None
    monkeypatch.setattr(planes, "flat_fold", "not a function", raising=False)
    assert compiler_mod._plane_hook("flat_fold") is None
    fn = lambda c, sc: sc  # noqa: E731
    monkeypatch.setattr(planes, "flat_fold", fn, raising=False)
    assert compiler_mod._plane_hook("flat_fold") is fn
