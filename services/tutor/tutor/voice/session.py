"""WebSocket ``/ws/session``: the §5 message table as amended by §9.3 (contracts.session), and v0.6's polls
(docs/V05-ARCH.md §3.3–3.4, §5.4, §7; docs/handoff/V06-A.md §3, V06-D.md).

    greet → ready
    utter + one binary frame      v0.4 server recognition → asr.final (the page then sends ask)
    pos / barge.onset / halt      position tracking; halt cancels the answer in progress
    ask | typed → ruling.resume   empty, noise, or an echo of the sentence being played
               → ruling.commit{turn} → live.utt{turn} … → turn.end{turn}
    resume                        the student wants to go on: cancel, close the turn
    v0.6:
    pos{state: polling, utt: poll.<id>.…}   the page waits for an answer to poll <id>
    reply{poll, text?, pick?}     → judge → poll.result (right / wrong / unclear / question)
    poll.timeout{poll, n}         → poll.result{outcome: timeout}: first hint, then reveal
    tutor.state                   thinking (no sentence yet), speaking (sentences going out), idle
    notice                        model_fallback / vet_cut / tts_silent / stt_degraded, fixed texts only

Every ``ruling.commit`` is followed by exactly one ``turn.end``, unless a newer commit replaces it.
After a ``halt`` no ``live.utt`` of the cancelled answer is sent; its ``turn.end`` goes out when the
interruption is settled without a new answer (``ruling.resume`` or an upstream ``resume``). Turns are
numbered per session: every commit is one more (the first is 1), and ``ruling``, ``live.utt`` and
``turn.end`` carry the number, so the page can drop late sentences of a turn it has left.

A new question while the previous answer has not sent its first sentence yet cancels that answer and
both are answered together, joined with 「；」 (TEACH §5.6): the brain gets the joined text, ``ruling.text``
is only the new question (the page already shows the first one).

``turn.end.resume`` names an utterance only when the question cut one off: the last position the
player reported was inside a lesson utterance (``ms`` short of its length). In the rest between
two utterances, or after the last one, nothing was cut off and ``resume`` is null: the page then
continues from where it stopped instead of replaying a sentence that had already finished. A question
asked while a poll waits is answered with ``resume`` null too: the page goes back to the same poll.

Polls (§3.4): the session reads the server's lesson (``brain.lesson``, with ``Poll.key`` / ``right`` /
``reveal``). Judging is deterministic (``tutor.live.judge``, WP6-C; a conservative stand-in until it
exists). ``right`` / ``reveal`` sentences only ever leave the server inside the ``poll.result`` that
plays them. Answer text lives in session memory only: logs carry the poll id, the outcome and lengths.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import inspect
import logging
import unicodedata
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, TypeAdapter, ValidationError

from contracts import Lesson, Poll, SttPort, Utt
from contracts.session import (
    AsrFinal, Ask, BargeOnset, ErrorMsg, Greet, Halt, LiveUtt, Notice, NoticeCode, PollResult, PollTimeout, Pos,
    Ready, Reply, Resume, ResumeAt, Ruling, TurnEnd, TutorState, Typed, UpMsg, Utter,
)

from ..tts.silent import interp_times
from .asr import BROWSER_ASR
from .brain import AskContext, Brain, BrainFactory
from .echo import is_echo, normalize
from .stt import MAX_AUDIO_BYTES, MAX_AUDIO_MS, fix_terms, hotwords, takes_hotwords, term_fixes

log = logging.getLogger("tutor.voice")

MIN_CHARS = 2  # fewer letters than this is not a question
_NOISE = set("嗯啊哦噢呃额唉诶欸哎呀嘿哈呵唔")
_UP: TypeAdapter[UpMsg] = TypeAdapter(UpMsg)
STT_TIMEOUT_S = 15.0  # one utterance; the page gives up on its own after a while too
THINKING_S = 0.3  # no sentence of the answer by then: tutor.state thinking (a qa branch is instant, no flicker)
JUDGE_TIMEOUT_S = 2.0  # a judge that takes longer reads as unclear (ask again, never wrong)
MERGE = "；"  # joins a question with the one whose answer it cancelled before its first sentence
UNCLEAR_SAY = "你能说一下算出来的数吗？"  # §3.4: the fixed sentence of an unclear answer
QUIET_POLLS = 2  # this many polls in a row closed by timeouts: later polls are not waited for (TEACH §5.3 step 5)
# reserved qa ids (tutor.live.chain.LIVE_QA, tutor.live.brain.FALLBACK; not imported: chain imports this package)
_LIVE_QA = "_live"
_FALLBACK_UTT = "qa._fallback."
# notice texts: fixed, so a notice can never quote a question, an answer or a model's reply
NOTICE_TEXT: dict[str, str] = {
    "model_fallback": "这个问题现场没答好，换成了预先准备的回答",
    "vet_cut": "有几步没有通过核验，已经略去",
    "tts_silent": "语音合成暂时不可用，先看字幕",
    "stt_degraded": "服务端语音识别出了问题，请改用浏览器识别或打字",
    "prep_tail": "这道题只备到这里，后面的步骤先略过",
}
JUDGE_OUTCOMES = ("right", "wrong", "unclear", "question")

Judge = Callable[..., Any]
"""``judge(poll, text, pick) -> verdict`` (sync or async). The verdict is an outcome string (right / wrong /
unclear / question), an ``(outcome, pick)`` pair, or anything with ``outcome`` and ``pick`` (attributes or
keys). Parameters are matched by name (poll, key, text, pick, opts, kind, lesson, via); see ``call_judge``."""


@dataclass
class PollRun:
    """One poll's state in this session (memory only)."""

    tries: int = 0  # wrong answers + timeouts (poll.result.tries)
    timeouts: int = 0  # poll.timeout messages counted
    done: bool = False
    closed_by: str | None = None  # the outcome that closed it: right / wrong / timeout / skipped


