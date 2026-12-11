"""v0.2 contracts (docs/V02-ARCH.md): the plot2d and chem scene / figure models, and the golden
fixtures of p03 (function graph) and p04 (redox balancing) with the values they must carry."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "golden"
SCHEMA = ROOT / "packages" / "contracts" / "schema"
MATERIAL = {"p03": "d3", "p04": "d4"}


def load(name: str):
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def schema(stem: str):
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ models


def test_scene_union_is_told_apart_by_kind():
    any_scene = TypeAdapter(c.AnyScene)
    for pid, cls in (("p01", c.Scene), ("p03", c.PlotScene), ("p04", c.ChemScene)):
        raw = load(f"{pid}.scene.json")
        scene = any_scene.validate_python(raw)
        assert type(scene) is cls and scene.model_dump(mode="json") == raw
        jsonschema.validate(raw, schema("any-scene"))
    with pytest.raises(ValidationError):
        any_scene.validate_python({**load("p03.scene.json"), "kind": "solid3d"})
    with pytest.raises(ValidationError):
        any_scene.validate_python({**load("p04.scene.json"), "kind": "table"})


def test_v01_models_are_unchanged_for_solids():
    """A v0.1 scene still validates as ``Scene`` and a v0.1 fact still needs its number."""
    c.Scene.model_validate(load("p01.scene.json"))
    kr = c.KernelResult.model_validate(load("p01.kernel.json"))
    assert isinstance(kr.fig, c.Fig) and all(f.float is not None for f in kr.facts.values())
    assert all(len(v) == 3 for v in kr.pts_exact.values())


def test_fact_without_a_number():
    fact = c.Fact(name="up", kind="interval", expr="incr(f)", exact="Interval.open(1, oo)", latex=r"(1,+\infty)",
                  spoken="一到正无穷", float=None, deg=None)
    assert c.Fact.model_validate_json(fact.model_dump_json()) == fact
    with pytest.raises(ValidationError):
        c.Fact.model_validate({**fact.model_dump(), "kind": "range"})  # ("set" is a calc kind since v0.5)


def test_fig_union_and_grid_op():
    figs = TypeAdapter(dict[str, c.AnyFig]).validate_python(
        {"F": load("p01.lesson.json")["figs"]["F"], "G": load("p03.lesson.json")["figs"]["G"], "R": load("p04.lesson.json")["figs"]["R"]})
    assert [type(f) for f in figs.values()] == [c.Fig, c.PlotFig, c.ChemFig]
    grid = TypeAdapter(c.Op).validate_python({"id": "b3.u1.1", "at": 0, "t": 0, "dur": 400, "k": "fig.grid", "fig": "G",
                                             "table": "trend", "cells": [[0, 0], [0, 1]]})
    assert isinstance(grid, c.OpFigGrid) and grid.cells == [(0, 0), (0, 1)]
    with pytest.raises(ValidationError):
        TypeAdapter(c.Op).validate_python({"id": "x", "at": 0, "t": 0, "dur": 1, "k": "fig.grid", "fig": "G", "table": "trend", "cells": [[0]]})


# ------------------------------------------------------------------ golden materials


@pytest.mark.parametrize("name, lines", [
    ("d3", ["已知函数f(x)=x³-3x+1。", "(1)求f(x)的单调区间;", "(2)求f(x)在区间[-2,2]上的最大值和最小值。"]),
    ("d4", ["配平：KMnO₄+HCl(浓)→KCl+MnCl₂+Cl₂↑+H₂O,", "并用双线桥标出电子转移。"]),
])
def test_golden_index_v02(name, lines):
    raw = load(f"{name}.index.json")
    jsonschema.validate(raw, schema("anchor-index"))
    idx = c.AnchorIndex.model_validate(raw)
    assert (GOLDEN / idx.pages[0].img).exists() and [b.id for b in idx.blocks] == ["q1"]  # text only, no figure
    assert [ln.text for ln in idx.blocks[0].lines] == lines  # what RapidOCR really read
    assert [ln.id for ln in idx.blocks[0].lines] == [f"q1.L{i}" for i in range(1, len(lines) + 1)]
    assert all(ln.conf > 0.9 for ln in idx.blocks[0].lines)
    for ln in idx.blocks[0].lines:
        assert all(0.0 <= v <= 1.0 for ch in ln.chars for v in ch.q)


# ------------------------------------------------------------------ golden kernel results


@pytest.mark.parametrize("pid", ["p03", "p04"])
def test_golden_kernel_v02(pid):
    raw = load(f"{pid}.kernel.json")
    jsonschema.validate(raw, schema("kernel-result"))
    kr = c.KernelResult.model_validate(raw)
    scene = TypeAdapter(c.AnyScene).validate_python(load(f"{pid}.scene.json"))
    assert kr.name == scene.name and kr.fig.kind == scene.kind
    assert all(p.status == "proved" for p in kr.proofs.values()) and set(kr.proofs) == {p.name for p in scene.proves}
    assert all(ch.ok for ch in kr.checks.values()) and set(kr.checks) == {ch.name for ch in scene.checks}
    assert {a.name for a in scene.asks} <= set(kr.facts)
    for f in kr.facts.values():
        assert (f.float is None) == (f.kind in ("expr", "interval", "points", "species", "element", "equation")), f.name
        assert not re.search(r"[一-鿿]", f.latex), f"CJK in the board form of {f.name}"
        assert not re.search(r"\d", f.spoken), f"a digit in the reading of {f.name}"


def test_golden_p03_values():
    kr = c.KernelResult.model_validate(load("p03.kernel.json"))
    f, fig = kr.facts, kr.fig
    assert (f["fx"].exact, f["gx"].exact, f["gfac"].exact) == ("x**3 - 3*x + 1", "3*x**2 - 3", "3*(x - 1)*(x + 1)")
    assert (f["gx"].latex, f["gx"].spoken) == ("3 x^{2} - 3", "三 x 的平方减三")
    assert (f["x1"].exact, f["x2"].exact) == ("-1", "1")
    assert (f["up"].latex, f["up"].spoken) == (r"(-\infty,-1),\ (1,+\infty)", "负无穷到负一，和一到正无穷")
    assert (f["down"].latex, f["down"].spoken, f["i1"].spoken) == ("(-1,1)", "负一到一", "负无穷到负一")
    assert (f["dom"].latex, f["dom"].spoken) == ("[-2,2]", "负二到二")
    assert [f[k].exact for k in ("ya", "yb", "yc", "yd")] == ["3", "-1", "-1", "3"]
    assert (f["fmax"].exact, f["xmax"].exact, f["xmax"].spoken) == ("3", "{-1, 2}", "负一或二")
    assert (f["fmin"].exact, f["xmin"].exact, f["xmin"].spoken) == ("-1", "{-2, 1}", "负二或一")
    assert kr.proofs["s1"].spoken == "在区间负无穷到负一上，f(x) 的导数大于零"
    assert kr.proofs["e1"].board == "$f(x)$ 在 $x=-1$ 处取得极大值"
    assert kr.pts_exact == {"A": ("-1", "3"), "B": ("1", "-1"), "C": ("-2", "-1"), "D": ("2", "3")}
    assert isinstance(fig, c.PlotFig) and set(fig.curves) == {"f", "g"} and set(fig.pts) == {"A", "B", "C", "D"}
    assert [(p.x0, p.x1, p.dir) for p in fig.pieces["f"]] == [(None, -1, "up"), (-1, 1, "down"), (1, None, "up")]
    assert (fig.pts["A"].slope, fig.pts["C"].slope, fig.pts["A"].ytex) == (0, 9, "3")
    assert fig.span.tex == "[-2,2]" and fig.span.closed == (True, True)
    w = fig.window
    assert w.x0 < -2 and w.x1 > 2 and w.y0 < -1 and w.y1 > 3
    for curve in fig.curves.values():
        for path in curve.paths:
            assert all(a[0] < b[0] for a, b in zip(path, path[1:]))
            assert all(w.x0 <= x <= w.x1 and w.y0 - 1e-9 <= y <= w.y1 + 1e-9 for x, y in path)
    on_f = [q for path in fig.curves["f"].paths for q in path]
    assert all(abs(x**3 - 3 * x + 1 - y) < 2e-3 for x, y in on_f)
    for p in fig.pts.values():  # every named point is a sample of its curve
        assert any(abs(x - p.x) < 1e-9 and abs(y - p.y) < 1e-9 for x, y in on_f)
    rows = {r.key: r.cells for r in fig.tables["trend"].rows}
    assert list(rows) == ["x", "d", "f"] and {len(cells) for cells in rows.values()} == {6}
    assert [cell[0].s for cell in rows["x"]] == ["x", r"(-\infty,-1)", "-1", "(-1,1)", "1", r"(1,+\infty)"]
    assert [cell[0].s for cell in rows["d"]] == ["f'(x)", "+", "0", "-", "0", "+"]
    assert ["".join(r.s for r in cell) for cell in rows["f"]] == ["f(x)", r"\nearrow", "极大值 3", r"\searrow", "极小值 -1", r"\nearrow"]


def test_golden_p04_values():
    kr = c.KernelResult.model_validate(load("p04.kernel.json"))
    f, fig = kr.facts, kr.fig
    assert isinstance(fig, c.ChemFig) and kr.pts_exact == {} and fig.arrow == "->"
    assert [(t.id, t.side, t.coef) for t in fig.terms] == [
        ("KMnO4", "l", 2), ("HCl", "l", 16), ("KCl", "r", 2), ("MnCl2", "r", 2), ("Cl2", "r", 5), ("H2O", "r", 8)]
    assert [(p.s, p.el, p.ox) for p in fig.terms[0].parts] == [("K", "K", "+1"), ("Mn", "Mn", "+7"), ("O4", "O", "-2")]
    assert [(p.s, p.ox) for p in fig.terms[3].parts] == [("Mn", "+2"), ("Cl2", "-1")]
    assert [(p.s, p.ox) for p in fig.terms[4].parts] == [("Cl2", "0")] and fig.terms[4].state == "gas"
    assert fig.terms[1].tag == "浓" and all(t.tag is None for t in fig.terms if t.id != "HCl")
    assert [(f[k].exact, f[k].latex, f[k].spoken) for k in ("mn7", "mn2", "cl1", "cl0")] == [
        ("7", "+7", "正七价"), ("2", "+2", "正二价"), ("-1", "-1", "负一价"), ("0", "0", "零价")]
    assert [f[k].exact for k in ("gmn", "lcl", "lcl2", "m", "ne", "clox", "clr", "acid", "times")] == ["5", "1", "2", "10", "10", "10", "16", "6", "5"]
    assert f["ne"].spoken == "十" and f["nHCl"].spoken == "十六" and f["ne"].kind == "count"
    assert f["full"].exact == "2KMnO4 + 16HCl = 2KCl + 2MnCl2 + 5Cl2 + 8H2O"
    assert f["full"].latex == r"\ce{2KMnO4 + 16HCl = 2KCl + 2MnCl2 + 5Cl2 ^ + 8H2O}"
    assert [(f[k].kind, f[k].spoken, f[k].latex) for k in ("KMnO4", "HCl", "Cl2", "Mn")] == [
        ("species", "高锰酸钾", r"\ce{KMnO4}"), ("species", "浓盐酸", r"\ce{HCl}"), ("species", "氯气", r"\ce{Cl2}"),
        ("element", "锰", r"\ce{Mn}")]
    assert [kr.proofs[k].spoken for k in ("r1", "r3", "r4", "r5")] == [
        "锰元素化合价降低，被还原", "高锰酸钾是氧化剂", "浓盐酸是还原剂", "得失电子总数相等"]
    bridges = {b.id: b for b in fig.bridges}
    gain, loss, wire = bridges["bridge(Mn)"], bridges["bridge(Cl)"], bridges["wire"]
    assert (gain.style, gain.src, gain.dst, gain.above, [r.s for r in gain.label]) == ("double", (0, 1), (3, 0), True, ["得到 ", r"2\times 5e^-"])
    assert (loss.style, loss.src, loss.dst, loss.above, [r.s for r in loss.label]) == ("double", (1, 1), (4, 0), False, ["失去 ", r"10\times e^-"])
    assert (wire.style, wire.src, wire.dst, [r.s for r in wire.label]) == ("single", (1, 1), (0, 1), ["10e^-"])
    # conservation, recounted from the figure alone
    count = lambda sym, side: sum(  # noqa: E731
        t.coef * int(re.search(r"\d+$", p.s).group() if re.search(r"\d+$", p.s) else 1)
        for t in fig.terms if t.side == side for p in t.parts if p.el == sym)
    assert all(count(el, "l") == count(el, "r") for el in ("K", "Mn", "O", "H", "Cl"))


# ------------------------------------------------------------------ golden lessons


@pytest.mark.parametrize("pid", ["p03", "p04"])
def test_golden_lesson_v02(pid):
    raw = load(f"{pid}.lesson.json")
    jsonschema.validate(raw, schema("lesson"))
    lesson = c.Lesson.model_validate(raw)
    kr = c.KernelResult.model_validate(load(f"{pid}.kernel.json"))
    assert lesson.v == c.CONTRACT_VERSION and lesson.figs == {kr.name: kr.fig}
    assert lesson.materials["D1"].id == MATERIAL[pid] and 4 <= len(lesson.stanzas) <= 5
    branches = [q for q in lesson.qas if not q.id.startswith("_")]
    assert len(branches) >= 8 and {"_fallback", "_filler"} <= {q.id for q in lesson.qas}
    assert all(1 <= len(q.utts) <= 3 and q.triggers for q in branches)
    seen: set[str] = set()
    kinds: set[str] = set()
    for u in [u for b in lesson.stanzas for u in b.utts] + [u for q in lesson.qas for u in q.utts]:
        assert u.id not in seen
        seen.add(u.id)
        assert u.timing == "interp" and u.audio is None and u.dur > 0
        assert not re.search(r"[@{}$\\]", u.say), u.say  # cues and slots are gone, no LaTeX is spoken
        assert not re.search(r"\d", re.sub(r"[A-Z]\d", "", u.say)), f"a digit is spoken in {u.id}: {u.say}"
        assert u.times[0][0] == 0 and u.times[-1][1] == len(u.say) and u.times[-1][3] <= u.dur
        for i, o in enumerate(u.ops, 1):
            kinds.add(o.k)
            assert o.id == f"{u.id}.{i}" and 0 <= o.at <= len(u.say) and 0 <= o.t <= u.dur and o.dur > 0
            if o.k.startswith("fig."):
                assert o.fig in lesson.figs and o.k not in ("fig.mark", "fig.view")
            if o.k == "mat.mark":
                assert not o.coarse and re.fullmatch(r"q1\.L\d\[\d+:\d+\]", o.src)
            if o.k == "fig.grid":
                rows = lesson.figs[o.fig].tables[o.table].rows
                assert o.cells == sorted(set(o.cells)) and all(r < len(rows) and col < len(rows[r].cells) for r, col in o.cells)
    assert kinds >= {"text", "math", "fig.show", "fig.pulse", "mat.mark", "mat.view"}
    assert ("fig.grid" in kinds) == (pid == "p03")


def test_golden_p03_script_examples():
    """The compiled form of three lines of p03.bs (docs/V02-ARCH.md §4 quotes them)."""
    lesson = c.Lesson.model_validate(load("p03.lesson.json"))
    utts = {u.id: u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts}
    u = utts["b3.u2"]  # > @1{?G.s1}，@2所以函数在这一段单调递增。
    assert u.say == "在区间负无穷到负一上，f(x) 的导数大于零，所以函数在这一段单调递增。"
    assert [(o.k, o.at, o.cells) for o in u.ops] == [("fig.grid", 0, [(1, 0), (1, 1)]), ("fig.grid", 23, [(2, 0), (2, 1)])]
    u = utts["b4.u2"]  # arcs are drawn one after the other
    assert [(o.k, o.ents) for o in u.ops] == [("fig.show", ["arc(f,1)"]), ("fig.show", ["arc(f,2)"]), ("fig.show", ["arc(f,3)"])]
    # v0.6 (§5.2): shapes cost by stroke length, never under the 400 ms floor; one pen: each arc after the last
    assert all(o.dur >= 400 for o in u.ops)
    assert all(b.t >= a.t + a.dur + 80 for a, b in zip(u.ops, u.ops[1:]))
    u = utts["b5.u3"]  # a value slot right after $…$ joins that math run (one formula, even spacing round "=")
    assert u.say == "先看极值点：f(负一) 等于三，f(一) 等于负一。"
    assert [r.model_dump() for r in u.ops[1].runs] == [{"t": "math", "s": "f(-1)=3"}]
    mark = utts["b1.u1"].ops[1]
    assert (mark.k, mark.src, mark.style) == ("mat.mark", "q1.L1[4:16]", "rule")


def test_golden_files_are_what_the_reference_tool_writes():
    tool = ROOT / "fixtures" / "tools" / "build_golden_v02.py"
    done = subprocess.run([sys.executable, str(tool), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr + done.stdout
