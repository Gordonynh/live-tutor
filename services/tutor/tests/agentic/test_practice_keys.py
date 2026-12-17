"""WP14-2: the answer check of a generated question (``agentic/practice_keys.py``, docs/V14-ARCH.md §6.2, §9.2).

Value answers read (``1/3``, ``\\frac{\\sqrt2}{2}``, ``(1,3)``) and 「略」 does not (``blank_not_value``, an open
question after the repair); ``verify`` ok / bad / open; the near-duplicate rules against the batch, the mimic
references and the library; choice and true / false cards; length limits; the card never holds the answer."""

from __future__ import annotations

import json

import pytest

from tutor.agentic.practice_keys import (ANSWER_FAILS_VERIFY, BLANK_NOT_VALUE, CHOICE_ANSWER_NOT_OPTION,
                                         CHOICE_OPTIONS_DUPLICATE, DUPLICATE, EXPLANATION_TOO_LONG, MISSING_ANSWER,
                                         OPTION_TOO_LONG, QUESTION_TOO_LONG, QUESTION_TOO_SHORT, TRUE_FALSE_ANSWER,
                                         KeyContext, check, issues_for, up_type_of)

STEM = "已知函数 f(x)=x^2-2x+3，求 f(x) 在区间 [0,3] 上的最小值。"
BLANK = "已知 sin(π/4) 的值为 ____，请写出精确值（不要写近似小数）。"


def p(question: str = BLANK, answer: str = "1/3", **kw) -> dict:
    return {"question": question, "correct_answer": answer, "explanation": "解析", **kw}


@pytest.mark.parametrize("answer", ["1/3", "\\frac{\\sqrt2}{2}", "(1,3)", "$\\frac{1}{3}$"])
def test_blank_values_read(answer):
    got = check(p(answer=answer), "fill_in_blank")
    assert got.ok, got.issues
    assert (got.card_type, got.grader, got.qtype, got.verified) == ("short", "judge", "blank", "none")


def test_blank_not_value_then_open():
    first = check(p(answer="略"), "fill_in_blank")
    assert first.issues == [BLANK_NOT_VALUE]
    after = check(p(answer="略"), "fill_in_blank", final=True)
    assert after.ok and after.downgraded and (after.card_type, after.grader) == ("open", "model")


def test_verify_ok_bad_open():
    ok = check(p(STEM, "2", verify="1^2-2*1+3 = 2"), "short_answer")
    assert ok.ok and ok.verify_state == "ok" and ok.verified == "ok" and ok.card()["verified"] is True
    bad = check(p(STEM, "3", verify="1^2-2*1+3 = 3"), "short_answer")
    assert bad.issues == [ANSWER_FAILS_VERIFY] and bad.card()["verified"] is False
    opened = check(p(STEM, "2", verify="x = 2"), "short_answer")
    assert opened.ok and opened.verify_state == "open" and opened.verified == "open"
    none = check(p(STEM, "2"), "short_answer")
    assert none.verify_state == "" and none.verified == "none"
    # a blank's verify too
    assert check(p(answer="\\frac{\\sqrt2}{2}", verify="\\sin(\\pi/4) = \\frac{\\sqrt2}{2}"),
                 "fill_in_blank").verified == "ok"


def test_short_answer_value_or_open_written_open():
    assert check(p(STEM, "2"), "short_answer").card_type == "short"
    words = check(p(STEM, "先配方，再看对称轴与区间的位置关系"), "short_answer")
    assert words.ok and (words.card_type, words.grader, words.qtype) == ("open", "model", "answer")
    written = check(p(STEM, "证明略"), "written")
    assert written.ok and (written.card_type, written.grader) == ("open", "model")
    assert up_type_of("coding") == "written" and up_type_of("judge") == "true_false"
    assert up_type_of("bogus") == "written" and up_type_of("CHOICE") == "choice"


CHOICE = "下列函数中，在区间 (0,+∞) 上单调递增的是哪一个？"


def test_choice_card_and_key():
    opts = {"A": "y=-x", "B": "y=1/x", "C": "y=2x+1", "D": "y=-x^2"}
    got = check({"question": CHOICE, "options": opts, "correct_answer": "c", "explanation": "e"}, "choice")
    assert got.ok and got.answer == "C" and got.grader == "choice" and got.qtype == "choice"
    assert got.card()["options"] == [{"label": k, "body": v} for k, v in opts.items()]
    assert "answer" not in got.card() and "C" not in json.dumps(got.card()["question"])
    assert got.secret()["answer"] == "C"
    # by the option's text or value
    assert check({"question": CHOICE, "options": opts, "correct_answer": "y=2x+1"}, "choice").answer == "C"
    nums = {"A": "\\frac{1}{2}", "B": "\\frac{1}{3}", "C": "2", "D": "3"}
    by_value = check({"question": CHOICE, "options": nums, "correct_answer": "1/3", "explanation": "e"}, "choice")
    assert by_value.ok and by_value.answer == "B"
    assert CHOICE_ANSWER_NOT_OPTION in check({"question": CHOICE, "options": nums, "correct_answer": "5"},
                                             "choice").issues


