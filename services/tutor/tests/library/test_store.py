"""WP9-B: ``LibraryStore`` (docs/V09-ARCH.md §4.2) and the pasted-text splitter ``textsplit`` (§3.3 step 7, §3.4).

Papers and questions read back as the contracts say, cursors, patch semantics, prep badges from the lesson store,
the chat paper, ``lesson_ids`` for the TTL keep, and the text splitter's sequence, sections, parts, options and
answers (never in the question text)."""

from __future__ import annotations

import pytest
from contracts import LessonState
from contracts.library import ImportOptions, PaperPatch, SplitAnswer, SplitPlan, SplitQuestion

from tutor.library.db import LibraryDB
from tutor.library.store import CHAT_PAPER_ID, LibraryStore, decode_cursor, encode_cursor, prep_from_state, qkey_of
from tutor.library.textsplit import classify, excerpt, options_start, split_text


@pytest.fixture
def states():
    return {}


@pytest.fixture
def store(tmp_path, states):
    def prep_of(lesson_id):
        return prep_from_state(states.get(lesson_id))

    return LibraryStore(LibraryDB(tmp_path / "library.db"), prep_of=prep_of)


def make_paper(store: LibraryStore, pid: str, n: int, title: str = "卷") -> list[int]:
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=title, source="upload", sha=pid * 2, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype="answer", text=f"{i + 1}.题目{pid}{i}", regions=[],
                        confidence=1.0, answer=SplitAnswer(text="答", source="inline", lines=[]) if i == 0 else None)
          for i in range(n)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, f"m{pid[2:]}{i}", 1) for i, q in enumerate(qs)]
    store.finish_paper(pid)
    return ids


def test_papers_questions_and_badges(store, states):
    ids = make_paper(store, "pp0000000000a1", 3, "甲卷")
    summary = store.paper_summary("pp0000000000a1")
    assert (summary.status, summary.question_count, summary.counts.none) == ("ready", 3, 3)
    assert summary.title == "甲卷" and not summary.title_set

    states["l1"] = LessonState(id="l1", status="model")
    assert store.link(ids[0], "l1").prep == "running"
    states["l2"] = LessonState(id="l2", status="failed", reason="model_timeout")
    store.link(ids[1], "l2")
    counts = store.paper_summary("pp0000000000a1").counts
    assert (counts.running, counts.failed, counts.none) == (1, 1, 1)
    states["l1"] = LessonState(id="l1", status="ready")  # read again: the cached column follows the lesson
    assert store.paper_summary("pp0000000000a1").counts.ready == 1
    page = store.list_questions(prep="ready")
    assert [q.id for q in page.items] == [ids[0]] and page.total == 1
    failed = store.question_detail(ids[1])
    assert (failed.prep, failed.prep_reason) == ("failed", "model_timeout")
    assert store.lesson_ids() == {"l1", "l2"}
    assert store.set_prep("l1", "ready", None) == []  # already so: nothing changed
    assert store.set_prep("l2", "ready", None) == [(ids[1], "pp0000000000a1")]

    d = store.question_detail(ids[0], answer=True)
    assert d.answer.text == "答" and d.answer_known and d.thumb == f"/api/materials/{d.material_id}/pages/0.png"
    assert store.question_detail(ids[0]).answer is None
    assert d.excerpt == d.text and qkey_of(d.text) is not None


def test_patch_and_delete(store):
    make_paper(store, "pp0000000000b1", 1)
    out = store.patch_paper("pp0000000000b1", PaperPatch.model_validate({"title": "新名", "subject": "math"}))
    assert (out.title, out.title_set, out.meta.subject) == ("新名", True, "math")
    out = store.patch_paper("pp0000000000b1", PaperPatch.model_validate({"subject": None}))
    assert out.meta.subject is None and out.title == "新名"  # absent = unchanged, null = cleared
    with pytest.raises(ValueError):
        store.patch_paper("pp0000000000b1", PaperPatch.model_validate({"title": None}))
    assert store.patch_paper("pp0000000000zz", PaperPatch()) is None
    ids = store.delete_paper("pp0000000000b1")
    assert len(ids) == 1 and store.question_detail(ids[0]) is None and store.delete_paper("pp0000000000b1") is None


