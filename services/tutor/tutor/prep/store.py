"""Lesson states: live ones in memory (with subscribers for SSE), finished ones on disk."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import AsyncIterator

from contracts import Lesson, LessonState

LESSON_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}")
TERMINAL = ("ready", "failed")


class LessonStore:
    def __init__(self, lessons_dir: Path):
        self.dir = Path(lessons_dir)
        self._states: dict[str, LessonState] = {}
        self._subs: dict[str, set[asyncio.Queue[LessonState]]] = {}
        self._loaded: dict[str, int] = {}  # lesson id -> mtime of the lesson.json held in memory

    def folder(self, lesson_id: str) -> Path | None:
        return self.dir / lesson_id if LESSON_ID.fullmatch(lesson_id) else None

    def publish(self, state: LessonState) -> None:
        if self._states.get(state.id) == state:
            return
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
                self._states[lesson_id] = LessonState(id=lesson_id, status="ready", lesson=lesson)
                self._loaded[lesson_id] = stamp
            return self._states[lesson_id]
        if folder and (folder / "state.json").is_file():
            return LessonState.model_validate_json((folder / "state.json").read_text(encoding="utf-8"))
        return None

    def lesson(self, lesson_id: str) -> Lesson | None:
        state = self.get(lesson_id)
        return state.lesson if state else None

    def ids(self) -> list[str]:
        on_disk = {p.parent.name for p in self.dir.glob("*/lesson.json")}
        return sorted(on_disk | set(self._states))

    async def events(self, lesson_id: str) -> AsyncIterator[LessonState]:
        """The current state, then every change until ready / failed."""
        queue: asyncio.Queue[LessonState] = asyncio.Queue()
        self._subs.setdefault(lesson_id, set()).add(queue)
        try:
            state = self.get(lesson_id)
            while state is not None:
                yield state
                if state.status in TERMINAL:
                    return
                state = await queue.get()
        finally:
            self._subs[lesson_id].discard(queue)
