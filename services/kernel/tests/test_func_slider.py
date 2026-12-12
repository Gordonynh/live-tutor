"""v0.8 slider families of the plot2d kernel (WP8-E; docs/handoff/V08-0.md §2.2, §3.3; docs/handoff/V08-E.md).

What is tested: ``param a in [lo, hi] step s [= v]`` gives every curve that uses ``a`` a ``PlotCurve.family`` with the
exact values, labels, the default's index and one path list per value; ``family.paths[at]`` is ``PlotCurve.paths``;
every fact, point, piece, table and check is the one of the default value (as if the script had written the number);
one window for every value; the limits (at most 41 values, whole number of steps, default one of the values) are
errors with the ``param`` line; ``cover_keys`` (general tier) keeps the families and resamples them."""

from __future__ import annotations

import math
import time

import pytest

from contracts import KernelResult, PlotFig
from kernel import Kernel, func
from kernel import func_plot as fp
from kernel.errors import KernelError

call = lambda f, *a: {"fn": f, "args": list(a), "kw": {}}  # noqa: E731


def scene(body: str, slider: tuple | None, *, deriv: bool = False, more: tuple = (), lets: tuple = (), asks: tuple = (),
          proves: tuple = (), checks: tuple = (), span: tuple | None = None, name: str = "a") -> dict:
    line = iter(range(3, 99))
    funcs = [{"name": "f", "var": "x", "expr": body, "line": 1}]
    if deriv:
        funcs.append({"name": "g", "var": "x", "expr": call("deriv", "f"), "line": 2})
    funcs += [{"name": n, "var": "x", "expr": b, "line": next(line)} for n, b in more]
    out = {
        "name": "G", "kind": "plot2d", "funcs": funcs,
        "span": None if span is None else {"lo": span[0], "hi": span[1], "closed": [True, True], "line": next(line)},
        "lets": [{"name": n, "expr": call("at", "f", x), "line": next(line)} for n, x in lets],
        "asks": [{"name": n, "expr": call(*c), "line": next(line)} for n, c in asks],
        "proves": [{"name": n, "expr": call(*c), "line": next(line)} for n, c in proves],
        "checks": [{"name": n, "expr": e, "line": next(line)} for n, e in checks],
    }
    if slider is not None:
        lo, hi, step, *default = slider
        out["sliders"] = [{"name": name, "lo": lo, "hi": hi, "step": step, "line": 50,
                           **({"default": default[0]} if default else {})}]
    return out


def solve(sc: dict) -> KernelResult:
    func._cache.clear()
    return Kernel().evaluate(sc)


def err(sc: dict) -> KernelError:
    func._cache.clear()
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(sc)
    return e.value


def near(paths, f, tol=2e-3) -> bool:
    return all(abs(f(x) - y) < tol for path in paths for x, y in path)


# ---------------------------------------------------------------- the family


def test_family_shape_and_default_paths():
    r = solve(scene("a*x^2 + 1", ("-2", "2", "1/2", "1"), deriv=True))
    c = r.fig.curves["f"]
    fam = c.family
    assert fam is not None and fam.param == "a" and fam.tex == "a"
    assert fam.values == [-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2]
    assert fam.labels == ["-2", "-\\frac{3}{2}", "-1", "-\\frac{1}{2}", "0", "\\frac{1}{2}", "1", "\\frac{3}{2}", "2"]
    assert fam.at == 6 and fam.paths[fam.at] == c.paths and len(fam.paths) == len(fam.values)
    w = r.fig.window
    for v, paths in zip(fam.values, fam.paths):
        assert near(paths, lambda x, v=v: v * x * x + 1)
        for path in paths:
            assert all(a[0] < b[0] for a, b in zip(path, path[1:]))
            assert all(w.x0 <= x <= w.x1 and w.y0 <= y <= w.y1 for x, y in path)
    # the derivative uses the parameter too: its family is 2·a·x
    g = r.fig.curves["g"].family
    assert g is not None and g.at == 6 and all(near(p, lambda x, v=v: 2 * v * x) for v, p in zip(g.values, g.paths))
    PlotFig.model_validate(r.fig.model_dump())  # round trip through the contract


def test_default_absent_is_lo_and_unused_param_gives_no_family():
    r = solve(scene("k*x", ("0", "3", "1"), more=(("h", "x^2"),), name="k"))
    assert r.fig.curves["f"].family.at == 0 and r.fig.curves["f"].family.values == [0, 1, 2, 3]
    assert r.fig.curves["h"].family is None and "family" not in r.fig.curves["h"].model_dump_json()
    assert r.fig.curves["f"].paths == r.fig.curves["f"].family.paths[0]


