"""Assemble the v0.2 golden fixtures (p03 function graph, p04 redox balancing) from
fixtures/scripts/p03.bs and p04.bs: ``fixtures/golden/p0x.scene.json``, ``.kernel.json`` and
``.lesson.json``.

    scripts/py python fixtures/tools/build_golden_v02.py            # write
    scripts/py python fixtures/tools/build_golden_v02.py --check    # exit 1 if a file is stale

Fixture tooling only, like ``build_golden.py`` (which it reuses for the timeline and the output
format). It is NOT the kernel (``kernel/func.py``, ``kernel/chem.py``) nor the compiler: it is the
independent reference those are held to. The mathematics and the chemistry are computed here
with plain SymPy and then asserted against the answers printed in ``fixtures/problems/*.md``
(``EXPECT`` below); the script reader understands just the statements and verbs these two lessons
use. docs/V02-ARCH.md says which fields of the output are normative.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

import sympy as sp
from pydantic import TypeAdapter

import contracts as c

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("build_golden", HERE / "build_golden.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)
base.TEX_LAYOUT.add("ce")  # \ce{…} draws nothing itself (boardscript.bake.TEX_LAYOUT gets the same entry)

ROOT, GOLDEN, SCRIPTS = base.ROOT, base.GOLDEN, base.SCRIPTS
zh_int = base.zh_int

# What the problem files state as the answer; the reference computation must reproduce it.
EXPECT = {
    "p03": {"up": "(-oo, -1) (1, oo)", "down": "(-1, 1)", "fmax": 3, "xmax": {-1, 2}, "fmin": -1, "xmin": {-2, 1}},
    "p04": {"coefs": [2, 16, 2, 2, 5, 8], "electrons": 10},
}
PROBLEMS = {"p03": "d3", "p04": "d4"}

# ---------------------------------------------------------------- readings

_GAP = re.compile(r"(?<=[一-鿿])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[一-鿿])")


def spaced(s: str) -> str:
    """One space between Chinese and Latin letters / digits (x 的立方减三 x 加一)."""
    return _GAP.sub(" ", s)


def scalar_form(e) -> dict:
    """exact / latex / spoken / float of one exact number (the v0.1 forms)."""
    return base.form(sp.nsimplify(e))


def poly_spoken(e: sp.Expr, x: sp.Symbol) -> str:
    """Reading of a polynomial in x with integer coefficients, highest power first."""
    out = ""
    for (n,), k in sp.Poly(e, x).terms():
        k = int(k)
        power = {0: "", 1: "x", 2: "x的平方", 3: "x的立方"}.get(n, f"x的{zh_int(n)}次方")
        body = (zh_int(abs(k)) if abs(k) != 1 or n == 0 else "") + power
        out += (("负" if k < 0 else "") if not out else ("减" if k < 0 else "加")) + body
    return spaced(out)


def end_form(v) -> tuple[str, str]:
    """(latex, spoken) of an interval end."""
    if v == -sp.oo:
        return r"-\infty", "负无穷"
    if v == sp.oo:
        return r"+\infty", "正无穷"
    f = scalar_form(v)
    return f["latex"], f["spoken"]


def interval_tex(iv: sp.Interval) -> str:
    (a, _), (b, _) = end_form(iv.start), end_form(iv.end)
    return ("(" if iv.left_open else "[") + a + "," + b + (")" if iv.right_open else "]")


def interval_form(ivs: list[sp.Interval]) -> dict:
    """An interval, or several (monotonic intervals are listed, never united with ∪)."""
    whole = sp.Union(*ivs) if len(ivs) > 1 else ivs[0]
    spoken = "，和".join(f"{end_form(iv.start)[1]}到{end_form(iv.end)[1]}" for iv in ivs)
    return {"exact": str(whole), "latex": r",\ ".join(interval_tex(iv) for iv in ivs), "spoken": spoken, "float": None}


def points_form(vals: list) -> dict:
    forms = [scalar_form(v) for v in vals]
    spoken = forms[0]["spoken"] if len(forms) == 1 else "、".join(f["spoken"] for f in forms[:-1]) + "或" + forms[-1]["spoken"]
    return {"exact": str(sp.FiniteSet(*vals)), "latex": r",\ ".join(f["latex"] for f in forms), "spoken": spoken, "float": None}


def count_form(n: int) -> dict:
    return {"exact": str(n), "latex": str(n), "spoken": zh_int(n), "float": float(n)}


def ox_tex(v) -> str:
    v = sp.nsimplify(v)
    body = sp.latex(abs(v)).replace(r"\frac", r"\dfrac")
    return body if v == 0 else ("+" if v > 0 else "-") + body


def ox_form(v) -> dict:
    v = sp.nsimplify(v)
    spoken = "零价" if v == 0 else ("正" if v > 0 else "负") + scalar_form(abs(v))["spoken"] + "价"
    return {"exact": str(v), "latex": ox_tex(v), "spoken": spoken, "float": float(v)}


# ---------------------------------------------------------------- script model layer -> scene


def norm_scalar(s: str) -> str:
    """Scalar leaves are written back without blanks and with ``**`` for powers (as boardscript does)."""
    return re.sub(r"\s+", "", s).replace("^", "**")


def term(s: str):
    t = base.parse_term(s)

    def fix(t):
        if isinstance(t, str):
            return norm_scalar(t)
        return {"fn": t["fn"], "args": [fix(a) for a in t["args"]], "kw": t["kw"]}

    return fix(t)


def show_term(t) -> str:
    return t if isinstance(t, str) else f"{t['fn']}({', '.join(show_term(a) for a in t['args'])})"


_SPECIES = re.compile(r"^([A-Za-z0-9()\[\]]+(?:\^\d*[+-])?)(?:\(([一-鿿]+|aq|s|l|g)\))?(?:\s*([\^v]))?$")


def parse_rxn(rest: str, no: int) -> dict:
    m = re.search(r"\s(->|<=>|=)\s", rest)
    assert m, f"line {no}: rxn needs an arrow (->, = or <=>) with blanks around it"
    sides = []
    for side in (rest[: m.start()], rest[m.end():]):
        out = []
        for tok in re.split(r"\s\+\s", side.strip()):
            sm = _SPECIES.match(tok.strip())
            assert sm, f"line {no}: cannot read species {tok!r}"
            out.append({"formula": sm.group(1), "tag": sm.group(2), "state": {"^": "gas", "v": "ppt", None: None}[sm.group(3)]})
        sides.append(out)
    return {"lhs": sides[0], "rhs": sides[1], "arrow": m.group(1), "line": no}


def parse_scene(lines: list[tuple[int, str]]) -> dict:
    scene: dict = {}
    for no, raw in lines:
        s = raw.split(" #")[0].strip()
        head, _, rest = s.partition(" ")
        rest = rest.strip()
        if head == "fig":
            name, kind = rest.split()
            scene = {"name": name, "kind": kind, "asks": [], "proves": [], "checks": []}
            scene.update({"funcs": [], "span": None, "lets": []} if kind == "plot2d" else {"rxn": None})
        elif head == "func":
            m = re.fullmatch(r"([a-z]\d*)\((x)\)\s*=\s*(.+)", rest)
            assert m, f"line {no}: func f(x) = <expression>"
            scene["funcs"].append({"name": m.group(1), "var": m.group(2), "expr": norm_scalar(m.group(3)), "line": no})
        elif head == "span":
            m = re.fullmatch(r"([\[(])\s*([^,]+),\s*([^\])]+)([\])])", rest)
            assert m, f"line {no}: span [a, b]"
            scene["span"] = {"lo": norm_scalar(m.group(2)), "hi": norm_scalar(m.group(3)),
                             "closed": [m.group(1) == "[", m.group(4) == "]"], "line": no}
        elif head == "rxn":
            scene["rxn"] = parse_rxn(rest, no)
        elif head in ("let", "ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            decl = {"name": name, "expr": term(expr), "line": no}
            if head == "let" and name[0].islower():  # a function-valued let
                scene["funcs"].append({"name": name, "var": "x", "expr": decl["expr"], "line": no})
            else:
                scene[head + "s"].append(decl)
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            scene["checks"].append({"name": name, "expr": norm_scalar(expr), "line": no})
        else:
            raise ValueError(f"line {no}: unknown model-layer statement {s!r}")
    return TypeAdapter(c.AnyScene).validate_python(scene).model_dump(mode="json")


def statements(scene: dict) -> list[tuple[str, dict]]:
    """Every declaration of a scene in source order."""
    out = [(kind, d) for kind in ("funcs", "lets", "asks", "proves") for d in scene.get(kind, [])]
    return sorted(out, key=lambda kd: kd[1]["line"])


# ---------------------------------------------------------------- plot2d reference (SymPy)

X = sp.Symbol("x", real=True)
_SAFE = {"x": X, "sqrt": sp.sqrt, "exp": sp.exp, "ln": sp.log, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
         "abs": sp.Abs, "pi": sp.pi, "e": sp.E}


def scalar(text: str, names: dict) -> sp.Expr:
    """Fixture scripts are trusted, so the reference may use sympify on a checked character set."""
    assert re.fullmatch(r"[A-Za-z0-9_+\-*/(). ]+", text), text
    return sp.sympify(text, locals={**_SAFE, **names})


def r4(v) -> float:
    return round(float(v), 4) + 0.0


def sample_curve(expr: sp.Expr, win: dict, special: list[float], n: int = 96) -> list[list[list[float]]]:
    """Polylines of y = expr(x) inside the window: uniform samples plus the special abscissas,
    cut exactly (bisection) where the curve leaves through the top or the bottom."""
    f = sp.lambdify(X, expr, "math")
    x0, x1, y0, y1 = win["x0"], win["x1"], win["y0"], win["y1"]
    xs = sorted({x0 + (x1 - x0) * i / n for i in range(n + 1)} | {s for s in special if x0 <= s <= x1})
    inside = lambda y: y0 <= y <= y1  # noqa: E731

    def crossing(a: float, b: float) -> tuple[float, float]:
        """Point of the curve on the window border between an inside and an outside sample."""
        lo, hi = (a, b) if inside(f(a)) else (b, a)  # lo is inside
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if inside(f(mid)) else (lo, mid)
        return lo, min(max(f(lo), y0), y1)

    paths: list[list[list[float]]] = []
    cur: list[list[float]] = []
    for prev, x in zip([None, *xs], xs):
        y = f(x)
        if inside(y):
            if not cur and prev is not None:
                cur.append([r4(v) for v in crossing(prev, x)])
            cur.append([r4(x), r4(y)])
        elif cur:
            cur.append([r4(v) for v in crossing(prev, x)])
            paths.append(cur)
            cur = []
    if cur:
        paths.append(cur)
    return [p for p in paths if len(p) > 1]


def span_pad(vals: list[float], share: float = 0.15) -> tuple[float, float]:
    lo, hi = min(vals), max(vals)
    pad = share * (hi - lo) if hi > lo else 1.0
    return round(lo - pad, 2), round(hi + pad, 2)


def int_ticks(a: float, b: float) -> list[dict]:
    lo, hi = math.ceil(a - 1e-9), math.floor(b + 1e-9)
    step = next(s for s in (1, 2, 5, 10, 20, 50, 100) if (hi - lo) / s <= 12)
    return [{"v": float(v), "tex": sp.latex(sp.Integer(v))} for v in range(lo, hi + 1) if v % step == 0 and v != 0]


def kernel_plot(scene: dict) -> dict:
    funcs: dict[str, sp.Expr] = {}  # name -> expression in x
    shown: dict[str, tuple[str, str]] = {}  # name -> (tex, spoken) of the function itself
    declared: list[str] = []  # `func` statements (not derived ones)
    pts: dict[str, tuple[str, sp.Expr, sp.Expr]] = {}  # point -> (function, x, y)
    values: dict[str, object] = {}  # ask name -> SymPy value / list of intervals / list of points
    facts: dict[str, dict] = {}
    proofs: dict[str, dict] = {}
    names: dict[str, sp.Expr] = {}  # scalars usable in expressions: lo, hi, scalar asks
    span = None
    if scene["span"]:
        sd = scene["span"]
        lo, hi = scalar(sd["lo"], {}), scalar(sd["hi"], {})
        span = sp.Interval(lo, hi, left_open=not sd["closed"][0], right_open=not sd["closed"][1])
        names.update(lo=lo, hi=hi)

    def crit(fn: str) -> list[sp.Expr]:
        return sorted(sp.solveset(sp.diff(funcs[fn], X), X, sp.S.Reals))

    def pieces(fn: str) -> list[tuple[sp.Interval, str]]:
        """Monotonicity partition of the real line: open intervals between the zeros of f'."""
        cuts = [-sp.oo, *crit(fn), sp.oo]
        d = sp.diff(funcs[fn], X)
        out = []
        for a, b in zip(cuts, cuts[1:]):
            probe = (a + b) / 2 if a != -sp.oo and b != sp.oo else (b - 1 if a == -sp.oo and b != sp.oo else a + 1 if b == sp.oo and a != -sp.oo else 0)
            v = d.subs(X, probe)
            out.append((sp.Interval.open(a, b), "up" if v > 0 else "down" if v < 0 else "flat"))
        return out

    def merged(fn: str, want: str) -> list[sp.Interval]:
        """The intervals on which fn goes ``want``. Neighbouring pieces of the same direction are
        one interval: only a stationary point lies between them and a polynomial is continuous
        there (x³ rises on the whole line)."""
        out: list[sp.Interval] = []
        before = None
        for iv, way in pieces(fn):
            if way == want and before == want:
                out[-1] = sp.Interval.open(out[-1].start, iv.end)
            elif way == want:
                out.append(iv)
            before = way
        return out

    def region(t) -> sp.Interval:
        if t == "span":
            assert span is not None
            return span
        got = values[t]
        assert isinstance(got, list) and len(got) == 1 and isinstance(got[0], sp.Interval), t
        return got[0]

    def extreme(fn: str, where: sp.Interval, pick) -> tuple[sp.Expr, list[sp.Expr]]:
        """Closed interval: compare the stationary points inside it with the two ends."""
        assert not where.left_open and not where.right_open and where.start.is_finite and where.end.is_finite
        cands = sorted({where.start, where.end, *[x for x in crit(fn) if where.contains(x)]})
        best = pick(funcs[fn].subs(X, x) for x in cands)
        return best, [x for x in cands if funcs[fn].subs(X, x) == best]

    for what, d in statements(scene):
        name, e = d["name"], d["expr"]
        if what == "funcs":
            if isinstance(e, str):
                funcs[name] = sp.expand(scalar(e, {}))
                shown[name] = (f"{name}(x)", f"{name}(x)")
                declared.append(name)
            else:
                assert e["fn"] == "deriv", e
                src = e["args"][0]
                funcs[name] = sp.expand(sp.diff(funcs[src], X))
                shown[name] = (f"{src}'(x)", f"{src}(x) 的导数")
            continue
        if what == "lets":
            assert e["fn"] == "at", e
            fn, x = e["args"][0], scalar(e["args"][1], names)
            pts[name] = (fn, x, funcs[fn].subs(X, x))
            continue
        if what == "asks":
            fn, a = e["fn"], e["args"]
            if fn == "expr":
                ex = funcs[a[0]]
                values[name] = ex
                form = {"exact": str(ex), "latex": sp.latex(ex), "spoken": poly_spoken(ex, X), "float": None}
                kind = "expr"
            elif fn == "factored":
                ex = sp.factor(funcs[a[0]])
                values[name] = ex
                # reading of a product of brackets, the kernel reader's rule (reader_zh): 三乘括号…括号完括号…括号完
                coeff, rest = ex.as_coeff_Mul()
                parts = sorted(sp.Mul.make_args(rest), key=str)
                assert all(p.is_Add for p in parts) and coeff.is_Integer and coeff != 1, ex
                spoken = zh_int(int(coeff)) + "乘" + "".join(f"括号{poly_spoken(p, X).replace(' ', '')}括号完" for p in parts)
                form = {"exact": str(ex), "latex": sp.latex(ex), "spoken": spaced(spoken), "float": None}
                kind = "expr"
            elif fn in ("root", "value", "val", "max", "min"):
                if fn == "root":
                    v = sorted(sp.solveset(funcs[a[0]], X, sp.S.Reals))[int(a[1]) - 1]
                elif fn == "value":
                    v = funcs[a[0]].subs(X, scalar(a[1], names))
                elif fn == "val":
                    v = scalar(a[0], names)
                else:
                    v = extreme(a[0], region(a[1]), max if fn == "max" else min)[0]
                values[name] = names[name] = sp.nsimplify(v)
                form, kind = scalar_form(v), "scalar"
            elif fn in ("argmax", "argmin"):
                at = extreme(a[0], region(a[1]), max if fn == "argmax" else min)[1]
                values[name] = at
                form, kind = points_form(at), "points"
            elif fn in ("piece", "incr", "decr", "interval"):
                if fn == "piece":
                    ivs = [pieces(a[0])[int(a[1]) - 1][0]]
                elif fn == "interval":
                    ivs = [region(a[0])]
                else:
                    ivs = merged(a[0], "up" if fn == "incr" else "down")
                values[name] = ivs
                form, kind = interval_form(ivs), "interval"
            else:
                raise ValueError(f"line {d['line']}: unknown plot2d measure {fn}")
            facts[name] = {**form, "name": name, "kind": kind, "expr": show_term(e), "deg": None}
            continue
        # proves
        fn, a = e["fn"], e["args"]
        if fn in ("pos", "neg"):
            iv = region(a[1])
            ok = sp.solveset((funcs[a[0]] > 0) if fn == "pos" else (funcs[a[0]] < 0), X, sp.S.Reals).is_superset(iv)
            tex, say = shown[a[0]]
            cmp_zh, cmp_tex = ("大于零", ">0") if fn == "pos" else ("小于零", "<0")
            ends = f"{end_form(iv.start)[1]}到{end_form(iv.end)[1]}"
            spoken, board = f"在区间{ends}上，{say}{cmp_zh}", f"在 ${interval_tex(iv)}$ 上，${tex}{cmp_tex}$"
        elif fn in ("localmax", "localmin"):
            f_name, (on, x, _) = a[0], pts[a[1]]
            assert on == f_name
            d1, d2 = sp.diff(funcs[f_name], X), sp.diff(funcs[f_name], X, 2)
            ok = d1.subs(X, x) == 0 and (d2.subs(X, x) < 0 if fn == "localmax" else d2.subs(X, x) > 0)
            xf = scalar_form(x)
            word = "极大值" if fn == "localmax" else "极小值"
            spoken = f"{shown[f_name][1]} 在 x 等于{xf['spoken']}处取得{word}"
            board = f"${shown[f_name][0]}$ 在 $x={xf['latex']}$ 处取得{word}"
        else:
            raise ValueError(f"line {d['line']}: unknown plot2d relation {fn}")
        proofs[name] = {"name": name, "expr": show_term(e), "status": "proved" if ok else "refuted",
                        "spoken": spaced(spoken), "board": board}

    checks = {}
    for ch in scene["checks"]:
        want, got = scalar(ch["expr"], names), values[ch["name"]]
        checks[ch["name"]] = {"name": ch["name"], "expected": str(want), "got": str(got), "ok": bool(sp.simplify(want - got) == 0)}

    # ---- the figure
    xs = [float(x) for _, x, _ in pts.values()] + ([float(span.start), float(span.end)] if span else [])
    xs += [float(v) for fn in declared for v in crit(fn)] + [0.0]
    ys = [float(y) for _, _, y in pts.values()] + [0.0]
    (x0, x1), (y0, y1) = span_pad(xs), span_pad(ys)
    win = {"x0": x0, "x1": x1, "y0": y0, "y1": y1}
    fig_pieces = {fn: [{"x0": None if iv.start == -sp.oo else float(iv.start), "x1": None if iv.end == sp.oo else float(iv.end),
                        "dir": way, "tex": interval_tex(iv)} for iv, way in pieces(fn)] for fn in funcs}
    curves = {}
    for fn, ex in funcs.items():
        special = [float(x) for on, x, _ in pts.values() if on == fn] + [float(v) for v in crit(fn)]
        special += [float(span.start), float(span.end)] if span else []
        curves[fn] = {"tex": shown[fn][0], "paths": sample_curve(ex, win, special)}
    fig_pts = {}
    for name, (fn, x, y) in pts.items():
        fx, fy = scalar_form(x), scalar_form(y)
        fig_pts[name] = {"x": float(x), "y": float(y), "on": fn, "xtex": fx["latex"], "ytex": fy["latex"],
                         "slope": float(sp.diff(funcs[fn], X).subs(X, x))}

    # trend table of the first declared function: intervals and stationary points alternate
    main = declared[0]
    dname = next((n for n, d in ((f["name"], f) for f in scene["funcs"]) if not isinstance(d["expr"], str) and d["expr"]["args"][0] == main), None)
    dtex = shown[dname][0] if dname else f"{main}'(x)"
    math_cell = lambda s: [{"t": "math", "s": s}]  # noqa: E731
    row_x, row_d, row_f = [math_cell("x")], [math_cell(dtex)], [math_cell(shown[main][0])]
    ps, cs = pieces(main), crit(main)
    d2 = sp.diff(funcs[main], X, 2)
    for i, (iv, way) in enumerate(ps):
        row_x.append(math_cell(interval_tex(iv)))
        row_d.append(math_cell({"up": "+", "down": "-", "flat": "0"}[way]))
        row_f.append(math_cell({"up": r"\nearrow", "down": r"\searrow", "flat": r"\rightarrow"}[way]))
        if i < len(cs):
            x = cs[i]
            turn = (way, ps[i + 1][1])
            row_x.append(math_cell(scalar_form(x)["latex"]))
            row_d.append(math_cell("0"))
            value = math_cell(scalar_form(funcs[main].subs(X, x))["latex"])
            if turn == ("up", "down"):
                assert d2.subs(X, x) < 0
                row_f.append([{"t": "text", "s": "极大值 "}, *value])
            elif turn == ("down", "up"):
                assert d2.subs(X, x) > 0
                row_f.append([{"t": "text", "s": "极小值 "}, *value])
            else:
                row_f.append([{"t": "text", "s": "无极值"}])
    table = {"rows": [{"key": "x", "cells": row_x}, {"key": "d", "cells": row_d}, {"key": "f", "cells": row_f}]}

    fig = {
        "kind": "plot2d", "window": win, "xticks": int_ticks(x0, x1), "yticks": int_ticks(y0, y1),
        "curves": curves, "pts": fig_pts, "pieces": fig_pieces,
        "span": {"x0": float(span.start), "x1": float(span.end), "closed": [not span.left_open, not span.right_open],
                 "tex": interval_tex(span)} if span else None,
        "tables": {"trend": table},
    }
    result = {"name": scene["name"], "fig": fig, "pts_exact": {k: [str(x), str(y)] for k, (_, x, y) in pts.items()},
              "params": {}, "facts": facts, "proofs": proofs, "checks": checks, "warnings": [], "elapsed_ms": 0.0}

    # ---- the answers of fixtures/problems/p03_function.md
    want = EXPECT["p03"]
    show = lambda ivs: " ".join(f"({iv.start}, {iv.end})" for iv in ivs)  # noqa: E731
    assert show(values["up"]) == want["up"] and show(values["down"]) == want["down"], (values["up"], values["down"])
    assert values["fmax"] == want["fmax"] and set(values["xmax"]) == want["xmax"]
    assert values["fmin"] == want["fmin"] and set(values["xmin"]) == want["xmin"]
    assert all(p["status"] == "proved" for p in proofs.values()) and all(ch["ok"] for ch in checks.values())
    # independent re-derivation: f is increasing exactly where f' > 0
    f, g = funcs["f"], funcs["g"]
    assert sp.simplify(g - sp.diff(f, X)) == 0 and sp.expand(values["gfac"] - g) == 0
    assert sp.solveset(g > 0, X, sp.S.Reals) == sp.Union(*values["up"]) and sp.solveset(g < 0, X, sp.S.Reals) == sp.Union(*values["down"])
    for path in curves["f"]["paths"]:  # samples lie on the curve, inside the window, x ascending
        assert all(abs(float(f.subs(X, x)) - y) < 2e-3 and x0 <= x <= x1 and y0 - 1e-9 <= y <= y1 + 1e-9 for x, y in path)
        assert all(a[0] < b[0] for a, b in zip(path, path[1:]))
        assert all(any(abs(q[0] - p["x"]) < 1e-9 and abs(q[1] - p["y"]) < 1e-9 for q in path) for p in fig_pts.values())
    return c.KernelResult.model_validate(result).model_dump(mode="json")


