"""v0.5 contracts (docs/V05-ARCH.md §2.3, §2.4.1, §3.2, §7; handoff docs/handoff/V05-A.md): the two
tiers, vet marks, inline emphasis, the new ops and figure kinds, the prep scheme, the vet layer's
inputs and outputs and ``KernelPort.vet``. New fields are left out of the JSON at their default, so
every v0.4 lesson keeps its bytes."""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "golden"
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def op(**kw) -> dict:
    return {"id": "b1.u1.1", "at": 0, "t": 0, "dur": 800, **kw}


# ------------------------------------------------------------------ defaults keep v0.4 bytes


@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04", "p05", "p06"])
def test_golden_lessons_round_trip_unchanged(pid):
    text = (GOLDEN / f"{pid}.lesson.json").read_text(encoding="utf-8")
    raw = json.loads(text)
    lesson = c.Lesson.model_validate(raw)
    assert lesson.tier == "exact" and lesson.aim is None
    assert lesson.model_dump(mode="json") == raw
    dumped = lesson.model_dump_json()
    for key in ('"tier"', '"aim"', '"brief"', '"vet"', '"vet_why"', '"mark"', '"gloss"'):  # ChemTerm has its own tag
        assert key not in dumped, key


def test_new_fields_at_default_are_left_out():
    run = c.Run(t="text", s="公差")
    assert run.model_dump() == {"t": "text", "s": "公差"}
    text = c.OpText(**op(k="text", role="derive", runs=[run]))
    assert set(text.model_dump()) == {"id", "at", "t", "dur", "k", "role", "runs"}
    utt = c.Utt(id="b1.u1", say="好", audio=None, dur=0, timing="interp", times=[], ops=[text])
    assert "vet" not in utt.model_dump()
    stanza = c.Stanza(id="b1", title="t", utts=[utt])
    assert "brief" not in stanza.model_dump()
    lesson = c.Lesson(v=1, id="x", title="t", column_w=560, warnings=[], materials={}, figs={}, stanzas=[stanza], qas=[],
                      tier="exact")
    assert "tier" not in lesson.model_dump() and "aim" not in lesson.model_dump()


def test_new_fields_when_set():
    run = c.Run(t="text", s="公差", mark="stress")
    text = c.OpText(**op(k="text", role="term", runs=[run], tag="k1", gloss=[c.Run(t="text", s="相邻两项的差")],
                         vet="open", vet_why="text"))
    dumped = text.model_dump(mode="json")
    assert dumped["runs"] == [{"t": "text", "s": "公差", "mark": "stress"}]
    assert (dumped["tag"], dumped["vet"], dumped["vet_why"]) == ("k1", "open", "text")
    math = c.OpMath(**op(k="math", tex="a_n=3n-1", tag="c1", vet="ok"))
    assert math.model_dump()["tag"] == "c1" and "vet_why" not in math.model_dump()
    utt = c.Utt(id="b1.u1", say="好", audio=None, dur=0, timing="interp", times=[], ops=[text, math], vet="open")
    lesson = c.Lesson(v=1, id="x", title="t", column_w=560, warnings=[], materials={}, figs={},
                      stanzas=[c.Stanza(id="b1", title="审题", brief="读懂已知", utts=[utt])], qas=[],
                      tier="general", aim="第十项是多少？")
    raw = lesson.model_dump(mode="json")
    assert (raw["tier"], raw["aim"], raw["stanzas"][0]["brief"], raw["stanzas"][0]["utts"][0]["vet"]) == (
        "general", "第十项是多少？", "读懂已知", "open")
    assert c.Lesson.model_validate(raw) == lesson
    jsonschema.validate(raw, schema("lesson"))


def test_vet_values_are_closed():
    with pytest.raises(ValidationError):  # bad never reaches a lesson
        c.OpMath(**op(k="math", tex="x", vet="bad"))
    with pytest.raises(ValidationError):
        c.OpMath(**op(k="math", tex="x", vet="open", vet_why="guess"))
    with pytest.raises(ValidationError):  # a sentence is only ever flagged open
        c.Utt(id="u", say="s", audio=None, dur=0, timing="interp", times=[], ops=[], vet="ok")
    with pytest.raises(ValidationError):
        c.Run(t="text", s="x", mark="bold")
    with pytest.raises(ValidationError):
        c.OpText(**op(k="text", role="caption", runs=[]))
    with pytest.raises(ValidationError):
        c.Lesson(v=1, id="x", title="t", column_w=560, warnings=[], materials={}, figs={}, stanzas=[], qas=[], tier="loose")


# ------------------------------------------------------------------ new ops


