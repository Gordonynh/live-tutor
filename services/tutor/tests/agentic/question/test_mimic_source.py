# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/agents/question/test_mimic_source.py, DeepTutor 1.6.15. The coercion cases kept (coding → written);
# the parsed-paper cases rewritten against library rows (``templates_from_library``); the MinerU upload case cut.
from __future__ import annotations

import time
from pathlib import Path

import pytest

from tutor.agentic.agents.question.mimic_source import (
    _coerce_difficulty,
    _coerce_question_type,
    templates_from_library,
)


def test_coerce_question_type_maps_to_canonical_taxonomy() -> None:
    assert _coerce_question_type("CHOICE") == "choice"
    assert _coerce_question_type("true_false") == "true_false"
    assert _coerce_question_type("fill_in_blank") == "fill_in_blank"
    # live-tutor: no coding questions; anything off-taxonomy degrades to a free-text written question.
    assert _coerce_question_type("coding") == "written"
    assert _coerce_question_type("nonsense") == "written"
    assert _coerce_question_type(None) == "written"
    assert _coerce_question_type("") == "written"


def test_coerce_difficulty_validates_levels() -> None:
    assert _coerce_difficulty("Hard") == "hard"
    assert _coerce_difficulty("easy") == "easy"
    assert _coerce_difficulty("") == "medium"
    assert _coerce_difficulty("trivial") == "medium"
    assert _coerce_difficulty(None) == "medium"


def _library(tmp_path: Path):
    """A library.db with one paper; rows written directly (the import pipeline is not under test)."""
    from tutor.library.db import LibraryDB

    db = LibraryDB(tmp_path / "library.db")
    now = time.time()
    with db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES ('p1', '样卷', 'upload', 'ready', ?, ?)", (now, now))
        rows = [
            # (ord, qtype, text, has_figure, difficulty_set, difficulty_est)
            (1, "choice", "已知等差数列 a_3=5, a_7=13，则 S_9 = ？", 0, None, 1),
            (2, "answer", "如图，求三角形 ABC 的面积。", 1, None, 2),
            (3, "weird", "证明：等比数列的前 n 项和公式。", 0, 3, 1),
            (4, "blank", "函数 f(x)=x^2 的最小值是____。", 0, None, None),
            (5, "judge", "命题：所有等差数列都是等比数列。", 0, None, None),
        ]
        for ord_, qtype, text, fig, dset, dest in rows:
            conn.execute("INSERT INTO questions (paper_id, ord, qtype, text, has_figure, difficulty_set,"
                         " difficulty_est, created_at, updated_at) VALUES ('p1', ?, ?, ?, ?, ?, ?, ?, ?)",
                         (ord_, qtype, text, fig, dset, dest, now, now))
        ids = [r["id"] for r in conn.execute("SELECT id FROM questions ORDER BY ord")]
        for label, body in zip("ABCD", ("45", "63", "81", "99")):
            conn.execute("INSERT INTO question_opts (question_id, label, text) VALUES (?, ?, ?)", (ids[0], label, body))
        conn.execute("INSERT INTO answers (question_id, text, source) VALUES (?, 'C', 'key_section')", (ids[0],))
    return db, ids


def test_templates_from_library_maps_type_difficulty_and_answer(tmp_path: Path) -> None:
    db, ids = _library(tmp_path)

    templates, trace = templates_from_library(db, paper_id="p1", max_questions=10)

    assert [t.reference_id for t in templates] == [ids[0], ids[2], ids[3], ids[4]]  # the figure question skipped
    first, second, third, fourth = templates
    assert first.question_type == "choice"
    assert first.difficulty == "easy"
    assert first.reference_answer == "C"
    assert first.source == "mimic"
    assert first.reference_question.startswith("已知等差数列")
    assert "C. 81" in first.reference_question  # options travel with the stem
    # Off-taxonomy values fall back to safe defaults; the user's difficulty wins over the estimate.
    assert second.question_type == "written"
    assert second.difficulty == "hard"
    assert second.reference_answer is None
    assert third.question_type == "fill_in_blank" and third.difficulty == "medium"
    assert fourth.question_type == "true_false"
    assert [t.question_id for t in templates] == ["q_1", "q_2", "q_3", "q_4"]
    assert trace == {"template_count": 4, "skipped_figures": 1, "missing": 0}


def test_templates_from_library_respects_max_questions_and_id_order(tmp_path: Path) -> None:
    db, ids = _library(tmp_path)

    templates, _ = templates_from_library(db, paper_id="p1", max_questions=2)
    assert len(templates) == 2

    templates, trace = templates_from_library(db, question_ids=[ids[4], 999_999, ids[1], ids[0]])
    assert [t.reference_id for t in templates] == [ids[4], ids[0]]
    assert trace["missing"] == 1 and trace["skipped_figures"] == 1

    assert templates_from_library(db) == ([], {"template_count": 0, "skipped_figures": 0, "missing": 0})


@pytest.mark.parametrize("qtype,expected", [("multi", "choice"), ("other", "written"), ("answer", "written")])
def test_library_type_map_covers_the_library_types(qtype: str, expected: str) -> None:
    from tutor.agentic.agents.question.mimic_source import LIBRARY_TYPE_MAP

    assert _coerce_question_type(LIBRARY_TYPE_MAP[qtype]) == expected
