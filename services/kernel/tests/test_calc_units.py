"""calc with units (docs/V05-ARCH.md §9.4 WP8-H, docs/handoff/V08-0.md §2.3 / §3.5): the unit table from
sympy.physics.units, unit literals of let / var / check, coherent SI inside, the dimension pass (inconsistent →
KernelError on the line), Fact.unit and the magnitudes in it, check, holds and dual@v1 across units."""

from __future__ import annotations

import pytest
import sympy as sp

from boardscript.parser import UNIT_WORDS as PARSER_WORDS
from contracts import CalcScene
from kernel import Kernel, KernelError
from kernel import calc
from kernel import calc_units as cu


def C(fn: str, *args: str) -> dict:
    return {"fn": fn, "args": list(args), "kw": {}}


def scene(asks=(), vars=(), funcs=(), lets=(), proves=(), checks=(), name="W") -> dict:
    """Lines in the order vars, lets, funcs, asks, proves, checks; an optional unit as the last item of a var / let / check tuple."""
    ln = iter(range(1, 999))

    def unit(d: dict, rest: tuple) -> dict:
        if rest and rest[0]:
            d["unit"] = rest[0]
        return d

    return {"name": name, "kind": "calc",
            "vars": [unit({"name": v[0], "domain": v[1], "cond": v[2], "line": next(ln)}, v[3:]) for v in vars],
            "lets": [unit({"name": v[0], "expr": v[1], "line": next(ln)}, v[2:]) for v in lets],
            "funcs": [{"name": n, "var": v, "expr": e, "line": next(ln)} for n, v, e in funcs],
            "asks": [{"name": n, "expr": c, "line": next(ln)} for n, c in asks],
            "proves": [{"name": n, "expr": C("holds", r), "line": next(ln)} for n, r in proves],
            "checks": [unit({"name": v[0], "expr": v[1], "line": next(ln)}, v[2:]) for v in checks]}


THROW = scene(
    vars=[("t", "pos", None, "s")],
    lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2"), ("h", "15", "m")],
    funcs=[("y", "t", "v0*t - g*t^2/2")],
    asks=[("hm", C("value", "v0^2/(2*g)")), ("t1", C("value", "2*v0/g")), ("ts", C("solve", "eq(y(t), h)", "t")),
          ("x", C("value", "v0*t - g*t^2/2")), ("e", C("value", "gt(hm, h)"))],
    checks=[("hm", "20", "m")])


@pytest.fixture(scope="module")
def k():
    return Kernel()


# ------------------------------------------------------------------ the unit table


def test_unit_words_are_the_parsers():
    assert cu.UNIT_WORDS == PARSER_WORDS
    for w in sorted(cu.UNIT_WORDS):
        u = cu.parse_unit(w)  # every word of the grammar has a conversion (or the kernel says so with a line)
        assert u.scale > 0 and u.scale.is_Rational, w


@pytest.mark.parametrize("form,scale,dim,si", [
    ("m/s^2", 1, (1, 0, -2), "m/s^2"), ("km/h", sp.Rational(5, 18), (1, 0, -1), "m/s"),
    ("kg*m/s^2", 1, (1, 1, -2), "N"), ("kN", 1000, (1, 1, -2), "N"), ("g", sp.Rational(1, 1000), (0, 1, 0), "kg"),
    ("min", 60, (0, 0, 1), "s"), ("mL", sp.Rational(1, 10**6), (3, 0, 0), "m^3"), ("s^-1", 1, (0, 0, -1), "s^-1"),
    ("m/s/s", 1, (1, 0, -2), "m/s^2"), ("eV", sp.Rational("1.602176634e-19"), (2, 1, -2), "J"),
    ("J/s", 1, (2, 1, -3), "W"), ("rad", 1, (0, 0, 0), None),
])
def test_parse_unit(form, scale, dim, si):
    u = cu.parse_unit(form)
    assert u.scale == scale and u.dim[:3] == tuple(sp.Integer(x) for x in dim) and cu.si_form(u.dim) == si


@pytest.mark.parametrize("bad", ["t", "m/", "furlong", "m^0", "m^x", ""])
def test_parse_unit_refuses(bad):
    with pytest.raises(KernelError):
        cu.parse_unit(bad)


def test_split_and_markers():
    L, M, T = cu.MARK[:3]
    s = cu.split(20 * L / T * 3 * T - 5 * L)
    assert (s.mag, s.dim[:3]) == (55, (1, 0, 0))
    with pytest.raises(cu.DimError) as e:
        cu.split(20 * L + 3 * T)
    assert e.value.kind == "conflict" and "相加" in e.value.msg
    with pytest.raises(cu.DimError) as e:
        cu.split(20 * L + 3)
    assert e.value.kind == "mixed"
    with pytest.raises(cu.DimError):
        cu.split(sp.sin(2 * L))
    assert cu.split(sp.sqrt(300 * L**2 / T**2)).dim[:3] == (1, 0, -1)
    assert cu.describe(cu.parse_unit("m/s").dim) == "速度（m/s）" and cu.describe(cu.ZERO) == "纯数"


