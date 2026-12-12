"""plane2d in the compiler (WP8-D; docs/V05-ARCH.md §2.3, §9.4; handoff docs/handoff/V08-D.md): rule 1 inside the
block with the argument kinds of ``boardscript.plane.PLANE_SIGS``, rule 2 for coordinates and named values, the
entities of ``show`` / ``pulse`` / ``meas``, and the demo lesson ``fixtures/scripts/p10.bs`` compiled end to end.

The plane kernel is WP8-C's and is built in parallel, so the compile tests here use ``GeoKernel``: a small exact
reference for the constructions p10 needs (free points, ``foot`` / ``mid`` / ``divide`` / line–line ``meet``,
``circle(A, B, C)``, the measures and the three relation forms the compiler sends), laid out by the contract's rules.
It is a test double, not a second kernel: when ``kernel/plane.py`` lands, ``fixtures/tools/build_golden_v08.py``
builds the p10 golden with the real one."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest
import sympy as sp

from contracts import Call, KernelResult, PlaneFig

from boardscript import ScriptError, bake, compile, compile_detailed, parse
from boardscript.plane import PLANE_SIGS, rule2_numbers, sig_text

ROOT = Path(__file__).resolve().parents[3]


# ------------------------------------------------------------------ the reference double


def _pts_of(arg: str) -> list[str]:
    import re
    return re.findall(r"[A-Z]\d*", arg)


class GeoKernel:
    """Exact plane constructions for the tests (SymPy), other kinds by the real kernel. Layout as the contract says
    (one quantised scale into 520 × 360, coordinates to 0.1); a point's name goes on the side, among the 8, farthest
    from the drawn lines and other points (ties in the order n ne e se s sw w nw)."""

    SIDES = {"n": (0, 1), "ne": (1, 1), "e": (1, 0), "se": (1, -1), "s": (0, -1), "sw": (-1, -1), "w": (-1, 0),
             "nw": (-1, 1)}

    def __init__(self):
        from kernel.engine import Kernel

        self.real = Kernel()
        self.calls: list[str] = []

    # --- geometry
    @staticmethod
    def _line(P, arg):
        a, b = _pts_of(arg)
        return P[a], P[b]

    def _solve(self, scene):
        P: dict[str, tuple[sp.Expr, sp.Expr]] = {}
        circles: dict[str, tuple[tuple[sp.Expr, sp.Expr], sp.Expr]] = {}
        for d in scene.pts:
            P[d.name] = (sp.nsimplify(d.at[0]), sp.nsimplify(d.at[1]))
        decls = sorted([*scene.lets, *scene.items], key=lambda d: d.line)
        for d in decls:
            call = d.expr
            if call is None:
                continue
            if hasattr(d, "kind") and d.kind == "circ":
                a = [P[x] for x in call.args]
                if len(a) == 3:
                    (x1, y1), (x2, y2), (x3, y3) = a
                    ox, oy = sp.symbols("ox oy")
                    sol = sp.solve([(ox - x1) ** 2 + (oy - y1) ** 2 - (ox - x2) ** 2 - (oy - y2) ** 2,
                                    (ox - x1) ** 2 + (oy - y1) ** 2 - (ox - x3) ** 2 - (oy - y3) ** 2], [ox, oy])
                    o = (sol[ox], sol[oy])
                    circles[d.name] = (o, sp.sqrt((o[0] - x1) ** 2 + (o[1] - y1) ** 2))
                elif len(a) == 2:
                    circles[d.name] = (a[0], sp.sqrt((a[1][0] - a[0][0]) ** 2 + (a[1][1] - a[0][1]) ** 2))
                else:
                    circles[d.name] = (a[0], sp.nsimplify(call.kw["r"]))
                continue
            if hasattr(d, "kind"):
                continue
            fn, args = call.fn, call.args
            if fn == "mid":
                (ax, ay), (bx, by) = P[args[0]], P[args[1]]
                P[d.name] = ((ax + bx) / 2, (ay + by) / 2)
            elif fn == "divide":
                t = sp.nsimplify(call.kw["t"])
                (ax, ay), (bx, by) = P[args[0]], P[args[1]]
                P[d.name] = (ax + t * (bx - ax), ay + t * (by - ay))
            elif fn == "foot":
                (px, py) = P[args[0]]
                (ax, ay), (bx, by) = self._line(P, args[1])
                t = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)
                P[d.name] = (sp.simplify(ax + t * (bx - ax)), sp.simplify(ay + t * (by - ay)))
            elif fn == "meet":
                (ax, ay), (bx, by) = self._line(P, args[0])
                (cx, cy), (dx, dy) = self._line(P, args[1])
                den = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
                if den == 0:
                    raise ValueError(f"line {d.line}: parallel lines do not meet")
                t = ((cx - ax) * (dy - cy) - (cy - ay) * (dx - cx)) / den
                P[d.name] = (ax + t * (bx - ax), ay + t * (by - ay))
            else:
                raise NotImplementedError(fn)
        return P, circles

    def _value(self, P, circles, call: Call):
        fn, args = call.fn, call.args

        def length(a, b):
            return sp.sqrt(sp.expand((P[a][0] - P[b][0]) ** 2 + (P[a][1] - P[b][1]) ** 2))

        if fn == "len":
            pts = _pts_of("".join(args))
            return sp.nsimplify(length(*pts)), "length"
        if fn == "area":
            pts = _pts_of("".join(args))
            s = sum(P[a][0] * P[b][1] - P[b][0] * P[a][1] for a, b in zip(pts, pts[1:] + pts[:1])) / 2
            return sp.Abs(s), "area"
        if fn == "radius":
            return circles[args[0]][1], "length"
        if fn in ("cos", "sin", "ang"):
            x, v, y = args if len(args) == 3 else self.angles[args[0]]
            u = (P[x][0] - P[v][0], P[x][1] - P[v][1])
            w = (P[y][0] - P[v][0], P[y][1] - P[v][1])
            c = sp.nsimplify((u[0] * w[0] + u[1] * w[1]) / (sp.sqrt(u[0] ** 2 + u[1] ** 2) * sp.sqrt(w[0] ** 2 + w[1] ** 2)))
            if fn == "cos":
                return sp.simplify(c), "scalar"
            if fn == "sin":
                return sp.simplify(sp.sqrt(1 - c ** 2)), "scalar"
            return sp.acos(c), "angle"
        raise NotImplementedError(fn)

    def _rel(self, P, rel: Call) -> bool | None:
        fn, args = rel.fn, rel.args
        if fn in ("perp", "parallel"):
            (ax, ay), (bx, by) = self._line(P, args[0])
            (cx, cy), (dx, dy) = self._line(P, args[1])
            u, w = (bx - ax, by - ay), (dx - cx, dy - cy)
            v = u[0] * w[0] + u[1] * w[1] if fn == "perp" else u[0] * w[1] - u[1] * w[0]
            return sp.simplify(v) == 0
        if fn == "eq" and all(isinstance(a, Call) for a in args):
            a, _ = self._value(P, {}, args[0])
            b, _ = self._value(P, {}, args[1])
            return sp.simplify(a - b) == 0
        return None

    # --- layout
    def _layout(self, scene, P, circles) -> dict:
        num = {k: (float(x), float(y)) for k, (x, y) in P.items()}
        xs = [v[0] for v in num.values()]
        ys = [v[1] for v in num.values()]
        for (ox, oy), r in circles.values():
            xs += [float(ox - r), float(ox + r)]
            ys += [float(oy - r), float(oy + r)]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
        pad = 0.12 * span
        x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
        s = min(520 / (x1 - x0), 360 / (y1 - y0))
        scale = math.floor(s * 100) / 100

        def px(x, y):
            return round((x - x0) * scale, 1), round((y - y0) * scale, 1)

        segs = []
        for i in scene.items:
            if i.kind in ("seg", "line"):
                segs.append((px(*num[i.pts[0]]), px(*num[i.pts[1]])))
            elif i.kind == "poly":
                segs += [(px(*num[a]), px(*num[b])) for a, b in zip(i.pts, i.pts[1:] + i.pts[:1])]

        def dist(p, a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1)))
            return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)

        pts = {}
        for k, v in num.items():
            q = px(*v)
            best, side = -1e9, "ne"
            for name, (dx, dy) in self.SIDES.items():
                c = (q[0] + dx * 14, q[1] + dy * 14)
                score = min([dist(c, a, b) for a, b in segs] + [math.hypot(c[0] - o[0], c[1] - o[1])
                                                                for kk, o in ((kk, px(*vv)) for kk, vv in num.items())
                                                                if kk != k] + [40.0])
                if score > best + 1e-9:
                    best, side = score, name
            pts[k] = {"x": q[0], "y": q[1], "tex": k, "side": side, "xtex": sp.latex(P[k][0]), "ytex": sp.latex(P[k][1])}
        items = {}
        for i in scene.items:
            path, r = [], None
            if i.kind == "circ":
                (ox, oy), rr = circles[i.name]
                ring = [px(float(ox) + float(rr) * math.cos(2 * math.pi * k / 72), float(oy) + float(rr) * math.sin(2 * math.pi * k / 72))
                        for k in range(72)]
                path, r = [ring + ring[:1]], round(float(rr) * scale, 1)
            items[i.name] = {"kind": i.kind, "pts": i.pts, "path": path, "r": r, "right": i.right, "label": None,
                             "at": None, "side": None}
        return {"kind": "plane2d", "w": round((x1 - x0) * scale, 1), "h": round((y1 - y0) * scale, 1), "scale": scale,
                "window": {"x0": x0, "x1": x1, "y0": y0, "y1": y1}, "axes": scene.axes, "xticks": [], "yticks": [],
                "pts": pts, "items": items}

    # --- KernelPort
    def evaluate(self, scene):
        if scene.kind != "plane2d":
            return self.real.evaluate(scene)
        from kernel import reader_zh as rd

        self.calls.append(scene.name)
        P, circles = self._solve(scene)
        self.angles = {i.name: i.pts for i in scene.items if i.kind == "angle"}
        facts = {}
        for a in scene.asks:
            v, kind = self._value(P, circles, a.expr)
            v = sp.nsimplify(sp.simplify(v))
            facts[a.name] = {"name": a.name, "kind": kind, "expr": f"{a.expr.fn}({', '.join(a.expr.args)})",
                             "exact": str(v), "latex": rd.latex(v), "spoken": rd.spoken(v), "float": float(v), "deg": None}
        proofs = {}
        for p in scene.proves:
            ok = self._rel(P, p.expr)
            a, b = p.expr.args
            word = "平行于" if p.expr.fn == "parallel" else "垂直于"
            sym = "\\parallel" if p.expr.fn == "parallel" else "\\perp"
            proofs[p.name] = {"name": p.name, "expr": f"{p.expr.fn}({a}, {b})",
                              "status": "proved" if ok else "refuted" if ok is False else "unknown",
                              "spoken": f"{a} {word} {b}", "board": f"${a}{sym}{b}$"}
        checks = {}
        for c in scene.checks:
            got = sp.nsimplify(facts[c.name]["exact"])
            checks[c.name] = {"name": c.name, "expected": c.expr, "got": str(got),
                              "ok": sp.simplify(got - sp.nsimplify(c.expr)) == 0}
        return KernelResult.model_validate({"name": scene.name, "fig": self._layout(scene, P, circles),
                                            "pts_exact": {k: (str(x), str(y)) for k, (x, y) in P.items()},
                                            "params": {}, "facts": facts, "proofs": proofs, "checks": checks,
                                            "warnings": [], "elapsed_ms": 0})

    def holds(self, scene, rel):
        if scene.kind != "plane2d":
            return self.real.holds(scene, rel)
        P, _ = self._solve(scene)
        return self._rel(P, rel)


# ------------------------------------------------------------------ helpers


HEAD = "lesson t t\nfig P plane2d\n  pt A (0, 0)\n  pt B (4, 0)\n  pt C (1, 3)\n"
TAIL = "stanza b1 t\n> 看图@1。\n@1 show P.A\nqa _fallback\n> 好。\n"


def diags(body: str, axes: bool = False, text: str = "A B C 4 3") -> list[tuple[int, int | None, str]]:
    src = HEAD.replace("fig P plane2d\n", "fig P plane2d\n  axes\n" if axes else "fig P plane2d\n") + body + TAIL
    try:
        compile(src, GeoKernel(), problem_text=text)
    except ScriptError as e:
        return [(d.line, d.rule, d.msg) for d in e.diags]
    return []


def one(body: str, *words: str, axes: bool = False) -> None:
    ds = diags(body, axes)
    assert len(ds) == 1, ds
    for w in words:
        assert w in ds[0][2], ds


# ------------------------------------------------------------------ rule 1: signatures


def test_every_constructor_measure_and_relation_has_a_signature():
    from boardscript.parser import PLANE_CONSTRUCTORS, PLANE_MEASURES, PLANE_PREDICATES, PLANE_SHAPES

    assert set(PLANE_SIGS) == PLANE_CONSTRUCTORS | PLANE_MEASURES | PLANE_PREDICATES | (set(PLANE_SHAPES) - {"implicit"})
    assert sig_text("foot") == "foot(点, 直线)"
    assert sig_text("area") == "area(多边形) 或 area(点, 点, 点, …) 或 area(圆)"
    assert sig_text("eq") == "eq(数、线段或角, 数、线段或角)" and sig_text("cos") == "cos(角) 或 cos(数)"


@pytest.mark.parametrize("body", [
    "  let M = mid(A, B)\n  let H = foot(C, AB)\n  let D = divide(A, B; t=1/3)\n  let X = meet(AB, CH)\n"
    "  let K = mid(BC)\n  let E = divide(A, C, 2/3)\n",
    "  circ c1 = circle(A, B, C)\n  let X = meet(c1, AB; other=A)\n  let T = touch(c1, B; near=C)\n",
    "  circ c1 = circle(A; r=2)\n  circ c2 = circle(B, C)\n  let X = meet(c1, c2; pick=2)\n"
    "  let Y = meet(AB, c1)\n  prove t = tangent(c1, AB)\n  prove o = on(c2, X)\n",
    "  tri ABC\n  ask a = len(AB)\n  ask b = len(B, C)\n  ask s = area(ABC)\n  ask t = area(A, B, C)\n"
    "  ask v = val(2*a + s + AB/2)\n  prove q = eq(a, b)\n  prove o = collinear(A, B, C)\n"
    "  prove w = eq(AB, BC)\n  prove z = collinear(AB, C)\n"
    "  check a == 4\n",
    "  angle th B A C\n  ask g = ang(th)\n  ask h = tan(th)\n  ask k = cos(g)\n  ask d = dist(C, AB)\n"
    "  ask d2 = dist(AB, C)\n  prove p = perp(AB, AC)\n  prove p2 = eq(th, g)\n",
])
def test_good_blocks_pass_rule1(body):
    ds = [d for d in diags(body) if d[1] == 1]
    assert ds == []


@pytest.mark.parametrize("body, words", [
    ("  let H = foot(AB, C)\n", ("foot(AB, C)", "foot(点, 直线)")),
    ("  let M = mid(A, BC)\n", ("mid(点, 点)",)),
    ("  let M = mid(A, A)\n", ("两个点相同",)),
    ("  let X = meet(AB, BA)\n", ("同一条线",)),
    ("  let X = meet(AB, BC; pick=1)\n", ("只有一个交点", "pick=")),
    ("  circ c1 = circle(A, B)\n  let X = meet(c1, BC; pick=1, near=A)\n", ("只能写一个",)),
    ("  let D = divide(A, B, 1/2; t=1/2)\n", ("位置写一次",)),
    ("  ask u = cos(A, B, C)\n", ("cos(角) 或 cos(数)",)),
    ("  prove q = collinear(AB)\n", ("至少 3 个点",)),
    ("  prove q = concyclic(ABC)\n", ("至少 4 个点",)),
    ("  circ c1 = circle(A, B)\n  let X = meet(c1, BC; pick=1; near=A)\n", ()),  # parse error, see below
    ("  circ c1 = circle(A, B)\n  let X = meet(c1, BC; pick=3)\n", ("pick= 只能是 1 或 2",)),
    ("  circ c1 = circle(A, B)\n  let X = meet(c1, BC; other=Q)\n", ("点 Q 还没有定义",)),
    ("  circ c1 = circle(A, B)\n  let X = meet(c1, BC; near=2)\n", ("near= 后面是一个点名",)),
    ("  let D = divide(A, B)\n", ("t=",)),
    ("  let D = divide(A, B; t=k)\n", ("名字 k 还没有定义",)),
    ("  let T = touch(c9, A; pick=1)\n", ("名字 c9 还没有定义",)),
    ("  circ c1 = circle(A, A)\n", ("相同的点",)),
    ("  circ c1 = circle(A; r=AC + AQ)\n", ("要一个数", "AQ 不是一条已有两点的线段")),
    ("  circ c1 = circle(A; r=2*B)\n", ("要一个数", "B 不是")),
    ("  ask a = len(ABC)\n", ("len(直线) 或 len(点, 点)",)),
    ("  ask a = len(AA)\n", ("重复的点名",)),
    ("  ask a = radius(AB)\n", ("radius(圆)",)),
    ("  ask a = xof(A)\n", ("横坐标", "axes")),
    ("  ask a = slope(AB)\n", ("斜率", "axes")),
    ("  ask a = val(q)\n  prove q = perp(AB, AC)\n", ("名字 q 还没有定义",)),
    ("  prove q = perp(AB, AC)\n  ask a = val(2*q)\n", ("关系（prove）",)),
    ("  angle th B A C\n  ask a = val(th + 1)\n", ("是图里的角",)),
    ("  prove q = perp(A, BC)\n", ("perp(直线, 直线)",)),
    ("  prove q = concyclic(A, B, C)\n", ("concyclic(点, …)", "至少 4 个点")),
    ("  angle th B A B\n", ("互不相同",)),
    ("  curve k = implicit(x^2 + y^2 - 4)\n", ("要先写 axes",)),
    ("  ask a = len(AB)\n  check b == 2\n", ("不是一个 ask",)),
    ("  pt D (k, 0)\n", ("名字 k 还没有定义",)),
])
def test_bad_blocks_fail_rule1(body, words):
    if "pick=1; near=A" in body:
        with pytest.raises(ScriptError):  # one `;` only: the grammar refuses before the compiler sees it
            parse(HEAD + body + TAIL)
        return
    ds = diags(body)
    assert ds, body
    assert any(all(w in m for w in words) for _, _, m in ds), ds


def test_rule1_is_in_source_order():
    ds = diags("  ask a = len(AH)\n  let H = foot(C, AB)\n")
    assert any("点 H 还没有定义" in m for _, _, m in ds), ds
    ds = diags("  let X = meet(c1, AB; pick=1)\n  circ c1 = circle(A, B)\n")
    assert any("名字 c1 还没有定义" in m for _, _, m in ds), ds


def test_curve_and_coordinates_with_axes():
    assert [d for d in diags("  curve k = implicit(x^2/4 + y^2 - 1)\n  ask a = xof(A)\n", axes=True) if d[1] == 1] == []


def test_a_segment_drawn_twice_is_an_error_a_whole_line_is_not():
    one("  tri ABC\n  seg BA\n", "线段 BA 已经由 多边形 ABC 画出")
    one("  seg AB\n  poly ABC\n", "线段 AB 已经由 seg AB 画出")
    assert diags("  tri ABC\n  line AB\n") == []


# ------------------------------------------------------------------ rule 2


def test_rule2_numbers():
    sc = parse("lesson t t\nfig P plane2d\n  axes\n  pt A (0, 0)\n  pt B (4, 2*sqrt(3))\n"
               "  circ c1 = circle(A, B)\n  let X = meet(c1, AB; pick=2)\n  let D = divide(A, B; t=2/5)\n"
               "  circ c2 = circle(A; r=7)\n  curve k = implicit(x^2/9 + y^2 - 1)\n" + TAIL).figs[0].scene
    rows = {(line, what): nums for line, what, nums in rule2_numbers(sc)}
    assert rows == {(5, "pt 行"): {"4", "2", "3"}, (8, "divide(…) 的参数"): {"2", "5"},
                    (9, "circle(…) 的参数"): {"7"}, (10, "curve 行"): {"2", "9"}}  # pick=2 is a choice


def test_rule2_without_axes_checks_named_values_only():
    sc = parse(HEAD + "  let D = divide(A, B; t=3/7)\n" + TAIL).figs[0].scene
    assert rule2_numbers(sc) == [(6, "divide(…) 的参数", {"3", "7"})]


# ------------------------------------------------------------------ entities


TRI = """lesson t t
fig P plane2d
  pt A (0, 0)
  pt B (4, 0)
  pt C (1, 3)
  tri ABC
  let H = foot(C, AB)
  seg CH
  line AC
  angle th C H B right
  circ c1 = circle(A, B, C)
  ask h = len(CH)
