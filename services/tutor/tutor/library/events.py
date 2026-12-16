"""The one event stream of the library page, ``GET /api/library/events`` (docs/V09-ARCH.md §9.2; WP9-B).

``LibraryEvents`` fans events out to the subscribed streams: ``import`` (``ImportProgress``, after each page, each
split, a failure), ``paper`` (``PaperChanged``) and ``question`` (``QuestionState``). WP9-G adds ``queue`` through
the same ``publish``. Every publish happens on the event loop (the runner, the watchers and the async routes run
there); ``publish_threadsafe`` is for the rare caller in a worker thread.

``PrepWatcher`` follows the lesson of a linked question through ``LessonStore.events`` until it is ready or failed,
writes the badge into ``questions.prep`` and publishes ``question`` and ``paper`` events. It is started by ``/link``,
by a chat problem, and at startup for the questions whose cached badge says a prep is running.

Events carry ids, counts and reason codes only; nothing here logs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from contracts.library import PaperChanged, QuestionState
from pydantic import BaseModel

from ..prep.store import LessonStore
from .store import LibraryStore, prep_from_state

log = logging.getLogger("tutor.library")


class LibraryEvents:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        # WP9-G: ``() -> [(event name, data)]``; a late subscriber's queue starts with these (the current ``queue``)
        self.snapshots: list[Callable[[], list[tuple[str, BaseModel]]]] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        for snap in self.snapshots:
            try:
                for item in snap():
                    q.put_nowait(item)
            except Exception:  # noqa: BLE001 - a snapshot must not refuse a subscriber
                log.exception("event snapshot failed")
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def publish(self, kind: str, data: BaseModel) -> None:
        for q in list(self._subs):
            q.put_nowait((kind, data))

    def publish_threadsafe(self, kind: str, data: BaseModel) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self.publish(kind, data)
        else:
            loop.call_soon_threadsafe(self.publish, kind, data)

    def paper(self, store: LibraryStore, pid: str) -> None:
        """A ``paper`` event with the paper's current status and badge counts (nothing when it is gone)."""
        s = store.paper_summary(pid)
        if s is not None:
            self.publish("paper", PaperChanged(id=s.id, rev=s.split_rev, status=s.status, counts=s.counts))


class PrepWatcher:
    def __init__(self, store: LibraryStore, lessons: LessonStore, events: LibraryEvents) -> None:
        self.store, self.lessons, self.events = store, lessons, events
        self._tasks: dict[str, asyncio.Task] = {}

    def watch(self, lesson_id: str) -> None:
        """Follow ``lesson_id`` (no-op when already followed or when there is no running loop)."""
        if lesson_id in self._tasks:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._follow(lesson_id))
        self._tasks[lesson_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(lesson_id, None))

    def apply(self, lesson_id: str, prep: str, reason: str | None) -> None:
        changed = self.store.set_prep(lesson_id, prep, reason)
        checks = self.store.answer_checks(qid for qid, _pid in changed)
        for qid, _pid in changed:
            self.events.publish("question", QuestionState(id=qid, prep=prep, lesson_id=lesson_id, reason=reason,
                                                          answer_check=checks.get(qid)))
        for pid in sorted({pid for _qid, pid in changed}):
            self.events.paper(self.store, pid)

    async def _follow(self, lesson_id: str) -> None:
        try:
            last: Any = None
            async for state in self.lessons.events(lesson_id):
                badge = prep_from_state(state)
                if badge != last:
                    self.apply(lesson_id, *badge)
                    last = badge
            if last is None:  # no state at all: the lesson is gone
                self.apply(lesson_id, "none", None)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a broken lesson file must not take the watcher's loop down
            log.exception("prep watcher of %s failed", lesson_id)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