def stopgap_judge(poll: Poll, text: str | None, pick: str | None) -> tuple[str, str | None]:
    """Stand-in until ``tutor.live.judge`` (WP6-C) exists: a tapped letter against the key; a text that is
    exactly the answer (its reading, LaTeX or exact form, or the right letter) is right; everything else is
    unclear (§3.4 rule 4: when unsure, ask again; never judge wrong on a guess)."""
    key = poll.key
    if key is None:
        return "unclear", None
    letters = [o.letter for o in poll.opts]
    if pick:
        p = pick.strip().upper()
        if poll.kind != "choice" or p not in letters:
            return "unclear", None
        return ("right" if p == key.letter else "wrong"), p
    said = _plain(text or "")
    if not said:
        return "unclear", None
    if poll.kind == "choice" and said.upper() in letters:
        return ("right" if said.upper() == key.letter else "wrong"), said.upper()
    forms = {_plain(s) for s in (key.expect.spoken, key.expect.latex, key.expect.exact) if s}
    if said in forms:
        return "right", key.letter
    return "unclear", None


def _plain(s: str) -> str:
    """NFKC, no whitespace, no closing punctuation, lower case (minus and decimal points stay)."""
    return "".join(unicodedata.normalize("NFKC", s).split()).strip("。.，,！!？?").lower()


def load_judge() -> Judge:
    """``tutor.live.judge.judge`` when WP6-C is installed, else ``stopgap_judge``."""
    try:
        mod = importlib.import_module("tutor.live.judge")
    except ImportError:
        return stopgap_judge
    fn = getattr(mod, "judge", None)
    return fn if callable(fn) else stopgap_judge


async def call_judge(judge: Judge, poll: Poll, text: str | None, pick: str | None, *,
                     lesson: Lesson | None = None, via: str = "typed") -> tuple[str, str | None]:
    """Run ``judge`` and bring its verdict to ``(outcome, pick)``. Any failure, a timeout or an unknown
    outcome is ``unclear``; a pick that is not a letter of the poll is dropped."""
    by_name = {"poll": poll, "key": poll.key, "text": text, "answer": text, "reply": text, "pick": pick,
               "letter": pick, "opts": poll.opts, "kind": poll.kind, "lesson": lesson, "via": via}
    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    try:
        params = list(inspect.signature(judge).parameters.values())
    except (TypeError, ValueError):
        params = []
    usable = params and all(p.name in by_name or p.default is not inspect.Parameter.empty
                            or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in params)
    if usable:
        for p in params:
            if p.name not in by_name or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            if p.kind is p.POSITIONAL_ONLY:
                args.append(by_name[p.name])
            else:
                kwargs[p.name] = by_name[p.name]
    else:
        args = [poll, text, pick]
    try:
        async with asyncio.timeout(JUDGE_TIMEOUT_S):
            if inspect.iscoroutinefunction(judge):
                res = await judge(*args, **kwargs)
            else:
                res = await asyncio.to_thread(judge, *args, **kwargs)
                if inspect.isawaitable(res):
                    res = await res
    except Exception as e:  # noqa: BLE001 - a broken judge asks again instead of ending the lesson
        log.warning("poll %s: judge failed (%s)", poll.id, type(e).__name__)
        return "unclear", None
    if isinstance(res, str):
        outcome, got = res, None
    elif isinstance(res, tuple):
        outcome, got = (res[0] if res else None), (res[1] if len(res) > 1 else None)
    elif isinstance(res, dict):
        outcome, got = res.get("outcome"), res.get("pick")
    else:
        outcome, got = getattr(res, "outcome", None), getattr(res, "pick", None)
    outcome = getattr(outcome, "value", outcome)
    if outcome not in JUDGE_OUTCOMES:
        return "unclear", None
    letters = {o.letter for o in poll.opts}
    got = got if isinstance(got, str) and got in letters else None
    return outcome, got