# ---------------------------------------------------------------- chem reference

ELEMENT_ZH = {"H": "氢", "O": "氧", "K": "钾", "Mn": "锰", "Cl": "氯", "Na": "钠", "S": "硫", "N": "氮", "Fe": "铁", "Cu": "铜", "C": "碳"}
SPECIES_ZH = {"KMnO4": "高锰酸钾", "HCl": "氯化氢", "KCl": "氯化钾", "MnCl2": "氯化锰", "Cl2": "氯气", "H2O": "水"}
SOLUTION_ZH = {"HCl": "盐酸", "H2SO4": "硫酸", "HNO3": "硝酸"}  # a 浓 / 稀 tag names the solution: 浓盐酸
ALKALI, ALKALINE, HALOGEN = {"Li", "Na", "K", "Rb", "Cs"}, {"Be", "Mg", "Ca", "Sr", "Ba"}, {"Cl", "Br", "I"}
_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)|(\()|(\))(\d*)")


def parse_formula(formula: str) -> tuple[list[dict], dict[str, int], int]:
    """(display parts, atoms per element, charge) of ``KMnO4`` / ``Ca(OH)2`` / ``MnO4^-``."""
    body, _, charge = formula.partition("^")
    q = 0
    if charge:
        m = re.fullmatch(r"(\d*)([+-])", charge)
        q = int(m.group(1) or 1) * (1 if m.group(2) == "+" else -1)
    parts: list[dict] = []
    stack: list[dict[str, int]] = [{}]
    pos = 0
    for m in _TOKEN.finditer(body):
        assert m.start() == pos, f"cannot read formula {formula!r}"
        pos = m.end()
        if m.group(1):
            n = int(m.group(2) or 1)
            stack[-1][m.group(1)] = stack[-1].get(m.group(1), 0) + n
            parts.append({"s": m.group(1) + m.group(2), "el": m.group(1), "ox": None})
        elif m.group(3):
            stack.append({})
            parts.append({"s": "(", "el": None, "ox": None})
        else:
            n = int(m.group(5) or 1)
            group = stack.pop()
            for el, k in group.items():
                stack[-1][el] = stack[-1].get(el, 0) + k * n
            parts.append({"s": ")" + m.group(5), "el": None, "ox": None})
    assert pos == len(body) and len(stack) == 1, f"cannot read formula {formula!r}"
    if charge:
        parts.append({"s": "^" + charge, "el": None, "ox": None})
    return parts, stack[0], q