stanza b1 t
> 看图@1，高是{=P.h}。
{acts}
qa _fallback
> 好。
"""


def ops_of(acts: str):
    lesson = compile(TRI.replace("{acts}", acts), GeoKernel(), problem_text="A B C 4")
    return [o.model_dump(mode="json", exclude={"id", "at", "t", "dur"}) for o in lesson.stanzas[0].utts[0].ops]


def test_entities_are_canonical():
    ops = ops_of("@1 show P.CAB P.HC P.CA P.BC P.c1 P.th P.all\n@1 pulse P.AB")
    assert ops[0]["ents"] == ["ABC", "CH", "AC", "BC", "c1", "th", "all"]  # rotation / reversal → the item's name
    assert ops[1]["ents"] == ["AB"]  # an edge as written


@pytest.mark.parametrize("act, words", [
    ("@1 show P.AH", ("线段 AH", "呈现层不能新增实体")),
    ("@1 show P.ABH", ("多边形 ABH",)),
    ("@1 show P.axes", ("没有坐标轴",)),
    ("@1 show P.h", ("事实",)),
    ("@1 meas P.c1 = {=P.h}", ("meas 只能标在点、线段或角旁边",)),
    ("@1 meas P.all = {=P.h}", ("meas 只能标在点、线段或角旁边",)),
])
def test_entity_errors(act, words):
    with pytest.raises(ScriptError) as e:
        ops_of(act)
    assert any(all(w in d.msg for w in words) for d in e.value.diags), [d.msg for d in e.value.diags]


def test_meas_at_points_segments_edges_and_angles():
    ops = ops_of("@1 meas P.CH P.HC = {=P.h}\n@1 meas P.AB = {=P.h}\n@1 meas P.th = {=P.h}\n@1 meas P.C = {=P.h}")
    assert [o["ents"] for o in ops] == [["CH", "CH"], ["AB"], ["th"], ["C"]]


def test_relation_marks_go_to_the_kernel():
    ops = ops_of("@1 mark P.rt(C,H,A)\n@1 mark P.eq(CA,CA)\n@1 mark P.ang(A,C,B)")
    assert [(o["rel"], o["pts"]) for o in ops] == [("right", ["C", "H", "A"]), ("equal", ["C", "A", "C", "A"]),
                                                  ("arc", ["A", "C", "B"])]
    with pytest.raises(ScriptError) as e:
        ops_of("@1 mark P.par(AB,CH)")
    assert any(d.rule == 3 and "不平行" in d.msg for d in e.value.diags)


# ------------------------------------------------------------------ the demo lesson p10


def p10():
    sys.path.insert(0, str(ROOT / "fixtures" / "tools"))
    from build_golden_v08 import SAMPLES, problem_text  # noqa: PLC0415
    from tutor.prep.materials import text_material

    problem = problem_text((ROOT / "fixtures" / "problems" / SAMPLES["p10"]).read_text(encoding="utf-8"))
    bundle = text_material(problem)
    src = (ROOT / "fixtures" / "scripts" / "p10.bs").read_text(encoding="utf-8")
    return src, problem, bundle


def test_p10_compiles_with_no_warning():
    src, problem, bundle = p10()
    out = compile_detailed(src, GeoKernel(), bundle.index, problem_text=problem, materials={"D1": bundle.material})
    assert out.diags == []
    lesson = out.lesson
    assert isinstance(lesson.figs["P"], PlaneFig) and lesson.tier != "general"
    facts = {k: f.latex for k, f in out.results["P"].facts.items()}
    assert facts == {"ab": "13", "ca": "15", "bd": "5", "ad": "12", "s": "84", "dm": "2", "mn": "\\dfrac{13}{2}",
                     "cosa": "\\dfrac{33}{65}", "sina": "\\dfrac{56}{65}", "r": "\\dfrac{65}{8}"}
    assert all(c.ok for c in out.results["P"].checks.values())
    ops = [o for b in lesson.stanzas for u in b.utts for o in u.ops if o.k.startswith("fig.")]
    marks = [(o.rel, o.pts) for o in ops if o.k == "fig.mark"]
    assert marks == [("equal", ["B", "M", "M", "C"]), ("parallel", ["M", "N", "A", "B"])]
    shown = [e for o in ops if o.k == "fig.show" for e in o.ents]
    assert shown == ["ABC", "A", "B", "C", "AD", "D", "th", "M", "MN", "N", "c1", "al"]
    meas = [(o.ents, o.tex) for o in ops if o.k == "fig.meas"]
    assert meas == [(["AD"], "12"), (["DM"], "2"), (["MN"], "\\dfrac{13}{2}")]
    baked = bake(lesson)
    assert all(o.dur > 0 for b in baked.stanzas for u in b.utts for o in u.ops if o.k == "fig.show")


def test_p10_layout_numbers_are_layout_only():
    """No axes: B(0,0) C(14,0) A(5,12) are not checked by rule 2 (14 is in the text anyway, 5 and 12 are not);
    the three checks pin the side lengths and the altitude instead."""
    src, problem, bundle = p10()
    sc = parse(src).figs[0].scene
    assert sc.axes is False and rule2_numbers(sc) == []
    assert "12" not in problem.split("答案")[0].replace("(1)", "")
    bad = src.replace("pt A (5, 12)", "pt A (6, 12)")
    with pytest.raises(ScriptError) as e:
        compile(bad, GeoKernel(), bundle.index, problem_text=problem, materials={"D1": bundle.material})
    assert any(d.rule == 6 for d in e.value.diags)  # the checks catch a layout that is not the problem's triangle
