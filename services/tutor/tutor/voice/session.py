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
    v0.7 (§6.7, docs/handoff/V07-contracts.md, WP7-F):
    greet{caps.asr: stream}       → ready.stream{asr, tts: false}: asr true when a streaming recogniser exists
    caps.update{caps}             the page's capabilities changed (late microphone, Silero); no reply
    utter.open{id} + PCM frames   → asr.partial{id} … (150 ms apart) → utter.close{id, end|max} → asr.final{id}
    utter.close{id, abort}        drop the audio; nothing is sent for that id

    v0.8 (§5.7, §6.6–6.7, docs/handoff/V08-0.md §7, WP8-A):
    greet{caps.tts: stream}       → ready.stream.tts true when the session has a streaming voice (StreamTtsPort)
    a live answer, streamed       → live.utt{stream, utt{audio: null, timing: interp}} → binary frames
                                    [stream u32 BE, sample0 u32 BE, PCM16LE 24 kHz] … → live.times? → live.sealed

    v1.1 (docs/V11-ARCH.md §6.1–6.2, WP11-5):
    greet{caps.draw}              told to the brain factory (``CLIENT_CAPS``) and to a brain with a ``draw`` flag
    a live answer that draws      → live.fig{turn, name, fig|add} before the live.utt that first uses it

Live figures (``LiveFig``): a brain may yield one between its sentences. The session stamps the turn on it and sends
it through the same queue as the sentences (the speaker's ``outbox`` when streaming), so it leaves before the next
``live.utt`` (a streamed sentence waits for its first audio). A figure is not a sentence: it does not count in
``_turn_sent`` (a question cancelled after a figure and before any sentence is still joined to the next one), does
not take the seq of a sentence and does not switch ``tutor.state`` to speaking. A figure of a turn that was
interrupted (halt, a new commit, resume) is never sent. Logs carry the figure's name and kind only. Learner evidence
does not look at figures: the same answer with and without them records the same rows.

Streamed voice (``_speak``): only for a page that said ``caps.tts == "stream"`` and when ``ready.stream.tts`` was
true. The answer's sentences are compiled, vetted and opened as voice streams by ``tutor.live.answerer`` (the only
place a sentence reaches ``tts.stream``; ``STREAM_SINK`` tells it this session takes streams). While the brain goes
on compiling the next sentence, a speaker task sends the sentences in order: a streamed sentence's ``live.utt``
(with its new stream number, 1, 2, … never reused, never 0) goes out the moment its first audio is in hand, then
its audio as binary frames of at most ``STREAM_MAX_PAYLOAD`` bytes with ``sample0`` counting samples from 0,
``live.times`` once when the engine gave words, ``live.sealed{dur = samples / 24}`` after the last frame. A stream
that fails before any audio is voiced whole instead (``StreamedUtt.fallback``: ``live.utt`` without ``stream``, an
audio URL or silent); one that fails later is sealed early with the real length. A cancelled turn (halt, a new
commit, resume, disconnect) stops its streams: no more frames, no ``live.sealed``. The server keeps at most
``STREAM_LEAD_MS`` of audio ahead of the page's playback (estimated from the time since the turn's first frame).
PCM lives only in the stream's memory queue; logs carry stream numbers, sample counts and milliseconds.
``tts_stats`` keeps per-session counts and, per stream, compiled sentence → first frame sent (ms).

Streams (``StreamRun``): the PCM frames of an ``utter.open`` go only into that run: a queue drained by its own
task into ``SttStream.feed`` and an in-memory copy (at most ``UTTER_MAX_BYTES``, 20 s) kept for the fallback;
nothing touches the disk or a log (ids, byte counts and lengths only). The 20 s cap closes the run as ``max``
(later frames of that id are dropped silently); 5 s without a frame closes it as ``end``. When the streaming
recogniser cannot open, a feed or close raises, the connection drops or an error event arrives, the run goes on
collecting and, at close, the copy is wrapped in WAV and given to the whole-utterance ``SttPort`` (``notice
stt_degraded`` once); if that fails too: ``error{asr_failed, id}``. A provider that refuses for good (no realtime
endpoint, bad key, …) is not opened again in this session. The page still sends ``ask`` / ``reply`` with the
``asr.final`` text; a partial that stays the same for ``PARTIAL_GAP_MS`` is matched early (``brain.match``,
local only, the model is never started early) and, when the final text and the context are the same, the
``ask`` commits that branch without matching again.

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
import json
import logging
import time
import unicodedata
import uuid
from collections import deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, TypeAdapter, ValidationError

from contracts import Lesson, Poll, SttPort, Utt
from contracts.ports import StreamSttPort, StreamTtsPort, SttStream, TtsWord
from contracts.session import (
    PARTIAL_GAP_MS, STREAM_MAX_PAYLOAD, STREAM_RATE, UTTER_MAX_BYTES, UTTER_MAX_FRAME_BYTES, UTTER_RATE, AsrFinal,
    AsrPartial, Ask, BargeOnset, CapsUpdate, ClientCaps, ErrorMsg, Greet, Halt, LiveFig, LiveSealed, LiveTimes, LiveUtt,
    Notice,
    NoticeCode, PollResult, PollTimeout, Pos, Ready, ReadyStream, Reply, Resume, ResumeAt, Ruling, TurnEnd, TutorState,
    Typed, UpMsg, Utter, UtterClose, UtterOpen, pack_stream_frame,
)

from ..tts.silent import interp_times
from ..tts.wav import pcm_to_wav
from .asr import BROWSER_ASR
from .brain import AskContext, Brain, BrainFactory
from .echo import is_echo, normalize
from .stream_stt import stream_for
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
# v0.7 streams (docs/handoff/V07-contracts.md §4.6–4.7)
STREAM_OPEN_S = 8.0  # StreamSttPort.open; slower is a failure (and an open still pending at utter.close is abandoned)
STREAM_IDLE_S = 5.0  # an open stream without a frame for this long is closed as ``end``
HOTWORD_CHARS = 200  # hotwords handed to StreamSttPort.open, in all
STREAM_GIVE_UP = {"auth", "forbidden", "not_found", "unsupported", "not_configured", "bad_request", "invalid_url",
                  "quota"}  # an open() failing with these is not retried in this session
