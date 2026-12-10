"""The v0.4 live brain (docs/V04-ARCH.md §4.2): qa branches first, a model second, ``_fallback`` last.

    question ──QaBrain.match──▶ hit ─────────────────────────────▶ the branch's baked utts
                               └ miss ─▶ answerer role set? ─ no ─▶ _fallback
                                                             └ yes ▶ LiveAnswerer (grounded prompt,
                                          stream, compile each sentence against the lesson's script,
                                          numbers must come from kernel slots, TTS, bake) ─▶ live utts
                                          any failure / untraceable number ─▶ _fallback

Without an ``answerer`` model it is exactly v0.3's QaBrain. ``match`` is called by the session for
``ruling.qa`` and ``answer`` decides again with the same matcher, so both always agree.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from contracts import Lesson, TtsPort, Utt

from ..providers.base import ProviderError, ResolvedRole
from ..voice.clips import SessionClips
from .answerer import Fallback, LiveAnswerer
from .brain import FALLBACK, QaBrain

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
                 answerer: LiveAnswerer | None = None) -> None:
        super().__init__(lesson)
        self.hub = hub
        self.package_dir = package_dir  # data/lessons/<id>/: script.bs, kernel.json, material.json, meta.json
        self.clips = clips  # where the audio of model answers goes (Utt.audio = clips.put(...))
        self.tts = tts
        self.turn = 0
        self.live = answerer or LiveAnswerer(lesson, package_dir)
        self._neutral: list[Utt] | None = None  # the voiced neutral fallback of this session
        if self._answerer() is not None:
            try:  # compile the lesson once in the background, so the first answer is not the slow one
                asyncio.get_running_loop().run_in_executor(None, self.live.warm)
            except RuntimeError:  # no loop (built outside the server): the first answer warms it
                pass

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

    # ---------------------------------------------------------------- Brain

    def match(self, text: str, ctx: object = None) -> str:
        m = self.lexicon.match(text, self.threshold)
        if m.hit or self._answerer() is None:
            return m.qa
        return LIVE_QA

    def _branch(self, qa_id: str) -> list[Utt]:
        return next((list(qa.utts) for qa in self.lesson.qas if qa.id == qa_id), [])

    async def answer(self, text: str, ctx: object = None) -> AsyncIterator[Utt]:
        m = self.lexicon.match(text, self.threshold)
        r = None if m.hit else self._answerer()
        if r is None:
            for utt in self._branch(m.qa):
                yield utt
            return
        self.turn += 1
        turn = self.turn
        sent: list[str] = []
        reason = "ok"
        sid = getattr(ctx, "session", None)

        def put(utt_id: str, audio: bytes, mime: str) -> str | None:
            if self.clips is None or not sid:
                return None
            try:
                return self.clips.put(sid, utt_id, audio, mime)
            except ValueError:
                return None

        try:
            if await asyncio.to_thread(self.live.package) is None:
                raise Fallback("no_package")
            history = list(getattr(ctx, "history", None) or [])
            req = self.live.request(r, text, ctx, history, LIVE_QA)
            chat = self.hub.chat_client(r.connection)

            async with contextlib.aclosing(self.live.answer(chat, req, turn, self._tts(), put)) as utts:
                async for utt in utts:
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
        log.info("live turn %d: model %s, %d sentences, %s", turn, r.label, len(sent), reason)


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
                  tts: TtsPort | Callable[[], TtsPort | None] | None | str = "auto") -> Callable[[str], LiveBrain]:
    """``tts``: the engine for model answers when the hub has no tts role. ``"auto"`` (default) builds
    v0.3's engine from the environment (``LT_TTS``: edge-tts or silent) the first time it is needed."""
    if tts == "auto":
        tts = _settings_tts

    def make(lesson_id: str) -> LiveBrain:
        lesson = lessons(lesson_id)
        if lesson is None:
            raise LookupError(lesson_id)
        return LiveBrain(lesson, hub, lessons_dir / lesson_id if lessons_dir else None, clips, tts=tts)  # type: ignore[arg-type]

    return make


_engine: list[TtsPort] = []


def _settings_tts() -> TtsPort:
    if not _engine:
        from ..prep.config import load_settings
        from ..prep.tts import load_tts

        s = load_settings()
        _engine.append(load_tts(s.tts, s.tts_voice, s.data_dir / "cache" / "tts"))
    return _engine[0]
