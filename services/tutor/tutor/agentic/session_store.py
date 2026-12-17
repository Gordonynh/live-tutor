"""The agent turns' storage in ``sessions.db`` (docs/V13-ARCH.md §4.3, §4.5; WP13-5).

What the thread shows stays in ``messages``: the student's ``chat`` message that started a turn (``extra.turn_id``),
the turn's ``reply`` (its paragraphs joined, ``extra.tools`` / ``marks`` / ``cut``), and one message per card
(``quiz`` ``check`` ``offer`` ``handoff`` ``asku``, a ``lesson`` card with its ``lesson_id``; the card in
``extra.card``). Expected answers go to ``secret_json`` only. What the model saw stays private in ``agent_turns``:
``model_turn_json`` is the loop's retained protocol of the turn (prepared input, tool calls and results), replayed
on the next turn by upstream's ``model_history.replay_history``; ``summary`` holds the rolling conversation summary
(JSON ``{"text", "up_to"}``) written by ``ContextBuilder``; ``usage_json`` the turn's counts and cost.

:class:`ContextView` implements the three methods of upstream's ``SessionStoreProtocol`` that ``ContextBuilder``
calls (``get_session``, ``get_messages_for_context``, ``update_summary``) over these tables. Nothing here logs
message text.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from contracts import MessageExtra
from pydantic import ValidationError

from ..sessions.store import SessionStore

log = logging.getLogger("tutor.agentic")

CARD_KINDS = {"quiz": "quiz", "check": "check", "offer": "offer", "handoff": "handoff", "ask": "asku",
              "lesson": "lesson", "practice": "practice", "practice_set": "practice_set"}  # v1.4: practice cards
FINISHED = ("end", "cut", "budget", "cap", "no_model", "timeout", "error")


def _loads(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def clean_extra(extra: dict[str, Any]) -> dict[str, Any]:
    """``extra`` as ``MessageExtra`` reads it (validated: a GET never meets an extra it cannot read)."""
    return MessageExtra.model_validate(extra).model_dump(mode="json")


class AgentSessionStore:
    """Agent rows over a ``SessionStore`` (its ``connection()``: same database, same lock)."""

    def __init__(self, sessions: SessionStore) -> None:
        self.sessions = sessions

    # ------------------------------------------------------------------ turns

    def begin_turn(self, session_id: str, turn_id: str, user_message_id: int | None) -> None:
        now = time.time()
        with self.sessions.connection() as conn:
            conn.execute("INSERT INTO agent_turns (turn_id, session_id, user_message_id, status, created_at,"
                         " updated_at) VALUES (?, ?, ?, 'running', ?, ?)",
                         (turn_id, session_id, user_message_id, now, now))

    def finish_turn(self, turn_id: str, status: str, *, model_turn: dict[str, Any] | None = None,
                    usage: dict[str, Any] | None = None) -> None:
        with self.sessions.connection() as conn:
            conn.execute("UPDATE agent_turns SET status = ?, model_turn_json = COALESCE(?, model_turn_json),"
                         " usage_json = COALESCE(?, usage_json), updated_at = ? WHERE turn_id = ?",
                         (status, _dumps(model_turn), _dumps(usage), time.time(), turn_id))

    def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT turn_id, session_id, user_message_id, status, usage_json, created_at,"
                               " updated_at FROM agent_turns WHERE turn_id = ?", (turn_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["usage"] = _loads(out.pop("usage_json"))
        return out

    def model_turn(self, turn_id: str) -> dict[str, Any] | None:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT model_turn_json FROM agent_turns WHERE turn_id = ?", (turn_id,)).fetchone()
        return _loads(row["model_turn_json"]) if row is not None else None

    def close_stale(self) -> int:
        """Turns left ``running`` by a process that ended (startup): marked ``cut``."""
        with self.sessions.connection() as conn:
            cur = conn.execute("UPDATE agent_turns SET status = 'cut', updated_at = ? WHERE status = 'running'",
                               (time.time(),))
        return cur.rowcount

    # ------------------------------------------------------------------ messages

    def add_user(self, session_id: str, text: str, turn_id: str) -> dict[str, Any] | None:
        return self.sessions.add_message(session_id, "user", "chat", text,
                                         extra_json=_dumps(clean_extra({"turn_id": turn_id})))

    def add_reply(self, session_id: str, turn_id: str, text: str = "") -> dict[str, Any] | None:
        return self.sessions.add_message(session_id, "tutor", "reply", text,
                                         extra_json=_dumps(clean_extra({"turn_id": turn_id})))

    def update_message(self, message_id: int, *, text: str | None = None, extra: dict[str, Any] | None = None) -> None:
        sets, args = [], []
        if text is not None:
            sets.append("content = ?")
            args.append(text)
        if extra is not None:
            sets.append("extra_json = ?")
            args.append(_dumps(clean_extra(extra)))
        if not sets:
            return
        with self.sessions.connection() as conn:
            conn.execute(f"UPDATE messages SET {', '.join(sets)} WHERE id = ?", (*args, message_id))

    def delete_message(self, message_id: int) -> None:
        with self.sessions.connection() as conn:
            conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))

    def add_card(self, session_id: str, card: dict[str, Any], turn_id: str, *, secret: dict[str, Any] | None = None,
                 text: str = "") -> dict[str, Any] | None:
        """One card message; ``card`` must read as ``AgentCard`` (ValidationError otherwise)."""
        extra = clean_extra({"turn_id": turn_id, "card": card})
        kind = CARD_KINDS[extra["card"]["kind"]]
        lesson_id = extra["card"].get("lesson_id") if kind == "lesson" else None
        return self.sessions.add_message(session_id, "tutor", kind, text, extra_json=_dumps(extra),
                                         secret_json=_dumps(secret), lesson_id=lesson_id)

    def message_extra(self, message_id: int) -> dict[str, Any] | None:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT extra_json FROM messages WHERE id = ?", (message_id,)).fetchone()
        return _loads(row["extra_json"]) if row is not None else None

    def find_card(self, session_id: str, kind: str, key: str, value: str) -> tuple[int, dict[str, Any]] | None:
        """The latest card message of ``kind`` whose card has ``key == value`` (an ask's ``call_id``, a quiz's
        ``question_id``): ``(message id, extra)``."""
        with self.sessions.connection() as conn:
            rows = conn.execute("SELECT id, extra_json FROM messages WHERE session_id = ? AND kind = ?"
                                " ORDER BY created_at DESC, id DESC", (session_id, kind)).fetchall()
        for row in rows:
            extra = _loads(row["extra_json"])
            card = extra.get("card") if isinstance(extra, dict) else None
            if isinstance(card, dict) and str(card.get(key)) == str(value):
                return row["id"], extra
        return None

    def secret(self, message_id: int) -> Any:
        """The server-only payload of a card (expected answers): for graders, never for a route."""
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT secret_json FROM messages WHERE id = ?", (message_id,)).fetchone()
        return _loads(row["secret_json"]) if row is not None else None

    # ------------------------------------------------------------------ summary

    def summary(self, session_id: str) -> tuple[str, Any]:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT summary FROM agent_turns WHERE session_id = ? AND summary IS NOT NULL"
                               " ORDER BY created_at DESC, rowid DESC LIMIT 1", (session_id,)).fetchone()
        data = _loads(row["summary"]) if row is not None else None
        if not isinstance(data, dict):
            return "", 0
        return str(data.get("text") or ""), data.get("up_to") or 0

    def set_summary(self, session_id: str, text: str, up_to: Any) -> bool:
        with self.sessions.connection() as conn:
            row = conn.execute("SELECT turn_id FROM agent_turns WHERE session_id = ? ORDER BY created_at DESC,"
                               " rowid DESC LIMIT 1", (session_id,)).fetchone()
            if row is None:
                return False
            conn.execute("UPDATE agent_turns SET summary = ? WHERE turn_id = ?",
                         (_dumps({"text": text, "up_to": up_to}), row["turn_id"]))
        return True

    # ------------------------------------------------------------------ history rows

    def context_rows(self, session_id: str, current_turn: str | None = None) -> list[dict[str, Any]]:
        """The conversation as upstream's store rows (``id``, ``role``, ``content``, ``metadata.model_turn``), oldest
        first. A turn is its starting ``chat`` message plus one assistant row carrying the turn's model protocol (its
        reply text as display content); a message sent into a running turn, cards and replies are inside that
        protocol already. Lesson threads give ``problem`` / ``ask`` as user rows and ``answer`` as assistant rows."""
        with self.sessions.connection() as conn:
            msgs = conn.execute("SELECT id, role, kind, content, extra_json FROM messages WHERE session_id = ?"
                                " ORDER BY created_at, id", (session_id,)).fetchall()
            turns = {r["turn_id"]: dict(r) for r in conn.execute(
                "SELECT turn_id, user_message_id, status, model_turn_json FROM agent_turns WHERE session_id = ?",
                (session_id,)).fetchall()}
        replies: dict[str, str] = {}
        for m in msgs:
            if m["kind"] == "reply":
                extra = _loads(m["extra_json"]) or {}
                tid = extra.get("turn_id") if isinstance(extra, dict) else None
                if tid:
                    replies[tid] = (replies.get(tid, "") + "\n\n" + m["content"]).strip() if m["content"] else \
                        replies.get(tid, "")
        rows: list[dict[str, Any]] = []
        for m in msgs:
            kind, text = m["kind"], m["content"] or ""
            if kind in ("problem", "ask"):
                if text.strip():
                    rows.append({"id": m["id"], "role": "user", "content": text})
            elif kind == "answer":
                if text.strip():
                    rows.append({"id": m["id"], "role": "assistant", "content": text})
            elif kind == "chat":
                extra = _loads(m["extra_json"]) or {}
                tid = extra.get("turn_id") if isinstance(extra, dict) else None
                turn = turns.get(tid) if tid else None
                if tid is not None and tid == current_turn:
                    continue
                if turn is not None and turn["user_message_id"] not in (None, m["id"]):
                    continue  # sent into a running turn: already in that turn's protocol
                rows.append({"id": m["id"], "role": "user", "content": text})
                if turn is None or turn["status"] == "running":
                    continue
                record = _loads(turn["model_turn_json"])
                reply = replies.get(tid, "")
                if record is None and not reply.strip():
                    continue
                row: dict[str, Any] = {"id": f"turn:{tid}", "role": "assistant", "content": reply}
                if record is not None:
                    row["metadata"] = {"model_turn": record}
                rows.append(row)
        return rows


class ContextView:
    """Upstream's session-store protocol, the part ``ContextBuilder`` uses, for one turn of one session."""

    def __init__(self, store: AgentSessionStore, current_turn: str | None = None) -> None:
        self.store = store
        self.current_turn = current_turn

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        row = self.store.sessions.get(session_id)
        if row is None:
            return None
        text, up_to = self.store.summary(session_id)
        return {**row, "compressed_summary": text, "summary_up_to_msg_id": up_to}

    async def get_messages_for_context(self, session_id: str, leaf_message_id: int | None = None
                                       ) -> list[dict[str, Any]]:
        _ = leaf_message_id  # no branches here
        return self.store.context_rows(session_id, self.current_turn)

    async def update_summary(self, session_id: str, summary: str, up_to_msg_id: Any) -> bool:
        return self.store.set_summary(session_id, summary, up_to_msg_id)


def safe_card(card: dict[str, Any]) -> dict[str, Any] | None:
    """``card`` as ``AgentCard`` reads it, or None (logged by kind only)."""
    try:
        return clean_extra({"card": card})["card"]
    except ValidationError:
        log.warning("agent card of kind %s dropped: not a valid card", str(card.get("kind"))[:20])
        return None


__all__ = ["AgentSessionStore", "CARD_KINDS", "ContextView", "clean_extra", "safe_card"]