def test_cursors(store):
    for i in range(5):
        make_paper(store, f"pp00000000000{i}", 2)
    seen, cursor = [], None
    while True:
        page = store.list_papers(limit=2, cursor=cursor)
        seen += [p.id for p in page.items]
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert len(seen) == 5 == len(set(seen))
    qs, cursor = [], None
    while True:
        page = store.list_questions(limit=3, cursor=cursor)
        qs += [q.id for q in page.items]
        assert page.total == 10
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert len(qs) == 10 == len(set(qs))
    assert decode_cursor(encode_cursor([1.5, "x"]), 2) == [1.5, "x"]
    with pytest.raises(ValueError):
        decode_cursor("bm90IGpzb24", 2)


def test_chat_paper(store, states):
    states["lc"] = LessonState(id="lc", status="ready")
    a = store.chat_question("求导数", None, "lc")
    b = store.chat_question(None, "m0123", None)
    detail = store.paper_detail(CHAT_PAPER_ID)
    assert detail.paper.source == "chat" and detail.paper.title == "零散题目"
    assert [(q.id, q.label, q.prep) for q in detail.questions] == [(a, "1", "ready"), (b, "2", "none")]
    assert store.chat_questions_without_text() == [(b, "m0123")]
    store.set_question_text(b, "照片里的题")
    assert store.chat_questions_without_text() == []


def test_duplicates_in_a_batch_and_in_the_library(store):
    bid = store.new_batch(ImportOptions()).id
    first = store.add_item(bid, "pdf", "a.pdf", 10, None, "s1")
    second = store.add_item(bid, "pdf", "a 副本.pdf", 10, None, "s1")
    assert (first.state, second.state, second.duplicate_of) == ("queued", "duplicate", None)
    store.create_paper("pp0000000000c1", title="a", source="upload", sha="s1",
                       files=[("s1", 0, "pdf", "a.pdf", 10)], items=[first.ord], bid=bid)
    store.resolve_duplicates(bid)
    assert store.item(bid, 1).duplicate_of == "pp0000000000c1"
    later = store.add_item(store.new_batch(ImportOptions()).id, "pdf", "x.pdf", 10, None, "s1")
    assert (later.state, later.duplicate_of) == ("duplicate", "pp0000000000c1")


# ---------------------------------------------------------------- textsplit


def test_line_classes():
    assert classify("一、选择题：本题共 8 小题，每小题 5 分") == "section"
    assert classify("一、已知函数") == "text"  # a numeral without a section name is not a section
    assert classify("17.（12分）已知") == "qstart" and classify("１７．已知") == "qstart"
    assert classify("例2 求") == "qstart" and classify("第5题 求") == "qstart"
    assert classify("1.5 倍") == "text" and classify("2023年") == "text"
    assert classify("(1)求") == "part" and classify("（ⅱ）求") == "part" and classify("②求") == "part"
    assert classify("参考答案") == "answer_head" and classify("答案与解析") == "answer_head"
    assert classify("【答案】B") == "answer_inline" and classify("解析：因为") == "answer_inline"
    assert classify("解析式为y=2x") == "text"


def test_split_sequence_and_answers():
    text = ("期末考试卷\n姓名：张小明 班级：三班\n1. 第一题\n2. 第二题，其中 x=1.\n3. 第三题\n"
            "8. 跳号了的题\n参考答案\n1. 甲 2. 乙 3. a=2n-1. 8. 丁")
    plan, title = split_text(text, "pp0000000000d1")
    assert title == "期末考试卷"
    assert [q.label for q in plan.questions] == ["1", "2", "3"]  # 8 is too far after 4: it is body text of 3
    assert plan.questions[2].text == "3. 第三题\n8. 跳号了的题"
    assert [q.answer.text for q in plan.questions] == ["甲", "乙", "a=2n-1. 8. 丁"]
    assert all("张小明" not in q.text for q in plan.questions)
    gap, _ = split_text("1. 甲\n3. 乙", "pp0000000000d1")
    assert [q.label for q in gap.questions] == ["1", "3"] and gap.questions[1].flags == ["gap"]
    assert gap.questions[1].confidence < 0.8


