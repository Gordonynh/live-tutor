"""v0.6 bake (docs/V05-ARCH.md §5.2, §5.5; WP6-I): the reveal cost table, one pen, the speed packages.

``REVEAL_COST`` gives every writing op an ideal and a floor (TEACH §7.2, OPS §17); ``pen_queue`` lets one block be
written at a time (overlaps pushed apart, large pushes compressed, deterministic); ``bake`` carries the pen from one
sentence to the next and bakes the poll sentences; ``bake_speeds`` bakes one package per playback speed."""

from __future__ import annotations

import json
import random

import pytest

from boardscript import bake, bake_utt, compile
from boardscript.bake import (
    GLYPH_MS, ITEM_CAP_MS, LINE_KINDS, MARK_MS, PEN_FLY_MS, PEN_KINDS, REVEAL_COST, SHAPE_MS, SPEEDS, TAIL_MS,
    UNIT_MS, UTT_GAP, bake_speeds, ink_units, pen_end, pen_queue, plan_utt, reveal_cost,
)
from contracts import Lesson, Poll, Run, TtsWord, Utt
from pydantic import TypeAdapter

from contracts.lesson import Op

OP = TypeAdapter(Op)
LONG_SAY = "这一句话足够长，长到每个动作都能用满它的时间上限，后面还有很多很多很多很多很多很多很多很多很多很多字。"


def op(k: str, i: int = 1, t: int = 0, dur: int = 0, at: int = 0, uid: str = "b1.u1", **body) -> object:
    defaults = {
        "text": {"role": "derive", "runs": [{"t": "text", "s": "所以"}]},
        "math": {"tex": "a+b=c"},
        "fig.show": {"fig": "F", "ents": ["P"]},
        "fig.pulse": {"fig": "F", "ents": ["P"]},
        "fig.mark": {"fig": "F", "rel": "right", "pts": ["A", "B", "C"]},
        "line.mark": {"tag": "k1", "c0": 0, "c1": 1, "style": "stress"},
        "tab": {"rows": [[[{"t": "text", "s": "n"}], [{"t": "math", "s": "a_n"}]]], "style": "table"},
        "poll": {"poll": "k2", "stem": [{"t": "text", "s": "解集是？"}],
                 "opts": [{"letter": "A", "tex": "(1,3)", "spoken": "一到三"}, {"letter": "B", "tex": "(-1,4)", "spoken": "负一到四"}]},
        "swap": {"tag": "k1", "tex": "a_n=3n-1"},
        "wipe": {"tag": "k1"},
        "page": {},
        "pic": {"material": "D1", "page": 0, "quad": [0, 0, 1, 0, 1, 1, 0, 1], "src": "q1.fig1"},
    }[k]
    return OP.validate_python({"id": f"{uid}.{i}", "at": at, "t": t, "dur": dur, "k": k, **{**defaults, **body}})


def utt(ops, say: str = LONG_SAY, uid: str = "b1.u1") -> Utt:
    return Utt(id=uid, say=say, audio=None, dur=0, timing="interp", times=[], ops=list(ops))


def lesson(stanzas=None, qas=None, polls=None) -> Lesson:
    return Lesson.model_validate({
        "v": 1, "id": "t", "title": "t", "column_w": 560, "warnings": [], "materials": {}, "figs": {},
        "stanzas": stanzas or [], "qas": qas or [{"id": "_fallback", "triggers": [], "utts": []}],
        "polls": polls or [],
    })


def pen_overlaps(utts) -> list[tuple[str, str]]:
    """Pairs of writing ops that are on the board at the same time, on the player's clock (UTT_GAP between)."""
    base, spans = 0, []
    for u in utts:
        spans += [(base + o.t, base + o.t + o.dur, o.id) for o in u.ops if o.k in PEN_KINDS]
        base += u.dur + UTT_GAP
    spans.sort()
    return [(a[2], b[2]) for i, a in enumerate(spans) for b in spans[i + 1:] if b[0] < a[1]]


# ---------------------------------------------------------------- REVEAL_COST


