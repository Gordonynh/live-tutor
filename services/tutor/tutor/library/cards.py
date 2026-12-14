"""Topic tags harvested from a lesson's problem card (docs/V09-ARCH.md §4.4; WP9-F).

When a question has a lesson and the lesson folder holds ``card.json`` (the prep harness's step A, a ``ProblemCard``),
``parts[].methods`` — the method families the model named, such as 「二面角」「展开图」 — are mapped to the topic
leaves of the question's subject and stored as ``tags`` rows with ``source = 'card'``. A method name that matches no
leaf becomes a free tag, ``id = "free:<name>"``. Free text from a model never reaches a log, the index or a prompt
from here; it is only a tag name.

Matching, in order: the leaf whose folded name or alias equals the folded method; the leaf whose name or alias (≥ 2
characters) is contained in the method or contains it (the longest wins); the best leaf by the keyword rules run on
the method itself (only when its score is at least one rule hit). A topic the teacher removed is not written again.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from . import tags

log = logging.getLogger("tutor.library")

CARD_FILE = "card.json"
MAX_METHOD_CHARS = 24
MAX_CARD_TAGS = 12


def read_card(lessons_dir: Path, lesson_id: str) -> dict[str, Any] | None:
    """The card of a lesson folder, or None (no folder, no card, not JSON). The id is checked so it cannot leave the
    lessons directory."""
    if not lesson_id or "/" in lesson_id or "\\" in lesson_id or lesson_id.startswith("."):
        return None
    path = Path(lessons_dir) / lesson_id / CARD_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def methods_of(card: dict[str, Any]) -> list[str]:
    """Distinct method names of a card, in order, trimmed and bounded."""
    seen: dict[str, None] = {}
    for part in card.get("parts") or []:
        if not isinstance(part, dict):
            continue
        for m in part.get("methods") or []:
            if isinstance(m, str):
                name = " ".join(m.split())[:MAX_METHOD_CHARS]
                if name:
                    seen[name] = None
    return list(seen)


def match_method(subject: str | None, method: str) -> str | None:
    """The leaf id a method name stands for, or None."""
    folded = tags.fold(method)
    if len(folded) < 2:
        return None
    trees = [tags.trees()[subject]] if subject in tags.trees() else (list(tags.trees().values()) if subject is None else [])
    best: tuple[int, str] | None = None
    for tree in trees:
        for lf in tree.leaves.values():
            for word in [lf.name, *lf.aliases]:
                w = tags.fold(word)
                if w == folded:
                    return lf.id
                if len(w) >= 2 and (w in folded or (len(folded) >= 3 and folded in w)):
                    if best is None or len(w) > best[0]:
                        best = (len(w), lf.id)
    if best:
        return best[1]
    scored = tags.score_text(subject, method)
    return scored[0][0] if scored else None


def harvest(conn: sqlite3.Connection, qid: int, card: dict[str, Any], subject: str | None) -> int:
    """Replace the ``card`` tags of a question with those of ``card``; returns how many rows were written."""
    conn.execute("DELETE FROM tags WHERE question_id = ? AND source = 'card'", (qid,))
    removed = tags.removed_ids(conn, qid)
    n = 0
    for method in methods_of(card):
        leaf_id = match_method(subject, method)
        tid = leaf_id or f"{tags.FREE}{method}"
        weight = tags.CARD_WEIGHT if leaf_id else tags.FREE_WEIGHT
        if tid in removed:
            continue
        conn.execute("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight) VALUES (?, ?, 'card', ?)",
                     (qid, tid, weight))
        n += 1
        if n >= MAX_CARD_TAGS:
            break
    return n


def apply(conn: sqlite3.Connection, question_ids: Iterable[int], lessons_dir: Path | str | None) -> int:
    """Harvest the card of every question that has a lesson with a ``card.json``. Without ``lessons_dir`` nothing
    happens. Returns the number of questions that got card tags."""
    if lessons_dir is None:
        return 0
    ids: Sequence[int] = list(dict.fromkeys(question_ids))
    done = 0
    for row in tags._question_inputs(conn, ids):
        r = conn.execute("SELECT lesson_id FROM questions WHERE id = ?", (row["id"],)).fetchone()
        if r is None or not r["lesson_id"]:
            continue
        card = read_card(Path(lessons_dir), r["lesson_id"])
        if card is None:
            continue
        if harvest(conn, row["id"], card, tags.subject_of_row(row)):
            done += 1
    return done
