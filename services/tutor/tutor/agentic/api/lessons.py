"""Lessons started from the agent thread (docs/V13-ARCH.md §5.2, §5.3; contracts.agent; WP13-6).

    POST /api/sessions/{sid}/lessons                 SessionLessonCreate {offer, force} → ChatMessage: the thread's
                                                     ``lesson`` message (``lesson_id``, ``extra.card`` = AgentLesson);
                                                     the offer card turns ``taken``. Errors (``detail`` = code):
                                                     404 no_session / no_offer / no_message / no_question,
                                                     409 preparing (another lesson of this session is being
                                                     prepared), 422 not_a_problem / bad_offer, 429 cap (the prep's
                                                     daily cap) / session_cap (3 new lessons per session and day),
                                                     503 no_prep
    POST /api/sessions/{sid}/offers/{mid}/dismiss    → {message_id, card}: the student closed the offer card
                                                     (「先不了」); ``start_lesson`` then answers 「先不提」 for the next
                                                     3 turns of the session. 404 no_offer

Starting reads the problem again from the offer's source (the student's message by id, the library question, the
stored practice problem), never from what the card shows, and applies the same guards as the ``start_lesson`` tool
(``tools/start_lesson.LessonStarter``): a definite problem, the daily caps, reuse of a lesson the session already has
or the lesson cache, one lesson preparing per session. The prep is the same as ``POST /api/lessons`` (a library
question: as ``/questions/{id}/open``). ``sessions.lesson_id`` points at the new lesson; earlier lesson cards keep
theirs. Nothing here logs problem text.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from contracts import ChatMessage, SessionLessonCreate
from fastapi import APIRouter, HTTPException

from ..tools.start_lesson import AgentDeps, LessonStarter, Refused

log = logging.getLogger("tutor.agentic")

SESSION_ID = re.compile(r"s[0-9a-f]{12}")


def build_lesson_router(deps: AgentDeps) -> APIRouter:
    router = APIRouter(prefix="/api/sessions")
    starter = LessonStarter(deps)
    locks: dict[str, asyncio.Lock] = {}

    def session_or_404(session_id: str) -> dict[str, Any]:
        row = deps.sessions.get(session_id) if SESSION_ID.fullmatch(session_id) else None
        if row is None:
            raise HTTPException(404, detail="no_session")
        return row

    def message(session_id: str, message_id: int) -> ChatMessage:
        m = next((m for m in deps.sessions.messages(session_id) if m["id"] == message_id), None)
        if m is None:
            raise HTTPException(404, detail="no_message")
        return ChatMessage(**m)

    @router.post("/{session_id}/lessons")
    async def start_lesson(session_id: str, body: SessionLessonCreate) -> ChatMessage:
        session_or_404(session_id)
        lock = locks.setdefault(session_id, asyncio.Lock())
        async with lock:
            got = starter.offer_of(session_id, body.offer)
            if got is None:
                raise HTTPException(404, detail="no_offer")
            card, secret = got
            if card.get("state") == "taken" and card.get("lesson_id") and not body.force:
                old = starter.existing(session_id, card["lesson_id"])
                if old is not None:
                    return message(session_id, old["id"])
            try:
                plan = starter.plan_of_offer(session_id, card, secret)
                lesson, reused = await starter.start(session_id, plan, force=body.force)
            except Refused as r:
                log.info("session %s: offer %d not started (%s)", session_id, body.offer, r.code)
                raise HTTPException(r.status, detail=r.code) from None
            if reused:
                old = starter.existing(session_id, plan.lesson_id)
                msg_id = old["id"] if old is not None else None
            else:
                extra = deps.agent.message_extra(body.offer) or {}
                msg = deps.agent.add_card(session_id, lesson, str(extra.get("turn_id") or ""))
                msg_id = msg["id"] if msg else None
            starter.set_offer(body.offer, {**card, "state": "taken", "lesson_id": plan.lesson_id},
                              {**secret, "lesson_id": plan.lesson_id})
            if msg_id is None:
                raise HTTPException(404, detail="no_session")
            return message(session_id, msg_id)

    @router.post("/{session_id}/offers/{message_id}/dismiss")
    async def dismiss_offer(session_id: str, message_id: int) -> dict[str, Any]:
        session_or_404(session_id)
        try:
            card = starter.dismiss(session_id, message_id)
        except Refused as r:
            raise HTTPException(r.status, detail=r.code) from None
        log.info("session %s: offer %d dismissed", session_id, message_id)
        return {"message_id": message_id, "card": card}

    return router


__all__ = ["build_lesson_router"]
