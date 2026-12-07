"""WebSocket ``/ws/session``: the §5 message table as amended by §9.3 (contracts.session).

    greet → ready
    pos / barge.onset / halt      position tracking; halt cancels the answer in progress
    ask | typed → ruling.resume   empty, noise, or an echo of the sentence being played
               → ruling.commit → live.utt … → turn.end
    resume                        the student wants to go on: cancel, close the turn

Every ``ruling.commit`` is followed by exactly one ``turn.end``, unless a newer commit replaces it.
After a ``halt`` no ``live.utt`` of the cancelled answer is sent; its ``turn.end`` goes out when the
interruption is settled without a new answer (``ruling.resume`` or an upstream ``resume``).

``turn.end.resume`` names an utterance only when the question cut one off: the last position the
player reported was inside a lesson utterance (``ms`` short of its length). In the rest between
two utterances, or after the last one, nothing was cut off and ``resume`` is null: the page then
continues from where it stopped instead of replaying a sentence that had already finished.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import uuid
from collections import deque
from typing import Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, TypeAdapter, ValidationError

from contracts import Lesson
from contracts.session import (
    Ask, BargeOnset, ErrorMsg, Greet, Halt, LiveUtt, Pos, Ready, Resume, ResumeAt, Ruling, TurnEnd,
    Typed, UpMsg,
)

from .asr import BROWSER_ASR
from .brain import AskContext, Brain, BrainFactory
from .echo import is_echo, normalize

log = logging.getLogger("tutor.voice")

MIN_CHARS = 2  # fewer letters than this is not a question
_NOISE = set("嗯啊哦噢呃额唉诶欸哎呀嘿哈呵唔")
_UP: TypeAdapter[UpMsg] = TypeAdapter(UpMsg)


class Session:
    def __init__(self, ws: WebSocket, brain_factory: BrainFactory, tts_name: str = "none") -> None:
        self.id = uuid.uuid4().hex[:12]
        self._ws = ws
        self._factory = brain_factory
        self._tts_name = tts_name
        self._send_lock = asyncio.Lock()
        self.brain: Brain | None = None
        self.lesson_id = ""
        self._says: dict[str, str] = {}  # utt id → say, for echo detection
        self._stanza_of: dict[str, str] = {}  # lesson utt id → stanza id
        self._dur_of: dict[str, int] = {}  # lesson utt id → audible length, ms
        self._live_ids: set[str] = set()
        self._recent: deque[str] = deque(maxlen=2)  # last two utterances heard from the player
        self._pos: Pos | None = None
        self._at: ResumeAt | None = None  # lesson utterance the player reported last
        self._cut = False  # ... and it was still being spoken: replay it after the answer
        self._halt_by: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._turn_open = False
        self._history: list[tuple[str, str | None]] = []

    # ------------------------------------------------------------------ loop

    async def run(self) -> None:
        await self._ws.accept()
        try:
            while True:
                raw = await self._ws.receive_text()
                try:
                    msg = _UP.validate_json(raw)
                except ValidationError as e:
                    await self._error("bad_message", e.errors(include_url=False, include_input=False)[0]["msg"])
                    continue
                await self._handle(msg)
        except WebSocketDisconnect:
            pass
        finally:
            await self._cancel_answer()
            log.info("session %s closed", self.id)

    async def _handle(self, msg: BaseModel) -> None:
        if isinstance(msg, Greet):
            await self._greet(msg)
        elif self.brain is None:
            await self._error("no_greet", "send greet first")
        elif isinstance(msg, Pos):
            self._pos = msg
            self._heard(msg.utt, msg.ms, msg.stanza if msg.state != "answering" else None)
        elif isinstance(msg, BargeOnset):
            self._heard(msg.utt, msg.ms)
        elif isinstance(msg, Halt):
            self._halt_by = msg.by
            self._heard(msg.utt, msg.ms)
            await self._cancel_answer()
        elif isinstance(msg, Ask):
            await self._ask(msg.text, msg.via)
        elif isinstance(msg, Typed):
            await self._ask(msg.text, "typed")
        elif isinstance(msg, Resume):
            await self._cancel_answer()
            await self._end_turn()

    # ------------------------------------------------------------------ greet, position

    async def _greet(self, msg: Greet) -> None:
        if self.brain is not None:
            await self._error("already_started", "greet was already received")
            return
        try:
            brain = self._factory(msg.lesson_id)
            if inspect.isawaitable(brain):
                brain = await brain
        except LookupError as e:
            await self._error("lesson_not_found", f"unknown lesson {msg.lesson_id!r}: {e}")
            return
        except Exception as e:  # noqa: BLE001 - reported to the client, the socket stays usable
            log.exception("brain factory failed for %s", msg.lesson_id)
            await self._error("brain_failed", f"{type(e).__name__}: {e}")
            return
        self.brain, self.lesson_id = brain, msg.lesson_id
        lesson = getattr(brain, "lesson", None)
        if isinstance(lesson, Lesson):
            for stanza in lesson.stanzas:
                for utt in stanza.utts:
                    self._says[utt.id] = utt.say
                    self._stanza_of[utt.id] = stanza.id
                    self._dur_of[utt.id] = utt.dur
            for qa in lesson.qas:  # answers and fillers the page may play on its own
                for utt in qa.utts:
                    self._says[utt.id] = utt.say
                    self._live_ids.add(utt.id)
        log.info("session %s: lesson %s caps %s", self.id, msg.lesson_id, msg.caps.model_dump())
        await self._send(Ready(
            t="ready", session=self.id,
            asr=BROWSER_ASR if msg.caps.asr == "speech" else "none",
            tts=getattr(brain, "tts_name", self._tts_name),
            model=getattr(brain, "name", "unknown"),
        ))

    def _heard(self, utt: str | None, ms: int, stanza: str | None = None) -> None:
        """The player is ``ms`` into ``utt``. Lesson utterances (not live ones) move the resume point.

        The play state is deliberately not looked at: the page pauses before it sends a question,
        so the last position before an ``ask`` always says "paused". What tells a cut-off sentence
        from a finished one is ``ms``: the player reports the full length of the utterance while
        it rests after it (between sentences, and when the lesson is over)."""
        if not utt:
            return
        if not self._recent or self._recent[-1] != utt:
            self._recent.append(utt)
        if utt in self._live_ids or utt.startswith("qa."):
            return
        stanza = self._stanza_of.get(utt, stanza)
        if not stanza:
            return
        self._at = ResumeAt(stanza=stanza, utt=utt)
        dur = self._dur_of.get(utt)
        self._cut = dur is None or ms < dur  # unknown length: the page decides (it ignores an earlier point)

    # ------------------------------------------------------------------ questions

    async def _ask(self, text: str, via: Literal["speech", "typed"]) -> None:
        assert self.brain is not None
        await self._cancel_answer()
        halt_by, self._halt_by = self._halt_by, None
        letters = normalize(text)
        reason = None
        if len(letters) < MIN_CHARS:
            reason = "empty"
        elif set(letters) <= _NOISE:
            reason = "noise"
        elif via == "speech" and halt_by != "button" and is_echo(text, [self._says.get(u, "") for u in self._recent]):
            reason = "echo"  # a button halt pauses playback before listening starts: nothing to echo
        if reason:
            log.info("session %s: resume (%s) %r", self.id, reason, text)
            await self._send(Ruling(t="ruling", verdict="resume", reason=reason))
            await self._end_turn()
            return

        text = text.strip()
        at = self._at
        ctx = AskContext(
            session=self.id, lesson_id=self.lesson_id, via=via,
            stanza=at.stanza if at else None, utt=at.utt if at else None,
            ms=self._pos.ms if self._pos else 0, state=self._pos.state if self._pos else "playing",
            history=list(self._history),
        )
        qa = None
        match = getattr(self.brain, "match", None)
        if match is not None:
            qa = match(text, ctx)
            if inspect.isawaitable(qa):
                qa = await qa
        self._history.append((text, qa))
        log.info("session %s: commit %r → %s", self.id, text, qa)
        await self._send(Ruling(t="ruling", verdict="commit", text=text, qa=qa))
        self._turn_open = True
        self._task = asyncio.create_task(self._answer(text, ctx))

    async def _answer(self, text: str, ctx: AskContext) -> None:
        assert self.brain is not None
        try:
            async with contextlib.aclosing(self.brain.answer(text, ctx)) as utts:
                seq = 0
                async for utt in utts:
                    self._live_ids.add(utt.id)
                    self._says[utt.id] = utt.say
                    await self._send(LiveUtt(t="live.utt", seq=seq, utt=utt))
                    seq += 1
        except Exception as e:  # noqa: BLE001 - the lesson must go on
            log.exception("session %s: brain failed", self.id)
            await self._error("brain_failed", f"{type(e).__name__}: {e}")
        await self._end_turn()

    async def _cancel_answer(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()  # no effect when it has finished
        (result,) = await asyncio.gather(task, return_exceptions=True)
        if isinstance(result, Exception):  # e.g. the socket closed while a sentence was being sent
            log.debug("session %s: answer ended with %r", self.id, result)

    async def _end_turn(self) -> None:
        if self._turn_open:
            self._turn_open = False
            await self._send(TurnEnd(t="turn.end", resume=self._at if self._cut else None))

    # ------------------------------------------------------------------ sending

    async def _send(self, msg: BaseModel) -> None:
        async with self._send_lock:
            await self._ws.send_text(msg.model_dump_json())

    async def _error(self, code: str, message: str) -> None:
        await self._send(ErrorMsg(t="error", code=code, message=message))


def create_router(brain_factory: BrainFactory, *, tts_name: str = "none", path: str = "/ws/session") -> APIRouter:
    """``app.include_router(create_router(lambda lesson_id: MyBrain(lesson_id)))``.

    ``brain_factory(lesson_id)`` runs once per connection, on ``greet``; it may be async and
    should raise ``LookupError`` for an unknown lesson. ``tts_name`` is reported in ``ready.tts``
    unless the brain has its own ``tts_name``."""
    router = APIRouter()

    @router.websocket(path)
    async def ws_session(ws: WebSocket) -> None:
        await Session(ws, brain_factory, tts_name).run()

    return router
