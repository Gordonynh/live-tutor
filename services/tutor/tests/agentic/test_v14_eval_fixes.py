"""WP14-6 (docs/handoff/V14-EVAL.md): fixes for what the real-model eval of the practice pipeline found.

1. A complex value key (「9-5i」) graded every answer wrong, the key itself included (``judging.judge_value``).
2. Choice options that differ only in polarity (「公差为 $-5$」 / 「公差为 $5$」) or are points read as empty intervals
   (「$(2,-3)$」 / 「$(-2,-3)$」) counted as duplicates, and the question was dropped (``practice_keys``).
3. One question call in four stopped at the 1 500-token cap (thinking counts) with its JSON cut off (``limits``).
4. The chat tool's result, shown to the student as the turn's last paragraph, was an instruction for the model
   (``tools/practice_questions.DONE_SAY``).
"""

from __future__ import annotations

import pytest

from tutor.agentic import judging, limits, practice_keys
from tutor.agentic.tools import practice_questions

# ---------------------------------------------------------------- 1 complex values


@pytest.mark.parametrize("answer", ["9-5i", "9 - 5i", "$9-5\\mathrm{i}$", "-5i+9", "9+(-5)i", "z=9-5i"])
def test_a_complex_key_accepts_its_own_value_in_any_spelling(answer: str) -> None:
    v = judging.judge_value("9-5i", answer)
    assert v is not None and v.result == "right"


@pytest.mark.parametrize("answer", ["9+5i", "9-5", "-5i", "4"])
def test_a_complex_key_rejects_other_values(answer: str) -> None:
    v = judging.judge_value("9-5i", answer)
    assert v is not None and v.result == "wrong"


def test_complex_keys_with_roots_and_prose() -> None:
    assert judging.judge_value("\\frac{1}{2}+\\frac{\\sqrt{3}}{2}i", "1/2+√3/2 i").result == "right"
    assert judging.judge_value("i", "-i").result == "wrong"
    assert judging.judge_value("3+4i", "我不会").result == "unclear"
    # real keys still go through live/judge.py
    assert judging.judge_value("2", "2").result == "right"
    assert judging.judge_value("\\frac{1}{3}", "0.33").result == "unclear"


def test_a_complex_fill_in_blank_card_is_graded_by_the_judge_and_right() -> None:
    kc = practice_keys.check({"question": "计算 $(2+i)(3-2i)+(1-4i)=$ ____（写成 $a+bi$ 的形式）。",
                              "correct_answer": "9-5i", "explanation": "先乘后加。",
                              "verify": "(2+i)(3-2i)+(1-4i)=9-5i"}, "fill_in_blank")
    assert kc.ok and kc.grader == "judge" and kc.verified == "ok"
    assert judging.judge_value(kc.answer, "9 - 5i").result == "right"


# ---------------------------------------------------------------- 2 duplicate options


def _choice(options: dict[str, str], answer: str = "A") -> practice_keys.KeyCheck:
    return practice_keys.check({"question": "对于这道题，下列说法正确的是（　　）", "options": options,
                                "correct_answer": answer, "explanation": "略。"}, "choice")


@pytest.mark.parametrize("options", [
    {"A": "是等差数列，公差为 $3$", "B": "是等差数列，公差为 $-5$", "C": "是等差数列，公差为 $5$", "D": "不是等差数列"},
    {"A": "$(2,\\,3)$", "B": "$(-2,\\,3)$", "C": "$(2,\\,-3)$", "D": "$(-2,\\,-3)$"},
    {"A": "$3$，$4$", "B": "$3$，$-4$", "C": "$-3$，$4$", "D": "$-3$，$-4$"},
    {"A": "$\\cos\\alpha=\\frac{4}{5}$，$\\tan\\alpha=\\frac{3}{4}$", "B": "$\\cos\\alpha=-\\frac{4}{5}$，$\\tan\\alpha=-\\frac{3}{4}$",
     "C": "$\\cos\\alpha=-\\frac{4}{5}$，$\\tan\\alpha=\\frac{3}{4}$", "D": "$\\cos\\alpha=\\frac{4}{5}$，$\\tan\\alpha=-\\frac{3}{4}$"},
])
def test_options_that_differ_in_polarity_are_not_duplicates(options: dict[str, str]) -> None:
    kc = _choice(options)
    assert practice_keys.CHOICE_OPTIONS_DUPLICATE not in kc.issues, kc.issues


@pytest.mark.parametrize("options", [
    {"A": "$\\frac{1}{2}$", "B": "$0.5$", "C": "$2$", "D": "$3$"},
    {"A": "公差为 $3$", "B": "公差为  3", "C": "公差为 $5$", "D": "公差为 $-3$"},
])
def test_real_duplicates_are_still_found(options: dict[str, str]) -> None:
    assert practice_keys.CHOICE_OPTIONS_DUPLICATE in _choice(options).issues