# ------------------------------------------------------------------ calc with units


def test_throw_facts_carry_units(k):
    f = k.evaluate(CalcScene.model_validate(THROW)).facts
    assert (f["hm"].exact, f["hm"].unit, f["hm"].spoken) == ("20", "m", "二十")
    assert (f["t1"].exact, f["t1"].unit) == ("4", "s")
    assert (f["ts"].kind, f["ts"].exact, f["ts"].unit) == ("set", "{1, 3}", "s")
    assert f["x"].kind == "expr" and f["x"].unit == "m" and sp.simplify(sp.sympify(f["x"].exact) - sp.sympify("20*t-5*t**2")) == 0
    assert f["e"].kind == "truth" and f["e"].unit is None
    assert "unit" not in f["e"].model_dump()
    r = k.evaluate(CalcScene.model_validate(THROW))
    assert r.checks["hm"].ok and (r.checks["hm"].expected, r.checks["hm"].got) == ("20", "20") and not r.warnings


def test_units_are_converted_to_si_and_back(k):
    sc = scene(vars=[("t", "pos", None, "s")], lets=[("u", "72", "km/h"), ("d", "1.5", "km")],
               asks=[("tt", C("value", "d/u")), ("ss", C("value", "u*t")), ("q", C("solve", "eq(u*t, d)", "t"))])
    f = k.evaluate(CalcScene.model_validate(sc)).facts
    # d/u is a time: no time unit is written, so it is shown in s (75 s); u*t is a length, shown in km (the first
    # length unit the block writes): 20 m/s * t s = t/50 km
    assert (f["tt"].exact, f["tt"].unit) == ("75", "s")
    assert f["ss"].unit == "km" and sp.simplify(sp.sympify(f["ss"].exact) - sp.sympify("t/50")) == 0
    assert (f["q"].exact, f["q"].unit) == ("{75}", "s")


def test_check_unit_sets_the_shown_unit(k):
    sc = scene(lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")], asks=[("hm", C("value", "v0^2/(2*g)"))],
               checks=[("hm", "2000", "cm")])
    r = k.evaluate(CalcScene.model_validate(sc))
    assert (r.facts["hm"].exact, r.facts["hm"].unit) == ("2000", "cm") and r.checks["hm"].ok
    sc["checks"][0]["expr"] = "1999"
    r = k.evaluate(CalcScene.model_validate(sc))
    assert not r.checks["hm"].ok and r.checks["hm"].got == "2000"
    assert r.warnings == ["check hm: script claims 1999, kernel computed 2000; kernel value kept"]


def test_unknown_in_its_own_unit(k):
    # t is in minutes: the condition is in minutes, solutions and expressions are shown with t in minutes
    sc = scene(vars=[("t", "pos", "> 1", "min")], lets=[("a", "1", "m/s^2"), ("d", "7200", "m")],
               asks=[("x", C("value", "a*t^2/2")), ("q", C("solve", "eq(a*t^2/2, d)", "t"))])
    f = k.evaluate(CalcScene.model_validate(sc)).facts
    assert f["x"].unit == "m" and sp.simplify(sp.sympify(f["x"].exact) - sp.sympify("1800*t**2")) == 0
    assert (f["q"].exact, f["q"].unit) == ("{2}", "min")


def test_system_of_unknowns_with_units(k):
    sc = scene(vars=[("a", "real", None, "m"), ("b", "real", None, "m")], lets=[("s", "10", "m"), ("d", "2", "m")],
               asks=[("p", C("solve", "all(eq(a+b, s), eq(a-b, d))", "a", "b"))])
    f = k.evaluate(CalcScene.model_validate(sc)).facts
    assert f["p"].unit == "m" and f["p"].exact.replace(" ", "") in ("{(6,4)}", "{(6, 4)}".replace(" ", ""))


@pytest.mark.parametrize("ask,line_msg", [
    (C("value", "v0 + t"), "把时间（s）和速度（m/s）相加"),
    (C("value", "v0*t - 5"), "纯数要先写成带单位的 let"),
    (C("value", "sin(v0)"), "里要是纯数"),
    (C("value", "t^v0"), "指数里不能有单位"), (C("value", "v0^t"), "指数里不能有单位"),
    (C("solve", "eq(v0*t, 15)", "t"), "两边量纲不一致"),
    (C("value", "y(2)"), "自变量是时间（s）"),
    (C("value", "y", "v0"), "自变量是时间（s）"),
    (C("sum", "v0*k", "k", "1", "t"), "上下限"),
])
def test_inconsistent_dimensions_are_errors(k, ask, line_msg):
    sc = scene(vars=[("t", "pos", None, "s")], lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")],
               funcs=[("y", "t", "v0*t - g*t^2/2")], asks=[("bad", ask)])
    with pytest.raises(KernelError) as e:
        k.evaluate(CalcScene.model_validate(sc))
    assert e.value.line == 5 and line_msg in e.value.msg, e.value.msg


