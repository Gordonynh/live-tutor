"""The v0.4 live brain (docs/V04-ARCH.md §4.2): qa branches first, a model second, ``_fallback`` last.

    question ──QaBrain.match──▶ hit ─────────────────────────────▶ the branch's baked utts
                               └ miss ─▶ answerer role set? ─ no ─▶ _fallback
                                                             └ yes ▶ LiveAnswerer (grounded prompt,
                                          stream, compile each sentence against the lesson's script,
                                          numbers must come from kernel slots, TTS, bake) ─▶ live utts
                                          any failure / untraceable number ─▶ _fallback

Without an ``answerer`` model it is exactly v0.3's QaBrain. ``match`` is called by the session for
``ruling.qa`` and ``answer`` decides again with the same matcher, so both always agree.

v0.6 (WP6-K; docs/V05-ARCH.md §3.3, docs/handoff/V06-D.md §3): the answerer gets the question and the context
(its ``jot quote`` and the poll guard), asks the model once more with diagnostics before the first sentence, and
keeps the reason code of a dropped answer for the next prompt. A dropped answer still plays the ``_fallback``
branch (ids ``qa._fallback.u<n>``), which is how the session knows to send ``notice model_fallback``; ``answer``
yields only ``Utt``. ``voice(utt, session)`` voices the session's fixed poll sentence (``unclear``) with the same
engine and clips as a model answer; ``tts_degraded`` tells the session that engine has gone silent.
``brain_factory`` turns the question quote on (``quote=True``); a ``LiveBrain`` built directly has it off.

v1.0 (docs/V10-ARCH.md §5.1; WP10-D): ``brain_factory(..., learner=...)`` / ``LiveBrain(learner=...)`` hand the
session's ``<learner>`` block maker (``tutor.learner.recall.LearnerRecall``) to the model answerer; it is called only
when a model answers (never for a prepared branch, never without an ``answerer`` role), with the ``AskContext``
(``session`` tells whose lesson it is). Everything else in the chain is unchanged.

v1.1 (docs/V11-ARCH.md §6.2, §8.1; WP11-4): ``brain_factory``'s ``make`` reads the page's ``greet.caps.draw`` from
``voice.session.CLIENT_CAPS`` (set while the factory runs) and builds ``LiveBrain(draw=...)``, which hands it to its
``LiveAnswerer`` (``draw``: live@v4 when the lesson has a figure to draw on, else live@v3). ``LiveBrain.draw`` is a
settable bool, so the session's own hook (it sets a brain's ``draw`` after the factory) agrees. ``answer`` passes the
answerer's ``LiveFig`` items on as they come (they are not sentences: not in what the turn said, not counted).

V11-FIX1 (docs/V11-ARCH.md §15): an answer whose later sentence the answerer dropped (``LiveAnswerer.trimmed``) ends
without ``_fallback`` (so no ``notice model_fallback``); the turn's log line says ``trimmed`` instead of ``ok``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from contracts import Lesson, TtsPort, Utt
from contracts.session import LiveFig

from ..providers.base import ProviderError, ResolvedRole
from ..voice.clips import SessionClips
from .answerer import Fallback, LearnerBlock, LiveAnswerer
from .brain import FALLBACK, QaBrain, lexicon
from .vetlive import pending_polls, poll_leak

log = logging.getLogger("tutor.live")

LIVE_QA = "_live"  # ruling.qa when the answer comes from the model (reserved qa id, like _fallback / _filler)
# FIX4 #9: the hand-written lessons' ``_fallback`` says a model is needed, which is right without an
# answerer; when one is configured and its answer is dropped, the student hears this instead.
NEUTRAL_FALLBACK = "这个问题我先记下，我们接着往下讲。"


class LiveBrain(QaBrain):
    """``tutor.voice.Brain`` of one session. ``name`` is ``"replay"`` or ``"replay+<conn>:<model>"``.

    ``tts``: the engine for model answers when the hub has no ``tts`` role (v0.3's edge-tts, say);
    None leaves such answers silent (interpolated timing)."""

    def __init__(self, lesson: Lesson, hub: Any = None, package_dir: Path | None = None,
                 clips: SessionClips | None = None, *, tts: TtsPort | Callable[[], TtsPort | None] | None = None,
                 answerer: LiveAnswerer | None = None, quote: bool = False,
                 source: Callable[[], Lesson | None] | None = None, learner: LearnerBlock | None = None,
                 draw: bool = False) -> None:
        super().__init__(lesson)
        self._draw = bool(draw)  # v1.1: the page can show live figures (greet.caps.draw)
        # FIX6 #2: where the lesson comes from (the store); a lesson still being prepared grows while it plays, and
        # ``refresh`` picks up what has been pushed since (and the ready lesson at the end)
        self._source = source
        self._own_live = answerer is None
        self._quote = quote
        self._learner = learner  # v1.0: the <learner> block maker of model answers
        self.hub = hub
        self.package_dir = package_dir  # data/lessons/<id>/: script.bs, kernel.json, material.json, meta.json
        self.clips = clips  # where the audio of model answers goes (Utt.audio = clips.put(...))
        self.tts = tts
        self.turn = 0
        self.live = answerer or LiveAnswerer(lesson, package_dir, quote=quote, learner=learner, draw=self._draw)
        self._neutral: list[Utt] | None = None  # the voiced neutral fallback of this session
        if self._answerer() is not None:
            try:  # compile the lesson once in the background, so the first answer is not the slow one
                asyncio.get_running_loop().run_in_executor(None, self.live.warm)
            except RuntimeError:  # no loop (built outside the server): the first answer warms it
                pass

    def refresh(self) -> Lesson:
        """The latest server copy of the lesson (FIX6 #2). A streamed lesson gets more stanzas and polls as they are
        prepared, then its final qa branches and package at ``ready``: the lexicon and the model answerer follow."""
        if self._source is None:
            return self.lesson
        try:
            latest = self._source()
        except Exception:  # noqa: BLE001 - keep the lesson we have
            log.exception("live: reading the lesson again failed")
            return self.lesson
        if latest is None or latest is self.lesson:
            return self.lesson
        self.lesson = latest
        self.lexicon = lexicon(latest)
        if self._own_live:
            old = self.live
            self.live = LiveAnswerer(latest, self.package_dir, quote=self._quote, learner=self._learner, draw=self._draw)
            self.live.said, self.live.last_reason = old.said, old.last_reason
        else:
            self.live.lesson = latest
        return latest

    @property
    def draw(self) -> bool:
        """v1.1: model answers may draw (the page said ``greet.caps.draw``)."""
        return self._draw

    @draw.setter
    def draw(self, value: bool) -> None:
        self._draw = bool(value)
        self.live.draw = self._draw

    # ---------------------------------------------------------------- which model

    def _answerer(self) -> ResolvedRole | None:
        if self.hub is None:
            return None
        try:
            return self.hub.resolve("answerer")
        except Exception:  # noqa: BLE001 - a broken settings file must not break the lesson
            log.exception("live: resolving the answerer failed")
            return None

    @property
    def name(self) -> str:  # type: ignore[override]
        r = self._answerer()
        return f"replay+{r.label}" if r else "replay"

    @property
    def tts_name(self) -> str:
        """``ready.tts``: the engine of the ``tts`` role when one is set. Without it this raises AttributeError, so the
        session falls back to the app's default name (the edge-tts / LT_TTS engine)."""
        tts = None
        if self.hub is not None:
            try:
                tts = self.hub.tts()
            except Exception:  # noqa: BLE001
                tts = None
        name = getattr(tts, "name", None)
        if not name:
            raise AttributeError("tts_name")
        return str(name)

    def _tts(self) -> TtsPort | None:
        tts = None
        if self.hub is not None:
            try:
                tts = self.hub.tts()
            except Exception:  # noqa: BLE001
                log.exception("live: the tts role failed to load")
        if tts is None:
            tts = self.tts() if callable(self.tts) and not hasattr(self.tts, "synthesize") else self.tts
        # a live answer must start fast: skip the extra transcription round trip of the align role
        # (the sentence then gets interpolated word timing, which is fine for one short reply)
        inner = getattr(tts, "inner", None)
        if inner is not None and getattr(tts, "aligner", None) is not None:
            tts = inner
        return tts  # type: ignore[return-value]

    def stream_tts(self) -> Any:
        """v0.8: the engine live answers stream with (``contracts.ports.StreamTtsPort``), or None when the engine of
        model answers cannot stream (edge-tts, silent, no ``tts`` role). The session (``voice/session.py``) asks for it
        at greet when the page said ``caps.tts == "stream"``; only compiled, vetted sentences reach its ``stream``."""
        from contracts.ports import StreamTtsPort

        tts = self._tts()
        ok = tts is not None and getattr(tts, "name", "none") != "none" and isinstance(tts, StreamTtsPort)
        return tts if ok else None

    # ---------------------------------------------------------------- Brain

    def _route(self, text: str, ctx: object) -> tuple[str, list[Utt] | None]:
        """Who answers: ``(qa id, sentences)`` for a prepared branch (or ``_fallback``), ``(LIVE_QA, None)`` for the
        model. FIX6 #1: a prepared branch that states the answer of a poll the student has not finished (the one
        being answered, any poll at or after the stanza being played, unless the session closed it) is never played
        whole: with a model the model answers (its sentences pass the same poll guard); without one only the
        branch's sentences before the first that gives the answer away are played (the way in, not the answer),
        and when that leaves nothing, ``_fallback``."""
        m = self.lexicon.match(text, self.threshold)
        r = self._answerer()
        if not m.hit:
            return (LIVE_QA, None) if r is not None else (m.qa, self._branch(m.qa))
        utts = self._branch(m.qa)
        safe = self._before_leak(utts, ctx)
        if len(safe) == len(utts):
            return m.qa, utts
        log.info("live: branch %s states a pending poll's answer (%d of %d sentences safe)", m.qa, len(safe), len(utts))
        if r is not None:
            return LIVE_QA, None
        return (m.qa, safe) if safe else (FALLBACK, self._branch(FALLBACK))

    def _before_leak(self, utts: list[Utt], ctx: object) -> list[Utt]:
        if not self.lesson.polls or not utts:
            return utts
        polls = pending_polls(self.lesson, getattr(ctx, "stanza", None), getattr(ctx, "poll", None),
                              tuple(getattr(ctx, "closed", None) or ()))
        if not polls:
            return utts
        out: list[Utt] = []
        for utt in utts:
            if poll_leak(utt, polls):
                break
            out.append(utt)
        return out

    def match(self, text: str, ctx: object = None) -> str:
        return self._route(text, ctx)[0]

    def _branch(self, qa_id: str) -> list[Utt]:
        return next((list(qa.utts) for qa in self.lesson.qas if qa.id == qa_id), [])

    async def answer(self, text: str, ctx: object = None) -> AsyncIterator[Utt | LiveFig]:
        qa_id, utts = self._route(text, ctx)
        r = self._answerer() if utts is None else None
        if r is None:
            if utts is None:  # the model went away between match and answer
                utts = self._branch(FALLBACK)
            for utt in utts:
                yield utt
            return
        self.turn += 1
        turn = self.turn
        sent: list[str] = []
        reason = "ok"
        put = self._put_for(getattr(ctx, "session", None))

        try:
            if await asyncio.to_thread(self.live.package) is None:
                raise Fallback("no_package")
            history = list(getattr(ctx, "history", None) or [])
            req = self.live.request(r, text, ctx, history, LIVE_QA)
            chat = self.hub.chat_client(r.connection)

            async with contextlib.aclosing(self.live.answer(chat, req, turn, self._tts(), put, question=text,
                                                            ctx=ctx)) as utts:
                async for utt in utts:
                    if isinstance(utt, LiveFig):  # v1.1: a figure of the answer, not a sentence
                        yield utt
                        continue
                    sent.append(utt.say)
                    yield utt
        except Fallback as e:
            reason = e.reason
        except ProviderError as e:
            reason = f"provider_{e.code}"
        except Exception as e:  # noqa: BLE001 - the lesson goes on with the fallback
            log.exception("live: answer failed")
            reason = f"error_{type(e).__name__}"
        if reason != "ok":
            fallback = await self._model_fallback(put)
            sent.extend(u.say for u in fallback)
            for utt in fallback:
                yield utt
        self.live.said.append("".join(sent))
        self.live.close_turn(reason)
        trimmed = reason == "ok" and bool(getattr(self.live, "trimmed", None))
        log.info("live turn %d: model %s, %d sentences, %s", turn, r.label, len(sent), "trimmed" if trimmed else reason)

    # ---------------------------------------------------------------- session hooks (v0.6, V06-D §3)

    def _put_for(self, sid: str | None) -> Callable[[str, bytes, str], str | None]:
        def put(utt_id: str, audio: bytes, mime: str) -> str | None:
            if self.clips is None or not sid:
                return None
            try:
                return self.clips.put(sid, utt_id, audio, mime)
            except ValueError:
                return None

        return put

    async def voice(self, utt: Utt, session: str | None = None) -> Utt:
        """The session's fixed poll sentence (``poll.<id>.unclear.u1``), voiced like a model answer: audio in the
        session's clips, word timing baked in; silent (interpolated) without an engine."""
        return await self.live.voice(utt, self._tts(), self._put_for(session))

    @property
    def tts_degraded(self) -> bool:
        """The engine of model answers has fallen back to silence (``FallbackTts.degraded``). Without an answerer
        model no sentence is synthesized here, so nothing can be degraded (and no engine is built to ask)."""
        if self._answerer() is None:
            return False
        try:
            return bool(getattr(self._tts(), "degraded", False))
        except Exception:  # noqa: BLE001 - a broken engine reads as not degraded; the next sentence will tell
            return False


    async def _model_fallback(self, put: Callable[[str, bytes, str], str | None]) -> list[Utt]:
        """The lesson's ``_fallback``, unless it tells the student a model is missing (v0.3 lessons):
        then the neutral line, voiced once per session (FIX4 #9)."""
        own = self._branch(FALLBACK)
        if not any("大模型" in u.say for u in own):
            return own
        if self._neutral is None:
            utt = Utt(id=f"qa.{FALLBACK}.u1", say=NEUTRAL_FALLBACK, audio=None, dur=0, timing="interp", times=[], ops=[])
            try:
                self._neutral = [await self.live.voice(utt, self._tts(), put)]
            except Exception:  # noqa: BLE001 - a silent line still plays (interpolated timing)
                log.info("live: neutral fallback not voiced")
                return own
        return self._neutral


def brain_factory(lessons: Callable[[str], Lesson | None], hub: Any = None, lessons_dir: Path | None = None,
                  clips: SessionClips | None = None, *,
                  tts: TtsPort | Callable[[], TtsPort | None] | None | str = "auto",
                  quote: bool = True, learner: LearnerBlock | None = None) -> Callable[[str], LiveBrain]:
    """``tts``: the engine for model answers when the hub has no tts role. ``"auto"`` (default) builds
    v0.3's engine from the environment (``LT_TTS``: edge-tts or silent) the first time it is needed.
    ``quote`` (v0.6): model answers start with the student's question on the board (``jot quote``).
    ``learner`` (v1.0): the ``<learner>`` block maker of model answers, shared by every session
    (``LearnerRecall(db, who=who_from_sink(sink), lookup=...)``); None = no block."""
    if tts == "auto":
        tts = _settings_tts

    def make(lesson_id: str) -> LiveBrain:
        from ..voice.session import CLIENT_CAPS  # (the session imports nothing of live; imported here all the same)

        lesson = lessons(lesson_id)
        if lesson is None:
            raise LookupError(lesson_id)
        caps = CLIENT_CAPS.get()  # v1.1: set while the session's greet calls the factory; None elsewhere
        return LiveBrain(lesson, hub, lessons_dir / lesson_id if lessons_dir else None, clips, tts=tts,  # type: ignore[arg-type]
                         quote=quote, source=lambda: lessons(lesson_id), learner=learner,
                         draw=bool(caps is not None and caps.draw))

    return make


_engine: list[TtsPort] = []


def _settings_tts() -> TtsPort:
    if not _engine:
        from ..prep.config import load_settings
        from ..prep.tts import load_tts

        s = load_settings()
        _engine.append(load_tts(s.tts, s.tts_voice, s.data_dir / "cache" / "tts"))
    return _engine[0]