def test_new_ops_in_the_union_and_schema():
    adapter = TypeAdapter(c.Op)
    cell = lambda s: [{"t": "text", "s": s}]  # noqa: E731
    tab = adapter.validate_python(op(k="tab", rows=[[cell("n"), cell("1")], [cell("a_n"), [{"t": "math", "s": "2"}]]],
                                     style="table", tag="t", vet="ok"))
    mark = adapter.validate_python(op(k="line.mark", tag="k1", c0=3, c1=5, style="ring"))
    noted = adapter.validate_python(op(k="line.mark", tag="c1", c0=0, c1=6, style="shade",
                                       gloss=[{"t": "text", "s": "注意是 n 减一"}]))
    pic = adapter.validate_python(op(k="pic", material="D1", page=0, quad=[0.1, 0.2, 0.5, 0.2, 0.5, 0.6, 0.1, 0.6],
                                     src="q1.fig1"))
    assert [type(x) for x in (tab, mark, noted, pic)] == [c.OpTab, c.OpLineMark, c.OpLineMark, c.OpPic]
    assert "gloss" not in mark.model_dump() and noted.gloss[0].s == "注意是 n 减一"
    utt = c.Utt(id="b1.u1", say="好", audio=None, dur=0, timing="interp", times=[], ops=[tab, mark, noted, pic])
    jsonschema.validate(utt.model_dump(mode="json"), schema("utt"))
    with pytest.raises(ValidationError):
        adapter.validate_python(op(k="tab", rows=[], style="grid"))
    with pytest.raises(ValidationError):
        adapter.validate_python(op(k="line.mark", tag="k1", c0=0, c1=1, style="frame"))  # a material style
    with pytest.raises(ValidationError):  # the material panel's field name is not used by pic
        adapter.validate_python(op(k="pic", mat="D1", page=0, quad=[0] * 8, src="q1.fig1"))


def test_text_roles_and_mark_styles():
    assert set(c.TextRole.__args__) == {"headline", "derive", "remark", "conclusion", "term", "quote"}
    assert c.MarkStyle.__args__ == ("stress", "shade", "rule", "ring")
    assert set(c.VetWhy.__args__) == {"parse", "unbound", "timeout", "text", "needs_check", "premise", "unit", "plot", "model"}
    assert c.BoardVet.__args__ == ("ok", "open") and c.VetState.__args__ == ("ok", "open", "bad")


# ------------------------------------------------------------------ figures and scenes


def test_new_figure_kinds():
    figs = TypeAdapter(dict[str, c.AnyFig]).validate_python({
        "W": {"kind": "calc"},
        "V": {"kind": "calc", "dual": "differ"},
        "N": {"kind": "line1d", "window": [-3, 6], "ticks": [{"v": -1, "tex": "-1"}, {"v": 4, "tex": "4"}],
              "sets": {"s": [{"lo": -1, "hi": 4, "lo_open": True, "hi_open": True, "lo_tex": "-1", "hi_tex": "4"}],
                       "t": [{"lo": None, "hi": 2, "lo_open": True, "hi_open": False, "lo_tex": None, "hi_tex": "2"}]},
              "pts": {"A": {"x": 1, "tex": "1"}}},
        "S": {"kind": "diagram", "w": 496, "h": 140, "scale": 49.6, "pts": {"A": [0, 0]},
              "items": {"car": {"kind": "box", "pts": [[0, 0], [198.4, 99.2]], "right": False,
                                "label": [{"t": "text", "s": "小车"}], "at": [99.2, 49.6], "side": "c"},
                        "th": {"kind": "angle", "pts": [[0, 0], [10, 0], [10, 10]], "right": True, "label": None,
                               "at": None, "side": None}}},
    })
    assert [type(f) for f in figs.values()] == [c.CalcFig, c.CalcFig, c.LineFig, c.DiagramFig]
    assert "dual" not in figs["W"].model_dump() and figs["V"].dual == "differ"
    lesson = c.Lesson(v=1, id="x", title="t", column_w=560, warnings=[], materials={}, figs=figs, stanzas=[], qas=[])
    jsonschema.validate(lesson.model_dump(mode="json"), schema("lesson"))
    with pytest.raises(ValidationError):
        TypeAdapter(c.AnyFig).validate_python({"kind": "calc", "dual": "maybe"})
    with pytest.raises(ValidationError):
        TypeAdapter(c.AnyFig).validate_python({**figs["S"].model_dump(), "items": {"x": {
            "kind": "star", "pts": [], "right": False, "label": None, "at": None, "side": None}}})


