"""WP6-B: the page copy (docs/V05-ARCH.md §3.4 revision 10, §7.3; acceptance 1): ``trim_answers`` drops every poll's
``key``, ``right`` and ``reveal``; ``answer_leaks`` finds anything that would still give the answer away."""

from __future__ import annotations

import json
from fractions import Fraction

import pytest

from contracts import AnchorIndex, KernelResult, Lesson

from boardscript import compile
from boardscript.poll import answer_leaks, rational, trim_answers, trim_poll, zh_reading
from boardscript_testkit import GOLDEN, SCRIPTS, StubKernel

SRC = (SCRIPTS / "p03-poll.bs").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def server() -> Lesson:
    k = StubKernel(KernelResult.model_validate(json.loads((GOLDEN / "p03.kernel.json").read_text(encoding="utf-8"))))
    a = AnchorIndex.model_validate(json.loads((GOLDEN / "d3.index.json").read_text(encoding="utf-8")))
    return compile(SRC, k, a)


def test_the_page_copy_has_no_key_right_or_reveal(server):
    page = trim_answers(server)
    data = json.loads(page.model_dump_json())
    for p in data["polls"]:
        assert set(p) <= {"id", "after", "kind", "wait_ms", "ask", "hint", "opts"}
    assert Lesson.model_validate(data) == page  # still a valid lesson
    text = page.model_dump_json()
    for p in server.polls:
        for u in [*p.right, *p.reveal]:
            assert u.id not in text
    for word in ('"expect"', '"slot"', '"right"', '"reveal"', '"why"',
                 "这一段导数是正的，函数在递增"):
        assert word not in text
    assert answer_leaks(page, server) == [] and answer_leaks(page.model_dump_json(), server) == []


def test_the_server_copy_is_left_whole(server):
    before = server.model_dump_json()
    trim_answers(server)
    assert server.model_dump_json() == before
    assert all(p.key is not None and p.right and p.reveal for p in server.polls)
    assert trim_poll(server.polls[0]).key is None and server.polls[0].key is not None


def test_a_lesson_without_polls_is_returned_as_it_is():
    k = StubKernel(KernelResult.model_validate(json.loads((GOLDEN / "p03.kernel.json").read_text(encoding="utf-8"))))
    a = AnchorIndex.model_validate(json.loads((GOLDEN / "d3.index.json").read_text(encoding="utf-8")))
    lesson = compile((SCRIPTS / "p03.bs").read_text(encoding="utf-8"), k, a)
    assert trim_answers(lesson) is lesson


def test_answer_leaks_finds_what_an_untrimmed_or_edited_copy_gives_away(server):
    found = answer_leaks(server, server)
    assert any("carries key" in f for f in found) and any("carries reveal" in f for f in found)
    assert any('"expect" field' in f for f in found)
    page = json.loads(trim_answers(server).model_dump_json())
    page["polls"][0]["hint"][0]["say"] = "提示一下：较小的根是负一。"
    assert any("expected value (负一) is stated in poll.k1.hint.u1" in f for f in answer_leaks(page, server))
    page = json.loads(trim_answers(server).model_dump_json())
    page["stanzas"][1]["utts"][0]["ops"].append({"id": "x", "at": 0, "t": 0, "dur": 0, "k": "math", "tex": "x_1=-1"})
    assert any("before the question" in f for f in answer_leaks(page, server))
    page = json.loads(trim_answers(server).model_dump_json())
    page["polls"][1]["opts"][0]["right"] = True
    assert any("carries ['right']" in f for f in answer_leaks(page, server))
    page = json.loads(trim_answers(server).model_dump_json())
    page["polls"][1]["hint"][0]["say"] += server.polls[1].key.why["B"]
    assert any("why of option B" in f for f in answer_leaks(page, server))


def test_the_answer_may_appear_after_the_question(server):
    # b3 (after k1) says x = -1: that is the lesson going on, not a leak
    assert "负一" in server.stanzas[2].utts[0].say
    assert answer_leaks(trim_answers(server), server) == []


