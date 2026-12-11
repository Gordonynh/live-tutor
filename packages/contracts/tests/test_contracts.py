"""Contract tests: models round-trip, generated files are fresh, golden fixtures validate."""

from __future__ import annotations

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


def load(name: str):
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def schema(stem: str):
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def op(**kw):
    base = {"id": "b1.u1.1", "at": 0, "t": 0, "dur": 500}
    return TypeAdapter(c.Op).validate_python({**base, **kw})


# ------------------------------------------------------------------ models


def test_generated_files_are_fresh():
    assert gen.main(["--check"]) == 0


def test_every_op_kind_parses():
    quad = [0.1, 0.1, 0.2, 0.1, 0.2, 0.2, 0.1, 0.2]
    cases = {
        "text": dict(role="derive", runs=[{"t": "math", "s": r"BD\perp AC"}, {"t": "text", "s": "，"}]),
        "math": dict(tex=r"\cos\angle BED=-\dfrac{1}{2}"),
        "fig.show": dict(fig="F", ents=["BE", "E"]),
        "fig.pulse": dict(fig="F", ents=["face(P,A,C)"]),
        "fig.mark": dict(fig="F", rel="right", pts=["B", "E", "P"]),
        "fig.meas": dict(fig="F", ents=["BE", "DE"], tex=r"\dfrac{2\sqrt{6}}{3}"),
        "fig.grid": dict(fig="G", table="trend", cells=[[0, 0], [1, 2]]),
        "fig.view": dict(fig="F", spin=20),
        "mat.mark": dict(mat="D1", page=0, style="rule", quads=[quad], src="q1.L1[22:30]", coarse=False),
        "mat.view": dict(mat="D1", page=0, quad=quad),
        # v0.5 (docs/V05-ARCH.md §2.3; more in test_contracts_v05.py)
        "tab": dict(rows=[[[{"t": "text", "s": "n"}], [{"t": "math", "s": "1"}]]], style="table"),
        "line.mark": dict(tag="k1", c0=0, c1=2, style="ring"),
        "pic": dict(material="D1", page=0, quad=quad, src="q1.fig1"),
        # v0.6 (docs/V05-ARCH.md §3.4, §4.4; more in test_contracts_v06.py)
        "poll": dict(poll="k2", stem=[{"t": "text", "s": "解集是？"}],
                     opts=[{"letter": "A", "tex": "(1,3)", "spoken": "一到三的开区间"},
                           {"letter": "B", "tex": "(-1,4)", "spoken": "负一到四的开区间"}]),
        "swap": dict(tag="k1", tex="a_{10}=29"),
        "wipe": dict(tag="k1"),
        "page": dict(),
    }
    for k, fields in cases.items():
        parsed = op(k=k, **fields)
        assert parsed.k == k
        assert TypeAdapter(c.Op).validate_json(parsed.model_dump_json()) == parsed
    assert set(cases) == {m.model_fields["k"].annotation.__args__[0] for m in c.Op.__origin__.__args__}


@pytest.mark.parametrize(
    "bad",
    [
        dict(k="fig.show", fig="F"),  # missing ents
        dict(k="fig.mark", fig="F", rel="perp", pts=["A"]),  # unknown rel
        dict(k="mat.mark", mat="D1", page=0, style="rule", quads=[[0, 0, 1, 1]], src="x", coarse=False),
        dict(k="text", role="derive", runs=[], color="red"),  # unknown key
        dict(k="write_text", text="x"),  # unknown kind
    ],
)
def test_bad_ops_are_rejected(bad):
    with pytest.raises(ValidationError):
        op(**bad)


def test_anchor_line_text_must_match_chars():
    q = [0, 0, 1, 0, 1, 1, 0, 1]
    ok = dict(id="q1.L1", text="PA", conf=0.9, quad=q, chars=[dict(c="P", q=q, conf=0.9), dict(c="A", q=q, conf=0.9)])
    c.AnchorLine.model_validate(ok)
    with pytest.raises(ValidationError):
        c.AnchorLine.model_validate({**ok, "text": "P A"})


