"""WP14-3a (docs/V14-ARCH.md §6.3): the pending-answer leak check ``agentic/keyguard.py``.

Pending = the unfinished practice / check cards of the session (their keys in ``secret_json``). A paragraph that
states one as an answer becomes ``KEY_LEAK_SAY``; mentioning the numbers or letters otherwise does not. The lesson's
guard runs first; a test that cannot run withholds the paragraph.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tutor.agentic.keyguard import KEY_LEAK_SAY, KeyGuard, leaks, pending_keys
from tutor.agentic.session_store import AgentSessionStore
from tutor.agentic.vetmarks import POLL_LEAK_SAY
from tutor.sessions.store import SessionStore

OPTIONS = [{"label": "A", "body": "72"}, {"label": "B", "body": "81"}, {"label": "C", "body": "90"},
           {"label": "D", "body": "99"}]
WORD_OPTIONS = [{"label": "A", "body": "函数在区间上单调递增"}, {"label": "B", "body": "函数在区间上先增后减"},
                {"label": "C", "body": "函数没有零点"}, {"label": "D", "body": "函数是偶函数"}]


@pytest.fixture
def store(tmp_path: Path) -> AgentSessionStore:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    return AgentSessionStore(sessions)


def session(store: AgentSessionStore) -> dict[str, Any]:
    sid = store.sessions.create(None, None, None, "练习", mode="practice")["id"]
    return store.sessions.get(sid)


def card(qid: str, qtype: str, options: list[dict[str, str]] | None = None, kind: str = "practice",
         **extra: Any) -> dict[str, Any]:
    c: dict[str, Any] = {"kind": kind, "question_id": qid, "prompt": "一道题的题面，二十个字以上，用来测试。", "question_type": qtype,
                         "options": options or [], "grader": {"choice": "choice", "short": "judge"}.get(qtype, "model")}
    if kind == "practice":
        c.update(set_id="gb0123456789ab", index=1, total=1)
    c.update(extra)
    return c


def add(store: AgentSessionStore, s: dict[str, Any], c: dict[str, Any], answer: str) -> int:
    msg = store.add_card(s["id"], c, "t000000000001", secret={"answer": answer, "explanation": "解析"})
    return msg["id"]


def test_value_answer_stated_is_caught(store) -> None:
    s = session(store)
    add(store, s, card("q1", "short"), "\\frac{37}{7}")
    guard = KeyGuard(store)
    assert guard.check("所以答案是 $\\frac{37}{7}$。", s) == KEY_LEAK_SAY
    assert guard.check("算出来 x = 37/7。", s) == KEY_LEAK_SAY
    kept = "先写出通项公式，再代入 $n=19$。"
    assert guard.check(kept, s) == kept


def test_choice_letter_value_and_whole_option(store) -> None:
    s = session(store)
    add(store, s, card("q1", "choice", OPTIONS), "B")
    add(store, s, card("q2", "choice", WORD_OPTIONS), "B")
    guard = KeyGuard(store)
    assert guard.check("正确答案是 B。", s) == KEY_LEAK_SAY
    assert guard.check("所以 $S_9 = 81$。", s) == KEY_LEAK_SAY
    assert guard.check("这题其实就是：函数在区间上先增后减。", s) == KEY_LEAK_SAY
    for kept in ("先比较选项 A 和 B 的区别。", "想一想公差是多少。", "函数在区间上的单调性怎么判断？"):
        assert guard.check(kept, s) == kept


def test_graded_cards_are_not_pending(store) -> None:
    s = session(store)
    graded = card("q1", "choice", OPTIONS,
                  result={"question_id": "q1", "outcome": "right", "grader": "choice", "learner_answer": "B"})
    add(store, s, graded, "B")
    assert pending_keys(store, s["id"]) == []
    assert KeyGuard(store).check("答案是 B。", s) == "答案是 B。"


def test_check_cards_count_too(store) -> None:
    s = session(store)
    add(store, s, card("c1", "short", kind="check"), "12")
    keys = pending_keys(store, s["id"])
    assert [(k.question_id, k.kind) for k in keys] == [("c1", "value")]
    assert leaks("答案是 12。", keys) and not leaks("一共有两种情况。", keys)


def test_other_sessions_do_not_count(store) -> None:
    a, b = session(store), session(store)
    add(store, a, card("q1", "short"), "\\frac{37}{7}")
    assert KeyGuard(store).check("答案是 37/7。", b) == "答案是 37/7。"


def test_the_lesson_guard_runs_first(store) -> None:
    s = session(store)
    add(store, s, card("q1", "short"), "\\frac{37}{7}")
    seen: list[str] = []

    class Lesson:
        def check(self, paragraph: str, sess: dict[str, Any]) -> str:
            seen.append(paragraph)
            return POLL_LEAK_SAY if "课里" in paragraph else paragraph

    guard = KeyGuard(store, Lesson())
    assert guard.check("课里那道题的答案是 3。", s) == POLL_LEAK_SAY
    assert guard.check("答案是 37/7。", s) == KEY_LEAK_SAY
    assert seen == ["课里那道题的答案是 3。", "答案是 37/7。"]


def test_a_failing_test_withholds_the_paragraph(store, monkeypatch) -> None:
    s = session(store)
    add(store, s, card("q1", "short"), "\\frac{37}{7}")

    def boom(*_a: Any, **_k: Any) -> bool:
        raise RuntimeError("x")

    monkeypatch.setattr("tutor.agentic.keyguard.leaks", boom)
    assert KeyGuard(store).check("随便一句话。", s) == ""


def test_no_session_no_check(store) -> None:
    assert KeyGuard(store).check("答案是 B。", None) == "答案是 B。"
    assert KeyGuard(store)("答案是 B。") == "答案是 B。"  # no tool environment bound
