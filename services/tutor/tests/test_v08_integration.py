"""v0.8 integration (lead, docs/handoff/V08.md): the seams between the packages that no single package owned.

- ``app.py`` mounts the generated-pictures router; the switch reads OFF on a fresh install (no request to any model).
- ``LiveBrain.stream_tts()``: the engine of live answers when it can stream, else None (the session asks at greet).
- ``BoardScriptToolchain.pic_gen``: the settings switch decides at compile time whether ``pic gen`` lines stay.
- ``pipeline._pictures``: after ``ready`` the lesson's pictures settle to ready / failed and every package file is
  patched; a timeout or a switched-off setting gives the failed card, the lesson is never failed by a picture.
- ``provider_mock``: the ``/_mock/speech`` and ``/_mock/images`` hooks the browser tests use.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from contracts import Lesson, TtsResult
from contracts.ports import TtsChunk
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
S08 = ROOT / "fixtures" / "v08"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- app: pictures router, off by default


def test_app_mounts_pictures_switch_off_by_default(tmp_path):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    with TestClient(create_app(settings, lambda: None)) as client:  # type: ignore[arg-type,return-value]
        got = client.get("/api/settings/pictures")
        assert got.status_code == 200
        body = got.json()
        assert body["on"] is False and body["max_per_lesson"] == 4 and body["timeout_s"] == 15
        # a missing picture is a 404, never a directory listing or another file
        assert client.get("/api/lessons/p01/pics/gen.1.png").status_code == 404
        assert client.get("/api/lessons/p01/pics/..%2Flesson.json").status_code == 404
        # switching it on is stored next to the provider settings (gitignored), and read back
        put = client.put("/api/settings/pictures", json={"on": True, "model": None})
        assert put.status_code == 200 and put.json()["on"] is True
        assert json.loads((settings.providers_file.parent / "pictures.json").read_text(encoding="utf-8"))["on"] is True


# ---------------------------------------------------------------- LiveBrain.stream_tts


class _StreamVoice:
    name = "mock:tts:alloy"

    async def synthesize(self, say: str) -> TtsResult:  # pragma: no cover - not called here
        raise AssertionError

    async def stream(self, say: str):  # pragma: no cover - not called here
        yield TtsChunk(pcm=b"\0\0")


class _WholeVoice:
    name = "edge-tts:zh"

    async def synthesize(self, say: str) -> TtsResult:  # pragma: no cover
        raise AssertionError


def test_live_brain_stream_tts_only_for_streaming_engines():
    from tutor.live.chain import LiveBrain

    lesson = Lesson.model_validate_json((ROOT / "fixtures" / "golden" / "p01.lesson.json").read_text(encoding="utf-8"))
    assert LiveBrain(lesson, tts=_StreamVoice()).stream_tts().name == "mock:tts:alloy"
    assert LiveBrain(lesson, tts=_WholeVoice()).stream_tts() is None  # edge-tts: MP3 only, whole sentences
    assert LiveBrain(lesson, tts=None).stream_tts() is None


# ---------------------------------------------------------------- the switch at compile time


def _s08_compile(on: bool):
    from tutor.prep.materials import text_material
    from tutor.prep.toolchain import load_toolchain

    sys_path_tools = str(ROOT / "fixtures" / "tools")
    import sys

    sys.path.insert(0, sys_path_tools)
    try:
        from build_golden_v05 import problem_text
    finally:
        sys.path.remove(sys_path_tools)
    problem = problem_text((S08 / "s08.md").read_text(encoding="utf-8"))
    toolchain = load_toolchain(lint=False)
    toolchain.pic_gen = lambda: on  # type: ignore[attr-defined]
    src = (S08 / "s08.bs").read_text(encoding="utf-8")
    return toolchain.compile(src, {"D1": text_material(problem)}, problem_text=problem, strict=False).lesson


def _pics(lesson: Lesson) -> list:
    return [op for st in lesson.stanzas for u in st.utts for op in u.ops if op.k == "pic"]


def test_pictures_switch_decides_at_compile_time():
    on = _s08_compile(True)
    (pic,) = _pics(on)
    assert pic.gen is not None and pic.gen.state == "pending" and pic.gen.n == 1 and pic.gen.img is None
    off = _s08_compile(False)
    assert _pics(off) == []  # the default: the line is dropped (with a warning), the sentence stays
    assert [u.say for st in off.stanzas for u in st.utts] == [u.say for st in on.stanzas for u in st.utts]
    # the slider's family is there either way (WP8-E), the narration says the default value
    fam = on.figs["G"].curves["f"].family
    assert fam is not None and fam.values[fam.at] == 1


# ---------------------------------------------------------------- after ready: pictures settle, packages patched


class _TimeoutPort:
    name = "mock:gpt-image-1"

    async def generate(self, prompt: str, w: int, h: int):
        from tutor.providers.base import ProviderError

        raise ProviderError("timeout", "生成插图超时")


@pytest.mark.parametrize("setting, reason", [((False, None), "off"), ((True, None), "no_model"), ((True, "timeout"), "timeout")])
def test_pictures_after_ready_fail_softly_and_patch_every_package(tmp_path, setting, reason, caplog):
    from tutor.prep import pictures as P
    from tutor.prep.pipeline import PrepDeps, _pictures

    lesson = _s08_compile(True)
    folder = tmp_path / "s08"
    folder.mkdir()
    for name in ("lesson.json", "lesson@1.25x.json"):
        (folder / name).write_text(lesson.model_dump_json(), encoding="utf-8")
    on, port = setting
    deps = PrepDeps(model=None, toolchain=None, tts=None, materials=None, lessons_dir=tmp_path,  # type: ignore[arg-type]
                    pictures=lambda: (on, _TimeoutPort() if port else None))
    caplog.set_level("INFO")
    run(_pictures(deps, folder, lesson))
    for name in ("lesson.json", "lesson@1.25x.json"):
        (pic,) = _pics(Lesson.model_validate_json((folder / name).read_text(encoding="utf-8")))
        assert pic.gen.state == "failed" and pic.gen.img is None
    assert not (folder / P.PIC_DIR).exists() or not any((folder / P.PIC_DIR).iterdir())
    assert "小球" not in caplog.text  # logs carry no caption
    assert f"reason={reason}" in caplog.text


def test_pictures_step_is_a_no_op_without_pic_gen(tmp_path):
    from tutor.prep.pipeline import PrepDeps, _pictures

    lesson = _s08_compile(False)
    called = []
    deps = PrepDeps(model=None, toolchain=None, tts=None, materials=None, lessons_dir=tmp_path,  # type: ignore[arg-type]
                    pictures=lambda: called.append(1) or (True, None))
    run(_pictures(deps, tmp_path, lesson))
    assert called == []


# ---------------------------------------------------------------- provider_mock hooks for the browser tests


def test_mock_speech_and_images_hooks():
    from tutor.testing import provider_mock as M

    cfg = M.MockConfig()
    with TestClient(M.make_app(cfg)) as c:
        assert c.post("/_mock/speech", json={"first_delay_s": 0.05, "chunk_delay_s": 0.04, "chunk_bytes": 1920, "tone": True}).json() == {"ok": True}
        assert (cfg.speech_first_delay_s, cfg.speech_chunk_delay_s, cfg.speech_chunk_bytes, cfg.speech_tone) == (0.05, 0.04, 1920, True)
        assert c.post("/_mock/speech", json={"nope": 1}).status_code == 400
        c.post("/_mock/speech", json={})
        assert (cfg.speech_first_delay_s, cfg.speech_chunk_delay_s, cfg.speech_chunk_bytes, cfg.speech_tone) == (0.0, 0.0, 4800, False)

        auth = {"authorization": f"Bearer {M.KEY}"}
        listed = lambda: {m["id"] for m in c.get("/openai/v1/models", headers=auth).json()["data"]}  # noqa: E731
        assert not listed() & set(cfg.image_models)  # nothing picks an image model by itself
        c.post("/_mock/images", json={"listed": True, "delay_s": 2})
        assert set(cfg.image_models) <= listed() and cfg.image_delay_s == 2
        c.post("/_mock/images", json={})
        assert not listed() & set(cfg.image_models) and cfg.image_delay_s == 0


def test_mock_reply_hook_scripts_and_restores():
    from tutor.testing import provider_mock as M

    cfg = M.MockConfig(reply="原来的")
    with TestClient(M.make_app(cfg)) as c:
        c.post("/_mock/reply", json={"text": "> 因为两条垂线都垂直于棱。"})
        assert cfg.reply == "> 因为两条垂线都垂直于棱。"
        c.post("/_mock/reply", json={"text": "> 第二句。"})
        assert c.post("/_mock/reply", json={"bad": 1}).status_code == 400
        c.post("/_mock/reply", json={})
        assert cfg.reply == "原来的"


# ---------------------------------------------------------------- FIX8 #6: narration must not lean on a picture


def _s08_leaning_compile(on: bool, strict: bool):
    from tutor.prep.materials import text_material
    from tutor.prep.toolchain import ScriptError, load_toolchain

    import sys

    sys.path.insert(0, str(ROOT / "fixtures" / "tools"))
    try:
        from build_golden_v05 import problem_text
    finally:
        sys.path.remove(str(ROOT / "fixtures" / "tools"))
    problem = problem_text((S08 / "s08.md").read_text(encoding="utf-8"))
    toolchain = load_toolchain(lint=False)
    toolchain.pic_gen = lambda: on  # type: ignore[attr-defined]
    src = (S08 / "s08.bs").read_text(encoding="utf-8")
    lines = src.splitlines()
    k = next(i for i, ln in enumerate(lines) if "pic gen" in ln and not ln.startswith("#"))
    say = max(i for i in range(k) if lines[i].startswith(">"))
    lines[say] = lines[say].rstrip("。") + "，看图中左边的那个部分。"
    try:
        return toolchain, toolchain.compile("\n".join(lines) + "\n", {"D1": text_material(problem)},
                                            problem_text=problem, strict=strict)
    except ScriptError as e:
        return toolchain, e


def test_fix8_a_sentence_leaning_on_a_generated_picture_goes_to_repair():
    from tutor.prep.toolchain import ScriptError

    _, out = _s08_leaning_compile(True, strict=True)
    assert isinstance(out, ScriptError)
    assert any("[插图]" in d and "看图中左边" not in d.split("：")[0] for d in out.diagnostics)
    # switched off the picture line is dropped, so nothing leans on it
    _, off = _s08_leaning_compile(False, strict=True)
    assert not (isinstance(off, ScriptError) and any("[插图]" in d for d in off.diagnostics))


def test_fix8_the_writer_rule_follows_the_switch():
    from tutor.prep.pictures import WRITER_RULE, writer_rules
    from tutor.prep.toolchain import load_toolchain

    t = load_toolchain(lint=False)
    t.pic_gen = lambda: True  # type: ignore[attr-defined]
    assert writer_rules("R", t) == f"R\n{WRITER_RULE}"
    t.pic_gen = lambda: False  # type: ignore[attr-defined]
    assert writer_rules("R", t) == "R"
    t.pic_gen = None  # type: ignore[attr-defined]
    assert writer_rules("R", t) == "R"
    assert writer_rules("R", object()) == "R"