def calc_scene() -> dict:
    return {"name": "W", "kind": "calc",
            "vars": [{"name": "n", "domain": "int", "cond": "> 0", "line": 2}],
            "funcs": [{"name": "a", "var": "n", "expr": "2+3*(n-1)", "line": 3}],
            "lets": [{"name": "a1", "expr": "2", "line": 4}],
            "asks": [{"name": "a10", "expr": {"fn": "value", "args": ["a", "10"], "kw": {}}, "line": 5},
                     {"name": "r", "expr": {"fn": "solve", "args": ["eq(x**2-4*x+3,0)", "x"], "kw": {}}, "line": 6}],
            "proves": [{"name": "q", "expr": {"fn": "holds", "args": ["gt(a10,20)"], "kw": {}}, "line": 7}],
            "checks": [{"name": "a10", "expr": "29", "line": 8}]}


def fact(name: str, kind: str, exact: str, **kw) -> dict:
    return {"name": name, "kind": kind, "expr": "solve(lt(x**2-3*x-4,0),x)", "exact": exact, "latex": exact,
            "spoken": "x 大于负一且小于四", "float": None, "deg": None, **kw}


def test_new_scene_kinds():
    any_scene = TypeAdapter(c.AnyScene)
    line = {"name": "N", "kind": "line1d",
            "sets": [{"name": "s", "src": "W.s", "lo": None, "hi": None, "closed": None, "line": 10},
                     {"name": "span", "src": None, "lo": "-inf", "hi": "5", "closed": [False, True], "line": 11}],
            "pts": [{"name": "A", "src": "W.r", "index": 1, "expr": None, "line": 12},
                    {"name": "B", "src": None, "index": None, "expr": "3/2", "line": 13}]}
    diagram = {"name": "S", "kind": "diagram", "pts": [{"name": "A", "at": [2, 0], "line": 15}],
               "items": [{"name": "car", "kind": "box", "pts": [[0, 0], [4, 2]], "r": None, "deg": None, "right": False,
                          "label": "小车", "line": 16},
                         {"name": "a", "kind": "arc", "pts": ["A"], "r": 1, "deg": [0, 90], "right": False,
                          "label": None, "line": 17}]}
    scenes = [any_scene.validate_python(x) for x in (calc_scene(), line, diagram)]
    assert [type(s) for s in scenes] == [c.CalcScene, c.LineScene, c.DiagramScene]
    assert scenes[1].given == {} and scenes[2].items[1].pts == ["A"]
    for raw in (calc_scene(), line, diagram):
        jsonschema.validate(json.loads(json.dumps(any_scene.validate_python(raw).model_dump(mode="json"))), schema("any-scene"))
    filled = any_scene.validate_python({**line, "given": {"W.s": fact("s", "interval", "Interval.open(-1, 4)"),
                                                          "W.r": fact("r", "set", "{1, 3}")}})
    assert filled.given["W.r"].kind == "set"
    with pytest.raises(ValidationError):
        any_scene.validate_python({**calc_scene(), "vars": [{"name": "n", "domain": "natural", "cond": None, "line": 2}]})


def test_fact_v05_fields_are_optional():
    plain = c.Fact.model_validate(fact("s", "interval", "Interval.open(-1, 4)"))
    assert {"bind", "vet", "vet_why", "source"}.isdisjoint(plain.model_dump())
    marked = c.Fact.model_validate(fact("s10", "scalar", "155", vet="open", vet_why="model", bind="S_{10}"))
    assert (marked.vet, marked.vet_why, marked.bind) == ("open", "model", "S_{10}")
    assert {"set", "truth", "interval", "expr", "scalar"} <= set(c.FactKind.__args__)


# ------------------------------------------------------------------ vet layer and the kernel port


def test_vet_basis_claims_and_verdicts():
    basis = c.VetBasis(problem="已知等差数列 a_1=2，d=3，求 a_10。", numbers=["1", "2", "3", "10"],
                       scenes=[TypeAdapter(c.AnyScene).validate_python(calc_scene())],
                       facts={"W.a10": c.Fact.model_validate(fact("a10", "scalar", "29"))})
    assert basis.binds == {}
    assert c.VetBasis.model_validate_json(basis.model_dump_json()) == basis
    claims = [c.Claim(id="L12.1", line=12, kind="rel", parts=["a_{10}=2+9\\times 3=29"]),
              c.Claim(id="L13.1", line=13, kind="rel", parts=["x=1", "x=3"], join="any", prev="L12.1"),
              c.Claim(id="L14.1", line=14, kind="set", parts=["(-1,4)"], ref="W.s"),
              c.Claim(id="L15.1", line=15, kind="func", parts=["x**2-3*x-4"], ref="W.f")]
    assert claims[0].join == "all" and claims[0].prev is None and claims[0].ref is None
    verdicts = [c.VetVerdict(claim="L12.1", state="ok", sides=["29", "29", "29"]),
                c.VetVerdict(claim="L13.1", state="open", why="premise"),
                c.VetVerdict(claim="L14.1", state="bad", counter="丢掉了解 x=0")]
    assert [v.model_dump()["state"] for v in verdicts] == ["ok", "open", "bad"]
    with pytest.raises(ValidationError):
        c.Claim(id="x", line=1, kind="number", parts=["3"])
    with pytest.raises(ValidationError):
        c.VetVerdict(claim="x", state="maybe")
    with pytest.raises(ValidationError):
        c.Claim(id="x", line=1, kind="rel", parts=["x=1"], join="xor")


