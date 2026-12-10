"""Audio of live model answers, kept in memory per session (v0.4, docs/V04-ARCH.md §4.2, §5.4).

The live brain synthesizes each sentence of a model answer and puts the clip here; the page fetches
it from ``GET /api/sessions/{sid}/audio/{name}`` (``Utt.audio`` is that absolute path). Nothing is
written to disk. This is the tutor's own speech, not the student's; the student's audio never
reaches this store.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_EXT = {"audio/mpeg": "mp3", "audio/wav": "wav", "audio/x-wav": "wav", "audio/ogg": "ogg", "audio/opus": "opus"}


class SessionClips:
    def __init__(self, max_clips: int = 200, max_bytes: int = 64 * 1024 * 1024) -> None:
        self._clips: OrderedDict[tuple[str, str], tuple[bytes, str]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.max_clips, self.max_bytes = max_clips, max_bytes

    def put(self, sid: str, utt_id: str, audio: bytes, mime: str) -> str:
        """Store one clip and return its URL path (for ``Utt.audio``)."""
        name = f"{utt_id}.{_EXT.get(mime, 'mp3')}"
        if not (_NAME.match(sid) and _NAME.match(name)):
            raise ValueError("bad session or utterance id")
        with self._lock:
            old = self._clips.pop((sid, name), None)
            if old:
                self._bytes -= len(old[0])
            self._clips[(sid, name)] = (audio, mime)
            self._bytes += len(audio)
            while self._clips and (len(self._clips) > self.max_clips or self._bytes > self.max_bytes):
                _, (data, _) = self._clips.popitem(last=False)
                self._bytes -= len(data)
        return f"/api/sessions/{sid}/audio/{name}"

    def get(self, sid: str, name: str) -> tuple[bytes, str] | None:
        with self._lock:
            return self._clips.get((sid, name))

    def drop(self, sid: str) -> None:
        """Forget a session's clips (called when its socket closes)."""
        with self._lock:
            for key in [k for k in self._clips if k[0] == sid]:
                self._bytes -= len(self._clips.pop(key)[0])
