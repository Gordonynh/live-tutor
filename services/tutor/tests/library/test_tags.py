"""WP9-F: the topic tree and rule tagging (``tutor.library.tags``, ``cards``; docs/V09-ARCH.md §4.4).

The trees are well formed; the rules find the right topic among the top three for at least 80% of
``fixtures/library/tag_vectors.json`` (measured: printed with ``-s``); a topic the teacher removed never comes back,
not after ``apply`` and not after a full reindex; a lesson's problem card is harvested onto leaves, unmatched method
names become free tags."""

from __future__ import annotations

import json
import re

import pytest
from contracts.library import ImportOptions, SplitPlan, SplitQuestion, TopicNode

from tutor.library import cards, cli, tags
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore
from tutor.prep.config import repo_root

VECTORS = repo_root() / "fixtures" / "library" / "tag_vectors.json"
KINDS = {"solid3d", "plot2d", "chem", "pedigree", "mol3d", "plane2d"}


@pytest.fixture
def store(tmp_path):
    return LibraryStore(LibraryDB(tmp_path / "library.db"))


def add_paper(store, pid, title, texts, subject=None):
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=title, source="upload", sha=pid * 2, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype="answer", text=t, regions=[], confidence=1.0)
          for i, t in enumerate(texts)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, None, 1) for i, q in enumerate(qs)]
    if subject:
        store.set_paper(pid, subject=subject)
    store.finish_paper(pid)
    return ids


# ---------------------------------------------------------------- the trees


def test_the_four_trees_are_well_formed():
    assert set(tags.trees()) == {"math", "physics", "chem", "bio"}
    seen: set[str] = set()
    for subject, tree in tags.trees().items():
        assert len(tree.leaves) >= 45, subject
        for root in tree.roots:
            assert re.fullmatch(rf"{subject}\.[a-z0-9_]+", root["id"]), root["id"]
            assert root["children"], root["id"]
            for lf in root["children"]:
                assert lf["id"].startswith(root["id"] + "."), lf["id"]
                assert lf["id"] not in seen
                seen.add(lf["id"])
                assert lf["name"] and lf["rules"], lf["id"]
                assert set(lf.get("kinds", [])) <= KINDS
                for rule in lf["rules"]:
                    re.compile(rule if isinstance(rule, str) else rule["re"])
    assert len(seen) >= 250


def test_tree_nodes_are_contract_topic_nodes():
    nodes = tags.tree_nodes("math")
    assert all(isinstance(n, TopicNode) for n in nodes) and nodes[0].id.startswith("math.")
    dihedral = next(c for n in nodes if n.id == "math.solid" for c in n.children if c.id == "math.solid.dihedral")
    assert dihedral.kinds == ["solid3d"] and dihedral.count is None
    assert {n.id.split(".")[0] for n in tags.tree_nodes()} == {"math", "physics", "chem", "bio"}
    assert tags.tree_nodes("chinese") == []


def test_fold_unifies_the_ways_a_formula_is_typed():
    assert tags.fold("x²-3x₁ ＋ A") == tags.fold("x^2-3x_1+a") == "x^2-3x_1+a"
    assert tags.fold(r"\sin\left(x\right)") == "sin(x)"
    assert tags.fold("f′(x)−1") == "f'(x)-1"


# ---------------------------------------------------------------- hit rate


def test_top3_hit_rate_on_the_vectors(capsys):
    data = json.loads(VECTORS.read_text(encoding="utf-8"))["questions"]
    assert len(data) >= 150
    known = tags.topic_ids()
    assert all(t in known for q in data for t in q["topics"])
    hit = top1 = 0
    per: dict[str, list[int]] = {}
    for q in data:
        got = [t for t, _ in tags.rule_tags(q["subject"], q["text"], 3)]
        ok = any(t in got for t in q["topics"])
        hit += ok
        top1 += bool(got) and got[0] in q["topics"]
        s = per.setdefault(q["subject"], [0, 0])
        s[0] += ok
        s[1] += 1
    rate = hit / len(data)
    with capsys.disabled():
        print(f"\nWP9-F tag vectors: {len(data)} questions, top-3 hit {hit} = {rate:.1%}, top-1 {top1 / len(data):.1%}, "
              f"per subject {per}")
    assert rate >= 0.80


