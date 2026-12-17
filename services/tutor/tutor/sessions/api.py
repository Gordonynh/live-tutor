"""``/api/sessions``: the chat sessions of the web app (docs/handoff/CHAT.md).

    GET    /api/sessions?q=            list (pinned first, then by last use); ``q`` searches titles and thread text
    POST   /api/sessions               create (ChatSessionCreate) after ``POST /api/lessons`` started the prep
    GET    /api/sessions/{id}          the session and its messages
    PATCH  /api/sessions/{id}          rename / pin (ChatSessionPatch)
    DELETE /api/sessions/{id}          the session and its messages
    POST   /api/sessions/{id}/messages a question (typed or spoken) or its answer (ChatMessageCreate)

v1.0 (docs/V10-ARCH.md §7.4, §8.1; WP10-A): the request header ``X-Learner`` names the page's learner (absent or
unknown = the default learner): the list shows that learner's sessions only (the default learner's also those
without one), a new session records it. Deleting a session clears the words of its ``ask`` evidence (§7.3).

v1.1 (docs/V11-ARCH.md §7, WP11-7): an answer may carry ``board``, the static board of a live answer that drew figures
(``AnswerBoard``, checked by pydantic). It is kept only on an ``answer`` and only when its JSON is at most
``ANSWER_BOARD_MAX_BYTES``; otherwise it is dropped and the text is stored alone (no error: the answer is what matters).
``GET`` returns it with the message; search never looks at it.

v1.3 (docs/V13-ARCH.md §4.5; WP13-5): ``POST`` with ``mode`` (chat / mastery, and ``path_id``) makes an agent session,
which needs no lesson; without a lesson its ``status`` is its mode. An ``extra`` this version cannot read is dropped
like an unreadable board (the message text still shows). The agent turns are ``agentic/api/turns.py``.

v1.4 (docs/V14-ARCH.md §4.2; WP14-3a): ``mode`` practice (the question pipeline's sessions): status ``practice``
without a lesson, title 「练习」 until the first message.

v1.3 (WP13-9): deleting a session also detaches it from guided learning (``LearningStore.detach_session`` in the
session learner's ``learner.db``): its path membership and leases go, and a scratch path only it created (nothing built
there, no other session on it) is deleted with it. A failure there is logged by type and does not stop the delete.

A session's ``status`` is read from its lesson every time (prep runs as a server task whether a page watches or
not); a ready lesson names the session unless the user renamed it. Nothing here logs problem or message text.

Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
Source: ``deeptutor/api/routers/sessions.py`` (list / get / rename / delete shape). Changes: FastAPI router over
``SessionStore``, status from the lesson store, pin in the same PATCH, no turns or workspaces.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from contracts import (ANSWER_BOARD_MAX_BYTES, ChatMessage, ChatMessageCreate, ChatSession, ChatSessionCreate,
                       ChatSessionDetail, ChatSessionList, ChatSessionPatch)
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import ValidationError

from ..prep.store import LESSON_ID, LessonStore
from .store import SessionStore

log = logging.getLogger("tutor.sessions")

SESSION_ID = re.compile(r"s[0-9a-f]{12}")
# v1.3: an agent session's title until its first message; v1.4: practice
AGENT_TITLES = {"chat": "新对话", "mastery": "导学", "practice": "练习"}


def build_session_router(sessions: SessionStore, lessons: LessonStore, learners: Any = None) -> APIRouter:
    """``learners``: the ``tutor.learner.learners.LearnerService`` (None: no learner filtering, as before v1.0)."""
    router = APIRouter(prefix="/api/sessions")

    def who(header: str | None) -> tuple[str | None, bool]:
        if learners is None:
            return None, False
        lid = learners.resolve(header)
        return lid, lid == learners.default_id()

    def view(row: dict[str, Any], match: str | None = None) -> ChatSession:
        lesson_id = row.get("lesson_id")
        try:
            state = lessons.get(lesson_id) if lesson_id else None
        except (OSError, ValueError):  # an unreadable lesson.json
            state = None
        title, reason = row["title"], None
        if state is None and not lesson_id and row.get("mode") in AGENT_TITLES:
            status = row["mode"]  # v1.3: an agent session without a lesson (v1.4: practice too)
        elif state is None:
            status = "missing"
        elif state.status == "ready":
            status = "ready"
            name = (state.lesson.title if state.lesson else "").strip()
            if name and not row.get("title_set") and name != title:
                sessions.auto_title(row["id"], name)
                title = name[:100]
        elif state.status == "failed":
            status, reason = "failed", state.reason
        else:
            status = "preparing"
        return ChatSession(id=row["id"], title=title, lesson_id=lesson_id, pinned=row["pinned"],
                           created_at=row["created_at"], updated_at=row["updated_at"], status=status, reason=reason,
                           match=match if match is not None else row.get("match"), path_id=row.get("path_id"))

    def message(m: dict[str, Any]) -> ChatMessage:
        try:
            return ChatMessage(**m)
        except ValidationError:
            if "board" not in m and "extra" not in m:
                raise
            # a stored board / extra this version cannot read (hand-edited, or written by a newer one): the text still
            # shows. v1.3: ``extra`` (agent cards, tool rows) is dropped the same way, never the whole thread
            for key in ("board", "extra"):
                if key in m:
                    try:
                        ChatMessage(**{k: v for k, v in m.items() if k != key})
                    except ValidationError:
                        continue
                    log.warning("message %s: unreadable %s dropped", m.get("id"), key)
                    return ChatMessage(**{k: v for k, v in m.items() if k != key})
            log.warning("message %s: unreadable board and extra dropped", m.get("id"))
            return ChatMessage(**{k: v for k, v in m.items() if k not in ("board", "extra")})

    def board_of(session_id: str, body: ChatMessageCreate) -> str | None:
        if body.board is None:
            return None
        if body.kind != "answer":
            log.info("session %s: board on a %s dropped", session_id, body.kind)
            return None
        data = body.board.model_dump_json()
        size = len(data.encode("utf-8"))
        if size > ANSWER_BOARD_MAX_BYTES:
            log.info("session %s: answer board of %d bytes over %d dropped", session_id, size, ANSWER_BOARD_MAX_BYTES)
            return None
        return data

    def found(session_id: str) -> dict[str, Any]:
        row = sessions.get(session_id) if SESSION_ID.fullmatch(session_id) else None
        if row is None:
            raise HTTPException(404, detail="no such session")
        return row

    @router.get("")
    def list_sessions(q: str | None = None, x_learner: str | None = Header(None)) -> ChatSessionList:
        lid, default = who(x_learner)
        return ChatSessionList(sessions=[view(r) for r in sessions.list(q, learner=lid, default=default)])

    @router.post("")
    def create_session(body: ChatSessionCreate, x_learner: str | None = Header(None)) -> ChatSession:
        text = body.text if body.text and body.text.strip() else None
        if body.mode is not None:
            # v1.3 (docs/V13-ARCH.md §4.5): an agent session (chat / mastery), with or without a lesson
            if body.lesson_id and (not LESSON_ID.fullmatch(body.lesson_id) or lessons.get(body.lesson_id) is None):
                raise HTTPException(404, detail="no such lesson")
            title = body.title or (None if text else AGENT_TITLES[body.mode])
            return view(sessions.create(body.lesson_id or None, text, body.material_id, title,
                                        learner_id=who(x_learner)[0], mode=body.mode, path_id=body.path_id))
        if not body.lesson_id or not LESSON_ID.fullmatch(body.lesson_id) or lessons.get(body.lesson_id) is None:
            raise HTTPException(404, detail="no such lesson")
        return view(sessions.create(body.lesson_id, text, body.material_id, body.title,
                                    learner_id=who(x_learner)[0]))

    @router.get("/{session_id}")
    def get_session(session_id: str) -> ChatSessionDetail:
        row = found(session_id)
        return ChatSessionDetail(session=view(row), messages=[message(m) for m in sessions.messages(row["id"])])

    @router.patch("/{session_id}")
    def patch_session(session_id: str, body: ChatSessionPatch) -> ChatSession:
        found(session_id)
        row = sessions.patch(session_id, title=body.title, pinned=body.pinned)
        if row is None:
            raise HTTPException(404, detail="no such session")
        return view(row)

    def detach_mastery(row: dict[str, Any]) -> None:
        """v1.3 (WP13-9): the mastery store forgets the session (upstream: deleting a conversation detaches it)."""
        db = getattr(getattr(learners, "db", None), "path", None)
        if db is None:
            return
        try:
            from ..agentic.learning.storage import LearningStore

            LearningStore(db, learner_id=learners.resolve(row.get("learner_id"))).detach_session(row["id"])
        except Exception as e:  # noqa: BLE001 - the session is gone either way
            log.warning("session %s: detaching it from guided learning failed (%s)", row["id"], type(e).__name__)

    @router.delete("/{session_id}", status_code=204)
    def delete_session(session_id: str) -> Response:
        row = found(session_id)
        sessions.delete(session_id)
        detach_mastery(row)
        if learners is not None:
            try:
                learners.forget_words(session_id)
            except Exception as e:  # noqa: BLE001 - the session is gone either way
                log.warning("session %s: forgetting its words failed (%s)", session_id, type(e).__name__)
        return Response(status_code=204)

    @router.post("/{session_id}/messages")
    def add_message(session_id: str, body: ChatMessageCreate) -> ChatMessage:
        found(session_id)
        msg = sessions.add_message(session_id, body.role, body.kind, body.text.strip() or body.text, spoken=body.spoken,
                                   board_json=board_of(session_id, body))
        if msg is None:
            raise HTTPException(404, detail="no such session")
        return message(msg)

    return router
