"""The hand-written lessons (fixtures/scripts) on their timelines: nothing is shown before it is
said (review defect 9), and the closing turn of the figure keeps the faces the lecture points at
towards the viewer (review defect 10).

Checked on the silent timeline and on a faster, word-timed one. ``fixtures/tools/check_reveals.py``
runs the same check on a prepared lesson package (real TTS timings).
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from boardscript import bake, compile
from contracts import Lesson, TtsWord

# the checks live in the tool so that a prepared package can be checked from the command line too
_TOOL = Path(__file__).resolve().parents[3] / "fixtures" / "tools" / "check_reveals.py"
_spec = importlib.util.spec_from_file_location("check_reveals", _TOOL)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)
EARLY_MS, LATE_MS = check.EARLY_MS, check.LATE_MS
spoken_at, value_reveals, front_faces, turns_away = check.spoken_at, check.value_reveals, check.front_faces, check.turns_away


def fake_words(say: str, ms: int = 150) -> list[TtsWord]:
    """A word-timed reading at ``ms`` per character with a 120 ms lead-in and short pauses."""
    out, t = [], 120
    for m in re.finditer(r"[A-Za-z0-9]+|[一-鿿]{1,2}|[，。、]", say):
        if m.group() in "，。、":
            t += 180
            continue
        out.append(TtsWord(text=m.group(), t0=t, t1=t + ms * len(m.group())))
        t += ms * len(m.group())
    return out


@pytest.fixture(params=["silent", "worded"])
def lesson(request, pid, source, kernel, anchors) -> Lesson:
    unbaked = compile(source(pid), kernel(pid), anchors(pid))
    if request.param == "silent":
        return bake(unbaked)
    tts = {u.id: fake_words(u.say) for sec in [*unbaked.stanzas, *unbaked.qas] for u in sec.utts}
    baked = bake(unbaked, tts)
    assert all(u.timing == "tts" for sec in [*baked.stanzas, *baked.qas] for u in sec.utts)
    return baked


# ---------------------------------------------------------------- defect 9

def test_no_value_is_shown_before_it_is_said(lesson, pid, golden):
    found = value_reveals(lesson, golden(f"{pid}.kernel.json")["facts"])
    assert len(found) >= 7  # meas labels, the split-off "= value" line, the boxed conclusion, qa answers
    assert {op for op, *_ in found} >= {"b4.u2.2", "b4.u3.1"}
    early = [(op, spoken, shown, said) for op, spoken, shown, said in found if shown < said - EARLY_MS]
    assert not early, f"shown more than {EARLY_MS} ms before the word: {early}"
    late = [(op, spoken, shown, said) for op, spoken, shown, said in found if shown > said + LATE_MS]
    assert not late, f"shown more than {LATE_MS} ms after the word began: {late}"


def test_the_final_value_of_a_formula_has_its_own_line_and_cue(pid, source, kernel, anchors, golden):
    """The derivation is written while it is explained; ``= value`` appears with the spoken value."""
    lesson = compile(source(pid), kernel(pid), anchors(pid))
    facts = golden(f"{pid}.kernel.json")["facts"]
    utt = lesson.stanzas[3].utts[1]
    first, last = utt.ops
    name, spoken = {"p01": ("cosphi", "负二分之一"), "p02": ("sintheta", "三分之根号六")}[pid]
    assert (first.k, last.k) == ("math", "math") and first.at == 0
    assert facts[name]["latex"] not in first.tex and last.tex == "=" + facts[name]["latex"]
    assert utt.say[last.at:] == spoken + "。"


# what a mark stands for, as (lesson, utterance, index of the op, the words that say it)
STATED = [
    ("p01", "b1.u1", 1, "边长为 2 的正方形"),
    ("p01", "b1.u1", 2, "PA 垂直于底面"),
    ("p01", "b1.u1", 3, "PA 等于 2"),  # was shaded on the cue of the sentence before
    ("p01", "b1.u2", 0, "二面角的大小"),
    ("p01", "b2.u2", 1, "BD 垂直于 AC"),  # right angle at O
    ("p01", "b3.u2", 0, "角 BED"),
    ("p01", "qa.q4.u2", 0, "三分之二倍根号六"),  # was shown 6 s early
    ("p01", "qa.q9.u1", 1, "BE 垂直于 PC"),
    ("p01", "qa.q12.u1", 1, "BD 垂直于 AC"),
    ("p02", "b1.u1", 1, "直三棱柱"),
    ("p02", "b1.u1", 2, "AB 垂直于 AC"),
    ("p02", "b1.u1", 3, "AB、AC、AA1 都等于 2"),
    ("p02", "b1.u3", 0, "线面角的正弦值"),
    ("p02", "b2.u2", 1, "AM 垂直于 BC"),  # the right angle at M used to appear at t = 0
    ("p02", "b3.u2", 1, "AA1 垂直于平面 ABC"),
    ("p02", "b3.u3", 0, "角 A1MA"),
    ("p02", "qa.q1.u1", 2, "AM 垂直于 BC"),
    ("p02", "qa.q5.u1", 0, "二倍根号二"),  # BC: was shown at t = 0 and said at 4 s
    ("p02", "qa.q10.u2", 0, "二倍根号二"),
]


def test_marks_wait_for_the_words_that_state_them(lesson, pid):
    utts = {u.id: u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts}
    rows = [row for row in STATED if row[0] == pid]
    assert rows
    for _, uid, n, words in rows:
        utt = utts[uid]
        op, k = utt.ops[n], utt.say.find(words)
        assert k >= 0, (uid, words)
        assert op.k in ("mat.mark", "fig.mark", "fig.meas"), (uid, n, op.k)
        assert spoken_at(utt, k) - EARLY_MS <= op.t <= spoken_at(utt, k) + EARLY_MS, (uid, n, words, op.t, spoken_at(utt, k))


# ---------------------------------------------------------------- defect 10

def test_closing_turn_keeps_the_key_face_in_front(pid, source, kernel, anchors):
    lesson = compile(source(pid), kernel(pid), anchors(pid))
    views = [op for st in lesson.stanzas for u in st.utts for op in u.ops if op.k == "fig.view"]
    assert len(views) == 1 and views[0].spin
    assert turns_away(lesson) == []
    if pid == "p02":  # the review's case: +20 took the golden camera from −62 to −42, past the −45 where BCC1B1 turns away
        fig = lesson.figs["F"]
        assert frozenset({"B", "C", "C1", "B1"}) in front_faces(fig, fig.camera.yaw + views[0].spin, fig.camera.pitch)
        views[0].spin = 20.0
        assert {face for _, face, _ in turns_away(lesson)} == {"BB1CC1"}


def test_closing_turn_with_the_camera_the_real_kernel_picks(pid, source, anchors):
    from kernel import Kernel

    lesson = compile(source(pid), Kernel(), anchors(pid))
    assert turns_away(lesson) == []
