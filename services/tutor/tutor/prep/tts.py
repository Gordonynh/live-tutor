"""TTS for prep: WP5's engines (``tutor.tts``) behind a small on-disk cache.

v0.6 (docs/V05-ARCH.md §5.5): ``at_speed(tts, 1.25)`` is the same engine speaking faster, through the engine's
own speed parameter (edge-tts ``rate``, the ``speed`` of the OpenAI-compatible and vendor engines), never a
client-side stretch. Its ``name`` carries ``@<speed>x``, so the cache keeps the clips of each speed apart.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Callable

from contracts import TtsPort, TtsResult, TtsWord


class CachedTts:
    """Keeps voiced results in ``<dir>/<sha256(engine + text)>.{json,bin}`` so re-preparing a
    lesson does not hit the (rate-limited) engine again. Silent results are not cached."""

    def __init__(self, inner: TtsPort, cache_dir: Path):
        self.inner = inner
        self.dir = Path(cache_dir)
        self.name = inner.name

    async def synthesize(self, say: str) -> TtsResult:
        key = hashlib.sha256(f"{self.inner.name}\n{say}".encode()).hexdigest()
        meta, blob = self.dir / f"{key}.json", self.dir / f"{key}.bin"
        if meta.is_file() and blob.is_file():
            m = json.loads(meta.read_text(encoding="utf-8"))
            words = [TtsWord(text=t, t0=t0, t1=t1) for t, t0, t1 in m["words"]]
            extra = {"timing": m["timing"]} if m.get("timing") else {}
            return TtsResult(audio=blob.read_bytes(), mime=m["mime"], dur=m["dur"], words=words, **extra)
        res = await self.inner.synthesize(say)
        if res.audio:
            self.dir.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(res.audio)
            words = [[w.text, w.t0, w.t1] for w in res.words]
            body = {"mime": res.mime, "dur": res.dur, "words": words, "timing": getattr(res, "timing", None)}
            meta.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        return res


def load_tts(kind: str, voice: str, cache_dir: Path | None = None) -> TtsPort:
    """``kind``: "edge" (edge-tts) or "silent" / "none". The edge engine raises ``TtsUnavailable``
    when it cannot be reached; ``pipeline.voice`` retries and decides what a lesson does without it."""
    from ..tts import EdgeTts, SilentTts

    if kind in ("silent", "none"):
        return SilentTts()
    tts = EdgeTts(voice)
    return CachedTts(tts, cache_dir) if cache_dir else tts


EXTRA_SPEEDS = (1.25, 1.5)  # the playback speeds a package gets besides 1 (§5.5; = boardscript.bake.SPEEDS[1:])
SPEED_RANGE = (0.5, 2.0)  # what the engines accept


def speed_suffix(speed: float) -> str:
    return f"@{speed:g}x"


def is_silent(tts: TtsPort) -> bool:
    """The engine never gives audio (``SilentTts``, ``LT_TTS=silent``): a speed package is baked silent."""
    return getattr(tts, "name", None) == "none"


class _SpeedRole:
    """A speed of an engine that is looked up for every sentence (``wiring.RoleTts``)."""

    def __init__(self, pick: Callable[[], TtsPort | None], speed: float) -> None:
        self.pick, self.speed = pick, speed

    def _engine(self) -> TtsPort:
        engine = self.pick()
        if engine is None:
            from ..tts.base import TtsUnavailable

            raise TtsUnavailable(f"the engine has no speed {self.speed:g}")
        return engine

    @property
    def name(self) -> str:
        engine = self.pick()
        return engine.name if engine is not None else f"none{speed_suffix(self.speed)}"

    async def synthesize(self, say: str) -> TtsResult:
        return await self._engine().synthesize(say)


def at_speed(tts: TtsPort, speed: float) -> TtsPort | None:
    """``tts`` speaking ``speed`` times as fast, or None when the engine has no way to (the speed is then not
    offered). A speed already set on the engine (the settings page) is the 1x of the lesson: the two multiply."""
    if abs(speed - 1.0) < 1e-9:
        return tts
    own = getattr(tts, "at_speed", None)
    if callable(own):
        return own(speed)
    if isinstance(tts, CachedTts):
        inner = at_speed(tts.inner, speed)
        return CachedTts(inner, tts.dir) if inner is not None else None
    engine = getattr(tts, "_engine", None)
    if callable(engine):  # wiring.RoleTts: the role's engine (or the fallback) as it is when a sentence is spoken
        return _SpeedRole(lambda: at_speed(engine(), speed), speed)
    from ..tts import EdgeTts
    from ..tts.fallback import FallbackTts
    from ..tts.timing import AlignedTts

    if isinstance(tts, FallbackTts):
        primary = at_speed(tts.primary, speed)
        return FallbackTts(primary, tts.fallback, cooldown_s=tts.cooldown_s, trip_after=tts.trip_after) if primary else None
    if isinstance(tts, AlignedTts):
        inner = at_speed(tts.inner, speed)
        return AlignedTts(inner, tts.aligner, min_coverage=tts.min_coverage) if inner is not None else None
    if isinstance(tts, EdgeTts):
        rate = round((speed - 1) * 100)
        faster = EdgeTts(tts.voice, rate=f"{rate:+d}%", timeout_s=tts.timeout_s, proxy=tts.proxy)
        faster.name = tts.name + speed_suffix(speed)
        return faster
    if hasattr(tts, "speed") and hasattr(tts, "conn") and hasattr(tts, "model"):  # OpenAI-compatible and vendors
        base = tts.speed if isinstance(tts.speed, (int, float)) and math.isfinite(tts.speed) else 1.0
        want = round(base * speed, 3)
        if not SPEED_RANGE[0] <= want <= SPEED_RANGE[1]:
            return None
        from ..tts.openai_compat import tts_name

        faster = copy.copy(tts)
        faster.speed = want
        faster.name = tts_name(tts.conn.id, tts.model, getattr(tts, "voice", None) or "", want)
        return faster
    return None
