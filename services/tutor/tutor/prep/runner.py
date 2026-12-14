"""``PrepRunner``: the prep jobs of one tutor process (docs/V09-ARCH.md §5.2; WP9-G). Extracted from ``api/routes.py``
(``start`` / ``resume_jobs`` / ``jobs`` / ``PrepFeed``), which keeps behaving the same for the chat; the batch queue
(``library/queue.py``) drives the same runner.

What it keeps from the routes of v0.6:

- A job leaves ``<lesson folder>/job.json`` (its request) until it ends. A process that finds one when it starts runs
  the job again (``resume_jobs``); a run that ends with the process dying ``MAX_JOB_RUNS`` times is given up
  (``failed`` / ``internal_error``); a clean shutdown (``shutdown``) does not count against the job.
- ``request`` is the chat's way in: join a job that is running, answer from the lesson cache, else start.

What is new:

- **User cancel is not shutdown.** ``cancel(lesson_id)`` (the user) deletes ``job.json`` at once, so nothing resumes
  the job, and ends it with ``failed`` / ``cancelled`` (``LessonState.reason``); ``shutdown()`` (the process closing)
  still leaves the request for the next process, and does not hold the run against the job.
- **End callbacks.** ``on_end(cb)`` gets a ``JobEnd`` for every job that stops: ``ready``, ``failed``, ``cancelled``
  (by the user), ``shutdown``, ``error`` (the task raised, which ``prepare`` is not supposed to do). ``on_start(cb)``
  gets the lesson id of every job that starts (the queue registers a chat job in its table with it).
- A job can run with other playback speeds than the runner's (``speeds=``; the batch queue may leave them out). The
  choice is kept in ``job.json`` so a resumed job runs the same way.

Nothing here logs problem text.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from dataclasses import dataclass
from typing import Callable, Literal

from contracts import Lesson, LessonState, Notice, StanzaReady

from .pipeline import (LESSON_CACHE_FILE, PrepDeps, forget_lesson, lesson_key, prepare, remember_lesson,
                       reusable_lesson)
from .store import JOB_FILE, LESSON_ID, LessonStore
from .tts import EXTRA_SPEEDS

log = logging.getLogger("tutor.api")

MAX_JOB_RUNS = 3  # runs of one job that may end with the process dying (crash, kill -9) before it is given up
CANCELLED = "cancelled"  # LessonState.reason of a job the user cancelled

EndKind = Literal["ready", "failed", "cancelled", "shutdown", "error"]


@dataclass(frozen=True)
class JobEnd:
    lesson_id: str
    kind: EndKind
    state: LessonState | None = None  # the final state of ``ready`` / ``failed``


def page_lesson(lesson: Lesson, closed: frozenset[str] | set[str] | tuple[str, ...] = ()) -> Lesson:
    """The lesson a page may see (v0.6, docs/V05-ARCH.md §3.4 revision 10): every poll without its answer and
    without its right / reveal sentences. FIX6 #4: figure labels, other polls' options and qa sentences that state
    the answer of a poll not in ``closed`` are trimmed too (``boardscript.poll.trim_answers``)."""
    if not lesson.polls:
        return lesson
    from boardscript.poll import trim_answers

    return trim_answers(lesson, closed)


class PrepFeed:
    """The ``stanza.ready`` and ``notice`` events of the prep jobs of this process, per lesson, for the SSE stream.
    Only the latest ``stanza.ready`` is kept (it carries everything playable so far); both are dropped when the job
    ends."""

    def __init__(self) -> None:
        self._last: dict[str, StanzaReady] = {}
        self._notices: dict[str, list[Notice]] = {}
        self._subs: dict[str, set[asyncio.Queue]] = {}

    def begin(self, lesson_id: str) -> None:
        self._last.pop(lesson_id, None)
        self._notices.pop(lesson_id, None)

    end = begin

    def stanza(self, lesson_id: str, ready: StanzaReady) -> None:
        ready = ready.model_copy(update={"lesson": page_lesson(ready.lesson)})  # the pipeline trims; trim again
        self._last[lesson_id] = ready
        self._put(lesson_id, ("stanza.ready", ready))

    def notice(self, lesson_id: str, notice: Notice) -> None:
        self._notices.setdefault(lesson_id, []).append(notice)
        self._put(lesson_id, ("notice", notice))

    def _put(self, lesson_id: str, item: tuple) -> None:
        for q in self._subs.get(lesson_id, ()):
            q.put_nowait(item)

    def subscribe(self, lesson_id: str) -> tuple[asyncio.Queue, list[tuple]]:
        q: asyncio.Queue = asyncio.Queue()
        self._subs.setdefault(lesson_id, set()).add(q)
        backlog: list[tuple] = [("notice", n) for n in self._notices.get(lesson_id, ())]
        if lesson_id in self._last:
            backlog.insert(0, ("stanza.ready", self._last[lesson_id]))
        return q, backlog

    def unsubscribe(self, lesson_id: str, q: asyncio.Queue) -> None:
        self._subs.get(lesson_id, set()).discard(q)


class PrepRunner:
    """``get_deps`` is called on first use, so importing the app does not load the kernel. ``stream`` (prepare a
    model-written lesson while it plays) and ``speeds`` (playback speeds to voice besides 1) are the defaults of the
    jobs started here. ``prepare_fn``: the pipeline (tests pass a fake)."""

    def __init__(self, store: LessonStore, get_deps: Callable[[], PrepDeps], *, stream: bool = True,
                 speeds: tuple[float, ...] = EXTRA_SPEEDS, prepare_fn=prepare,
                 max_job_runs: int | None = None) -> None:
        self.store = store
        self.get_deps = get_deps
        self.stream, self.speeds = stream, tuple(speeds)
        self.prepare_fn = prepare_fn
        self.max_job_runs = MAX_JOB_RUNS if max_job_runs is None else max_job_runs
        self.jobs: dict[str, asyncio.Task] = {}
        self.feed = PrepFeed()
        self._user_cancel: set[str] = set()
        self._end_cbs: list[Callable[[JobEnd], None]] = []
        self._start_cbs: list[Callable[[str], None]] = []

    # ---------------------------------------------------------------- listeners

    def on_end(self, cb: Callable[[JobEnd], None]) -> None:
        self._end_cbs.append(cb)

    def on_start(self, cb: Callable[[str], None]) -> None:
        self._start_cbs.append(cb)

    @staticmethod
    def _call(cbs, *args) -> None:
        for cb in list(cbs):
            try:
                cb(*args)
            except Exception:  # noqa: BLE001 - a listener must not break a prep job
                log.exception("prep runner listener failed")

    # ---------------------------------------------------------------- deps and the lesson cache

    def job_deps(self, speeds: tuple[float, ...] | None = None) -> PrepDeps:
        deps = self.get_deps()
        if dataclasses.is_dataclass(deps) and hasattr(deps, "stream"):
            deps = dataclasses.replace(deps, stream=self.stream,
                                       speeds=tuple(self.speeds if speeds is None else speeds))
        return deps

    async def cache_key(self, material_id: str | None, text: str | None) -> str | None:
        """``pipeline.lesson_key`` of a request; None (no lesson cache this time) when the material cannot be read
        now (the prep reports that) or the model wiring has no name."""
        deps = self.get_deps()
        sha: str | None = None
        if material_id:
            try:
                sha = (await deps.materials.get(material_id)).index.sha256
            except Exception:  # noqa: BLE001 - MaterialError and the like: no lesson cache this time
                return None
        try:
            return lesson_key(deps.model, text=text, material_sha=sha, engine=getattr(deps, "engine", "legacy"))
        except Exception:  # noqa: BLE001 - the cache is an optimization; the prep itself still runs
            log.exception("lesson cache key failed")
            return None

    def cached(self, lesson_id: str, key: str) -> bool:
        folder = self.store.dir / lesson_id
        state = self.store.get(lesson_id)
        if state is None or state.status != "ready" or not reusable_lesson(folder, key):
            return False
        try:  # a hit counts as use for the TTL prune
            (folder / LESSON_CACHE_FILE).touch()
        except OSError:
            pass
        return True

    async def request(self, lesson_id: str, material_id: str | None, text: str | None, *, force: bool = False,
                      speeds: tuple[float, ...] | None = None) -> Literal["joined", "cached", "started"]:
        """Make sure the lesson gets prepared: join the job that is running, answer from the lesson cache (docs/
        handoff/CACHE.md; ``force`` skips it), or start a job."""
        if lesson_id in self.jobs:
            return "joined"
        key = await self.cache_key(material_id, text)
        if lesson_id in self.jobs:  # another request started it while the key was being made
            return "joined"
        if not force and key is not None and self.cached(lesson_id, key):
            log.info("lesson %s: ready from the lesson cache", lesson_id)
            return "cached"
        self.start(lesson_id, material_id, text, key=key, speeds=speeds)
        return "started"

    # ---------------------------------------------------------------- jobs

    def start(self, lesson_id: str, material_id: str | None, text: str | None, run: int = 1, key: str | None = None,
              speeds: tuple[float, ...] | None = None) -> None:
        """``run``: how many runs of this job did not end cleanly, counting this one until it does. ``key``: the
        lesson-cache key (``pipeline.lesson_key``), recorded when the run ends with a complete ready lesson.
        ``speeds``: playback speeds to voice for this job (None = the runner's)."""
        store = self.store
        folder = store.dir / lesson_id

        def remember(run: int) -> None:
            request: dict = {"material_id": material_id, "text": text, "run": run, "key": key}
            if speeds is not None:
                request["speeds"] = list(speeds)
            (folder / JOB_FILE).write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")

        folder.mkdir(parents=True, exist_ok=True)
        forget_lesson(folder)  # until this run ends well, the folder holds no reusable lesson
        remember(run)
        self._user_cancel.discard(lesson_id)
        self.feed.begin(lesson_id)
        store.publish(LessonState(id=lesson_id, status="ocr"))
        job = asyncio.create_task(
            self.prepare_fn(lesson_id, self.job_deps(speeds), text=text, material_id=material_id,
                            on_state=store.publish, on_stanza=lambda r: self.feed.stanza(lesson_id, r),
                            on_notice=lambda n: self.feed.notice(lesson_id, n),
                            on_lesson=lambda lesson: store.partial(lesson_id, lesson))
        )
        self.jobs[lesson_id] = job

        def done(task: asyncio.Task) -> None:
            if self.jobs.get(lesson_id) is task:
                del self.jobs[lesson_id]
                self.feed.end(lesson_id)
                store.partial(lesson_id, None)
            by_user = lesson_id in self._user_cancel
            self._user_cancel.discard(lesson_id)
            end = JobEnd(lesson_id, "error")
            try:
                if task.cancelled():
                    if by_user:  # the user's cancel: gone for good, nothing resumes it
                        (folder / JOB_FILE).unlink(missing_ok=True)
                        self._mark_cancelled(lesson_id, folder)
                        end = JobEnd(lesson_id, "cancelled")
                    else:  # a clean shutdown (see ``shutdown``): leave the request to the next process
                        remember(run - 1)  # ... and do not hold this run against the job
                        end = JobEnd(lesson_id, "shutdown")
                else:
                    (folder / JOB_FILE).unlink(missing_ok=True)
                    if task.exception() is None:
                        state = task.result()
                        if key is not None:
                            remember_lesson(folder, state, key)
                        end = JobEnd(lesson_id, "ready" if state.status == "ready" else "failed", state)
            except OSError:  # the folder was swapped under us by a finishing write_package
                pass
            self._call(self._end_cbs, end)

        job.add_done_callback(done)
        self._call(self._start_cbs, lesson_id)

    def _mark_cancelled(self, lesson_id: str, folder) -> None:
        state = LessonState(id=lesson_id, status="failed", reason=CANCELLED, message="已取消")
        try:
            if not (folder / "lesson.json").is_file():  # else: the earlier good package stays
                (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
        except OSError:
            pass
        self.store.publish(state)

    def cancel(self, lesson_id: str, *, user: bool = True) -> bool:
        """Stop a running job. ``user=True`` (the user's cancel): ``job.json`` goes now, the lesson ends
        ``failed`` / ``cancelled`` and no process resumes it. ``user=False`` is what a closing process does
        (``shutdown``): the request stays for the next one. True when there was a running job."""
        folder = self.store.dir / lesson_id
        if user:
            (folder / JOB_FILE).unlink(missing_ok=True)
        task = self.jobs.get(lesson_id)
        if task is None:
            return False
        if user:
            self._user_cancel.add(lesson_id)
        task.cancel()
        return True

    def resume_jobs(self) -> list[str]:
        """Pick up the jobs a previous process (reloaded by ``pnpm dev``, or killed) left unfinished; returns the
        lesson ids started."""
        started: list[str] = []
        for marker in sorted(self.store.dir.glob(f"*/{JOB_FILE}")):
            lesson_id = marker.parent.name
            try:
                request = json.loads(marker.read_text(encoding="utf-8"))
                material_id, text, run = request.get("material_id"), request.get("text"), int(request.get("run", 1))
                key = request.get("key") if isinstance(request.get("key"), str) else None
                raw_speeds = request.get("speeds")
                speeds = tuple(float(x) for x in raw_speeds) if isinstance(raw_speeds, list) else None
            except (OSError, ValueError, TypeError, AttributeError):
                marker.unlink(missing_ok=True)
                continue
            if not LESSON_ID.fullmatch(lesson_id) or lesson_id in self.jobs:
                continue
            if run >= self.max_job_runs:  # it keeps dying with the process: stop, and say so
                marker.unlink(missing_ok=True)
                if not (marker.parent / "lesson.json").is_file():  # else: the earlier good package stays
                    state = LessonState(id=lesson_id, status="failed", reason="internal_error",
                                        message=f"备课任务被中断了 {run} 次，已放弃；请重新上传")
                    (marker.parent / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
                continue
            log.info("resuming prep job %s (run %d)", lesson_id, run + 1)
            self.start(lesson_id, material_id, text, run + 1, key, speeds)
            started.append(lesson_id)
        return started

    async def shutdown(self) -> None:
        """A clean shutdown. uvicorn kills the process right after the lifespan ends (it re-raises SIGTERM), so the
        jobs are cancelled here, where their ``done`` callbacks still get to run; their requests stay."""
        running = list(self.jobs.values())
        for job in running:
            job.cancel()
        await asyncio.gather(*running, return_exceptions=True)


__all__ = ["CANCELLED", "JobEnd", "MAX_JOB_RUNS", "PrepFeed", "PrepRunner", "page_lesson"]
