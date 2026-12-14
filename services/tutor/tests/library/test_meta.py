"""WP9-F: metadata that is worked out (``tutor.library.meta``, docs/V09-ARCH.md §4.3).

Subject from a title or a keyword vote, year, 卷别, region, question type, the difficulty estimate by position, and
``apply`` filling only what is empty (a value somebody set stays)."""

from __future__ import annotations

import pytest
from contracts.library import ImportOptions, SplitPlan, SplitQuestion

from tutor.library import meta
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore


@pytest.fixture
def store(tmp_path):
    return LibraryStore(LibraryDB(tmp_path / "library.db"))


def add_paper(store, pid, title, items, *, source="upload"):
    """``items``: ``(text, qtype, section)`` tuples → question ids. Title may be empty."""
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=title, source=source, sha=pid * 2, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype=qt, section=sec, text=t, regions=[], confidence=1.0)
          for i, (t, qt, sec) in enumerate(items)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, None, 1) for i, q in enumerate(qs)]
    store.finish_paper(pid)
    return ids


@pytest.mark.parametrize("title,subject", [
    ("2025 新课标Ⅰ卷 数学", "math"), ("高二物理期中", "physics"), ("2024年北京卷化学", "chem"), ("生物月考", "bio"),
    ("高三语文模拟", "chinese"), ("英语听力", "english"), ("历史周测", "history"), ("地理", "geo"),
    ("道德与法治", "politics"), ("思想政治", "politics"), ("期末考试", None), ("", None), (None, None)])
def test_subject_from_title(title, subject):
    assert meta.subject_from_title(title) == subject


def test_subject_vote_needs_enough_and_no_tie():
    assert meta.vote_subject(["求函数f(x)的单调区间和导数"]) == "math"
    assert meta.vote_subject(["基因型为Aa的个体自交，染色体数目"]) == "bio"
    assert meta.vote_subject(["物体的加速度为2 m/s，质量1 kg"]) == "physics"
    assert meta.vote_subject(["今天天气不错"]) is None
    assert meta.vote_subject([]) is None


@pytest.mark.parametrize("title,year", [
    ("2025 新课标Ⅰ卷 数学", 2025), ("2024-2025学年高二上期末", 2025), ("2026届高三一模", 2026), ("期中", None),
    ("第20240题", None), ("1999年高考", 1999)])
def test_year(title, year):
    assert meta.detect_year(title) == year


@pytest.mark.parametrize("title,exam,region", [
    ("2025 新课标Ⅰ卷 数学", "新课标Ⅰ卷", "全国"), ("2024新高考II卷", "新高考Ⅱ卷", "全国"), ("全国甲卷数学", "全国甲卷", "全国"),
    ("2023年全国乙卷", "全国乙卷", "全国"), ("2024 北京卷 数学", "北京卷", "北京"), ("上海市高考数学", "上海卷", "上海"),
    ("海淀区期末", None, None)])
def test_exam_and_region(title, exam, region):
    got = meta.detect_exam(title)
    assert got == exam
    assert meta.detect_region(title, got) == region


@pytest.mark.parametrize("text,n,hint,qtype", [
    ("下列说法正确的是（　）\nA. 甲 B. 乙 C. 丙 D. 丁", 0, None, "choice"),
    ("下列说法正确的是", 4, None, "choice"),
    ("下列说法正确的有（多选）", 4, None, "multi"),
    ("填入适当的数：2+3=＿＿＿＿", 0, None, "blank"),
    ("求证：BD⊥平面PAC", 0, None, "answer"),
    ("(1)求f(x)的单调区间；(2)求最大值", 0, None, "answer"),
    ("今天", 0, None, "other"),
    ("今天", 0, "三、解答题", "answer"),
    ("今天", 0, "二、填空题：本题共2小题", "blank")])
def test_guess_qtype(text, n, hint, qtype):
    assert meta.guess_qtype(text, n, hint) == qtype