class _OldKernel:
    """A v0.4 kernel or test stub: evaluate and holds only."""

    def evaluate(self, scene):
        raise NotImplementedError

    def holds(self, scene, rel):
        return None


class _NewKernel(_OldKernel):
    def vet(self, basis, claims, budget_ms):
        return [c.VetVerdict(claim=cl.id, state="open", why="timeout") for cl in claims]


def test_kernel_port_vet_signature():
    assert isinstance(_OldKernel(), c.KernelPort) and not isinstance(_OldKernel(), c.VetPort)
    assert isinstance(_NewKernel(), c.KernelPort) and isinstance(_NewKernel(), c.VetPort)
    sig = inspect.signature(c.VetPort.vet)
    assert list(sig.parameters) == ["self", "basis", "claims", "budget_ms"]
    assert [sig.parameters[p].annotation for p in ("basis", "claims", "budget_ms")] == ["VetBasis", "list[Claim]", "int"]
    assert sig.return_annotation == "list[VetVerdict]"
    src = inspect.getsource(c.ports.KernelPort)  # declared on KernelPort for type checkers
    assert "def vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]:" in src
    out = _NewKernel().vet(None, [c.Claim(id="a", line=1, kind="rel", parts=["1=1"])], 400)
    assert [v.claim for v in out] == ["a"]


# ------------------------------------------------------------------ prep scheme, REST, session


def test_lesson_scheme():
    raw = {"aim": "第十项和前十项和怎么求？",
           "parts": [{"id": "b1", "title": "审题", "brief": "读懂已知和所求", "kind": "read", "facts": []},
                     {"id": "b2", "title": "求通项", "brief": "由首项和公差写通项", "kind": "solve", "facts": ["W.a10"],
                      "poll": {"expect": "W.a10", "kind": "open"}}],
           "answer": "W.s10"}
    scheme = c.LessonScheme.model_validate(raw)
    assert scheme.parts[0].poll is None and scheme.parts[1].poll.expect == "W.a10"
    jsonschema.validate(raw, schema("lesson-scheme"))
    with pytest.raises(ValidationError):
        c.LessonScheme.model_validate({**raw, "parts": [{**raw["parts"][0], "kind": "intro"}]})
    with pytest.raises(ValidationError):
        c.LessonScheme.model_validate({**raw, "plan": []})
    assert c.LessonScheme.model_validate({"aim": "x", "parts": []}).answer is None


def test_rest_and_session_additions():
    assert c.PrepProgress(step="scheme").step == "scheme" and c.PrepProgress(step="vet", attempt=2).attempt == 2
    with pytest.raises(ValidationError):
        c.PrepProgress(step="plan")
    state = c.LessonState(id="x", status="ready")
    assert {"tier", "vet", "dual"}.isdisjoint(state.model_dump())
    state = c.LessonState(id="x", status="ready", tier="general", vet=c.VetCount(ok=5, open=2), dual="agree")
    assert state.model_dump(mode="json")["vet"] == {"ok": 5, "open": 2, "cut": 0}
    jsonschema.validate(state.model_dump(mode="json"), schema("lesson-state"))
    ready = c.Ready(t="ready", session="s", asr="web-speech", tts="none", model="replay")
    assert "tier" not in ready.model_dump()
    down = TypeAdapter(c.DownMsg).validate_json(
        '{"t":"ready","session":"s","asr":"web-speech","tts":"none","model":"replay","tier":"general"}')
    assert down.tier == "general"


def test_generated_files_are_fresh_and_name_the_new_types():
    for path, text in gen.build().items():
        assert path.read_text(encoding="utf-8") == text, f"stale {path.name}: run scripts/gen-contracts.sh"
    ts = TS.read_text(encoding="utf-8")
    for name in ("OpTab", "OpLineMark", "OpPic", "CalcFig", "LineFig", "LineSeg", "DiagramFig", "DiagramItem",
                 "CalcScene", "LineScene", "DiagramScene", "LessonScheme", "SchemePart", "VetBasis", "Claim",
                 "VetVerdict", "VetCount"):
        assert f"export interface {name} {{" in ts, name
    for alias in ("MarkStyle", "BoardVet", "VetWhy", "VetState", "TabStyle", "DiagramKind", "LabelSide", "SchemeKind"):
        assert f"export type {alias} = " in ts, alias
    assert "  mark?: MarkStyle | null;" in ts and "  vet?: BoardVet | null;" in ts
