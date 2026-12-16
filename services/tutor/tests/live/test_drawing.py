"""WP11-4: the pieces of live drawing (docs/V11-ARCH.md §4.1, §4.4, §5.4, §8; §10.2 WP11-4 item 5).

``live.drawing`` (``LIVE_MODE_V4``, ``rules_v4``, ``drawsheet``, ``live_figs``, ``poll_problems``), the splice order of
``live.answerer``, ``boardscript.poll.labels_state`` and prompt ``live@v4`` (registered, the cache keys unchanged)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from boardscript.poll import labels_state
from contracts import KernelResult, Lesson, Poll, PollKey, PollValue, Run
from contracts.session import LiveFig, PlaneAdd, SolidAdd
from tutor.live import drawing as dr
from tutor.live.answerer import (
    LIVE_BLOCK_MAX, LiveAnswerer, block_lines, calc_lines, draw_lines, splice,
)
from tutor.live.board import Sentence
from tutor.prep import pipeline
from tutor.prep.prompts import LIVE_MODE, MARKERS, RULES, RULES_GENERAL, cheatsheet, prompt
from tutor.prep.toolchain import load_toolchain
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.voice.brain import AskContext

ROOT = Path(__file__).resolve().parents[4]
GOLDEN = ROOT / "fixtures" / "golden"
INIT = ROOT / "services" / "tutor" / "tutor" / "prep" / "prompts" / "__init__.py"


# ------------------------------------------------------------------ the texts of live@v4


def test_rules_v4_spare_the_drawing_lines_in_rule_one():
    for tier, base in (("exact", RULES), ("general", RULES_GENERAL)):
        v4 = dr.rules_v4(tier)
        assert v4 != base and "（`%` 画图行新画的除外）" in v4.splitlines()[0]
        assert v4.splitlines()[1:] == base.splitlines()[1:]  # only rule 1 changes
        assert v4.replace("（`%` 画图行新画的除外）", "") == base
    with pytest.raises(ValueError):  # the original text gone: a loud failure, not a silent no-op
        dr._swap("别的文字", "不能新增脚本里没有的实体或事实。", "x")


def test_live_mode_v4_widens_only_the_last_line():
    for tier in ("exact", "general"):
        old, new = LIVE_MODE[tier].splitlines(), dr.LIVE_MODE_V4[tier].splitlines()
        assert old[:-1] == new[:-1] and old[-1] != new[-1] and "`%` 画图行里新画的对象" in new[-1]


def test_the_drawsheet_has_only_solid3d_and_plane2d_lines():
    sheet = dr.drawsheet({"F": "solid3d"})
    model = cheatsheet("model").splitlines()
    picked = [line for line in model if line in sheet.splitlines()]
    assert picked and all(line.startswith(dr._SHEET_PICKS) for line in picked)
    for other in ("plot2d", "chem", "pedigree", "mol3d", "line1d（", "calc（"):
        assert other not in sheet
    assert "% on F" in sheet and "% fig Y plane2d" in sheet and "flat F BDE O" in sheet and "% calc" in sheet
    assert "zom" in sheet and "最多 20 行" in sheet and "最多 16 行" in sheet and "最多 10 行" in sheet
    assert "divide foot meet mid touch" in sheet  # the plane2d vocabulary (not in the prep cheat sheet)
    assert "% prove zc2 = perp(EO, BD)" in sheet  # the §3.7 example


def test_without_a_new_figure_the_drawsheet_says_nothing_about_it():
    sheet = dr.drawsheet({"F": "solid3d"}, new=False)
    for word in ("% fig", "另画", "flat", "Y.", "plane2d 展开图"):
        assert word not in sheet
    assert "% on F" in sheet and "接着画 solid3d 只能写：let seg ask prove" in sheet and "接着画 plane2d" not in sheet
    assert dr.drawsheet({}) == "这节课不画图。"


def test_a_lesson_with_a_figure_named_y_cannot_draw_anew(p01_lesson):
    assert dr.can_draw_new(p01_lesson) and dr.drawable(p01_lesson) == {"F": "solid3d"}
    with_y = p01_lesson.model_copy(update={"figs": {**p01_lesson.figs, "Y": p01_lesson.figs["F"]}})
    assert not dr.can_draw_new(with_y)
    a = LiveAnswerer(with_y, None, draw=True)
    a._pkg, a._loaded = _pkg(p01_lesson), True
    system = a.request(FakeHub({"answerer": ("c", "m")}).resolve("answerer"), "问", _ctx(), [], "_live").system
    assert "（live@v4）" in system and "% fig Y" not in system and "flat F" not in system


def test_live_v4_is_registered_and_the_cache_keys_do_not_move():
    p = prompt("live")
    assert p.id == "live@v4" and p.role == "answerer" and "drawsheet" in p.inputs
    assert MARKERS["live"] in p.body and not [m for k, m in MARKERS.items() if k != "live" and m in p.body]
    assert prompt("live", 3).id == "live@v3"
    digests = pipeline.prompt_digests()
    assert not [k for k in digests if k.startswith("live")]  # CACHE_PROMPTS has no live
    assert digests["prompts"] == hashlib.sha256(INIT.read_bytes()).hexdigest()[:16]
    assert digests["prompts"].startswith("714c68c6afc39cb7")  # prompts/__init__.py untouched


# ------------------------------------------------------------------ splice order (§4.1)


def test_the_drawing_lines_go_first_and_keep_their_numbers():
    script = "lesson p01 t\nuse D1\n"
    draw = ["% on F", "% let M = mid(P, C)"]
    calc = ["% let t = F.be", "% ask u = t^2"]
    assert block_lines(calc, draw) == [*draw, "% calc", *calc] and block_lines(calc) == calc
    assert block_lines((), draw) == draw
    src, where = splice(script, 1, [Sentence("> 是{=Z.u}。", ["@1 pulse F.BE"])], calc, draw)
    lines = src.splitlines()
    assert lines[3:10] == ["qa live1 现场回答", *draw, "% calc", *calc, "> 是{=Z.u}。"]
    assert draw_lines(script, draw) == [5, 6] and calc_lines(script, calc, draw) == [8, 9] and where == [(10, [11])]
    for n, line in zip(calc_lines(script, calc, draw), calc):
        assert lines[n - 1] == line
    one, _ = splice(script, 1, [Sentence("> 一。")], [], draw)
    two, _ = splice(script, 1, [Sentence("> 一。"), Sentence("> 二。")], calc, draw)
    assert one.splitlines()[:6] == two.splitlines()[:6]  # the same drawing lines at the same numbers
    assert splice(script, 3, [Sentence("> 一。")], calc) == splice(script, 3, [Sentence("> 一。")], calc, ())


def test_headers_targets_and_citations():
    assert dr.header("% on F") == ("on", "F") and dr.header("%  fig Y plane2d ") == ("fig", "Y plane2d")
    assert dr.header("% calc") == ("calc", "") and dr.header("% let t = F.be") is None
    assert dr.header("% online = 1") is None
    assert dr.targets(["% on F", "% seg OM", "% fig Y solid3d", "% solid cube"]) == ("F", True)
    assert dr.targets(["% fig Y plane2d"]) == (None, True) and dr.targets([]) == (None, False)
    assert dr.cites("Y", ["> 看 {?Y.zc2}。"]) and dr.cites("Y", ["> 看。", "@2 show Y.all"])
    assert not dr.cites("Y", ["> 看 XY.a。", "@1 show F.Y1"]) and dr.cites("F", ["@1 pulse F.BE"])
    assert LIVE_BLOCK_MAX == __import__("boardscript.parser", fromlist=["x"]).LIVE_BLOCK_MAX


# ------------------------------------------------------------------ what goes to the page (§4.4)


class _Compiled:
    def __init__(self, kernel, lesson=None):
        self.kernel, self.lesson = kernel, lesson


def _solid(p01_kernel) -> KernelResult:
    return p01_kernel["F"]


def test_solid_additions_and_the_three_checks(p01_kernel):
    base = {"F": _solid(p01_kernel)}
    f = base["F"]
    grown = dict(f.fig.pts)
    grown["M"] = (1.0, 1.0, 1.0)
    segs = {**f.fig.segs, "OM": ("O", "M")}
    now = f.model_copy(update={"fig": f.fig.model_copy(update={"pts": grown, "segs": segs,
                                                              "camera": f.fig.camera.model_copy(update={"yaw": -18.0})})})
    figs, why = dr.live_figs(_Compiled({"F": now}), base, "F", False)
    assert why == [] and figs == [LiveFig(t="live.fig", name="F",
                                          add=SolidAdd(kind="solid3d", pts={"M": (1.0, 1.0, 1.0)}, segs={"OM": ("O", "M")}))]
    # check 1: an old point moved (the range changed)
    moved = dict(grown)
    moved["A"] = (0.0, 0.0, 0.25)
    figs, why = dr.live_figs(_Compiled({"F": now.model_copy(update={"fig": now.fig.model_copy(update={"pts": moved})})}),
                             base, "F", False)
    assert figs == [] and "改变了原图" in why[0] and "另画一张图 Y" in why[0]
    # check 1: an old fact changed
    facts = {**f.facts, "be": f.facts["bd"]}
    figs, why = dr.live_figs(_Compiled({"F": now.model_copy(update={"facts": facts})}), base, "F", False)
    assert figs == [] and "改变了原图" in why[0]
    # check 2: a new point outside the box grown 1.25 times (the box of p01 is [0, 2]^3: up to 2.25)
    for far, ok in (((1.0, 1.0, 2.24), True), ((1.0, 1.0, 2.3), False), ((0.0, 0.0, -4.0), False)):
        pts = {**grown, "M": far}
        figs, why = dr.live_figs(_Compiled({"F": now.model_copy(update={"fig": now.fig.model_copy(update={"pts": pts})})}),
                                 base, "F", False)
        assert (why == []) is ok and (not ok) == bool(why and "图外面" in why[0])


def _plane() -> KernelResult:
    from contracts.lesson import PlaneFig

    fig = PlaneFig.model_validate({
        "kind": "plane2d", "w": 300, "h": 200, "scale": 50, "window": {"x0": 0, "x1": 6, "y0": 0, "y1": 4},
        "axes": False, "xticks": [], "yticks": [],
        "pts": {"A": {"x": 10, "y": 10, "tex": "A", "side": "sw", "xtex": "0", "ytex": "0"},
                "B": {"x": 210, "y": 10, "tex": "B", "side": "se", "xtex": "4", "ytex": "0"}},
        "items": {"AB": {"kind": "seg", "pts": ["A", "B"], "path": [], "r": None, "right": False, "label": None,
                         "at": None, "side": None}},
    })
    return KernelResult(name="P", fig=fig, pts_exact={}, params={}, facts={}, proofs={}, checks={}, warnings=[],
                        elapsed_ms=1)


def test_plane_additions_keep_the_box():
    base = {"P": _plane()}
    f = base["P"].fig
    pts = {**f.pts, "M": f.pts["A"].model_copy(update={"x": 110, "xtex": "2"})}
    items = {**f.items, "AM": f.items["AB"].model_copy(update={"pts": ["A", "M"]})}
    now = base["P"].model_copy(update={"fig": f.model_copy(update={"pts": pts, "items": items})})
    figs, why = dr.live_figs(_Compiled({"P": now}), base, "P", False)
    assert why == [] and isinstance(figs[0].add, PlaneAdd) and list(figs[0].add.pts) == ["M"]
    assert list(figs[0].add.items) == ["AM"]
    for change in ({"scale": 40}, {"w": 320}, {"window": f.window.model_copy(update={"x1": 7})}):
        moved = now.model_copy(update={"fig": now.fig.model_copy(update=change)})
        figs, why = dr.live_figs(_Compiled({"P": moved}), base, "P", False)
        assert figs == [] and "改变了原图" in why[0]


# ------------------------------------------------------------------ the poll guard of a drawing (§5.4)


def _poll(exact: str, latex: str, spoken: str, pid: str = "k1") -> Poll:
    return Poll(id=pid, after="b3", kind="open", wait_ms=30000, ask=[], hint=[],
                key=PollKey(expect=PollValue(kind="length", exact=exact, latex=latex, spoken=spoken)))


def test_labels_state_judges_without_rewriting():
    fig = _plane().fig
    pts = {**fig.pts, "E": fig.pts["A"].model_copy(update={"tex": "E", "ytex": "\\frac{\\sqrt{6}}{3}"})}
    fig = fig.model_copy(update={"pts": pts})
    before = fig.model_dump(mode="json")
    root6 = _poll("sqrt(6)/3", "\\frac{\\sqrt{6}}{3}", "三分之根号六", "k2")
    assert labels_state(fig, [_poll("7", "7", "七"), root6]) == "k2"
    assert labels_state(before, [root6]) == "k2" and fig.model_dump(mode="json") == before  # nothing rewritten
    assert labels_state(fig, [_poll("4", "4", "四")]) == "k1"  # B's xtex
    assert labels_state(fig, [_poll("9", "9", "九")]) is None
    assert labels_state(fig, [Poll(id="k3", after="b3", kind="open", wait_ms=1, ask=[], hint=[])]) is None  # no key
    labelled = fig.model_copy(update={"items": {**fig.items, "AB": fig.items["AB"].model_copy(
        update={"label": [Run(t="math", s="AB=9")], "at": (1, 1), "side": "n"})}})
    assert labels_state(labelled, [_poll("9", "9", "九")]) == "k1"
    add = PlaneAdd(kind="plane2d", pts={"E": pts["E"]}, items={})
    assert dr.poll_problems([LiveFig(t="live.fig", name="P", add=add)], [root6])
    assert dr.poll_problems([LiveFig(t="live.fig", name="P", add=add)], []) == []
    assert not dr.poll_problems([LiveFig(t="live.fig", name="F", add=SolidAdd(kind="solid3d", pts={"M": (1, 1, 1)},
                                                                                segs={"OM": ("O", "M")}))], [root6])


# ------------------------------------------------------------------ the examples of the drawsheet compile


@pytest.mark.parametrize("example", ["on", "new"])
async def test_the_drawsheet_examples_compile_on_p01(tmp_path, p01_lesson, example):
    d = tmp_path / "p01"
    d.mkdir()
    shutil.copy(ROOT / "fixtures" / "scripts" / "p01.bs", d / "script.bs")
    shutil.copy(GOLDEN / "p01.kernel.json", d / "kernel.json")
    tc = load_toolchain(memo=True)
    a = LiveAnswerer(p01_lesson, d, toolchain=lambda: tc, draw=True)
    a.warm()
    reply = "\n".join(dr.EXAMPLE_ON if example == "on" else dr.EXAMPLE_NEW) + "\n"
    chat = FakeChat(reply)
    req = a.request(FakeHub({"answerer": ("c", "m")}).resolve("answerer"), "问", _ctx(), [], "_live")
    got = [x async for x in a.answer(chat, req, 1, None, lambda *x: None, question="问", ctx=_ctx())]
    figs = [x.name for x in got if isinstance(x, LiveFig)]
    assert len(chat.calls) == 1 and figs == (["F"] if example == "on" else ["F", "Y"])
    assert len(got) - len(figs) == (2 if example == "on" else 3)


# ------------------------------------------------------------------ helpers


def _ctx() -> AskContext:
    return AskContext(session="s", lesson_id="p01", via="typed", stanza="b3", utt="b3.u1", ms=500)


def _pkg(lesson: Lesson):
    from tutor.live.answerer import load_package

    import tempfile

    d = Path(tempfile.mkdtemp()) / "p01"
    d.mkdir()
    shutil.copy(ROOT / "fixtures" / "scripts" / "p01.bs", d / "script.bs")
    shutil.copy(GOLDEN / "p01.kernel.json", d / "kernel.json")
    return load_package(lesson, d)


@pytest.fixture(scope="module")
def p01_lesson() -> Lesson:
    return Lesson.model_validate_json((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def p01_kernel() -> dict[str, KernelResult]:
    from tutor.live.board import kernel_results

    import json

    return kernel_results(json.loads((GOLDEN / "p01.kernel.json").read_text(encoding="utf-8")))