def test_cost_table_constants_follow_the_plan():
    assert UNIT_MS == (120, 60) and GLYPH_MS == 90 and SHAPE_MS == 400 and MARK_MS == 240 and ITEM_CAP_MS == 8000
    assert PEN_KINDS == {"text", "math", "tab", "poll", "fig.show", "fig.mark", "line.mark", "swap", "fig.grid"}
    assert {k: c.share for k, c in REVEAL_COST.items() if c.share != 1} == {"tab": 0.7, "fig.grid": 0.7, "poll": 0.5}
    assert LINE_KINDS == {"text", "math", "swap"} and PEN_FLY_MS == 80 and SPEEDS == (1.0, 1.25, 1.5)


@pytest.mark.parametrize("runs, want", [
    ([Run(t="text", s="由对称性")], (4, 0)),
    ([Run(t="text", s="PA = 2，所以 3.14 不对，don't")], (11, 0)),  # PA = 2 ， 所 以 3.14 不 对 ， don't
    ([Run(t="text", s="角 "), Run(t="math", s=r"\angle BED")], (1, 4)),
    ([Run(t="math", s=r"\dfrac{2 \sqrt{6}}{3}")], (0, 4)),
    ([Run(t="text", s="  ")], (0, 0)),
])
def test_ink_units_count_words_and_characters_and_formula_glyphs(runs, want):
    assert ink_units(runs) == want


def test_text_costs_120_per_unit_ideal_and_60_floor_math_90_per_glyph():
    assert reveal_cost(op("text", runs=[{"t": "text", "s": "由对称性"}])) == (480, 240)
    assert reveal_cost(op("text", runs=[{"t": "text", "s": "角 "}, {"t": "math", "s": r"\angle BED"}])) == (120 + 360, 60 + 360)
    assert reveal_cost(op("math", tex=r"a_{10}=3\times10-1=29")) == (13 * 90, 13 * 90)  # ideal = floor
    assert reveal_cost(op("swap", tex="a_n=3n-1")) == (7 * 90, 7 * 90)
    assert reveal_cost(op("swap", tex=None, runs=[{"t": "text", "s": "改成"}])) == (240, 120)


def test_ideal_is_capped_at_8000_but_the_floor_wins():
    long = op("text", runs=[{"t": "text", "s": "字" * 100}])
    assert reveal_cost(long) == (8000, 6000)
    longer = op("text", runs=[{"t": "text", "s": "字" * 200}])
    assert reveal_cost(longer) == (12000, 12000)  # floor 200 × 60 > cap
    assert reveal_cost(op("math", tex="x" * 120)) == (10800, 10800)  # a formula's ideal is its floor: never capped


def test_panels_by_text_share_highlight_fixed_shapes_at_least_400():
    tab = op("tab")  # "n" + a_n (2 glyphs): ideal (120 + 180) / 0.7, floor max(400, (60 + 180) / 0.7)
    assert reveal_cost(tab) == (round(300 / 0.7), 400)
    card = op("poll")  # stem 4 units, letters 2, option glyphs 5 + 6
    assert reveal_cost(card) == (round((6 * 120 + 11 * 90) / 0.5), round((6 * 60 + 11 * 90) / 0.5))
    assert reveal_cost(op("line.mark")) == (240, 240)
    assert reveal_cost(op("fig.mark")) == (400, 400)
    assert reveal_cost(op("fig.show")) == (400, 400)  # unknown figure: one label → max(400, 120 / 0.3)
    assert reveal_cost(op("fig.show", ents=["P", "A", "C", "B", "D"])) == (2000, 1000)  # labels take 30 %


