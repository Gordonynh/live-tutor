"""``/api/sessions/{sid}/turns``: the agent turns (docs/V13-ARCH.md §4.4; contracts.agent; WP13-5).

    POST /api/sessions/{sid}/turns                     TurnCreate → text/event-stream (every event of the turn,
                                                       from ``turn`` to ``done``); 202 ``{turn_id, queued: true}``
                                                       when the session runs a turn already (the message was read
                                                       into it); 404 no such session; 400 empty message
    GET  /api/sessions/{sid}/turns/current             ``{turn_id, seq}`` of the running turn; 404 none (a page
                                                       that reloads or got 202 follows it; a message that came
                                                       after the turn's last round starts a follow-up turn)
    GET  /api/sessions/{sid}/turns/{tid}/events?from=n text/event-stream from event ``seq`` n on; 404 unknown turn,
                                                       410 finished more than 10 minutes ago (read the messages)
    POST /api/sessions/{sid}/turns/{tid}/reply         AskReply → 204; 409 when no ask_user card waits (or another)
    POST /api/sessions/{sid}/turns/{tid}/cancel        204; the turn ends with ``done.reason = cut``

Each SSE message is named by the event's ``t``, its ``id`` is the ``seq`` and its data the ``AgentEvent`` JSON. A
page that disconnects does not stop the turn. Nothing here logs message text.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from contracts import AskReply, TurnCreate
from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import JSONResponse, StreamingResponse

from ..sse import TurnEvents, encode
from ..turns import TurnError, TurnHub

SESSION_ID = re.compile(r"s[0-9a-f]{12}")
TURN_ID = re.compile(r"t[0-9a-f]{12}")
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _stream(events: TurnEvents, start: int) -> StreamingResponse:
    async def body() -> AsyncIterator[str]:
        async for event in events.subscribe(start):
            yield encode(event)

    return StreamingResponse(body(), media_type="text/event-stream", headers=SSE_HEADERS)


def build_turn_router(hub: TurnHub) -> APIRouter:
    router = APIRouter(prefix="/api/sessions")

    def ids(session_id: str, turn_id: str | None = None) -> None:
        if not SESSION_ID.fullmatch(session_id):
            raise HTTPException(404, detail="no such session")
        if turn_id is not None and not TURN_ID.fullmatch(turn_id):
            raise HTTPException(404, detail="no such turn")

    def refused(e: TurnError) -> HTTPException:
        return HTTPException(e.status, detail=e.code)

    @router.post("/{session_id}/turns")
    async def start_turn(session_id: str, body: TurnCreate) -> Response:
        ids(session_id)
        try:
            state, turn = hub.start(session_id, body)
        except TurnError as e:
            raise refused(e) from None
        if state == "queued":
            return JSONResponse({"turn_id": turn.turn_id, "queued": True}, status_code=202)
        return _stream(turn.events, 0)

    @router.get("/{session_id}/turns/current")
    async def current_turn(session_id: str) -> Response:
        ids(session_id)
        turn = hub.current(session_id)
        if turn is None:
            raise HTTPException(404, detail="no running turn")
        return JSONResponse({"turn_id": turn.turn_id, "seq": len(turn.events.events)})

    @router.get("/{session_id}/turns/{turn_id}/events")
    async def turn_events(session_id: str, turn_id: str, start: int = Query(0, alias="from", ge=0)) -> Response:
        ids(session_id, turn_id)
        try:
            turn = hub.get(session_id, turn_id)
        except TurnError as e:
            raise refused(e) from None
        return _stream(turn.events, start)

    @router.post("/{session_id}/turns/{turn_id}/reply", status_code=204)
    async def reply(session_id: str, turn_id: str, body: AskReply) -> Response:
        ids(session_id, turn_id)
        try:
            hub.reply(session_id, turn_id, body)
        except TurnError as e:
            raise refused(e) from None
        return Response(status_code=204)

    @router.post("/{session_id}/turns/{turn_id}/cancel", status_code=204)
    async def cancel(session_id: str, turn_id: str) -> Response:
        ids(session_id, turn_id)
        try:
            hub.cancel(session_id, turn_id)
        except TurnError as e:
            raise refused(e) from None
        return Response(status_code=204)

    return router


__all__ = ["build_turn_router"]