def test_no_slider_no_family_key():
    r = solve(scene("x^2 - 1", None, deriv=True))
    assert "family" not in r.model_dump_json() and "sliders" not in str(scene("x", None))


def test_exact_values_with_pi_and_subscript_name():
    r = solve(scene("sin(x + a1)", ("-pi", "pi", "pi/4", "0"), name="a1"))
    fam = r.fig.curves["f"].family
    assert fam.tex == "a_{1}" and len(fam.values) == 9 and fam.at == 4
    assert fam.labels[0] == "-\\pi" and fam.labels[1] == "-\\frac{3 \\pi}{4}" and fam.labels[-1] == "\\pi"
    assert math.isclose(fam.values[1], -3 * math.pi / 4)
    assert all(near(p, lambda x, v=v: math.sin(x + v)) for v, p in zip(fam.values, fam.paths))


# ---------------------------------------------------------------- narration numbers stay default-value slots


def test_everything_stated_is_the_default_value():
    """The slider scene states exactly what the scene with the default value written in states: facts, points,
    pieces, the trend table, checks, proofs. A point (guided window) makes the window the same too, so even the
    default curve's samples are identical."""
    common = dict(deriv=True, lets=(("A", "1"),), asks=(("m", ("min", "f", "span")), ("v", ("value", "f", "2")),
                                                         ("up", ("incr", "f"))),
                  proves=(("p", ("localmin", "f", "A")),), checks=(("v", "13"),), span=("-1", "2"))
    with_slider = solve(scene("a*x^2 - 2*a*x + 5", ("1", "5", "1", "4"), **common))
    literal = solve(scene("4*x^2 - 8*x + 5", None, **common))
    a, b = with_slider.model_dump(), literal.model_dump()
    for key in ("facts", "proofs", "checks", "pts_exact", "params", "warnings"):
        assert a[key] == b[key], key
    for key in ("window", "xticks", "yticks", "pts", "pieces", "span", "tables"):
        assert a["fig"][key] == b["fig"][key], key
    assert a["fig"]["curves"]["f"]["paths"] == b["fig"]["curves"]["f"]["paths"]
    assert with_slider.facts["m"].latex == "1" and with_slider.facts["v"].latex == "5"
    assert with_slider.checks["v"].ok is False  # 13 is the value at a = 5… the kernel value (default a = 4) is kept


def test_holds_is_at_the_default():
    sc = scene("a*x", ("-1", "1", "1", "1"), span=("0", "1"))
    assert func.holds(sc, call("rising", "f", "span")) is True  # a = 1: rising; a = -1 would fall
    assert func.holds(sc, call("falling", "f", "span")) is False


def test_param_outside_func_bodies_is_an_error_that_says_why():
    e = err(scene("a*x", ("0", "2", "1", "1"), asks=(("v", ("value", "f", "a")),)))
    assert e.line == 3 and "only be used in func bodies" in e.msg and "1" in e.msg


# ---------------------------------------------------------------- one window for every value


def test_window_holds_every_value_without_points():
    plain = solve(scene("x^2 + 1", None)).fig.window
    w = solve(scene("a*x^2 + 1", ("-2", "2", "1/2", "1"))).fig.window
    assert (w.x0, w.x1) == (plain.x0, plain.x1)
    assert w.y0 < plain.y0 - 3 and w.y1 >= plain.y1  # the downward parabolas (a < 0) are in view too


def test_switching_value_never_changes_anything_but_the_paths():
    r = solve(scene("x^2 + a", ("-3", "3", "1", "0"), deriv=True))
    fam = r.fig.curves["f"].family
    # the window is one: every family's samples lie in it
    w = r.fig.window
    assert all(w.y0 <= y <= w.y1 for p in fam.paths for path in p for _, y in path)
    # g = 2x does not use a after the derivative… but it comes from f, which does: same paths for every value
    g = r.fig.curves["g"].family
    assert g is not None and all(p == g.paths[g.at] for p in g.paths)


# ---------------------------------------------------------------- limits (errors on the param line)