def test_difficulty_by_position():
    # first third easy, middle medium, last third hard
    assert [meta.estimate_difficulty(i, 6, "choice") for i in range(6)] == [1, 1, 2, 2, 3, 3]
    # in a free-response section of four or more the last two are always hard
    assert [meta.estimate_difficulty(i, 5, "answer") for i in range(5)] == [1, 1, 2, 3, 3]
    assert meta.estimate_difficulty(0, 1, "choice") == 2
    assert meta.estimate_difficulty(0, 1, "answer") == 3
    assert meta.estimate_difficulty(0, 2, "answer") == 1 and meta.estimate_difficulty(1, 2, "answer") == 3


def test_difficulty_of_prefers_the_users_value():
    assert meta.difficulty_of(2, None) == (2, False)
    assert meta.difficulty_of(2, 3) == (3, True)
    assert meta.difficulty_of(None, None) == (None, False)


def test_apply_fills_paper_and_questions(store):
    items = [(f"{i + 1}. 题目{i}", "choice", 1) for i in range(6)] + [(f"{i + 7}. 解答{i}", "answer", 2) for i in range(5)]
    ids = add_paper(store, "pp0000000000a1", "2025 新课标Ⅰ卷 数学", items)
    p = store.paper_row("pp0000000000a1")
    assert (p["subject"], p["year"], p["exam"], p["region"]) == ("math", 2025, "新课标Ⅰ卷", "全国")
    with store.db.connect() as conn:
        est = [r[0] for r in conn.execute("SELECT difficulty_est FROM questions ORDER BY ord")]
    assert est == [1, 1, 2, 2, 3, 3] + [1, 1, 2, 3, 3]
    assert len(ids) == 11


def test_apply_never_overwrites_a_value_somebody_set(store):
    ids = add_paper(store, "pp0000000000a2", "2025 新课标Ⅰ卷 数学", [("1. 题", "answer", None), ("2. 题", "answer", None)])
    store.set_paper("pp0000000000a2", subject="physics", year=2020, exam="自定义卷")
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET difficulty_set = 3 WHERE id = ?", (ids[0],))
        meta.apply(conn, ids)
    p = store.paper_row("pp0000000000a2")
    assert (p["subject"], p["year"], p["exam"]) == ("physics", 2020, "自定义卷")
    with store.db.connect() as conn:
        assert conn.execute("SELECT difficulty_set FROM questions WHERE id = ?", (ids[0],)).fetchone()[0] == 3


def test_vote_waits_until_the_import_is_over(store):
    bid = store.new_batch(ImportOptions()).id
    store.create_paper("pp0000000000a3", title="", source="upload", sha="x" * 8, files=[], items=[], bid=bid)
    q = SplitQuestion(key="q1", label="1", qtype="answer", text="求函数f(x)=x^2的导数，并证明不等式 数列 向量",
                      regions=[], confidence=1.0)
    qid = store.add_question("pp0000000000a3", 0, q, None, 1)
    assert store.paper_row("pp0000000000a3")["subject"] is None  # still importing
    store.finish_paper("pp0000000000a3")
    with store.db.connect() as conn:
        meta.apply(conn, [qid])
    assert store.paper_row("pp0000000000a3")["subject"] == "math"


def test_chat_paper_is_left_alone(store):
    ids = add_paper(store, "pp0000000000a4", "零散题目 2025", [("求导数 函数 数列", "answer", None)], source="chat")
    p = store.paper_row("pp0000000000a4")
    assert (p["subject"], p["year"]) == (None, None)
    assert ids


def test_a_type_is_only_guessed_for_other(store):
    ids = add_paper(store, "pp0000000000a5", "卷", [("1. 求证：AB⊥CD", "other", None), ("2. 求证：AB⊥CD", "judge", None)])
    with store.db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT qtype FROM questions ORDER BY ord")] == ["answer", "judge"]
    assert len(ids) == 2