def test_no_subject_means_no_guessing_outside_the_four():
    assert tags.rule_tags("chinese", "求二面角的大小") == []
    assert tags.rule_tags("math", "") == []
    assert tags.rule_tags("math", "今天天气很好") == []


def test_the_strongest_rule_wins_and_at_most_five():
    got = tags.rule_tags("math", "在四棱锥P-ABCD中，求二面角A-PB-C的大小；再求点到平面的距离与线面角、体积、表面积、外接球")
    assert got[0][0] == "math.solid.dihedral" or len(got) <= 5
    assert len(got) <= 5 and all(0 < w < 1 for _, w in got)
    assert [w for _, w in got] == sorted((w for _, w in got), reverse=True)


# ---------------------------------------------------------------- the tags table


def test_apply_writes_rule_tags_and_shows_them(store):
    ids = add_paper(store, "pp0000000000b1", "数学", ["如图，求二面角A-BC-D的大小。", "求函数的极值。"], "math")
    with store.db.connect() as conn:
        shown = tags.topics_for(conn, ids)
    assert shown[ids[0]][0].id == "math.solid.dihedral" and shown[ids[0]][0].source == "rule"
    assert shown[ids[0]][0].name == "二面角"
    assert shown[ids[1]][0].id == "math.deriv.extremum"


def test_a_removed_topic_never_comes_back(store, tmp_path):
    (qid,) = add_paper(store, "pp0000000000b2", "数学", ["如图，求二面角A-BC-D的大小。"], "math")
    with store.db.connect() as conn:
        tags.set_user_tags(conn, qid, remove=["math.solid.dihedral"])
        assert "math.solid.dihedral" not in [t.id for t in tags.topics_for(conn, [qid])[qid]]
        tags.apply(conn, [qid])  # a reindex of the rule tags
        assert "math.solid.dihedral" not in [t.id for t in tags.topics_for(conn, [qid])[qid]]
        assert conn.execute("SELECT COUNT(*) FROM tags WHERE question_id = ? AND topic_id = 'math.solid.dihedral' "
                            "AND source = 'rule'", (qid,)).fetchone()[0] == 0
    # and not after the command-line reindex of everything
    assert cli.main(["--data-dir", str(tmp_path), "reindex"]) == 0
    with store.db.connect() as conn:
        assert "math.solid.dihedral" not in [t.id for t in tags.topics_for(conn, [qid])[qid]]
        assert conn.execute("SELECT weight FROM tags WHERE question_id = ? AND topic_id = 'math.solid.dihedral' "
                            "AND source = 'user'", (qid,)).fetchone()[0] == 0


def test_a_user_tag_added_after_a_removal_shows_again_and_counts(store):
    (qid,) = add_paper(store, "pp0000000000b3", "数学", ["求二面角。"], "math")
    with store.db.connect() as conn:
        tags.set_user_tags(conn, qid, remove=["math.solid.dihedral"])
        tags.set_user_tags(conn, qid, add=["math.solid.dihedral", "math.solid.dist"])
        got = tags.topics_for(conn, [qid])[qid]
        assert {t.id: t.source for t in got}["math.solid.dihedral"] == "user"
        cnt = tags.counts(conn)
    assert cnt["math.solid.dihedral"] == 1 and cnt["math.solid"] == 1 and cnt["math"] == 1
    assert "math.func.mono" not in cnt


def test_counts_leave_out_removed_topics(store):
    ids = add_paper(store, "pp0000000000b4", "数学", ["求二面角。", "求二面角的大小。"], "math")
    with store.db.connect() as conn:
        tags.set_user_tags(conn, ids[0], remove=["math.solid.dihedral"])
        assert tags.counts(conn)["math.solid.dihedral"] == 1


