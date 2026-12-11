"""The pluggable answerer behind a session. WP6 provides the real one (qa-branch matching);
``EchoBrain`` is for tests and for running the session layer on its own."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

from contracts import Lesson, Utt

from ..tts.silent import interp_times


@dataclass
class AskContext:
    """Where the lesson was when the student asked."""

    session: str
    lesson_id: str
    via: Literal["speech", "typed"]
    stanza: str | None = None  # lesson position that was interrupted (never a live utterance)
    utt: str | None = None
    ms: int = 0  # audible ms inside the utterance that was playing
    state: str = "playing"  # PlayState reported by the client just before the question
    history: list[tuple[str, str | None]] = field(default_factory=list)  # earlier (question, qa id)
    # v0.6 (docs/V05-ARCH.md §3.3, docs/handoff/V06-A.md): the student asked while a poll was waiting for an answer
    poll: str | None = None  # Poll.id of that poll; None = not polling. Never the expected answer
    tries: int = 0  # poll.result.tries of that poll so far (wrong answers + timeouts)
    # FIX6 #1: the polls this session has closed (right / reveal / skipped): their answers may be said again
    closed: tuple[str, ...] = ()


@runtime_checkable
class Brain(Protocol):
    """Required: ``answer``. Optional attributes the session uses when present:

    * ``name: str``                      → ``ready.model`` (default "unknown")
    * ``tts_name: str``                  → ``ready.tts``
    * ``lesson: Lesson``                 → echo detection (needs ``utt.say``) and ``turn.end.resume.stanza``
    * ``match(text, ctx) -> str | None`` → ``ruling.qa``; may be sync or async
    """

    def answer(self, text: str, ctx: AskContext) -> AsyncIterator[Utt]:
        """Yield the baked sentences of the answer one by one. The session cancels the iteration
        (``CancelledError`` at the current ``await``) when the student interrupts."""
        ...


BrainFactory = Callable[[str], Brain | Awaitable[Brain]]
"""``lesson_id -> Brain``, sync or async. Raise ``LookupError`` for an unknown lesson."""


class EchoBrain:
    """Answers by repeating the question, silently (``timing: "interp"``)."""

    name = "echo"

    def __init__(self, lesson: Lesson | None = None) -> None:
        self.lesson = lesson

    def match(self, text: str, ctx: AskContext) -> str | None:
        return "echo"

    async def answer(self, text: str, ctx: AskContext) -> AsyncIterator[Utt]:
        say = f"你问的是：{text.strip()}"
        times, dur = interp_times(say)
        yield Utt(id=f"qa.echo.u{len(ctx.history) + 1}", say=say, audio=None, dur=dur,
                  timing="interp", times=times, ops=[])
