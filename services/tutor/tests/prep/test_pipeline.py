"""The prep pipeline in isolation: ReplayModel / FakeModel, SilentTts, and the golden stand-in
for compiler + kernel (the real ones are exercised in test_integration.py)."""

import json

import httpx
from contracts import Lesson, LessonState, MaterialDetail, TtsResult

from tutor.modelport import FakeModel
from tutor.prep.pipeline import MAX_REPAIRS, TTS_CONCURRENCY, TTS_OUTAGE_AFTER, TTS_RETRY_DELAYS_S, all_utts, prepare
from tutor.prep.toolchain import ScriptError


class PickyToolchain:
    """Rejects scripts containing ``!bad``; otherwise the wrapped toolchain. Records each call."""

    name = "picky"

    def __init__(self, inner):
        self.inner = inner
        self.calls: list[dict] = []

    def compile(self, src, materials, *, problem_text=None, strict=True):
        self.calls.append({"src": src, "strict": strict, "problem_text": problem_text, "aliases": list(materials)})
        if "!bad" in src:
            raise ScriptError(["第3行 [规则1] 引用的实体 F.X 不存在"])
        return self.inner.compile(src, materials, problem_text=problem_text, strict=strict)

    def bake(self, lesson, voiced):
        return self.inner.bake(lesson, voiced)


async def run(deps, lesson_id="p01", **kw):
    states: list[LessonState] = []
    final = await prepare(lesson_id, deps, on_state=states.append, **kw)
    assert states[-1] == final
    return final, [s.status for s in states]


async def test_replay_goes_through_every_stage(deps, p01_text, p01_script):
    final, statuses = await run(deps, text=p01_text)
    assert statuses == ["ocr", "model", "script", "tts", "ready"]
    assert final.status == "ready" and final.reason is None

    folder = deps.lessons_dir / "p01"
    assert sorted(p.name for p in folder.iterdir()) == ["audio", "kernel.json", "lesson.json", "script.bs"]
    assert (folder / "script.bs").read_text(encoding="utf-8") == p01_script
    lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
    assert lesson == final.lesson and lesson.id == "p01"
    assert len([qa for qa in lesson.qas if not qa.id.startswith("_")]) >= 4
    assert {"_fallback", "_filler"} <= {qa.id for qa in lesson.qas}
    # SilentTts: no audio anywhere, interpolated timeline, and the lesson says so
    utts = list(all_utts(lesson))
    assert len(utts) >= 24 and all(u.audio is None and u.timing == "interp" and u.dur > 0 for u in utts)
    assert not list((folder / "audio").iterdir())
    assert any("无声" in w for w in lesson.warnings)
    # the typed text is the golden photo's problem, so the lesson annotates that material
    assert lesson.materials["D1"].id == "d1" and lesson.materials["D1"].pages[0].img == "d1.png"
    phi = json.loads((folder / "kernel.json").read_text(encoding="utf-8"))["F"]["facts"]["phi"]
    assert phi["exact"] == "2*pi/3" and phi["deg"]["exact"] == "120"


async def test_lesson_id_is_the_package_id(deps, p01_text):
    final, _ = await run(deps, "demo-1", text=p01_text)
    assert final.lesson.id == "demo-1" and (deps.lessons_dir / "demo-1" / "lesson.json").is_file()


async def test_unknown_problem_fails_with_model_not_configured(deps):
    final, statuses = await run(deps, "x1", text="已知数列 {an} 满足 a1=1，an+1=2an+1，求通项公式。")
    assert statuses == ["ocr", "model", "failed"]
    assert (final.status, final.reason, final.lesson) == ("failed", "model_not_configured", None)
    assert final.message == "还没接上大模型，这道题先讲不了。去模型设置接一个模型，再重新备课。"
    saved = LessonState.model_validate_json((deps.lessons_dir / "x1" / "state.json").read_text(encoding="utf-8"))
    assert saved == final and not (deps.lessons_dir / "x1" / "lesson.json").exists()


async def test_a_near_duplicate_of_a_fixture_is_not_given_its_lecture(deps):
    """FIX3 §1. One letter away from p05 (similarity 0.97): the answer is 1/3, not the fixture's 1/6."""
    p05 = deps.model.problems["p05"]
    for old, new in [("基因型为 Aa 的正常女性", "基因型为 aa 的患病女性"), ("常染色体隐性", "伴 X 染色体隐性")]:
        variant = p05.replace(old, new)
        assert variant != p05
        final, statuses = await run(deps, "near", text=variant)
        assert statuses == ["ocr", "model", "failed"] and final.reason == "model_not_configured"
        assert "样例 p05 很像，但不是同一道题" in final.message
        assert not (deps.lessons_dir / "near" / "lesson.json").exists()
        # and the golden photo of p05 is not passed off as what was typed
        bundle = await deps.materials.resolve(None, variant)
        assert bundle.material.kind == "text" and bundle.material.id != "d5" and new.replace(" ", "") in bundle.material.text
    same = await deps.materials.resolve(None, p05)
    assert same.material.id == "d5"  # the very text still shows the photo