def species_id(formula: str) -> str:
    body, _, charge = formula.partition("^")
    sid = re.sub(r"[()\[\]]", "", body)
    if charge:
        sid += "_" + charge.replace("+", "p").replace("-", "m")
    return sid


def oxidation_states(atoms: dict[str, int], charge: int) -> dict[str, sp.Rational]:
    """Rule table of school chemistry, then the one unknown left from the sum rule."""
    if len(atoms) == 1:
        (el, n), = atoms.items()
        return {el: sp.Rational(charge, n)}
    ox: dict[str, sp.Rational] = {}
    metals_only = all(el in ALKALI | ALKALINE or el == "H" for el in atoms)
    for el in atoms:
        if el in ALKALI:
            ox[el] = sp.Integer(1)
        elif el in ALKALINE:
            ox[el] = sp.Integer(2)
        elif el == "Al":
            ox[el] = sp.Integer(3)
        elif el == "F":
            ox[el] = sp.Integer(-1)
        elif el == "H":
            ox[el] = sp.Integer(-1 if metals_only else 1)
    peroxide = set(atoms) <= {"H", "O"} | ALKALI | ALKALINE and "O" in atoms and \
        sum(ox[e] * n for e, n in atoms.items() if e != "O") - charge == atoms["O"]
    if "O" in atoms and "F" not in atoms:
        ox["O"] = sp.Integer(-1 if peroxide else -2)
    unknown = [el for el in atoms if el not in ox]
    if len(unknown) > 1 and "O" not in atoms:  # a halide: the halogen is −1
        for el in unknown:
            if el in HALOGEN:
                ox[el] = sp.Integer(-1)
        unknown = [el for el in atoms if el not in ox]
    assert len(unknown) <= 1, f"cannot assign oxidation states: {unknown} are both open"
    if unknown:
        el = unknown[0]
        ox[el] = sp.Rational(charge - sum(ox[e] * n for e, n in atoms.items() if e != el), atoms[el])
    assert sum(ox[e] * n for e, n in atoms.items()) == charge
    return ox


