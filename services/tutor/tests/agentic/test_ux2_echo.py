"""V13-UX2 (docs/handoff/V13-UX2.md): a check question after teaching must not be answered by that teaching.

Units of ``agentic/answering.py``: :func:`echoes` on leaking and fair checks (Chinese text, maths, choice / short /
answer-form items), :func:`check_items` reading the tools' arguments, :func:`teaching_of`, and :class:`EchoGuard`'s
retry cap (one remark per turn, then the question goes through and is counted). The integration path (the mock's
teach turn: echo → sent back → rewrite on a new line) is in ``test_ux1_answering.py``.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tutor.agentic import answering as A
from tutor.testing import scenarios_v13 as S

ACID = ("吸电子基团会把电子往自己这边拉，让 O–H 键的极性变大，氢更容易以 H⁺ 的形式离开，所以酸性增强。"
        "比如乙酸里的甲基换成三氯甲基，就是这样。离羧基越近、拉电子越强，这个效果越明显。")
SEQ = ("等差数列的通项是 $a_n=a_1+(n-1)d$。比如 $a_1=2$，公差 $d=3$，那么 $a_{10}=2+9\\times3=29$。"
       "每往后一项就多加一个公差，第 n 项一共加了 n-1 个公差。")
OPTS = ("增强", "减弱", "不变", "无法判断")


def choice(stem: str, options: tuple[str, ...], key: str) -> A.CheckItem:
    return A.CheckItem(stem, (key,), options)


# ---------------------------------------------------------------- echoes


@pytest.mark.parametrize("item, teaching", [
    # the user's pattern: the teaching states the conclusion, the card asks it back
    (choice("吸电子基团会让酸性增强还是减弱？", OPTS, "增强"), ACID),
    # the same worked example, asked again
    (A.CheckItem("等差数列 $a_1=2$，$d=3$，求 $a_{10}$。", ("29",)), SEQ),
    # the mock's teach turn: the projection of A_1C, just named in the teaching
    (choice(S.M_TEACH_Q, S.M_TEACH_OPTIONS, "$AC$"), S.M_TEACH),
    # a long right option copied from the teaching
    (A.CheckItem("诱导效应是怎么让酸性变化的？", ("吸电子基团会把电子往自己这边拉，让O–H键的极性变大",)), ACID),
    # …or nearly copied (a word changed)
    (A.CheckItem("诱导效应是怎么让酸性变化的？", ("吸电子基团把电子往自己这边拉，让O–H键极性变大",)), ACID),
    # an answer form item that asks the teaching's own sentence back
    (A.CheckItem("为什么吸电子基团会让酸性增强？"), ACID),
    # an answer form with options: an option sits in the sentence the stem repeats
    (A.CheckItem("吸电子基团会让酸性怎样变化？", (), OPTS), ACID),
])
def test_a_check_the_teaching_answers_echoes(item: A.CheckItem, teaching: str) -> None:
    assert A.echoes(item, teaching)


@pytest.mark.parametrize("item, teaching", [
    # a new instance (the key is not in the teaching)
    (choice("氟乙酸和乙酸相比，哪个酸性更强？", ("氟乙酸", "乙酸", "一样强", "无法比较"), "氟乙酸"), ACID),
    # a prediction the other way round
    (choice("给乙酸的甲基换上推电子的叔丁基，O–H 键的极性会怎样？", ("变小", "变大", "不变", "先变大后变小"), "变小"), ACID),
    # a variation whose short key is in the teaching, but the stem is about something else
    (choice("给乙酸的甲基换上三氟甲基，酸性会怎样变化？", OPTS, "增强"), ACID),
    # new numbers; reversed use
    (A.CheckItem("等差数列 $a_1=5$，$d=-2$，求 $a_8$。", ("-9",)), SEQ),
    (A.CheckItem("已知 $a_3=7$，$d=2$，求 $a_1$。", ("3",)), SEQ),
    # the mock's rewrite: a new line in the same cube
    (choice(S.M_CHECK_Q, S.M_CHECK_OPTIONS, "$BD$"), S.M_TEACH),
    # a why on a new instance; an own-words item too short to judge
    (A.CheckItem("为什么三氟乙酸比三氯乙酸的酸性还强？"), ACID),
    (A.CheckItem("用你自己的话说说什么是酸性？"), ACID),
    # no teaching at all
    (choice("吸电子基团会让酸性增强还是减弱？", OPTS, "增强"), ""),
])
def test_a_check_that_makes_him_use_it_passes(item: A.CheckItem, teaching: str) -> None:
    assert not A.echoes(item, teaching)


def test_flat_reads_maths_and_punctuation_away() -> None:
    assert A.flat("比如 $A_1C$ 的射影是 $AC$。") == "比如a1c的射影是ac"
    assert A.flat("$\\angle A_1CA$") == "a1ca"
    assert A.flat("Ｘ＋１") == "x+1"  # full width


def test_teaching_leaves_out_the_lead_in() -> None:
    paras = [ACID, "来试一道题：", "吸电子基团会让酸性增强还是减弱？", "**再想想**"]
    assert A.teaching_of(paras) == ACID + "\n**再想想**"


# ---------------------------------------------------------------- reading the calls


def test_check_items_of_mastery_quiz() -> None:
    opts = [{"label": "A", "body": "减弱"}, {"label": "B", "body": "增强"}]
    [item] = A.check_items("mastery_quiz", {"question": "酸性怎样？", "options": opts, "expected_answer": "B"})
    assert item == A.CheckItem("酸性怎样？", ("增强",), ("减弱", "增强"))
    # the key given as the body, options as strings, arguments as JSON text
    raw = json.dumps({"question": "酸性怎样？", "options": ["A. 减弱", "B. 增强"], "expected_answer": "增强"})
    assert A.check_items("mastery_quiz", raw)[0].keys == ("增强",)
    # a short answer; a group (each leaf)
    assert A.check_items("mastery_quiz", {"question": "求 $a_8$", "expected_answer": "-9"})[0].keys == ("-9",)
    group = {"questions": [{"question": "一", "expected_answer": "1"}, {"question": "二", "expected_answer": "2"}]}
    assert [i.keys for i in A.check_items("mastery_quiz", group)] == [("1",), ("2",)]
    # nothing to read here: a library question, a resumed card, junk
    assert A.check_items("mastery_quiz", {"library_question_id": 3}) == []
    assert A.check_items("mastery_quiz", {"pending_action": "resume", "resume_question_id": "q"}) == []
    assert A.check_items("mastery_quiz", "{not json") == []
    assert A.check_items("mastery_grade", {"answer": "A"}) == []


def test_check_items_of_ask_user() -> None:
    args = {"questions": [{"id": "q1", "prompt": "为什么？"},
                          {"id": "q2", "prompt": "选哪个？", "options": [{"label": "增强"}, {"label": "减弱"}]}]}
    assert A.check_items("ask_user", args) == [A.CheckItem("为什么？"), A.CheckItem("选哪个？", (), ("增强", "减弱"))]
    assert A.check_items("ask_user", {"question": "单问？"}) == [A.CheckItem("单问？")]


def test_pending_items_read_the_stored_question() -> None:
    from tutor.agentic.learning.models import PendingOption, PendingQuestion

    pending = PendingQuestion(question_id="q", knowledge_point_id="kp", prompt="吸电子基团会让酸性增强还是减弱？",
                              question_type="choice", expected_answer="A",
                              options=[PendingOption(label="A", body="增强"), PendingOption(label="B", body="减弱")])
    assert A.pending_items(pending) == [A.CheckItem(pending.prompt, ("增强",), ("增强", "减弱"))]
    assert A.pending_items(None) == []


# ---------------------------------------------------------------- the guard and its cap


ECHO = {"question": "吸电子基团会让酸性增强还是减弱？", "options": [{"label": "ABCD"[i], "body": b} for i, b in
                                                     enumerate(OPTS)], "expected_answer": "A"}
FAIR = {"question": "氟乙酸和乙酸相比，哪个酸性更强？", "expected_answer": "氟乙酸"}


def test_the_guard_sends_an_echo_back_once_then_lets_it_through() -> None:
    guard = A.EchoGuard()
    assert guard.check("mastery_quiz", ECHO, [ACID]) == A.ECHO_REMARK
    assert (guard.nudged, guard.passed) == (1, 0)
    # the rewrite still echoes: it goes through, counted (no second remark, no loop)
    assert guard.check("mastery_quiz", ECHO, [ACID]) is None
    assert guard.check("ask_user", {"questions": [{"prompt": "为什么吸电子基团会让酸性增强？"}]}, [ACID]) is None
    assert (guard.nudged, guard.passed) == (1, 2)
    assert A.MAX_ECHO_NUDGES == 1


def test_the_guard_lets_a_fair_check_and_an_untaught_turn_through() -> None:
    guard = A.EchoGuard()
    assert guard.check("mastery_quiz", FAIR, [ACID]) is None
    assert guard.check("mastery_quiz", ECHO, ["好，来一道题。"]) is None  # under TEACH_MIN_CHARS: nothing taught
    assert guard.check("mastery_quiz", ECHO, ["来试一道题：" * 20]) is None  # a lead-in is not teaching
    assert guard.check("mastery_grade", ECHO, [ACID]) is None
    assert (guard.nudged, guard.passed) == (0, 0)


def test_the_open_question_is_what_the_call_would_show() -> None:
    """The engine keeps one open question: a resume, or a new question while one is open, brings that card back
    (the real-model run hit this: a fair new question, but the probe it had just taught came back)."""
    resume = {"pending_action": "resume", "resume_question_id": "q"}
    stored = A.check_items("mastery_quiz", ECHO)
    guard = A.EchoGuard()
    assert guard.check("mastery_quiz", resume, [ACID], pending=lambda: stored) == A.ECHO_OPEN_REMARK
    guard = A.EchoGuard()
    assert guard.check("mastery_quiz", FAIR, [ACID], pending=lambda: stored) == A.ECHO_OPEN_REMARK
    assert "mastery_skip_question" in A.ECHO_OPEN_REMARK
    # the batch skips the open question first, or replaces it: the call's own question is what he sees
    guard = A.EchoGuard()
    assert guard.check("mastery_quiz", FAIR, [ACID], pending=lambda: stored, skipping=True) is None
    replace = {**FAIR, "pending_action": "replace", "replace_question_id": "q", "replacement_request": "换一道"}
    assert guard.check("mastery_quiz", replace, [ACID], pending=lambda: stored) is None
    # no open question: the call's own question; an open question the teaching did not answer: fine
    assert guard.check("mastery_quiz", FAIR, [ACID], pending=lambda: []) is None
    assert guard.check("mastery_quiz", ECHO, [ACID], pending=lambda: A.check_items("mastery_quiz", FAIR)) is None
    assert (guard.nudged, guard.passed) == (0, 0)

    def broken() -> list[A.CheckItem]:
        raise RuntimeError("learner.db unreadable")

    assert guard.check("mastery_quiz", resume, [ACID], pending=broken) is None  # the call goes on
    assert guard.check("mastery_quiz", ECHO, [ACID], pending=broken) == A.ECHO_REMARK  # its own question is read


def test_the_turn_runs_the_guard_only_in_learn_and_review() -> None:
    from tutor.agentic.turns import _TurnRun

    run = _TurnRun.__new__(_TurnRun)
    run.turn = SimpleNamespace(mode="mastery", turn_id="t")
    run.paras = [ACID]
    run.echo = A.EchoGuard()
    run.context = SimpleNamespace(metadata={"mastery_session_mode": "study", "mastery_path_id": ""})
    assert run.echo_check("mastery_quiz", ECHO) == A.ECHO_REMARK
    assert run.echo_check("mastery_quiz", ECHO) is None and run.echo.passed == 1
    run.echo = A.EchoGuard()
    run.context.metadata["mastery_session_mode"] = "outline"
    assert run.echo_check("mastery_quiz", ECHO) is None and run.echo.nudged == 0
    assert run.pending_items() == []  # no path: nothing stored to read


def test_the_remark_and_the_logs_carry_no_question_text(caplog: pytest.LogCaptureFixture) -> None:
    from tutor.agentic.turns import _TurnRun

    run = _TurnRun.__new__(_TurnRun)
    run.turn = SimpleNamespace(mode="mastery", turn_id="t")
    run.paras = [ACID]
    run.echo = A.EchoGuard()
    run.context = SimpleNamespace(metadata={"mastery_session_mode": "review"})
    with caplog.at_level("INFO", logger="tutor.agentic"):
        run.echo_check("mastery_quiz", ECHO)
        run.echo_check("mastery_quiz", ECHO)
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "echoed" in logged and "吸电子" not in logged and "增强" not in logged
    assert "吸电子" not in A.ECHO_REMARK and S.ECHO_MARK in A.ECHO_REMARK


def test_v5_prompt_pack() -> None:
    from pathlib import Path

    from tutor.agentic.services.prompt.manager import get_prompt_manager

    pm = get_prompt_manager()
    assert pm.resolve("mastery_loop").name == "mastery_loop.v5.yaml"
    loop = pm.load_prompts("capabilities.mastery", "mastery_loop", "zh")
    assert "用上刚讲的，而不是照抄刚讲的" in loop["playbook"] and "坏：" in loop["playbook"]
    assert "好：" in loop["playbook"] and "答案不能是你讲解里的原话" in loop["intents"]["teach"]
    assert "前置知识或直觉" in loop["playbook"] and "不能引入新的知识点" in loop["playbook"]  # v4's rules stay
    v4 = (Path(pm.resolve("mastery_loop")).parent / "mastery_loop.v4.yaml").read_text(encoding="utf-8")
    assert "照抄刚讲的" not in v4  # v4 stays as it was
