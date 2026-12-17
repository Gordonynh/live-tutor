"""V13-FIX2 item 2: the agent's leak guard flags a paragraph only when it states a pending check answer *as the answer*
(docs/handoff/V13-FIX2.md §2). The excerpts are the model's own paragraphs from the V13-EVAL run on the p03-poll
lesson (k1: the smaller zero of f'(x)=3x^2-3, -1; k2: choice, the decreasing interval (-1,1) is option A)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contracts import Lesson, Poll, PollKey, PollOpt, PollValue
from tutor.agentic.vetmarks import POLL_LEAK_SAY, LeakGuard
from tutor.prep.config import repo_root
from tutor.prep.store import LessonStore

GOLDEN = repo_root() / "fixtures" / "golden"
SESSION = {"id": "s0123456789ab", "lesson_id": "l0123456789"}
PROBLEM = "已知函数 f(x)=x^3-3x+1。(1) 求 f(x) 的单调区间；(2) 求 f(x) 在 [-2,2] 上的最大值和最小值。"

# V13-EVAL chat-lesson turn 4: a worked example on another function, wrongly replaced before
EXAMPLE = ("**一个小例子（只演示思路）**：设 $h(x)=x^2$，在 $[-1,2]$ 上。\n"
           "- 内部导数 $h'(x)=2x$，令其为 0 得 $x=0$，这是一个极小点，$h(0)=0$。\n"
           "- 端点 $h(-1)=1$，$h(2)=4$。\n"
           "- 比较 $0,1,4$，最小值是 $0$，最大值是 $4$，而最大值恰好出现在端点 $x=2$。")
# turn 1 and turn 2: the zeros of this lesson's derivative, rightly replaced
TURN1 = ("**2. 因式分解能直接找到符号的分界点**\n"
         "每个因式的零点就是导数可能变号的位置。这里的零点是 $x=1$ 和 $x=-1$，它们把数轴分成几段。在每一段里，"
         "只需检查每个因式的正负，再相乘，就能得出导数的符号，不用逐点试算。")
TURN2 = ("**1. 找分界点**\n"
         "令 $f'(x)=0$，解出的根把定义域分成若干区间。课里的 $3(x-1)(x+1)=0$ 解出 $x=-1$ 和 $x=1$，"
         "它们是符号可能改变的位置。")


def _lesson(tmp_path: Path) -> LessonStore:
    from contracts import Material  # noqa: F401 - the lesson model validates its materials

    lesson = Lesson.model_validate_json((GOLDEN / "p01.lesson.json").read_text(encoding="utf-8"))
    k1 = Poll(id="k1", after=lesson.stanzas[0].id, kind="open", wait_ms=30000, ask=[], hint=[],
              key=PollKey(expect=PollValue(kind="scalar", exact="-1", latex="-1", spoken="负一")))
    down = PollValue(kind="interval", exact="Interval.open(-1, 1)", latex="(-1,1)", spoken="负一到一的开区间")
    k2 = Poll(id="k2", after=lesson.stanzas[0].id, kind="choice", wait_ms=45000, ask=[], hint=[],
              opts=[PollOpt(letter="A", tex="(-1,1)", spoken="负一到一"),
                    PollOpt(letter="B", tex="(-2,-1)", spoken="负二到负一"),
                    PollOpt(letter="C", tex="(1,2)", spoken="一到二")],
              key=PollKey(expect=down, letter="A", opts={"A": down}))
    data = lesson.model_dump(mode="json")
    data["polls"] = [k1.model_dump(mode="json"), k2.model_dump(mode="json")]
    for m in (data.get("materials") or {}).values():
        if isinstance(m, dict) and "text" in m:
            m["text"] = PROBLEM
    folder = tmp_path / "lessons" / "l0123456789"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(Lesson.model_validate(data).model_dump_json(), encoding="utf-8")
    return LessonStore(tmp_path / "lessons")


class Guard(LeakGuard):
    closed: set[str] = set()

    def closed_polls(self, session: dict[str, Any], lesson_id: str) -> set[str]:
        return set(self.closed)


@pytest.fixture
def guard(tmp_path: Path) -> Guard:
    g = Guard(_lesson(tmp_path))
    g.closed = set()
    return g


def test_the_lesson_problem_names_f(guard: Guard) -> None:
    assert guard.state(SESSION)[2] == {"f"}


def test_the_worked_example_on_another_function_is_kept(guard: Guard) -> None:
    assert guard.check(EXAMPLE, SESSION) == EXAMPLE


@pytest.mark.parametrize("paragraph", [TURN1, TURN2])
def test_the_two_correct_catches_still_fire(guard: Guard, paragraph: str) -> None:
    assert guard.check(paragraph, SESSION) == POLL_LEAK_SAY


@pytest.mark.parametrize("paragraph", [
    "在闭区间 $[-1,2]$ 上求最值。",  # an endpoint of a closed interval
    "在 $(-\\infty,-1)$ 上 $f'(x)>0$。",  # an endpoint of a ray
    "在 $(-1,2)$ 内任取一点。",  # (a,b) followed by 内
    "设 $g(x)=x^2-1$，则 $g(-1)=0$。",  # another function's value at -1
    "比较 $-1$ 和 $2$ 的大小。",  # the number, stated as nothing
    "数列的前 $29$ 项和。",  # a count, not a value (p01-style)
])
def test_endpoints_unrelated_expressions_and_bare_numbers_do_not_count(guard: Guard, paragraph: str) -> None:
    assert guard.check(paragraph, SESSION) == paragraph


@pytest.mark.parametrize("paragraph", [
    "较小的根是 $-1$。",
    "答案是 $-1$。",
    "$-1$ 是较小的那个根。",
    "令 $x+1=0$，得 $x=-1$。",
    "所以 $x_1=-1$。",
    "$$x_1=-1$$",
    "x 等于负一。",
    "$f(-1)=3$ 是极大值。",  # the lesson's own function at the pending value
    "设 $h(x)=x^2$，而课里 $f'(-1)=0$。",  # names the lesson's function too
    "正确的是 A。",  # the choice question's letter
    "所以递减区间是 $(-1,1)$。",  # the choice question's value
])
def test_answers_stated_as_answers_still_count(guard: Guard, paragraph: str) -> None:
    assert guard.check(paragraph, SESSION) == POLL_LEAK_SAY


def test_a_closed_question_frees_its_value(guard: Guard) -> None:
    guard.closed = {"k1"}
    assert guard.check(TURN2, SESSION) == TURN2
    assert guard.check("正确的是 A。", SESSION) == POLL_LEAK_SAY


def test_the_lesson_block_keeps_the_blunt_test(guard: Guard) -> None:
    # evidence.memory_of leaves lesson lines out with the answerer's own test, unchanged
    test = guard.pending(SESSION)
    assert test is not None and test("端点 h(-1)=1")
