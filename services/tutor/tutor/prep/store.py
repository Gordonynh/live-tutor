"""Lesson states: live ones in memory (with subscribers for SSE), finished ones on disk.

v0.5: a ready state read from disk carries ``tier`` (``meta.json``, else the lesson's own), and for a
general-tier package ``vet`` and ``dual`` from ``meta.json``."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import AsyncIterator

from contracts import Lesson, LessonState, VetCount

LESSON_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}")
GENERATED_ID = re.compile(r"l[0-9a-f]{10}")  # ids made by the REST API; never p01 or ``--id demo``
JOB_FILE = "job.json"  # the request of a prep job that has not finished (see api.routes)
TERMINAL = ("ready", "failed")


def lesson_id_for(material_id: str | None, text: str | None) -> str:
    """The id of an uploaded lesson: a hash of what it is made from, so asking for the same
    material and text again re-prepares the same folder instead of adding one per upload."""
    key = f"{material_id or ''}\n{' '.join((text or '').split())}"
    return "l" + hashlib.sha256(key.encode()).hexdigest()[:10]


MAX_TRAIL = 64  # progress states kept per prep run (each step and repair round is one)


class LessonStore:
    def __init__(self, lessons_dir: Path):
        self.dir = Path(lessons_dir)
        self._states: dict[str, LessonState] = {}
        self._subs: dict[str, set[asyncio.Queue[LessonState]]] = {}
        self._loaded: dict[str, int] = {}  # lesson id -> mtime of the lesson.json held in memory
        # the progress steps of the current prep run, so a page that subscribes late (a fast model, a
        # reconnect) still sees every step it missed (v0.5: 写课纲 / 核验 are quick with a mock)
        self._trail: dict[str, list[LessonState]] = {}
        # FIX6 #2: the server copy (poll keys included) of a lesson still being prepared while it plays: everything
        # pushed so far, so a session can judge its polls before the lesson is ready. Memory only; gone at ready
        self._partial: dict[str, Lesson] = {}

    def partial(self, lesson_id: str, lesson: Lesson | None) -> None:
        """The latest server copy of a lesson being prepared (None: the job has ended)."""
        if lesson is None:
            self._partial.pop(lesson_id, None)
        else:
            self._partial[lesson_id] = lesson

    def folder(self, lesson_id: str) -> Path | None:
        return self.dir / lesson_id if LESSON_ID.fullmatch(lesson_id) else None

    def publish(self, state: LessonState) -> None:
        prev = self._states.get(state.id)
        if prev == state:
            return
        if prev is None or prev.status in TERMINAL:  # a new prep run
            self._trail[state.id] = []
        trail = self._trail.setdefault(state.id, [])
        if state.progress is not None and (not trail or trail[-1].progress != state.progress) \
                and len(trail) < MAX_TRAIL:
            trail.append(state)
        self._states[state.id] = state
        for q in self._subs.get(state.id, ()):
            q.put_nowait(state)

    def get(self, lesson_id: str) -> LessonState | None:
        """The live state, else whatever an earlier run (or ``tutor-prep``) left on disk."""
        state = self._states.get(lesson_id)
        if state and state.status != "ready":
            return state
        folder = self.folder(lesson_id)
        path = folder / "lesson.json" if folder else None
        if path and path.is_file():
            stamp = path.stat().st_mtime_ns
            if self._loaded.get(lesson_id) != stamp:  # first read, or re-prepared by the CLI
                lesson = Lesson.model_validate_json(path.read_text(encoding="utf-8"))
                meta = _meta(folder)
                model = meta.get("model")
                self._states[lesson_id] = LessonState(
                    id=lesson_id, status="ready", lesson=lesson,
                    model=model if isinstance(model, str) and model else None,
                    tier=meta.get("tier") if meta.get("tier") in ("exact", "general") else lesson.tier,
                    vet=_vet_of(meta.get("vet")),
                    dual=meta.get("dual") if meta.get("dual") in ("agree", "differ", "skipped") else None)
                self._loaded[lesson_id] = stamp
                try:
                    os.utime(folder)  # in use: ``prune`` counts from the last write or first read
                except OSError:
                    pass
            return self._states[lesson_id]
        if folder and (folder / "state.json").is_file():
            return LessonState.model_validate_json((folder / "state.json").read_text(encoding="utf-8"))
        return None

    def lesson(self, lesson_id: str) -> Lesson | None:
        """The server copy of a lesson: the ready one, else (FIX6 #2) what a streamed preparation has pushed so far."""
        state = self.get(lesson_id)
        if state is not None and state.lesson is not None:
            return state.lesson
        return self._partial.get(lesson_id)

    def ids(self) -> list[str]:
        on_disk = {p.parent.name for p in self.dir.glob("*/lesson.json")}
        return sorted(on_disk | set(self._states))

    def prune(self, ttl_s: float, keep: frozenset[str] | set[str] = frozenset(), now: float | None = None) -> list[str]:
        """Delete uploaded lessons (generated ids only, and their ``.tmp`` leftovers) that were last
        written, or first read by a tutor process, more than ``ttl_s`` seconds ago. ``keep`` (running jobs) and folders with an
        unfinished job are left alone. Returns the removed ids."""
        now = time.time() if now is None else now
        removed: list[str] = []
        for folder in sorted(self.dir.glob("l*")):
            lesson_id = folder.name.removesuffix(".tmp")
            if not folder.is_dir() or not GENERATED_ID.fullmatch(lesson_id) or lesson_id in keep:
                continue
            if (folder / JOB_FILE).is_file():
                continue
            try:
                stamps = [folder.stat().st_mtime, *(f.stat().st_mtime for f in folder.iterdir() if f.is_file())]
            except OSError:
                continue
            if now - max(stamps) <= ttl_s:
                continue
            shutil.rmtree(folder, ignore_errors=True)
            if folder.name == lesson_id:
                self._states.pop(lesson_id, None)
                self._loaded.pop(lesson_id, None)
                removed.append(lesson_id)
        return removed

    async def events(self, lesson_id: str) -> AsyncIterator[LessonState]:
        """The progress states of the current run this subscriber missed, the current state, then every
        change until ready / failed."""
        queue: asyncio.Queue[LessonState] = asyncio.Queue()
        self._subs.setdefault(lesson_id, set()).add(queue)
        try:
            state = self.get(lesson_id)
            if state is not None:
                for past in self._trail.get(lesson_id, ()):
                    if past.progress != state.progress:
                        yield past
            while state is not None:
                yield state
                if state.status in TERMINAL:
                    return
                state = await queue.get()
        finally:
            self._subs[lesson_id].discard(queue)


def _meta(folder: Path) -> dict:
    """``meta.json`` of a package a model wrote (v0.4: model label; v0.5: tier, fallback_from, vet,
    dual); empty for hand-written ones or an unreadable file."""
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _vet_of(raw: object) -> VetCount | None:
    if not isinstance(raw, dict):
        return None
    try:
        return VetCount(ok=int(raw.get("ok", 0)), open=int(raw.get("open", 0)), cut=int(raw.get("cut", 0)))
    except (TypeError, ValueError):
        return None