def poll_of(utt: str | None) -> str | None:
    """``poll.k1.ask.u1`` → ``k1``; None for any other utterance id."""
    if not utt or not utt.startswith("poll."):
        return None
    parts = utt.split(".")
    return parts[1] if len(parts) >= 3 and parts[1] else None


_OPEN: dict[str, "Session"] = {}  # FIX6 #4: sessions with an open socket, by id (memory only)


def closed_polls(session_id: str, lesson_id: str) -> frozenset[str] | None:
    """The polls session ``session_id`` has closed on lesson ``lesson_id`` (right, reveal, skipped), or None when
    there is no such session on that lesson. ``GET /api/lessons/{id}?session=…`` trims the page copy only for the
    polls still open (FIX6 #4)."""
    s = _OPEN.get(session_id or "")
    if s is None or s.brain is None or s.lesson_id != lesson_id:
        return None
    return frozenset(pid for pid, run in s._runs.items() if run.done)


class Session:
    def __init__(self, ws: WebSocket, brain_factory: BrainFactory, tts_name: str = "none",
                 stt: Callable[[], SttPort | None] | None = None, judge: Judge | None = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self._stt = stt  # v0.4: server recognition of ``utter`` frames (docs/V04-ARCH.md §5.3); None: browser only
        self._ws = ws
        self._factory = brain_factory
        self._tts_name = tts_name
        self._judge = judge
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
        self._utter: Utter | None = None  # announced, its binary frame not received yet
        self._utter_refused: str | None = None  # error code to answer the coming binary frame with
        self._asr_task: asyncio.Task[None] | None = None
        # v0.6
        self.turn = 0  # number of the latest commit
        self._turn_text = ""  # the question (joined) the open turn answers
        self._turn_sent = 0  # sentences of the open turn sent so far
        self._turn_poll: str | None = None  # the open turn answers a question asked while this poll waited
        self._unanswered: str | None = None  # cancelled before its first sentence: joined to the next question
        self._tutor: Literal["thinking", "speaking", "idle"] = "idle"
        self._think: asyncio.Task[None] | None = None
        self._polls: dict[str, Poll] = {}
        self._runs: dict[str, PollRun] = {}
        self._polling: str | None = None  # the poll the page is waiting on (or came back to after a question)
        # FIX6 #5: how far the lesson has been heard. A poll is open to replies / timeouts only once the player has
        # reached it: a lesson position at or past the last sentence of its ``after`` stanza, or its question heard
        # playing; never on demand right after greet (its reveal would hand out the answer before it is asked)
        self._order: dict[str, int] = {}  # lesson utt id → index in the lesson
        self._end_of: dict[str, int] = {}  # stanza id → index of its last utt
        self._furthest = -1
        self._asked: set[str] = set()  # polls whose question the player reported playing
        self._indexed: Lesson | None = None  # the lesson the maps above were built from (FIX6 #2)
        self._quiet = 0  # polls in a row closed by timeouts
        self._unclear: dict[str, Utt | None] = {}  # poll id → its voiced fixed sentence (None: not voiced)
        self._hot: list[str] = []  # ASR hotwords of the lesson
        self._fixes: list[tuple[str, str]] = []
        self._noticed: set[str] = set()  # once-per-session notices already sent
        self._tts_down = False

    # ------------------------------------------------------------------ loop

    async def run(self) -> None:
        await self._ws.accept()
        _OPEN[self.id] = self
        try:
            while True:
                frame = await self._ws.receive()
                if frame.get("type") == "websocket.disconnect":
                    break
                data = frame.get("bytes")
                if data is not None:
                    await self._audio(data)
                    continue
                if self._utter is not None or self._utter_refused is not None:
                    # the announced audio never came: forget it (the page moved on)
                    self._utter, self._utter_refused = None, None
                try:
                    msg = _UP.validate_json(frame.get("text") or "")
                except ValidationError as e:
                    await self._error("bad_message", e.errors(include_url=False, include_input=False)[0]["msg"])
                    continue
                await self._handle(msg)
        except WebSocketDisconnect:
            pass
        finally:
            _OPEN.pop(self.id, None)
            await self._cancel_answer(quiet=True)
            await self._cancel_asr()
            log.info("session %s closed", self.id)

    async def _handle(self, msg: BaseModel) -> None:
        if isinstance(msg, Greet):
            await self._greet(msg)
            return
        if self.brain is None:
            await self._error("no_greet", "send greet first")
            return
        if isinstance(msg, (Pos, Reply, PollTimeout, Ask, Typed)):
            self._refresh()
        if isinstance(msg, Pos):
            self._pos = msg
            self._heard(msg.utt, msg.ms, msg.stanza if msg.state != "answering" else None)
            await self._poll_pos(msg)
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
            self._unanswered = None  # the student let the question go
            await self._end_turn()
        elif isinstance(msg, Utter):
            await self._announce(msg)
        elif isinstance(msg, Reply):
            await self._reply(msg)
        elif isinstance(msg, PollTimeout):
            await self._timeout(msg)

    # ------------------------------------------------------------------ server recognition (v0.4)

    async def _announce(self, msg: Utter) -> None:
        """``utter``: the next frame is the audio. Checked here so a refusal costs no upload work
        on our side; the binary frame is still read and dropped."""
        await self._cancel_asr()  # a newer question replaces one still being recognised
        self._utter, self._utter_refused = msg, None
        if self._stt_engine() is None:
            self._utter_refused = "asr_unavailable"
        elif msg.bytes > MAX_AUDIO_BYTES or msg.ms > MAX_AUDIO_MS or msg.bytes <= 44:
            self._utter_refused = "audio_too_long" if msg.bytes > 44 else "bad_message"

    async def _audio(self, data: bytes) -> None:
        """A binary frame: only valid right after ``utter``. The audio stays in memory: it is handed
        to the recogniser and dropped; it is never written to disk or logged."""
        msg, refused = self._utter, self._utter_refused
        self._utter, self._utter_refused = None, None
        if msg is None:
            await self._error("bad_message", "binary frame without utter")
            return
        if refused == "asr_unavailable":
            await self._error("asr_unavailable", "服务端没有配置语音识别，请用浏览器识别或打字")
            return
        if refused == "audio_too_long" or len(data) > MAX_AUDIO_BYTES:
            await self._error("audio_too_long", f"一次最多录 {MAX_AUDIO_MS // 1000} 秒")
            return
        if refused or len(data) != msg.bytes:
            await self._error("bad_message", "audio frame does not match utter")
            return
        engine = self._stt_engine()
        if engine is None:
            await self._error("asr_unavailable", "服务端没有配置语音识别，请用浏览器识别或打字")
            return
        self._asr_task = asyncio.create_task(self._recognise(engine, msg, data))

    async def _recognise(self, engine: SttPort, msg: Utter, audio: bytes) -> None:
        extra: dict[str, Any] = {"hotwords": self._hot} if self._hot and takes_hotwords(engine) else {}
        try:
            async with asyncio.timeout(STT_TIMEOUT_S):
                res = await engine.transcribe(audio, msg.mime, language="zh", **extra)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - reported to the page, which falls back to typing
            code = getattr(e, "code", None) or ("timeout" if isinstance(e, TimeoutError) else type(e).__name__)
            log.info("session %s: asr failed (%s, %d ms of audio)", self.id, code, msg.ms)
            public = getattr(e, "public", None) or "语音识别失败，请再说一次或打字"
            await self._error("asr_failed", public)
            await self._notice_once("stt_degraded")
            return
        finally:
            del audio
        text = fix_terms(res.text.strip(), self._fixes)
        log.info("session %s: asr %d ms → %d chars", self.id, msg.ms, len(text))
        await self._send(AsrFinal(t="asr.final", id=msg.id, text=text))

    async def _cancel_asr(self) -> None:
        task, self._asr_task = self._asr_task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def _stt_engine(self) -> SttPort | None:
        try:
            return self._stt() if self._stt is not None else None
        except Exception:  # noqa: BLE001 - a broken settings file must not end the session
            log.exception("session %s: stt lookup failed", self.id)
            return None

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
            self._index(lesson)
            if self._polls and self._judge is None:
                # import the judge (SymPy) now, off the loop, so the first answer is not the slow one
                self._judge = await asyncio.to_thread(load_judge)
            try:
                self._hot = hotwords(lesson)
                self._fixes = term_fixes(lesson, self._hot)
            except Exception:  # noqa: BLE001 - hotwords are a nicety
                log.exception("session %s: hotwords failed", self.id)
        log.info("session %s: lesson %s caps %s, %d polls", self.id, msg.lesson_id, msg.caps.model_dump(),
                 len(self._polls))
        stt = self._stt_name()
        await self._send(Ready(
            t="ready", session=self.id,
            asr=(stt or BROWSER_ASR) if msg.caps.asr == "server" else BROWSER_ASR if msg.caps.asr == "speech" else "none",
            tts=getattr(brain, "tts_name", self._tts_name),
            model=getattr(brain, "name", "unknown"),
            stt=stt,
            tier=lesson.tier if isinstance(lesson, Lesson) else None,  # v0.5: the page shows the vet legend for general
        ))

    def _index(self, lesson: Lesson) -> None:
        """What the session needs of the server lesson: sentences (echo, resume points), order (FIX6 #5), polls."""
        self._indexed = lesson
        self._order, self._end_of = {}, {}
        for stanza in lesson.stanzas:
            for utt in stanza.utts:
                self._says[utt.id] = utt.say
                self._stanza_of[utt.id] = stanza.id
                self._dur_of[utt.id] = utt.dur
                self._order[utt.id] = len(self._order)
            if stanza.utts:
                self._end_of[stanza.id] = self._order[stanza.utts[-1].id]
        for qa in lesson.qas:  # answers and fillers the page may play on its own
            for utt in qa.utts:
                self._says[utt.id] = utt.say
                self._live_ids.add(utt.id)
        self._polls = {}
        for poll in lesson.polls:  # v0.6: the server's copy, with key / right / reveal
            self._polls[poll.id] = poll
            for utt in poll.ask + poll.hint + poll.right + poll.reveal:
                self._says[utt.id] = utt.say  # echo detection only; never logged

    def _refresh(self) -> None:
        """FIX6 #2: a lesson still being prepared grows while it plays (more stanzas, their polls; the ready lesson at
        the end). A brain with ``refresh()`` hands over its latest lesson, and the session indexes it again."""
        refresh = getattr(self.brain, "refresh", None)
        if not callable(refresh):
            return
        try:
            lesson = refresh()
        except Exception:  # noqa: BLE001 - keep what we have
            log.exception("session %s: lesson refresh failed", self.id)
            return
        if isinstance(lesson, Lesson) and lesson is not self._indexed:
            n = len(self._polls)
            self._index(lesson)
            log.info("session %s: lesson grew to %d stanzas, %d polls (was %d)", self.id, len(lesson.stanzas),
                     len(self._polls), n)

    def _stt_name(self) -> str | None:
        engine = self._stt_engine()
        return getattr(engine, "name", None) if engine is not None else None

    def _heard(self, utt: str | None, ms: int, stanza: str | None = None) -> None:
        """The player is ``ms`` into ``utt``. Lesson utterances (not live ones) move the resume point.

        The play state is deliberately not looked at: the page pauses before it sends a question,
        so the last position before an ``ask`` always says "paused". What tells a cut-off sentence
        from a finished one is ``ms``: the player reports the full length of the utterance while
        it rests after it (between sentences, and when the lesson is over). A poll's sentences never
        move it either (v0.6: after a poll the lesson goes on with the next stanza, not a replay)."""
        if not utt:
            return
        if not self._recent or self._recent[-1] != utt:
            self._recent.append(utt)
        if utt in self._live_ids or utt.startswith("qa.") or utt.startswith("poll."):
            return
        stanza = self._stanza_of.get(utt, stanza)
        if not stanza:
            return
        if utt in self._order:
            self._furthest = max(self._furthest, self._order[utt])
        self._at = ResumeAt(stanza=stanza, utt=utt)
        dur = self._dur_of.get(utt)
        self._cut = dur is None or ms < dur  # unknown length: the page decides (it ignores an earlier point)
        if utt in self._stanza_of:
            self._polling = None  # back in the lesson

    # ------------------------------------------------------------------ questions

    async def _ask(self, text: str, via: Literal["speech", "typed"]) -> None:
        assert self.brain is not None
        await self._cancel_answer()
        halt_by, self._halt_by = self._halt_by, None
        if via == "speech":
            text = fix_terms(text, self._fixes)
        reason = self._reject(text, via, halt_by)
        if reason:
            self._unanswered = None  # the interruption settles without an answer: back to the lesson
            log.info("session %s: resume (%s), %d chars", self.id, reason, len(text))
            await self._send(Ruling(t="ruling", verdict="resume", reason=reason))
            await self._end_turn()
            return
        poll = self._polling if self._polling and not self._run(self._polling).done else None
        await self._commit(text.strip(), via, poll)

    def _reject(self, text: str, via: str, halt_by: str | None = None, *, least: int = MIN_CHARS,
                echo: bool = True) -> str | None:
        """Why this is not a question (empty, noise, echo), or None. A poll answer may be one letter
        ("5", "B") and is not checked for echo: the tutor is silent while a poll waits."""
        letters = normalize(text)
        if len(letters) < least:
            return "empty"
        if set(letters) <= _NOISE:
            return "noise"
        if (echo and via == "speech" and halt_by != "button"
                and is_echo(text, [self._says.get(u, "") for u in self._recent])):
            return "echo"  # a button halt pauses playback before listening starts: nothing to echo
        return None

    async def _commit(self, text: str, via: Literal["speech", "typed"], poll: str | None = None) -> None:
        """``ruling.commit`` and the answer. ``poll``: the question was asked while that poll waited."""
        assert self.brain is not None
        shown = text
        if self._unanswered:  # TEACH §5.6: the cancelled question had no sentence yet: answer both at once
            if self._history and self._history[-1][0] == self._unanswered:
                self._history.pop()
            text = f"{self._unanswered}{MERGE}{text}"
            log.info("session %s: joined with the unanswered question, %d chars", self.id, len(text))
        self._unanswered = None
        at = self._at
        run = self._run(poll) if poll else None
        ctx = AskContext(
            session=self.id, lesson_id=self.lesson_id, via=via,
            stanza=at.stanza if at else None, utt=at.utt if at else None,
            ms=self._pos.ms if self._pos else 0,
            state="polling" if poll else (self._pos.state if self._pos else "playing"),
            history=list(self._history),
            poll=poll, tries=run.tries if run else 0,
            closed=tuple(pid for pid, r in self._runs.items() if r.done),
        )
        qa = None
        match = getattr(self.brain, "match", None)
        if match is not None:
            qa = match(text, ctx)
            if inspect.isawaitable(qa):
                qa = await qa
        self._history.append((text, qa))
        self.turn += 1
        turn = self.turn
        log.info("session %s: commit turn %d (%s, %d chars%s) → %s", self.id, turn, via, len(text),
                 f", poll {poll}" if poll else "", qa)
        await self._send(Ruling(t="ruling", verdict="commit", text=shown, qa=qa, turn=turn))
        self._turn_open = True
        self._turn_text, self._turn_sent, self._turn_poll = text, 0, poll
        self._think = asyncio.create_task(self._think_later(turn))
        self._task = asyncio.create_task(self._answer(text, ctx, turn, qa))

    async def _think_later(self, turn: int) -> None:
        await asyncio.sleep(THINKING_S)
        if turn == self.turn and self._turn_open and self._turn_sent == 0:
            await self._state("thinking")

    async def _answer(self, text: str, ctx: AskContext, turn: int, qa: str | None) -> None:
        assert self.brain is not None
        fell_back = noticed = False
        try:
            async with contextlib.aclosing(self.brain.answer(text, ctx)) as items:
                seq = 0
                async for item in items:
                    if isinstance(item, Notice):  # v0.6: a brain may report a fallback or a cut
                        noticed = noticed or item.code == "model_fallback"
                        await self._notice(item.code)
                        continue
                    if isinstance(item, TutorState):
                        continue  # the session reports its own state
                    utt: Utt = item
                    if self._turn_sent == 0:
                        self._stop_thinking()
                        if self._tutor == "thinking":
                            await self._state("speaking")
                    self._live_ids.add(utt.id)
                    self._says[utt.id] = utt.say
                    fell_back = fell_back or utt.id.startswith(_FALLBACK_UTT)
                    await self._send(LiveUtt(t="live.utt", seq=seq, utt=utt, turn=turn))
                    self._turn_sent += 1
                    seq += 1
        except Exception as e:  # noqa: BLE001 - the lesson must go on
            log.exception("session %s: brain failed", self.id)
            await self._error("brain_failed", f"{type(e).__name__}: {e}")
        self._stop_thinking()
        await self._state("idle")
        if fell_back and qa == _LIVE_QA and not noticed:
            await self._notice("model_fallback")  # the model's answer was dropped for the lesson's _fallback
        await self._check_tts()
        await self._end_turn()

    def _stop_thinking(self) -> None:
        think, self._think = self._think, None
        if think is not None and think is not asyncio.current_task():
            think.cancel()

    async def _cancel_answer(self, quiet: bool = False) -> None:
        task, self._task = self._task, None
        self._stop_thinking()
        if task is None:
            return
        task.cancel()  # no effect when it has finished
        (result,) = await asyncio.gather(task, return_exceptions=True)
        if isinstance(result, Exception):  # e.g. the socket closed while a sentence was being sent
            log.debug("session %s: answer ended with %r", self.id, result)
        if self._turn_open and self._turn_sent == 0 and self._turn_text:
            self._unanswered = self._turn_text  # nothing of it was said: the next question takes it along
        if not quiet:
            await self._state("idle")

    async def _end_turn(self) -> None:
        if self._turn_open:
            self._turn_open = False
            resume = None if self._turn_poll else (self._at if self._cut else None)
            await self._send(TurnEnd(t="turn.end", resume=resume, turn=self.turn))

    # ------------------------------------------------------------------ polls (v0.6)

    def _run(self, poll_id: str) -> PollRun:
        run = self._runs.get(poll_id)
        if run is None:
            run = self._runs[poll_id] = PollRun()
        return run

    def _reached(self, poll: Poll) -> bool:
        """FIX6 #5: the player has got to this poll (see ``_furthest`` / ``_asked``)."""
        end = self._end_of.get(poll.after)
        return poll.id in self._asked or (end is not None and self._furthest >= end)

    async def _poll_pos(self, msg: Pos) -> None:
        """``pos{state: polling}`` on a poll sentence: the page waits for an answer to that poll. After
        ``QUIET_POLLS`` polls in a row went unanswered, a new poll is revealed at once (``skipped``). A poll
        the player has not reached yet is not opened (FIX6 #5)."""
        pid = poll_of(msg.utt)
        poll = self._polls.get(pid or "")
        if poll is None:
            return
        if msg.state == "playing" and msg.utt in {u.id for u in poll.ask}:
            self._asked.add(poll.id)
        if msg.state != "polling":
            return
        if not self._reached(poll):
            log.info("session %s: poll %s not reached yet, not opened", self.id, poll.id)
            return
        self._polling = poll.id
        fresh = poll.id not in self._runs
        run = self._run(poll.id)
        if fresh and self._quiet >= QUIET_POLLS:
            run.done, run.closed_by = True, "skipped"
            self._polling = None
            log.info("session %s: poll %s skipped (%d unanswered in a row)", self.id, poll.id, self._quiet)
            await self._send(PollResult(t="poll.result", poll=poll.id, outcome="skipped", play="reveal", tries=0,
                                        utts=list(poll.reveal)))

    async def _poll_for(self, poll_id: str) -> Poll | None:
        """The poll a reply / timeout may act on: the one the player is waiting on (FIX6 #5), still open."""
        poll = self._polls.get(poll_id)
        if poll is None:
            await self._error("unknown_poll", f"no poll {poll_id!r} in this lesson")
            return None
        if self._run(poll_id).done:
            await self._error("poll_closed", f"poll {poll_id!r} is over")
            return None
        if poll_id != self._polling or not self._reached(poll):
            log.info("session %s: poll %s is not being waited on", self.id, poll_id)
            await self._error("poll_not_open", f"poll {poll_id!r} is not being waited on")
            return None
        return poll

    async def _reply(self, msg: Reply) -> None:
        """``reply``: judge the answer. The text never reaches a log."""
        assert self.brain is not None
        poll = await self._poll_for(msg.poll)
        if poll is None:
            return
        await self._cancel_answer()
        self._unanswered = None
        await self._end_turn()  # a question asked during the poll is over: its answer is cancelled
        self._polling = poll.id
        run = self._run(poll.id)
        text = msg.text
        if text is not None and msg.via == "speech":
            text = fix_terms(text, self._fixes)
        letters = {o.letter for o in poll.opts}
        if msg.pick is not None and msg.pick not in letters:
            outcome, pick = "unclear", None  # an open poll has no options; not a letter of this one
        elif msg.pick is None and (text is None or self._reject(text, msg.via, least=1, echo=False) is not None):
            outcome, pick = "unclear", None  # nothing, or only a filler sound
        else:
            judge = self._judge or load_judge()
            lesson = getattr(self.brain, "lesson", None)
            outcome, pick = await call_judge(judge, poll, text, msg.pick,
                                             lesson=lesson if isinstance(lesson, Lesson) else None, via=msg.via)
            if pick is None and msg.pick:
                pick = msg.pick
            if outcome == "question" and not (text and text.strip()):
                outcome = "unclear"  # a tap is never a question
        log.info("session %s: poll %s reply (%s, %d chars) → %s", self.id, poll.id, msg.via, len(text or ""), outcome)
        if outcome == "right":
            await self._close(poll, run, "right", "right", list(poll.right), pick)
        elif outcome == "wrong":
            run.tries += 1
            if run.tries >= 2:
                await self._close(poll, run, "wrong", "reveal", list(poll.reveal), pick)
            else:
                await self._send(PollResult(t="poll.result", poll=poll.id, outcome="wrong", play="hint",
                                            tries=run.tries, pick=pick))
        elif outcome == "question":
            await self._send(PollResult(t="poll.result", poll=poll.id, outcome="question", play="none",
                                        tries=run.tries))
            await self._commit((text or "").strip(), "typed" if msg.via == "typed" else "speech", poll.id)
        else:
            utt = await self._unclear_line(poll)
            await self._send(PollResult(t="poll.result", poll=poll.id, outcome="unclear", play="none",
                                        tries=run.tries, utts=[utt] if utt is not None else None))

    async def _timeout(self, msg: PollTimeout) -> None:
        """``poll.timeout{n}``: first a hint, then the answer. A repeated or late timeout is ignored."""
        poll = self._polls.get(msg.poll)
        if poll is None:
            await self._error("unknown_poll", f"no poll {msg.poll!r} in this lesson")
            return
        run = self._run(poll.id)
        if run.done or msg.n <= run.timeouts:
            log.info("session %s: poll %s timeout %d ignored", self.id, poll.id, msg.n)
            return
        if await self._poll_for(poll.id) is None:  # FIX6 #5: only the poll being waited on times out
            return
        self._polling = poll.id
        run.timeouts += 1
        run.tries += 1
        log.info("session %s: poll %s timeout %d → tries %d", self.id, poll.id, run.timeouts, run.tries)
        if run.tries >= 2:
            await self._close(poll, run, "timeout", "reveal", list(poll.reveal), None)
        else:
            await self._send(PollResult(t="poll.result", poll=poll.id, outcome="timeout", play="hint",
                                        tries=run.tries))

    async def _close(self, poll: Poll, run: PollRun, outcome: Literal["right", "wrong", "timeout"],
                     play: Literal["right", "reveal"], utts: list[Utt], pick: str | None) -> None:
        run.done, run.closed_by = True, outcome
        self._polling = None
        self._quiet = self._quiet + 1 if outcome == "timeout" else 0
        if not utts:
            log.warning("session %s: poll %s has no %s sentences in the server lesson", self.id, poll.id, play)
        await self._send(PollResult(t="poll.result", poll=poll.id, outcome=outcome, play=play, tries=run.tries,
                                    pick=pick, utts=utts))

    async def _unclear_line(self, poll: Poll) -> Utt | None:
        """The fixed sentence, voiced by the brain's optional ``voice(utt, session)`` (once per poll), else
        None: the page shows the text it has built in."""
        if poll.id in self._unclear:
            return self._unclear[poll.id]
        voice = getattr(self.brain, "voice", None)
        line: Utt | None = None
        if callable(voice):
            times, dur = interp_times(UNCLEAR_SAY)
            silent = Utt(id=f"poll.{poll.id}.unclear.u1", say=UNCLEAR_SAY, audio=None, dur=dur, timing="interp",
                         times=times, ops=[])
            try:
                got = voice(silent, self.id)
                if inspect.isawaitable(got):
                    got = await got
                line = got if isinstance(got, Utt) else None
            except Exception as e:  # noqa: BLE001 - the page shows the sentence instead
                log.info("session %s: unclear line not voiced (%s)", self.id, type(e).__name__)
        self._unclear[poll.id] = line
        return line

    # ------------------------------------------------------------------ tutor.state, notice (v0.6)

    async def _state(self, state: Literal["thinking", "speaking", "idle"]) -> None:
        if state == self._tutor:
            return
        prev, self._tutor = self._tutor, state
        try:
            await self._send(TutorState(t="tutor.state", state=state))
        except asyncio.CancelledError:
            self._tutor = prev  # cancelled before it went out (the first sentence came): the page never saw it
            raise
        except Exception:  # noqa: BLE001 - the socket may be closing
            pass

    async def _notice(self, code: NoticeCode) -> None:
        log.info("session %s: notice %s", self.id, code)
        await self._send(Notice(t="notice", code=code, text=NOTICE_TEXT[code]))

    async def _notice_once(self, code: NoticeCode) -> None:
        if code not in self._noticed:
            self._noticed.add(code)
            await self._notice(code)

    def _tts_degraded(self) -> bool:
        flag = getattr(self.brain, "tts_degraded", None)
        if flag is None:
            tts = getattr(self.brain, "tts", None)
            flag = getattr(tts, "degraded", False) if tts is not None and hasattr(tts, "synthesize") else False
        try:
            return bool(flag() if callable(flag) else flag)
        except Exception:  # noqa: BLE001
            return False

    async def _check_tts(self) -> None:
        """``tts_silent`` once each time the answer voice goes down (``FallbackTts.degraded``)."""
        down = self._tts_degraded()
        if down and not self._tts_down:
            await self._notice("tts_silent")
        self._tts_down = down

    # ------------------------------------------------------------------ sending

    async def _send(self, msg: BaseModel) -> None:
        async with self._send_lock:
            await self._ws.send_text(msg.model_dump_json())

    async def _error(self, code: str, message: str) -> None:
        await self._send(ErrorMsg(t="error", code=code, message=message))


def create_router(brain_factory: BrainFactory, *, tts_name: str = "none", path: str = "/ws/session",
                  stt: Callable[[], SttPort | None] | None = None,
                  on_close: Callable[[str], None] | None = None, judge: Judge | None = None) -> APIRouter:
    """``app.include_router(create_router(lambda lesson_id: MyBrain(lesson_id)))``.

    ``brain_factory(lesson_id)`` runs once per connection, on ``greet``; it may be async and
    should raise ``LookupError`` for an unknown lesson. ``tts_name`` is reported in ``ready.tts``
    unless the brain has its own ``tts_name``. ``stt()`` (v0.4) returns the server speech recogniser
    for ``utter`` frames, or None; it is asked on every greet, so a settings change applies to the
    next session. ``on_close(session_id)`` runs when the socket closes (FIX4 #12: the session's
    answer audio is dropped then). ``judge`` (v0.6): the poll judge; default ``tutor.live.judge.judge``
    when it exists, else ``stopgap_judge``."""
    router = APIRouter()

    @router.websocket(path)
    async def ws_session(ws: WebSocket) -> None:
        session = Session(ws, brain_factory, tts_name, stt, judge)
        try:
            await session.run()
        finally:
            if on_close is not None:
                on_close(session.id)

    return router