@pytest.mark.parametrize("slider, words", [
    (("-2", "2", "1/20"), ("81 values", "at most 41", "larger step")),
    (("0", "1", "1/3", "1/2"), ("default", "not one of the values")),
    (("0", "1", "0.3"), ("whole number of steps",)),
    (("2", "2", "1"), ("not smaller",)),
    (("0", "2", "-1"), ("positive",)),
    (("0", "2", "0"), ("positive",)),
    (("0", "2", "1", "3"), ("not one of the values",)),
])
def test_slider_limits(slider, words):
    e = err(scene("a*x", slider))
    assert e.line == 50, e
    for w in words:
        assert w in e.msg, e.msg


def test_41_values_is_the_limit_and_fast():
    r = solve(scene("a*x^3 - x", ("-2", "2", "1/10", "1"), deriv=True, more=(("h", "sin(a*x)"),)))
    assert len(r.fig.curves["f"].family.values) == 41 == func.SLIDER_MAX
    t = time.perf_counter()
    solve(scene("a*x^3 - x", ("-2", "2", "1/10", "1"), deriv=True, more=(("h", "sin(a*x)"),)))
    assert time.perf_counter() - t < 1.5
    assert err(scene("a*x", ("-2", "2", "4/41"))).line == 50


def test_a_value_where_the_body_is_undefined_is_named():
    e = err(scene("ln(a)*x", ("0", "2", "1", "1")))
    assert e.line == 1 and "a = 0" in e.msg and "range of param a" in e.msg
    e = err(scene("a^x", ("-1", "2", "1", "2")))
    assert e.line == 1 and "a = -1" in e.msg


def test_name_clashes():
    sc = scene("a*x", ("0", "1", "1"), name="f")
    assert "already a function name" in err(sc).msg
    sc = scene("x", ("0", "1", "1"), name="x")
    assert "bad param name" in err(sc).msg
    sc = scene("a*x", ("0", "1", "1"))
    sc["sliders"].append({**sc["sliders"][0], "name": "b", "line": 51})
    assert err(sc).line == 51
    sc = scene("a*x", ("0", "1", "1"), lets=(("A", "1"),))
    sc["asks"] = [{"name": "a", "expr": call("value", "f", "1"), "line": 9}]
    assert "defined twice" in err(sc).msg


# ---------------------------------------------------------------- general tier: cover_keys keeps the families


def test_cover_keys_resamples_the_families():
    sc = scene("a*(x - 6)^2 - 1", ("1", "3", "1", "1"))
    r = Kernel().cover_keys(sc)
    assert r.widened
    fig = r.result.fig
    fam = fig.curves["f"].family
    assert fam is not None and fam.paths[fam.at] == fig.curves["f"].paths
    w = fig.window
    assert w.x1 > 6
    for v, paths in zip(fam.values, fam.paths):
        assert near(paths, lambda x, v=v: v * (x - 6) ** 2 - 1)
        assert all(w.x0 <= x <= w.x1 and w.y0 <= y <= w.y1 for path in paths for x, y in path)


def test_cover_keys_without_slider_unchanged():
    sc = scene("(x - 6)^2 - 1", None)
    r = Kernel().cover_keys(sc)
    assert "family" not in r.result.model_dump_json()


def test_family_paths_helper_reuses_the_default():
    import sympy as sp
    from kernel.func_expr import X
    win = {"x0": -2.0, "x1": 2.0, "y0": -2.0, "y1": 2.0}
    default = fp.sample_curve(fp.numeric(X), win, {})
    out = func.family_paths([X * 0, X, 2 * X], 1, default, [sp.Integer(1)], win)
    assert out[1] is default and len(out) == 3
    assert [1.0, 2.0] in out[2][0]  # span end 1 is a sample


# ---------------------------------------------------------------- through the compiler, real kernel


def test_compiled_lesson_says_the_default_and_carries_the_family():
    from boardscript import compile

    src = ("lesson t t\nfig G plot2d\n  func f(x) = a*x^2 - 2\n  param a in [1, 3] step 1/2 = 2\n  ask m = value(f, 1)\n"
           "stanza b1 t\n> 这个值等于{=G.m}。@1\n@1 show G.axes G.f\nqa _fallback\n> 好。\n")
    lesson = compile(src, Kernel(), problem_text="f(x)=ax^2-2，求 f(1)")
    fig = lesson.figs["G"]
    fam = fig.curves["f"].family
    assert fam.values == [1, 1.5, 2, 2.5, 3] and fam.at == 2 and fam.paths[2] == fig.curves["f"].paths
    utt = lesson.stanzas[0].utts[0]
    assert utt.say == "这个值等于零。"  # 2·1² − 2 = 0 at the default a = 2 (not 1·1² − 2 = −1 at lo)
