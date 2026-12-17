# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/question/history.py, DeepTutor 1.6.15. Reads the session's graded question cards in
# sessions.db (``practice`` / ``check`` card messages) instead of the notebook table; cap 12 (upstream 30); the
# ordering rule and the unanswered → None rule kept (docs/V14-ARCH.md §3.1).
"""Quiz history loader — surfaces prior quiz items in the same session.

Used by :class:`QuestionPipeline` so the Explore phase can articulate
which topics have already been tested, which the learner got wrong, and
how the next round should avoid duplication / optionally target weak
spots.

Single public entry point:

* :func:`load_session_quiz_history` — async, takes ``session_id`` and an
  upper bound, returns a chronological list of
  :class:`~tutor.agentic.agents.question.pipeline.QuizHistoryEntry`.

Source of truth: the session's card messages (``extra_json.card``) of kind
``practice`` (a generated question) or ``check`` (a chat check question).
Only **graded** cards count: their ``result`` already holds the answer the
student was shown, so nothing here reads ``secret_json``.

Fails closed: any error returns an empty list (so the pipeline simply
treats the session as if no quizzes had been asked before).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from tutor.agentic.agents.question.pipeline import QuizHistoryEntry

logger = logging.getLogger(__name__)

DEFAULT_MAX_ENTRIES = 12
#: Card kinds whose graded results count as quiz history.
HISTORY_CARD_KINDS: tuple[str, ...] = ("practice", "check")
_OUTCOME_CORRECT = {"right": True, "wrong": False}


def _resolve_store(store: Any) -> Any:
    """The ``AgentSessionStore`` (or a bare ``SessionStore``): given, else the bound tool environment's."""
    if store is not None:
        return store
    try:
        from tutor.agentic.tools.start_lesson import current_env

        env = current_env()
    except Exception:
        return None
    deps = getattr(env, "deps", None) if env is not None else None
    return getattr(deps, "agent", None) if deps is not None else None


def _connection(store: Any) -> Any:
    sessions = getattr(store, "sessions", store)
    return sessions.connection()


def _loads(raw: Any) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def load_session_quiz_history(
    session_id: str,
    *,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    store: Any = None,
) -> list[QuizHistoryEntry]:
    """Return prior graded quiz items for ``session_id`` in chronological order.

    "Chronological" means oldest-first in the returned list — the order
    matters for the LLM prompt (which reads top-to-bottom as "this is what
    we've covered so far"). The newest ``max_entries`` graded cards are kept.

    A result whose outcome is neither right nor wrong (``partial`` /
    ``unclear``), or a card without a learner answer, surfaces
    ``is_correct=None`` so the explore prompt renders "unknown" instead of a
    misleading "incorrect".
    """
    if not session_id or max_entries <= 0:
        return []
    store = _resolve_store(store)
    if store is None:
        return []
    marks = ",".join("?" * len(HISTORY_CARD_KINDS))
    try:
        with _connection(store) as conn:
            rows = conn.execute(
                f"SELECT id, kind, extra_json, created_at FROM messages WHERE session_id = ? AND kind IN ({marks})"
                " ORDER BY created_at DESC, id DESC LIMIT ?",
                (session_id, *HISTORY_CARD_KINDS, max(1, int(max_entries)) * 4),
            ).fetchall()
    except Exception as exc:
        logger.warning("Failed to load quiz history (%s)", type(exc).__name__)
        return []

    picked: list[tuple[float, int, QuizHistoryEntry]] = []
    for row in rows:
        extra = _loads(row["extra_json"])
        card = extra.get("card") if isinstance(extra, dict) else None
        if not isinstance(card, dict) or card.get("kind") not in HISTORY_CARD_KINDS:
            continue
        result = card.get("result")
        if not isinstance(result, dict):
            continue  # not graded yet: its answer is still the student's to find
        question = str(card.get("prompt") or "").strip()
        if not question:
            continue
        user_answer = str(result.get("learner_answer") or "").strip()
        correct_answer = str(result.get("correct_body") or result.get("correct_label") or "").strip()
        is_correct = _OUTCOME_CORRECT.get(str(result.get("outcome") or "")) if user_answer else None
        entry = QuizHistoryEntry(
            question=question,
            question_type=str(card.get("question_type") or "").strip(),
            correct_answer=correct_answer,
            user_answer=user_answer,
            is_correct=is_correct,
            turn_id=str(extra.get("turn_id") or "").strip(),
        )
        picked.append((float(row["created_at"] or 0.0), int(row["id"] or 0), entry))
        if len(picked) >= max_entries:
            break
    # Rows written in one call share ``created_at``; sort explicitly by
    # (created_at ASC, id ASC) so the prompt reads earliest → latest,
    # deterministically.
    picked.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in picked]


__all__ = ["DEFAULT_MAX_ENTRIES", "HISTORY_CARD_KINDS", "load_session_quiz_history"]
