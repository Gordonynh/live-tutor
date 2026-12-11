"""bake: op times from TTS word boundaries (§4.3), and the interpolated fallback (WP0 handoff §7)."""

import pytest

from boardscript import bake, bake_utt, compile
from boardscript.bake import BOUNDS, TAIL_MS, align, char_ms, glyphs, ink_units, interp
from contracts import Run, TtsResult, TtsWord

SAY = "第二问求二面角 B-PC-D。棱是 PC，过 B 作 PC 的垂线，垂足记为 E，再连接 DE。"
# what a TTS engine reports: words only, no punctuation, no spaces
PIECES = ["第二", "问", "求", "二面角", "B", "PC", "D", "棱", "是", "PC", "过", "B", "作", "PC", "的", "垂线",
          "垂足", "记为", "E", "再", "连接", "DE"]


def words(pieces, step=300, gap=50, start=100):
    return [TtsWord(text=p, t0=start + i * step, t1=start + (i + 1) * step - gap) for i, p in enumerate(pieces)]


@pytest.fixture
def utt(source, kernel, anchors):
    return compile(source(), kernel(), anchors()).stanzas[2].utts[0]


def test_interp_reference_numbers():
    assert [char_ms(c) for c in "题 ，。-A2⊥"] == [210, 0, 260, 420, 60, 240, 240, 120]
    cores, dur = interp("先看 PA，好。")
    assert dur == 210 * 3 + 240 * 2 + 260 + 420
    assert cores[2] == (3, 4, 420, 660)  # "P" starts after two CJK characters; the space takes no time


def test_interp_bake_matches_golden_numbers(source, kernel, anchors, golden):
    lesson = compile(source(), kernel(), anchors())
    baked = bake(lesson).stanzas[2].utts[0]
    want = golden("p01.lesson.json")["stanzas"][2]["utts"][0]
    assert baked.model_dump(mode="json") == want
    assert (baked.timing, baked.audio, baked.dur) == ("interp", None, 9030)
    # v0.6 (§5.2): one pen: the mark on the same cue waits for the show plus 80 ms of flight; the show's strokes
    # are measured on the figure (400 ms floor)
    assert [(op.at, op.t, op.dur) for op in baked.ops] == [(15, 2970, 1000), (21, 4130, 400), (21, 4610, 400), (41, 7500, 400)]
    # without the lesson's figures the strokes are estimated
    alone = bake_utt(lesson.stanzas[2].utts[0])
    assert [(op.t, op.dur) for op in alone.ops][1:3] == [(4130, 800), (5010, 400)]


def test_times_cover_say_contiguously_and_monotonically(pid, source, kernel, anchors):
    lesson = bake(compile(source(pid), kernel(pid), anchors(pid)))
    for sec in [*lesson.stanzas, *lesson.qas]:
        for u in sec.utts:
            assert u.times[0][0] == 0 and u.times[-1][1] == len(u.say) and u.times[-1][3] == u.dur
            for a, b in zip(u.times, u.times[1:]):
                assert a[1] == b[0] and a[3] == b[2] and a[2] < a[3]
            for op in u.ops:
                assert 0 <= op.t <= u.dur and op.dur > 0


def test_words_are_located_in_say(utt):
    ws = words(PIECES)
    cores = align(SAY, ws)
    assert [SAY[k0:k1] for k0, k1, _, _ in cores] == PIECES
    assert [(t0, t1) for _, _, t0, t1 in cores] == [(w.t0, w.t1) for w in ws]


def test_tts_bake_starts_ops_at_the_word_covering_the_cue(utt):
    ws = words(PIECES)
    baked = bake_utt(utt, ws, dur=7000, audio="audio/b3.u1.mp3")
    assert (baked.timing, baked.audio, baked.dur) == ("tts", "audio/b3.u1.mp3", 7000)
    t = {p: w.t0 for p, w in zip(["棱", "过", "再"], [ws[7], ws[10], ws[19]])}
    # v0.6 (§5.2): the second pen op on the cue starts when the pen is free again (show 800 ms + 80 ms flight)
    assert [(op.at, op.t) for op in baked.ops] == [(15, t["棱"]), (21, t["过"]), (21, t["过"] + 800 + 80), (41, t["再"])]
    # the pulse (no pen) keeps the v0.4 rule: gap to the next later cue, clamped (900); pen ops cost by REVEAL_COST
    assert [op.dur for op in baked.ops] == [900, 800, 400, 400]
    # times: one span per word, contiguous in characters (punctuation rides on the previous word)
    assert len(baked.times) == len(PIECES)
    assert baked.times[0][:2] == (0, 2) and baked.times[-1][1] == len(SAY)
    assert all(a[1] == b[0] and a[2] <= b[2] for a, b in zip(baked.times, baked.times[1:]))
    assert SAY[baked.times[3][0]:baked.times[3][1]] == "二面角 "  # trailing space joins the word


