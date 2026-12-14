"""WP9-F: ``python -m tutor.library`` (``tutor.library.cli``): reindex, reindex --fts, reindex --check, stats."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from contracts.library import ImportOptions, SplitPlan, SplitQuestion

from tutor.library import cli, dedup, tags
from tutor.library.db import LibraryDB
from tutor.library.store import LibraryStore


@pytest.fixture
def data(tmp_path):
    return tmp_path


@pytest.fixture
def store(data):
    return LibraryStore(LibraryDB(data / "library.db"))


def add_paper(store, pid, title, texts):
    bid = store.new_batch(ImportOptions()).id
    store.create_paper(pid, title=title, source="upload", sha=pid * 2, files=[], items=[], bid=bid)
    qs = [SplitQuestion(key=f"q{i + 1}", label=str(i + 1), qtype="other", text=t, regions=[], confidence=1.0)
          for i, t in enumerate(texts)]
    store.save_split(SplitPlan(paper_id=pid, rev=1, author="rule", pages=[], sections=[], questions=qs))
    ids = [store.add_question(pid, i, q, None, 1) for i, q in enumerate(qs)]
    store.finish_paper(pid)
    return ids


def out(capsys) -> dict[str, str]:
    return dict(line.split(" ", 1) for line in capsys.readouterr().out.splitlines() if " " in line)


TEXTS = ["求二面角A-BC-D的大小。", "求函数f(x)=x^3-3x的极值。", "求二面角A-BC-D的大小。"]


def test_reindex_rebuilds_everything_derived(store, data, capsys):
    ids = add_paper(store, "pp0000000000f1", "2025 新课标Ⅰ卷 数学", TEXTS)
    with store.db.connect() as conn:  # wipe what the import derived: the reindex must bring it back
        conn.execute("DELETE FROM tags")
        conn.execute("DELETE FROM similar")
        conn.execute("DELETE FROM qband")
        conn.execute("UPDATE questions SET qkey = NULL, mh = NULL, difficulty_est = NULL")
        conn.execute("UPDATE papers SET subject = NULL, year = NULL, exam = NULL")
    capsys.readouterr()
    assert cli.main(["--data-dir", str(data), "reindex"]) == 0
    got = out(capsys)
    assert got["questions"] == "3" and got["tagged"] == "3" and got["same_pairs"] == "1" and got["fts_rows"] == "3"
    with store.db.connect() as conn:
        assert conn.execute("SELECT subject, year, exam FROM papers").fetchone()[:] == ("math", 2025, "新课标Ⅰ卷")
        assert conn.execute("SELECT COUNT(*) FROM questions WHERE qkey IS NULL OR mh IS NULL OR difficulty_est IS NULL"
                            ).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM qband").fetchone()[0] == 3 * dedup.BANDS
        shown = tags.topics_for(conn, ids)
    assert shown[ids[0]][0].id == "math.solid.dihedral" and shown[ids[1]][0].id == "math.deriv.extremum"
    assert cli.main(["--data-dir", str(data), "reindex", "--check"]) == 0  # and it ends consistent


def test_reindex_takes_card_tags_from_the_lessons_dir(store, data, capsys):
    (qid,) = add_paper(store, "pp0000000000f2", "数学", ["证明：对任意x，不等式成立。"])
    (data / "lessons" / "l7").mkdir(parents=True)
    (data / "lessons" / "l7" / "card.json").write_text(json.dumps(
        {"parts": [{"id": "1", "asks": "x", "kind": "proof", "methods": ["基本不等式", "拆项"]}]}), encoding="utf-8")
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'l7' WHERE id = ?", (qid,))
    assert cli.main(["--data-dir", str(data), "reindex"]) == 0
    assert out(capsys)["card_tagged"] == "1"
    with store.db.connect() as conn:
        assert {(r[0], r[1]) for r in conn.execute("SELECT topic_id, source FROM tags WHERE source = 'card'")} == {
            ("math.ineq.basic", "card"), ("free:拆项", "card")}


def test_check_reports_a_stray_index_row_and_a_missing_lesson(store, data, capsys):
    (qid,) = add_paper(store, "pp0000000000f3", "数学", ["求二面角。"])
    assert cli.main(["--data-dir", str(data), "reindex", "--check"]) == 0
    capsys.readouterr()
    with store.db.connect() as conn:
        conn.execute("INSERT INTO qfts (rowid, body, tags, src) VALUES (99999, 'x', 'y', 'z')")  # a row of a deleted question
        conn.execute("UPDATE questions SET lesson_id = 'gone' WHERE id = ?", (qid,))
    (data / "lessons").mkdir()
    assert cli.main(["--data-dir", str(data), "reindex", "--check"]) == 1
    got = out(capsys)
    assert got["qfts_stray"] == "1" and got["missing_lessons"] == "1" and got["qfts_missing"] == "0"
    assert cli.main(["--data-dir", str(data), "reindex", "--check"]) == 1  # --check never repairs
    assert cli.main(["--data-dir", str(data), "reindex", "--fts"]) == 0    # the index rebuild drops the stray row
    capsys.readouterr()
    cli.main(["--data-dir", str(data), "reindex", "--check"])
    assert out(capsys)["qfts_stray"] == "0"


def test_check_sees_an_index_that_was_never_built(store, data, capsys):
    add_paper(store, "pp0000000000f4", "数学", ["求二面角。"])
    with store.db.connect() as conn:
        conn.execute("DELETE FROM qfts")
    capsys.readouterr()
    assert cli.main(["--data-dir", str(data), "reindex", "--check"]) == 1
    assert out(capsys)["qfts_missing"] == "1"


def test_fts_only_touches_the_index(store, data, capsys):
    add_paper(store, "pp0000000000f5", "数学", TEXTS)
    with store.db.connect() as conn:
        before = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
        conn.execute("DELETE FROM qfts")
    capsys.readouterr()
    assert cli.main(["--data-dir", str(data), "reindex", "--fts"]) == 0
    assert out(capsys) == {"fts_rows": "3"}
    with store.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == before


def test_fts_without_the_search_module_is_a_clear_error(store, data, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_search", lambda: None)
    assert cli.main(["--data-dir", str(data), "reindex", "--fts"]) == 2
    assert "not available" in capsys.readouterr().err
    assert cli.main(["--data-dir", str(data), "reindex"]) == 0  # the rest still runs
    assert out(capsys)["fts_rows"] == "skipped"


def test_stats_prints_numbers_only(store, data, capsys):
    ids = add_paper(store, "pp0000000000f6", "数学 秘密标题", TEXTS)
    with store.db.connect() as conn:
        conn.execute("UPDATE questions SET lesson_id = 'l1', prep = 'ready' WHERE id = ?", (ids[0],))
        tags.set_user_tags(conn, ids[1], remove=["math.deriv.extremum"])
    capsys.readouterr()
    assert cli.main(["--data-dir", str(data), "stats"]) == 0
    text = capsys.readouterr().out
    assert "秘密标题" not in text and "二面角" not in text
    got = dict(line.split(" ", 1) for line in text.splitlines())
    assert got["papers"] == "1" and got["questions"] == "3" and got["lessons"] == "1"
    assert got["prep_ready"] == "1" and got["prep_none"] == "2" and got["tags_removed"] == "1"
    assert got["same_pairs"] == "1" and got["near_pairs"] == "0" and got["qband_rows"] == str(3 * dedup.BANDS)
    assert all(v.replace(".", "", 1).isdigit() for v in got.values())


def test_python_dash_m_runs(data):
    r = subprocess.run([sys.executable, "-m", "tutor.library", "--data-dir", str(data), "stats"], capture_output=True,
                        text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("papers 0")