@pytest.mark.parametrize("tex, value, spoken", [
    ("29", Fraction(29), "二十九"), ("-1", Fraction(-1), "负一"), ("0.82", Fraction(41, 50), "零点八二"),
    ("\\frac{2}{3}", Fraction(2, 3), "三分之二"), ("-\\dfrac{5}{4}", Fraction(-5, 4), "负四分之五"),
    ("3/4", Fraction(3, 4), "四分之三"), ("105", Fraction(105), "一百零五"), ("10", Fraction(10), "十"),
    ("12000", Fraction(12000), "一万二千"), ("155", Fraction(155), "一百五十五"),
])
def test_rational_literals_and_their_reading(tex, value, spoken):
    assert rational(tex) == value and zh_reading(tex) == spoken


@pytest.mark.parametrize("tex", ["\\sqrt{2}", "x", "(1,3)", "\\pi", ""])
def test_other_literals_are_not_read(tex):
    assert rational(tex) is None


# ---------------------------------------------------------------- FIX6 #4: figures, qa branches, other polls' options


def _labels(page: Lesson) -> list[str]:
    g = page.model_dump(mode="json")["figs"]["G"]
    return [x.get("tex", "") for x in g["pieces"]["f"]] + [g["pts"]["A"]["xtex"]] + [t["tex"] for t in g["xticks"]]


def test_figure_labels_qas_and_options_are_trimmed_while_a_poll_is_open(server):
    """The untrimmed copy labels k2's answer (-1,1) on the graph and in the table, k1's answer -1 at A and on the
    axis, and q3 / q7 / q11 say them; the page copy has none of that, and still validates."""
    raw = server.model_copy(update={"polls": [trim_poll(p) for p in server.polls]}, deep=True)
    found = answer_leaks(raw, server)
    assert any("label of figure G" in f for f in found)
    assert any("qa q3" in f for f in found) and any("qa q7" in f for f in found)
    assert any("option of poll k2" in f for f in found)
    page = trim_answers(server)
    assert answer_leaks(page, server) == []
    assert "(-1,1)" not in _labels(page) and "-1" not in _labels(page)
    assert [o.tex for o in page.polls[1].opts] == ["", "", "(1,+\\infty)"]  # A and B hold k1's -1
    card = next(op for op in page.polls[1].ask[0].ops if op.k == "poll")
    assert [o.tex for o in card.opts] == ["", "", "(1,+\\infty)"]
    said = [u.say for q in page.qas for u in q.utts]
    assert not any("负一" in s for s in said)
    q3 = next(q for q in page.qas if q.id == "q3")
    assert len(q3.utts) == 1  # the way in stays (先提公因数 …), the sentence with the roots goes
    assert "q7" not in {q.id for q in page.qas}  # its first sentence already has the roots


def test_a_closed_poll_gives_its_labels_back(server):
    """A session that has closed k1 gets k1's labels and k2's options back, never k2's own answer."""
    page = trim_answers(server, closed=("k1",))
    assert answer_leaks(page, server, closed=("k1",)) == []
    assert "-1" in _labels(page) and "(-1,1)" not in _labels(page)
    assert [o.tex for o in page.polls[1].opts] == ["(-1,1)", "(-\\infty,-1)", "(1,+\\infty)"]
    assert answer_leaks(page, server) != []  # as a copy for a page that has closed nothing, it would leak
    done = trim_answers(server, closed=("k1", "k2"))
    assert "(-1,1)" in _labels(done)
    assert {q.id for q in done.qas} >= {"q3", "q7", "q11"}


def test_a_choice_letter_in_a_qa_branch_counts():
    from boardscript.poll import letter_leak
    from contracts import Poll, PollKey, PollOpt, PollValue

    v = PollValue(kind="scalar", exact="3", latex="3", spoken="三")
    p = Poll(id="k2", after="b3", kind="choice", wait_ms=1000, ask=[], hint=[],
             opts=[PollOpt(letter="A", tex="3", spoken="三")], key=PollKey(expect=v, slot="W.s", letter="A", opts={"A": v}))
    for text in ("正确的是 A。", "选项 A 对。", "A 对", "答案就是第一个。", "应该选A", "选一"):
        assert letter_leak(text, p), text
    for text in ("A 点在 D 点的左边。", "B 不对", "就是图上的 A 点", "第二个"):
        assert not letter_leak(text, p), text