def test_shapes_are_measured_on_the_figure(golden):
    lesson = Lesson.model_validate(golden("p01.lesson.json"))
    show = lambda *ents: op("fig.show", ents=list(ents))  # noqa: E731
    body, edge, pt = (reveal_cost(show(*e), lesson.figs) for e in (["body"], ["PC"], ["E"]))
    assert body[1] == 1000 and body[0] > 2000  # 5 vertex labels; every edge stroked at 0.75 px/ms
    assert pt == (400, 400) and SHAPE_MS <= edge[0] < body[0]
    plot = Lesson.model_validate(golden("p03.lesson.json"))
    curve, axes = reveal_cost(op("fig.show", fig="G", ents=["f"]), plot.figs), reveal_cost(op("fig.show", fig="G", ents=["axes"]), plot.figs)
    assert curve[0] > 1000 and curve[1] == 400 and axes[1] > 400  # tick labels are 35 % of a graph's time


def test_speed_divides_the_ideal_never_the_floor():
    text = op("text", runs=[{"t": "text", "s": "字" * 10}])
    assert reveal_cost(text, speed=1.25) == (960, 600) and reveal_cost(text, speed=1.5) == (800, 600)
    assert reveal_cost(op("math", tex="abc"), speed=1.5) == (270, 270)


# ---------------------------------------------------------------- pen_queue


def test_overlapping_blocks_are_pushed_apart():
    ops = [op("math", 1, t=0, dur=900), op("text", 2, t=300, dur=600), op("fig.show", 3, t=2000, dur=400)]
    a, b, c = pen_queue(ops)
    assert (a.t, a.dur) == (0, 900)
    assert (b.t, b.dur) == (900 + PEN_FLY_MS, 600)  # one pen: starts when the formula is done and the pen has flown
    assert (c.t, c.dur) == (2000, 400)  # far enough behind: untouched


def test_ops_without_the_pen_are_left_alone_and_do_not_hold_it():
    ops = [op("math", 1, t=0, dur=900), op("fig.pulse", 2, t=100, dur=1000), op("wipe", 3, t=200, dur=120),
           op("text", 4, t=500, dur=300)]
    out = pen_queue(ops)
    assert out[1] == ops[1] and out[2] == ops[2]
    assert out[3].t == 980


def test_a_large_push_is_compressed_but_never_under_the_floor():
    first = op("math", 1, t=0, dur=6000)
    slow = op("text", 2, t=100, dur=3000)  # pushed 5980 ms
    mid = op("text", 2, t=4000, dur=3000)  # pushed 2080 ms
    assert pen_queue([first, slow], floors={"b1.u1.2": 200})[1].dur == 500  # > 4000 ms: a sixth
    assert pen_queue([first, slow], floors={"b1.u1.2": 900})[1].dur == 900  # … not under the floor
    assert pen_queue([first, mid], floors={"b1.u1.2": 200})[1].dur == 1000  # > 1500 ms: a third
    assert pen_queue([first, mid])[1].dur == 3000  # no floor given: the op's own dur is its floor
    near = op("text", 2, t=4700, dur=3000)  # pushed 1380 ms: not compressed
    assert pen_queue([first, near], floors={"b1.u1.2": 200})[1].dur == 3000


def test_the_queue_is_deterministic_and_independent_of_input_order():
    rng = random.Random(7)
    starts = rng.sample(range(0, 5000, 10), 29)  # distinct: a tie is broken by list order
    ops = [op(rng.choice(["text", "math", "fig.show", "fig.pulse"]), i, t=t, dur=rng.randrange(100, 2000, 10))
           for i, t in enumerate(starts, 1)]
    once = pen_queue(ops)
    assert pen_queue(ops) == once
    for _ in range(5):
        order = list(range(len(ops)))
        rng.shuffle(order)
        shuffled = pen_queue([ops[i] for i in order])
        assert sorted(shuffled, key=lambda o: o.id) == sorted(once, key=lambda o: o.id)
    pen = sorted((o for o in once if o.k in PEN_KINDS), key=lambda o: o.t)
    assert all(b.t >= a.t + a.dur + PEN_FLY_MS for a, b in zip(pen, pen[1:]))
    assert all(o.t >= orig.t for o, orig in zip(once, ops))  # never earlier than its cue


def test_ties_keep_the_script_order():
    a, b = pen_queue([op("fig.mark", 1, t=100, dur=400), op("text", 2, t=100, dur=600)])
    assert (a.t, b.t) == (100, 580)