# an open() failing with these (or still pending when the utterance closed, ``stall``) may be passing trouble; this
# many in a row and the session stops trying (an endpoint that accepts the socket and never answers would otherwise
# cost every utterance a fallback after it)
STREAM_STALL = {"timeout", "unreachable", "server", "invalid_response", "stall"}
STREAM_STALL_MAX = 2
STREAM_STALL_S = 1.5  # an open still pending this long when the utterance closes counts as a stall
# v0.8 streamed voice (docs/handoff/V08-0.md §7)
STREAM_FIRST_S = 4.0  # a voice stream without audio by then is voiced whole instead
STREAM_TOTAL_S = 60.0  # one streamed sentence, first frame to last
STREAM_LEAD_MS = 10_000  # audio sent ahead of the page's (estimated) playback, at most (TEACH §6.3.4)
# v1.1 (docs/V11-ARCH.md §6, §8.1): the page's greet.caps while the brain factory runs for that greet; the factory
# reads ``CLIENT_CAPS.get()`` (None outside a greet) to build an answerer that draws only when ``caps.draw``
CLIENT_CAPS: ContextVar[ClientCaps | None] = ContextVar("client_caps", default=None)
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


@dataclass
class StreamRun:
    """One ``utter.open`` stream (v0.7). Memory only; ``pcm`` is cleared when the run ends."""

    id: str
    pre_ms: int
    queue: asyncio.Queue  # PCM chunks, then the close reason ("end" / "max")
    pcm: bytearray  # copy for the whole-utterance fallback, at most UTTER_MAX_BYTES
    nbytes: int = 0
    task: asyncio.Task | None = None
    closed_at: float | None = None  # monotonic time of utter.close (or of the cap / idle close)
    done: bool = False  # asr.final / error sent, or aborted: no more partials
    latest: str = ""  # newest partial text seen
    shown: str = ""  # last asr.partial sent
    shown_at: float = 0.0
    flush: asyncio.Task | None = None  # throttled asr.partial waiting to go out
    steady: asyncio.Task | None = None  # stability timer of ``latest``
    matched: str | None = None  # partial text matched early
    closed: asyncio.Event = field(default_factory=asyncio.Event)  # set with closed_at: a pending open() is abandoned


@dataclass
class EarlyMatch:
    """``brain.match`` run on a stable partial (§6.7). Used by the next speech ``ask`` when the ``asr.final`` text
    was the same and nothing the match depends on changed (``key``)."""

    id: str
    text: str
    qa: str | None
    key: tuple
    final: bool = False  # the asr.final of ``id`` had exactly ``text``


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


@dataclass
class TurnClock:
    """Audio of one turn's streams sent so far, for the lead limit (v0.8)."""

    first_at: float | None = None  # monotonic time of the turn's first frame
    sent_ms: float = 0.0


