"""V14-FIX1 (docs/handoff/V14-FIX1.md): the key guard's false positives, ``verify`` tied to the key, figure references.

The paragraphs below are made up in the *shapes* the real-model eval saw (no question text of the eval is kept):

* false positives (7 of 10 replaced follow-up paragraphs): list numbering against a small value key, 「对照选项 A、B、C、D
  选一个」 (an option run and 「选一个」), ``$a_n=a_1+(n-1)d$`` read as option a / d, 「第 2 步」;
* true positives stay caught: the key stated as an answer, the right letter picked, the right option's text, the
  key's value as a result, and now also every other option ruled out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tutor.agentic.judging import read_value
from tutor.agentic.keyguard import KEY_LEAK_SAY, KeyGuard, PendingKey, leaks, readable
from tutor.agentic.practice_keys import FIGURE_MISSING, check, references_key
from tutor.agentic.session_store import AgentSessionStore
from tutor.sessions.store import SessionStore

NUM = (("A", "36"), ("B", "39"), ("C", "40"), ("D", "43"))
WORDS = (("A", "函数在区间上单调递增"), ("B", "函数在区间上先增后减"), ("C", "函数没有零点"), ("D", "函数是偶函数"))


def choice(letter: str, options: tuple[tuple[str, str], ...]) -> PendingKey:
    body = dict(options)[letter]
    return PendingKey("q", "choice", letter, body, read_value(body), options)


def value(answer: str) -> PendingKey:
    return PendingKey("q", "value", None, answer, read_value(answer))


# ---------------------------------------------------------------- the key guard


@pytest.mark.parametrize(("paragraph", "keys"), [
    # numbered method steps against small value keys
    ("1. 先写出通项。\n2. 再代入已知条件。\n3. 最后化简。\n4. 对照选项，看哪一项一致。", [value("2"), value("3"), value("4")]),
    ("（1）先配方；（2）再读顶点。", [value("1"), value("2")]),
    ("③ 把两式相减，消去首项。", [value("3")]),
    ("第 2 步是把常数项移过去，第 3 题我们待会儿再看。", [value("2"), value("3")]),
    ("**第一步：设未知量**\n用 $a$ 和 $b$ 表示两个数。", [choice("A", WORDS), choice("B", WORDS)]),
    # naming the options, and 「选一个」 (pick one)
    ("你可以先算出结果，再对照选项 A、B、C、D 选一个，把答案告诉我。", [choice("A", NUM)]),
    ("逐个看 A 到 D 哪一项与它一致。", [choice("A", NUM), choice("D", NUM)]),
    ("开口方向一看就能排除 A、D，剩下两个再比较顶点。", [choice("B", WORDS)]),
    # a subscript is an index (the live recheck: 「$a_3=7$」 against the key 3)
    ("2. 根据 $a_3=7$ 和 $a_7=15$，可以列出两个方程。", [value("3")]),
    # lower-case symbols in math are not option letters
    ("通项公式是 $a_n=a_1+(n-1)d$，公差为 $d$。", [choice("A", WORDS), choice("D", WORDS)]),
])
def test_method_hints_are_not_replaced(paragraph: str, keys: list[PendingKey]) -> None:
    assert not leaks(paragraph, keys)


@pytest.mark.parametrize(("paragraph", "keys"), [
    ("1. 所以答案是 $36$。", [choice("A", NUM)]),
    ("所以 $a_{10}=36$，对应选项 A。", [choice("A", NUM)]),
    ("所以选 A。", [choice("A", NUM)]),
    ("正确的是 B。", [choice("B", WORDS)]),
    ("这题其实就是：函数在区间上先增后减。", [choice("B", WORDS)]),
    ("A、C、D 都可以排除。", [choice("B", WORDS)]),
    ("排除 A、C、D 以后就清楚了。", [choice("B", WORDS)]),
    ("第 2 题的答案是 $3$。", [value("3")]),
    ("1. 解得 $x=3$。", [value("3")]),
    ("它的一半是 $-3$，所以对称轴是 $x=3$。", [value("3")]),
    ("答案是 $2a+b$。", [value("2a+b")]),
    ("所以 $x=\\frac{37}{7}$。", [value("\\frac{37}{7}")]),
])
def test_a_stated_key_is_still_replaced(paragraph: str, keys: list[PendingKey]) -> None:
    assert leaks(paragraph, keys)


def test_readable_drops_numbering_and_reads_symbols() -> None:
    assert readable("1. 先算\n2) 再算\n（3）最后") == " 先算\n 再算\n最后"
    assert readable("第 2 步") == "第几"
    assert readable("$a_n=a_1+(n-1)d$") == "$α_n=α_{k}+(n-1)δ$"
    assert readable("$a_n$", symbols=False) == "$a_n$"
    assert readable("$a_3=7$, $S_{10}$", symbols=False) == "$a_{k}=7$, $S_{k}$"
    assert readable("2.5 是答案") == "2.5 是答案"  # a decimal is not a list marker


def test_the_guard_keeps_a_numbered_hint_in_a_session(tmp_path: Path) -> None:
    sessions = SessionStore(tmp_path / "sessions.db")
    sessions.open()
    store = AgentSessionStore(sessions)
    sid = sessions.create(None, None, None, "练习", mode="practice")["id"]
    s = sessions.get(sid)
    card = {"kind": "practice", "question_id": "q1", "prompt": "一道题的题面，二十个字以上，用来测试。",
            "question_type": "short", "options": [], "grader": "judge", "set_id": "gb0123456789ab", "index": 1,
            "total": 1}
    store.add_card(sid, card, "t000000000001", secret={"answer": "4", "explanation": "解析"})
    hint = "1. 写出通项。\n2. 代入。\n3. 化简。\n4. 对照题目要求。"
    assert KeyGuard(store).check(hint, s) == hint
    assert KeyGuard(store).check("所以答案是 $4$。", s) == KEY_LEAK_SAY


# ---------------------------------------------------------------- verify must depend on the key


@pytest.mark.parametrize(("equation", "key"), [
    ("2^2-4\\cdot 2+4=0", "2"),
    ("12\\cdot 2+\\frac{12\\cdot 11}{2}\\cdot 2=156", "156"),
    ("3+3\\cdot(-2)+3\\cdot(-2)^2+3\\cdot(-2)^3=-15", "-15"),
    ("2\\cdot 3^2-11=7", "-11"),
    ("\\frac{1}{2}\\cdot 4=2", "\\frac{1}{2}"),
    ("0.5\\cdot 4=2", "\\frac{1}{2}"),
    ("2^2-4\\cdot 2+4=0", "x=2"),
])
def test_a_check_that_depends_on_the_key_references_it(equation: str, key: str) -> None:
    assert references_key(equation, key)


@pytest.mark.parametrize(("equation", "key"), [
    ("36=36", "36"),                      # holds for any value
    ("0\\cdot 36=0", "36"),
    ("3+(10-1)\\cdot 4=39", "36"),        # the key is not in it: it checks something else
    ("1+3+3^2=13", "27"),
    ("(2-i)\\cdot(1+2i)=4+3i", "1-2i"),
    ("(2-2)^2=0", "\\varnothing"),        # no value to substitute
])
def test_a_check_that_would_hold_for_another_key_does_not(equation: str, key: str) -> None:
    assert not references_key(equation, key)


def test_an_unrelated_identity_earns_no_check_mark() -> None:
    blank = {"question_type": "fill_in_blank", "question": "等差数列首项为 3，公差为 4，则第 10 项是 ____。",
             "correct_answer": "39", "explanation": "首项加九个公差。"}
    assert check({**blank, "verify": "3+9\\cdot 4=39"}).verify_state == "ok"
    assert check({**blank, "verify": "39=39"}).verify_state == "open"
    assert check({**blank, "verify": "3+9\\cdot 4=39", "correct_answer": "40"}).verify_state == "open"
    opts = {"A": "36", "B": "39", "C": "40", "D": "43"}
    pick = {"question_type": "choice", "question": "等差数列首项为 3，公差为 4，则第 10 项是多少？", "options": opts,
            "explanation": "首项加九个公差。"}
    assert check({**pick, "correct_answer": "B", "verify": "3+9\\cdot 4=39"}).verify_state == "ok"
    # WP14-6's rule still wins: an equation that computes another option fails the key
    assert check({**pick, "correct_answer": "A", "verify": "3+9\\cdot 4=39"}).verify_state == "bad"
    assert check({**pick, "correct_answer": "A", "verify": "36-36=0"}).verify_state == "open"


# ---------------------------------------------------------------- figures


@pytest.mark.parametrize("stem", ["如图，正方体的棱长为 2，求对角线的长。", "由下图可知两直线的夹角是多少？",
                                  "图中阴影部分的面积是多少？请写出过程。", "见图 2，求三角形 ABC 的周长是多少。"])
def test_a_stem_pointing_at_a_figure_is_an_issue(stem: str) -> None:
    payload = {"question_type": "short_answer", "question": stem, "correct_answer": "2", "explanation": "略"}
    assert FIGURE_MISSING in check(payload).issues


@pytest.mark.parametrize("stem", ["函数 $y=x^2$ 的图像关于哪条直线对称？请写出对称轴。",
                                  "画出函数的图象，并写出它的单调递增区间。", "这个图形的面积是多少？已知边长为 2。"])
def test_a_graph_in_words_is_not(stem: str) -> None:
    payload = {"question_type": "short_answer", "question": stem, "correct_answer": "2", "explanation": "略"}
    assert FIGURE_MISSING not in check(payload).issues


def test_an_option_pointing_at_a_figure_is_an_issue() -> None:
    payload = {"question_type": "choice", "question": "下列说法正确的是哪一项？请选出正确的一项。",
               "options": {"A": "如图所示的角是直角", "B": "两直线平行", "C": "两直线相交", "D": "两直线重合"},
               "correct_answer": "B", "explanation": "略"}
    assert FIGURE_MISSING in check(payload).issues