def test_busy_pen_and_limits():
    ops = [op("text", 1, t=0, dur=600)]
    assert pen_queue(ops, busy_until=300)[0].t == 380  # the previous sentence still writes
    assert pen_queue(ops, busy_until=-500)[0].t == 0
    cut = pen_queue([op("math", 1, t=0, dur=3000), op("text", 2, t=100, dur=900)], latest_end={"b1.u1.2": 3500})
    assert (cut[1].t, cut[1].dur) == (3080, 420)  # a board line ends by its sentence's end + TAIL_MS
    late = pen_queue([op("math", 1, t=0, dur=3000), op("fig.show", 2, t=100, dur=900)], latest_start=2000)
    assert late[1].t == 2000  # no block starts after its sentence's end, even if the pen is still busy


# ---------------------------------------------------------------- bake


def test_cue_mates_share_the_time_to_the_next_cue():
    say = "先看这里，再看那里，然后我们一起看下一步的结果。"
    u = utt([op("fig.show", 1, at=0, ents=["P", "A", "C"]), op("text", 2, at=0, runs=[{"t": "text", "s": "第一步写在这里"}]),
             op("math", 3, at=10, tex="x=1")], say=say)
    plan = plan_utt(u)
    assert [(p.t, p.dur) for p in plan.ops] == [(0, 1200), (0, 840), (2200, 270)]  # 1200 + 80 + 840 ≤ 2200
    assert [(o.t, o.dur) for o in bake_utt(u).ops] == [(0, 1200), (1280, 840), (2200, 270)]
    tight = plan_utt(u.model_copy(update={"say": "先看这里，好。", "ops": u.ops[:2]}))  # the time to the end is short
    a, b = tight.ops[:2]
    assert a.dur < a.ideal and b.dur < b.ideal and a.dur + PEN_FLY_MS + b.dur <= tight.total  # shared by ideals


@pytest.fixture(params=["silent", "worded"])
def timeline(request):
    def make(unbaked: Lesson) -> Lesson:
        if request.param == "silent":
            return bake(unbaked)
        words = {}
        for sec in [*unbaked.stanzas, *unbaked.qas]:
            for u in sec.utts:
                t, ws = 120, []
                for ch in u.say:
                    if ch.strip() and ch not in "，。、":
                        ws.append(TtsWord(text=ch, t0=t, t1=t + 140))
                        t += 150
                words[u.id] = ws
        return bake(unbaked, words)
    return make


def test_compiled_lessons_have_one_pen_and_keep_their_lines_in_time(pid, source, kernel, anchors, timeline):
    baked = timeline(compile(source(pid), kernel(pid), anchors(pid)))
    for sec in [*baked.stanzas, *baked.qas]:
        assert pen_overlaps(sec.utts) == [], sec.id
        for u in sec.utts:
            for o in u.ops:
                assert 0 <= o.t <= u.dur and o.dur > 0, o.id
                if o.k in LINE_KINDS:
                    assert o.t + o.dur <= u.dur + TAIL_MS, o.id


def test_the_pen_carries_over_to_the_next_sentence():
    say = "先看这几个点，然后再继续往下讲。"
    first = utt([op("fig.show", 1, at=len(say) - 1, ents=["P", "A", "B", "C", "D"])], say=say)  # floor 1000 ms
    second = utt([op("text", 1, at=0, uid="b1.u2")], say="接着说。", uid="b1.u2")
    baked = bake(lesson(stanzas=[{"id": "b1", "title": "一", "utts": [first, second]}]))
    a, b = baked.stanzas[0].utts
    busy = pen_end(a) - (a.dur + UTT_GAP)
    assert a.ops[0].dur == 1000 and busy > 0 and b.ops[0].t == busy + PEN_FLY_MS
    assert pen_overlaps([a, b]) == []
    alone = bake(lesson(stanzas=[{"id": "b2", "title": "二", "utts": [second]}]))
    assert alone.stanzas[0].utts[0].ops[0].t == 0  # a new stanza starts with a free pen


