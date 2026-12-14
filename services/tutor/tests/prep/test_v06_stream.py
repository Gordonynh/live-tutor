"""WP6-L: preparing while playing and the reading stanza (docs/V05-ARCH.md §3.2, §3.5, §5.5, §7.3; acceptance 7
of §9.2).

Everything runs on mocks: the model is a scripted scenario (``tutor.testing.scenarios_v06`` / ``scenarios_v05``)
behind ``FakeHub`` / ``FakeChat`` (streamed in 3-character deltas), the TTS is ``MockTts`` (bytes, per-character
word times, a speed parameter). The compiler, kernel and vet layer are the real ones (``load_toolchain``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

import httpx
import pytest
from contracts import Lesson, LessonState, StanzaReady, TtsResult

from tutor.modelport.provider import ProviderModel
from tutor.prep import reading, stream
from tutor.prep.materials import MaterialSource, text_material
from tutor.prep.pipeline import AudioNames, PrepDeps, all_utts, prepare, speed_file
from tutor.prep.toolchain import load_toolchain
from tutor.prep.tts import CachedTts, at_speed, is_silent
from tutor.testing import scenarios_v05 as v05
from tutor.testing import scenarios_v06 as v06
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import EdgeTts, SilentTts

G01 = v05.load_cases()["g01"]
BAD_B4 = ("@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=155", "@1 eq #c3 := S_{10}=\\frac{10\\times(2+29)}{2}=154")
BAD_B1 = ("@1 jot derive := 已知 $a_1=2$，**公差** $d=3$", "@1 jot derive := 已知 $a_1=2$，**公差** $d=5$")


class MockTts:
    """Audio bytes, one word per character, durations divided by the speed (the engine's own speed parameter)."""

    def __init__(self, speed: float = 1.0, delay: float = 0.0) -> None:
        self.speed, self.delay = speed, delay
        self.name = f"mock@{speed:g}x"
        self.calls = 0

    async def synthesize(self, say: str) -> TtsResult:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        r = await SilentTts(words=True).synthesize(say)
        words = [w.model_copy(update={"t0": round(w.t0 / self.speed), "t1": round(w.t1 / self.speed)}) for w in r.words]
        return TtsResult(audio=b"ID3" + say.encode(), mime="audio/mpeg", dur=round(r.dur / self.speed), words=words)

    def at_speed(self, speed: float) -> "MockTts":
        return MockTts(speed, self.delay)


class SlowChat(FakeChat):
    """A FakeChat that thinks for ``delay`` seconds before every streamed answer."""

    def __init__(self, replies, delay: float) -> None:
        super().__init__(replies)
        self.delay = delay

    async def stream(self, req):
        await asyncio.sleep(self.delay)
        async for delta in super().stream(req):
            yield delta


def offline(folder: Path) -> MaterialSource:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    return MaterialSource("http://ingest.invalid", folder, client=httpx.AsyncClient(transport=httpx.MockTransport(down)))


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


def make_deps(tmp_path: Path, sc, toolchain, *, tts=None, delay: float = 0.0, speeds=(1.25, 1.5),
              engine: str = "legacy", chat=None, task: bool = False, step_cache=None) -> PrepDeps:
    chat = chat or (SlowChat(sc.chat, delay) if delay else FakeChat(sc.chat))
    roles = {"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}
    if task:  # a task model of its own (docs/PREP-HARNESS.md step A runs with the harness)
        roles["task"] = ("eval", "scripted-small")
    hub = FakeHub(roles, chat=chat)
    return PrepDeps(model=ProviderModel(hub), toolchain=toolchain, tts=tts or MockTts(), materials=offline(tmp_path),
                    lessons_dir=tmp_path, package_meta=True, stream=True, speeds=speeds, engine=engine,
                    step_cache=step_cache)


class Run:
    """One streamed prep: the stanza.ready events (as JSON when they were sent), notices and states."""

    def __init__(self, tmp_path: Path, sc, toolchain, lesson_id: str = "lx", **kw) -> None:
        self.events: list[tuple[float, str, str]] = []  # (seconds since the request, stanza, lesson JSON)
        self.notices: list = []
        self.states: list[LessonState] = []
        self.deps = make_deps(tmp_path, sc, toolchain, **kw)
        self.folder = tmp_path / lesson_id
        t0 = time.monotonic()

        def on_stanza(r: StanzaReady) -> None:
            self.events.append((time.monotonic() - t0, r.stanza, r.lesson.model_dump_json()))

        self.final = asyncio.run(prepare(lesson_id, self.deps, text=sc.problem, on_stanza=on_stanza,
                                         on_notice=self.notices.append, on_state=self.states.append))

    def pushed(self, k: int) -> Lesson:
        return Lesson.model_validate_json(self.events[k][2])

    @property
    def ids(self) -> list[str]:
        return [e[1] for e in self.events]


def scenario_with(script_change: tuple[str, str], name: str = "tail") -> v05.Scenario:
    answers = dict(v05.case_answers(G01))
    answers["script"] = (v05.variant(G01.script, script_change),)
    return v05.Scenario(name, G01.problem, answers)


# ---------------------------------------------------------------- reading stanza b0


def test_speakable_zh_reads_the_symbols_out():
    assert reading.speakable_zh("PA⊥平面ABCD，AB∥CD") == "PA垂直于平面ABCD，AB平行于CD"
    assert reading.speakable_zh("∠BAD=90°，△ABC") == "角BAD等于90度，三角形ABC"
    assert reading.speakable_zh("√2，x²+y^2≤3，2^n") == "根号2，x的平方加y的平方小于等于3，2的n次方"
    assert reading.speakable_zh("等差数列 {a_n} 中 a_{10}") == "等差数列 an 中 a10"
    assert "@" not in reading.speakable_zh("邮箱@1和#2") and "{" not in reading.speakable_zh("{=W.x}")


def test_reading_script_is_one_sentence_per_line_with_its_mark(toolchain):
    bundle = text_material(G01.problem)
    src = reading.reading_script(bundle)
    lesson = toolchain.compile(src, {"D1": bundle}, problem_text=G01.problem, strict=True).lesson
    (b0,) = lesson.stanzas
    assert b0.id == "b0" and b0.title == "读题"
    says = [u.say for u in b0.utts]
    assert says[0] == reading.OPENING and len(says) == 1 + len(G01.problem.splitlines())
    marks = [op for u in b0.utts[1:] for op in u.ops if op.k == "mat.mark"]
    assert [m.src for m in marks] == ["q1.L1", "q1.L2"]  # each line underlined whole: rule 4 cannot fail
    assert {q.id for q in lesson.qas} == {"_fallback", "_filler"} and lesson.warnings == []


def test_reading_skips_figures_and_cuts_long_lines():
    bundle = text_material("甲" * 150 + "，" + "乙" * 30)
    lines = reading.reading_lines(bundle.index)
    says = [ln for ln in lines if ln.startswith("> ")]
    assert all(len(s) <= reading.MAX_SAY + 2 for s in says) and len(says) >= 3
    assert sum(ln.startswith("@0 mark") for ln in lines) == 1  # one mark for the line, on its first sentence
    empty = text_material("（）")
    assert reading.reading_script(empty) is None


def test_reading_skips_loose_text_beside_the_question():
    # a photo that caught the last options of the question above: the OCR puts them in a "text" block
    bundle = text_material("C.AB•CB=9\n11.如图，正四棱锥的底面边长为2")
    q = bundle.index.blocks[0]
    stray = q.model_copy(update={"id": "t1", "kind": "text", "lines": [
        q.lines[0].model_copy(update={"id": "t1.L1"})]})
    question = q.model_copy(update={"lines": q.lines[1:]})
    index = bundle.index.model_copy(update={"blocks": [stray, question]})
    lines = reading.reading_lines(index)
    assert not any("t1" in ln for ln in lines) and not any("AB•CB" in ln for ln in lines)
    assert any(ln.startswith("@0 view D1 focus=q1") for ln in lines)
    only_text = index.model_copy(update={"blocks": [stray]})  # no question found: read what there is
    assert any("t1.L1" in ln for ln in reading.reading_lines(only_text))


# ---------------------------------------------------------------- cutting the stream


def test_the_splitter_gives_each_stanza_with_its_polls():
    src = v06.scenario("series_poll").answers["script"][0]
    whole = stream.Splitter()
    units = whole.feed(src) + whole.end()
    chunked = stream.Splitter()
    got = [u for i in range(0, len(src), 7) for u in chunked.feed(src[i:i + 7])] + chunked.end()
    assert got == units and [stream.stanza_id(u) for u in units] == ["b1", "b2", "b3", "b4", "b5", "b6"]
    assert [p for p, _, _ in stream.polls_of(units[1])] == ["k1"] and not stream.polls_of(units[0])
    assert whole.qa_text.startswith("qa q1") and "fig W calc" in "\n".join(whole.pre)
    assert "poll" not in stream.without_polls(units[1], {"k1"}) and units[1].startswith(stream.without_polls(units[1], {"k1"}))
    assert stream.unit_in(src, "b2") == units[1] and stream.unit_in(src, "b9") is None
    assert stream.qa_in(src) == whole.qa_text


def test_poll_diagnostics_never_reach_a_progress_event():
    d = "第30行 [规则P2] poll k1 的问题句（>）说出了期望答案「29」：问题和提示里不能有答案"
    assert stream.public(d, G01.problem) == stream.POLL_DETAIL
    assert stream.poll_rules([d, "第3行 [规则P3] poll k1 …"]) == ["P2", "P3"]


# ---------------------------------------------------------------- acceptance 7


def test_b0_is_ready_within_seconds_and_before_the_model_is_done(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain, delay=0.4)  # the model thinks 0.4 s before each of its four answers
    t_b0, first, _ = run.events[0]
    assert first == "b0" and t_b0 <= 10.0
    assert t_b0 < run.events[1][0] and run.events[1][0] >= 4 * 0.4  # b0 played while fig, scheme, dual, script ran
    b0 = run.pushed(0)
    assert [s.id for s in b0.stanzas] == ["b0"] and all(u.audio for u in b0.stanzas[0].utts)
    assert {q.id for q in b0.qas} == {"_fallback", "_filler"}  # the temporary branches a playable lesson needs
    assert all((run.folder / u.audio).is_file() for u in b0.stanzas[0].utts)  # the audio is there while preparing


def test_stanzas_stream_one_by_one_and_a_poll_comes_with_its_stanza(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    for k, (_, sid, _) in enumerate(run.events):
        lesson = run.pushed(k)
        assert [s.id for s in lesson.stanzas] == run.ids[:k + 1] and lesson.id == "lx"
        assert [p.id for p in lesson.polls] == ([] if k < 2 else ["k1"])  # k1 arrives in the same event as b2
        assert all(p.key is None and not p.right and not p.reveal for p in lesson.polls)
        if k:  # what was pushed never changes
            assert lesson.model_dump(mode="json")["stanzas"][:k] == run.pushed(k - 1).model_dump(mode="json")["stanzas"]
    final = run.final.lesson
    last = run.pushed(len(run.events) - 1)
    assert final.model_dump(mode="json")["stanzas"] == last.model_dump(mode="json")["stanzas"]
    assert v06.verify_polls(sc, run.final) == []
    assert final.polls[0].key is not None and final.polls[0].right  # the server copy keeps the answer
    assert dict(sc.calls) == {"fig": 1, "scheme": 1, "dual": 1, "script": 1}
    assert [q.id for q in final.qas] == ["q1", "_fallback", "_filler"]  # the model's qa branches, written last
    # the page never had the answer in any spelling
    from boardscript.poll import answer_leaks

    for k in range(len(run.events)):
        assert answer_leaks(run.events[k][2], final) == []


def test_a_choice_poll_and_its_card_come_with_their_stanza(tmp_path, toolchain):
    sc = v06.scenario("choice_poll")
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and v06.verify_polls(sc, run.final) == []
    at = run.ids.index("b2")
    poll = run.pushed(at).polls[0]
    assert poll.kind == "choice" and poll.ask[0].ops[0].k == "poll" and len(poll.opts) == 3
    assert not run.pushed(at - 1).polls


def test_a_poll_that_leaks_is_repaired_with_its_stanza_before_it_is_pushed(tmp_path, toolchain):
    sc = v06.scenario("poll_leak_then_fix")
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and v06.verify_polls(sc, run.final) == []
    assert sc.calls["script"] == 2 and sc.repairs["script"] == 1
    b2 = run.pushed(run.ids.index("b2"))
    assert [p.id for p in b2.polls] == ["k1"] and "二十九" not in run.events[run.ids.index("b2")][2]
    repairs = [s.progress for s in run.states if s.progress and s.progress.step == "repair"]
    assert repairs and all(p.detail == stream.POLL_DETAIL for p in repairs)  # the P2 diagnostic quotes the answer


def test_a_scheme_poll_is_not_given_up_while_repairs_are_left(tmp_path, toolchain):
    sc = v06.scenario("poll_late_then_fix")  # the first answer puts the poll after b3; the scheme wants it after b2
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and v06.verify_polls(sc, run.final) == []
    assert [p.id for p in run.pushed(run.ids.index("b2")).polls] == ["k1"]


def test_a_poll_that_cannot_compile_is_dropped_and_the_stanza_goes_on(tmp_path, toolchain):
    sc = v06.scenario("poll_dual_differ")
    run = Run(tmp_path, sc, toolchain)
    final = run.final.lesson
    assert run.final.status == "ready" and v06.verify_polls(sc, run.final) == []
    assert run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"] and not final.polls
    (drop,) = [w for w in final.warnings if w.startswith("poll_dropped")]
    assert "k1" in drop and "P1" in drop and "155" not in drop and "一百五十五" not in drop


def test_a_stanza_that_cannot_be_repaired_stops_the_lesson_with_a_closing(tmp_path, toolchain):
    sc = scenario_with(BAD_B4)  # b4 says S_10 = 154 in every answer
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready"
    assert run.ids == ["b0", "b1", "b2", "b3", stream.CLOSING_ID]
    closing = run.pushed(4).stanzas[-1]
    # §11 item 28: b4 was where S_10 is worked out, so the closing states the kernel's answer instead of leaving it out
    assert [u.say for u in closing.utts] == [stream.CLOSING_ANSWER.format(answer="一百五十五")] and closing.utts[0].audio
    for k in range(1, len(run.events)):  # the stanzas already pushed did not change
        assert run.pushed(k).model_dump(mode="json")["stanzas"][:k] == run.pushed(k - 1).model_dump(mode="json")["stanzas"]
    final = run.final.lesson
    assert final.model_dump(mode="json")["stanzas"] == run.pushed(4).model_dump(mode="json")["stanzas"]
    assert any(w.startswith("prep_tail") and "b4" in w and "b3" in w for w in final.warnings)
    assert [(n.code, len(n.text) <= 80) for n in run.notices] == [("prep_tail", True)]
    assert sc.calls["script"] == 1 + stream.UNIT_FIXES
    assert not any("154" in json.dumps(e[2]) for e in run.events)  # the bad line never reached a page
    meta = json.loads((run.folder / "meta.json").read_text())
    assert meta["stream"]["stopped"] == "b4" and meta["stream"]["stanzas"][-1] == stream.CLOSING_ID
    assert meta["stream"]["closing_answer"].endswith("s10")
    assert any(w.startswith("prep_tail: 收尾句说出了") for w in final.warnings)


def test_nothing_after_b0_passes_is_a_script_error(tmp_path, toolchain):
    sc = scenario_with(BAD_B1)  # b1 says d = 5
    run = Run(tmp_path, sc, toolchain, delay=0.2)
    assert (run.final.status, run.final.reason) == ("failed", "script_error")
    assert run.ids == ["b0"]  # b0 was already playing; the page keeps what it played
    assert not (run.folder / "lesson.json").is_file() and (run.folder / "state.json").is_file()


def test_the_general_tier_without_a_model_layer_is_pushed_in_one_piece(tmp_path, toolchain):
    sc = v05.scenario("unsupported")
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and run.final.tier == "general"
    assert run.ids[0] == "b0" and run.ids[1:] == [s.id for s in run.final.lesson.stanzas[1:]]
    assert sc.calls["fig"] == 1 and sc.repairs["fig"] == 0  # !unsupported still costs no repair round


# ---------------------------------------------------------------- package, audio names, speeds


def test_poll_answer_audio_is_salted_and_the_rest_is_tagged(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain)
    lesson = run.final.lesson
    poll = lesson.polls[0]
    for utt in poll.right + poll.reveal:
        name = Path(utt.audio).stem
        assert re.fullmatch(r"[0-9a-f]{24}", name) and "k1" not in utt.audio
    tag = Path(lesson.stanzas[0].utts[0].audio).stem.split("-")[0]
    assert all(Path(u.audio).name.startswith(f"{tag}-") for u in poll.ask + poll.hint)
    files = {f"audio/{f.name}" for f in (run.folder / "audio").iterdir()}
    assert {u.audio for u in all_utts(lesson)} <= files  # every sentence has its file, and nothing else is left
    names = AudioNames("lx", salt="s")
    assert names.name("poll.k1.right.u1", "audio/mpeg") != AudioNames("lx", salt="t").name("poll.k1.right.u1", "audio/mpeg")
    assert names.name("b1.u1", "audio/mpeg") == "audio/b1.u1.mp3"  # the v0.5 names of hand-written lessons


def test_every_speed_is_voiced_and_baked_with_the_same_ids(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain)
    one = run.final.lesson
    for speed in (1.25, 1.5):
        pkg = Lesson.model_validate_json((run.folder / speed_file(speed)).read_text())
        assert pkg.speed == speed
        assert [u.id for u in all_utts(pkg)] == [u.id for u in all_utts(one)]
        assert [[o.id for o in u.ops] for u in all_utts(pkg)] == [[o.id for o in u.ops] for u in all_utts(one)]
        for a, b in zip(all_utts(one), all_utts(pkg)):
            assert b.audio and (run.folder / b.audio).is_file() and b.audio != a.audio
            assert b.dur < a.dur  # voiced faster by the engine, not stretched by the page
    assert one.speed is None


def test_a_speed_the_engine_cannot_give_is_left_out(tmp_path, toolchain):
    class NoSpeed(MockTts):
        at_speed = None  # type: ignore[assignment]

    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain, tts=NoSpeed())
    assert run.final.status == "ready" and not list(run.folder.glob("lesson@*.json"))


def test_a_silent_lesson_gets_silent_speed_packages(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain, tts=SilentTts())
    pkg = Lesson.model_validate_json((run.folder / speed_file(1.5)).read_text())
    assert not any(u.audio for u in all_utts(pkg)) and not any(u.audio for u in all_utts(run.final.lesson))
    assert sum(u.dur for u in all_utts(pkg)) < sum(u.dur for u in all_utts(run.final.lesson))


def test_at_speed_uses_the_engines_own_parameter(tmp_path):
    edge = at_speed(EdgeTts("zh-CN-XiaoxiaoNeural"), 1.25)
    assert edge.rate == "+25%" and edge.name.endswith("@1.25x")
    cached = at_speed(CachedTts(EdgeTts("v"), tmp_path), 1.5)
    assert isinstance(cached, CachedTts) and cached.inner.rate == "+50%" and cached.name != "edge-tts:v"
    assert at_speed(SilentTts(), 1.0) is not None and is_silent(SilentTts())
    assert at_speed(object(), 1.25) is None  # type: ignore[arg-type]

    from tutor.providers.base import ResolvedConnection
    from tutor.tts.openai_compat import OpenAICompatTts

    conn = ResolvedConnection(id="c1", name="c1", kind="openai", base_url="http://127.0.0.1:9/v1")
    tts = OpenAICompatTts(conn, "tts-1", "alloy", speed=1.2)
    fast = at_speed(tts, 1.5)
    assert fast.speed == 1.8 and fast.name == "c1:tts-1:alloy@1.8x" and tts.speed == 1.2
    assert at_speed(OpenAICompatTts(conn, "tts-1", "alloy", speed=1.5), 1.5) is None  # 2.25 is out of range


# ---------------------------------------------------------------- privacy


def test_nothing_of_the_problem_or_the_answer_is_logged(tmp_path, toolchain, caplog):
    caplog.set_level(logging.DEBUG)
    Run(tmp_path, scenario_with(BAD_B4), toolchain)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "等差数列" not in text and "S_{10}" not in text and "154" not in text


# ---------------------------------------------------------------- REST and SSE


def _sse(text: str) -> list[tuple[str, str]]:
    out = []
    for block in re.split(r"\r?\n\r?\n", text):
        kind, data = "message", []
        for ln in block.splitlines():
            if ln.startswith("event:"):
                kind = ln[6:].strip()
            elif ln.startswith("data:"):
                data.append(ln[5:].strip())
        if data:
            out.append((kind, "\n".join(data)))
    return out


def test_sse_carries_stanza_ready_and_every_exit_is_trimmed(tmp_path, toolchain):
    from fastapi.testclient import TestClient

    from tutor.app import create_app
    from tutor.prep.config import load_settings

    sc = v06.scenario("series_poll")
    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    deps = make_deps(settings.lessons_dir, sc, toolchain, delay=0.3, speeds=())  # the routes add their speeds
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": sc.problem}).json()["lesson_id"]
        events = _sse(client.get(f"/api/lessons/{lesson_id}/events").text)
        kinds = [k for k, _ in events]
        assert "stanza.ready" in kinds and kinds[-1] == "message"
        readies = [StanzaReady.model_validate_json(d) for k, d in events if k == "stanza.ready"]
        assert readies[-1].stanza == "b6" and [p.id for p in readies[-1].lesson.polls] == ["k1"]
        final = LessonState.model_validate_json(events[-1][1])
        assert final.status == "ready" and final.lesson.polls and final.lesson.polls[0].key is None
        body = client.get(f"/api/lessons/{lesson_id}").text
        assert '"key"' not in body and '"reveal"' not in body and '"right"' not in body
        # integration: the speed packages are voiced after `ready` and then named in the state (the page fetches
        # only these)
        for _ in range(100):
            speeds = LessonState.model_validate_json(client.get(f"/api/lessons/{lesson_id}").text).speeds
            if speeds:
                break
            time.sleep(0.05)
        assert speeds == [1.25, 1.5]
        for x in ("1.25", "1.5"):
            r = client.get(f"/api/lessons/{lesson_id}/speed/{x}")
            assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
            pkg = Lesson.model_validate_json(r.text)
            assert pkg.speed == float(x) and pkg.polls[0].key is None and not pkg.polls[0].reveal
        assert client.get(f"/api/lessons/{lesson_id}/speed/2").status_code == 404
        assert client.get(f"/api/lessons/{lesson_id}/speed/abc").status_code == 404
        assert Lesson.model_validate_json(client.get(f"/api/lessons/{lesson_id}/speed/1").text).speed is None
        server = Lesson.model_validate_json((settings.lessons_dir / lesson_id / "lesson.json").read_text())
        assert server.polls[0].key is not None  # the session's copy keeps the answer
        from boardscript.poll import answer_leaks

        for _, data in events:
            assert answer_leaks(data, server) == []


def test_fix6_a_poll_of_a_lesson_still_being_prepared_is_judged(tmp_path, toolchain):
    """FIX6 #2 (acceptance 7: 播放快于备课时 poll 也不会被跳过): the page greets the session as soon as the first
    stanzas play; the session reads what has been pushed so far (keys included), so the poll after b5 is judged
    while the lesson is still being prepared, and k1's figure labels come back to that session's page copy."""
    from fastapi.testclient import TestClient

    from tutor.app import create_app
    from tutor.prep.config import load_settings

    sc = v06.scenario("series_poll")
    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    # voicing is slow (the qa branches are voiced after the last stanza and its poll were pushed): playback is ahead
    deps = make_deps(settings.lessons_dir, sc, toolchain, tts=MockTts(delay=0.12), speeds=())
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": sc.problem}).json()["lesson_id"]
        store = client.app.state.store
        server = None
        for _ in range(1500):  # the poll arrives with its stanza
            server = store.lesson(lesson_id)
            if server is not None and server.polls:
                break
            time.sleep(0.02)
        assert server is not None and server.polls and server.polls[0].key is not None
        assert store.get(lesson_id).status != "ready"  # still being prepared
        poll = server.polls[0]
        last = next(st for st in server.stanzas if st.id == poll.after).utts[-1]
        with client.websocket_connect("/ws/session") as ws:
            ws.send_json({"t": "greet", "lesson_id": lesson_id,
                          "caps": {"aec": True, "route": "local", "asr": "speech", "vad": "silero"}})
            ready = ws.receive_json()
            assert ready["t"] == "ready"
            ws.send_json({"t": "pos", "stanza": poll.after, "utt": last.id, "ms": last.dur, "state": "playing"})
            ws.send_json({"t": "pos", "stanza": poll.after, "utt": poll.ask[0].id, "ms": 100, "state": "polling"})
            ws.send_json({"t": "reply", "poll": poll.id, "text": poll.key.expect.spoken, "via": "typed"})
            got = ws.receive_json()
            assert (got["t"], got["outcome"], got["play"]) == ("poll.result", "right", "right")
            assert store.get(lesson_id).status != "ready"  # judged before the lesson was ready
        for _ in range(1200):
            if store.get(lesson_id).status == "ready":
                break
            time.sleep(0.05)
        assert store.get(lesson_id).status == "ready"


def test_a_problem_with_a_figure_must_get_one_drawn():
    from tutor.prep.generate import figure_missing

    calc_only = "lesson t 题\nuse D1\nfig W calc\n  ask x = 1\n"
    drawn = calc_only + "fig F solid3d\n  solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1\n"
    with_fig = text_material("11.如图，两个共底面的正四棱锥组成一个八面体，AB=2")
    assert "[规则F]" in (figure_missing(calc_only, with_fig, "11.如图，两个共底面的正四棱锥组成一个八面体，AB=2") or "")
    assert figure_missing(drawn, with_fig, "11.如图，……") is None
    plain = text_material("已知等差数列的首项为2，公差为3，求第十项")
    assert figure_missing(calc_only, plain, "已知等差数列的首项为2，公差为3，求第十项") is None
