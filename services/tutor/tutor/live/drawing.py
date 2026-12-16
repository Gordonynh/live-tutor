"""Drawing in a live answer (v1.1, docs/V11-ARCH.md §3, §4.4, §5.4, §8; WP11-4).

The new texts of prompt ``live@v4`` live here, so ``prep/prompts/__init__.py`` (hashed into every lesson cache key)
never changes:

* ``LIVE_MODE_V4[tier]``: ``LIVE_MODE`` with its last line widened to what the answer drew itself;
* ``rules_v4(tier)``: ``RULES`` / ``RULES_GENERAL`` with rule 1 sparing what the ``%`` drawing lines draw, made with
  ``str.replace`` (``_swap`` raises when the original text is gone, so a change in ``__init__.py`` turns a test red
  instead of silently dropping the exception);
* ``drawsheet(kinds, new, round)``: the drawing cheat sheet: the solid3d constructor / measure line picked out of
  ``cheatsheet("model")`` (the template lines too, only when a new solid3d is offered), one plane2d vocabulary line
  built from the parser's sets, and the live-only lines (headers, what each kind may add, ``flat``, a short ``net``,
  the names ``Y`` / ``z…``, the limits, one example). Without a lesson figure ``Y`` the new-figure lines are there; with
  one (the parser refuses a second ``Y``) they are left out. V11-FIX1 cut it to what the lesson can use (§15 item 2).

What a drawing sends to the page (§4.4): ``live_figs`` compares the figure the answer drew on (compiled anew, with a new
camera) with the lesson's own result: every old point at exactly the same coordinates (plane2d: also the same box,
scale and window, and the same items), every old fact and proof the same, the new points of a ``solid3d`` inside the
old points' box grown 1.25 times about its centre. The additions are the new points and segments (plane2d: points and
items): ``LiveFig(name=F, add=…)``; a new figure goes whole: ``LiveFig(name="Y", fig=…)``. ``poll_problems`` is the
poll guard of the drawing (§5.4): a label of what is sent that states a pending poll's answer is a failure, never
trimmed and sent (``boardscript.poll.labels_state``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from contracts import KernelResult, Lesson, Poll
from contracts.session import LiveFig, PlaneAdd, SolidAdd

from ..prep.prompts import LIVE_MODE, RULES, RULES_GENERAL, cheatsheet

DRAW_BUDGET_S = 1.5  # §4.7: kernel time of the first compile with the drawing lines
DRAW_REASONS = frozenset({"draw", "draw_time", "draw_poll"})  # Fallback reasons of a drawing that failed (§5.5)
DRAW_KINDS = ("solid3d", "plane2d")  # lesson figures an answer may draw on (§3.6)
GROW = 1.25  # §4.4 check 2: new solid3d points stay inside the old box grown this much
HEADER = re.compile(r"^%\s+(on|fig|calc)\b\s*(.*?)\s*$")


def _swap(text: str, old: str, new: str) -> str:
    if old not in text:
        raise ValueError(f"live@v4: the text to replace is gone: {old!r}")
    return text.replace(old, new, 1)


LIVE_MODE_V4 = {
    "exact": _swap(LIVE_MODE["exact"], "- 只能指着下面「实体」里列出的对象，不能新增点、线、面或事实。",
                   "- 只能指着下面「实体」里列出的对象，或者你在 `%` 画图行里新画的对象；除此之外不能新增点、线、面或事实。"),
    "general": _swap(LIVE_MODE["general"], "- 只能指着「实体」里列出的对象，不能新增实体或事实；",
                     "- 只能指着「实体」里列出的对象，或者你在 `%` 画图行里新画的对象；除此之外不能新增实体或事实；"),
}


def rules_v4(tier: str) -> str:
    """The hard rules of live@v4: rule 1 spares what the ``%`` drawing lines draw."""
    if tier == "general":
        return _swap(RULES_GENERAL, "1. 引用的图、事实、断言、材料锚点、#标签必须存在且类型相符；",
                     "1. 引用的图、事实、断言、材料锚点、#标签必须存在且类型相符（`%` 画图行新画的除外）；")
    return _swap(RULES, "不能新增脚本里没有的实体或事实。", "不能新增脚本里没有的实体或事实（`%` 画图行新画的除外）。")


def drawable(lesson: Lesson) -> dict[str, str]:
    """``{name: kind}`` of the lesson figures an answer may draw on (solid3d, plane2d)."""
    return {name: fig.kind for name, fig in lesson.figs.items() if fig.kind in DRAW_KINDS}


def can_draw_new(lesson: Lesson) -> bool:
    """A new figure ``Y`` is possible: the lesson has no figure of that name (§3.5)."""
    from boardscript.parser import LIVE_NEW

    return LIVE_NEW not in lesson.figs


_SHEET_PICKS = ("  solid3d 模板", "  圆柱 / 圆锥 / 圆台", "  solid3d 构造子")


def has_round(lesson: Lesson) -> bool:
    """V11-FIX1: a figure the answer may draw on is a cylinder, cone or frustum (the drawsheet adds their lines)."""
    return any(fig.kind == "solid3d" and getattr(fig, "round", None) is not None for fig in lesson.figs.values())


def drawsheet(kinds: Mapping[str, str], new: bool = True, round: bool = False) -> str:
    """The drawing cheat sheet of live@v4 (§8.2). ``kinds``: the lesson figures an answer may draw on; ``new``: a
    new figure ``Y`` is possible; ``round``: one of them is a cylinder / cone / frustum.

    V11-FIX1 (§15 item 2): only what this lesson can use. A new ``plane2d`` (``flat`` / ``net``) when the lesson has a
    solid; a new ``solid3d`` only when it has none (a plane2d lesson, §5.3), so the template lines go out with it; the
    ``net`` line short, its round-body part only for a round solid; one example."""
    from boardscript import parser as p

    if not kinds:
        return "这节课不画图。"
    j = lambda xs: " ".join(sorted(xs))  # noqa: E731
    solid = [n for n, k in kinds.items() if k == "solid3d"]
    plane = [n for n, k in kinds.items() if k == "plane2d"]
    new_plane = new and bool(solid)  # flat / net need a solid of the lesson
    new_solid = new and not solid  # a second solid beside the lesson's would not help; without one it is the way
    Y = p.LIVE_NEW
    out = [
        "【现场画图】画图行也是 % 行，和演算行放在同一个 % 块里，用头行分段（头行也以 % 开头，每种头最多一次）：",
        "  % on F：在课里的图 F 上接着画（能接着画的图：" + "、".join(f"{n}（{k}）" for n, k in kinds.items()) + "）；"
        + "；".join(f"接着画 {k} 只能写：" + " ".join(p.LIVE_ADD_HEADS[k]) for k in DRAW_KINDS if k in kinds.values()),
    ]
    if new_plane:
        out.append(f"  % fig {Y} plane2d：另画一张平面图（名字固定 {Y}，最多一张），第一条是 flat 或 net，之后只能写 "
                   + " ".join(p.LIVE_ADD_HEADS["plane2d"]))
    if new_solid:
        out.append(f"  % fig {Y} solid3d：另画一个小立体图（名字固定 {Y}，最多一张），第一条是 solid <模板> …（参数里的数"
                   "也只能是 0、1 和题目原文里的数），之后只能写 " + " ".join(p.LIVE_ADD_HEADS["solid3d"]))
    out.append("  % calc：回到演算块 Z（写在任何头行之前的 % 行也是演算行）")
    if new_plane:
        out += [
            "  flat F BDE O：把立体图 F 里共面的点按真实形状摊平（截面、某一个面）：先写多边形的顶点（三个以上、按顺序、"
            f"共面、不共线），再写同一平面上的单点；长度、角度与 F 完全相等；多边形是一项 {Y}.BDE，它的边算线段",
            "  net F EBC ECD：展开图（表面上的最短路程）：F 的面按展开顺序写，相邻两面共一条棱，转下来的点加撇（D'，再转"
            "一次 D''）；之后照常 seg BD'、ask zbd = len(B, D')"
            + ("；圆柱、圆锥、圆台的侧面写 net F side PA（剪开的母线：圆锥 PA，圆柱、圆台 AA1），剪开处的点出现两次（A、A'）"
               if round else ""),
            "  F 有 param 时 flat / net 要给值（flat F BDE h=sqrt(2)，或 calc 的事实 h=W.hc）",
        ]
    picks = [line for line in cheatsheet("model").splitlines() if line.startswith(_SHEET_PICKS)]
    if not new_solid:  # the templates are for a new solid only
        picks = [line for line in picks if line.startswith("  solid3d 构造子")]
    if not solid and not new_solid:
        picks = []
    out += picks
    if round and solid:
        out.append("  圆柱 / 圆锥 / 圆台：轴、母线、半径不写 seg 也能 show；度量 lateral(body) 侧面积、area(body) 表面积、"
                   "volume(body)、slant(body) 母线长、arc(A, B) 劣弧长")
    if plane or new_plane:
        out.append("  plane2d 语句：let M = <构造子>(…)，构造子：" + j(p.PLANE_CONSTRUCTORS)
                   + "；seg AB、line AB、tri ABC、poly ABCD、circ c1 = circle(O, A) 或 circle(O; r=…)、angle t P V Q [right]；"
                   "度量（ask）：" + j(p.PLANE_MEASURES) + "；关系（prove）：" + j(p.PLANE_PREDICATES))
    out += [
        "  两个点名连写是线段（OM、BD'）",  # no-duplicate names and the z… names: the body of live@v4 says them
        f"  限额：% 块最多 {p.LIVE_BLOCK_MAX} 行（头行、演算行都算），画图语句合计最多 {p.LIVE_DRAW_MAX} 行，"
        f"一张图最多 {p.LIVE_FIG_MAX} 行",
        "  引用画好的东西：F.M、F.OM、F.rt(M,O,C)、{=F.zom}、{?F.zc1}"
        + (f"、{Y}.all、{Y}.EO、{Y}.ang(B,E,D)、{{?{Y}.zc2}}；% calc 里可以 % let t = {Y}.zbe" if new else ""),
        "  例子（推荐的位置：承接句后面）：",
        *("  " + line for line in (EXAMPLE_NEW if new_plane else EXAMPLE_ON)),
    ]
    return "\n".join(out)


EXAMPLE_ON = (  # an answer drawing on a lesson solid (p01's names)
    "> 好问题，我们在图上补一条线。",
    "% on F",
    "% let M = mid(P, C)",
    "% seg OM",
    "% prove zc1 = parallel(OM, PA)",
    "> @1连接 OM，@2{?F.zc1}。",
    "@1 show F.M F.OM",
    "@2 pulse F.OM F.PA",
)
EXAMPLE_NEW = (  # §3.7: drawing on F and a new figure Y (the section BDE of p01)
    "> 好问题，我们把截面单独画出来看。",
    "% on F",
    "% prove zc1 = perp(PC, plane(B,D,E))",
    "% fig Y plane2d",
    "% flat F BDE O",
    "% seg EO",
    "% angle t B E D",
    "% prove zc2 = perp(EO, BD)",
    "> @1BE、DE 都和 PC 垂直，又在平面 BDE 里相交，@2所以 {?F.zc1}。",
    "@1 pulse F.BE F.DE",
    "@2 show Y.all",
    "> @1在截面里，角 BED 就是我们要的平面角，@2{?Y.zc2}。",
    "@1 mark Y.ang(B,E,D)",
    "@2 pulse Y.EO",
)


# ---------------------------------------------------------------- the drawing lines of an answer


def header(line: str) -> tuple[str, str] | None:
    """``("on", "F")`` / ``("fig", "Y plane2d")`` / ``("calc", "")`` for a header line of the ``%`` block, else None."""
    m = HEADER.match(line.strip())
    return (m.group(1), m.group(2)) if m else None


def targets(lines: Sequence[str]) -> tuple[str | None, bool]:
    """The lesson figure the drawing lines draw on (``% on F``) and whether they draw a new figure."""
    on, new = None, False
    for line in lines:
        h = header(line)
        if h and h[0] == "on":
            on = h[1].split()[0] if h[1] else None
        elif h and h[0] == "fig":
            new = True
    return on, new


def cites(name: str, lines: Iterable[str]) -> bool:
    """A sentence (its ``>`` line and actions) refers to figure ``name`` (``Y.all``, ``{?F.zc1}``)."""
    rx = re.compile(rf"(?<![A-Za-z0-9_.']){re.escape(name)}\.")
    return any(rx.search(line) for line in lines)


# ---------------------------------------------------------------- what goes to the page (§4.4)


def _box(pts: Iterable[Sequence[float]]) -> tuple[list[float], list[float]] | None:
    pts = list(pts)
    if not pts:
        return None
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    return lo, hi


def _inside(p: Sequence[float], box: tuple[list[float], list[float]]) -> bool:
    lo, hi = box
    span = max(h - l for l, h in zip(lo, hi)) or 1.0
    for i in range(3):
        c, half = (lo[i] + hi[i]) / 2, (hi[i] - lo[i]) / 2
        half = max(half, span * 0.05)  # a flat box (all points in one plane) still has some room
        if abs(p[i] - c) > half * GROW + 1e-9:
            return False
    return True


def live_figs(compiled: Any, base: Mapping[str, KernelResult], on: str | None,
              new: bool) -> tuple[list[LiveFig], list[str]]:
    """The ``live.fig`` messages of a drawing that compiled (``compiled``: the toolchain's ``Compiled``) and the
    diagnostics for the model when it may not be sent (then the list of figures is empty)."""
    from boardscript.parser import LIVE_NEW

    figs: list[LiveFig] = []
    if on is not None:
        old, now = base.get(on), compiled.kernel.get(on)
        if old is None or now is None:
            return [], [f"图「{on}」没有求出来，画不上去"]
        changed = "新加的东西改变了原图（范围变了），请改成另画一张图 Y"
        o, n = old.fig, now.fig
        if any(n.pts.get(k) != v for k, v in o.pts.items()):
            return [], [changed]
        if any(now.facts.get(k) != v for k, v in old.facts.items()) or \
                any(now.proofs.get(k) != v for k, v in old.proofs.items()):
            return [], [changed]
        new_pts = {k: v for k, v in n.pts.items() if k not in o.pts}
        if o.kind == "solid3d":
            box = _box(o.pts.values())
            if box is not None and any(not _inside(v, box) for v in new_pts.values()):
                return [], ["新点在图外面，换一个点或另画一张"]
            segs = {k: v for k, v in n.segs.items() if k not in o.segs}
            figs.append(LiveFig(t="live.fig", name=on, add=SolidAdd(kind="solid3d", pts=new_pts, segs=segs)))
        elif o.kind == "plane2d":
            if (o.w, o.h, o.scale, o.window) != (n.w, n.h, n.scale, n.window) or \
                    any(n.items.get(k) != v for k, v in o.items.items()):
                return [], [changed]
            items = {k: v for k, v in n.items.items() if k not in o.items}
            figs.append(LiveFig(t="live.fig", name=on, add=PlaneAdd(kind="plane2d", pts=new_pts, items=items)))
        else:
            return [], [f"图「{on}」是 {o.kind}，现场回答只能在 solid3d、plane2d 的图上接着画"]
    if new:
        y = compiled.lesson.figs.get(LIVE_NEW)
        if y is None:
            return [], [f"另画的图 {LIVE_NEW} 没有求出来"]
        figs.append(LiveFig(t="live.fig", name=LIVE_NEW, fig=y))
    return figs, []


def poll_problems(figs: Sequence[LiveFig], pending: Sequence[Poll]) -> list[str]:
    """§5.4: a label of a figure to send states the answer of a poll the student has not finished."""
    from boardscript.poll import labels_state

    if not pending:
        return []
    for f in figs:
        body = (f.fig or f.add).model_dump(mode="json")  # type: ignore[union-attr]
        if labels_state(body, pending):
            return ["图上写出了小题的答案；现在只能给思路，不能把答案画出来或标出来"]
    return []


__all__ = ["DRAW_BUDGET_S", "DRAW_KINDS", "DRAW_REASONS", "LIVE_MODE_V4", "can_draw_new", "cites", "drawable",
           "drawsheet", "has_round", "header", "live_figs", "poll_problems", "rules_v4", "targets"]
