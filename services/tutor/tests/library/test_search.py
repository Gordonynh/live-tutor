"""WP9-E: full-text search of the question library (docs/V09-ARCH.md §4.5, §9.1; acceptance 2 of §10.2).

Bigram phrase queries, several pieces AND-ed, the lone-character fallback, filters in every combination, stable ranking
(ties by paper and number), highlights that land on the right characters of the original text, the paging modes and the
1000-row cap, rows left behind by a cascade never shown, the swap rebuild, the lazy build for a library that predates the
index, the ``after_questions_changed`` hook and its optional steps, the route, and a 50k-question library for speed
(index build ≤ 30 s, p95 query ≤ 50 ms with filters and excerpts; the numbers are printed with ``-s``)."""

from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
import time
import types

import httpx
import pytest
from contracts.library import ImportOptions, QuestionPage, QuestionQuery, SplitQuestion
from fastapi.testclient import TestClient
from tutor.prep.config import repo_root

from tutor.library import indexing, search
from tutor.library.db import LibraryDB
from tutor.library.normalize import normalize
from tutor.library.store import LibraryStore, prep_from_state

VECTORS = json.loads((repo_root() / "fixtures" / "library" / "search_vectors.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def no_steps(monkeypatch):
    """These tests are about the index; the topic tagger's rules (WP9-F) would add topic names to some questions."""
    monkeypatch.setattr(indexing, "STEPS", ())


@pytest.fixture
def store(tmp_path):
    return LibraryStore(LibraryDB(tmp_path / "library.db"), prep_of=lambda lid: prep_from_state(None))


def add_paper(store: LibraryStore, n: int, title: str, **meta) -> str:
    pid = f"pp{n:012x}"
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=title, source="upload", sha=f"{n:064x}", files=[], items=[], bid=bid)
    store.set_paper(pid, status="ready", **meta)
    return pid


def add_q(store: LibraryStore, pid: str, ord_: int, text: str, qtype: str = "answer") -> int:
    q = SplitQuestion(key=f"q{ord_ + 1}", label=str(ord_ + 1), qtype=qtype, text=text, regions=[], confidence=1.0)
    return store.add_question(pid, ord_, q, None, 1)


def sql(store: LibraryStore, query: str, *params) -> None:
    with store.db.connect() as conn:
        conn.execute(query, params)


class Corpus:
    def __init__(self, store: LibraryStore) -> None:
        self.store = store
        self.ids: dict[str, int] = {}
        c = VECTORS["corpus"]
        self.papers = {}
        for i, p in enumerate(c["papers"], start=1):
            self.papers[p["key"]] = add_paper(store, i, p["title"], subject=p["subject"], year=p["year"], exam=p["exam"])
        for key, ordn, qtype, fig, ans, text in c["questions"]:
            self.ids[f"{key}.{ordn}"] = add_q(store, self.papers[key], ordn - 1, text, qtype)
            sql(store, "UPDATE questions SET has_figure = ?, answer_known = ? WHERE id = ?", int(fig), int(ans),
                self.ids[f"{key}.{ordn}"])
        self.rev = {v: k for k, v in self.ids.items()}

    def find(self, find: str | None = None, **kw) -> QuestionPage:
        return self.store.search_questions(QuestionQuery(find=find, limit=kw.pop("limit", 100), **kw))

    def keys(self, page: QuestionPage) -> list[str]:
        return [self.rev[i.id] for i in page.items]


@pytest.fixture
def corpus(store):
    return Corpus(store)


# ---------------------------------------------------------------- the fixture vectors


@pytest.mark.parametrize("vec", VECTORS["queries"], ids=lambda v: v["find"])
def test_query_vectors(corpus, vec):
    page = corpus.find(vec["find"])
    assert set(corpus.keys(page)) == set(vec["expect"]), page.pieces
    assert page.total == len(vec["expect"])
    if vec["expect"]:
        assert page.mode == vec["mode"]
    assert corpus.keys(corpus.find(vec["find"])) == corpus.keys(page)  # the order is stable


@pytest.mark.parametrize("group", VECTORS["equiv"], ids=lambda g: g[0])
def test_every_spelling_finds_every_spelling(store, group):
    pid = add_paper(store, 1, "卷")
    docs = {spelling: add_q(store, pid, i, f"如图，已知 {spelling} 且 y>0，求值。") for i, spelling in enumerate(group)}
    add_q(store, pid, 99, "完全不相干的另一道题目 pq")
    for q in group:
        page = store.search_questions(QuestionQuery(find=q, limit=100))
        assert {i.id for i in page.items} == set(docs.values()), (q, page.pieces)
        assert page.mode in ("fts", "scan")


def test_the_acceptance_pairs(store):
    pid = add_paper(store, 1, "卷")
    a = add_q(store, pid, 0, "当 x² 取最小值时")
    b = add_q(store, pid, 1, "数列 a₁ 与 a_{2}")
    for q, want in (("x^2", a), ("x^{2}", a), ("x²", a), ("a_1", b), ("a_{1}", b), ("a₁", b), ("a_2", b), ("a₂", b)):
        assert [i.id for i in store.search_questions(QuestionQuery(find=q)).items] == [want]


# ---------------------------------------------------------------- queries


def test_bigram_phrase_and_pieces(corpus):
    assert set(corpus.keys(corpus.find("二面角"))) == {"P1.3", "P2.4"}
    assert corpus.keys(corpus.find("二面角 正方体")) == ["P1.3"]
    assert corpus.find("二面角 不存在").total == 0
    page = corpus.find("二面角  正方体 ")
    assert page.pieces == ["二面角", "正方体"] and page.mode == "fts"
    # the words must be adjacent: 第二面，面角度 holds both bigrams but not the phrase
    assert "P4.3" not in corpus.keys(corpus.find("二面角"))
    assert "P4.3" in corpus.keys(corpus.find("二面 面角"))


def test_single_character_fallback(corpus):
    page = corpus.find("圆")
    assert page.mode == "scan" and page.pieces == ["圆"]
    assert corpus.keys(page) == ["P2.2", "P2.3", "P3.2"]  # by paper title, then number
    both = corpus.find("圆 半径")
    assert both.mode == "fts" and set(corpus.keys(both)) == {"P2.2", "P3.2"}
    assert corpus.keys(corpus.find("圆 椭")) == ["P2.3"]  # a lone character is an instr condition beside another
    assert corpus.find("圆", subject="physics").total == 1


def test_symbol_only_query(corpus):
    assert set(corpus.keys(corpus.find("≤"))) == {"P1.4", "P2.1"}
    assert corpus.find("≤").mode == "scan"
    # beside words, a symbol adds nothing the words do not
    assert set(corpus.keys(corpus.find("集合 ≤"))) == {"P2.1"}


def test_no_find_is_the_list(corpus):
    page = corpus.find(None)
    assert page.mode == "list" and page.pieces is None and page.total == 16
    assert [i.ord for i in page.items][:5] == [0, 1, 2, 3, 4]
    assert corpus.find("   ").mode == "list"
    assert corpus.find("\\left").mode == "list"  # normalises to nothing


def test_user_text_cannot_break_the_match_syntax(corpus):
    for evil in ('"', 'a" OR "b', "NEAR(a b)", "a*", "x:y", "-x", "(", ")", "AND", "OR NOT", "{}", "\\"):
        corpus.find(evil)  # must not raise


def test_filters(corpus):
    ids = corpus.ids
    assert corpus.find(subject="physics").total == 3
    assert corpus.find(subject="math", year_from=2024).total == 5
    assert corpus.find(year_from=2023, year_to=2024).total == 8
    assert corpus.find(exam="北京卷").total == 3
    assert corpus.find(qtype="choice").total == 4
    assert corpus.find(has_figure=True).total == 3 and corpus.find(has_figure=False).total == 13
    assert corpus.find(answer_known=True).total == 3
    assert corpus.find(paper=corpus.papers["P2"]).total == 5
    assert corpus.find("二面角", has_figure=True).total == 2
    assert corpus.keys(corpus.find("二面角", has_figure=True, answer_known=True)) == ["P2.4"]
    assert corpus.keys(corpus.find("二面角", year_to=2024, subject="math")) == ["P2.4"]
    assert corpus.find("二面角", subject="physics").total == 0
    assert corpus.keys(corpus.find("圆", qtype="blank")) == ["P2.2"]  # scan + filter
    sql(corpus.store, "UPDATE questions SET prep = 'ready' WHERE id = ?", ids["P1.3"])
    assert corpus.keys(corpus.find("二面角", prep="ready")) == ["P1.3"]
    assert corpus.find(prep="ready").total == 1


def test_topic_filter_and_topic_text(corpus, monkeypatch):
    monkeypatch.setattr(search, "_topic_cache", {"math.solid": ["立体几何"], "math.solid.dihedral": ["二面角", "二面角的大小"],
                                                 "math.func": ["函数"], "math.func.mono": ["单调性", "增减性"]})
    s, ids = corpus.store, corpus.ids
    sql(s, "INSERT INTO tags VALUES (?, 'math.solid.dihedral', 'rule', 0.9)", ids["P1.3"])
    sql(s, "INSERT INTO tags VALUES (?, 'math.solid.dihedral', 'rule', 0.8)", ids["P2.4"])
    sql(s, "INSERT INTO tags VALUES (?, 'math.func.mono', 'rule', 0.7)", ids["P1.1"])
    sql(s, "INSERT INTO tags VALUES (?, 'math.solid', 'user', 1)", ids["P2.5"])
    assert set(corpus.keys(corpus.find(topic="math.solid"))) == {"P1.3", "P2.4", "P2.5"}  # a prefix takes the subtree
    assert corpus.keys(corpus.find(topic="math.solid.dihedral", subject="math", year_from=2025)) == ["P1.3"]
    assert corpus.find(topic="math.sol").total == 0  # a prefix of the id's text is not a prefix of the tree
    assert corpus.keys(corpus.find(topic="math.func")) == ["P1.1"]
    # the user takes a tag away: weight 0 hides the rule's tag and the question leaves the filter
    sql(s, "INSERT INTO tags VALUES (?, 'math.solid.dihedral', 'user', 0)", ids["P2.4"])
    assert set(corpus.keys(corpus.find(topic="math.solid"))) == {"P1.3", "P2.5"}
    page = corpus.find(subject="math", year_from=2025)
    got = {corpus.rev[i.id]: [t.name for t in i.topics] for i in page.items}
    assert got["P1.3"] == ["二面角"] and got["P1.1"] == ["单调性"] and got["P1.2"] == []
    # topic names are in the index once the hook has run
    assert corpus.find("立体几何").total == 0
    with s.db.connect() as conn:
        indexing.after_questions_changed(conn, list(ids.values()))
    assert set(corpus.keys(corpus.find("立体几何"))) == {"P1.3", "P2.5"}
    assert corpus.find("增减性").total == 1
    assert set(corpus.keys(corpus.find("二面角的大小"))) == {"P1.3"}  # the alias finds the tagged one, not the one whose tag the user removed


def test_ranking_and_ties(store):
    pid = add_paper(store, 1, "卷")
    long_ = "这是一道很长的题目，" + "无关内容填充。" * 30 + "最后问二面角。"
    a = add_q(store, pid, 0, long_)
    b = add_q(store, pid, 1, "二面角，二面角，二面角。")
    c = add_q(store, pid, 2, "求二面角")
    d = add_q(store, pid, 3, "求二面角")
    e = add_q(store, pid, 4, "二面角 大小")
    got = [i.id for i in store.search_questions(QuestionQuery(find="二面角")).items]
    assert sorted(got) == sorted([a, b, c, d, e])
    assert got.index(b) < got.index(c) < got.index(a) and got.index(b) < got.index(a)
    assert got.index(c) < got.index(d)  # equal text, equal score: paper and number decide
    assert got == [i.id for i in store.search_questions(QuestionQuery(find="二面角")).items]
    # sort by paper is plain paper order
    by_paper = [i.id for i in store.search_questions(QuestionQuery(find="二面角", sort="paper")).items]
    assert by_paper == [a, b, c, d, e]


def test_title_and_tags_weigh_less_than_the_body(store):
    pid1 = add_paper(store, 1, "二面角专题")
    pid2 = add_paper(store, 2, "杂卷")
    hit_src = add_q(store, pid1, 0, "无关的题目内容")
    hit_body = add_q(store, pid2, 0, "求二面角的大小")
    got = [i.id for i in store.search_questions(QuestionQuery(find="二面角")).items]
    assert got == [hit_body, hit_src]


# ---------------------------------------------------------------- highlights and excerpts


def test_highlights_are_on_the_original_characters(corpus):
    def marked(find, key):
        page = corpus.find(find)
        item = next(i for i in page.items if corpus.rev[i.id] == key)
        assert item.hl is not None
        return [item.excerpt[a:b] for a, b in item.hl]

    assert marked("二面角", "P1.3") == ["二面角"]
    assert marked("x^2", "P1.1") == ["x²"]
    assert marked("x²", "P2.2") == ["x²"]
    assert marked("a_1", "P2.5") == ["a₁"]
    assert marked("a_{1}", "P1.2") == ["a_1"]
    assert marked("≤", "P1.4") == ["\\leq"]
    assert marked("\\frac{1}{2}", "P2.3") == ["1/2"]
    assert marked("30°", "P2.4") == ["30°"]
    assert marked("单调 递增", "P1.1") == ["单调递增"]  # two pieces side by side are one mark
    assert marked("圆", "P2.2") == ["圆"]
    assert marked("ＰＨ", "P4.2") == ["pH"]
    assert marked("ch3cooh", "P4.2") == ["CH3COOH"]
    item = corpus.find("二面角 正方体").items[0]
    assert [item.excerpt[a:b] for a, b in item.hl] == ["正方体", "二面角"]
    assert corpus.find().items[0].hl is None  # no find, no hl


def test_excerpt_window(store):
    pid = add_paper(store, 1, "卷")
    text = "前文" * 100 + "设函数 f(x)=x²−2x，求二面角的大小。" + "后文" * 100
    qid = add_q(store, pid, 0, text)
    item = store.search_questions(QuestionQuery(find="二面角")).items[0]
    assert item.id == qid and len(item.excerpt) <= 120
    assert item.excerpt.startswith("…") and item.excerpt.endswith("…")
    assert [item.excerpt[a:b] for a, b in item.hl] == ["二面角"]
    item = store.search_questions(QuestionQuery(find="x^2")).items[0]
    assert [item.excerpt[a:b] for a, b in item.hl] == ["x²"]
    # the hit is at the very start: no leading ellipsis; short texts come whole
    q2 = add_q(store, pid, 1, "二面角" + "尾" * 300)
    first = next(i for i in store.search_questions(QuestionQuery(find="二面角", sort="paper")).items if i.id == q2)
    assert first.excerpt.startswith("二面角") and first.excerpt.endswith("…") and first.hl == [(0, 3)]
    # a match only in the paper title: the start of the question, nothing to mark
    pid2 = add_paper(store, 2, "立体几何专题卷")
    add_q(store, pid2, 0, "无关的题目内容")
    item = store.search_questions(QuestionQuery(find="立体几何")).items[0]
    assert item.excerpt == "无关的题目内容" and item.hl == []


def test_excerpt_of_a_hit_inside_the_options(store):
    pid = add_paper(store, 1, "卷")
    sq = SplitQuestion(key="q1", label="1", qtype="choice", text="下列说法正确的是\nA．二面角是两个平面所成的角\nB．甲\nC．乙\nD．丙",
                       regions=[], confidence=1.0)
    store.add_question(pid, 0, sq, None, 1)
    item = store.search_questions(QuestionQuery(find="二面角")).items[0]
    assert [item.excerpt[a:b] for a, b in item.hl] == ["二面角"]


# ---------------------------------------------------------------- paging


def test_keyset_paging_with_find(store):
    pids = [add_paper(store, n, f"卷{n}") for n in (1, 2, 3)]
    ids = [add_q(store, pid, i, f"第{i}题 求二面角") for pid in pids for i in range(7)]
    for sort in ("paper", "recent"):
        seen, cursor = [], None
        while True:
            page = store.search_questions(QuestionQuery(find="二面角", sort=sort, limit=4, cursor=cursor))
            assert page.total == 21 and page.mode == "fts" and not page.capped
            seen += [i.id for i in page.items]
            cursor = page.next_cursor
            if cursor is None:
                break
        assert len(seen) == 21 == len(set(seen)) and set(seen) == set(ids)
    assert set(seen[:7]) <= set(ids)


def test_recent_orders_by_update_time_then_paper(store):
    p1, p2 = add_paper(store, 1, "甲"), add_paper(store, 2, "乙")
    a, b, c = add_q(store, p1, 0, "题 一"), add_q(store, p2, 0, "题 二"), add_q(store, p2, 1, "题 三")
    sql(store, "UPDATE questions SET updated_at = 100 WHERE id IN (?, ?)", a, b)
    sql(store, "UPDATE questions SET updated_at = 200 WHERE id = ?", c)
    got = [i.id for i in store.search_questions(QuestionQuery(sort="recent")).items]
    assert got == [c, a, b]
    page1 = store.search_questions(QuestionQuery(sort="recent", limit=2))
    page2 = store.search_questions(QuestionQuery(sort="recent", limit=2, cursor=page1.next_cursor))
    assert [i.id for i in page1.items] + [i.id for i in page2.items] == got and page2.next_cursor is None


def test_relevance_offset_paging_and_the_cap(store):
    pid = add_paper(store, 1, "卷")
    with store.db.connect() as conn:
        for i in range(1100):
            conn.execute("INSERT INTO questions (paper_id, ord, label, qtype, text, created_at, updated_at) "
                         "VALUES (?, ?, ?, 'answer', ?, 1, 1)", (pid, i, str(i + 1), f"求二面角 编号{i}"))
        indexing.after_questions_changed(conn, [r[0] for r in conn.execute("SELECT id FROM questions")])
    seen, cursor, pages = [], None, 0
    while True:
        page = store.search_questions(QuestionQuery(find="二面角", limit=100, cursor=cursor))
        pages += 1
        assert page.total == 1100 and page.mode == "fts"
        seen += [i.id for i in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
        assert not page.capped
    assert pages == 10 and len(seen) == 1000 == len(set(seen)) and page.capped
    assert seen == sorted(seen)  # equal scores: paper and number
    assert store.search_questions(QuestionQuery(find="二面角", limit=7, cursor=page.next_cursor)).capped is False
    small = store.search_questions(QuestionQuery(find="二面角 编号5", limit=100))
    assert small.total == 1 and not small.capped and small.next_cursor is None  # 编号50 … are other words


def test_bad_cursors(corpus):
    for bad in ("zzz", "bm90IGpzb24", "W10", "WyJ4Il0"):
        for kw in ({"find": "二面角"}, {"sort": "paper"}, {"sort": "recent"}, {"find": "圆"}):
            with pytest.raises(ValueError):
                corpus.store.search_questions(QuestionQuery(cursor=bad, **kw))


# ---------------------------------------------------------------- the index itself


def test_rows_left_by_a_cascade_never_show(corpus):
    s = corpus.store
    # a stray row, as if a paper had been deleted without the hook: its id belongs to no question
    with s.db.connect() as conn:
        conn.execute("INSERT INTO qfts (rowid, body, tags, src) VALUES (9999, '二面 面角', '', '')")
        stray = search.fts_check(conn)
    assert stray["stray"] == 1 and stray["missing"] == 0
    assert corpus.find("二面角").total == 2
    # deleting a paper through the store takes its rows with it
    s.delete_paper(corpus.papers["P2"])
    assert corpus.keys(corpus.find("二面角")) == ["P1.3"]
    # and a raw cascade (no hook) leaves strays that still do not show
    with s.db.connect() as conn:
        conn.execute("DELETE FROM papers WHERE id = ?", (corpus.papers["P1"],))
        assert search.fts_check(conn)["stray"] >= 5
    assert corpus.find("二面角").total == 0 and corpus.find("单调递增").total == 0


def test_reindex_swaps_the_table_and_repairs(corpus):
    s = corpus.store
    before = {v["find"]: set(corpus.keys(corpus.find(v["find"]))) for v in VECTORS["queries"]}
    with s.db.connect() as conn:
        conn.execute("DELETE FROM qfts WHERE rowid IN (SELECT id FROM questions WHERE ord = 0)")
        conn.execute("INSERT INTO qfts (rowid, body, tags, src) VALUES (777, 'x', '', '')")
        assert search.fts_check(conn) == {"indexed": 13, "questions": 16, "stray": 1, "missing": 4}
    assert set(corpus.keys(corpus.find("单调递增"))) == {"P1.5"}
    with s.db.connect() as conn:
        assert search.reindex(conn) == 16
    with s.db.connect() as conn:
        assert search.fts_check(conn) == {"indexed": 16, "questions": 16, "stray": 0, "missing": 0}
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'qfts%'")}
        assert "qfts_new" not in names and "qfts" in names
    after = {v["find"]: set(corpus.keys(corpus.find(v["find"]))) for v in VECTORS["queries"]}
    assert after == before
    with s.db.connect() as conn:  # the table still takes writes after the rename
        indexing.after_questions_changed(conn, [corpus.ids["P1.1"]])
    assert corpus.find("单调递增").total == 2


def test_reindex_is_one_transaction(corpus):
    s = corpus.store
    with pytest.raises(RuntimeError):
        with s.db.connect() as conn:
            search.reindex(conn)
            raise RuntimeError("the rest of the transaction failed")
    with s.db.connect() as conn:
        assert {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'qfts%'")} >= {"qfts"}
        assert "qfts_new" not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert search.fts_check(conn)["indexed"] == 16
    assert corpus.find("二面角").total == 2


def test_a_reader_keeps_the_old_index_while_it_rebuilds(corpus):
    s = corpus.store
    reader = sqlite3.connect(s.db.path)
    try:
        writer = sqlite3.connect(s.db.path, isolation_level=None)
        writer.row_factory = sqlite3.Row
        writer.execute("BEGIN IMMEDIATE")
        search.reindex(writer)
        n = reader.execute("SELECT COUNT(*) FROM qfts_docsize").fetchone()[0]
        assert n == 16  # the old table, still whole
        writer.execute("COMMIT")
        writer.close()
        assert reader.execute("SELECT COUNT(*) FROM qfts_docsize").fetchone()[0] == 16
    finally:
        reader.close()


def test_a_library_without_an_index_builds_one_on_first_open(corpus):
    s = corpus.store
    with s.db.connect() as conn:
        conn.execute("DELETE FROM qfts")  # what a v0.9a library looks like after migration 0002
        assert not search.has_rows(conn)
        assert search.ensure_index(conn) is True
    assert corpus.find("二面角").total == 2
    with s.db.connect() as conn:
        assert search.ensure_index(conn) is False  # not again
    empty = LibraryStore(LibraryDB(s.db.path.parent / "other.db"))
    with empty.db.connect() as conn:
        assert search.ensure_index(conn) is False  # nothing to index


# ---------------------------------------------------------------- the hook


def test_questions_are_indexed_when_they_are_added_changed_and_deleted(store):
    pid = add_paper(store, 1, "卷")
    qid = add_q(store, pid, 0, "求二面角")
    page = store.search_questions(QuestionQuery(find="二面角"))
    assert [i.id for i in page.items] == [qid]
    store.set_question_text(qid, "求椭圆的离心率")
    assert store.search_questions(QuestionQuery(find="二面角")).total == 0
    assert store.search_questions(QuestionQuery(find="离心率")).total == 1
    store.patch_paper(pid, __import__("contracts.library", fromlist=["PaperPatch"]).PaperPatch(title="压轴题汇编"))
    assert store.search_questions(QuestionQuery(find="压轴题")).total == 1  # the title is in the index
    store.set_paper(pid, subject="math", year=2021, exam="北京卷")
    assert [store.search_questions(QuestionQuery(find=f)).total for f in ("北京卷", "2021", "数学")] == [1, 1, 1]
    store.delete_paper(pid)
    assert store.search_questions(QuestionQuery(find="离心率")).total == 0
    with store.db.connect() as conn:
        assert search.fts_check(conn)["stray"] == 0


def test_answers_are_never_indexed(store):
    pid = add_paper(store, 1, "卷")
    from contracts.library import SplitAnswer

    q = SplitQuestion(key="q1", label="1", qtype="answer", text="求函数的最小值", regions=[], confidence=1.0,
                      answer=SplitAnswer(text="答案是秘密的数字七", source="inline", lines=[]))
    store.add_question(pid, 0, q, None, 1)
    assert store.search_questions(QuestionQuery(find="最小值")).total == 1
    assert store.search_questions(QuestionQuery(find="秘密")).total == 0


def test_optional_steps_run_after_the_index_with_live_ids_only(store, monkeypatch):
    calls = []
    monkeypatch.setattr(indexing, "STEPS", ("meta", "tags", "dedup"))
    for name in indexing.STEPS:
        mod = types.ModuleType(f"tutor.library.{name}")
        mod.apply = lambda conn, ids, _n=name: calls.append((_n, list(ids)))
        monkeypatch.setitem(sys.modules, f"tutor.library.{name}", mod)
    pid = add_paper(store, 1, "卷")
    qid = add_q(store, pid, 0, "求二面角")
    assert calls == [("meta", [qid]), ("tags", [qid]), ("dedup", [qid])]
    calls.clear()
    with store.db.connect() as conn:
        indexing.after_questions_changed(conn, [qid, 12345])  # 12345 does not exist
    assert calls == [("meta", [qid]), ("tags", [qid]), ("dedup", [qid])]
    calls.clear()
    store.delete_paper(pid)
    assert calls == []  # nothing left to derive from


def test_a_broken_or_absent_step_does_not_stop_the_write(store, monkeypatch, caplog):
    boom = types.ModuleType("tutor.library.meta")

    def apply(conn, ids):
        raise ValueError("secret question text")

    boom.apply = apply
    monkeypatch.setattr(indexing, "STEPS", ("meta", "tags", "dedup"))
    monkeypatch.setitem(sys.modules, "tutor.library.meta", boom)
    noapply = types.ModuleType("tutor.library.tags")
    monkeypatch.setitem(sys.modules, "tutor.library.tags", noapply)  # imports fine, has no apply
    monkeypatch.setitem(sys.modules, "tutor.library.dedup", None)  # import raises ImportError
    pid = add_paper(store, 1, "卷")
    with caplog.at_level("DEBUG"):
        qid = add_q(store, pid, 0, "求二面角")
    assert [i.id for i in store.search_questions(QuestionQuery(find="二面角")).items] == [qid]
    assert "secret" not in caplog.text and "ValueError" in caplog.text


def test_the_second_pass_picks_up_what_a_step_wrote(store, monkeypatch):
    """A step that adds a tag makes the question findable by the topic's name straight away."""
    monkeypatch.setattr(indexing, "STEPS", ("tags",))
    monkeypatch.setattr(search, "_topic_cache", {"math.solid.dihedral": ["二面角"], "math.solid": ["立体几何"]})
    mod = types.ModuleType("tutor.library.tags")

    def apply(conn, ids):
        for i in ids:
            conn.execute("INSERT OR IGNORE INTO tags VALUES (?, 'math.solid.dihedral', 'rule', 1)", (i,))

    mod.apply = apply
    monkeypatch.setitem(sys.modules, "tutor.library.tags", mod)
    pid = add_paper(store, 1, "卷")
    qid = add_q(store, pid, 0, "无关的文字")
    assert [i.id for i in store.search_questions(QuestionQuery(find="立体几何")).items] == [qid]


def test_log_lines_hold_no_question_text(store, caplog):
    with caplog.at_level("DEBUG"):
        pid = add_paper(store, 1, "机密卷名")
        add_q(store, pid, 0, "机密题目文字 二面角")
        store.search_questions(QuestionQuery(find="机密题目"))
        store.search_questions(QuestionQuery(find="圆"))
    assert "机密" not in caplog.text and "二面角" not in caplog.text


# ---------------------------------------------------------------- the route


@pytest.fixture
def client(lib_settings, fake_ingest_cls, data_dir):
    from tutor.app import create_app
    from tutor.modelport import ReplayModel
    from tutor.prep.materials import MaterialSource
    from tutor.prep.pipeline import PrepDeps
    from tutor.tts import SilentTts

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    root = repo_root()
    materials = MaterialSource("http://ingest.test", root / "fixtures" / "golden",
                               client=httpx.AsyncClient(transport=httpx.MockTransport(down)))
    deps = PrepDeps(model=ReplayModel(root / "fixtures" / "scripts", root / "fixtures" / "problems"), toolchain=None,
                    tts=SilentTts(), materials=materials, lessons_dir=lib_settings.lessons_dir)
    app = create_app(lib_settings, lambda: deps, ingest=fake_ingest_cls(data_dir).client())
    with TestClient(app) as c:
        c.app = app
        yield c


def test_route(client):
    lib = client.app.state.library
    pid = add_paper(lib.store, 1, "2025 新课标Ⅰ卷 数学", subject="math", year=2025, exam="新课标Ⅰ卷")
    for i, text in enumerate(["求函数 f(x)=x²−2x 的单调递增区间", "求二面角的大小", "圆的方程 x²+y²=1"]):
        add_q(lib.store, pid, i, text)
    page = QuestionPage.model_validate(client.get("/api/library/questions", params={"find": "x^2", "subject": "math"}).json())
    assert page.mode == "fts" and page.total == 2 and page.pieces == ["x^2"]
    assert page.items[0].paper_name == "2025 新课标Ⅰ卷 数学" and page.items[0].hl
    raw = client.get("/api/library/questions", params={"find": "二面角", "year_from": 2025, "year_to": 2025,
                                                       "has_figure": "false", "qtype": "answer", "sort": "paper",
                                                       "limit": 10}).json()
    assert raw["total"] == 1 and raw["mode"] == "fts" and raw["capped"] is False
    assert raw["items"][0]["hl"] == [[1, 4]] and raw["items"][0]["similar"] == 0 and raw["items"][0]["topics"] == []
    assert raw["items"][0]["difficulty_set"] is False
    plain = client.get("/api/library/questions", params={"paper": pid}).json()
    assert plain["mode"] == "list" and "pieces" not in plain and plain["total"] == 3
    assert "paper_name" not in plain["items"][0] and "hl" not in plain["items"][0]
    assert client.get("/api/library/questions", params={"cursor": "zzz"}).status_code == 422
    assert client.get("/api/library/questions", params={"limit": 0}).status_code == 422
    assert client.get("/api/library/questions", params={"subject": "nonsense"}).status_code == 422
    assert client.get("/api/library/questions", params={"year_from": "x"}).status_code == 422


def test_a_library_that_predates_the_index_is_indexed_on_startup(lib_settings, fake_ingest_cls, data_dir, tmp_path):
    from tutor.library.api import LibraryService

    db = LibraryDB(data_dir / "library.db")
    store = LibraryStore(db)
    pid = add_paper(store, 1, "卷")
    add_q(store, pid, 0, "求二面角")
    with db.connect() as conn:
        conn.execute("DELETE FROM qfts")
    svc = LibraryService(data_dir, None, None, None)
    assert svc.ensure_search_index() is True
    assert svc.store.search_questions(QuestionQuery(find="二面角")).total == 1
    assert svc.ensure_search_index() is False


# ---------------------------------------------------------------- speed


HAN = [chr(c) for c in range(0x4e00, 0x4e00 + 900)]
FORMULA_TEMPLATES = ["f(x)=x²−{a}x+{b}", "a_{{n+1}}={a}a_n+{b}", "x≤{a}", "\\frac{{{a}}}{{{b}}}", "{a}0°", "y=sin {a}x", "A₁B₁C₁D₁",
                     "x^2+y^2={a}", "∠ABC={a}0°", "S_n={a}n+{b}", "|a|={a}", "log_2 {b}"]
PUNCT = ["，", "。", "；", "（", "）", "、", "！", "：", "\n"]


def synth(n: int, seed: int = 7):
    """``n`` questions of about 250 characters: words drawn Zipf-like from 4000 made-up words (some very common), a few
    formulas and full-width punctuation, over n/10 papers with a subject, year and exam each."""
    rnd = random.Random(seed)
    vocab = ["".join(rnd.choice(HAN[:600]) for _ in range(rnd.choice((2, 2, 3, 4)))) for _ in range(4000)]
    weights = [1 / (i + 5) for i in range(len(vocab))]
    papers = [(f"pp{k + 1:012x}", f"{2010 + k % 16} 考卷{k}", rnd.choice(["math", "physics", "chem", "bio"]), 2010 + k % 16,
               rnd.choice(["新课标Ⅰ卷", "全国甲卷", "北京卷", None])) for k in range(n // 10)]
    rows = []
    for i in range(n):
        words = rnd.choices(vocab, weights, k=rnd.randint(40, 80))
        parts = []
        for w in words:
            parts.append(w)
            r = rnd.random()
            if r < 0.12:
                parts.append(rnd.choice(PUNCT))
            elif r < 0.13:
                parts.append(" " + rnd.choice(FORMULA_TEMPLATES).format(a=rnd.randint(2, 9), b=rnd.randint(1, 9)) + " ")
        pid = papers[i // 10]
        rows.append((pid[0], i % 10, "".join(parts), rnd.choice(["choice", "blank", "answer"]), rnd.random() < 0.2))
    return vocab, weights, papers, rows


def test_fifty_thousand_questions(tmp_path, capsys):
    n = int(os.environ.get("LT_SEARCH_PERF_N", "50000"))
    vocab, weights, papers, rows = synth(n)
    db = LibraryDB(tmp_path / "library.db")
    db.ensure()
    now = time.time()
    with db.connect() as conn:
        conn.executemany("INSERT INTO papers (id, title, source, subject, year, exam, status, created_at, updated_at) "
                         "VALUES (?, ?, 'upload', ?, ?, ?, 'ready', ?, ?)", [(*p, now, now) for p in papers])
        conn.executemany("INSERT INTO questions (paper_id, ord, label, qtype, text, has_figure, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(r[0], r[1], str(r[1] + 1), r[3], r[2], int(r[4]), now, now)
                                                             for r in rows])
    t0 = time.perf_counter()
    with db.connect() as conn:
        assert search.reindex(conn) == n
    build = time.perf_counter() - t0
    store = LibraryStore(db)
    rnd = random.Random(3)
    queries: list[tuple[str, QuestionQuery]] = []
    for k in range(500):
        w = rnd.choices(vocab[50:], weights[50:], k=2)  # topical words: the 50 commonest are the 「的」 of this corpus
        kind = k % 8
        kw: dict = {"limit": 50}
        if kind in (1, 5):
            kw.update(subject=rnd.choice(["math", "physics"]), year_from=2012, year_to=2022)
        if kind in (2, 6):
            kw.update(qtype="answer", has_figure=bool(k % 2))
        if kind == 3:
            kw["exam"] = "北京卷"
        find = {0: w[0], 1: w[0], 2: f"{w[0]} {w[1]}", 3: w[0], 4: "x^2", 5: f"{w[0]} {w[1]}", 6: w[0], 7: "x≤2"}[kind]
        label = "words"
        if k % 50 == 24:  # one of the few most common words: matches most of the library
            find, label = vocab[rnd.randrange(10)], "common word"
        elif k % 50 == 49:  # one lone character: reads every text
            find, label = w[0][0], "lone character"
        queries.append((label, QuestionQuery(find=find, **kw)))
    times: dict[str, list[float]] = {}
    for label, q in queries:
        t = time.perf_counter()
        page = store.search_questions(q)
        times.setdefault(label, []).append((time.perf_counter() - t) * 1000)
        assert page.total >= len(page.items)
    every = sorted(x for v in times.values() for x in v)
    p50, p95, p99, worst = every[len(every) // 2], every[int(len(every) * 0.95)], every[int(len(every) * 0.99)], every[-1]
    with capsys.disabled():
        print(f"\nsearch perf n={n}: index build {build:.1f}s; {len(every)} queries (filters and excerpts included) "
              f"p50 {p50:.1f} ms, p95 {p95:.1f} ms, p99 {p99:.1f} ms, max {worst:.1f} ms")
        for label, v in times.items():
            v.sort()
            print(f"  {label:15s} n={len(v):3d} p50 {v[len(v) // 2]:6.1f} ms  max {v[-1]:6.1f} ms")
    if n >= 50000:
        assert build <= 30
        assert p95 <= 50