def test_cue_at_offset_zero_fires_with_the_first_word(source, kernel, anchors):
    u = compile(source(), kernel(), anchors()).stanzas[1].utts[0]  # "> @1先把四棱锥画出来。…"
    ws = [TtsWord(text="先把四棱锥画出来", t0=120, t1=1500), TtsWord(text="第一问要证BD垂直于平面PAC", t0=1900, t1=4000)]
    baked = bake_utt(u, ws)
    assert (baked.ops[0].at, baked.ops[0].t, baked.times[0][2]) == (0, 120, 120)  # not at 0: the audio starts with silence
    assert bake_utt(u).ops[0].t == 0  # the silent timeline has no lead-in


def test_op_durations_are_clamped(utt):
    # v0.6: only ops without the pen are clamped to BOUNDS; a pen op takes its reveal cost, however long the gap …
    slow = bake_utt(utt, words(PIECES, step=3000, gap=100))
    assert [op.dur for op in slow.ops] == [BOUNDS["fig.pulse"][1], 800, 400, 400]
    # … and is squeezed towards its floor (400 ms for a shape), never under it, when the sentence is short
    fast = bake_utt(utt, words(PIECES, step=20, gap=2, start=0))
    assert [op.dur for op in fast.ops] == [BOUNDS["fig.pulse"][0], 400, 400, 400]


@pytest.mark.parametrize("kind, src, n", [
    ("text", " 是二面角 ", 4),  # spaces are not written
    ("math", r"B\text{-}PC\text{-}D", 6),  # \text{-} is one stroke, not nine characters
    ("math", r"\dfrac{2 \sqrt{6}}{3}", 4),  # 2, the radical, 6, 3
    ("math", r"\angle A_1MA", 5),
    ("math", r"120^\circ", 4),
    ("math", r"AC\cap PA=A", 7),
    ("math", r"\Rightarrow", 1),
    ("math", r"{}", 1),  # never zero
])
def test_glyphs_counts_what_is_written_not_the_tex_source(kind, src, n):
    assert glyphs([Run(t=kind, s=src)]) == n


def test_text_op_duration_is_per_written_glyph(source, kernel, anchors):
    u = bake(compile(source(), kernel(), anchors())).stanzas[2].utts[1]  # mark + jot at the same cue
    jot = u.ops[1]
    n = glyphs(jot.runs)
    assert jot.k == "text" and n == 18 and sum(len(r.s) for r in jot.runs) == 41
    # v0.6 (§5.2): 8 text units at 120 ms + 10 formula glyphs at 90 ms; the line is done before the sentence
    assert ink_units(jot.runs) == (8, 10) and u.dur - jot.t > 1860 and jot.dur == 8 * 120 + 10 * 90
    quick = bake_utt(u.model_copy(update={"ops": [jot]}), words(["由", "对称性", "DE", "垂直于", "PC", "所以", "角", "BED",
                                                                 "就是", "这个", "二面角", "的", "平面角"], step=130, gap=10))
    # a sentence that is over cuts the line at its tail (350 ms), even under the 1380 ms floor
    assert quick.dur - quick.ops[0].t == 900 and quick.ops[0].dur == 900 + TAIL_MS