def kernel_chem(scene: dict) -> dict:
    rxn = scene["rxn"]
    terms = []
    for side, decls in (("l", rxn["lhs"]), ("r", rxn["rhs"])):
        for d in decls:
            parts, atoms, charge = parse_formula(d["formula"])
            ox = oxidation_states(atoms, charge)
            for p in parts:
                if p["el"]:
                    p["ox"] = ox_tex(ox[p["el"]])
            terms.append({"id": species_id(d["formula"]), "side": side, "formula": d["formula"], "tag": d["tag"],
                          "state": d["state"], "parts": parts, "atoms": atoms, "charge": charge, "ox": ox})
    ids = [t["id"] for t in terms]
    assert len(set(ids)) == len(ids), "a species appears twice"
    by_id = {t["id"]: t for t in terms}

    # ---- balance: null space of the composition matrix (one row per element, one for charge)
    elements = list(dict.fromkeys(el for t in terms for el in t["atoms"]))
    rows = [[(1 if t["side"] == "l" else -1) * t["atoms"].get(el, 0) for t in terms] for el in elements]
    rows.append([(1 if t["side"] == "l" else -1) * t["charge"] for t in terms])
    null = sp.Matrix(rows).nullspace()
    assert len(null) == 1, f"the equation has {len(null)} independent balancings"
    vec = null[0] * sp.ilcm(*[v.q for v in null[0]])
    vec = vec / sp.igcd(*[int(v) for v in vec])
    if vec[0] < 0:
        vec = -vec
    coefs = [int(v) for v in vec]
    assert all(k > 0 for k in coefs)
    for t, k in zip(terms, coefs):
        t["coef"] = k

    def atoms_of(el: str, where: str) -> int:
        if where in ("left", "right"):
            return sum(t["coef"] * t["atoms"].get(el, 0) for t in terms if t["side"] == where[0])
        return by_id[where]["coef"] * by_id[where]["atoms"].get(el, 0)

    # ---- electron bookkeeping: one reduced and one oxidised element, each with a single change
    changes = {}
    for el in elements:
        left = {t["ox"][el] for t in terms if t["side"] == "l" and el in t["atoms"]}
        right = {t["ox"][el] for t in terms if t["side"] == "r" and el in t["atoms"]}
        if left == right:
            continue
        assert len(left) == 1 and len(right - left) == 1, f"{el}: more than one change of oxidation state"
        (v,), (w,) = left, right - left
        src = next(t for t in terms if t["side"] == "l" and t["ox"].get(el) == v)
        dst = next(t for t in terms if t["side"] == "r" and t["ox"].get(el) == w)
        n = dst["coef"] * dst["atoms"][el]  # atoms that changed
        changes[el] = {"from": v, "to": w, "per": abs(v - w), "gain": w < v, "src": src, "dst": dst, "n": n, "total": n * abs(v - w)}
    gains = [el for el, ch in changes.items() if ch["gain"]]
    losses = [el for el, ch in changes.items() if not ch["gain"]]
    assert len(gains) == 1 and len(losses) == 1, changes
    red, oxi = changes[gains[0]], changes[losses[0]]
    electrons = red["total"]

    def species_spoken(t: dict) -> str:
        if t["tag"] in ("浓", "稀") and t["formula"] in SOLUTION_ZH:
            return t["tag"] + SOLUTION_ZH[t["formula"]]
        return SPECIES_ZH[t["formula"]]

    facts: dict[str, dict] = {}
    values: dict[str, sp.Expr] = {}
    for d in scene["asks"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        if fn == "ox":
            v = by_id[a[1]]["ox"][a[0]]
            form, kind = ox_form(v), "oxstate"
        elif fn in ("gain", "loss"):
            ch = changes[a[0]]
            assert ch["gain"] == (fn == "gain"), f"{a[0]} is not {'reduced' if fn == 'gain' else 'oxidised'}"
            v = ch["per"] * (by_id[a[1]]["atoms"][a[0]] if len(a) > 1 else 1)
            form, kind = count_form(int(v)), "count"
        elif fn == "lcm":
            v = sp.ilcm(*[int(values[x]) for x in a])
            form, kind = count_form(int(v)), "count"
        elif fn == "coef":
            v = sp.Integer(by_id[a[0]]["coef"])
            form, kind = count_form(int(v)), "count"
        elif fn == "transfer":
            v = sp.Integer(electrons)
            form, kind = count_form(int(v)), "count"
        elif fn == "atoms":
            v = sp.Integer(atoms_of(a[0], a[1]))
            form, kind = count_form(int(v)), "count"
        elif fn == "val":
            v = sp.nsimplify(scalar(a[0], values))
            form, kind = (count_form(int(v)), "count") if v.is_Integer and v >= 0 else (scalar_form(v), "scalar")
        elif fn == "equation":
            def side(s: str, sep: str, fmt) -> str:
                return sep.join(fmt(t) for t in terms if t["side"] == s)
            plain = lambda t: ("" if t["coef"] == 1 else str(t["coef"])) + t["formula"]  # noqa: E731
            ce = lambda t: plain(t) + {"gas": " ^", "ppt": " v", None: ""}[t["state"]]  # noqa: E731
            zh = lambda t: ("" if t["coef"] == 1 else ("两" if t["coef"] == 2 else zh_int(t["coef"])) + "个") + species_spoken(t)  # noqa: E731

            def listing(s: str) -> str:
                names = [zh(t) for t in terms if t["side"] == s]
                return names[0] if len(names) == 1 else "、".join(names[:-1]) + "和" + names[-1]

            v = None
            form = {"exact": f"{side('l', ' + ', plain)} = {side('r', ' + ', plain)}",
                    "latex": "\\ce{" + f"{side('l', ' + ', ce)} = {side('r', ' + ', ce)}" + "}",
                    "spoken": f"{listing('l')}反应，生成{listing('r')}", "float": None}
            kind = "equation"
        else:
            raise ValueError(f"line {d['line']}: unknown chem measure {fn}")
        if v is not None:
            values[d["name"]] = v
        facts[d["name"]] = {**form, "name": d["name"], "kind": kind, "expr": show_term(d["expr"]), "deg": None}
    for t in terms:  # every species and every element can be named in a slot
        facts[t["id"]] = {"exact": t["formula"], "latex": "\\ce{" + t["formula"] + "}", "spoken": species_spoken(t), "float": None,
                          "name": t["id"], "kind": "species", "expr": t["formula"], "deg": None}
    for el in elements:
        assert el not in facts
        facts[el] = {"exact": el, "latex": "\\ce{" + el + "}", "spoken": ELEMENT_ZH[el], "float": None,
                     "name": el, "kind": "element", "expr": el, "deg": None}

    proofs = {}
    for d in scene["proves"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        if fn in ("reduced", "oxidized"):
            ok = a[0] in changes and changes[a[0]]["gain"] == (fn == "reduced")
            way, what = ("降低", "被还原") if fn == "reduced" else ("升高", "被氧化")
            spoken, board = f"{ELEMENT_ZH[a[0]]}元素化合价{way}，{what}", f"$\\ce{{{a[0]}}}$ 化合价{way}，{what}"
        elif fn in ("oxidant", "reductant"):
            ch = red if fn == "oxidant" else oxi
            ok = ch["src"]["id"] == a[0]
            role = "氧化剂" if fn == "oxidant" else "还原剂"
            spoken, board = f"{species_spoken(by_id[a[0]])}是{role}", f"$\\ce{{{by_id[a[0]]['formula']}}}$ 是{role}"
        elif fn == "conserved":
            ok = red["total"] == oxi["total"]
            spoken = board = "得失电子总数相等"
        elif fn == "balanced":
            ok = all(atoms_of(el, "left") == atoms_of(el, "right") for el in elements) and \
                sum(t["coef"] * t["charge"] * (1 if t["side"] == "l" else -1) for t in terms) == 0
            spoken, board = "方程式两边各元素的原子个数相等", "两边各元素的原子个数相等"
        else:
            raise ValueError(f"line {d['line']}: unknown chem relation {fn}")
        proofs[d["name"]] = {"name": d["name"], "expr": show_term(d["expr"]), "status": "proved" if ok else "refuted",
                             "spoken": spoken, "board": board}

    checks = {}
    for ch in scene["checks"]:
        want, got = scalar(ch["expr"], values), values[ch["name"]]
        checks[ch["name"]] = {"name": ch["name"], "expected": str(want), "got": str(got), "ok": bool(want == got)}

    # ---- the figure
    def site(t: dict, el: str) -> list[int]:
        return [terms.index(t), next(i for i, p in enumerate(t["parts"]) if p["el"] == el)]

    def count_label(n: int, per) -> str:
        per = int(per)
        return (f"{n}\\times " if n != 1 else "") + (f"{per}e^-" if per != 1 else "e^-")

    bridges = [
        {"id": f"bridge({gains[0]})", "style": "double", "src": site(red["src"], gains[0]), "dst": site(red["dst"], gains[0]),
         "above": True, "label": [{"t": "text", "s": "得到 "}, {"t": "math", "s": count_label(red["n"], red["per"])}]},
        {"id": f"bridge({losses[0]})", "style": "double", "src": site(oxi["src"], losses[0]), "dst": site(oxi["dst"], losses[0]),
         "above": False, "label": [{"t": "text", "s": "失去 "}, {"t": "math", "s": count_label(oxi["n"], oxi["per"])}]},
        {"id": "wire", "style": "single", "src": site(oxi["src"], losses[0]), "dst": site(red["src"], gains[0]),
         "above": True, "label": [{"t": "math", "s": f"{electrons}e^-"}]},
    ]
    fig = {"kind": "chem", "arrow": rxn["arrow"], "bridges": bridges,
           "terms": [{k: t[k] for k in ("id", "side", "coef", "parts", "tag", "state")} for t in terms]}
    result = {"name": scene["name"], "fig": fig, "pts_exact": {}, "params": {}, "facts": facts, "proofs": proofs,
              "checks": checks, "warnings": [], "elapsed_ms": 0.0}

    # ---- the answer of fixtures/problems/p04_chem_balance.md, and conservation checked from scratch
    assert coefs == EXPECT["p04"]["coefs"] and electrons == EXPECT["p04"]["electrons"], (coefs, electrons)
    assert red["total"] == oxi["total"] == 10 and (red["n"], red["per"], oxi["n"], oxi["per"]) == (2, 5, 10, 1)
    for el in elements:
        assert atoms_of(el, "left") == atoms_of(el, "right"), el
    assert all(p["status"] == "proved" for p in proofs.values()) and all(ch["ok"] for ch in checks.values())
    assert [by_id[s]["ox"][e] for e, s in (("Mn", "KMnO4"), ("Mn", "MnCl2"), ("Cl", "HCl"), ("Cl", "Cl2"))] == [7, 2, -1, 0]
    return c.KernelResult.model_validate(result).model_dump(mode="json")


# ---------------------------------------------------------------- presentation layer -> Lesson

SLOW_ENT = re.compile(r"[a-z]\d*|arc\(.*\)|eqn|bridge\(.*\)|wire")  # curves and equations take longer to draw
SLOW_SHOW = (700, 1600)
GRID_MS = (400, 1200)
PART = re.compile(r"\{([=?])([A-Za-z]\w*)\.(\w+)(?::(\w+))?\}")


class Compiler(base.Compiler):
    """``build_golden.Compiler`` plus the v0.2 entities, ``grid`` and slots outside ``$…$``."""

    def ents(self, toks: list[str]) -> tuple[str, list[str]]:
        fig = self.k["fig"]
        assert {t.split(".", 1)[0] for t in toks} == {self.k["name"]}, toks
        ents = [t.split(".", 1)[1] for t in toks]
        for e in ents:
            m = re.fullmatch(r"(\w+)(?:\(([^)]*)\))?", e)
            assert m, e
            head, args = m.group(1), (m.group(2).split(",") if m.group(2) is not None else None)
            if fig["kind"] == "plot2d":
                ok = (args is None and (head in ("axes",) or head in fig["curves"] or head in fig["pts"]
                                        or (head == "span" and fig["span"] is not None))) \
                    or (head in ("arc", "zone") and len(args) == 2 and args[0] in fig["pieces"]
                        and 1 <= int(args[1]) <= len(fig["pieces"][args[0]])) \
                    or (head in ("drop", "level") and len(args) == 1 and args[0] in fig["pts"]) \
                    or (head == "tan" and len(args) == 1 and fig["pts"].get(args[0], {}).get("slope") is not None)
            else:
                ids = [t["id"] for t in fig["terms"]]
                els = {p["el"] for t in fig["terms"] for p in t["parts"] if p["el"]}
                has = lambda el, sid: any(p["el"] == el for t in fig["terms"] if t["id"] == sid for p in t["parts"])  # noqa: E731
                ok = (args is None and (head in ("eqn", "eqsign", "coefs") or head in ids
                                        or (head == "wire" and any(b["id"] == "wire" for b in fig["bridges"])))) \
                    or (head == "coef" and len(args) == 1 and args[0] in ids) \
                    or (head == "ox" and ((len(args) == 1 and args[0] in els) or (len(args) == 2 and has(args[0], args[1])))) \
                    or (head == "bridge" and any(b["id"] == e for b in fig["bridges"]))
            assert ok, f"unknown {fig['kind']} entity {e}"
        return self.k["name"], ents

    def runs(self, text: str) -> list[dict]:
        """jot payload -> runs, as ``boardscript.compiler._runs``: a value slot outside ``$…$`` is
        math, a proof slot outside math is spliced in as board source. Math directly after math is
        one run (``$x_1=${=G.x1}`` -> ``x_1=-1``), so that the ``=`` is spaced on both sides."""
        runs: list[dict] = []
        state = {"math": False, "buf": ""}

        def flush(kind: str) -> None:
            buf = state["buf"]
            if buf and kind == "math":
                assert not re.search(r"[一-鿿]", buf), f"CJK inside math: {buf}"
            if buf and runs and runs[-1]["t"] == kind:
                runs[-1]["s"] += buf
            elif buf:
                runs.append({"t": kind, "s": buf})
            state["buf"] = ""

        def feed(src: str) -> None:
            for i, piece in enumerate(src.split("$")):
                if i:
                    flush("math" if state["math"] else "text")
                    state["math"] = not state["math"]
                state["buf"] += piece

        pos = 0
        for m in PART.finditer(text):
            feed(text[pos:m.start()])
            pos = m.end()
            if state["math"]:
                state["buf"] += self.slot(m, "tex")
            elif m.group(1) == "=":
                flush("text")
                state["buf"] = self.slot(m, "tex")
                flush("math")
            else:
                feed(self.slot(m, "board"))
        feed(text[pos:])
        assert not state["math"], f"unpaired $ in {text!r}"
        flush("text")
        return runs

    def action(self, verb: str, rest: str) -> dict:
        body, _, text = rest.partition(":=")
        body, text = body.strip(), text.strip()
        if verb == "jot":
            return {"k": "text", "role": body, "runs": self.runs(text)}
        if verb == "grid":
            ref, *opts = body.split()
            fig, table = ref.split(".")
            assert fig == self.k["name"], ref
            rows = self.k["fig"]["tables"][table]["rows"]
            kv = dict(o.split("=", 1) for o in opts)
            assert set(kv) <= {"row", "col", "to"} and ("to" not in kv or "col" in kv), opts
            keys = [r["key"] for r in rows]
            rsel = [keys.index(kv["row"])] if "row" in kv else list(range(len(rows)))
            ncol = len(rows[0]["cells"])
            csel = list(range(int(kv["col"]), int(kv.get("to", kv["col"])) + 1)) if "col" in kv else list(range(ncol))
            assert csel and all(1 <= col < ncol for col in csel if "col" in kv), opts
            cells = sorted({(r, col) for r in rsel for col in csel} | {(r, 0) for r in rsel})
            return {"k": "fig.grid", "fig": fig, "table": table, "cells": [list(x) for x in cells]}
        if verb == "meas":
            lhs, _, val = body.partition("=")
            fig, ents = self.ents(lhs.split())
            assert all(e in self.k["fig"].get("pts", {}) for e in ents), "meas labels points of a plot2d figure"
            return {"k": "fig.meas", "fig": fig, "ents": ents, "tex": base.SLOT.sub(lambda m: self.slot(m, "tex"), val.strip())}
        op = super().action(verb, rest)
        assert op["k"] not in ("fig.mark", "fig.view"), f"{verb}: not available on a {self.k['fig']['kind']} figure"
        return op

    def utt(self, uid: str, text: str, actions: list[tuple[int, str, str]]) -> dict:
        say, cues = self.say(text)
        times, dur = base.interp_times(say)
        ops = []
        for n, (cue, verb, rest) in enumerate(actions, 1):
            at = cues[cue]
            ops.append({"id": f"{uid}.{n}", "at": at, "t": base.time_at(times, dur, at), "dur": 0, **self.action(verb, rest)})
        starts = sorted({o["t"] for o in ops} | {dur})
        for o in ops:
            gap = next((t for t in starts if t > o["t"]), dur) - o["t"]
            if o["k"] == "text":
                n = base.glyphs(o["runs"])
                lo, hi = base.TEXT_MS[0] * n, base.TEXT_MS[1] * n
            elif o["k"] == "fig.grid":
                lo, hi = GRID_MS
            elif o["k"] == "fig.show" and any(SLOW_ENT.fullmatch(e) for e in o["ents"]):
                lo, hi = SLOW_SHOW
            else:
                lo, hi = base.DUR[o["k"]]
            o["dur"] = int(min(max(gap, lo), hi))
            if o["k"] in ("text", "math"):
                o["dur"] = min(o["dur"], dur + base.TAIL_MS - o["t"])
        return {"id": uid, "say": say, "audio": None, "dur": dur, "timing": "interp", "times": times, "ops": ops}


def check_numbers(script_path: Path, problem_text: str) -> None:
    """Rule 2 on the hand-written lesson: an Arabic number in a say line or a jot line must be in
    the problem text (after NFKC); everything computed comes from a slot."""
    allowed = set(re.findall(r"\d+(?:\.\d+)?", unicodedata.normalize("NFKC", problem_text)))
    for no, raw in enumerate(script_path.read_text(encoding="utf-8").splitlines(), 1):
        s = raw.strip()
        if s.startswith(">") or re.match(r"@\d+\s+jot\b", s):
            body = PART.sub("", re.sub(r"^@\d+\s+jot\s+\w+\s*:=", "", s) if s.startswith("@") else re.sub(r"@\d+", "", s))
            bad = set(re.findall(r"\d+(?:\.\d+)?", body)) - allowed
            assert not bad, f"{script_path.name}:{no}: number {sorted(bad)} is neither in the problem text nor a slot"


# ---------------------------------------------------------------- output


def dump(obj) -> str:
    """``build_golden.dump`` with curve samples eight to a line."""
    def enc(o, ind, key=None):
        pad = "  " * ind
        compact = json.dumps(o, ensure_ascii=False, separators=(", ", ": "))
        if not isinstance(o, (dict, list)) or not o or len(compact) + 2 * ind < 150:
            return compact
        if isinstance(o, dict):
            items = [f"{pad}  {json.dumps(k, ensure_ascii=False)}: {enc(v, ind + 1, k)}" for k, v in o.items()]
            return "{\n" + ",\n".join(items) + f"\n{pad}}}"
        if key == "times" or (o and all(isinstance(x, list) and len(x) == 2 and all(isinstance(v, float) for v in x) for x in o)):
            per = 10 if key == "times" else 8
            rows = [", ".join(json.dumps(x, separators=(",", ":")) for x in o[i:i + per]) for i in range(0, len(o), per)]
            return "[\n" + ",\n".join(f"{pad}  {r}" for r in rows) + f"\n{pad}]"
        return "[\n" + ",\n".join(f"{pad}  {enc(v, ind + 1, key)}" for v in o) + f"\n{pad}]"
    return enc(obj, 0) + "\n"


def build(pid: str) -> dict[str, dict]:
    script = base.read_script(SCRIPTS / f"{pid}.bs")
    scene = parse_scene(script["fig"])
    kernel = kernel_plot(scene) if scene["kind"] == "plot2d" else kernel_chem(scene)
    index = json.loads((GOLDEN / f"{PROBLEMS[pid]}.index.json").read_text(encoding="utf-8"))
    check_numbers(SCRIPTS / f"{pid}.bs", "\n".join(ln["text"] for b in index["blocks"] for ln in b["lines"]))
    comp = Compiler(kernel, script["use"], index)
    stanzas, qas = [], []
    for sec in script["sections"]:
        prefix = sec["id"] if sec["type"] == "stanza" else f"qa.{sec['id']}"
        utts = [comp.utt(f"{prefix}.u{i}", u["text"], u["actions"]) for i, u in enumerate(sec["utts"], 1)]
        if sec["type"] == "stanza":
            stanzas.append({"id": sec["id"], "title": sec["tail"], "utts": utts})
        else:
            assert sec["id"].startswith("_") or 1 <= len(utts) <= 3, f"qa {sec['id']}: 1–3 sentences"
            qas.append({"id": sec["id"], "triggers": [t.strip() for t in sec["tail"].split("|") if t.strip()], "utts": utts})
    text = "\n".join(ln["text"] for b in index["blocks"] for ln in b["lines"])
    lesson = {"v": c.CONTRACT_VERSION, "id": script["id"], "title": script["title"], "column_w": c.COLUMN_W, "warnings": [],
              "materials": {script["use"]: {"id": index["material"], "kind": "photo", "pages": index["pages"], "text": text}},
              "figs": {kernel["name"]: kernel["fig"]}, "stanzas": stanzas, "qas": qas}
    lesson = base.v06_timing(c.Lesson.model_validate(lesson).model_dump(mode="json"))  # v0.6 bake (§5.2)
    # rule 6: every ask is used by a slot or by another statement
    src = (SCRIPTS / f"{pid}.bs").read_text(encoding="utf-8")
    for ask in scene["asks"]:
        used = len(re.findall(rf"\{{=\w+\.{ask['name']}(?::\w+)?\}}", src)) + len(re.findall(rf"[(,\s\-*+/]{ask['name']}[),\s\-*+/^]", src.split("\nstanza ")[0])) - 1
        assert used >= 1 or any(ch["name"] == ask["name"] for ch in scene["checks"]), f"ask {ask['name']} is never used"
    return {"scene": scene, "kernel": kernel, "lesson": lesson}


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for pid in PROBLEMS:
        out = build(pid)
        for name, obj in out.items():
            path = GOLDEN / f"{pid}.{name}.json"
            text = dump(obj)
            assert json.loads(text) == obj
            if check:
                if not path.exists() or path.read_text(encoding="utf-8") != text:
                    stale.append(path.name)
                continue
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        if check:
            continue
        lesson, kernel = out["lesson"], out["kernel"]
        n_utt = sum(len(b["utts"]) for b in lesson["stanzas"])
        total = sum(u["dur"] for b in lesson["stanzas"] for u in b["utts"])
        print(f"  {pid}: {len(lesson['stanzas'])} stanzas, {n_utt} utts, {total / 1000:.1f}s silent, {len(lesson['qas'])} qa")
        for name, f in kernel["facts"].items():
            print(f"    {name:8s} {f['kind']:9s} {f['exact']:50s} {f['spoken']:24s} {f['latex']}")
        for name, p in kernel["proofs"].items():
            print(f"    {name:8s} {p['status']:9s} {p['spoken']}   |   {p['board']}")
    if stale:
        print("stale golden files (run fixtures/tools/build_golden_v02.py):", *stale, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