def test_an_answer_written_as_option_text_names_the_option_with_its_polarity() -> None:
    options = {"A": "公差为 $5$", "B": "公差为 $-5$", "C": "公差为 $3$", "D": "公差为 $-3$"}
    assert _choice(options, answer="公差为 $-5$").answer == "B"


# ---------------------------------------------------------------- 3 output caps


def test_question_and_repair_calls_have_room_for_thinking() -> None:
    batch = limits.PracticeBatch()
    assert batch.question_tokens == 3000 and batch.repair_tokens == 2000
    budgets = limits.practice_budgets(limits.limits_for("practice"), batch)
    assert budgets["quiz_finish"]["max_tokens"] == 3000 and budgets["repair"]["max_tokens"] == 2000
    # still capped below upstream's per-question default and overridable from the settings
    assert limits.practice_batch({"practice": {"question_tokens": 1500}}).question_tokens == 1500


# ---------------------------------------------------------------- 4 the chat tool's closing paragraph


def test_the_chat_tools_closing_text_speaks_to_the_student() -> None:
    say = practice_questions.DONE_SAY.format(completed=2, failed="（另有 1 道没通过检查，没有出）")
    assert "就在下面" in say and "2 道" in say
    for model_words in ("不要", "回合", "学生", "正文", "题卡"):
        assert model_words not in say


# ---------------------------------------------------------------- 5 a set on topic ids alone


def test_a_set_on_topic_ids_alone_is_made_on_their_names_not_on_the_thread_line() -> None:
    from contracts import PracticeRequest

    from tutor.agentic import practice

    req = PracticeRequest(topic_ids=["math.func.parity"], count=5)
    line = practice.user_text(req)  # what the turn's text is for this request
    assert line == "出一组题"
    assert practice.set_topic(req, "", list(req.topic_ids), line) == "函数的奇偶性"
    # the request's own topic, then a knowledge point's name, still come first; a plain message is its own topic
    assert practice.set_topic(PracticeRequest(topic="复数", topic_ids=["math.func.parity"]), "", ["math.func.parity"],
                              "复数") == "复数"
    assert practice.set_topic(PracticeRequest(topic_ids=["math.func.parity"]), "奇函数的图像", ["math.func.parity"],
                              line) == "奇函数的图像"
    assert practice.set_topic(practice.request_of("等比数列求和", {}), "", [], "等比数列求和") == "等比数列求和"
    assert practice.set_topic(PracticeRequest(mode="mimic", question_ids=[1]), "", [], "仿这 1 道题出题") == ""


# ---------------------------------------------------------------- 6 a choice's verify must compute the keyed option


def _keyed(options: dict[str, str], answer: str, verify: str) -> practice_keys.KeyCheck:
    return practice_keys.check({"question": "在等差数列 $\\{a_n\\}$ 中，已知首项 $a_1=3$，公差 $d=4$，则 $a_{10}$ 的值为（　　）",
                                "options": options, "correct_answer": answer, "explanation": "代入通项公式。",
                                "verify": verify}, "choice")


def test_a_verify_that_computes_another_options_value_fails_the_key() -> None:
    options = {"A": "36", "B": "39", "C": "40", "D": "43"}
    wrong = _keyed(options, "A", "3+(10-1)\\cdot 4=39")  # true on its own, but it computes B
    assert practice_keys.ANSWER_FAILS_VERIFY in wrong.issues and wrong.verify_state == "bad"
    right = _keyed(options, "B", "3+(10-1)\\cdot 4=39")
    assert right.ok and right.verified == "ok"


def test_a_verify_that_computes_no_options_value_keeps_its_state() -> None:
    # a substitution check computes no option's value and stays verified; so does (open issue, V14-EVAL.md) an
    # unrelated identity such as 「2+2\cdot 3=8」 for the key 「a_1=2, d=3」
    options = {"A": "$a_1=2,\\ d=3$", "B": "$a_1=1,\\ d=3$", "C": "$a_1=2,\\ d=2$", "D": "$a_1=4,\\ d=2$"}
    assert _keyed(options, "A", "2+2\\cdot 3=8").verified == "ok"
    # an inequality is not read as a computed value
    assert practice_keys._computed("2^{0.3}>1") == "" and practice_keys._computed("a=b=\\frac{1}{2}") == "\\frac{1}{2}"


def test_a_follow_up_has_room_for_thinking_too() -> None:
    from tutor.agentic.agents.question.agents.followup_agent import DEFAULT_MAX_TOKENS, FollowupAgent

    assert DEFAULT_MAX_TOKENS == 1500 and FollowupAgent(language="zh").max_tokens == 1500
