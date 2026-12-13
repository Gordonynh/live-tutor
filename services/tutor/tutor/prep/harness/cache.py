"""Step artifact cache (docs/PREP-HARNESS.md §7, phase 3): the stanzas (D) and the qa branches (E) that passed their
checks, so a re-prep that changed one part of the scheme asks the model again only from that stanza on.

What the two caches that already exist do, and why this one only covers D and E:

* the lesson cache (``pipeline.lesson_key``, ``cache.json``) returns a whole finished lesson for the same problem,
  prompts and models; nothing else is reused when it misses;
* the answer cache (``modelport.provider``, ``<data>/cache/model/<sha>.txt``) replays any request sent before byte for
  byte. Steps A, B and C (analyze, fig, scheme) are pure functions of their inputs, so when their inputs are unchanged
  their requests and repair rounds are too, and the answer cache already gives them for free. A stanza request is not
  like that: its first user message carries the **whole** scheme (and the qa request the whole lesson plan), so one
  changed scheme part changes every stanza request and the answer cache misses all of them, the ones before the
  change too.

So this cache stores, per stanza, the text that passed (after normalising and repairs), keyed on what the stanza can
depend on: the stanza prompt and its rendered system text, the writer model, the shared prefix with the scheme cut
after this part, and the stanza's own task (its scheme part, the stanza before it, the board, its poll id, the answers
of the later polls, the asks left). A changed part K changes the key of K (its part) and of every later stanza (the
cut scheme and the stanza before); the stanzas before K keep theirs. The qa branches are keyed on the whole shared
prefix (they may refer to any part). The compiler, kernel and checks are **not** in the key: a cached stanza is checked
again exactly like a model's first draft (strict, no repair) before it is pushed, and one that no longer passes is
dropped and the stanza is written as without a cache. A hit costs no model call, also after a check changed its
wording (the answer cache would replay the first draft and pay for the repair whose diagnostics now read differently).

Files: ``<data>/cache/prep/<step>/<sha256>.json`` = ``{"v": 1, "text": …}``; lesson content like a lesson package, no
student data; files older than ``lesson_ttl_days`` are removed when the cache is opened. Nothing is logged but counts.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("tutor.prep")

VERSION = 1  # bump when what a key covers changes
_PRUNED: set[Path] = set()


class StepCache:
    def __init__(self, root: Path, ttl_days: float = 7.0) -> None:
        self.root = Path(root)
        if ttl_days > 0 and self.root not in _PRUNED:
            _PRUNED.add(self.root)
            self.prune(ttl_days)

    @staticmethod
    def key(step: str, *parts: str) -> str:
        return hashlib.sha256(json.dumps([VERSION, step, *parts], ensure_ascii=False).encode()).hexdigest()

    def _path(self, step: str, key: str) -> Path:
        return self.root / step / f"{key}.json"

    def get(self, step: str, key: str) -> str | None:
        try:
            data = json.loads(self._path(step, key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        text = data.get("text") if isinstance(data, dict) and data.get("v") == VERSION else None
        return text if isinstance(text, str) and text.strip() else None

    def put(self, step: str, key: str, text: str) -> None:
        if not text.strip():
            return
        path = self._path(step, key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"v": VERSION, "text": text}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError as e:  # a cache that cannot be written only costs the next re-prep its calls
            log.info("step cache: not stored (%s)", type(e).__name__)

    def prune(self, ttl_days: float) -> int:
        cut = time.time() - ttl_days * 86400
        gone = 0
        for path in self.root.glob("*/*.json"):
            try:
                if path.stat().st_mtime < cut:
                    path.unlink()
                    gone += 1
            except OSError:
                continue
        return gone


__all__ = ["StepCache", "VERSION"]