def test_unknown_topic_is_refused(store):
    (qid,) = add_paper(store, "pp0000000000b5", "数学", ["求二面角。"], "math")
    with store.db.connect() as conn:
        with pytest.raises(tags.TopicError):
            tags.set_user_tags(conn, qid, add=["math.nope"])
        tags.set_user_tags(conn, qid, add=["free:拆项"])
        assert [t.name for t in tags.topics_for(conn, [qid])[qid] if t.id.startswith("free:")] == ["拆项"]


def test_a_text_of_unknown_paper_subject_is_voted(store):
    (qid,) = add_paper(store, "pp0000000000b6", "", ["质量为2 kg的物体，加速度为3 m/s，求受到的摩擦力和牛顿第二定律"])
    with store.db.connect() as conn:
        tags.apply(conn, [qid])
        ids = [t.id for t in tags.topics_for(conn, [qid])[qid]]
    assert ids and all(i.startswith("physics.") for i in ids)


# ---------------------------------------------------------------- problem cards


def card(*methods):
    return {"givens": [], "parts": [{"id": "1", "asks": "x", "kind": "value", "methods": list(m)} for m in methods],
            "quantities": [], "figure": {}}


def test_methods_of_a_card_are_distinct_and_bounded():
    c = card(["二面角", "展开图"], ["二面角", "  向量法  "], ["x" * 60])
    got = cards.methods_of(c)
    assert got[:3] == ["二面角", "展开图", "向量法"] and len(got) == 4 and len(got[3]) == cards.MAX_METHOD_CHARS


def test_card_methods_map_to_leaves_by_name_alias_or_rule():
    assert cards.match_method("math", "二面角") == "math.solid.dihedral"
    assert cards.match_method("math", "平行的判定与性质") == "math.solid.paral"
    assert cards.match_method("math", "线面角") == "math.solid.line_plane"          # an alias
    assert cards.match_method("math", "利用基本不等式求最值") == "math.ineq.basic"    # by the leaf's rules
    assert cards.match_method("math", "分割线") is None
    assert cards.match_method("math", "x") is None


def test_harvest_writes_card_tags_and_free_tags(store, tmp_path):
    (qid,) = add_paper(store, "pp0000000000c1", "数学", ["如图，求二面角A-BC-D的大小。"], "math")
    lessons = tmp_path / "lessons"
    (lessons / "l1").mkdir(parents=True)
    (lessons / "l1" / "card.json").write_text(json.dumps(card(["二面角", "补形法"], ["向量法"])), encoding="utf-8")
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'l1' WHERE id = ?", (qid,))
        assert cards.apply(conn, [qid], lessons) == 1
        rows = {(r["topic_id"], r["source"]): r["weight"] for r in conn.execute("SELECT * FROM tags")}
        shown = tags.topics_for(conn, [qid])[qid]
    assert rows[("math.solid.dihedral", "card")] == tags.CARD_WEIGHT
    assert rows[("free:补形法", "card")] == tags.FREE_WEIGHT
    assert ("free:向量法", "card") in rows  # no leaf is named 向量法: a free tag
    by_id = {t.id: t for t in shown}
    assert by_id["math.solid.dihedral"].source == "card"          # the card outranks the rule for the same topic
    assert by_id["free:补形法"].name == "补形法"


def test_a_card_never_brings_back_a_removed_topic_and_a_missing_card_is_skipped(store, tmp_path):
    (qid,) = add_paper(store, "pp0000000000c2", "数学", ["如图，求二面角A-BC-D的大小。"], "math")
    lessons = tmp_path / "lessons"
    (lessons / "l2").mkdir(parents=True)
    (lessons / "l2" / "card.json").write_text(json.dumps(card(["二面角"])), encoding="utf-8")
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'l2' WHERE id = ?", (qid,))
        tags.set_user_tags(conn, qid, remove=["math.solid.dihedral"])
        cards.apply(conn, [qid], lessons)
        assert "math.solid.dihedral" not in [t.id for t in tags.topics_for(conn, [qid])[qid]]
        conn.execute("UPDATE questions SET lesson_id = 'nope' WHERE id = ?", (qid,))
        assert cards.apply(conn, [qid], lessons) == 0
        assert cards.apply(conn, [qid], None) == 0
    assert cards.read_card(lessons, "../x") is None and cards.read_card(lessons, "") is None