async def test_repair_loop_converges(deps, p01_text, p01_script):
    deps.model = FakeModel(["lesson p01 x\n!bad", p01_script])
    deps.toolchain = picky = PickyToolchain(deps.toolchain)
    final, statuses = await run(deps, text=p01_text)
    assert final.status == "ready"
    assert statuses == ["ocr", "model", "script", "model", "script", "tts", "ready"]
    first, repair = deps.model.calls
    assert first.role == "script" and "<problem>" in first.messages[0].content and "[D1.q1.L1]" in first.messages[0].content
    assert repair.role == "repair" and [m.role for m in repair.messages] == ["user", "assistant", "user"]
    assert repair.messages[1].content == "lesson p01 x\n!bad"
    assert "第3行 [规则1] 引用的实体 F.X 不存在" in repair.messages[2].content
    assert [c["strict"] for c in picky.calls] == [True, True]
    assert picky.calls[0]["aliases"] == ["D1"] and "边长为 2 的正方形" in picky.calls[0]["problem_text"]


async def test_repair_loop_gives_up_after_two_repairs(deps, p01_text):
    deps.model = FakeModel(["lesson p01 x\n!bad"])
    deps.toolchain = picky = PickyToolchain(deps.toolchain)
    final, statuses = await run(deps, text=p01_text)
    assert (final.status, final.reason) == ("failed", "script_error")
    assert "F.X 不存在" not in final.message and "F.X 不存在" in final.progress.detail  # debug view only
    assert len(deps.model.calls) == 1 + MAX_REPAIRS == 3
    assert [c["strict"] for c in picky.calls] == [True, True, False]  # last attempt: checks become warnings
    assert statuses.count("script") == 3 and statuses[-1] == "failed"


async def test_voiced_lesson_writes_audio_and_bakes(deps, p01_text, voiced_tts):
    deps.tts = voiced_tts
    final, _ = await run(deps, text=p01_text)
    utts = list(all_utts(final.lesson))
    assert sorted(voiced_tts.said) == sorted(u.say for u in utts)  # stanzas, qa branches, fallback, fillers
    folder = deps.lessons_dir / "p01"
    for u in utts:
        assert u.audio == f"audio/{u.id}.mp3" and u.timing == "tts"
        assert (folder / u.audio).read_bytes() == b"ID3" + u.say.encode()
    assert {"audio/qa._fallback.u1.mp3", "audio/qa._filler.u1.mp3", "audio/b1.u1.mp3"} <= {u.audio for u in utts}
    assert final.lesson.warnings == []


async def test_tts_failure_degrades_to_a_silent_lesson(deps, p01_text, broken_tts):
    deps.tts = broken_tts
    final, statuses = await run(deps, text=p01_text)
    assert statuses[-2:] == ["tts", "ready"]
    utts = list(all_utts(final.lesson))
    assert all(u.audio is None and u.timing == "interp" for u in utts)
    n = len(utts)
    assert any("配音不可用" in w and "network is unreachable" in w and f"{n}/{n} 句无声" in w for w in final.lesson.warnings)
    # down from the start: the batch stops after a few failures, one retry pass does the same, no more
    assert broken_tts.calls <= 2 * (TTS_OUTAGE_AFTER + TTS_CONCURRENCY)


async def test_one_tts_hiccup_is_retried_and_the_lesson_is_fully_voiced(deps, p01_text, flaky_tts):
    """Review defect #8: one failure must not leave the rest of the lesson silent."""
    deps.tts = tts = flaky_tts(lambda n, say: n in (2, 9, 10))
    final, _ = await run(deps, text=p01_text)
    utts = list(all_utts(final.lesson))
    assert final.status == "ready" and final.lesson.warnings == []
    assert all(u.audio == f"audio/{u.id}.mp3" and u.timing == "tts" for u in utts)
    assert len(list((deps.lessons_dir / "p01" / "audio").iterdir())) == len(utts) >= 24
    assert tts.calls == len(utts) + 3 and sorted(tts.said) == sorted(u.say for u in utts)  # only the failed ones again


async def test_a_burst_of_tts_failures_ends_the_pass_and_the_retry_finishes_it(deps, p01_text, flaky_tts):
    deps.tts = tts = flaky_tts(lambda n, say: 3 <= n <= 8)  # more than TTS_OUTAGE_AFTER in a row
    final, _ = await run(deps, text=p01_text)
    assert final.lesson.warnings == [] and all(u.audio for u in all_utts(final.lesson))
    n = len(list(all_utts(final.lesson)))
    assert n + 6 <= tts.calls < 2 * n - 2  # the first pass gave up early instead of failing once per sentence