def test_choice_options_distinct_and_verified():
    same = {"A": "\\frac{1}{2}", "B": "0.5", "C": "2", "D": "3"}
    assert CHOICE_OPTIONS_DUPLICATE in check({"question": CHOICE, "options": same, "correct_answer": "C"}, "choice").issues
    nums = {"A": "\\frac{1}{2}", "B": "\\frac{1}{3}", "C": "2", "D": "3"}
    ok = check({"question": CHOICE, "options": nums, "correct_answer": "B", "verify": "1/3*3 = 1"}, "choice")
    assert ok.verified == "ok"
    bad = check({"question": CHOICE, "options": nums, "correct_answer": "B", "verify": "1/3*3 = 2"}, "choice")
    assert ANSWER_FAILS_VERIFY in bad.issues
    words = {"A": "甲", "B": "乙", "C": "丙", "D": "丁"}  # a right option that is no value is not verified
    assert check({"question": CHOICE, "options": words, "correct_answer": "B", "verify": "1 = 2"},
                 "choice").verify_state == ""


def test_true_false():
    tf = "命题：函数 y=x^3 在整个实数轴上单调递增。判断这个命题的对错。"
    right = check(p(tf, "true"), "true_false")
    assert right.ok and right.answer == "A" and right.card_type == "choice" and right.qtype == "judge"
    assert right.card()["options"] == [{"label": "A", "body": "对"}, {"label": "B", "body": "错"}]
    assert check(p(tf, "错"), "true_false").answer == "B"
    assert check(p(tf, "也许"), "true_false").issues == [TRUE_FALSE_ANSWER]


def test_duplicates():
    near = STEM.replace("[0,3]", "[0,4]")
    other = "已知等差数列的首项为 3，公差为 2，求第 10 项与前 10 项的和。"
    assert DUPLICATE in check(p(near, "2"), "short_answer", KeyContext(earlier=[STEM])).issues
    assert DUPLICATE not in check(p(other, "2"), "short_answer", KeyContext(earlier=[STEM])).issues
    # copying the mimic reference
    assert DUPLICATE in check(p(near, "2"), "short_answer", KeyContext(references=[(7, STEM)])).issues
    assert DUPLICATE not in check(p(other, "2"), "short_answer", KeyContext(references=[(7, STEM)])).issues
    # the library (the caller binds the references out)
    seen: list[str] = []

    def lib(text):
        seen.append(text)
        return (5, 0.95) if text == near else None

    assert DUPLICATE in check(p(near, "2"), "short_answer", KeyContext(library_near=lib)).issues
    assert DUPLICATE not in check(p(other, "2"), "short_answer", KeyContext(library_near=lib)).issues

    def broken(text):
        raise RuntimeError("db down")

    assert DUPLICATE not in check(p(other, "2"), "short_answer", KeyContext(library_near=broken)).issues
    assert check(p(other, "2"), "short_answer", KeyContext(ref_question_id=7)).item().ref_question_id == 7


def test_lengths_and_missing():
    assert check(p("太短的题", "2"), "short_answer").issues == [QUESTION_TOO_SHORT]
    long = check(p("长" * 900, "2"), "short_answer")
    assert QUESTION_TOO_LONG in long.issues and len(long.question) == 800
    expl = check({**p(STEM, "2"), "explanation": "解" * 1600}, "short_answer")
    assert EXPLANATION_TOO_LONG in expl.issues and len(expl.explanation) == 1500
    opts = {"A": "长" * 400, "B": "b", "C": "c", "D": "d"}
    assert OPTION_TOO_LONG in check({"question": CHOICE, "options": opts, "correct_answer": "B"}, "choice").issues
    assert MISSING_ANSWER in issues_for({"question": STEM, "correct_answer": "N/A"}, "written")


def test_item_round_trip():
    got = check(p(STEM, "2", verify="1^2-2*1+3 = 2", difficulty="hard"), "short_answer")
    it = got.item()
    assert (it.up_type, it.answer, it.verified, it.grader, it.difficulty, it.issues) == (
        "short_answer", "2", "ok", "judge", "hard", [])
