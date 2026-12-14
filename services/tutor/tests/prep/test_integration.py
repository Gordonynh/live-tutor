"""The pipeline with the real compiler (boardscript) and kernel, in-process."""

import json

import pytest
from contracts import Lesson

from tutor.modelport import FakeModel
from tutor.prep.pipeline import all_utts, prepare
from tutor.prep.toolchain import BoardScriptToolchain, load_toolchain


@pytest.fixture
def real(deps):
    deps.toolchain = load_toolchain()
    assert isinstance(deps.toolchain, BoardScriptToolchain)
    return deps


def golden(root, name) -> Lesson:
    return Lesson.model_validate_json((root / f"fixtures/golden/{name}.lesson.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("pid, fact, exact", [("p01", "phi", "2*pi/3"), ("p02", "sintheta", "sqrt(6)/3")])
async def test_replay_lesson_matches_golden(real, root, pid, fact, exact):
    state = await prepare(pid, real, text=real.model.problems[pid], hint=pid)
    assert state.status == "ready", state.message
    lesson, want = state.lesson, golden(root, pid)
    assert [u.say for u in all_utts(lesson)] == [u.say for u in all_utts(want)]
    assert [[(o.k, o.at) for o in u.ops] for u in all_utts(lesson)] == [[(o.k, o.at) for o in u.ops] for u in all_utts(want)]
    assert [qa.id for qa in lesson.qas] == [qa.id for qa in want.qas] and len(lesson.qas) >= 5
    assert all(u.dur > 0 and u.timing == "interp" and u.audio is None and u.times for u in all_utts(lesson))
    assert lesson.figs.keys() == want.figs.keys() and lesson.materials["D1"].pages
    kernel = json.loads((real.lessons_dir / pid / "kernel.json").read_text(encoding="utf-8"))
    assert kernel["F"]["facts"][fact]["exact"] == exact
    if pid == "p01":
        assert kernel["F"]["facts"]["phi"]["deg"]["exact"] == "120"


async def test_voiced_lesson_is_baked_with_word_timings(real, voiced_tts):
    real.tts = voiced_tts
    state = await prepare("p01", real, text=real.model.problems["p01"])
    assert state.status == "ready", state.message
    for u in all_utts(state.lesson):
        assert u.timing == "tts" and u.audio == f"audio/{u.id}.mp3" and u.times
        assert all(0 <= op.t <= u.dur for op in u.ops)


async def test_typed_text_without_a_photo_still_compiles(real, p01_script):
    """A problem that matches no golden material gets a text material with synthetic anchors."""
    text = ("如图，在四棱锥 P-ABCD 中，底面 ABCD 是边长为 2 的正方形，\nPA⊥底面 ABCD，PA=2。\n"
            "(1) 求证：BD⊥平面 PAC；\n(2) 求二面角 B-PC-D 的大小。")  # same four lines as the script expects
    real.materials.golden_dir = real.lessons_dir  # no golden photos around
    real.model = FakeModel([p01_script])
    state = await prepare("t1", real, text=text)
    assert state.status == "ready", state.message
    material = state.lesson.materials["D1"]
    assert material.kind == "text" and material.pages == [] and "PA⊥底面ABCD" in material.text
    marks = [op for u in all_utts(state.lesson) for op in u.ops if op.k == "mat.mark"]
    assert marks and not any(op.coarse for op in marks)  # quotes resolve on the synthetic anchors


async def test_real_diagnostics_drive_the_repair_loop(real, p01_script):
    broken = p01_script.replace("@1 show F.body", "@1 show F.ZZ")
    real.model = FakeModel([broken, p01_script])
    state = await prepare("p01", real, material_id="d1")  # the photo's OCR text is the problem
    assert state.status == "ready", state.message
    repair = real.model.calls[1]
    line = 1 + broken.splitlines().index("@1 show F.ZZ")  # the diagnostic carries the script's line number
    assert repair.role == "repair" and f"第{line}行 [规则1] 图 F 里没有点 Z" in repair.messages[-1].content

    real.model = FakeModel([broken])
    state = await prepare("p01b", real, material_id="d1")
    assert (state.status, state.reason) == ("failed", "script_error") and len(real.model.calls) == 3


async def test_a_script_quoting_what_the_material_does_not_say_fails(real, root):
    """FIX3 §1, the upload path: p05's script against a p05 material where ``Aa`` reads ``aa`` used
    to compile with rule-4 warnings only. A missed quote with a letter or a digit is now an error."""
    from contracts import AnchorIndex
    from tutor.prep.materials import MaterialBundle, summarize
    from tutor.prep.toolchain import ScriptError

    detail = real.materials.fixture("d5")
    data = detail.index.model_dump(mode="json")
    for block in data["blocks"]:
        for ln in block["lines"]:
            for ch in ln["chars"]:
                ch["c"] = "a" if ch["c"] == "A" else ch["c"]
            ln["text"] = ln["text"].replace("A", "a")
    index = AnchorIndex.model_validate(data)
    assert any("基因型为aa" in ln.text for b in index.blocks for ln in b.lines)
    bundle = MaterialBundle(detail.material, index, summarize(detail.material, index))
    script = (root / "fixtures/scripts/p05.bs").read_text(encoding="utf-8")
    with pytest.raises(ScriptError) as e:
        real.toolchain.compile(script, {"D1": bundle})
    assert "[规则4]" in str(e.value) and "基因型为Aa" in str(e.value) and "一字不差" in str(e.value)
    # the unchanged material still compiles without diagnostics
    good = MaterialBundle(detail.material, detail.index, detail.summary)
    assert not real.toolchain.compile(script, {"D1": good}).lesson.warnings


async def test_a_paper_crop_of_a_sample_problem_replays_on_the_sample_material(real, make_materials):
    """V09 integration: a question cropped from a paper (printed number and score, other line breaks) is the very
    problem of p01; the replayed script quotes d1's lines, so the lesson is built on d1, not on the crop."""
    import httpx
    from contracts import MaterialDetail

    from tutor.prep.materials import text_material

    body = real.model.problems["p01"].replace("\n", "")
    wrapped = "7．（18分）" + body[:20] + "\n" + body[20:47] + "\n" + body[47:]
    crop = text_material(wrapped)
    crop.material.id = crop.index.material = "mcrop0000001"
    crop.material.kind = "photo"
    detail = MaterialDetail(material=crop.material, index=crop.index, summary=crop.summary)

    def ingest(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/materials/mcrop0000001":
            return httpx.Response(200, content=detail.model_dump_json())
        return httpx.Response(404, json={"detail": "no"})

    real.materials = make_materials(ingest)
    state = await prepare("c1", real, material_id="mcrop0000001")
    assert state.status == "ready", state.message
    assert state.lesson.materials["D1"].id == "d1"
    # the sample's own material keeps itself
    real.materials = make_materials()
    state = await prepare("c2", real, material_id="d1")
    assert state.status == "ready", state.message
    assert state.lesson.materials["D1"].id == "d1"
