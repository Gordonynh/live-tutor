"""TTS for prep: WP5's engines (``tutor.tts``) behind a small on-disk cache."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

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