def test_board_lines_end_with_their_sentence(source, kernel, anchors):
    """Review defect 12: the derive line of b2.u4 ran 680 ms past its 7 s sentence."""
    u = compile(source(), kernel(), anchors()).stanzas[1].utts[3]
    assert u.say.startswith("BD 垂直于平面 PAC 内两条相交的直线，所以") and [op.k for op in u.ops] == ["text", "fig.pulse"]
    ws = [TtsWord(text="BD垂直于平面PAC内两条相交的直线", t0=100, t1=3900), TtsWord(text="所以", t0=4088, t1=4400),
          TtsWord(text="BD垂直于平面PAC", t0=4400, t1=6900)]
    baked = bake_utt(u, ws, dur=7008)
    jot = baked.ops[0]
    assert jot.t == 4088 and 60 * glyphs(jot.runs) <= jot.dur and jot.t + jot.dur <= 7008 + TAIL_MS
    # … except when the sentence is over: a line that starts on the last word is cut at the tail
    late = bake_utt(u, [TtsWord(text="BD垂直于平面PAC内两条相交的直线", t0=100, t1=3900), TtsWord(text="所以BD垂直于平面PAC", t0=6500, t1=6900)], dur=7008)
    assert (late.ops[0].t, late.ops[0].dur) == (6500, 7008 + TAIL_MS - 6500)
    for pid in ("p01", "p02"):
        for sec in (lesson := bake(compile(source(pid), kernel(pid), anchors(pid)))).stanzas + lesson.qas:
            for utt in sec.utts:
                assert all(op.t + op.dur <= utt.dur + TAIL_MS for op in utt.ops if op.k in ("text", "math")), utt.id


def test_alignment_tolerates_merged_split_and_unknown_words(utt):
    pieces = ["第二问", "求", "二面角", "b－pc－d", "嗯", "棱是", "P", "C", "过B作PC", "的垂线", "垂足记为E", "再连接", "D", "E"]
    ws = words(pieces)
    cores = align(SAY, ws)
    spans = [SAY[k0:k1] for k0, k1, _, _ in cores]
    assert "嗯" not in spans and spans[3] == "B-PC-D" and spans[-3:] == ["再连接", "D", "E"]
    baked = bake_utt(utt, ws)
    assert baked.timing == "tts" and baked.dur == ws[-1].t1
    pen_free = ws[8].t0 + baked.ops[1].dur + 80  # v0.6: the mark on the shared cue waits for the pen
    assert [op.t for op in baked.ops] == [ws[5].t0, ws[8].t0, pen_free, max(ws[11].t0, pen_free + baked.ops[2].dur + 80)]


def test_words_that_do_not_fit_fall_back_to_interp(utt):
    baked = bake_utt(utt, words(["完全", "不相干", "的", "一句话"]), dur=6000)
    assert baked.timing == "interp" and baked.dur == 6000  # stretched to the audio length
    natural = bake_utt(utt)
    scaled = [round(op.t * 6000 / natural.dur) for op in natural.ops]
    t = [op.t for op in baked.ops]
    # cues are stretched to the audio; v0.6: the mark sharing the show's cue still waits for the pen (+80 ms flight)
    assert (t[0], t[1], t[3]) == (scaled[0], scaled[1], scaled[3]) and t[2] == t[1] + baked.ops[1].dur + 80
    assert bake_utt(utt, []).model_dump() == natural.model_dump()


def test_bake_lesson_mixes_tts_and_silent_utts(source, kernel, anchors):
    lesson = compile(source(), kernel(), anchors())
    ws = words(PIECES)
    tts = {"b3.u1": TtsResult(audio=b"mp3", dur=6800, words=ws),
           "qa._filler.u1": [TtsWord(text="嗯", t0=0, t1=300), TtsWord(text="我看一下", t0=400, t1=1100)],
           "b2.u1": TtsResult(audio=b"mp3", dur=5000, words=[])}  # audio without word boundaries
    baked = bake(lesson, tts, audio={"qa._filler.u1": "audio/filler1.mp3"})
    by_id = {u.id: u for sec in [*baked.stanzas, *baked.qas] for u in sec.utts}
    assert (by_id["b3.u1"].timing, by_id["b3.u1"].audio, by_id["b3.u1"].dur) == ("tts", "audio/b3.u1.mp3", 6800)
    assert (by_id["qa._filler.u1"].timing, by_id["qa._filler.u1"].audio, by_id["qa._filler.u1"].dur) == ("tts", "audio/filler1.mp3", 1100)
    assert (by_id["b2.u1"].timing, by_id["b2.u1"].audio, by_id["b2.u1"].dur) == ("interp", "audio/b2.u1.mp3", 5000)
    assert (by_id["b1.u1"].timing, by_id["b1.u1"].audio) == ("interp", None)
    assert lesson.stanzas[2].utts[0].dur == 0  # the input lesson is not modified
    assert bake(baked, tts, audio={"qa._filler.u1": "audio/filler1.mp3"}) == baked  # idempotent