def test_new_v06_ops_bake_without_a_key_error():
    u = utt([op("poll", 1), op("swap", 2, at=5), op("wipe", 3, at=5), op("page", 4, at=10), op("pic", 5, at=12),
             op("line.mark", 6, at=12), op("tab", 7, at=20)])
    baked = bake_utt(u)
    durs = {o.k: o.dur for o in baked.ops}
    assert durs["wipe"] == 120 and durs["page"] == 400 and durs["line.mark"] == 240
    assert all(o.dur > 0 for o in baked.ops) and pen_overlaps([baked]) == []


def poll(pid: str = "k1") -> Poll:
    def group(name: str, n: int = 1) -> list[Utt]:
        return [utt([op("math", 1, at=2, tex="a_{10}=29", uid=f"poll.{pid}.{name}.u{i}")], say="对，就是二十九，你算对了。",
                    uid=f"poll.{pid}.{name}.u{i}") for i in range(1, n + 1)]
    return Poll(id=pid, after="b1", kind="open", wait_ms=30000, ask=group("ask"), hint=group("hint"),
                right=group("right"), reveal=group("reveal", 2))


def test_poll_sentences_are_baked_and_ids_kept():
    lz = lesson(stanzas=[{"id": "b1", "title": "一", "utts": [utt([op("text")])]}], polls=[poll()])
    baked = bake(lz)
    p = baked.polls[0]
    for group in (p.ask, p.hint, p.right, p.reveal):
        for u in group:
            assert u.dur > 0 and u.times and u.ops[0].t > 0 and u.ops[0].dur == 6 * 90  # a_{10}=29: 6 glyphs
    assert [u.id for u in p.reveal] == ["poll.k1.reveal.u1", "poll.k1.reveal.u2"]


def test_speed_packages_share_ids_and_are_shorter(source, kernel, anchors):
    unbaked = compile(source(), kernel(), anchors())
    tiers = bake_speeds(unbaked)
    assert list(tiers) == list(SPEEDS)
    one, fast = tiers[1.0], tiers[1.5]
    assert one.speed is None and "speed" not in json.loads(one.model_dump_json())
    assert fast.speed == 1.5 and json.loads(fast.model_dump_json())["speed"] == 1.5
    ids = lambda ls: [(u.id, [o.id for o in u.ops]) for s in [*ls.stanzas, *ls.qas] for u in s.utts]  # noqa: E731
    assert ids(one) == ids(fast) == ids(tiers[1.25])
    for s1, s2 in zip(one.stanzas, fast.stanzas):
        for u1, u2 in zip(s1.utts, s2.utts):
            assert abs(u2.dur - round(u1.dur / 1.5)) <= 1
            assert pen_overlaps([u2]) == []
    assert bake(unbaked) == one  # bake at speed 1 is the plain bake


def test_speed_package_audio_names_and_voiced_results():
    from contracts import TtsResult

    u = utt([op("text")], say="先看这里。")
    lz = lesson(stanzas=[{"id": "b1", "title": "一", "utts": [u]}])
    res = TtsResult(audio=b"x", words=[TtsWord(text="先看这里", t0=50, t1=700)], dur=800)
    assert bake(lz, {"b1.u1": res}).stanzas[0].utts[0].audio == "audio/b1.u1.mp3"
    assert bake(lz, {"b1.u1": res}, speed=1.25).stanzas[0].utts[0].audio == "audio/b1.u1@1.25x.mp3"
    assert bake(lz, {"b1.u1": res}, audio={"b1.u1": "a/salted.mp3"}, speed=1.5).stanzas[0].utts[0].audio == "a/salted.mp3"


def test_baking_twice_gives_the_same_bytes(source, kernel, anchors):
    unbaked = compile(source("p02"), kernel("p02"), anchors("p02"))
    assert bake(unbaked).model_dump_json() == bake(unbaked).model_dump_json()
    assert bake(bake(unbaked)).model_dump_json() == bake(unbaked).model_dump_json()  # baking is idempotent
