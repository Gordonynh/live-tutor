"""v1.1 contracts (WP11-0; docs/V11-ARCH.md §6.1, §7, §10.2; handoff docs/handoff/V11-0.md): drawing in live answers.
``live.fig`` (``LiveFig`` with ``SolidAdd`` / ``PlaneAdd``), ``ClientCaps.draw``, the static board of an answer
(``AnswerBoard`` on ``ChatMessage`` / ``ChatMessageCreate``) and ``PlaneScene.flat`` (``FlatDecl``)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import gen

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
GOLDEN = ROOT / "fixtures" / "golden"

CAPS = {"aec": True, "route": "local", "asr": "speech", "vad": "rms"}
DOWN = TypeAdapter(c.DownMsg)
UP = TypeAdapter(c.UpMsg)
SCENE = TypeAdapter(c.AnyScene)

# The keys of a plane2d scene in v1.0, in order (net only when the scene unfolds a solid).
V10_PLANE_KEYS = ["name", "kind", "axes", "pts", "lets", "items", "net", "asks", "proves", "checks"]


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def solid_fig() -> dict:
    return {"kind": "solid3d", "convex": True,
            "pts": {"A": [0, 0, 0], "B": [2, 0, 0], "C": [2, 2, 0], "P": [0, 0, 2]},
            "faces": [["A", "B", "C"], ["A", "B", "P"], ["B", "C", "P"], ["C", "A", "P"]],
            "segs": {}, "camera": {"yaw": -12.0, "pitch": 18.0}}


def plane_point(x: float, y: float, name: str) -> dict:
    return {"x": x, "y": y, "tex": name, "side": "sw", "xtex": "0", "ytex": "0"}


def plane_fig() -> dict:
    return {"kind": "plane2d", "w": 300.0, "h": 200.0, "scale": 90.0,
            "window": {"x0": -0.5, "x1": 2.8, "y0": -0.5, "y1": 1.7}, "axes": False, "xticks": [], "yticks": [],
            "pts": {"B": plane_point(45, 45, "B"), "D": plane_point(255, 45, "D"), "E": plane_point(150, 150, "E")},
            "items": {"BDE": {"kind": "poly", "pts": ["B", "D", "E"], "path": [], "r": None, "right": False,
                              "label": None, "at": None, "side": None}}}


def op(k: str, n: int, **kw) -> dict:
    return {"id": f"qa.live1.u2.{n}", "at": 0, "t": 0, "dur": 400, "k": k, "fig": "F", **kw}


# ------------------------------------------------------------------ live.fig


def test_live_fig_new_figure_round_trips():
    msg = DOWN.validate_python({"t": "live.fig", "turn": 3, "name": "Y", "fig": plane_fig()})
    assert isinstance(msg, c.LiveFig) and isinstance(msg.fig, c.PlaneFig) and msg.add is None
    raw = json.loads(msg.model_dump_json())
    assert "add" not in raw and raw["turn"] == 3
    jsonschema.validate(raw, schema("down-msg"))
    assert DOWN.validate_json(msg.model_dump_json()) == msg
    solid = DOWN.validate_python({"t": "live.fig", "name": "Y", "fig": solid_fig()})
    assert isinstance(solid.fig, c.Fig) and "turn" not in json.loads(solid.model_dump_json())


def test_live_fig_additions_round_trip():
    s = DOWN.validate_python({"t": "live.fig", "turn": 1, "name": "F",
                              "add": {"kind": "solid3d", "pts": {"M": [1, 1, 1]}, "segs": {"zm": ["M", "P"]}}})
    assert isinstance(s.add, c.SolidAdd) and s.add.pts["M"] == (1, 1, 1) and s.add.segs["zm"] == ("M", "P")
    assert "fig" not in json.loads(s.model_dump_json())
    p = DOWN.validate_python({"t": "live.fig", "turn": 1, "name": "P",
                              "add": {"kind": "plane2d", "pts": {"H": plane_point(100, 60, "H")},
                                      "items": {"EH": {"kind": "seg", "pts": ["E", "H"], "path": [], "r": None,
                                                       "right": False, "label": None, "at": None, "side": None}}}})
    assert isinstance(p.add, c.PlaneAdd) and list(p.add.items) == ["EH"]
    for msg in (s, p):
        raw = json.loads(msg.model_dump_json())
        jsonschema.validate(raw, schema("down-msg"))
        assert DOWN.validate_python(raw) == msg
    # additions are told apart by kind: plane points under a solid3d addition are refused
    with pytest.raises(ValidationError):
        DOWN.validate_python({"t": "live.fig", "name": "F",
                              "add": {"kind": "solid3d", "pts": {"H": plane_point(1, 2, "H")}, "segs": {}}})


@pytest.mark.parametrize("extra", [{}, {"fig": None, "add": None}, "both"])
def test_live_fig_needs_exactly_one_of_fig_and_add(extra):
    if extra == "both":
        extra = {"fig": plane_fig(), "add": {"kind": "solid3d", "pts": {}, "segs": {}}}
    with pytest.raises(ValidationError, match="exactly one of fig and add"):
        DOWN.validate_python({"t": "live.fig", "turn": 1, "name": "Y", **extra})
    with pytest.raises(ValidationError):
        c.LiveFig(t="live.fig", name="Y", **{k: v for k, v in extra.items() if v is not None})


def test_live_fig_is_a_down_message_only():
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "live.fig", "name": "Y", "fig": plane_fig()})
    assert '"live.fig"' in json.dumps(schema("down-msg"))


# ------------------------------------------------------------------ caps.draw: v1.0 bytes when absent


def test_caps_without_draw_keep_their_v10_bytes():
    v10 = '{"aec":true,"route":"local","asr":"speech","vad":"rms"}'
    assert c.ClientCaps(**CAPS).model_dump_json() == v10
    assert c.ClientCaps.model_validate_json(v10).model_dump_json() == v10
    assert c.ClientCaps(**CAPS, draw=False).model_dump_json() == v10
    greet = c.Greet(t="greet", lesson_id="L1", caps=c.ClientCaps(**CAPS, tts="stream"))
    assert greet.model_dump_json() == ('{"t":"greet","lesson_id":"L1","caps":{"aec":true,"route":"local",'
                                       '"asr":"speech","vad":"rms","tts":"stream"}}')
    assert c.ClientCaps(**CAPS).draw is False


def test_caps_carry_draw():
    g = UP.validate_python({"t": "greet", "lesson_id": "L1", "caps": {**CAPS, "draw": True}})
    assert g.caps.draw is True
    assert json.loads(g.model_dump_json())["caps"]["draw"] is True
    u = UP.validate_python({"t": "caps.update", "caps": {**CAPS, "draw": True}})
    assert u.caps.draw is True
    jsonschema.validate({"t": "greet", "lesson_id": "L1", "caps": {**CAPS, "draw": True}}, schema("up-msg"))
    with pytest.raises(ValidationError):
        UP.validate_python({"t": "greet", "lesson_id": "L1", "caps": {**CAPS, "draw": "maybe"}})


# ------------------------------------------------------------------ AnswerBoard on chat messages


def board() -> dict:
    return {"v": 1, "figs": {
        "Y": {"fig": plane_fig(), "base": None,
              "ops": [op("fig.show", 1, fig="Y", ents=["BDE"]), op("fig.meas", 2, fig="Y", ents=["BD"], tex="2")]},
        "F": {"fig": solid_fig(), "base": "F",
              "ops": [op("fig.show", 3, ents=["zm"]), op("fig.mark", 4, rel="right", pts=["B", "E", "P"]),
                      op("fig.pulse", 5, ents=["P"])]}}}


def test_answer_board_round_trips_on_messages():
    msg = c.ChatMessage(id=7, role="tutor", kind="answer", text="因为……", created_at=1.5, board=board())
    assert isinstance(msg.board.figs["Y"].fig, c.PlaneFig) and isinstance(msg.board.figs["F"].fig, c.Fig)
    assert [type(o).__name__ for o in msg.board.figs["F"].ops] == ["OpFigShow", "OpFigMark", "OpFigPulse"]
    assert msg.board.figs["Y"].base is None and msg.board.figs["F"].base == "F"
    raw = json.loads(msg.model_dump_json())
    assert c.ChatMessage.model_validate(raw) == msg
    detail = {"session": {"id": "s1", "title": "t", "created_at": 1, "updated_at": 1, "status": "ready"},
              "messages": [raw]}
    jsonschema.validate(detail, schema("chat-session-detail"))
    create = c.ChatMessageCreate(role="tutor", kind="answer", text="因为……", board=board())
    jsonschema.validate(json.loads(create.model_dump_json()), schema("chat-message-create"))
    assert c.ChatMessageCreate.model_validate_json(create.model_dump_json()) == create
    assert len(create.model_dump_json().encode()) < c.ANSWER_BOARD_MAX_BYTES


def test_answer_board_refuses_what_it_does_not_hold():
    bad_op = board()
    bad_op["figs"]["Y"]["ops"].append({"id": "x.1", "at": 0, "t": 0, "dur": 1, "k": "text", "role": "derive",
                                       "runs": [], "anchor": None})
    with pytest.raises(ValidationError):
        c.AnswerBoard.model_validate(bad_op)  # only fig.show / pulse / mark / meas
    with pytest.raises(ValidationError):
        c.AnswerBoard.model_validate({**board(), "v": 2})
    with pytest.raises(ValidationError):
        c.AnswerBoard.model_validate({"v": 1, "figs": {"Y": {"fig": plane_fig(), "ops": []}}})  # base is required
    with pytest.raises(ValidationError):
        c.AnswerBoard.model_validate({"v": 1, "figs": {"Y": {"fig": {"kind": "solid3d"}, "base": None, "ops": []}}})


def test_messages_without_board_keep_their_v10_bytes():
    msg = c.ChatMessage(id=3, role="user", kind="ask", text="为什么", spoken=True, created_at=2.0)
    assert msg.model_dump_json() == ('{"id":3,"role":"user","kind":"ask","text":"为什么","material_id":null,'
                                     '"lesson_id":null,"spoken":true,"created_at":2.0}')
    create = c.ChatMessageCreate(role="tutor", kind="answer", text="因为")
    assert create.model_dump_json() == '{"role":"tutor","kind":"answer","text":"因为","spoken":false}'
    assert c.ChatMessage.model_validate_json(msg.model_dump_json()).model_dump_json() == msg.model_dump_json()


# ------------------------------------------------------------------ PlaneScene.flat


def flat_scene() -> dict:
    return {"name": "Y", "kind": "plane2d", "pts": [], "lets": [],
            "items": [{"name": "BE", "kind": "seg", "pts": ["B", "E"], "expr": None, "right": False, "line": 4}],
            "flat": {"solid": "F", "poly": ["B", "D", "E"], "extra": ["O"], "given": {"h": "sqrt(2)"}, "line": 3},
            "asks": [], "proves": [], "checks": []}


def test_flat_round_trips():
    sc = SCENE.validate_python(flat_scene())
    assert isinstance(sc, c.PlaneScene) and isinstance(sc.flat, c.FlatDecl)
    assert sc.flat.poly == ["B", "D", "E"] and sc.flat.extra == ["O"] and sc.flat.coords == {}
    raw = json.loads(sc.model_dump_json())
    assert list(raw) == ["name", "kind", "axes", "pts", "lets", "items", "flat", "asks", "proves", "checks"]
    jsonschema.validate(raw, schema("any-scene"))
    filled = sc.model_copy(update={"flat": sc.flat.model_copy(update={"coords": {"B": ("2", "0", "0")}})})
    assert SCENE.validate_json(filled.model_dump_json()) == filled
    bare = c.FlatDecl(solid="F", poly=["B", "D", "E"], line=3)
    assert json.loads(bare.model_dump_json()) == {"solid": "F", "poly": ["B", "D", "E"], "extra": [], "given": {},
                                                  "coords": {}, "line": 3}
    with pytest.raises(ValidationError):
        c.FlatDecl.model_validate({"solid": "F", "poly": ["B", "D", "E"], "line": 3, "names": []})


def test_plane_scene_without_flat_keeps_its_keys():
    sc = flat_scene()
    del sc["flat"]
    sc["pts"] = [{"name": "A", "at": ["0", "0"], "line": 2}]
    dumped = SCENE.validate_python(sc).model_dump_json()
    assert "flat" not in json.loads(dumped)
    assert list(json.loads(dumped)) == [k for k in V10_PLANE_KEYS if k != "net"]


@pytest.mark.parametrize("pid", ["p01", "p02", "p03", "p04", "p05", "p06"])
def test_golden_scenes_keep_their_json(pid):
    raw = json.loads((GOLDEN / f"{pid}.scene.json").read_text(encoding="utf-8"))
    assert json.loads(SCENE.validate_python(raw).model_dump_json()) == raw


def test_existing_scripts_scenes_keep_their_bytes():
    """Every scene parsed from the sample scripts (and from local lessons, when there are any) has no ``flat`` key,
    plane2d scenes have exactly the v1.0 keys in order, and the JSON (the kernel cache key) survives a round trip."""
    bs = pytest.importorskip("boardscript")
    files = sorted((ROOT / "fixtures" / "scripts").glob("*.bs")) + sorted((ROOT / "data" / "lessons").glob("*/script.bs"))
    planes = 0
    for f in files:
        for fb in bs.parse(f.read_text(encoding="utf-8")).figs:
            scene = getattr(fb, "scene", None)
            if scene is None:
                continue
            dumped = scene.model_dump_json()
            raw = json.loads(dumped)
            assert "flat" not in raw, f
            if raw["kind"] == "plane2d":
                planes += 1
                assert list(raw) == [k for k in V10_PLANE_KEYS if k in raw], f
            assert SCENE.validate_json(dumped).model_dump_json() == dumped, f
    assert planes >= 1  # fixtures/scripts/p10.bs has a plane2d figure


# ------------------------------------------------------------------ generated files


def test_generated_files_are_fresh_and_carry_the_new_types():
    assert gen.main(["--check"]) == 0
    ts = TS.read_text(encoding="utf-8")
    for name in ("LiveFig", "SolidAdd", "PlaneAdd", "AnswerBoard", "AnswerFig", "FlatDecl"):
        assert f"export interface {name} " in ts, name
    assert "| LiveSealed | LiveFig;" in ts
    assert "  draw?: boolean;" in ts and "  board?: AnswerBoard | null;" in ts and "  flat?: FlatDecl | null;" in ts