def test_split_sections_restart_numbering_parts_and_options():
    text = ("一、单项选择题：每小题 5 分\n1. 下列正确的是\nA.(1,2)B.(0,2)\nC.(1,3)  D.∅\n"
            "二、填空题\n1. 函数的最小值为______\n三、解答题\n1.（12分）已知数列{a_n}满足a_1=1\n(1)求a_n\n(2)求前n项和\n"
            "【解析】由题意 a_n=2n-1\n")
    plan, _ = split_text(text, "pp0000000000d2")
    assert [(s.label, s.qtype, s.score_each) for s in plan.sections] == [
        ("一、单项选择题", "choice", 5.0), ("二、填空题", "blank", None), ("三、解答题", "answer", None)]
    choice, blank, answer = plan.questions
    assert [(o.label, o.text) for o in choice.options] == [("A", "(1,2)"), ("B", "(0,2)"), ("C", "(1,3)"),
                                                           ("D", "∅")]
    assert (choice.score, blank.qtype, blank.section) == (5.0, "blank", 1)
    assert answer.score == 12.0 and answer.text == "1.（12分）已知数列{a_n}满足a_1=1\n(1)求a_n\n(2)求前n项和"
    assert [(p.label, answer.text[p.c0:p.c1]) for p in answer.parts] == [("1", "(1)求a_n"), ("2", "(2)求前n项和")]
    assert answer.answer.source == "inline" and "a_n=2n-1" not in answer.text
    assert split_text(text, "pp0000000000d2")[0] == plan  # deterministic


def test_compact_options_and_stem_excerpts():
    """Integration fix: options whose text starts with a digit (「A.1 B.-1 C.i D.-i」) on one line are options; a
    choice question's excerpt is its stem, without the options."""
    text = ("一、选择题：每小题 5 分\n1. 已知集合A={x|x^2<4}，则A∩N=（  ）\nA.(1,2)   B.(0,2)   C.{0,1}   D.∅\n"
            "2. 复数z=(1+i)/(1-i)的虚部为（  ）\nA.1 B.-1 C.i D.-i\n"
            "3. 下列数中最大的是\nA. 1.5\nB. 2.25\nC．3\nD、0.5\n")
    plan, _ = split_text(text, "pp0000000000d4")
    q1, q2, q3 = plan.questions
    assert [(o.label, o.text) for o in q1.options] == [("A", "(1,2)"), ("B", "(0,2)"), ("C", "{0,1}"), ("D", "∅")]
    assert [(o.label, o.text) for o in q2.options] == [("A", "1"), ("B", "-1"), ("C", "i"), ("D", "-i")]
    assert [(o.label, o.text) for o in q3.options] == [("A", "1.5"), ("B", "2.25"), ("C", "3"), ("D", "0.5")]
    assert q2.qtype == "choice" and q2.text.endswith("A.1 B.-1 C.i D.-i")  # the text keeps them (the prep needs them)
    assert excerpt(q2.text, 120, has_options=True) == "2. 复数z=(1+i)/(1-i)的虚部为（  ）"
    assert excerpt(q1.text, 120, has_options=True) == "1. 已知集合A={x|x^2<4}，则A∩N=（  ）"
    assert excerpt(q2.text, 5, has_options=True) == "2. 复数"
    assert excerpt(q2.text, 120) == q2.text  # without options nothing is cut
    ocr = "1．已知直线l⊥平面α，下列命题正确的是（）\nA．若α∥β，则l⊥mB．若α⊥β，则l∥m\nC．若l∥m，则α∥βD．若l⊥m"
    assert options_start(ocr) is None  # B and D are glued to the text before them: no clean run
    assert excerpt(ocr, 120, has_options=True) == "1．已知直线l⊥平面α，下列命题正确的是（）"  # ingest found the options
    assert options_start("1. 求 x 的值") is None
    assert options_start("A.1 B.2") == 0 and excerpt("A.1 B.2", 120, has_options=True) == "A.1 B.2"  # no stem: keep


def test_split_without_numbers_is_one_question():
    plan, title = split_text("姓名：李四\n已知函数 f(x)=x^2，求它的最小值。", "pp0000000000d3")
    assert title is None and len(plan.questions) == 1
    q = plan.questions[0]
    assert q.text == "已知函数 f(x)=x^2，求它的最小值。" and q.confidence == 0.5
    assert split_text("参考答案\n1. A", "pp0000000000d3")[0].questions == []
