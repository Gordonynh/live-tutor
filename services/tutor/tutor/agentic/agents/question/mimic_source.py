# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/mimic_source.py, DeepTutor 1.6.15. The MinerU parse + LLM extraction path replaced
# by reading library questions (``templates_from_library``: question text with options, printed answer when known,
# type from ``questions.qtype``, difficulty from ``difficulty_set`` / ``difficulty_est``, questions with a figure
# skipped and counted); ``_coerce_*`` kept, without the coding type (docs/V14-ARCH.md §3.1, §5.1).
"""Library questions → QuizTemplate adapter for mimic mode.

Upstream parses an uploaded exam PDF (MinerU) and has a model extract its
questions. In live-tutor the questions are already in the library (v0.9's
import and split did that work, and questions the student typed into a chat
sit in the 「零散题目」 paper), so a mimic request names library questions or
a paper and this module turns them into templates for
:class:`QuestionPipeline`'s ``templates_override``.

This module is intentionally narrow: it ONLY converts library rows into a
list of :class:`QuizTemplate`. Streaming, prompt assembly, model calls and
result emission all stay in the pipeline / capability layers. It reads the
printed answer (``answers``) for the model side only (docs/V14-ARCH.md §12.3
item 7); it never reaches the page.
"""

from __future__ import annotations

import logging
from typing import Any

from tutor.agentic.agents.question.pipeline import (
    _TYPE_ALIASES,
    _VALID_DIFFICULTIES,
    _VALID_QUESTION_TYPES,
    QuizTemplate,
)

logger = logging.getLogger(__name__)


_DEFAULT_DIFFICULTY = "medium"
_DEFAULT_QUESTION_TYPE = "written"
_TOPIC_CLIP_CHARS = 240
#: docs/V14-ARCH.md §5.1: a paper gives at most its first 10 questions without a figure.
DEFAULT_MAX_QUESTIONS = 10

#: ``questions.qtype`` → the pipeline's taxonomy (multi-answer choice has no single-answer equivalent; it is
#: mimicked as a single-answer choice).
LIBRARY_TYPE_MAP: dict[str, str] = {
    "choice": "choice",
    "multi": "choice",
    "judge": "true_false",
    "blank": "fill_in_blank",
    "answer": "written",
    "other": "written",
}
_DIFFICULTY_LEVELS: dict[int, str] = {1: "easy", 2: "medium", 3: "hard"}


def _coerce_question_type(raw: object) -> str:
    """Map a per-question type onto the canonical taxonomy.

    Anything outside the canonical set degrades to ``written`` (a free-text
    answer), the safest catch-all for an unrecognized format."""
    value = str(raw or "").strip().lower()
    value = _TYPE_ALIASES.get(value, value)
    return value if value in _VALID_QUESTION_TYPES else _DEFAULT_QUESTION_TYPE


def _coerce_difficulty(raw: object) -> str:
    """Validate a per-question difficulty; default ``medium``."""
    value = str(raw or "").strip().lower()
    return value if value in _VALID_DIFFICULTIES else _DEFAULT_DIFFICULTY


def _level_name(set_: Any, est: Any) -> str:
    """The user's difficulty wins over the estimate (1..3 → easy / medium / hard)."""
    for value in (set_, est):
        if isinstance(value, int) and value in _DIFFICULTY_LEVELS:
            return _DIFFICULTY_LEVELS[value]
    return _DEFAULT_DIFFICULTY


def _reference_text(text: str, options: list[tuple[str, str]]) -> str:
    lines = [text.strip()]
    lines.extend(f"{label}. {body}" for label, body in options if (body or "").strip())
    return "\n".join(line for line in lines if line)


def templates_from_library(
    library: Any,
    *,
    question_ids: list[int] | None = None,
    paper_id: str | None = None,
    max_questions: int = DEFAULT_MAX_QUESTIONS,
) -> tuple[list[QuizTemplate], dict[str, Any]]:
    """Resolve library questions (``question_ids``, in that order) or a paper (``paper_id``, in paper order) into
    mimic-mode templates.

    ``library`` is anything with ``db.connect()`` (``LibraryService``) or ``connect()`` (``LibraryDB``).

    Returns ``(templates, trace)``; ``trace`` carries counts only: ``template_count``, ``skipped_figures``
    (questions with a figure are left out: this version does not mimic pictures) and ``missing`` (ids that are
    not in the library or have no text).
    """
    limit = max(1, int(max_questions or DEFAULT_MAX_QUESTIONS))
    db = getattr(library, "db", library)
    ids = [int(q) for q in (question_ids or []) if isinstance(q, int) or str(q).isdigit()]
    templates: list[QuizTemplate] = []
    skipped_figures = 0
    missing = 0
    with db.connect() as conn:
        if ids:
            marks = ",".join("?" * len(ids))
            found = {
                r["id"]: r
                for r in conn.execute(
                    "SELECT id, qtype, text, has_figure, difficulty_set, difficulty_est FROM questions"
                    f" WHERE id IN ({marks})",
                    ids,
                )
            }
            rows = []
            for qid in dict.fromkeys(ids):
                if qid in found:
                    rows.append(found[qid])
                else:
                    missing += 1
        elif paper_id:
            rows = conn.execute(
                "SELECT id, qtype, text, has_figure, difficulty_set, difficulty_est FROM questions"
                " WHERE paper_id = ? ORDER BY ord, id",
                (paper_id,),
            ).fetchall()
        else:
            rows = []

        for row in rows:
            if len(templates) >= limit:
                break
            text = str(row["text"] or "").strip()
            if not text:
                missing += 1
                continue
            if row["has_figure"]:
                skipped_figures += 1
                continue
            qid = int(row["id"])
            options = [
                (str(o["label"]), str(o["text"] or ""))
                for o in conn.execute(
                    "SELECT label, text FROM question_opts WHERE question_id = ? ORDER BY label", (qid,)
                )
            ]
            answer_row = conn.execute("SELECT text FROM answers WHERE question_id = ?", (qid,)).fetchone()
            reference = _reference_text(text, options)
            templates.append(
                QuizTemplate(
                    question_id=f"q_{len(templates) + 1}",
                    topic=text[:_TOPIC_CLIP_CHARS],
                    question_type=_coerce_question_type(LIBRARY_TYPE_MAP.get(str(row["qtype"] or ""), "")),
                    difficulty=_level_name(row["difficulty_set"], row["difficulty_est"]),
                    source="mimic",
                    reference_question=reference,
                    reference_answer=(str(answer_row["text"] or "").strip() or None) if answer_row else None,
                    reference_id=qid,
                )
            )

    trace = {
        "template_count": len(templates),
        "skipped_figures": skipped_figures,
        "missing": missing,
    }
    logger.info("mimic templates: %d (skipped figures %d, missing %d)", len(templates), skipped_figures, missing)
    return templates, trace


__all__ = ["DEFAULT_MAX_QUESTIONS", "LIBRARY_TYPE_MAP", "templates_from_library"]
