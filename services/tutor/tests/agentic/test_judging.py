"""WP13-6 (docs/V13-ARCH.md §6.3, §9.2): deterministic grading in the agent chat and guided learning, the key check
of a posed question, and which graded answers become learner evidence."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tutor.agentic import judging
from tutor.agentic.evidence import AgentEvidence
from tutor.agentic.learning import grading
from tutor.agentic.learning.models import PendingQuestion
from tutor.agentic.learning.semantic_assessment import exact_verdict
from tutor.learner import LearnerDB
from tutor.learner.learners import LearnerService
from tutor.sessions.store import SessionStore


@pytest.fixture
def installed():
    judging.install()
    yield
    grading.set_value_judge(None)
    grading.set_quiz_verifier(None)


# ---------------------------------------------------------------- values


@pytest.mark.parametrize(("answer", "want"), [("三分之一", "right"), ("1/3", "right"), ("0.33", "unclear")])
def test_one_third_right_right_unclear(answer: str, want: str) -> None:
    v = judging.judge_value("1/3", answer)
    assert v is not None and v.result == want


@pytest.mark.parametrize(("expected", "answer", "want"), [
    (r"\frac{\sqrt{2}}{2}", "二分之根号二", "right"),
    (r"\frac{\sqrt{2}}{2}", r"\frac{\sqrt2}{2}", "right"),
    (r"\frac{\sqrt{2}}{2}", "根号二", "wrong"),
    ("1/3", "1/2", "wrong"),
    (r"(-\infty,1)\cup(3,+\infty)", "x<1或x>3", "right"),
    (r"\{1,3\}", "一和三", "right"),
    ("2", "x=2", "right"),
    ("1/3", "为什么是三分之一", "question"),
    ("1/3", "让我想想", "unclear"),
])
def test_value_answers(expected: str, answer: str, want: str) -> None:
    v = judging.judge_value(expected, answer)
    assert v is not None and v.result == want


def test_an_answer_key_that_is_no_value_is_not_judged() -> None:
    assert judging.read_value("因为两条直线平行") is None
    assert judging.judge_value("因为两条直线平行", "平行") is None


def test_choice_by_letter_and_by_value() -> None:
    opts = [{"label": "A", "body": "1/2"}, {"label": "B", "body": "1/3"}, {"label": "C", "body": "2"}]
    assert judging.judge_choice("B", opts, "B").result == "right"
    assert judging.judge_choice("B", opts, "A").result == "wrong"
    assert judging.judge_choice("B", opts, "三分之一").result == "right"
    assert judging.judge_choice("B", opts, "随便").result == "unclear"


def test_verify_equation() -> None:
    assert judging.verify(r"(\frac{\sqrt2}{2})^2=\frac12") == "ok"
    assert judging.verify(r"\frac12+\frac13=\frac25") == "bad"
    assert judging.verify(r"(a+b)^2=a^2+b^2") == "open"
    assert judging.verify("") == ""


# ---------------------------------------------------------------- the guided-learning seams


def _pending(**kw: Any) -> PendingQuestion:
    return PendingQuestion(question_id="q1", knowledge_point_id="kp1", **kw)


def test_mastery_value_answers_are_graded_by_the_kernel(installed) -> None:
    q = _pending(prompt="求值", question_type="short", expected_answer=r"\frac{\sqrt2}{2}")
    right = exact_verdict(q, "二分之根号二")
    wrong = exact_verdict(q, "根号二")
    unclear = exact_verdict(q, "0.71")
    assert (right.result, right.grader) == ("correct", "kernel")
    assert (wrong.result, wrong.grader) == ("incorrect", "kernel")
    assert (unclear.result, unclear.grader) == ("ungraded", "kernel")


def test_open_mastery_answers_go_to_the_model(installed) -> None:
    q = _pending(prompt="说明理由", question_type="open", expected_answer="因为两个平面垂直")
    assert exact_verdict(q, "因为它们垂直所以") is None  # → the task model (semantic assessment), grader model


def test_mastery_quiz_key_check(installed) -> None:
    assert grading.verify_question(_pending(verify=r"(\frac{\sqrt2}{2})^2=\frac12")) == "ok"
    assert grading.verify_question(_pending(verify=r"\sqrt8=3\sqrt2")) == "bad"


# ---------------------------------------------------------------- evidence: code-graded only


@pytest.fixture
def learners(tmp_path: Path):
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    service = LearnerService(LearnerDB(tmp_path / "learner.db"), sessions=sessions)
    return service, sessions


def _checks(service: LearnerService) -> list[Any]:
    with service.db.connect() as conn:
        return conn.execute("SELECT ref, outcome, quality, conn FROM evidence WHERE kind = 'check'").fetchall()


def _record(grader: str, correct: bool | None, sid: str) -> Any:
    return SimpleNamespace(grader=grader, is_correct=correct, session_id=sid, question_id="mq1", attempt_id="a1",
                           attempt_count=1, mastery_path_id="", knowledge_point_id="kp1", question_type="short")


def test_only_rule_and_kernel_attempts_become_evidence(learners) -> None:
    service, sessions = learners
    sid = sessions.create(None, None, None, "导学", mode="mastery")["id"]
    ev = AgentEvidence(service, sessions)
    asyncio.run(ev.assessment_sink(_record("model", True, sid), {}))
    assert _checks(service) == []
    asyncio.run(ev.assessment_sink(_record("kernel", True, sid), {}))
    asyncio.run(ev.assessment_sink(_record("rule", False, sid), {}))  # same attempt key: written once
    rows = _checks(service)
    assert [(r["ref"], r["outcome"], r["quality"], r["conn"]) for r in rows] == [
        ("mastery:mq1:a1", "right", 1.0, f"agent:{sid}")]


def test_paused_recording_writes_nothing(learners) -> None:
    from contracts import LearnerPatch, LearnerSettings

    service, sessions = learners
    service.patch(service.default_id(), LearnerPatch(settings=LearnerSettings(paused=True)))
    sid = sessions.create(None, None, None, "新对话", mode="chat")["id"]
    AgentEvidence(service, sessions).record_check(sessions.get(sid), {"question_id": "c1", "question_type": "short"},
                                                  {}, "right")
    assert _checks(service) == []


class FakeStore:
    def __init__(self, card: dict[str, Any], secret: dict[str, Any]) -> None:
        self.card, self.secret_ = card, secret

    def find_card(self, sid: str, kind: str, key: str, value: str):
        return (7, {"card": self.card}) if kind == "check" and value == self.card["question_id"] else None

    def secret(self, mid: int) -> dict[str, Any]:
        return self.secret_


def test_open_check_answers_are_model_graded_and_never_scored() -> None:
    card = {"kind": "check", "question_id": "c1", "prompt": "为什么", "question_type": "open", "options": [],
            "grader": "model", "verified": False}
    asked: list[Any] = []
    recorded: list[Any] = []

    async def aux(messages: list[dict[str, Any]], max_tokens: int) -> str:
        asked.append(messages)
        return '{"result": "right", "feedback": "说清楚了"}'

    grader = judging.CheckGrader(FakeStore(card, {"answer": "因为垂直"}), aux=aux,
                                 record=lambda *a: recorded.append(a))
    out = asyncio.run(grader({"id": "s1"}, {"question_id": "c1", "answer": "因为它们垂直"}))
    assert out["finish"] and out["card"][1]["result"]["grader"] == "model"
    assert len(asked) == 1 and recorded == []


def test_code_graded_check_answers_are_recorded() -> None:
    card = {"kind": "check", "question_id": "c2", "prompt": "求值", "question_type": "short", "options": [],
            "grader": "judge", "verified": True}
    recorded: list[Any] = []
    grader = judging.CheckGrader(FakeStore(card, {"answer": "1/3"}), record=lambda *a: recorded.append(a))
    right = asyncio.run(grader({"id": "s1"}, {"question_id": "c2", "answer": "三分之一"}))
    assert right["card"][1]["result"]["outcome"] == "right" and right["card"][1]["result"]["correct_body"] == "1/3"
    assert [r[3] for r in recorded] == ["right"]
    unclear = asyncio.run(grader({"id": "s1"}, {"question_id": "c2", "answer": "0.33"}))
    assert unclear["finish"] and "card" not in unclear and unclear["say"]
    asked = asyncio.run(grader({"id": "s1"}, {"question_id": "c2", "answer": "为什么是三分之一"}))
    assert asked is None  # a question goes to the loop like any message
    assert asyncio.run(grader({"id": "s1"}, {"question_id": "zz", "answer": "1"})) is None  # not a check card
