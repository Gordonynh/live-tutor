"""p03 / p04 on their timelines: no computed value comes up before it is said. Same check as
``test_fixture_timing.py`` (review defect 9), extended in ``fixtures/tools/check_reveals.py`` to
what v0.2 puts on the board without a ``jot``: table cells (``grid``) and the coefficient and
oxidation-state labels of a reaction (``show R.coef(…)``, ``show R.ox(…)``)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from boardscript import bake, compile
from contracts import TtsWord

_TOOL = Path(__file__).resolve().parents[3] / "fixtures" / "tools" / "check_reveals.py"
_spec = importlib.util.spec_from_file_location("check_reveals", _TOOL)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)
EARLY_MS, LATE_MS, value_reveals = check.EARLY_MS, check.LATE_MS, check.value_reveals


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

# ops that bring up a value on a figure or in a table for the first time, and the words of their
# sentence that say it (a number an earlier sentence has already written is not checked again:
# the minimum cell of the table repeats -1, the coefficient 16 follows the line "=16")
FIGURE_VALUES = {
    "p03": {"b3.u5.3": "三"},  # the maximum cell of the trend table
    "p04": {"b2.u2.1": "正七价", "b2.u3.1": "正二价", "b2.u4.1": "负一价", "b2.u4.2": "零价",
            "b3.u5.1": "二", "b3.u5.3": "五", "b4.u4.1": "八"},
}


@pytest.fixture(params=["silent", "worded"])
def timeline(request):
    def make(pid: str, source, kernel, anchors):
        unbaked = compile(source(pid), kernel(pid), anchors(pid))
        if request.param == "silent":
            return bake(unbaked)
        return bake(unbaked, {u.id: fake_words(u.say) for sec in [*unbaked.stanzas, *unbaked.qas] for u in sec.utts})

    return make


@pytest.mark.parametrize("pid", ["p03", "p04"])
def test_no_value_is_shown_before_it_is_said(pid, timeline, source, kernel, anchors, golden):
    lesson = timeline(pid, source, kernel, anchors)
    found = value_reveals(lesson, golden(f"{pid}.kernel.json")["facts"])
    by_op = {op: spoken for op, spoken, *_ in found}
    assert FIGURE_VALUES[pid].items() <= by_op.items()
    early = [row for row in found if row[2] < row[3] - EARLY_MS]
    assert not early, f"shown more than {EARLY_MS} ms before the word: {early}"
    late = [row for row in found if row[2] > row[3] + LATE_MS]
    assert not late, f"shown more than {LATE_MS} ms after the word began: {late}"


def test_the_check_sees_a_table_cell_that_comes_too_early(source, kernel, anchors, golden):
    """What p03 did before v0.2 integration: the whole column, value included, on the first cue."""
    src = source("p03")
    old = "@1 grid G.trend row=d col=2\n@1 grid G.trend row=d col=4\n@2 grid G.trend row=f col=2\n"
    assert old in src
    lesson = bake(compile(src.replace(old, "@1 grid G.trend col=2\n@1 grid G.trend row=d col=4\n"), kernel("p03"), anchors("p03")))
    found = value_reveals(lesson, golden("p03.kernel.json")["facts"])
    assert [(op, spoken) for op, spoken, shown, said in found if shown < said - EARLY_MS] == [("b3.u5.1", "三")]
    assert check.fig_values(lesson, lesson.stanzas[2].utts[0].ops[0], set()) == ["(-\\infty,-1)", "-1", "(-1,1)", "1", "(1,+\\infty)"]
