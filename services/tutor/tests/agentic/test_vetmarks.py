"""WP13-6 (docs/V13-ARCH.md §6.1, §6.2, §6.4, §9.2): vet marks on the agent's paragraphs, lesson conflicts and the
leak guard for check questions the student has not finished. The vet layer is the real one; no model is called."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from contracts import Lesson, Poll, PollKey, PollValue
from tutor.agentic.tools.start_lesson import ToolEnv, bind_env
from tutor.agentic.vetmarks import (POLL_LEAK_SAY, LeakGuard, VetMarker, empty_basis, formulas, lesson_basis,
                                    lesson_conflict)
from tutor.prep.config import repo_root
from tutor.prep.store import LessonStore

GOLDEN = repo_root() / "fixtures" / "golden"

# §6.2: the 21 formulas of the offline probe (empty VetBasis)
OK = [r"x^2-4x+3=(x-1)(x-3)", r"(a+b)^2=a^2+2ab+b^2", r"\sin 2x=2\sin x\cos x", r"\sin^2\alpha+\cos^2\alpha=1",
      r"2+3\times 4=14", r"\int_0^1 x^2\,dx=\frac13", r"(x^3)'=3x^2", r"\log_2 8=3", r"C_5^2=10", r"\sqrt8=2\sqrt2",
      r"x^2+1>0"]
BAD = {r"\frac12+\frac13=\frac25": "左边等于 5/6，右边等于 2/5", r"\sqrt8=3\sqrt2": "右边等于 3*sqrt(2)"}
OPEN = [r"(a+b)^2=a^2+b^2", r"(x+1)^2=x^2+1", r"\sin 2x=2\sin x", r"a_n=2n+1", r"S_3=1+3+5=9"]

KERNEL = {"W": {"name": "W", "fig": {"kind": "calc", "dual": "agree"}, "pts_exact": {}, "params": {},
                "facts": {"a10": {"exact": "29", "latex": "29", "spoken": "二十九", "float": 29.0, "name": "a10",
                                  "kind": "scalar", "expr": "value(a, 10)", "deg": None, "bind": "a_{10}"}},
                "proofs": {}, "checks": {}, "warnings": [], "elapsed_ms": 1.0}}


def marks_of(paragraph: str, basis: Any = None, facts: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return VetMarker().mark(paragraph, basis or empty_basis(""), facts or {}, 2000)


def test_the_21_formulas_of_the_probe() -> None:
    every = [*OK, *BAD, *OPEN]
    got = {m["tex"]: m for k in range(0, len(every), 7) for m in marks_of(" ".join(f"${t}$" for t in every[k:k + 7]))}
    assert {t for t, m in got.items() if m["state"] == "ok"} == set(OK)
    assert {t for t, m in got.items() if m["state"] == "bad"} == set(BAD)
    for tex, why in BAD.items():
        assert why in got[tex]["why"]
    assert not set(OPEN) & set(got)  # unbound: no mark at all


def test_a_derivation_chain_marks_the_step_that_breaks() -> None:
    marks = VetMarker().mark("$$2x+3=7\\\\2x=4\\\\x=3$$", empty_basis("2x+3=7"), {}, 2000)
    assert [m["state"] for m in marks] == ["ok", "ok", "bad"]
    assert "x=2 变成了 x=3" in marks[2]["why"]


def test_which_formulas_are_checked() -> None:
    assert formulas("面积是 $S$，而 $a+b$ 不是等式") == []
    assert formulas("所以 $a\\le b$ 且 $\\{x | x>1\\}$") == [("a\\le b", None)]
    assert formulas("$$\\begin{aligned} a&=1+2\\\\ &=3 \\end{aligned}$$") == [("a=1+2", None), ("1+2=3", 0)]
    assert formulas("价格是 $5 和 $10") == []


def test_lesson_conflict(tmp_path: Path) -> None:
    lessons = LessonStore(tmp_path / "lessons")
    folder = tmp_path / "lessons" / "l0123456789"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "kernel.json").write_text(json.dumps(KERNEL), encoding="utf-8")
    basis, facts = lesson_basis(lessons, "l0123456789")
    assert "W.a10" in basis.facts
    assert lesson_conflict("a_{10}=30", facts) == "和课里核对过的结果不一样：a_{10} = 29"
    assert lesson_conflict("a_{10} = 29", facts) is None
    assert lesson_conflict("b=30", facts) is None
    marks = marks_of("所以 $a_{10}=30$，而 $a_{10}=29$", basis, facts)
    assert [m["state"] for m in marks] == ["bad", "ok"]


def test_the_hook_reads_the_turn_and_keeps_to_its_budget() -> None:
    async def go() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        bind_env(ToolEnv(deps=None, session_id="s1", turn_id="t1", user_text="算一算"))
        marker = VetMarker(turn_ms=2000)
        first = await marker(0, "$\\frac12+\\frac13=\\frac25$", {"id": "s1"})
        marker._charge("t1", 5000)
        second = await marker(1, "$\\frac12+\\frac13=\\frac25$", {"id": "s1"})
        return first, second

    first, second = asyncio.run(go())
    assert [m["state"] for m in first] == ["bad"] and second == []


# ---------------------------------------------------------------- the leak guard


def _lesson_with_poll(tmp_path: Path) -> LessonStore:
    lesson = Lesson.model_validate_json((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"))
    value = PollValue(kind="scalar", exact="29", latex="29", spoken="二十九")
    poll = Poll(id="k1", after=lesson.stanzas[0].id, kind="open", wait_ms=30000, ask=[], hint=[],
                key=PollKey(expect=value))
    folder = tmp_path / "lessons" / "l0123456789"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(lesson.model_copy(update={"polls": [poll]}).model_dump_json(),
                                        encoding="utf-8")
    return LessonStore(tmp_path / "lessons")


class ClosedGuard(LeakGuard):
    closed: set[str] = set()

    def closed_polls(self, session: dict[str, Any], lesson_id: str) -> set[str]:
        return set(self.closed)


SESSION = {"id": "s0123456789ab", "lesson_id": "l0123456789"}


def test_a_paragraph_that_states_a_pending_answer_is_replaced(tmp_path: Path) -> None:
    guard = ClosedGuard(_lesson_with_poll(tmp_path))
    assert guard.check("所以第十项是 29。", SESSION) == POLL_LEAK_SAY
    assert guard.check("所以第十项是二十九。", SESSION) == POLL_LEAK_SAY
    assert guard.check("先想想通项公式怎么写。", SESSION) == "先想想通项公式怎么写。"


def test_a_finished_check_question_no_longer_counts(tmp_path: Path) -> None:
    guard = ClosedGuard(_lesson_with_poll(tmp_path))
    guard.closed = {"k1"}
    assert guard.check("所以第十项是 29。", SESSION) == "所以第十项是 29。"


def test_no_lesson_no_guard(tmp_path: Path) -> None:
    guard = LeakGuard(_lesson_with_poll(tmp_path))
    assert guard.check("所以第十项是 29。", {"id": "s1"}) == "所以第十项是 29。"
    bind_env(ToolEnv(deps=None, session_id="s1", session=dict(SESSION)))
    try:
        assert guard("所以第十项是 29。") == POLL_LEAK_SAY  # the hook reads the turn's session
    finally:
        bind_env(None)


@pytest.mark.parametrize("text", ["$a_{10}=29$", "答案是 29"])
def test_the_leak_guard_reads_formulas_too(tmp_path: Path, text: str) -> None:
    assert ClosedGuard(_lesson_with_poll(tmp_path)).check(text, SESSION) == POLL_LEAK_SAY


def test_the_lesson_block_leaves_out_pending_answers(tmp_path: Path) -> None:
    from tutor.agentic.evidence import AgentEvidence

    lessons = _lesson_with_poll(tmp_path)
    (tmp_path / "lessons" / "l0123456789" / "kernel.json").write_text(json.dumps(KERNEL), encoding="utf-8")
    guard = ClosedGuard(lessons)
    block = AgentEvidence(None, None, lessons, guard).memory_of(dict(SESSION))
    assert block.startswith("<lesson>") and "这节课：" in block and "29" not in block
    guard.closed = {"k1"}
    guard._cache.clear()
    assert "a_{10} = 29" in AgentEvidence(None, None, lessons, guard).memory_of(dict(SESSION))