def test_session_messages_roundtrip():
    up = TypeAdapter(c.UpMsg)
    down = TypeAdapter(c.DownMsg)
    ups = [
        {"t": "greet", "lesson_id": "p01", "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}},
        {"t": "pos", "stanza": "b3", "utt": "b3.u1", "ms": 1200, "state": "playing"},
        {"t": "barge.onset", "utt": "b3.u1", "ms": 1300},
        {"t": "halt", "by": "button", "utt": "b3.u1", "ms": 1300},
        {"t": "ask", "text": "为什么角BED是平面角", "via": "speech"},
        {"t": "typed", "text": "为什么"},
        {"t": "resume"},
    ]
    for m in ups:
        assert up.validate_python(m).model_dump(mode="json") == m
        jsonschema.validate(m, schema("up-msg"))
    utt = load("p01.lesson.json")["qas"][0]["utts"][0]
    downs = [
        {"t": "ready", "session": "s1", "asr": "web-speech", "tts": "edge-tts", "model": "replay"},
        {"t": "asr.final", "text": "为什么"},
        {"t": "ruling", "verdict": "commit", "text": "为什么", "reason": None, "qa": "q1"},
        {"t": "ruling", "verdict": "resume", "text": None, "reason": "echo", "qa": None},
        {"t": "live.utt", "seq": 0, "utt": utt},
        {"t": "turn.end", "resume": {"stanza": "b3", "utt": "b3.u1"}},
        {"t": "error", "code": "bad_request", "message": "x"},
    ]
    for m in downs:
        assert down.validate_python(m).model_dump(mode="json") == m
        jsonschema.validate(m, schema("down-msg"))
    with pytest.raises(ValidationError):
        up.validate_python({"t": "asr.partial", "text": "x"})


def test_scene_and_rest_models():
    scene = c.Scene(
        name="F",
        kind="solid3d",
        solid=c.SolidSpec(
            template="pyramid",
            args={
                "apex": "P",
                "base": c.Call(fn="square", args=["A", "B", "C", "D"], kw={"side": "2"}),
                "over": "A",
                "height": "2",
            },
            line=5,
        ),
        params=[],
        lets=[c.LetDecl(name="E", expr=c.Call(fn="foot", args=["B", "PC"]), line=7)],
        segs=["AC", "BD", "BE", "DE"],
        asks=[c.AskDecl(name="phi", expr=c.Call(fn="dihedral", args=["B", "PC", "D"]), line=9)],
        proves=[
            c.ProveDecl(
                name="c1", expr=c.Call(fn="perp", args=["BD", c.Call(fn="plane", args=["P", "A", "C"])]), line=13
            )
        ],
        checks=[c.CheckDecl(name="phi", expr="2*pi/3", line=15)],
    )
    again = c.Scene.model_validate_json(scene.model_dump_json())
    assert again == scene
    assert isinstance(again.solid.args["base"], c.Call)
    jsonschema.validate(scene.model_dump(mode="json"), schema("scene"))
    prism = c.SolidSpec(template="prism", args={"top": ["A1", "B1", "C1"], "height": "2"}, line=1)
    assert prism.args["top"] == ["A1", "B1", "C1"]

    st = c.LessonState(id="x", status="failed", reason="model_not_configured")
    assert st.lesson is None
    jsonschema.validate(st.model_dump(mode="json"), schema("lesson-state"))


# ------------------------------------------------------------------ golden fixtures


@pytest.mark.parametrize("name", ["d1.index.json", "d2.index.json"])
def test_golden_index(name):
    raw = load(name)
    jsonschema.validate(raw, schema("anchor-index"))
    idx = c.AnchorIndex.model_validate(raw)
    assert (GOLDEN / idx.pages[0].img).exists()
    for b in idx.blocks:
        for q in [b.quad, *[ln.quad for ln in b.lines], *[ch.q for ln in b.lines for ch in ln.chars]]:
            assert all(0.0 <= v <= 1.0 for v in q)
    lines = {ln.id: ln.text for b in idx.blocks for ln in b.lines}
    assert list(lines)[:4] == ["q1.L1", "q1.L2", "q1.L3", "q1.L4"]
    assert any(b.kind == "figure" and b.id == "q1.fig1" for b in idx.blocks)


def test_golden_d1_text():
    idx = c.AnchorIndex.model_validate(load("d1.index.json"))
    lines = {ln.id: ln.text for b in idx.blocks for ln in b.lines}
    assert lines["q1.L1"][22:30] == "边长为2的正方形"
    assert "PA⊥底面ABCD" in lines["q1.L2"] and "PA=2" in lines["q1.L2"]
    assert "BD⊥平面PAC" in lines["q1.L3"]
    assert "二面角B-PC-D" in lines["q1.L4"]


@pytest.mark.parametrize("pid", ["p01", "p02"])
def test_golden_kernel(pid):
    raw = load(f"{pid}.kernel.json")
    jsonschema.validate(raw, schema("kernel-result"))
    kr = c.KernelResult.model_validate(raw)
    assert all(p.status == "proved" for p in kr.proofs.values())
    assert all(ch.ok for ch in kr.checks.values())
    pts = set(kr.fig.pts)
    assert all(set(f) <= pts for f in kr.fig.faces)
    assert all(set(s) <= pts for s in kr.fig.segs.values())
    assert set(kr.pts_exact) == pts


def test_golden_p01_values():
    kr = c.KernelResult.model_validate(load("p01.kernel.json"))
    f = kr.facts
    assert f["phi"].exact == "2*pi/3" and f["phi"].deg.spoken == "一百二十度"
    assert f["cosphi"].exact == "-1/2" and f["cosphi"].spoken == "负二分之一"
    assert f["be"].exact == "2*sqrt(6)/3" and abs(f["be"].float - 1.632993) < 1e-6
    assert f["bd"].exact == "2*sqrt(2)"
    assert kr.fig.pts["E"] == pytest.approx((4 / 3, 4 / 3, 2 / 3))
    assert kr.fig.faces[0] == ["A", "D", "C", "B"]


def test_golden_p02_values():
    kr = c.KernelResult.model_validate(load("p02.kernel.json"))
    assert kr.facts["sintheta"].exact == "sqrt(6)/3"
    assert kr.facts["am"].exact == "sqrt(2)" and kr.facts["a1m"].exact == "sqrt(6)"


@pytest.mark.parametrize("pid", ["p01", "p02"])
def test_golden_lesson(pid):
    raw = load(f"{pid}.lesson.json")
    jsonschema.validate(raw, schema("lesson"))
    lesson = c.Lesson.model_validate(raw)
    kr = c.KernelResult.model_validate(load(f"{pid}.kernel.json"))
    assert lesson.v == c.CONTRACT_VERSION and lesson.column_w == c.COLUMN_W
    assert lesson.figs["F"] == kr.fig
    qa_ids = [q.id for q in lesson.qas]
    assert "_fallback" in qa_ids and len([i for i in qa_ids if not i.startswith("_")]) >= 4
    seen: set[str] = set()
    utts = [u for b in lesson.stanzas for u in b.utts] + [u for q in lesson.qas for u in q.utts]
    for u in utts:
        assert u.id not in seen
        seen.add(u.id)
        assert u.timing == "interp" and u.audio is None and u.dur > 0
        assert "@" not in u.say and "{" not in u.say
        assert u.times[0][0] == 0 and u.times[-1][1] == len(u.say) and u.times[-1][3] <= u.dur
        for a, b in zip(u.times, u.times[1:]):
            assert a[1] == b[0] and a[3] <= b[2]
        for i, o in enumerate(u.ops, 1):
            assert o.id == f"{u.id}.{i}"
            assert 0 <= o.at <= len(u.say) and 0 <= o.t <= u.dur and o.dur > 0
            if o.k.startswith("fig."):
                assert o.fig in lesson.figs
            if o.k.startswith("mat."):
                assert o.mat in lesson.materials


def test_golden_p01_cue_offsets():
    """MVP-ARCH §4.4: the cues of b3.u1 sit at characters 15, 21, 21, 41."""
    lesson = c.Lesson.model_validate(load("p01.lesson.json"))
    u = next(u for b in lesson.stanzas for u in b.utts if u.id == "b3.u1")
    assert u.say == "第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。"
    assert [o.at for o in u.ops] == [15, 21, 21, 41]
    assert [o.k for o in u.ops] == ["fig.pulse", "fig.show", "fig.mark", "fig.show"]
    mark = next(o for b in lesson.stanzas for u in b.utts for o in u.ops if o.k == "mat.mark")
    assert mark.src == "q1.L1[22:30]" and mark.style == "rule" and not mark.coarse