def test_zero_is_dimension_free(k):
    sc = scene(vars=[("t", "pos", None, "s")], lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")],
               asks=[("q", C("solve", "eq(v0 - g*t, 0)", "t")), ("r", C("roots", "v0*t - g*t^2/2", "t"))],
               proves=[("p", "gt(v0, 0)")])
    r = k.evaluate(CalcScene.model_validate(sc))
    assert (r.facts["q"].exact, r.facts["q"].unit) == ("{2}", "s") and r.facts["r"].exact == "{4}"
    assert r.proofs["p"].status == "proved"


@pytest.mark.parametrize("check,msg", [
    (("hm", "20"), "check 的值后面要写单位"),
    (("hm", "20", "s"), "量纲不一致"),
    (("k2", "2", "m"), "量纲不一致"),
])
def test_check_dimensions(k, check, msg):
    sc = scene(lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")],
               asks=[("hm", C("value", "v0^2/(2*g)")), ("k2", C("value", "2"))], checks=[check])
    with pytest.raises(KernelError) as e:
        k.evaluate(CalcScene.model_validate(sc))
    assert msg in e.value.msg and e.value.line == 5


def test_bad_units_in_statements(k):
    with pytest.raises(KernelError) as e:
        k.evaluate(CalcScene.model_validate(scene(lets=[("v0", "20", "m/fortnight")], asks=[("a", C("value", "v0"))])))
    assert e.value.line == 1 and "不认识的单位" in e.value.msg
    with pytest.raises(KernelError) as e:
        k.evaluate(CalcScene.model_validate(scene(vars=[("n", "int", "> 0", "min")], asks=[("a", C("value", "n"))])))
    assert e.value.line == 1


def test_derivative_and_integral_dimensions(k):
    sc = scene(vars=[("t", "pos", None, "s")], lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2"), ("t2", "2", "s")],
               funcs=[("y", "t", "v0*t - g*t^2/2")],
               asks=[("v", C("deriv", "y")), ("a", C("deriv", "v0*t - g*t^2/2", "t", "2")),
                     ("s", C("integral", "v0 - g*t", "t", "0", "t2"))])
    f = k.evaluate(CalcScene.model_validate(sc)).facts
    assert f["v"].unit == "m/s" and f["a"].unit == "m/s^2" and f["a"].exact == "-10"
    assert (f["s"].exact, f["s"].unit) == ("20", "m")
    sc["asks"][-1]["expr"] = C("integral", "v0 - g*t", "t", "0", "2")  # a bare bound: write it as a let with s
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(CalcScene.model_validate(sc))
    assert "积分的上下限" in e.value.msg


def test_holds_checks_dimensions():
    st = CalcScene.model_validate(THROW)
    assert calc.holds(st, C("gt", "hm", "h")) is True
    with pytest.raises(KernelError):
        calc.holds(st, C("gt", "hm", "t1"))


def test_dual_across_units():
    a = scene(lets=[("v0", "72", "km/h"), ("g", "10", "m/s^2")], asks=[("hm", C("value", "v0^2/(2*g)"))])
    b = scene(lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")], asks=[("goal", C("value", "v0^2/(2*g)"))])
    plain = scene(lets=[("v0", "20"), ("g", "10")], asks=[("goal", C("value", "v0^2/(2*g)"))])
    other = scene(lets=[("v0", "20", "m/s"), ("g", "10", "m/s^2")], asks=[("goal", C("value", "v0/g"))])
    wrong = scene(lets=[("v0", "20"), ("g", "10")], asks=[("goal", C("value", "v0/g"))])
    assert calc.same_answer(a, "hm", b) is True  # 72 km/h = 20 m/s
    assert calc.same_answer(a, "hm", plain) is True  # a reading without units: compared with 20 (m)
    assert calc.same_answer(a, "hm", other) is False  # a length is not a time
    assert calc.same_answer(a, "hm", wrong) is False


def test_blocks_without_units_are_untouched(k):
    sc = scene(vars=[("n", "int", "> 0")], funcs=[("a", "n", "2+3*(n-1)")], asks=[("a10", C("value", "a", "10"))],
               checks=[("a10", "29")])
    r = k.evaluate(CalcScene.model_validate(sc))
    assert "unit" not in r.facts["a10"].model_dump_json() and r.checks["a10"].ok
    assert calc.solved(sc).ud is None