class Session:
    def __init__(self, ws: WebSocket, brain_factory: BrainFactory, tts_name: str = "none",
                 stt: Callable[[], SttPort | None] | None = None, judge: Judge | None = None,
                 stream_stt: Callable[[], StreamSttPort | None] | None = None,
                 stream_tts: Callable[[], StreamTtsPort | None] | None = None, learner_sink: Any = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self._stt = stt  # v0.4: server recognition of ``utter`` frames (docs/V04-ARCH.md §5.3); None: browser only
        self._stream_stt = stream_stt  # v0.7; None: the streaming twin of ``stt()`` (``stream_for``)
        self._stream_tts = stream_tts  # v0.8; None: the brain's engine of model answers, when it can stream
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
        # v0.7
        self._caps: ClientCaps | None = None
        self._stream_port: StreamSttPort | None = None
        self._streaming = False  # ready.stream.asr
        self._stream_down = False  # the provider refused for good: runs go straight to the whole-utterance path
        self._stream_stalls = 0  # open() failures in a row that may be passing (STREAM_STALL)
        self._open_run: StreamRun | None = None  # receiving PCM frames
        self._runs_live: dict[str, StreamRun] = {}  # open or finishing runs, by id
        self._sink: str | None = None  # frames of this id are dropped silently (finished at the cap, refused)
        self._early: EarlyMatch | None = None
        self.stream_stats: dict[str, int] = {"runs": 0, "fallbacks": 0, "early": 0, "early_used": 0}
        # v0.8
        self._tts_stream = False  # ready.stream.tts: live answers may be streamed to this page
        self._stream_no = 0  # last stream number used (1 … 2**32-1, never reused)
        self.tts_stats: dict[str, Any] = {"streams": 0, "sealed": 0, "early_sealed": 0, "whole": 0, "cancelled": 0,
                                          "first_frame_ms": []}
        # v1.0 (docs/V10-ARCH.md §3, WP10-A): evidence for the learner record. The sink is only ever called (sync,
        # after the message it records was sent); it never sends, awaits or raises into the lesson
        self._learn = learner_sink
        self._play: Any = None  # tutor.learner.evidence.PlayTracker of this connection, from greet on
        self._kinds: dict[str, str] = {}  # stanza id → scheme kind (read / idea / solve / verify / recap)
        self._poll_since: dict[str, tuple[str | None, float]] = {}  # poll id → (sentence, monotonic) the wait began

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
                    v04 = self._utter is not None or self._utter_refused is not None
                    if not v04 and self._open_run is not None:
                        await self._stream_frame(self._open_run, data)
                    elif not v04 and self._sink is not None:
                        pass  # a finished or refused stream: its late frames are dropped silently
                    else:
                        await self._audio(data)
                    continue
                if self._utter is not None or self._utter_refused is not None:
                    # the announced audio never came: forget it (the page moved on)
                    self._utter, self._utter_refused = None, None
                try:
                    msg = _UP.validate_json(frame.get("text") or "")
                except ValidationError as e:
                    sid = _refused_open(frame.get("text") or "")
                    if sid is not None:  # a malformed utter.open: its frames must not each answer bad_message
                        await self._drop_open_run()
                        self._sink = sid
                    await self._error("bad_message", e.errors(include_url=False, include_input=False)[0]["msg"], sid)
                    continue
                await self._handle(msg)
        except WebSocketDisconnect:
            pass
        finally:
            _OPEN.pop(self.id, None)
            self._learn_play()
            await self._cancel_answer(quiet=True)
            await self._cancel_asr()
            await self._drop_streams()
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
            self._learn_pos(msg)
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
            await self._drop_open_run()  # a whole utterance replaces a stream still open
            self._sink = None
            await self._announce(msg)
        elif isinstance(msg, UtterOpen):
            await self._utter_open(msg)
        elif isinstance(msg, UtterClose):
            await self._utter_close(msg)
        elif isinstance(msg, CapsUpdate):
            self._caps = msg.caps  # the whole set; ready.stream is not renegotiated
            log.info("session %s: caps %s", self.id, msg.caps.model_dump())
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

    # ------------------------------------------------------------------ streaming recognition (v0.7)

    def _stream_engine(self) -> StreamSttPort | None:
        try:
            if self._stream_stt is not None:
                return self._stream_stt()
            return stream_for(self._stt_engine())
        except Exception:  # noqa: BLE001 - no streaming then; the whole-utterance path stays
            log.exception("session %s: stream stt lookup failed", self.id)
            return None

    def _stream_hotwords(self) -> list[str] | None:
        out: list[str] = []
        used = 0
        for word in self._hot:
            if used + len(word) > HOTWORD_CHARS:
                break
            out.append(word)
            used += len(word)
        return out or None

    async def _utter_open(self, msg: UtterOpen) -> None:
        await self._drop_open_run()  # a newer stream replaces one still open (no asr.final for it)
        await self._cancel_asr()  # ... and a whole utterance still being recognised
        self._utter, self._utter_refused = None, None
        self._sink = None
        self._early = None
        if not self._streaming:
            self._sink = msg.id
            await self._error("asr_unavailable", "服务端没有配置流式识别", msg.id)
            return
        run = StreamRun(id=msg.id, pre_ms=msg.pre_ms, queue=asyncio.Queue(), pcm=bytearray())
        self._open_run = run
        self._runs_live[run.id] = run
        self.stream_stats["runs"] += 1
        run.task = asyncio.create_task(self._pump(run))

    async def _utter_close(self, msg: UtterClose) -> None:
        run = self._open_run
        if run is not None and run.id == msg.id:
            if msg.reason == "abort":
                log.info("session %s: stream %s aborted (%d ms)", self.id, run.id, run.nbytes // 32)
                await self._drop_open_run()
            else:
                self._close_run(run, msg.reason)
            return
        if self._sink == msg.id:
            self._sink = None  # the page caught up with a stream the server had already finished
        # else: unknown or already finished: ignored (V07-contracts §3.3)

    async def _stream_frame(self, run: StreamRun, data: bytes) -> None:
        """One PCM frame of the open stream: into its queue and its fallback copy, never anywhere else."""
        n = len(data)
        if n == 0 or n % 2 or n > UTTER_MAX_FRAME_BYTES:
            await self._drop_open_run()
            self._sink = run.id
            await self._error("bad_message", f"audio frame of {n} bytes", run.id)
            return
        room = UTTER_MAX_BYTES - run.nbytes
        chunk = data if n <= room else data[:room]
        run.nbytes += len(chunk)
        run.pcm += chunk
        run.queue.put_nowait(chunk)
        if run.nbytes >= UTTER_MAX_BYTES:  # the 20 s cap: finish now; the page's later frames and close are ignored
            self._close_run(run, "max")
            self._sink = run.id

    def _close_run(self, run: StreamRun, reason: str) -> None:
        if self._open_run is run:
            self._open_run = None
        run.closed_at = time.monotonic()
        run.closed.set()
        run.queue.put_nowait(reason)

    async def _drop_open_run(self) -> None:
        run, self._open_run = self._open_run, None
        if run is not None:
            await self._abort_run(run)

    async def _abort_run(self, run: StreamRun) -> None:
        run.done = True
        task = run.task
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        run.pcm.clear()
        self._runs_live.pop(run.id, None)

    async def _drop_streams(self) -> None:
        """Disconnect: every run is aborted and its audio dropped."""
        self._open_run = None
        for run in list(self._runs_live.values()):
            await self._abort_run(run)

    async def _pump(self, run: StreamRun) -> None:
        """Open the streaming recogniser, feed it the run's frames, then close it and send ``asr.final`` —
        or fall back to the whole-utterance recogniser with the in-memory copy."""
        port = None if self._stream_down else self._stream_port
        stream: SttStream | None = None
        reader: asyncio.Task[None] | None = None
        failed = port is None
        why = "down" if port is None else ""
        try:
            if port is not None:
                stream, why = await self._open_stream(port, run)
                failed = stream is None
                if failed:
                    log.info("session %s: stream %s open failed (%s)", self.id, run.id, why)
            if stream is not None:
                reader = asyncio.create_task(self._read_partials(run, stream))
            reason = "end"
            while True:
                try:
                    async with asyncio.timeout(STREAM_IDLE_S):
                        item = await run.queue.get()
                except TimeoutError:
                    reason = "idle"
                    if self._open_run is run:
                        self._open_run = None
                        self._sink = run.id
                    run.closed_at = time.monotonic()
                    run.closed.set()
                    break
                if isinstance(item, str):
                    reason = item
                    break
                if stream is not None and not failed:
                    try:
                        await stream.feed(item)
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        failed, why = True, _code(e)
                        log.info("session %s: stream %s feed failed (%s, %d ms in)", self.id, run.id, why,
                                 run.nbytes // 32)
                        with contextlib.suppress(Exception):
                            await stream.abort()
            text: str | None = None
            if stream is not None and not failed:
                try:
                    async with asyncio.timeout(STT_TIMEOUT_S):
                        res = await stream.close()
                    text = res.text
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    failed, why = True, _code(e)
                    log.info("session %s: stream %s close failed (%s)", self.id, run.id, why)
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                reader = None
            if text is None:
                text = await self._stream_fallback(run)
                if text is None:
                    return
            run.done = True
            for t in (run.flush, run.steady):
                if t is not None:
                    t.cancel()
            text = fix_terms(text.strip(), self._fixes)
            self._settle_early(run, text)
            await self._send(AsrFinal(t="asr.final", id=run.id, text=text))
            took = round((time.monotonic() - run.closed_at) * 1000) if run.closed_at else -1
            log.info("session %s: stream %s %s, %d ms (pre %d) → %d chars, close→final %d ms%s", self.id, run.id,
                     reason, run.nbytes // 32, run.pre_ms, len(text), took, f", fallback ({why})" if failed else "")
        finally:
            run.done = True
            for t in (reader, run.flush, run.steady):
                if t is not None and t is not asyncio.current_task():
                    t.cancel()
            if stream is not None:
                with contextlib.suppress(Exception):
                    await stream.abort()
            run.pcm.clear()
            if self._runs_live.get(run.id) is run:
                del self._runs_live[run.id]

    async def _open_stream(self, port: StreamSttPort, run: StreamRun) -> tuple[SttStream | None, str]:
        """``port.open`` for one run. Once the utterance has closed the open gets at most STREAM_STALL_S from its
        start (a healthy handshake on a short answer still streams), then it is abandoned (``stall``) and the run
        falls back at once instead of waiting up to STREAM_OPEN_S. Returns the stream, or None and why. Refusals
        (STREAM_GIVE_UP) stop streaming for the session; STREAM_STALL_MAX passing failures in a row too."""
        started = time.monotonic()
        opener = asyncio.create_task(port.open(UTTER_RATE, "zh", hotwords=self._stream_hotwords()))
        closed = asyncio.create_task(run.closed.wait())
        why = ""
        try:
            done, _ = await asyncio.wait({opener, closed}, timeout=STREAM_OPEN_S, return_when=asyncio.FIRST_COMPLETED)
            if opener not in done and closed in done:
                left = STREAM_STALL_S - (time.monotonic() - started)
                if left > 0:
                    done, _ = await asyncio.wait({opener}, timeout=left)
            if opener in done:
                try:
                    stream = opener.result()
                except Exception as e:  # noqa: BLE001 - the run goes on and falls back at close
                    why = _code(e)
                else:
                    self._stream_stalls = 0
                    return stream, ""
            elif closed.done():
                why = "stall"
            else:
                why = "timeout"
        finally:
            for t in (opener, closed):
                if not t.done():
                    t.cancel()
            await asyncio.gather(opener, closed, return_exceptions=True)
            if opener.done() and not opener.cancelled() and opener.exception() is None and why:
                # opened just as we gave up: close it, it will not be fed
                with contextlib.suppress(Exception):
                    await opener.result().abort()
        if why in STREAM_GIVE_UP:
            self._stream_down = True
        elif why in STREAM_STALL:
            self._stream_stalls += 1
            if self._stream_stalls >= STREAM_STALL_MAX:
                self._stream_down = True
                log.info("session %s: streaming recogniser stalled %d times in a row; whole utterances from now on",
                         self.id, self._stream_stalls)
        return None, why

    async def _stream_fallback(self, run: StreamRun) -> str | None:
        """The stream failed: the run's own copy, as WAV, to the whole-utterance recogniser. None: an error
        was sent instead."""
        if run.nbytes == 0:
            return ""  # nothing was said into it
        engine = self._stt_engine()
        if engine is None:
            await self._error("asr_failed", "语音识别失败，请再说一次或打字", run.id)
            return None
        self.stream_stats["fallbacks"] += 1
        wav = pcm_to_wav(bytes(run.pcm), UTTER_RATE)
        run.pcm.clear()
        extra: dict[str, Any] = {"hotwords": self._hot} if self._hot and takes_hotwords(engine) else {}
        try:
            async with asyncio.timeout(STT_TIMEOUT_S):
                res = await engine.transcribe(wav, "audio/wav", language="zh", **extra)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - reported to the page, which falls back to typing
            log.info("session %s: stream %s fallback failed (%s)", self.id, run.id, _code(e))
            public = getattr(e, "public", None) or "语音识别失败，请再说一次或打字"
            await self._error("asr_failed", public, run.id)
            await self._notice_once("stt_degraded")
            return None
        finally:
            del wav
        await self._notice_once("stt_degraded")
        return res.text

    async def _read_partials(self, run: StreamRun, stream: SttStream) -> None:
        try:
            async for raw in stream.partials():
                if run.done:
                    return
                text = fix_terms((raw or "").strip(), self._fixes)
                if text:
                    self._offer_partial(run, text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - partials are subtitles; the final still comes from close()
            log.debug("session %s: partials of %s ended (%s)", self.id, run.id, type(e).__name__)

    def _offer_partial(self, run: StreamRun, text: str) -> None:
        """Throttle to one ``asr.partial`` per ``PARTIAL_GAP_MS`` (the latest text wins) and watch for a stable
        guess: the same text reported twice in a row, or unchanged for ``PARTIAL_GAP_MS``."""
        gap = PARTIAL_GAP_MS / 1000
        if text == run.latest:
            if run.steady is None or run.steady.done():
                run.steady = asyncio.create_task(self._stable_async(run, text))
        else:
            run.latest = text
            if run.steady is not None:
                run.steady.cancel()
            run.steady = asyncio.create_task(self._steady_later(run, text, gap))
        if text == run.shown or (run.flush is not None and not run.flush.done()):
            return  # already shown, or a flush is pending and will take the latest text
        wait = max(0.0, run.shown_at + gap - time.monotonic())
        run.flush = asyncio.create_task(self._flush_partial(run, wait))

    async def _flush_partial(self, run: StreamRun, wait: float) -> None:
        if wait > 0:
            await asyncio.sleep(wait)
        text = run.latest
        if run.done or not text or text == run.shown:
            return
        run.shown, run.shown_at = text, time.monotonic()
        with contextlib.suppress(Exception):
            await self._send(AsrPartial(t="asr.partial", id=run.id, text=text))

    async def _steady_later(self, run: StreamRun, text: str, wait: float) -> None:
        await asyncio.sleep(wait)
        if not run.done and run.latest == text:
            await self._stable_async(run, text)

    async def _stable_async(self, run: StreamRun, text: str) -> None:
        """§6.7: a stable partial of at least two letters is matched now (``brain.match`` only: local, never the
        model); the result waits for the ``asr.final`` and the ``ask``."""
        if run.done or run.matched == text or self.brain is None:
            return
        letters = normalize(text)
        match = getattr(self.brain, "match", None)
        if match is None or len(letters) < MIN_CHARS or set(letters) <= _NOISE:
            return
        run.matched = text
        poll = self._polling if self._polling and not self._run(self._polling).done else None
        key = self._early_key(poll)
        try:
            qa = match(text, self._context(text, "speech", poll))
            if inspect.isawaitable(qa):
                qa = await qa
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the ask will match again
            log.info("session %s: early match failed (%s)", self.id, type(e).__name__)
            return
        if run.matched != text:
            return  # a newer stable text took over while this one was matched
        self._early = EarlyMatch(run.id, text, qa, key)
        self.stream_stats["early"] += 1
        log.info("session %s: stream %s early match (%d chars) → %s", self.id, run.id, len(text), qa)

    def _settle_early(self, run: StreamRun, text: str) -> None:
        early = self._early
        if early is None or early.id != run.id:
            return
        if early.text == text:
            early.final = True
        else:
            self._early = None

    def _early_key(self, poll: str | None) -> tuple:
        """What a branch match may depend on besides the text (FIX6 #1 poll guard, history, turn)."""
        closed = tuple(pid for pid, r in self._runs.items() if r.done)
        return (poll, len(self._history), closed, self._at.stanza if self._at else None, self.turn)

    # ------------------------------------------------------------------ greet, position

    async def _greet(self, msg: Greet) -> None:
        if self.brain is not None:
            await self._error("already_started", "greet was already received")
            return
        caps = CLIENT_CAPS.set(msg.caps)  # v1.1: the factory sees caps.draw (sync or async, same context)
        try:
            brain = self._factory(msg.lesson_id)
            if inspect.isawaitable(brain):
                brain = await brain
            if isinstance(getattr(brain, "draw", None), bool):  # v1.1: a brain with a draw flag follows the page
                with contextlib.suppress(AttributeError):  # a read-only flag: the brain decides itself
                    brain.draw = msg.caps.draw
        except LookupError as e:
            await self._error("lesson_not_found", f"unknown lesson {msg.lesson_id!r}: {e}")
            return
        except Exception as e:  # noqa: BLE001 - reported to the client, the socket stays usable
            log.exception("brain factory failed for %s", msg.lesson_id)
            await self._error("brain_failed", f"{type(e).__name__}: {e}")
            return
        finally:
            CLIENT_CAPS.reset(caps)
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
        self._caps = msg.caps
        stt = self._stt_name()
        stream: ReadyStream | None = None
        if msg.caps.asr == "stream":  # v0.7: the page can stream; say whether we can (absent for older pages)
            self._stream_port = self._stream_engine()
            self._streaming = self._stream_port is not None
            stream = ReadyStream(asr=self._streaming, tts=False)
            log.info("session %s: streaming recognition %s", self.id,
                     getattr(self._stream_port, "name", "?") if self._streaming else "off")
        if msg.caps.tts == "stream":  # v0.8: the page plays streamed answers; say whether we will send them
            voice = await self._stream_voice()
            self._tts_stream = voice is not None
            stream = ReadyStream(asr=self._streaming, tts=self._tts_stream)
            log.info("session %s: streamed voice %s", self.id, getattr(voice, "name", "?") if voice else "off")
        await self._send(Ready(
            t="ready", session=self.id,
            asr=(stt or BROWSER_ASR) if msg.caps.asr in ("server", "stream")
            else BROWSER_ASR if msg.caps.asr == "speech" else "none",
            tts=getattr(brain, "tts_name", self._tts_name),
            model=getattr(brain, "name", "unknown"),
            stt=stt,
            tier=lesson.tier if isinstance(lesson, Lesson) else None,  # v0.5: the page shows the vet legend for general
            stream=stream,
        ))
        self._learn_study(msg, lesson)

    async def _stream_voice(self) -> StreamTtsPort | None:
        """The engine live answers would stream with (v0.8), or None. ``stream_tts()`` when given; else the brain's:
        its ``stream_tts`` (attribute or callable) when it has one, else the engine of its model answers
        (``LiveBrain._tts()``), kept only when it is a ``StreamTtsPort``. Built off the loop (an engine may load)."""
        def find() -> Any:
            if self._stream_tts is not None:
                return self._stream_tts()
            probe = getattr(self.brain, "stream_tts", None)
            if probe is None:
                probe = getattr(self.brain, "_tts", None)  # tutor.live.chain.LiveBrain: the engine of model answers
            return probe() if callable(probe) else probe

        try:
            voice = await asyncio.to_thread(find)
        except Exception:  # noqa: BLE001 - no streaming then; whole sentences as before
            log.exception("session %s: streamed voice lookup failed", self.id)
            return None
        ok = voice is not None and getattr(voice, "name", "none") != "none" and isinstance(voice, StreamTtsPort)
        return voice if ok else None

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
        if self._learn is not None:
            self._learn_index(lesson)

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
        early, self._early = self._early, None
        ctx = self._context(text, via, poll)
        qa = None
        if (early is not None and early.final and via == "speech" and text == shown and early.text == text
                and early.key == self._early_key(poll)):
            qa = early.qa  # §6.7: matched on the stable partial, and the final said the same
            self.stream_stats["early_used"] += 1
            log.info("session %s: early match used for %s", self.id, early.id)
        else:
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
        self._learn_ask(turn, shown, via, poll, qa, ctx)
        self._turn_open = True
        self._turn_text, self._turn_sent, self._turn_poll = text, 0, poll
        self._think = asyncio.create_task(self._think_later(turn))
        self._task = asyncio.create_task(self._answer(text, ctx, turn, qa))

    def _context(self, text: str, via: Literal["speech", "typed"], poll: str | None) -> AskContext:
        at = self._at
        run = self._run(poll) if poll else None
        return AskContext(
            session=self.id, lesson_id=self.lesson_id, via=via,
            stanza=at.stanza if at else None, utt=at.utt if at else None,
            ms=self._pos.ms if self._pos else 0,
            state="polling" if poll else (self._pos.state if self._pos else "playing"),
            history=list(self._history),
            poll=poll, tries=run.tries if run else 0,
            closed=tuple(pid for pid, r in self._runs.items() if r.done),
        )

    async def _think_later(self, turn: int) -> None:
        await asyncio.sleep(THINKING_S)
        if turn == self.turn and self._turn_open and self._turn_sent == 0:
            await self._state("thinking")

    async def _answer(self, text: str, ctx: AskContext, turn: int, qa: str | None) -> None:
        assert self.brain is not None
        fell_back = noticed = False
        streams = speaker = sink = None
        outbox: asyncio.Queue[tuple[Utt, int] | LiveFig | None] | None = None
        if self._tts_stream:  # v0.8: the answerer opens voice streams; a speaker sends them in order
            from ..live.answerer import STREAM_SINK, LiveStreams

            streams = LiveStreams()
            sink = STREAM_SINK.set(streams)
            outbox = asyncio.Queue()
            speaker = asyncio.create_task(self._speaker(outbox, streams, turn))
        try:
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
                        if isinstance(item, LiveFig):  # v1.1: same queue as the sentences, not a sentence
                            fig = item.model_copy(update={"turn": turn})
                            if outbox is not None:
                                outbox.put_nowait(fig)
                            else:
                                await self._send_fig(fig, turn)
                            continue
                        utt: Utt = item
                        self._live_ids.add(utt.id)
                        self._says[utt.id] = utt.say
                        fell_back = fell_back or utt.id.startswith(_FALLBACK_UTT)
                        if outbox is not None:
                            outbox.put_nowait((utt, seq))
                        else:
                            await self._deliver(LiveUtt(t="live.utt", seq=seq, utt=utt, turn=turn))
                        seq += 1
            except Exception as e:  # noqa: BLE001 - the lesson must go on
                log.exception("session %s: brain failed", self.id)
                await self._error("brain_failed", f"{type(e).__name__}: {e}")
            if speaker is not None and outbox is not None:
                outbox.put_nowait(None)
                try:
                    await speaker  # every sentence compiled so far is spoken before the turn ends
                except Exception as e:  # noqa: BLE001 - e.g. the socket closed mid-stream
                    log.info("session %s: speaker ended (%s)", self.id, type(e).__name__)
        finally:
            if speaker is not None and not speaker.done():
                speaker.cancel()
                await asyncio.gather(speaker, return_exceptions=True)
            if streams is not None:
                await streams.aclose()
            if sink is not None:
                from ..live.answerer import STREAM_SINK

                STREAM_SINK.reset(sink)
        self._stop_thinking()
        await self._state("idle")
        if fell_back and qa == _LIVE_QA and not noticed:
            await self._notice("model_fallback")  # the model's answer was dropped for the lesson's _fallback
        await self._check_tts()
        await self._end_turn()

    async def _deliver(self, msg: LiveUtt) -> None:
        """Send one sentence of the answer (and say ``speaking`` before the first)."""
        if self._turn_sent == 0:
            self._stop_thinking()
            if self._tutor == "thinking":
                await self._state("speaking")
        await self._send(msg)
        self._turn_sent += 1

    async def _send_fig(self, fig: LiveFig, turn: int) -> None:
        """Send one live figure of turn ``turn`` (v1.1): not a sentence, no state change; dropped when the turn was
        interrupted (a newer commit, or its answer cancelled by halt / resume)."""
        if turn != self.turn or self._task is None:
            log.info("session %s: live.fig %s of turn %d dropped (stale)", self.id, fig.name, turn)
            return
        await self._send(fig)
        log.info("session %s: live.fig %s (%s) turn %d", self.id, fig.name, "fig" if fig.fig is not None else "add",
                 turn)

    # ------------------------------------------------------------------ streamed voice (v0.8)

    async def _speaker(self, outbox: asyncio.Queue, streams: Any, turn: int) -> None:
        """Send the answer's sentences in order: whole ones as they are, streamed ones with ``_speak``; a live figure
        (v1.1) right away, ahead of the sentence after it (which waits for its first audio)."""
        clock = TurnClock()
        while True:
            item = await outbox.get()
            if item is None:
                return
            if isinstance(item, LiveFig):
                await self._send_fig(item, turn)
                continue
            utt, seq = item
            job = streams.take(utt.id)
            if job is None:
                await self._deliver(LiveUtt(t="live.utt", seq=seq, utt=utt, turn=turn))
            else:
                await self._speak(job, seq, turn, clock)

    def _next_stream(self) -> int:
        self._stream_no = self._stream_no + 1 if self._stream_no < 2**32 - 1 else 1
        return self._stream_no

    async def _speak(self, job: Any, seq: int, turn: int, clock: TurnClock) -> None:
        """One streamed sentence (``tutor.live.answerer.StreamedUtt``): ``live.utt{stream}`` with its first audio,
        the frames, ``live.times`` when there are words, ``live.sealed``. Cancelled: nothing more is sent."""
        loop = asyncio.get_running_loop()
        words: list[TtsWord] = []
        first = b""
        why = ""
        start = loop.time()
        try:
            while not first:  # the sentence goes out with its first audio, or whole if there is none
                left = start + STREAM_FIRST_S - loop.time()
                chunk = await asyncio.wait_for(job.get(), max(left, 0.001))
                if chunk is None:
                    why = "empty"
                    break
                words += chunk.words
                first = chunk.pcm
        except asyncio.CancelledError:
            self.tts_stats["cancelled"] += 1
            raise
        except Exception as e:  # noqa: BLE001 - voiced whole instead
            why = "timeout" if isinstance(e, TimeoutError) else _code(e)
        if not first:
            log.info("session %s: voice stream failed before any audio (%s), sentence %d voiced whole", self.id, why, seq)
            self.tts_stats["whole"] += 1
            await job.aclose()
            try:
                utt = await job.fallback()
            except Exception as e:  # noqa: BLE001 - a silent sentence still plays
                log.info("session %s: whole voice failed too (%s)", self.id, _code(e))
                import boardscript

                utt = await asyncio.to_thread(boardscript.bake_utt, job.compiled)
            await self._deliver(LiveUtt(t="live.utt", seq=seq, utt=utt, turn=turn))
            return
        n = self._next_stream()
        self.tts_stats["streams"] += 1
        await self._deliver(LiveUtt(t="live.utt", seq=seq, utt=job.utt, turn=turn, stream=n))
        samples = 0
        odd = b""
        ended = "end"
        try:
            pcm: bytes | None = first
            deadline = loop.time() + STREAM_TOTAL_S
            while True:
                if pcm:
                    data = odd + pcm
                    cut = len(data) - len(data) % 2
                    odd = data[cut:]
                    for off in range(0, cut, STREAM_MAX_PAYLOAD):
                        part = data[off:min(cut, off + STREAM_MAX_PAYLOAD)]
                        await self._pace(clock)
                        await self._send_bytes(pack_stream_frame(n, samples, part))
                        if samples == 0:
                            took = round((time.monotonic() - job.compiled_at) * 1000)
                            self.tts_stats["first_frame_ms"].append(took)
                            log.info("session %s: stream %d first frame %d ms after compile", self.id, n, took)
                        if clock.first_at is None:
                            clock.first_at = time.monotonic()
                        samples += len(part) // 2
                        clock.sent_ms += len(part) / 2 / STREAM_RATE * 1000
                try:
                    chunk = await asyncio.wait_for(job.get(), max(deadline - loop.time(), 0.001))
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 - sealed early with what was sent
                    ended = "timeout" if isinstance(e, TimeoutError) else _code(e)
                    break
                if chunk is None:
                    break
                words += chunk.words
                pcm = chunk.pcm
        except asyncio.CancelledError:
            self.tts_stats["cancelled"] += 1
            log.info("session %s: stream %d cancelled after %d samples", self.id, n, samples)
            raise
        finally:
            await job.aclose()
        dur = samples * 1000 // STREAM_RATE
        if words:
            import boardscript

            timed = await asyncio.to_thread(boardscript.bake_utt, job.compiled, words, dur=dur)
            await self._send(LiveTimes(t="live.times", utt=job.id, times=timed.times))
        await self._send(LiveSealed(t="live.sealed", utt=job.id, dur=dur))
        self.tts_stats["sealed"] += 1
        if ended != "end":
            self.tts_stats["early_sealed"] += 1
        log.info("session %s: stream %d sealed, %d samples, %d ms%s", self.id, n, samples, dur,
                 f" (ended early: {ended})" if ended != "end" else "")

    async def _pace(self, clock: TurnClock) -> None:
        """Keep at most ``STREAM_LEAD_MS`` of the turn's audio ahead of its playback, taken to run in real time from
        the turn's first frame (the page's ring holds 30 s; TEACH §6.3.4)."""
        if clock.first_at is None:
            return
        while True:
            played = (time.monotonic() - clock.first_at) * 1000
            ahead = clock.sent_ms - played
            if ahead <= STREAM_LEAD_MS:
                return
            await asyncio.sleep(min(0.25, (ahead - STREAM_LEAD_MS) / 1000))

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
            self._learn_check(poll, "skipped", 0, None)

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
        self._learn_check(poll, {"right": "right", "wrong": "reveal"}.get(outcome, "timeout"),
                          run.tries + 1 if outcome == "right" else run.tries, pick)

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

    # ------------------------------------------------------------------ learner evidence (v1.0, WP10-A)

    def _learn_index(self, lesson: Lesson) -> None:
        try:
            from ..learner.evidence import PlayTracker, stanza_kinds

            self._kinds = stanza_kinds(lesson)
            fresh = PlayTracker.of(lesson)
            if self._play is not None:  # the lesson grew (FIX6 #2): keep what was folded so far
                self._play.order, self._play.utts, self._play.last_utt = fresh.order, fresh.utts, fresh.last_utt
        except Exception as e:  # noqa: BLE001 - the record is an extra
            log.warning("session %s: learner index failed (%s)", self.id, type(e).__name__)

    def _learn_study(self, msg: Greet, lesson: Any) -> None:
        if self._learn is None:
            return
        try:
            from ..learner.evidence import PlayTracker

            if isinstance(lesson, Lesson):
                self._play = PlayTracker.of(lesson)
            self._learn.study(self.id, lesson_id=msg.lesson_id, learner=msg.learner, chat=msg.chat, ts=time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("session %s: learner study failed (%s)", self.id, type(e).__name__)

    def _learn_pos(self, msg: Pos) -> None:
        if self._learn is None or self._play is None:
            return
        try:
            self._play.pos(msg.utt, msg.ms, msg.rate)
            if msg.state == "polling":
                pid = poll_of(msg.utt)
                if pid and self._poll_since.get(pid, (None, 0.0))[0] != msg.utt:
                    self._poll_since[pid] = (msg.utt, time.monotonic())
        except Exception as e:  # noqa: BLE001
            log.warning("session %s: learner pos failed (%s)", self.id, type(e).__name__)

    def _learn_ask(self, turn: int, words: str, via: str, poll: str | None, qa: str | None, ctx: AskContext) -> None:
        if self._learn is None or self._play is None:
            return
        try:
            by = None if qa is None else "model" if qa == _LIVE_QA else "fallback" if qa == "_fallback" else "qa"
            self._learn.ask(self.id, ts=time.time(), turn=turn, stanza=ctx.stanza,
                            stanza_kind=self._kinds.get(ctx.stanza or ""), in_poll=poll is not None, answer_by=by,
                            mode="typed" if via == "typed" else "voice", words=words)
        except Exception as e:  # noqa: BLE001
            log.warning("session %s: learner ask failed (%s)", self.id, type(e).__name__)

    def _learn_check(self, poll: Poll, outcome: str, tries: int, pick: str | None) -> None:
        if self._learn is None or self._play is None:
            return
        try:
            since = self._poll_since.get(poll.id)
            answer_ms = (int((time.monotonic() - since[1]) * 1000)
                         if since is not None and outcome in ("right", "reveal") else None)
            self._learn.check(self.id, ts=time.time(), poll_id=poll.id, stanza=poll.after,
                              stanza_kind=self._kinds.get(poll.after), poll_kind=poll.kind, outcome=outcome,
                              tries=tries, answer_ms=answer_ms, pick=pick)
        except Exception as e:  # noqa: BLE001
            log.warning("session %s: learner check failed (%s)", self.id, type(e).__name__)

    def _learn_play(self) -> None:
        if self._learn is None or self._play is None:
            return
        try:
            self._learn.play(self.id, ts=time.time(), **self._play.summary())
        except Exception as e:  # noqa: BLE001
            log.warning("session %s: learner play failed (%s)", self.id, type(e).__name__)
        self._play = None

    # ------------------------------------------------------------------ sending

    async def _send(self, msg: BaseModel) -> None:
        async with self._send_lock:
            await self._ws.send_text(msg.model_dump_json())

    async def _send_bytes(self, frame: bytes) -> None:
        """A downstream binary frame (v0.8 streamed voice)."""
        async with self._send_lock:
            await self._ws.send_bytes(frame)

    async def _error(self, code: str, message: str, id: str | None = None) -> None:
        await self._send(ErrorMsg(t="error", code=code, message=message, id=id))


def _code(e: BaseException) -> str:
    """A failure's code for logs (never its message: it may quote a provider body)."""
    return getattr(e, "code", None) or ("timeout" if isinstance(e, TimeoutError) else type(e).__name__)


def _refused_open(raw: str) -> str | None:
    """The id of a text frame that is an ``utter.open`` the contract refused (bad rate, pre_ms, …), else None."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if isinstance(data, dict) and data.get("t") == "utter.open" and isinstance(data.get("id"), str) and data["id"]:
        return data["id"]
    return None


def create_router(brain_factory: BrainFactory, *, tts_name: str = "none", path: str = "/ws/session",
                  stt: Callable[[], SttPort | None] | None = None,
                  on_close: Callable[[str], None] | None = None, judge: Judge | None = None,
                  stream_stt: Callable[[], StreamSttPort | None] | None = None,
                  stream_tts: Callable[[], StreamTtsPort | None] | None = None,
                  learner_sink: Any = None) -> APIRouter:
    """``app.include_router(create_router(lambda lesson_id: MyBrain(lesson_id)))``.

    ``brain_factory(lesson_id)`` runs once per connection, on ``greet``; it may be async and
    should raise ``LookupError`` for an unknown lesson. ``tts_name`` is reported in ``ready.tts``
    unless the brain has its own ``tts_name``. ``stt()`` (v0.4) returns the server speech recogniser
    for ``utter`` frames, or None; it is asked on every greet, so a settings change applies to the
    next session. ``on_close(session_id)`` runs when the socket closes (FIX4 #12: the session's
    answer audio is dropped then). ``judge`` (v0.6): the poll judge; default ``tutor.live.judge.judge``
    when it exists, else ``stopgap_judge``. ``stream_stt()`` (v0.7): the streaming recogniser for ``utter.open``
    streams, asked on a greet with ``caps.asr == "stream"``; default: the streaming twin of ``stt()``
    (``tutor.voice.stream_stt.stream_for``). ``stream_tts()`` (v0.8): the streaming voice for a page with
    ``caps.tts == "stream"``; default: the brain's engine of model answers when it is a ``StreamTtsPort``.
    ``learner_sink`` (v1.0): a ``tutor.learner.sink.LearnerSink`` that records study / ask / check / play evidence;
    None = nothing recorded. The messages of a session are the same with or without it."""
    router = APIRouter()

    @router.websocket(path)
    async def ws_session(ws: WebSocket) -> None:
        session = Session(ws, brain_factory, tts_name, stt, judge, stream_stt, stream_tts, learner_sink)
        try:
            await session.run()
        finally:
            if on_close is not None:
                on_close(session.id)

    return router
