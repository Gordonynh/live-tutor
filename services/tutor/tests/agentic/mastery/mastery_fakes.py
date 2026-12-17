"""Test doubles for the ported guided-learning tests (docs/V13-ARCH.md §9.2 WP13-3).

Upstream's tests drove DeepTutor's SQLite session store and its question notebook. live-tutor reaches both through
``tutor.agentic.learning.seams``; :class:`FakeSessionStore` implements the session-store calls guided learning makes
and doubles as the assessment sink, keeping the graded attempts it is handed the way the notebook kept its entries
(one entry per conversation, turn and question; a retry replaces it).
"""

from __future__ import annotations

import itertools
import time
from typing import Any

_ids = itertools.count(1)


class FakeSessionStore:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.preferences: dict[str, dict[str, Any]] = {}
        self.turn_events: dict[str, list[dict[str, Any]]] = {}
        self.entries: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.records: list[Any] = []

    # -- sessions -------------------------------------------------------------------------------------------
    async def create_session(self, title: str = "", session_id: str = "", **_: Any) -> dict[str, Any]:
        sid = session_id or f"session-{next(_ids)}"
        now = time.time()
        row = {
            "id": sid,
            "session_id": sid,
            "title": title,
            "created_at": now,
            "updated_at": now,
            "status": "idle",
            "active_turn_id": "",
            "message_count": 0,
            "last_message": "",
            "preferences": {},
        }
        self.sessions[sid] = row
        return dict(row)

    async def get_session_summaries(self, session_ids: list[str]) -> list[dict[str, Any]]:
        rows = []
        for sid in session_ids:
            row = self.sessions.get(sid)
            if row is not None:
                rows.append({**row, "preferences": dict(self.preferences.get(sid, {}))})
        return rows

    async def update_session_preferences(self, session_id: str, preferences: dict[str, Any]) -> None:
        self.preferences.setdefault(session_id, {}).update(preferences)

    async def get_turn_events(self, turn_id: str) -> list[dict[str, Any]]:
        return list(self.turn_events.get(turn_id, []))

    # -- assessment sink ------------------------------------------------------------------------------------
    async def record(self, record: Any, item: dict[str, Any]) -> None:
        self.records.append(record)
        key = (record.session_id, record.turn_id, record.question_id)
        session = self.sessions.get(record.session_id, {})
        self.entries[key] = {
            **item,
            "session_id": record.session_id,
            "session_title": session.get("title", ""),
            "grader": record.grader,
        }

    async def list_notebook_entries(
        self,
        *,
        is_correct: bool | None = None,
        assessment_type: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        items = [
            entry
            for entry in self.entries.values()
            # A voided attempt is kept but no longer counts as right or wrong (upstream's notebook filter).
            if (is_correct is None or (entry["is_correct"] is is_correct and entry.get("result") != "voided"))
            and (assessment_type is None or entry["assessment_type"] == assessment_type)
            and (source is None or entry["source"] == source)
        ]
        return {"items": items, "total": len(items)}

    async def list_assessment_attempts(self, session_id: str, *, question_id: str) -> list[dict[str, Any]]:
        """Every attempt handed to the sink for one question, oldest first (immutable history)."""
        return [
            {"result": record.result, "is_correct": record.is_correct, "grader": record.grader}
            for record in self.records
            if record.session_id == session_id and record.question_id == question_id
        ]


def install_session_store() -> FakeSessionStore:
    """A fresh fake, installed as the session store and the assessment sink."""
    from tutor.agentic.learning import seams

    store = FakeSessionStore()
    seams.set_session_store(lambda: store)
    seams.set_assessment_sink(store.record)
    return store


__all__ = ["FakeSessionStore", "install_session_store"]