async def test_a_sentence_that_never_voices_makes_the_whole_lesson_silent(deps, p01_text, p01_lesson, flaky_tts):
    """All or nothing: a lesson is never written with some sentences voiced and some silent."""
    stubborn = p01_lesson.stanzas[1].utts[0].say
    deps.tts = tts = flaky_tts(lambda n, say: say == stubborn)
    final, statuses = await run(deps, text=p01_text)
    utts = list(all_utts(final.lesson))
    assert sum(u.say == stubborn for u in utts) == 1
    assert statuses[-1] == "ready"  # still playable, as documented for a lesson without TTS (§9.3)
    assert all(u.audio is None and u.timing == "interp" for u in utts)
    assert not list((deps.lessons_dir / "p01" / "audio").iterdir())
    (warning,) = final.lesson.warnings
    assert "配音不完整" in warning and f"1/{len(utts)} 句重试 2 次后仍然失败" in warning and "整节课改为无声" in warning and "503" in warning
    assert tts.calls == len(utts) + len(TTS_RETRY_DELAYS_S)  # the stubborn sentence: batch + 2 retries
    lesson = Lesson.model_validate_json((deps.lessons_dir / "p01" / "lesson.json").read_text(encoding="utf-8"))
    assert lesson == final.lesson


async def test_a_sentence_with_nothing_to_speak_stays_silent_without_degrading_the_rest(deps, p01_text, p01_lesson):
    from tutor.tts import SilentTts, TtsError

    mute = p01_lesson.stanzas[1].utts[0].say

    class Picky:
        name = "picky-voice"

        async def synthesize(self, say):
            if say == mute:
                raise TtsError("nothing to speak")
            res = await SilentTts(words=True).synthesize(say)
            return res.model_copy(update={"audio": b"ID3", "mime": "audio/mpeg"})

    deps.tts = Picky()
    final, _ = await run(deps, text=p01_text)
    utts = list(all_utts(final.lesson))
    (silent,) = [u for u in utts if u.audio is None]
    assert silent.say == mute and sum(u.audio is not None for u in utts) == len(utts) - 1 >= 23
    assert len(final.lesson.warnings) == 1 and silent.id in final.lesson.warnings[0]


async def test_engine_without_audio_is_retried_through_reset(deps, p01_text):
    """A wrapper that swallows errors (FallbackTts) returns silent results: those count as failures,
    and ``reset()`` is called before each retry pass."""
    from tutor.tts import FallbackTts, TtsUnavailable

    class Engine:
        name = "engine"
        calls = 0

        async def synthesize(self, say):
            Engine.calls += 1
            if Engine.calls == 2:
                raise TtsUnavailable("503")
            return TtsResult(audio=b"ID3", mime="audio/mpeg", dur=1000, words=[])

    deps.tts = FallbackTts(Engine(), trip_after=1, cooldown_s=3600)  # the v0.1 behaviour: silent after one failure
    final, _ = await run(deps, text=p01_text)
    assert final.lesson.warnings == [] and all(u.audio for u in all_utts(final.lesson))


async def test_material_from_ingest(deps, make_materials, root):
    detail = MaterialDetail.model_validate(
        {**json.loads(make_materials().fixture("d1").model_dump_json()), "summary": "材料 D1（照片，1 页）\n[D1.q1.L1] …"}
    )
    detail.material.id = detail.index.material = "m-abc"
    seen = []

    def ingest(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path == "/materials/m-abc":
            return httpx.Response(200, content=detail.model_dump_json(), headers={"content-type": "application/json"})
        return httpx.Response(404, json={"detail": "not found"})

    deps.materials = make_materials(ingest)
    final, _ = await run(deps, material_id="m-abc")  # no text: the OCR text is the problem
    assert final.status == "ready" and final.lesson.materials["D1"].id == "m-abc"
    assert seen == ["GET /materials/m-abc"]

    final, statuses = await run(deps, "x2", material_id="missing")
    assert (final.status, final.reason, statuses) == ("failed", "material_not_found", ["ocr", "failed"])


async def test_material_falls_back_to_fixture_when_ingest_is_down(deps):
    final, _ = await run(deps, material_id="d2")
    assert final.status == "ready" and final.lesson.title == "直三棱柱线面角"
    final, _ = await run(deps, "x3", material_id="zz")
    assert (final.status, final.reason) == ("failed", "ingest_unavailable")


async def test_a_crash_in_a_sibling_package_is_reported_not_raised(deps, p01_text):
    class Exploding(PickyToolchain):
        def bake(self, lesson, voiced):
            raise ZeroDivisionError("boom")

    deps.toolchain = Exploding(deps.toolchain)
    final, _ = await run(deps, text=p01_text)
    assert (final.status, final.reason) == ("failed", "internal_error") and "boom" not in final.message
    assert final.progress.detail == "ZeroDivisionError"  # the exception's type, never its text, for the debug view


async def test_failed_rerun_keeps_the_earlier_package(deps, p01_text):
    await run(deps, text=p01_text)
    deps.model = FakeModel(["lesson p01 x\n!bad"])
    deps.toolchain = PickyToolchain(deps.toolchain)
    final, _ = await run(deps, text=p01_text)
    assert final.status == "failed"
    assert (deps.lessons_dir / "p01" / "lesson.json").is_file() and not (deps.lessons_dir / "p01" / "state.json").exists()
