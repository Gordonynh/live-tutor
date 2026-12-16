"""The vet layer with units (docs/V05-ARCH.md §9.4 WP8-H, replacing the v0.5 rule §2.4.3 item 6): unit literals
on the board, the dimension check of every relation (written dimensions that disagree → bad, half substituted →
open / unit), comparison in SI, the bare side read in the relation's unit, units of functions and chains, the
p11 sample. The table of single claims is in fixtures/vet_vectors.json (unit-01 … unit-48)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from contracts import Claim, VetBasis
from kernel.vet import clear_cache, env_for, run
from kernel.vet import units as vu
from kernel.vet.latex_in import VetOpen, fold_units, read, tokens

ROOT = Path(__file__).resolve().parents[3]
DOC = json.loads((ROOT / "fixtures" / "vet_vectors.json").read_text(encoding="utf-8"))
B = {k: VetBasis.model_validate(v) for k, v in DOC["bases"].items()}


def one(basis, *parts, **kw):
    (v,) = run(B[basis], [Claim(id="c", line=1, kind="rel", parts=list(parts), **kw)], 20000)
    return v


def chain(basis, *steps):
    return run(B[basis], [Claim(id=str(k), line=k + 1, kind="rel", parts=[s], prev=str(k - 1) if k else None)
                          for k, s in enumerate(steps)], 20000)


@pytest.mark.parametrize("raw,form", [
    ("m/s", "m/s"), ("m/s^2", "m/s^2"), (" m ", "m"), ("kg*m/s^2", "kg*m/s^2"), ("N m", "N*m"), ("km/h", "km/h"),
    ("m s^{-1}", "m/s"), ("Ω", "ohm"), ("米", "m"), ("千米/时", "km/h"), ("米每秒", "m/s"), ("平方米", "m^2"),
    ("吨", "t"), ("mol", "mol"),
])
def test_text_units(raw, form):
    assert vu.unit_of(vu.form_of(vu.text_unit(raw))).form == form


@pytest.mark.parametrize("raw", ["面积", "x", "或", "m//s", "/s", "m/", ""])
def test_not_units(raw):
    assert vu.text_unit(raw) is None


def test_text_unit_only_after_what_it_measures():
    with pytest.raises(VetOpen) as e:
        read(r"P(\text{A})=0.3")  # an event, not an ampere: as in v0.5
    assert e.value.why == "unit"
    assert one("none", r"\frac{20}{4}\,\text{m/s}=5\,\text{m/s}").state == "ok"


def test_not_checked_words():
    assert all(vu.not_checked(w) for w in ("元", "个", "°C", "5个"))
    assert not vu.not_checked("米")


def _units(tex, basis="kin"):
    return [t.v for t in fold_units(tokens(tex), env_for(B[basis])) if t.k == "unit"]


def test_fold_units():
    assert _units(r"20\,\text{m/s}") == ["m*s^-1"]
    assert _units(r"10\,\text{m/s}^2", "none") == ["m*s^-2"]  # the power after \text belongs to its last word
    assert _units(r"10\,\text{m}\cdot\text{s}^{-2}", "none") == ["m*s^-2"]
    assert _units(r"3\,\mathrm{kg}", "none") == ["kg"]  # an upright letter after a number
    assert _units(r"20 m/s") == ["m*s^-1"]  # letters after a number: the kin basis has units, m and s are free
    assert _units(r"2g") == []  # g is bound (let g): 2g is the product
    with pytest.raises(VetOpen) as e:
        _units(r"2 g")  # with a space, a bound g after a number is ambiguous: open, as in v0.5
    assert e.value.why == "unit"
    with pytest.raises(VetOpen) as e:
        _units(r"20 m/s", "phys")  # a basis without units: the v0.5 rule
    assert e.value.why == "unit"


def test_quantities_are_si_magnitudes():
    (p,) = read(r"72\,\text{km/h}=20\,\text{m/s}")
    assert [s.expr for s in p.sides] == [20, 20] and p.unit_state is None
    assert [s.unit.form for s in p.sides] == ["km/h", "m/s"]
    (p,) = read(r"h=15\,\text{m}", env_for(B["kin"]))
    assert p.sides[0].dim == p.sides[1].dim and p.sides[0].expr == 15


def test_dimension_conflicts_are_bad():
    v = one("kin", r"h_m=v_0")
    assert v.state == "bad" and v.counter.startswith("量纲不一致") and "速度（m/s）" in v.counter
    v = one("none", r"20\,\text{m}+5\,\text{s}=25\,\text{m}")
    assert v.state == "bad" and "相加" in v.counter
    v = one("kin", r"v(t_1)=4\,\text{s}")
    assert v.state == "bad"


def test_half_substituted_is_open_unit():
    for tex in (r"v_0t-5t^2=h", r"v_0+t=3", r"h=20t-5\,\text{m}"):
        v = one("kin", tex)
        assert (v.state, v.why) == ("open", "unit"), tex


def test_values_compared_after_conversion():
    assert one("kin", r"v_0=72\,\text{km/h}").state == "ok"
    v = one("kin", r"v_0=20\,\text{km/h}")
    assert v.state == "bad" and v.counter == "左边等于 72 km/h，右边等于 20 km/h"
    assert one("kin", r"h=1500\,\text{cm}").state == "ok"
    assert one("none", r"1\,\text{km}=1000\,\text{m}").state == "ok"
    assert one("none", r"36\,\text{千米/时}=10\,\text{米/秒}").state == "ok"


def test_bare_side_is_read_in_the_relations_unit():
    assert one("kin", r"t_1=\frac{2\times20}{10}=4\,\text{s}").state == "ok"
    assert one("kin", r"h=15").state == "ok"  # the basis writes h in m: 15 is read in m
    assert one("kin", r"h=1500\,\text{cm}=1500").state == "ok"  # the relation writes cm: 1500 is read in cm
    v = one("kin", r"h=16")
    assert v.state == "bad" and v.counter == "左边等于 15 m，右边等于 16 m"


def test_approx_rounds_in_the_written_unit():
    assert one("kin", r"\sqrt{2gh}\approx 17.3\,\text{m/s}").state == "ok"
    assert one("kin", r"\sqrt{2gh}\approx 62.4\,\text{km/h}").state == "ok"  # 17.3205 m/s = 62.354 km/h
    assert one("kin", r"\sqrt{2gh}=10\sqrt{3}\,\text{m/s}\approx 17.3\,\text{m/s}").state == "ok"
    assert one("kin", r"\sqrt{2gh}=10\sqrt{3}\approx 17.3\,\text{m/s}").state == "ok"
    v = one("kin", r"\sqrt{2gh}\approx 17.4\,\text{m/s}")
    assert v.state == "bad" and v.counter == "精确值约为 17.3205 m/s，写的是 17.4 m/s"


def test_functions_with_units():
    assert one("kin", r"v(1)=10\,\text{m/s}").state == "ok"  # a bare argument is in the variable's unit (s)
    assert one("kin", r"v(t_1)=-20\,\text{m/s}").state == "ok"  # a quantity argument is converted back
    assert one("kin", r"y(t_1)=0").state == "ok"
    assert one("kin", r"v(t)=v_0-gt").state == "ok"  # identity on a dimensional side


def test_chain_with_and_without_units():
    got = chain("kin", r"v_0t-\frac{1}{2}gt^2=h", r"20t-5t^2=15", r"t^2-4t+3=0", r"(t-1)(t-3)=0")
    assert [g.state for g in got] == ["ok"] * 4
    got = chain("kin", r"v_0t-\frac{1}{2}gt^2=h", r"20t-5t^2=10")
    assert [g.state for g in got] == ["ok", "bad"]


def test_sides_are_in_the_written_unit():
    v = one("kin", r"v_0=72\,\text{km/h}")
    assert v.sides == ["72", "72"]  # v_0 shown in the relation's unit, for rule G2 (spoken 七十二)


def _cold_cpu(basis, claims) -> tuple[float, object]:
    """CPU seconds of one cold judgement (verdict cache cleared, the basis bindings built outside the measure) with no
    time limit, so a busy machine neither times it out nor inflates it; the least of up to three tries when it looks
    slow (a timed-out claim of an earlier test may still be burning CPU in its abandoned thread)."""
    best, got = float("inf"), None
    for _ in range(3):
        clear_cache()
        env_for(basis)
        c0 = time.process_time()
        (got,) = run(basis, claims, 60000, claim_ms=60000)
        best = min(best, time.process_time() - c0)
        if best < 0.3:
            break
    return best, got


def test_unit_claims_fit_the_live_budget():
    """Measured numbers for docs/handoff/V08-H.md: every unit vector, one by one, fits the live per-claim limit
    (300 ms). Measured as CPU time with no limit (V09-FIX2: under the wall-clock limit a busy machine timed claims
    out); ``LT_PERF=1`` (``scripts/test-perf.sh``) also runs each under the live budget itself (800 ms, 300 ms a
    claim, wall clock): no timeout and under 300 ms."""
    vectors = [v for v in DOC["vectors"] if v["topic"] == "单位"]
    worst, slow = 0.0, []
    for v in vectors:
        claims = [Claim(id="c", line=1, kind="rel", parts=v["parts"], join=v.get("join", "all"))]
        cpu, got = _cold_cpu(B[v["basis"]], claims)
        assert got.why != "timeout", v["id"]
        worst = max(worst, cpu)
        if cpu >= 0.3:
            slow.append((v["id"], round(cpu * 1000)))
        if os.environ.get("LT_PERF") == "1":
            clear_cache()
            env_for(B[v["basis"]])
            t0 = time.perf_counter()
            (live,) = run(B[v["basis"]], claims, 800, claim_ms=300)
            assert live.why != "timeout" and time.perf_counter() - t0 < 0.3, v["id"]
    print(f"unit vectors: {len(vectors)}, slowest claim {worst * 1000:.1f} ms CPU", file=sys.stderr)
    assert not slow, slow


def test_p11_golden_is_current_and_checked():
    sys.path.insert(0, str(ROOT / "fixtures" / "tools"))
    import build_golden_p11  # noqa: PLC0415

    obj = build_golden_p11.build("p11")
    path = ROOT / "fixtures" / "golden" / "p11.lesson.json"
    assert path.read_text(encoding="utf-8") == build_golden_p11.dump(obj), "run fixtures/tools/build_golden_p11.py"
    marks = [op.get("vet") for s in obj["stanzas"] for u in s["utts"] for op in u["ops"] if op.get("vet")]
    assert obj["tier"] == "general" and marks and set(marks) == {"ok"}
    assert not [u for s in obj["stanzas"] for u in s["utts"] if u.get("vet") == "open"]
    tex = [op.get("tex", "") for s in obj["stanzas"] for u in s["utts"] for op in u["ops"]]
    assert any(r"\text{m/s}^2" in t for t in tex) and any(r"\text{s}" in t for t in tex)


def test_an_unknown_alone_carries_its_unit():
    basis = VetBasis.model_validate({
        "problem": "", "numbers": [], "facts": {"W.q": {"name": "q", "kind": "set", "expr": "", "exact": "{2}",
                                                        "latex": "", "spoken": "", "float": None, "deg": None,
                                                        "unit": "min"}},
        "scenes": [{"name": "W", "kind": "calc", "vars": [{"name": "t", "domain": "pos", "cond": None, "line": 2,
                                                            "unit": "min"}],
                    "funcs": [], "lets": [{"name": "d", "expr": "7200", "line": 3, "unit": "m"},
                                          {"name": "a", "expr": "1", "line": 4, "unit": "m/s^2"}],
                    "asks": [{"name": "q", "expr": {"fn": "solve", "args": ["eq(a*t^2/2, d)", "t"], "kw": {}}, "line": 5}],
                    "proves": [], "checks": []}]})
    got = [run(basis, [Claim(id="c", line=1, kind="rel", parts=[p])], 20000)[0] for p in
           (r"t=2\,\text{min}", r"t=120\,\text{s}", r"t=2", r"t=3\,\text{min}", r"t=2\,\text{m}")]
    assert [g.state for g in got] == ["ok", "ok", "ok", "bad", "bad"], [g.model_dump(exclude_defaults=True) for g in got]



# ---------------------------------------------------------------- FIX8 (independent v0.8 review, defects 2, 3, 4, 11)


@pytest.mark.parametrize("tex", [r"v_0 = 0.3 km/h", r"v_0 = 72 km/h", r"h_m = 300 m/h", r"v_0 = 300\,\text{km}/h"])
def test_fix8_a_bound_unit_letter_after_slash_is_open(tex):
    # kin binds h (let h = 15 m): km/h could be km ÷ h; never ✓ on a wrong unit, never ✗ on the right one
    v = one("kin", tex)
    assert (v.state, v.why) == ("open", "unit")


def test_fix8_written_units_that_cancel_are_a_pure_number():
    assert one("none", r"\frac{6\,\text{km}}{3\,\text{m}}=2000").state == "ok"
    assert one("none", r"\frac{6\,\text{km}}{3\,\text{m}}=2").state == "bad"
    # a pure number from written units is not re-read in the other side's unit
    assert one("kin", r"v_0=\frac{1\,\text{km}}{50\,\text{m}}").state == "bad"


@pytest.mark.parametrize("tex,state", [
    (r"20\,\text{m}\div 4\,\text{s}=5\,\text{m/s}", "ok"),
    (r"20\,\text{m}\div 4\,\text{s}=5\,\text{m}\cdot\text{s}", "bad"),
    (r"100\,\text{m}/20\,\text{s}=5\,\text{m}\cdot\text{s}", "bad"),
    (r"100\,\text{m}/20\,\text{s}=5\,\text{m/s}", "ok"),
    (r"2\times10^3\,\text{m}/4\,\text{s}=500\,\text{m/s}", "ok"),
    (r"5\,\text{m/s}\times 2\,\text{s}=10\,\text{m}", "ok"),
])
def test_fix8_a_number_with_its_unit_is_one_factor(tex, state):
    assert one("none", tex).state == state


@pytest.mark.parametrize("tex,state", [
    (r"0\,\text{m}+2\,\text{s}=2\,\text{s}", "bad"),
    (r"2\,\text{s}-0\,\text{m}=2\,\text{s}", "bad"),
    (r"0\,\text{m}=0\,\text{s}", "bad"),
    (r"0\,\text{m}=0", "ok"),
    (r"0\,\text{m}+2\,\text{m}=2\,\text{m}", "ok"),
    (r"\frac{0\,\text{m}}{2\,\text{s}}=0\,\text{m/s}", "ok"),
])
def test_fix8_a_zero_quantity_keeps_its_dimension(tex, state):
    assert one("none", tex).state == state


@pytest.mark.parametrize("tex,state", [
    (r"6\,\text{V}/2\,\text{A}=3\,\Omega", "ok"),
    (r"6\,\text{V}/2\,\text{A}=4\,\Omega", "bad"),
    (r"1\,\mu\text{m}=10^{-6}\,\text{m}", "ok"),
    (r"1\,\mu\text{m}=10^{-3}\,\text{m}", "bad"),
    (r"1\,\text{kWh}=3.6\times10^6\,\text{J}", "ok"),
    (r"1\,\text{kWh}=3.6\times10^3\,\text{J}", "bad"),
    (r"1\,\text{t}=1000\,\text{kg}", "ok"),
    (r"1\,\text{t}=1\,\text{kg}", "bad"),
])
def test_fix8_more_ways_of_writing_units(tex, state):
    assert one("none", tex).state == state


def test_fix8_rm_switch():
    assert one("kin", r"t_1 = 4\,{\rm s}").state == "ok"
    assert one("kin", r"t_1 = 4\,{\rm min}").state == "bad"


def _compile_p11(edit):
    from boardscript import ScriptError, compile_detailed, parse  # noqa: PLC0415
    from kernel import Kernel  # noqa: PLC0415
    from tutor.prep.materials import text_material  # noqa: PLC0415

    sys.path.insert(0, str(ROOT / "fixtures" / "tools"))
    from build_golden_v05 import problem_text  # noqa: PLC0415

    problem = problem_text((ROOT / "fixtures" / "problems" / "p11_vertical_throw.md").read_text(encoding="utf-8"))
    bundle = text_material(problem)
    src = edit((ROOT / "fixtures" / "scripts" / "p11.bs").read_text(encoding="utf-8"))
    uses = parse(src).uses
    alias = uses[0][0] if uses else "D1"
    try:
        return compile_detailed(src, Kernel(), bundle.index, problem_text=problem, materials={alias: bundle.material})
    except ScriptError as e:
        return e


@pytest.mark.parametrize("old,new,word", [
    ("{=W.t1}秒落回", "{=W.t1}分钟落回", "分钟"),
    ("{=W.hm}米。", "{=W.hm}千米。", "千米"),
])
def test_fix8_the_unit_said_after_a_slot_is_the_facts(old, new, word):
    from boardscript import ScriptError  # noqa: PLC0415

    out = _compile_p11(lambda s: s.replace(old, new, 1))
    assert isinstance(out, ScriptError) and f"后面说了『{word}』" in str(out)


def test_fix8_p11_with_its_own_unit_words_compiles():
    from boardscript import ScriptError  # noqa: PLC0415

    assert not isinstance(_compile_p11(lambda s: s), ScriptError)


def test_fix8_a_board_line_with_km_per_bound_h_is_never_ok():
    out = _compile_p11(lambda s: s.replace(r"@1 eq := v_0=20\,\text{m/s}", r"@1 eq := v_0=0.3 km/h", 1))
    ops = [op for st in out.lesson.stanzas for u in st.utts for op in u.ops if getattr(op, "tex", None) == "v_0=0.3 km/h"]
    assert ops and all(op.vet == "open" for op in ops)
