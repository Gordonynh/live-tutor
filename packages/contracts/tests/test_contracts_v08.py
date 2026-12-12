"""v0.8 contracts (WP8-0; docs/V05-ARCH.md §2.3, §5.7, §6.6–6.7, §7, §9.4; handoff docs/handoff/V08-0.md): plane2d
(``PlaneScene`` / ``PlaneFig``), the plot2d slider (``SliderDecl`` / ``PlotFamily``), generated pictures (``OpPic.gen``),
units on calc values, streamed live answers (``live.utt.stream``, ``live.times``, ``live.sealed``, the 8-byte binary
frame header, ``ClientCaps.tts``) and the streaming voice port (``TtsChunk``, ``StreamTtsPort``). New fields are left out
of the JSON when absent, so every v0.7 message, scene, figure and op keeps its bytes."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import jsonschema
import pytest
from pydantic import TypeAdapter, ValidationError

import contracts as c
from contracts import session as s
from contracts.ports import TtsChunk, TtsResult, TtsWord

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "packages" / "contracts" / "schema"
TS = ROOT / "packages" / "contracts" / "ts" / "index.ts"
HANDOFF = ROOT / "docs" / "handoff" / "V08-0.md"

UP = TypeAdapter(c.UpMsg)
DOWN = TypeAdapter(c.DownMsg)
FIG = TypeAdapter(c.AnyFig)
SCENE = TypeAdapter(c.AnyScene)
OP = TypeAdapter(c.Op)

UTT = {"id": "qa.live2.u1", "say": "因为垂足落在边上。", "audio": None, "dur": 1800, "timing": "interp",
       "times": [[0, 9, 0, 1800]], "ops": []}


def schema(stem: str) -> dict:
    return json.loads((SCHEMA / f"{stem}.schema.json").read_text(encoding="utf-8"))


def ts_union(name: str) -> list[str]:
    body = TS.read_text(encoding="utf-8").split(f"export type {name} = ", 1)[1].split(";", 1)[0]
    return [part.strip() for part in body.split("|")]


def ts_interface(name: str) -> str:
    return TS.read_text(encoding="utf-8").split(f"export interface {name} {{", 1)[1].split("\n}", 1)[0]


def dump(adapter: TypeAdapter, raw: dict) -> dict:
    return json.loads(adapter.dump_json(adapter.validate_python(raw)))


# ------------------------------------------------------------------ v0.7 bytes unchanged


@pytest.mark.parametrize("raw", [
    {"t": "live.utt", "seq": 0, "utt": UTT, "turn": 1},
    {"t": "ready", "session": "s1", "asr": "web-speech", "tts": "none", "model": "replay",
     "stream": {"asr": True, "tts": False}},
])
def test_old_down_messages_keep_their_bytes(raw):
    assert dump(DOWN, raw) == raw


def test_old_greet_keeps_its_bytes():
    raw = {"t": "greet", "lesson_id": "p03", "caps": {"aec": True, "route": "local", "asr": "stream", "vad": "rms"}}
    assert dump(UP, raw) == raw


@pytest.mark.parametrize("raw", [
    {"name": "W", "kind": "calc", "vars": [{"name": "x", "domain": "real", "cond": None, "line": 3}], "funcs": [],
     "lets": [{"name": "a1", "expr": "2", "line": 4}], "asks": [], "proves": [],
     "checks": [{"name": "a", "expr": "29", "line": 6}]},
    {"name": "G", "kind": "plot2d", "funcs": [{"name": "f", "var": "x", "expr": "x**2", "line": 3}], "span": None,
     "lets": [], "asks": [], "proves": [], "checks": []},
])
def test_old_scenes_keep_their_bytes(raw):
    assert dump(SCENE, raw) == raw


def test_old_figure_and_op_keep_their_bytes():
    curve = {"tex": "f(x)", "paths": [[[0.0, 0.0], [1.0, 1.0]]]}
    assert json.loads(c.PlotCurve.model_validate(curve).model_dump_json()) == curve
    crop = {"id": "b1.u1.1", "at": 0, "t": 0, "dur": 900, "k": "pic", "material": "D1", "page": 0,
            "quad": [0.1, 0.1, 0.5, 0.1, 0.5, 0.4, 0.1, 0.4], "src": "q1.fig1"}
    assert dump(OP, crop) == crop
    fact = {"name": "h", "kind": "scalar", "expr": "value(h)", "exact": "15", "latex": "15", "spoken": "十五",
            "float": 15.0, "deg": None}
    assert json.loads(c.Fact.model_validate(fact).model_dump_json()) == fact


# ------------------------------------------------------------------ streamed live answers


def test_streamed_live_utt_and_its_followers():
    msg = DOWN.validate_python({"t": "live.utt", "seq": 0, "turn": 2, "stream": 7, "utt": UTT})
    assert isinstance(msg, c.LiveUtt) and msg.stream == 7 and msg.utt.audio is None
    times = DOWN.validate_python({"t": "live.times", "utt": "qa.live2.u1", "times": [[0, 2, 0, 410], [2, 9, 410, 1690]]})
    assert isinstance(times, c.LiveTimes) and times.times[1] == (2, 9, 410, 1690)
    sealed = DOWN.validate_python({"t": "live.sealed", "utt": "qa.live2.u1", "dur": 1712})
    assert isinstance(sealed, c.LiveSealed) and sealed.dur == 1712


@pytest.mark.parametrize("raw", [
    {"t": "live.utt", "seq": 0, "stream": 0, "utt": UTT},
    {"t": "live.utt", "seq": 0, "stream": 2**32, "utt": UTT},
    {"t": "live.sealed", "utt": "u", "dur": -1},
    {"t": "live.times", "utt": "u", "times": [[0, 1, 2]]},
    {"t": "live.sealed", "utt": "u"},
])
def test_streamed_messages_are_checked(raw):
    with pytest.raises(ValidationError):
        DOWN.validate_python(raw)


def test_client_caps_tts():
    caps = c.ClientCaps(aec=True, route="local", asr="stream", vad="silero", tts="stream")
    assert json.loads(caps.model_dump_json())["tts"] == "stream"
    with pytest.raises(ValidationError):
        c.ClientCaps(aec=True, route="local", asr="stream", vad="silero", tts="clip")


def test_frame_header_layout():
    frame = s.pack_stream_frame(7, 960, b"\x01\x00\xff\xff")
    assert frame.hex(" ") == "00 00 00 07 00 00 03 c0 01 00 ff ff"
    assert frame[:s.STREAM_HEADER_BYTES] == (7).to_bytes(4, "big") + (960).to_bytes(4, "big")
    assert s.unpack_stream_frame(frame) == (7, 960, b"\x01\x00\xff\xff")
    big = s.pack_stream_frame(2**32 - 1, 2**32 - 1, b"\x00" * s.STREAM_MAX_PAYLOAD)
    assert s.unpack_stream_frame(big)[:2] == (2**32 - 1, 2**32 - 1)
    assert (s.STREAM_RATE, s.STREAM_HEADER_BYTES, s.STREAM_MAX_PAYLOAD) == (24000, 8, 48000)
    assert c.STREAM_RATE == s.STREAM_RATE and c.pack_stream_frame is s.pack_stream_frame


@pytest.mark.parametrize("args", [(0, 0, b"\x00\x00"), (2**32, 0, b"\x00\x00"), (1, -1, b"\x00\x00"), (1, 2**32, b"\x00\x00"),
                                  (1, 0, b""), (1, 0, b"\x00"), (1, 0, b"\x00" * (s.STREAM_MAX_PAYLOAD + 2))])
def test_pack_refuses(args):
    with pytest.raises(ValueError):
        s.pack_stream_frame(*args)


@pytest.mark.parametrize("frame", [b"", b"\x00" * 8, b"\x00\x00\x00\x01\x00\x00\x00\x00\x00",
                                   b"\x00" * 8 + b"\x00\x00", b"\x00\x00\x00\x01" + b"\x00" * (4 + s.STREAM_MAX_PAYLOAD + 2)])
def test_unpack_refuses(frame):
    with pytest.raises(ValueError):
        s.unpack_stream_frame(frame)


# ------------------------------------------------------------------ ports


class Edge:
    name = "edge"

    async def synthesize(self, say: str) -> TtsResult:
        return TtsResult(audio=b"", dur=0, words=[])


class Streamer(Edge):
    name = "openai:pcm"

    async def stream(self, say: str) -> AsyncIterator[TtsChunk]:
        yield TtsChunk(pcm=b"\x00\x00" * 480)
        yield TtsChunk(words=[TtsWord(text="因为", t0=0, t1=410)])


def test_stream_port_is_its_own_runtime_check():
    assert isinstance(Edge(), c.TtsPort) and not isinstance(Edge(), c.StreamTtsPort)
    assert isinstance(Streamer(), c.TtsPort) and isinstance(Streamer(), c.StreamTtsPort)

    async def collect():
        return [ch async for ch in Streamer().stream("因为垂足落在边上。")]

    chunks = asyncio.run(collect())
    assert len(chunks[0].pcm) == 960 and chunks[0].words == [] and chunks[1].pcm == b""
    assert "TtsChunk" not in c.__all__  # Python only: gen.py exports every model of __all__ to TS


# ------------------------------------------------------------------ plane2d, slider, pictures, units


PLANE_FIG = {
    "kind": "plane2d", "w": 450.9, "h": 360.0, "scale": 90.9, "window": {"x0": -0.48, "x1": 4.48, "y0": -0.48, "y1": 3.48},
    "axes": True, "xticks": [{"v": 1.0, "tex": "1"}], "yticks": [],
    "pts": {"A": {"x": 43.6, "y": 43.6, "tex": "A", "side": "sw", "xtex": "0", "ytex": "0"}},
    "items": {"c1": {"kind": "circ", "pts": ["A"], "path": [[[0.0, 0.0], [1.0, 0.0], [0.0, 0.0]]], "r": 90.9,
                     "right": False, "label": [{"t": "math", "s": "c_1"}], "at": [90.0, 90.0], "side": "ne"}},
}


def test_plane_fig_and_scene():
    fig = FIG.validate_python(PLANE_FIG)
    assert isinstance(fig, c.PlaneFig) and fig.items["c1"].r == 90.9
    assert dump(FIG, PLANE_FIG) == PLANE_FIG
    with pytest.raises(ValidationError):
        FIG.validate_python({**PLANE_FIG, "pts": {"A": {**PLANE_FIG["pts"]["A"], "side": "up"}}})
    scene = SCENE.validate_python({
        "name": "P", "kind": "plane2d", "pts": [{"name": "A", "at": ["0", "0"], "line": 3}],
        "lets": [{"name": "M", "expr": {"fn": "mid", "args": ["A", "B"]}, "line": 5}],
        "items": [{"name": "AB", "kind": "seg", "pts": ["A", "B"], "expr": None, "right": False, "line": 4}],
        "asks": [], "proves": [], "checks": []})
    assert isinstance(scene, c.PlaneScene) and scene.axes is False


def test_plot_family_and_slider():
    fam = {"param": "a", "tex": "a", "values": [-1.0, 0.0, 1.0], "labels": ["-1", "0", "1"], "at": 2,
           "paths": [[[[0.0, 0.0], [1.0, -1.0]]], [[[0.0, 0.0], [1.0, 0.0]]], [[[0.0, 0.0], [1.0, 1.0]]]]}
    curve = c.PlotCurve.model_validate({"tex": "f(x)", "paths": fam["paths"][2], "family": fam})
    assert curve.family.paths[curve.family.at] == curve.paths
    sl = c.SliderDecl(name="a", lo="-1", hi="1", step="1", line=4)
    assert json.loads(sl.model_dump_json()) == {"name": "a", "lo": "-1", "hi": "1", "step": "1", "line": 4}


def test_pic_gen_op():
    raw = {"id": "b1.u1.1", "at": 6, "t": 0, "dur": 0, "k": "pic", "material": "", "page": 0,
           "quad": list(c.PIC_GEN_QUAD), "src": "gen.1",
           "gen": {"caption": "一辆小车在光滑水平面上", "n": 1, "w": 1024, "h": 768, "state": "pending", "img": None}}
    op = OP.validate_python(raw)
    assert isinstance(op, c.OpPic) and op.gen.state == "pending" and c.PIC_GEN_MAX == 4
    assert dump(OP, raw) == raw
    with pytest.raises(ValidationError):
        OP.validate_python({**raw, "gen": {**raw["gen"], "state": "broken"}})


def test_units():
    const = c.ConstDecl(name="v0", expr="20", line=4, unit="m/s")
    assert json.loads(const.model_dump_json())["unit"] == "m/s"
    var = c.VarDecl(name="t", domain="pos", cond="> 0", line=3, unit="s")
    assert var.unit == "s" and c.CheckDecl(name="h", expr="15", line=7, unit="m").unit == "m"
    fact = c.Fact(name="h", kind="scalar", expr="value(h)", exact="15", latex="15", spoken="十五", float=15.0, deg=None,
                  unit="m")
    assert json.loads(fact.model_dump_json())["unit"] == "m"


# ------------------------------------------------------------------ generated files


def test_generated_schema_and_ts_have_the_v08_names():
    down = json.dumps(schema("down-msg"))
    assert '"live.times"' in down and '"live.sealed"' in down
    lesson = json.dumps(schema("lesson"))
    for name in ("PlaneFig", "PlanePoint", "PlaneItem", "PlotFamily", "PicGen"):
        assert f'"{name}"' in lesson, name
    assert '"PlaneScene"' in json.dumps(schema("any-scene")) and '"SliderDecl"' in json.dumps(schema("any-scene"))
    assert {"LiveTimes", "LiveSealed"} <= set(ts_union("DownMsg"))
    assert "PlaneFig" in ts_union("AnyFig") and "PlaneScene" in ts_union("AnyScene")
    assert "gen?: PicGen | null;" in ts_interface("OpPic")
    assert "family?: PlotFamily | null;" in ts_interface("PlotCurve")
    assert "stream?: number | null;" in ts_interface("LiveUtt")
    assert 'tts?: "stream" | null;' in ts_interface("ClientCaps")
    assert "TtsChunk" not in TS.read_text(encoding="utf-8")
    jsonschema.validate({"t": "live.sealed", "utt": "u", "dur": 3}, schema("down-msg"))


# ------------------------------------------------------------------ the handoff's examples


def _examples() -> list[str]:
    text = HANDOFF.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    return [ln for b in blocks for ln in b.splitlines() if re.match(r'\{"(t|kind|id)":', ln)]


def test_handoff_examples_are_valid():
    lines = _examples()
    assert len(lines) >= 8
    for ln in lines:
        raw = json.loads(ln)
        if "k" in raw:  # an op (its `t` is a time, not a message type)
            OP.validate_python(raw)
        elif "t" in raw:
            (UP if raw["t"] == "greet" else DOWN).validate_python(raw)
        elif "name" in raw:
            SCENE.validate_python(raw)
        else:
            FIG.validate_python(raw)
