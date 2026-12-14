"""The one hook for "questions were inserted, changed or deleted" (docs/V09-ARCH.md §4.5, §4.7; WP9-E).

``after_questions_changed(conn, question_ids)`` runs inside the caller's transaction:

1. the full-text rows of those questions are rewritten (a row for each question that exists, none for one that does
   not: a deleted question's row goes);
2. then, for the questions that still exist, the derived-data steps of the other parts, each only when its module can
   be imported (they land separately): ``tutor.library.meta.apply(conn, ids)``, ``tutor.library.tags.apply(conn, ids)``,
   ``tutor.library.dedup.apply(conn, ids)``. An absent module (or one without ``apply``) is skipped; a step that raises
   is logged by exception type only (never a message, which could hold question text) and does not stop the others
   or the caller's write;
3. if any step ran, the full-text rows are written once more (topics and paper facts feed the ``tags`` and ``src``
   columns).

``refresh_fts(conn, ids)`` is step 1 alone, for callers that only changed topics or paper facts and have run the
derived steps themselves.
"""

from __future__ import annotations

import importlib
import logging
import sqlite3
from collections.abc import Iterable

from . import search

log = logging.getLogger("tutor.library")

STEPS = ("meta", "tags", "dedup")


def refresh_fts(conn: sqlite3.Connection, question_ids: Iterable[int]) -> None:
    search.write_rows(conn, question_ids)


def _step(name: str):
    try:
        return getattr(importlib.import_module(f"{__package__}.{name}"), "apply")
    except (ImportError, AttributeError):
        return None


def after_questions_changed(conn: sqlite3.Connection, question_ids: Iterable[int]) -> None:
    ids = sorted({int(i) for i in question_ids})
    if not ids:
        return
    search.write_rows(conn, ids)
    live: list[int] = []
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        live += [r[0] for r in conn.execute(f"SELECT id FROM questions WHERE id IN ({','.join('?' * len(chunk))})", chunk)]
    if not live:
        return
    ran = False
    for name in STEPS:
        fn = _step(name)
        if fn is None:
            continue
        try:
            fn(conn, live)
            ran = True
        except Exception as exc:  # noqa: BLE001 - a derived step must not break the import that called it
            log.warning("library %s.apply failed (%s)", name, type(exc).__name__)
    if ran:
        search.write_rows(conn, live)
