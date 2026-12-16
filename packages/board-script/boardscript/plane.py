"""plane2d in the compiler (v0.8; docs/V05-ARCH.md §2.3 精确平面构图, §9.4 WP8-D; handoff docs/handoff/V08-0.md §4,
docs/handoff/V08-D.md).

``compiler.py`` calls exactly these four functions for a figure of kind ``plane2d`` (plus, v1.1, the two ``flat`` hooks
below) and nothing else of this module; their signatures are the contract (WP8-0), the bodies are WP8-D's:

* ``check_scene(c, fb)``      rule 1 inside the fig block: names defined before use, and what each argument of a
                               constructor, shape, measure and relation must be (``PLANE_SIGS``)
* ``rule2_numbers(scene)``     the numbers rule 2 checks against the problem text, per model line
* ``entity(c, fig, ref, line)`` the entity string of ``show`` / ``pulse`` / ``meas`` (rule 1 on the presentation layer)
* ``meas_entities(c, fig, act, ents)`` which entities ``meas`` may write a value at
* ``flat_pts(c, flat, line)``  v1.1 (WP11-2, docs/V11-ARCH.md §3.4): rule 1 of a ``flat`` line against the solid
* ``flat_fold(c, sc)``         v1.1: the scene with ``flat.coords`` / ``flat.given`` filled for the kernel

Relation marks (``mark P.rt(A,H,B)``, ``ang``, ``eq``, ``par``) are not here: the compiler checks them with the
solid3d code (``_Compiler._rel``), which asks ``KernelPort.holds`` for ``perp(HA, HB)``, ``parallel(AB, CD)`` and
``eq(len(A,B), len(C,D))``; the plane kernel (WP8-C, ``kernel/plane.py``) answers those three forms.

What is the kernel's, not this module's: whether a construction exists (two parallel lines do not meet, a point
inside a circle has no tangent), whether ``angle … right`` really is right, and every value. This module only
checks what can be seen in the text: names, the kind of each argument and the named arguments.

``c`` is the running ``boardscript.compiler._Compiler`` (``c.err(line, rule, msg)``, ``c.warn``, ``c._not_ent``);
``fig`` is its ``_Fig`` (``fig.block.scene`` the ``PlaneScene``, ``fig.result.fig`` the kernel's ``PlaneFig``).
Messages are Chinese, for the script author (or the repair prompt).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterable

from contracts import Call, FlatDecl, PlaneScene

from . import net as nets
from .nodes import Action, FigBlock, Ref
from .parser import FACT_REF_RE, FUNC_FNS, IDENT_RE, NAME_RE, POINT_RE, split_points

if TYPE_CHECKING:  # pragma: no cover
    from .compiler import _Compiler, _Fig

PLANE_ENTS = "点名、线段（两个点名连写）、多边形 / 圆 / 曲线 / 角的名字、axes、all"
_NUM = re.compile(r"(?<![A-Za-z_\d.])\d+(?:\.\d+)?")  # a number of a scalar expression (not the 1 of c1 or A1)
_FREE = frozenset({"0", "1"})  # structure, not data: (0, 0), t=1, x^2/4 + y^2 - 1
_LEAVES = frozenset({"pi", "e"})  # names a scalar expression may use besides earlier asks and FUNC_FNS
_PICKERS = ("pick", "other", "near")  # choose one of two intersection / tangent points
_DATA_KW = frozenset({"t", "r"})  # named values that are data (rule 2); pick=2 is a choice, other= / near= points

# Argument kinds of the plane2d calls (rule 1), one string per accepted form, one letter per argument; a trailing
# ``+`` repeats the letter before it (``PPP+`` = three or more points). The forms are the ones the plane kernel
# (WP8-C, ``kernel/plane.py``) evaluates; the kernel stays the judge of meaning, this table only gives the script
# author the mistake early, with the line number, in words.
#   P point   L line through two named points (``AB``; the segment need not be drawn)   C circle   K circle or curve
#   A angle item (``angle th …``)   R polygon: three or more point names in one run (``ABC``)   N number: a scalar
#   expression over numbers, ``pi``, ``e``, ``sqrt exp ln sin cos tan abs``, earlier asks and segment names (their
#   lengths)   V a value: N, L (its length) or A (its size)   S points: a point name or a run of them
PLANE_SIGS: dict[str, tuple[str, ...]] = {
    # constructors (let)
    "mid": ("PP", "L"), "foot": ("PL",), "meet": ("LL", "LK", "KL", "CC"), "divide": ("PP", "PPN"),
    "touch": ("CP",),
    # shapes (circ)
    "circle": ("PP", "P", "PPP"),
    # measures (ask)
    "len": ("L", "PP"), "ang": ("PPP", "A"), "dist": ("PP", "PL", "LP", "LL"), "area": ("R", "PPP+", "C"),
    "slope": ("L",), "radius": ("C",), "xof": ("P",), "yof": ("P",),
    "cos": ("A", "N"), "sin": ("A", "N"), "tan": ("A", "N"), "val": ("N",),
    # relations (prove)
    "perp": ("LL",), "parallel": ("LL",), "eq": ("VV",), "collinear": ("S+",), "concyclic": ("S+",),
    "on": ("PL", "PK", "LP", "KP"), "tangent": ("LC", "CL", "CC"),
}
_AT_LEAST = {"collinear": 3, "concyclic": 4}  # points in all, runs counted point by point
_KIND_ZH = {"P": "点", "L": "直线（两个点名连写，如 AB）", "C": "圆", "K": "圆或曲线", "A": "角（angle 的名字）",
            "R": "多边形（三个以上点名连写，如 ABC）", "N": "数", "V": "数、线段或角", "S": "点"}
_LETTER = {"V": {"N", "L", "A"}, "S": {"P", "L", "R"}}  # letters that stand for a choice of kinds
_AXES_ONLY = {"xof": "横坐标", "yof": "纵坐标", "slope": "斜率"}  # without axes the coordinates are layout, not data


def sig_text(fn: str) -> str:
    """The accepted forms of ``fn`` in words, for messages and the handoff: ``foot(点, 直线)``."""
    def one(form: str) -> str:
        more = form.endswith("+")
        letters = form.rstrip("+")
        words = [_KIND_ZH[k].split("（")[0] for k in letters]
        return f"{fn}({', '.join(words)}{', …' if more else ''})"
    return " 或 ".join(one(f) for f in PLANE_SIGS[fn])


def _fits(form: str, kinds: list[set[str]]) -> bool:
    letters = form.rstrip("+")
    if form.endswith("+"):
        if len(kinds) < len(letters):
            return False
        letters += letters[-1] * (len(kinds) - len(letters))
    return len(letters) == len(kinds) and all(ks & _LETTER.get(k, {k}) for k, ks in zip(letters, kinds))


class _Names:
    """What is defined so far in a ``fig P plane2d`` block, statement by statement in source order."""

    def __init__(self, c: "_Compiler", axes: bool):
        self.c, self.axes = c, axes
        self.pts: set[str] = set()
        self.circles: set[str] = set()
        self.curves: set[str] = set()
        self.angles: set[str] = set()
        self.polys: set[str] = set()
        self.asks: set[str] = set()
        self.proves: set[str] = set()

    def need_pts(self, names: Iterable[str], line: int) -> bool:
        ok = True
        for p in names:
            if p not in self.pts:
                self.c.err(line, 1, f"点 {p} 还没有定义（先写 pt 或 let 行）")
                ok = False
        return ok

    def scalar(self, text: str, line: int, extra: frozenset[str] = frozenset()) -> bool:
        """A scalar expression: numbers, pi, e, the functions of a function body, earlier asks (and ``extra``)."""
        ok = True
        for ident in dict.fromkeys(IDENT_RE.findall(text)):
            if ident in self.asks or ident in _LEAVES or ident in FUNC_FNS or ident in extra:
                continue
            run = split_points(ident)
            if run is not None and len(run) == 2 and run[0] != run[1] and all(p in self.pts for p in run):
                continue  # a segment name in a scalar is its length (as the kernel reads it)
            ok = False
            if POINT_RE.fullmatch(ident) or run:
                self.c.err(line, 1, f"「{text}」这里要一个数，{ident} 不是一条已有两点的线段（点名不能当数）")
            elif ident in self.proves:
                self.c.err(line, 1, f"{ident} 是关系（prove），不是数，不能写在算式里")
            elif ident in self.circles | self.curves | self.angles:
                self.c.err(line, 1, f"{ident} 是图里的{self.what(ident)}，不是数；要它的量先写 ask")
            else:
                self.c.err(line, 1, f"名字 {ident} 还没有定义")
        return ok

    def what(self, name: str) -> str:
        return "圆" if name in self.circles else "曲线" if name in self.curves else "角" if name in self.angles else "名字"

    def kinds(self, arg: str, line: int) -> set[str] | None:
        """The kinds ``arg`` can stand for, or None after reporting an undefined name."""
        if POINT_RE.fullmatch(arg):
            return {"P"} if self.need_pts([arg], line) else None
        run = split_points(arg)
        if run is not None:
            if not self.need_pts(dict.fromkeys(run), line):
                return None
            if len(set(run)) != len(run):
                self.c.err(line, 1, f"{arg} 里有重复的点名")
                return None
            return {"L"} if len(run) == 2 else {"R"}
        if NAME_RE.fullmatch(arg) and arg not in _LEAVES and arg not in self.asks:
            if arg in self.circles:
                return {"C", "K"}
            if arg in self.curves:
                return {"K"}
            if arg in self.angles:
                return {"A"}
            if arg in self.proves:
                self.c.err(line, 1, f"{arg} 是关系（prove），不能当参数")
                return None
            self.c.err(line, 1, f"名字 {arg} 还没有定义（圆写 circ、曲线写 curve、角写 angle、数写 ask）")
            return None
        return {"N"} if self.scalar(arg, line) else None

    def call(self, call: Call, line: int, what: str) -> list[set[str]] | None:
        """Rule 1 for one call: every argument defined, and the arguments one of ``PLANE_SIGS[fn]``."""
        kinds = [self.kinds(a, line) for a in call.args]
        if any(k is None for k in kinds):
            return None
        ks: list[set[str]] = kinds  # type: ignore[assignment]
        need = _AT_LEAST.get(call.fn, 0)
        count = sum(len(split_points(a) or [a]) for a in call.args)
        if not any(_fits(form, ks) for form in PLANE_SIGS[call.fn]) or count < need:
            more = f"（一共至少 {need} 个点）" if need else ""
            self.c.err(line, 1, f"{what} 的「{call.fn}({', '.join(call.args)})」参数不对：要写成 {sig_text(call.fn)}{more}")
            return None
        return ks

    def pickers(self, call: Call, line: int, two: bool) -> None:
        """``pick=1|2`` / ``other=P`` / ``near=Q``: none for two lines; at most one otherwise (a tangent line meets
        its circle once, so whether one is needed is the kernel's: it refuses two candidates without a keyword)."""
        given = [k for k in _PICKERS if k in call.kw]
        if not two:
            if given:
                self.c.err(line, 1, f"两条直线只有一个交点，{call.fn}(…) 不写 {' / '.join(f'{k}=' for k in given)}")
            return
        if len(given) > 1:
            self.c.err(line, 1, f"{call.fn}(…) 的 pick=、other=、near= 只能写一个（现在写了 {'、'.join(given)}）")
            return
        if not given:
            return
        key = given[0]
        val = call.kw[key]
        if key == "pick" and val not in ("1", "2"):
            self.c.err(line, 1, f"pick= 只能是 1 或 2（两个点按先 x 后 y 排序），而不是「{val}」")
        elif key != "pick":
            if not POINT_RE.fullmatch(val):
                self.c.err(line, 1, f"{key}= 后面是一个点名，而不是「{val}」")
            else:
                self.need_pts([val], line)


def check_scene(c: "_Compiler", fb: FigBlock) -> None:
    """Rule 1 inside a ``fig P plane2d`` block, in source order: a point (free ``pt`` or built ``let``), a circle,
    curve, angle, ask or prove exists from its line on; every argument is defined and of the kind its call takes
    (``PLANE_SIGS``); the named arguments of ``meet`` / ``touch`` / ``divide`` / ``circle`` are complete; coordinates,
    ``xof`` / ``yof`` / ``slope`` and curves need ``axes``; a ``check`` names an ask. Whether the construction exists
    and every value are the kernel's (it reports with the line number)."""
    sc: PlaneScene = fb.scene  # type: ignore[assignment]
    n = _Names(c, sc.axes)
    stmts: list[tuple[int, int, str, object]] = [(d.line, 0, "pt", d) for d in sc.pts] \
        + [(d.line, 1, "let", d) for d in sc.lets] + [(d.line, 2, "item", d) for d in sc.items] \
        + [(d.line, 3, "ask", d) for d in sc.asks] + [(d.line, 4, "prove", d) for d in sc.proves] \
        + [(d.line, 5, "check", d) for d in sc.checks]
    drawn: dict[frozenset[str], str] = {}  # segment / line / polygon edge -> what draws it
    if sc.net is not None:
        stmts.append((sc.net.line, -1, "net", sc.net))
        if sc.pts:
            c.err(sc.pts[0].line, 1, "有 net 的图不再写 pt：展开图的点由立体的面算出（要别的点用 let 构造）")
    if sc.flat is not None:  # v1.1: flat_pts has checked the points against the solid
        stmts.append((sc.flat.line, -1, "flat", sc.flat))
    for line, _, what, d in sorted(stmts, key=lambda s: (s[0], s[1])):
        if what == "flat":
            n.pts.update([*d.poly, *d.extra])
            n.polys.add("".join(d.poly))
            for a, b in zip(d.poly, d.poly[1:] + d.poly[:1]):
                drawn.setdefault(frozenset((a, b)), f"flat 的多边形 {''.join(d.poly)}")
            continue
        if what == "net" and d.cut:  # 2026-12: the lateral surface of a cylinder / cone / frustum
            got = side_net(c, d, line)
            if got is None:
                n.pts.update(p + "'" * k for p in d.cut for k in range((d.laps or 1) + 1))
                continue
            names, outline, arcs = got
            n.pts.update(names)
            n.polys.add("".join(outline))
            for i, (a, b) in enumerate(zip(outline, outline[1:] + outline[:1])):
                if i not in arcs:
                    drawn.setdefault(frozenset((a, b)), f"展开图的边 {a}{b}")
            continue
        if what == "net":
            faces = net_faces(c, d, line)
            if faces is None:
                try:  # keep going without cascading "undefined point"
                    n.pts.update(nets.points(d.faces))
                except (StopIteration, ValueError, IndexError):
                    n.pts.update(p + q for f in d.faces for p in f for q in ("", "'"))
                continue
            for row in nets.names(faces):
                n.pts.update(row)
                n.polys.add("".join(row))
                for a, b in zip(row, row[1:] + row[:1]):
                    drawn.setdefault(frozenset((a, b)), f"展开图的面 {''.join(row)}")
        elif what == "pt":
            n.scalar(d.at[0], line)
            n.scalar(d.at[1], line)
            n.pts.add(d.name)
        elif what == "let":
            _let(n, d.expr, line)
            n.pts.add(d.name)
        elif what == "item":
            _item(n, d, line, drawn)
        elif what == "ask":
            if n.call(d.expr, line, f"ask {d.name}") is not None and d.expr.fn in _AXES_ONLY and not sc.axes:
                c.err(line, 1, f"{d.expr.fn}(…) 求的是{_AXES_ONLY[d.expr.fn]}，只用于带 axes 的图；"
                               "没有坐标轴时坐标只是版面位置")
            n.asks.add(d.name)
        elif what == "prove":
            n.call(d.expr, line, f"prove {d.name}")
            n.proves.add(d.name)
        else:
            if d.name not in n.asks:
                c.err(line, 1, f"check 的对象 {d.name} 不是一个 ask")
            n.scalar(d.expr, line)


def _net_solid(c: "_Compiler", net, line: int, verb: str = "net"):
    """The solid figure a ``net`` (or v1.1 ``flat``: ``verb``) line lays flat, or None after reporting (rule 1: above
    this block, a solid3d)."""
    fig = c.figs.get(net.solid)
    drawing, does = ("展开图", "展开") if verb == "net" else ("摊平的图", "摊平")
    if fig is None:
        what = f"还没有定义（立体图要写在{drawing}上面）" if net.solid not in c.broken else "有错，先改好它"
        c.err(line, 1, f"{verb} 的立体图「{net.solid}」{what}")
        return None
    if fig.kind != "solid3d":
        c.err(line, 1, f"{verb} {does}的是立体图（solid3d），图「{net.solid}」是 {fig.kind}")
        return None
    return fig


def _net_given(c: "_Compiler", net, fig, used: set[str], line: int, example: str, what: str = "这几个面",
               verb: str = "net") -> bool:
    """The ``name=value`` of a ``net`` (or v1.1 ``flat``: ``verb``) line: params of the solid, every param ``used``
    given, facts ``W.x`` exist."""
    params = {p.name for p in getattr(fig.block.scene, "params", [])}
    drawing = "展开图" if verb == "net" else "摊平的图"
    ok = True
    for key in net.given:
        if key not in params:
            c.err(line, 1, f"{verb} {net.solid}：立体图「{net.solid}」没有参数 {key}"
                           + (f"（它的参数：{'、'.join(sorted(params))}）" if params else "（它没有 param）"))
            ok = False
    for key in sorted((used & params) - set(net.given)):
        c.err(line, 1, f"{verb} {net.solid}：立体图的参数 {key} 决定{what}的形状，{drawing}要给出它的值，"
                       f"如 {verb} {net.solid} {example} {key}=…（可以写 calc 的事实，如 {key}=W.x）")
        ok = False
    for key, val in net.given.items():
        if FACT_REF_RE.fullmatch(val):
            head, _, name = val.partition(".")
            src = c.figs.get(head)
            if src is None or name not in src.result.facts:
                c.err(line, 1, f"{verb} 的参数 {key}={val}：{'图「' + head + '」不存在' if src is None else f'图 {head} 里没有事实 {name}'}"
                               f"（要写在{drawing}上面的图里）")
                ok = False
            elif src.result.facts[name].float is None:
                c.err(line, 1, f"{verb} 的参数 {key}={val} 不是一个数")
                ok = False
    return ok


def flat_pts(c: "_Compiler", flat: FlatDecl, line: int) -> list[str] | None:
    """Rule 1 of a ``flat F BDE [O …] [h=…]`` line (v1.1, docs/V11-ARCH.md §3.4, §4.3; the compiler calls it before
    ``check_scene``): F is a solid3d above this block, every point is one of F's, the polygon's vertices are not all on
    one line and lie in one plane, every single point lies in that plane (the kernel judges both on F's exact
    coordinates, ``KernelPort.holds`` ``collinear`` / ``coplanar``), and every param F's coordinates of these points
    use is given a value (as for ``net``). Returns the points (polygon, then the single points) or None after
    reporting; the first kind of mistake found is the only one reported."""
    fig = _net_solid(c, flat, line, "flat")
    if fig is None:
        return None
    pts = [*flat.poly, *flat.extra]
    run = "".join(flat.poly)
    missing = [p for p in pts if p not in fig.result.pts_exact]
    if missing:
        c.err(line, 1, f"flat {flat.solid}：立体图「{flat.solid}」里没有点 {'、'.join(missing)}"
                       "（要先在立体图上画出来，如在 % on 块里 let）")
        return None

    def verdict(fn: str, args: list[str]) -> bool | None:
        try:
            return c.kernel.holds(fig.block.scene, Call(fn=fn, args=args))
        except Exception:  # noqa: BLE001 - KernelError lives in the kernel package; undecided
            return None

    line_ = verdict("collinear", list(flat.poly))
    if line_ is not False:
        c.err(line, 1, f"flat {flat.solid}：{run} 的点{'都在一条直线上' if line_ else '证不出不在一条直线上'}，"
                       "摊不成多边形")
        return None
    if len(flat.poly) > 3:
        same = verdict("coplanar", list(flat.poly))
        if same is not True:
            c.err(line, 1, f"flat {flat.solid}：多边形 {run} 的顶点{'不在' if same is False else '证不出在'}同一个平面上"
                           "（截面、某个面的顶点才能摊平）")
            return None
    off = [(p, verdict("coplanar", [*flat.poly, p])) for p in flat.extra]
    off = [(p, v) for p, v in off if v is not True]
    if off:
        for p, v in off:
            c.err(line, 1, f"flat {flat.solid}：点 {p} {'不在' if v is False else '证不出在'}平面 {run} 上，"
                           "摊平的图只能画这个平面上的点")
        return None
    used = {name for p in pts for x in fig.result.pts_exact[p] for name in IDENT_RE.findall(x)}
    if not _net_given(c, flat, fig, used, line, run, "这个多边形", "flat"):
        return None
    return pts


def flat_fold(c: "_Compiler", sc: PlaneScene) -> PlaneScene:
    """``flat F BDE O h=…`` → the scene the kernel reads (v1.1; ``flat_pts`` has checked it): ``coords`` the solid's
    exact coordinates of every point of the line, ``given`` every param value as an exact expression (a fact ``W.x``
    folded to its value, which counts as a use for rule 6), as ``compiler._fold_net`` does for ``net``."""
    flat = sc.flat
    solid = c.figs[flat.solid]
    given = {}
    for key, val in flat.given.items():
        if FACT_REF_RE.fullmatch(val):
            head, _, name = val.partition(".")
            c.figs[head].used.add(name)
            val = c.figs[head].result.facts[name].exact
        given[key] = val
    coords = {v: tuple(solid.result.pts_exact[v]) for v in [*flat.poly, *flat.extra]}
    return sc.model_copy(update={"flat": flat.model_copy(update={"given": given, "coords": coords})})


def side_net(c: "_Compiler", net, line: int) -> tuple[list[str], list[str], list[int]] | None:
    """Rule 1 of ``net F side PA [laps=2]`` (2026-12): F is a cylinder, cone or frustum above this block, PA is one of
    its generatrices (apex to a base rim point; a base rim point to the top rim point at the same angle), every param
    the solid uses is given. Returns (the 2D names, the outline corners, the arc pieces) or None after reporting."""
    fig = _net_solid(c, net, line)
    if fig is None:
        return None
    body = fig.result.fig.round
    if body is None:
        c.err(line, 1, f"net {net.solid} side … 只用于圆柱、圆锥、圆台；多面体写面的链，如 net {net.solid} <面> <面>")
        return None
    cut, why = nets.side_cut(body, fig.result.fig.pts, net.cut)
    if why:
        c.err(line, 1, f"net {net.solid} side {''.join(net.cut)}：{why}")
        return None
    used = {name for x in fig.result.pts_exact.values() for c_ in x for name in IDENT_RE.findall(c_)}
    if not _net_given(c, net, fig, used, line, f"side {''.join(net.cut)}", "侧面"):
        return None
    laps = net.laps or 1
    outline, arcs = nets.side_outline(body.kind, cut, laps)
    return nets.side_names(body, fig.result.fig.pts, cut, laps), outline, arcs


def net_faces(c: "_Compiler", net, line: int) -> list[list[str]] | None:
    """Rule 1 of a ``net`` line: the solid figure exists above this block and is a solid3d, the faces are faces of it
    and form a chain (``net.chain``), every param the solid declares and the faces' coordinates use is given a value,
    and a value written as ``W.x`` is a fact of an earlier figure. Returns the chain (faces in the solid's vertex
    order) or None after reporting."""
    fig = _net_solid(c, net, line)
    if fig is None:
        return None
    if fig.result.fig.round is not None:
        c.err(line, 1, f"net {net.solid}：圆柱、圆锥、圆台的侧面展开写 net {net.solid} side <剪开的母线>，如 net {net.solid} side PA")
        return None
    faces, why = nets.chain(fig.result.fig.faces, net.faces)
    if why:
        c.err(line, 1, f"net {net.solid}：{why}")
        return None
    used = {name for f in faces for v in f for x in fig.result.pts_exact.get(v, ()) for name in IDENT_RE.findall(x)}
    ok = _net_given(c, net, fig, used, line, " ".join("".join(f) for f in net.faces))
    return faces if ok else None


def _let(n: _Names, call: Call, line: int) -> None:
    ks = n.call(call, line, "let")
    if ks is None:
        return
    if call.fn == "mid" and len(call.args) == 2 and call.args[0] == call.args[1]:
        n.c.err(line, 1, f"mid({call.args[0]}, {call.args[1]}) 的两个点相同")
    elif call.fn == "meet":
        lines = "L" in ks[0] and "L" in ks[1]
        n.pickers(call, line, two=not lines)
        a, b = call.args
        if a == b or (lines and set(split_points(a) or []) == set(split_points(b) or [])):
            n.c.err(line, 1, f"meet({a}, {b}) 是同一条线（或同一个圆），没有交点")
    elif call.fn == "touch":
        n.pickers(call, line, two=True)
    elif call.fn == "divide":
        if len(call.args) == 3 and "t" in call.kw:
            n.c.err(line, 1, f"divide(…) 的位置写一次：divide(A, B; t=1/3) 或 divide(A, B, 1/3)")
        elif len(call.args) == 2 and "t" not in call.kw:
            n.c.err(line, 1, f"divide({', '.join(call.args)}) 要写分点的位置 t=，如 divide(A, B; t=1/3)")
        elif "t" in call.kw:
            n.scalar(call.kw["t"], line)
        if call.args[0] == call.args[1]:
            n.c.err(line, 1, f"divide({call.args[0]}, {call.args[1]}) 的两个点相同")


def _item(n: _Names, d, line: int, drawn: dict[frozenset[str], str]) -> None:
    if d.kind == "circ":
        call: Call = d.expr
        if n.call(call, line, f"circ {d.name}") is not None:
            if len(set(call.args)) != len(call.args):
                n.c.err(line, 1, f"circle({', '.join(call.args)}) 里有相同的点")
            if "r" in call.kw:
                n.scalar(call.kw["r"], line)
        n.circles.add(d.name)
        return
    if d.kind == "curve":
        if not n.axes:
            n.c.err(line, 1, f"curve {d.name} 是 x、y 的方程，要先写 axes（没有坐标轴时坐标只是版面位置）")
        n.scalar(d.expr.args[0], line, extra=frozenset({"x", "y"}))
        n.curves.add(d.name)
        return
    if not n.need_pts(dict.fromkeys(d.pts), line):
        if d.kind == "angle":
            n.angles.add(d.name)
        return
    if d.kind == "angle":
        p, v, q = d.pts
        if len({p, v, q}) != 3:
            n.c.err(line, 1, f"angle {d.name} 的三个点必须互不相同（角在中间那个点 {v}）")
        n.angles.add(d.name)
        return
    if d.kind == "line":  # a whole line may run along a drawn segment (a side extended): never a duplicate
        return
    # the same segment twice (seg AB and seg BA, or a seg on a polygon edge) is an error, not a warning:
    # ``compiler._model_ok`` counts every diagnostic of the block, so a warning here would drop the figure
    pairs = [d.pts] if d.kind == "seg" else list(zip(d.pts, d.pts[1:] + d.pts[:1]))
    for a, b in pairs:
        key = frozenset((a, b))
        if key in drawn:
            n.c.err(line, 1, f"线段 {a}{b} 已经由 {drawn[key]} 画出，同一条线段只画一次")
        else:
            drawn[key] = f"seg {d.name}" if d.kind == "seg" else f"多边形 {d.name}"
    if d.kind == "poly":
        n.polys.add(d.name)


def rule2_numbers(scene: PlaneScene) -> list[tuple[int, str, set[str]]]:
    """``(line, what, numbers)`` for every model line whose numbers must be in the problem text (rule 2; checked in
    both tiers, like the constants of a calc block):

    * with ``axes`` the figure is analytic geometry: the coordinates of free points and the equation of a curve are
      the problem's data;
    * without ``axes`` the coordinates are layout (never shown, never read: ``xof`` / ``yof`` / ``slope`` need axes),
      so they are not checked; what the problem says about lengths is pinned by ``check`` lines instead;
    * ``t=`` (or the third argument) of ``divide`` and ``r=`` of ``circle`` always count; ``pick=`` is a choice, ``other=`` / ``near=`` points;
    * 0 and 1 are free."""
    out: list[tuple[int, str, set[str]]] = []
    if scene.axes:
        out += [(d.line, "pt 行", set(_NUM.findall(" ".join(d.at))) - _FREE) for d in scene.pts]
        out += [(i.line, "curve 行", set(_NUM.findall(i.expr.args[0])) - _FREE) for i in scene.items
                if i.kind == "curve" and i.expr is not None]
    if scene.net is not None:
        vals = [v for v in scene.net.given.values() if not FACT_REF_RE.fullmatch(v)]
        out.append((scene.net.line, "net 的参数", set(_NUM.findall(" ".join(vals))) - _FREE))
    if scene.flat is not None:  # v1.1: like net
        vals = [v for v in scene.flat.given.values() if not FACT_REF_RE.fullmatch(v)]
        out.append((scene.flat.line, "flat 的参数", set(_NUM.findall(" ".join(vals))) - _FREE))
    for d in [*scene.lets, *(i for i in scene.items if i.kind == "circ" and i.expr is not None)]:
        call = d.expr
        data = [v for k, v in call.kw.items() if k in _DATA_KW] + (call.args[2:] if call.fn == "divide" else [])
        out.append((d.line, f"{call.fn}(…) 的参数", set(_NUM.findall(" ".join(data))) - _FREE))
    return [row for row in out if row[2]]


def _same_poly(a: list[str], b: list[str]) -> bool:
    """The same closed polygon: ``b`` is a rotation of ``a``, forwards or backwards."""
    if len(a) != len(b) or set(a) != set(b):
        return False
    k = b.index(a[0])
    fwd = b[k:] + b[:k]
    back = list(reversed(b))
    k2 = back.index(a[0])
    return fwd == a or back[k2:] + back[:k2] == a


def entity(c: "_Compiler", fig: "_Fig", ref: Ref, line: int) -> str | None:
    """The entity string ``ref`` stands for (contracts/lesson.py module doc, plane2d), or None after reporting it:
    a point, an item by name (``c1``, ``th``, ``ABC``, ``AH``), a segment or line written backwards (``HA`` → ``AH``),
    a polygon written from another vertex or backwards (``CAB`` → ``ABC``), an edge of a polygon (``AB`` as written),
    ``axes`` (with axes), ``all``. A segment between two points that nothing draws is an error: the presentation layer
    cannot add entities."""
    f = fig.result.fig
    name = ref.path[0] if len(ref.path) == 1 and ref.args is None else ""
    if name == "all" or name in f.pts or name in f.items or (name == "axes" and f.axes):
        return name
    run = split_points(name) if name else None
    if run and all(p in f.pts for p in run):
        for key, item in f.items.items():
            if len(run) == 2 and item.kind in ("seg", "line") and item.pts == run[::-1]:
                return key
            if len(run) >= 3 and item.kind in ("poly", "sector") and _same_poly(item.pts, run):
                return key
        if len(run) == 2:
            for item in f.items.values():
                if item.kind in ("poly", "sector") and _is_edge(item.pts, run, item.arcs or ()):
                    return name
            c.err(line, 1, f"线段 {name} 不是图 {ref.head} 里画出的线段（seg、line 或多边形的边）；呈现层不能新增实体")
            return None
        if len(run) >= 3:
            c.err(line, 1, f"多边形 {name} 不是图 {ref.head} 里画出的（tri / poly）；呈现层不能新增实体")
            return None
    if name and name == "axes":
        c.err(line, 1, f"图 {ref.head} 没有坐标轴（模型层没写 axes）")
        return None
    c._not_ent(fig, ref, line, PLANE_ENTS)
    return None


def meas_entities(c: "_Compiler", fig: "_Fig", act: Action, ents: list[str | None]) -> list[str | None]:
    """Which entities ``meas`` may write a value at: a point (beside its name), a segment (``seg`` / ``line`` item or
    a polygon edge, at its middle) or an angle item (on its bisector). A polygon, circle, curve, ``axes`` or ``all``
    is reported and replaced by None (the op is then dropped)."""
    f = fig.result.fig
    out: list[str | None] = []
    for ent in ents:
        ok = ent is None or ent in f.pts or (ent in f.items and f.items[ent].kind in ("seg", "line", "angle")) \
            or (ent not in f.items and len(split_points(ent) or []) == 2)
        if not ok:
            c.err(act.line, None, f"平面构图上 meas 只能标在点、线段或角旁边，{act.refs[0].head}.{ent} 不行")
        out.append(ent if ok else None)
    return out


def _is_edge(poly: list[str], pair: list[str], arcs: Iterable[int] = ()) -> bool:
    """A straight edge of a polygon (or of a sector, whose arc pieces are not segments)."""
    skip = set(arcs)
    edges = {frozenset((a, b)) for i, (a, b) in enumerate(zip(poly, poly[1:] + poly[:1])) if i not in skip}
    return frozenset(pair) in edges
