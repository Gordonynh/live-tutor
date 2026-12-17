"""``PrepQueue``: the batch prep queue of the question library (docs/V09-ARCH.md §6; WP9-G).

One row of ``prep_jobs`` per lesson to prepare (``prep_batches`` one per ``POST /prep``); ``PrepRunner`` runs the
lessons. The queue is a scheduler (an asyncio task, woken by an enqueue, a job's end, a pause or resume, and every
30 s) and the bookkeeper of what the jobs cost.

States: ``queued → running → done | failed | cancelled``. A whole-queue pause is a flag (``meta.queue_paused`` and
friends), not a row state. The badge of a question (``questions.prep``) is composed here from the row and the
``LessonStore`` (``prep_of``); ``attach`` puts that composition in front of the library's own ``prep_of`` and
``PrepWatcher.apply`` (no edit of ``library/api.py`` or ``events.py`` is needed for it).

Scheduling (§6.2)
    priority 0 = chat, 「现在就听」 (``POST /questions/{id}/open``); 1 = opened before; 2 = batch. Same priority: first in,
    first out. Priority 0 / 1 start at once (they take no batch slot) unless the queue is paused; batch jobs: at most
    ``concurrency`` (1–4, default 2) at a time, and none while ``concurrency + 2`` jobs of any kind are running.
    Nothing is pre-empted. A chat job (``POST /api/lessons``) starts at once, outside the queue, and gets a priority 0
    ``running`` row so its cost is booked (``on_start`` of the runner).
Retry (§6.3)
    ``model_rate_limited`` / ``model_timeout`` / ``model_unreachable`` / ``ingest_unavailable``: back to ``queued``
    after 1, 5, 30 minutes; the 4th failure is ``failed``. Three rate-limit failures within a minute pause the queue
    10 minutes (``rate_limited``). ``model_auth`` / ``model_not_configured``: the job goes back to ``queued`` (a chat lesson's
    row, no question and no batch, is ``failed``: its card says why) and the whole queue is paused until the user
    resumes it. Any other reason is ``failed`` (the user can redo it with
    ``force``).
Caps (§6.4)
    Before a job starts: today's spend + the estimates of the running jobs + its own estimate must not pass the daily
    cap, else the whole queue pauses (``budget``; lifted by a new day or a higher cap). A batch's cap (the user's
    confirmed 1.5 × estimate) works the same way for the batch, but only its rest is dropped: the queued rows become
    ``cancelled`` / ``budget``. Running jobs are never interrupted.
Restart (§6.3)
    ``startup`` runs after ``PrepRunner.resume_jobs``: a ``running`` row whose job the runner resumed (``job.json``)
    is claimed (its end is booked as usual); one with no job is ``done`` when the lesson is ready, ``failed`` when it
    was given up (``internal_error``) or cancelled, else ``queued`` again. ``queued`` rows keep their order.
    A user cancel deletes ``job.json`` (``PrepRunner.cancel``), so nothing resurrects; closing the process does not
    cancel (the rows stay ``running`` and are claimed by the next process).

Batch jobs keep the runner's playback speeds unless ``batch_speeds=()`` is passed: the design (§5.2) wants the first
open to fill them in, but a streamed lesson's unbaked stanzas are not kept on disk, so the speed packages cannot be
rebuilt afterwards (docs/handoff/V09-G.md). Nothing here logs question text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from contracts.library import (Cost, PrepEstimate, PrepQueued, PrepRequest, QueueBatch, QueueCancel, QueueJob,
                               QueuePatch, QueueState)

from ..prep.runner import CANCELLED, JobEnd, PrepRunner
from ..prep.store import LESSON_ID, lesson_id_for
from . import answers, cards, dedup, exemplars, search
from .spend import BATCH_CAP_FACTOR, Spend, day_start, local_day

log = logging.getLogger("tutor.library")

RETRY_DELAYS = (60.0, 300.0, 1800.0)  # seconds before the 1st, 2nd, 3rd automatic retry; the 4th failure is final
RETRY_REASONS = frozenset({"model_rate_limited", "model_timeout", "model_unreachable", "ingest_unavailable"})
PAUSING_REASONS = frozenset({"model_auth", "model_not_configured"})
RATE_BURST, RATE_BURST_S, RATE_PAUSE_S = 3, 60.0, 600.0  # 3 rate-limit failures within a minute: pause 10 minutes
SWEEP_S = 30.0
MAX_JOBS, MAX_BATCHES = 30, 10
EXTRA_SLOTS = 2  # jobs of priority 0 / 1 that may run beside a full set of batch jobs
NOW, OPENED, BATCH = 0, 1, 2  # priorities
LIVE = ("queued", "running")


def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(r) if r is not None else None


@dataclass
class _Item:
    """One lesson a request would queue."""

    lesson_id: str
    material_id: str | None
    text: str | None
    question_id: int
    questions: list[int] = field(default_factory=list)


@dataclass
class _Plan:
    selected: int = 0
    skipped: int = 0
    reused: int = 0
    items: dict[str, _Item] = field(default_factory=dict)
    attach: dict[int, str] = field(default_factory=dict)  # question id -> lesson it should point at


class PrepQueue:
    def __init__(self, lib: Any, runner: PrepRunner, spend: Spend, *, clock: Callable[[], float] = time.time,
                 min_publish_interval: float = 1.0, batch_speeds: tuple[float, ...] | None = None) -> None:
        """``lib``: the ``LibraryService`` (``db``, ``store``, ``events``, ``lessons``, ``sessions``, ``watcher``).
        ``batch_speeds``: playback speeds of batch jobs (None = the runner's)."""
        self.lib, self.runner, self.spend = lib, runner, spend
        self.db, self.store, self.events, self.lessons = lib.db, lib.store, lib.events, lib.lessons
        self.clock = clock
        self.min_publish_interval = min_publish_interval
        self.batch_speeds = batch_speeds
        self._live: dict[str, tuple[str, int, bool]] = {}  # lesson id -> (state, priority, force) of live rows
        self.paused, self.pause_reason, self.resume_at = False, None, None
        self._pause_day: str | None = None
        self.concurrency = 2
        self._rate_fails: list[float] = []
        self._cancelling: set[str] = set()  # running jobs the user cancelled that have not stopped yet
        self._orig_prep_of: Callable[[str], tuple[str, str | None]] = lambda lid: ("none", None)
        self._orig_apply: Callable[[str, str, str | None], None] | None = None
        self._lock: asyncio.Lock | None = None
        self._wake_ev: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._closed = True
        self._last_pub = 0.0
        self._pub_timer: asyncio.TimerHandle | None = None
        runner.on_end(self._on_end)
        runner.on_start(self._on_start)

    # ================================================================== wiring

    def attach(self) -> None:
        """Put the queue's badges in front of the library's: ``store.prep_of`` and ``watcher.apply``."""
        self._orig_prep_of = self.store.prep_of or (lambda lid: ("none", None))
        self.store.prep_of = self.prep_of
        self._orig_apply = self.lib.watcher.apply
        self.lib.watcher.apply = self._apply_badge  # type: ignore[method-assign]
        self.events.snapshots.append(lambda: [("queue", self.state())])

    def prep_of(self, lesson_id: str) -> tuple[str, str | None]:
        """The badge of a lesson: the queue's row when it has a live one, else the ``LessonStore``'s, where a job
        the user cancelled counts as not prepared."""
        if lesson_id in self._cancelling:
            return "none", None
        live = self._live.get(lesson_id)
        if live is not None:
            state, _prio, force = live
            if state == "running":
                return "running", None
            orig = self._orig_prep_of(lesson_id)
            if force and orig[0] == "ready":  # a redo waits; the lesson that is there stays playable
                return orig
            return ("paused" if self.paused else "queued"), None
        prep, reason = self._orig_prep_of(lesson_id)
        if prep == "failed" and reason == CANCELLED:
            return "none", None
        return prep, reason

    def _apply_badge(self, lesson_id: str, prep: str, reason: str | None) -> None:
        if lesson_id in self._live or (prep == "failed" and reason == CANCELLED):
            prep, reason = self.prep_of(lesson_id)
        assert self._orig_apply is not None
        self._orig_apply(lesson_id, prep, reason)

    def _badge(self, lesson_id: str) -> None:
        """Write the badge of ``lesson_id``'s questions and tell the page (``question`` and ``paper`` events)."""
        prep, reason = self.prep_of(lesson_id)
        assert self._orig_apply is not None
        self._orig_apply(lesson_id, prep, reason)

    # ================================================================== lifecycle

    async def startup(self, *, run_loop: bool = True) -> None:
        """After ``PrepRunner.resume_jobs``: load the flags, claim the jobs of the last process, start the loop."""
        self._lock = asyncio.Lock()
        self._wake_ev = asyncio.Event()
        self._closed = False
        await asyncio.to_thread(self.db.ensure)
        self._load_flags()
        self._claim()
        self._reload_live()
        for lid in list(self._live):
            self._badge(lid)
        if run_loop:
            self._task = asyncio.get_running_loop().create_task(self._run())
        self.wake()
        self.publish(force=True)

    async def shutdown(self) -> None:
        """The process closes: stop scheduling. Rows and ``job.json`` stay as they are (the next process claims them);
        this is not a cancel."""
        self._closed = True
        if self._pub_timer is not None:
            self._pub_timer.cancel()
            self._pub_timer = None
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def wake(self) -> None:
        if self._wake_ev is not None:
            self._wake_ev.set()

    async def _run(self) -> None:
        while not self._closed:
            try:
                await self.schedule()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad pass must not stop the queue
                log.exception("prep queue pass failed")
            assert self._wake_ev is not None
            try:
                await asyncio.wait_for(self._wake_ev.wait(), self._next_wait())
            except asyncio.TimeoutError:
                pass
            self._wake_ev.clear()

    def _next_wait(self) -> float:
        wait = SWEEP_S
        now = self.clock()
        with self.db.connect() as conn:
            r = conn.execute("SELECT MIN(next_at) AS t FROM prep_jobs WHERE state = 'queued' AND next_at > ?",
                             (now,)).fetchone()
        if r["t"] is not None:
            wait = min(wait, max(0.05, r["t"] - now))
        if self.resume_at is not None:
            wait = min(wait, max(0.05, self.resume_at - now))
        return wait

    # ================================================================== flags (meta)

    def _load_flags(self) -> None:
        g = self.db.meta_get
        self.paused = g("queue_paused") == "1"
        self.pause_reason = g("queue_pause_reason") if self.paused else None
        raw = g("queue_resume_at")
        self.resume_at = float(raw) if raw and self.paused else None
        try:
            self.concurrency = min(4, max(1, int(g("queue_concurrency") or 2)))
        except ValueError:
            self.concurrency = 2

    def _save_flags(self) -> None:
        self.db.meta_set("queue_paused", "1" if self.paused else "0")
        self.db.meta_set("queue_pause_reason", self.pause_reason or "")
        self.db.meta_set("queue_resume_at", "" if self.resume_at is None else repr(self.resume_at))
        self.db.meta_set("queue_concurrency", str(self.concurrency))

    def _set_pause(self, paused: bool, reason: str | None = None, resume_at: float | None = None) -> None:
        flipped = paused != self.paused
        self.paused, self.pause_reason, self.resume_at = paused, reason if paused else None, resume_at if paused else None
        self._pause_day = local_day(self.clock()) if paused and reason == "budget" else None
        self._save_flags()
        if paused:
            log.info("prep queue paused (%s)", reason)
        else:
            log.info("prep queue resumed")
        if flipped:  # queued questions say 排队中 or 已暂停
            for lid, (state, _p, _f) in list(self._live.items()):
                if state == "queued":
                    self._badge(lid)
        self.wake()
        self.publish()

    def _tick_pause(self, now: float) -> None:
        if not self.paused:
            return
        if self.pause_reason == "rate_limited" and self.resume_at is not None and now >= self.resume_at:
            self._rate_fails.clear()
            self._set_pause(False)
        elif self.pause_reason == "budget" and self._pause_day is not None and local_day(now) != self._pause_day:
            self._set_pause(False)  # a new day: the cap starts from zero again

    # ================================================================== rows

    def _reload_live(self) -> None:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT lesson_id, state, priority, est_json FROM prep_jobs WHERE state IN "
                                "('queued', 'running') AND lesson_id IS NOT NULL").fetchall()
        self._live = {r["lesson_id"]: (r["state"], r["priority"], bool(self._est(r["est_json"]).get("force")))
                      for r in rows}

    @staticmethod
    def _est(raw: str | None) -> dict[str, Any]:
        try:
            v = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}

    def _est_cost(self, row: dict[str, Any]) -> float:
        est = self._est(row.get("est_json"))
        if est.get("unit") == self.spend.unit:
            return float(est.get("amount", 0.0))
        return self.spend.per_lesson()[0].amount

    def _update(self, row_id: int, **fields: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE prep_jobs SET {sets} WHERE id = ?", (*fields.values(), row_id))

    def _set_state(self, row: dict[str, Any], state: str, **fields: Any) -> None:
        self._update(row["id"], state=state, **fields)
        lid = row["lesson_id"]
        if lid is not None:
            if state in LIVE:
                self._live[lid] = (state, fields.get("priority", row["priority"]),
                                   bool(self._est(row.get("est_json")).get("force")))
            else:
                self._live.pop(lid, None)

    def _live_row(self, lesson_id: str, *states: str) -> dict[str, Any] | None:
        states = states or LIVE
        with self.db.connect() as conn:
            r = conn.execute(f"SELECT * FROM prep_jobs WHERE lesson_id = ? AND state IN ({','.join('?' * len(states))})"
                             " ORDER BY id DESC LIMIT 1", (lesson_id, *states)).fetchone()
        return _row(r)

    def _insert(self, *, question_id: int | None, lesson_id: str, material_id: str | None, text: str | None,
                priority: int, state: str = "queued", batch_id: str | None = None, force: bool = False,
                started: bool = False, est: Cost | None = None) -> int | None:
        est = est or self.spend.per_lesson()[0]
        now = self.clock()
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO prep_jobs (question_id, lesson_id, material_id, text, priority, state, batch_id, "
                "est_json, created_at, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (question_id, lesson_id, material_id, None if material_id else text, priority, state, batch_id,
                 json.dumps({"amount": est.amount, "unit": est.unit, "force": force}), now, now if started else None))
            if cur.rowcount == 0:
                return None
            row_id = cur.lastrowid
        self._live[lesson_id] = (state, priority, force)
        return row_id

    # ================================================================== planning and enqueue

    def _target(self, q: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
        """``(lesson id, material id, text)`` a question is prepared from; the lesson id is None when it has nothing
        to prepare from. A lesson the question already points at (a chat problem) is kept."""
        material = q.get("material_id") or None
        text = None if material else (q.get("text") or "").strip() or None
        col = q.get("lesson_id")
        if col and LESSON_ID.fullmatch(col) and self.lessons.get(col) is not None:
            return col, material, text
        if not material and not text:
            return None, None, None
        return lesson_id_for(material, text), material, text

    def _is_ready(self, lesson_id: str) -> bool:
        return self._orig_prep_of(lesson_id)[0] == "ready"

    def _same_lessons(self, qid: int) -> list[str]:
        """Lessons of the questions that are the same question as ``qid`` (WP9-F's ``similar``, kind ``same``)."""
        try:
            with self.db.connect() as conn:
                rows = conn.execute("SELECT q.id, q.lesson_id FROM similar s JOIN questions q ON q.id = s.other_id "
                                    "WHERE s.question_id = ? AND s.kind = 'same'", (qid,)).fetchall()
        except sqlite3.OperationalError:
            return []
        out: list[str] = []
        for r in rows:
            q = self.store.question_row(r["id"])
            lid = self._target(q)[0] if q is not None else None
            if lid:
                out.append(lid)
        try:  # WP9-F: the best twin that has a ready / running / queued lesson of its own (a lesson it adopted too)
            with self.db.connect() as conn:
                twin = dedup.same_lesson(conn, qid)
        except sqlite3.OperationalError:
            twin = None
        if twin is not None and LESSON_ID.fullmatch(twin[0]) and twin[0] not in out:
            out.append(twin[0])
        return out

    def _twin_has(self, qid: int, lesson_id: str) -> bool:
        """True when WP9-F's ``same_lesson`` says the twin's lesson ``lesson_id`` is ready, running or queued."""
        try:
            with self.db.connect() as conn:
                twin = dedup.same_lesson(conn, qid)
        except sqlite3.OperationalError:
            return False
        return twin is not None and twin[0] == lesson_id

    def _question_ids(self, req: PrepRequest) -> list[int] | None:
        if req.question_ids is not None:
            return list(dict.fromkeys(req.question_ids))
        with self.db.connect() as conn:
            if conn.execute("SELECT 1 FROM papers WHERE id = ?", (req.paper_id,)).fetchone() is None:
                return None
            return [r["id"] for r in conn.execute("SELECT id FROM questions WHERE paper_id = ? ORDER BY ord",
                                                  (req.paper_id,))]

    def plan(self, req: PrepRequest) -> _Plan | None:
        """What a request would do (None: unknown paper). ``selected = skipped + reused + to_prep``; a question is
        counted once, in the first bucket that fits (docs/handoff/V09-E0.md)."""
        ids = self._question_ids(req)
        if ids is None:
            return None
        plan = _Plan(selected=len(ids))
        for qid in ids:
            q = self.store.question_row(qid)
            lid, material, text = self._target(q) if q is not None else (None, None, None)
            if q is None or lid is None:
                plan.skipped += 1
                continue
            if lid in plan.items:  # the same lesson as an earlier question of this request
                plan.items[lid].questions.append(qid)
                plan.reused += 1
                continue
            if lid in self._live:  # already queued or running
                plan.skipped += 1
                plan.attach[qid] = lid
                continue
            if req.only_missing and not req.force and self._is_ready(lid):
                plan.skipped += 1
                plan.attach[qid] = lid
                continue
            if not req.force:
                same = next((s for s in self._same_lessons(qid)
                             if s != lid and (s in self._live or s in plan.items or self._is_ready(s)
                                              or self._twin_has(qid, s))), None)
                if same is not None:
                    plan.reused += 1
                    plan.attach[qid] = same
                    if same in plan.items:
                        plan.items[same].questions.append(qid)
                    continue
            plan.items[lid] = _Item(lid, material, text, qid, [qid])
        return plan

    def estimate(self, req: PrepRequest) -> PrepEstimate | None:
        plan = self.plan(req)
        if plan is None:
            return None
        per, history = self.spend.per_lesson()
        n = len(plan.items)
        total = Cost(amount=per.amount * n, unit=per.unit)
        today, cap = self.spend.today(self.clock()), self.spend.daily_cap()
        return PrepEstimate(selected=plan.selected, skipped=plan.skipped, reused=plan.reused, to_prep=n,
                            per_lesson=per, history=history, total=total,
                            cap=Cost(amount=total.amount * BATCH_CAP_FACTOR, unit=per.unit),
                            today=today, daily_cap=cap, over_daily=today.amount + total.amount > cap.amount,
                            priced=self.spend.priced)

    def enqueue(self, req: PrepRequest) -> PrepQueued | None:
        """``POST /prep``: queue the lessons the request needs (None: unknown paper)."""
        plan = self.plan(req)
        if plan is None:
            return None
        touched: list[tuple[int, str]] = []  # (question id, lesson id) to link and announce
        per, _ = self.spend.per_lesson()
        batch_id: str | None = None
        cap: Cost | None = None
        queued = 0
        if plan.items:
            batch_id = "pb" + uuid.uuid4().hex[:12]
            cap = req.cap if req.cap is not None and req.cap.unit == per.unit else \
                Cost(amount=per.amount * len(plan.items) * BATCH_CAP_FACTOR, unit=per.unit)
            est = {"amount": per.amount * len(plan.items), "unit": per.unit}
            with self.db.connect() as conn:
                conn.execute("INSERT INTO prep_batches (id, cap_amount, cap_unit, total, est_json, created_at) "
                             "VALUES (?, ?, ?, 0, ?, ?)", (batch_id, cap.amount, cap.unit, json.dumps(est),
                                                           self.clock()))
            for item in plan.items.values():
                row_id = self._insert(question_id=item.question_id, lesson_id=item.lesson_id,
                                      material_id=item.material_id, text=item.text, priority=BATCH,
                                      batch_id=batch_id, force=req.force, est=per)
                if row_id is None:  # lost the race for the lesson: it is queued already
                    plan.reused += 1
                else:
                    queued += 1
                touched.extend((qid, item.lesson_id) for qid in item.questions)
            with self.db.connect() as conn:
                conn.execute("UPDATE prep_batches SET total = ? WHERE id = ?", (queued, batch_id))
                if queued == 0:
                    conn.execute("DELETE FROM prep_batches WHERE id = ?", (batch_id,))
            if queued == 0:
                batch_id, cap = None, None
        touched.extend(plan.attach.items())
        self._announce(touched)
        self.wake()
        self.publish()
        return PrepQueued(batch_id=batch_id, queued=queued, reused=plan.reused, skipped=plan.skipped, cap=cap)

    def _announce(self, pairs: list[tuple[int, str]]) -> None:
        """Point each question at its lesson and send the ``question`` and ``paper`` events."""
        papers: set[str] = set()
        for qid, lid in dict.fromkeys(pairs):
            state = self.store.link(qid, lid)
            if state is None:
                continue
            if self._refresh_answer(qid, lid):  # the event is a snapshot: carry the value the check just wrote
                state = state.model_copy(update={"answer_check": self.store.answer_checks([qid]).get(qid)})
            self.events.publish("question", state)
            q = self.store.question_row(qid)
            if q is not None:
                papers.add(q["paper_id"])
            self._link_session(qid, lid)
        for pid in sorted(papers):
            self.events.paper(self.store, pid)

    def _link_session(self, qid: int, lesson_id: str) -> None:
        """A session opened for the question follows its lesson once the lesson exists."""
        sessions = getattr(self.lib, "sessions", None)
        if sessions is None or self.lessons.get(lesson_id) is None:
            return
        row = sessions.by_question(qid)
        if row is not None and row["lesson_id"] != lesson_id:
            sessions.set_lesson(row["id"], lesson_id)

    # ================================================================== open (「现在就听」)

    async def open_question(self, qid: int) -> str | None:
        """``POST /questions/{id}/open``: make sure the question's lesson is on its way, first in line; returns the
        lesson id once there is a lesson to follow (the job has started, or it is ready), else None (the queue is
        paused: the question says 排队中)."""
        q = self.store.question_row(qid)
        if q is None:
            return None
        lid, material, text = self._target(q)
        if lid is None:
            return q.get("lesson_id")
        live = self._live.get(lid)
        if live is not None:
            if live[0] == "queued" and live[1] > NOW:  # jump the line
                row = self._live_row(lid, "queued")
                if row is not None:
                    self._set_state(row, "queued", priority=NOW, next_at=None)
        else:
            state = self.lessons.get(lid)
            usable = state is not None and not (state.status == "failed" and state.reason == CANCELLED)
            if not usable:
                self._insert(question_id=qid, lesson_id=lid, material_id=material, text=text, priority=NOW)
        self._announce([(qid, lid)])
        self.wake()
        await self.schedule()
        if self.paused:  # 「现在就听」 is a gesture of the user's, as a chat problem is: a pause holds the batch, not this
            await self._start_now(lid)
        self.publish()
        return lid if self.lessons.get(lid) is not None else None

    # ================================================================== scheduler

    async def _start_now(self, lesson_id: str) -> None:
        """Start the priority 0 row of ``lesson_id`` although the queue is paused (never a row that is waiting out a
        failure: its ``reason`` is set, and starting it again is what the pause is there to stop)."""
        assert self._lock is not None
        async with self._lock:
            row = self._live_row(lesson_id, "queued")
            if row is not None and row["priority"] <= NOW and not row.get("reason"):
                await self._start(row, self.clock())

    async def schedule(self) -> None:
        """Start whatever may start now (one pass; the loop calls it, so do the routes and the tests)."""
        assert self._lock is not None, "startup() first"
        async with self._lock:
            now = self.clock()
            self._tick_pause(now)
            while not self._closed and not self.paused:
                row = self._pick(now)
                if row is None:
                    break
                await self._start(row, now)
            self.publish()

    def _counts(self) -> tuple[int, int]:
        with self.db.connect() as conn:
            r = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(priority >= 2), 0) AS b FROM prep_jobs "
                             "WHERE state = 'running'").fetchone()
        return int(r["n"]), int(r["b"])

    def _pick(self, now: float) -> dict[str, Any] | None:
        running, batch_running = self._counts()
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM prep_jobs WHERE state = 'queued' AND (next_at IS NULL OR next_at <= ?) "
                "ORDER BY priority, id LIMIT 200", (now,))]
        for row in rows:
            if row["priority"] >= BATCH and (batch_running >= self.concurrency
                                             or running >= self.concurrency + EXTRA_SLOTS):
                return None  # the rest are batch jobs too
            est = self._est_cost(row)
            if row["batch_id"] is not None and self._batch_over(row, est):
                self._cancel_batch_rest(row["batch_id"])
                continue
            if self._day_over(est):
                self._set_pause(True, "budget")
                return None
            return row
        return None

    def _running_est(self, batch_id: str | None = None) -> float:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT est_json FROM prep_jobs WHERE state = 'running'"
                                + (" AND batch_id = ?" if batch_id else ""), (batch_id,) if batch_id else ()).fetchall()
        unit = self.spend.unit
        return sum(float(e["amount"]) for e in (self._est(r["est_json"]) for r in rows)
                   if e.get("unit") == unit and "amount" in e)

    def _day_over(self, est: float) -> bool:
        cap = self.spend.daily_cap()
        return self.spend.today(self.clock()).amount + self._running_est() + est > cap.amount + 1e-9

    def _batch_over(self, row: dict[str, Any], est: float) -> bool:
        with self.db.connect() as conn:
            b = conn.execute("SELECT cap_amount, cap_unit FROM prep_batches WHERE id = ?",
                             (row["batch_id"],)).fetchone()
        if b is None or b["cap_amount"] is None or b["cap_unit"] != self.spend.unit:
            return False
        spent = self.spend.batch_spent(row["batch_id"]) + self._running_est(row["batch_id"])
        return spent + est > b["cap_amount"] + 1e-9

    def _cancel_batch_rest(self, batch_id: str) -> None:
        """The batch is out of money: the rest of its queued rows are ``cancelled`` / ``budget``."""
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM prep_jobs WHERE batch_id = ? AND state = 'queued'",
                                                  (batch_id,))]
        log.info("prep batch %s reached its cap: %d queued job(s) cancelled", batch_id, len(rows))
        self._finish_rows(rows, "cancelled", "budget")

    def _finish_rows(self, rows: list[dict[str, Any]], state: str, reason: str) -> None:
        """Queued rows end without running."""
        now = self.clock()
        for row in rows:
            self._set_state(row, state, reason=reason, ended_at=now)
        for row in rows:
            if row["lesson_id"]:
                self._badge(row["lesson_id"])
        self.publish()

    async def _start(self, row: dict[str, Any], now: float) -> None:
        lid = row["lesson_id"]
        force = bool(self._est(row.get("est_json")).get("force"))
        self._set_state(row, "running", started_at=now, next_at=None)
        speeds = self.batch_speeds if row["priority"] >= BATCH else None
        try:
            outcome = await self.runner.request(lid, row["material_id"], row["text"], force=force, speeds=speeds)
        except Exception:  # noqa: BLE001 - a job that cannot start fails alone
            log.exception("prep job %s could not start", row["id"])
            self._set_state(row, "failed", reason="internal_error", ended_at=self.clock())
            self._after(row)
            return
        if outcome == "cached":  # nothing to run: the lesson is there and costs nothing
            self._set_state(row, "done", ended_at=self.clock(),
                            cost_json=json.dumps({"amount": 0.0, "unit": self.spend.unit}))
            self._after(row)
            return
        self._badge(lid)
        for qid in self._questions_of(lid):
            self._link_session(qid, lid)
        watcher = getattr(self.lib, "watcher", None)
        if watcher is not None:
            watcher.watch(lid)
        self.publish()

    def _questions_of(self, lesson_id: str) -> list[int]:
        with self.db.connect() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM questions WHERE lesson_id = ?", (lesson_id,))]

    def _after(self, row: dict[str, Any]) -> None:
        if row["lesson_id"]:
            self._badge(row["lesson_id"])
        self.wake()
        self.publish()

    # ================================================================== job ends

    def _on_start(self, lesson_id: str) -> None:
        """A job started in the runner: a chat job (no row yet) gets a priority 0 ``running`` row, a queued row of
        the same lesson starts running with it."""
        self._clear_answers(lesson_id)
        live = self._live.get(lesson_id)
        if live is not None and live[0] == "running":
            return
        if live is not None:
            row = self._live_row(lesson_id, "queued")
            if row is not None:
                self._set_state(row, "running", priority=min(row["priority"], NOW), started_at=self.clock(),
                                next_at=None)
        else:
            folder = self.runner.store.dir / lesson_id
            request = self._job_request(folder)
            self._insert(question_id=None, lesson_id=lesson_id, material_id=request.get("material_id"),
                         text=request.get("text"), priority=NOW, state="running", started=True)
        self.wake()
        self.publish()

    @staticmethod
    def _job_request(folder) -> dict[str, Any]:
        from ..prep.store import JOB_FILE

        try:
            v = json.loads((folder / JOB_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return v if isinstance(v, dict) else {}

    def _on_end(self, end: JobEnd) -> None:
        if end.kind == "shutdown":  # the process is closing: the row stays running, the next process claims it
            return
        self._cancelling.discard(end.lesson_id)
        row = self._live_row(end.lesson_id, "running")
        if row is None:
            return
        now = self.clock()
        if end.kind == "ready":
            self._done(row, now)
        elif end.kind == "failed":
            self._failed(row, end.state.reason if end.state is not None else None, now)
        elif end.kind == "cancelled":
            self._set_state(row, "cancelled", reason="user", ended_at=now)
        else:
            self._failed(row, "internal_error", now)
        self._after(row)

    def _done(self, row: dict[str, Any], now: float) -> None:
        cost = self.spend.job_cost(self.runner.store.dir / row["lesson_id"])
        self._set_state(row, "done", ended_at=now, cost_json=cost.model_dump_json(), reason=None)
        self.spend.add("job", str(row["id"]), cost, now)
        self._harvest_cards(row["lesson_id"])
        self._check_answers(row["lesson_id"])
        exemplars.consider_soon(self.db, self.runner.store.dir, row["lesson_id"])  # V12 §9.2: background, never raises

    def _harvest_cards(self, lesson_id: str) -> None:
        """The lesson is ready: its card's method names become topic tags of its questions (WP9-F ``cards``), then the
        search rows are written again so the ``tags`` column carries them. Never lets a failure reach the queue."""
        try:
            ids = self._questions_of(lesson_id)
            if not ids:
                return
            with self.db.connect() as conn:
                if cards.apply(conn, ids, self.runner.store.dir):
                    search.write_rows(conn, ids)
        except Exception as exc:  # noqa: BLE001
            log.warning("queue card harvest failed (%s)", type(exc).__name__)

    def _check_answers(self, lesson_id: str) -> None:
        """WP9-K: the lesson is ready: compare its questions' printed answers (``answers.check_lesson``) and tell the
        page. Library data only, never the lesson's; never lets a failure reach the queue."""
        try:
            self._answer_events(answers.check_lesson(self.db, self.runner.store.dir, lesson_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("queue answer check failed (%s)", type(exc).__name__)

    def _clear_answers(self, lesson_id: str) -> None:
        """WP9-K: a job of ``lesson_id`` started (a new lesson or a redo): its questions are 「not compared」 again."""
        try:
            self._answer_events(answers.clear(self.db, lesson_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("queue answer check failed (%s)", type(exc).__name__)

    def _refresh_answer(self, qid: int, lesson_id: str) -> bool:
        """WP9-K: a question linked to ``lesson_id``: compare now if that lesson is ready and the row has no value,
        else clear the row (the event that follows carries it). True when the row's value changed."""
        try:
            state = self.lessons.get(lesson_id)
            return answers.refresh(self.db, self.runner.store.dir, qid, lesson_id,
                                   state is not None and state.status == "ready")
        except Exception as exc:  # noqa: BLE001
            log.warning("queue answer check failed (%s)", type(exc).__name__)
            return False

    def _answer_events(self, qids: list[int]) -> None:
        for qid in qids:
            state = self.store.question_state(qid)
            if state is not None:
                self.events.publish("question", state)

    def _failed(self, row: dict[str, Any], reason: str | None, now: float) -> None:
        reason = reason or "model_error"
        if reason in RETRY_REASONS:
            if reason == "model_rate_limited":
                self._rate_fails = [t for t in self._rate_fails if now - t < RATE_BURST_S] + [now]
                if len(self._rate_fails) >= RATE_BURST and not self.paused:
                    self._set_pause(True, "rate_limited", now + RATE_PAUSE_S)
            attempts = row["attempts"]
            if attempts < len(RETRY_DELAYS):
                self._set_state(row, "queued", attempts=attempts + 1, next_at=now + RETRY_DELAYS[attempts],
                                reason=reason, started_at=None)
                return
        elif reason in PAUSING_REASONS:  # the user must fix the connection: nothing starts until they resume
            if row["question_id"] is not None or row["batch_id"] is not None:
                self._set_state(row, "queued", reason=reason, started_at=None)
            else:  # V13-FIX1: a chat lesson's card shows the reason and the student asks again; parked, it would rerun
                self._set_state(row, "failed", reason=reason, ended_at=now)  # unasked at the next resume (and pause
            if not self.paused:                                               # the queue again when still no model)
                self._set_pause(True, reason)
            return
        self._set_state(row, "failed", reason=reason, ended_at=now)

    # ================================================================== restart

    def _claim(self) -> None:
        """Rows the last process left ``running``: claim the runner's resumed jobs, settle the others."""
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM prep_jobs WHERE state = 'running' ORDER BY id")]
        now = self.clock()
        for row in rows:
            lid = row["lesson_id"]
            if lid is None or lid in self.runner.jobs:
                continue  # claimed: its end is booked by ``_on_end``
            state = self.lessons.get(lid)
            if state is not None and state.status == "ready":
                self._done(row, now)
            elif state is not None and state.status == "failed" and state.reason == CANCELLED:
                self._set_state(row, "cancelled", reason="user", ended_at=now)
            elif state is not None and state.status == "failed" and state.reason == "internal_error":
                self._set_state(row, "failed", reason="internal_error", ended_at=now)  # given up (MAX_JOB_RUNS)
            else:
                self._update(row["id"], state="queued", started_at=None)
        self._reload_live()
        for lid in list(self.runner.jobs):  # a resumed job nobody asked the queue for (a chat job)
            if lid not in self._live:
                self._on_start(lid)

    # ================================================================== user actions

    def patch(self, p: QueuePatch) -> QueueState:
        fields = p.model_fields_set
        if "concurrency" in fields and p.concurrency is not None:
            self.concurrency = p.concurrency
            self._save_flags()
        if "daily_cap" in fields and p.daily_cap is not None:
            self.spend.set_daily_cap(p.daily_cap)
            if self.paused and self.pause_reason == "budget":  # a higher cap may let the queue run again
                self._set_pause(False)
        if "paused" in fields and p.paused is not None:
            if p.paused:
                self._set_pause(True, "user")
            else:
                self._rate_fails.clear()
                self._set_pause(False)
        self.wake()
        self.publish()
        return self.state()

    def cancel(self, req: QueueCancel) -> QueueState:
        """Cancel queued rows at once and running jobs through the runner (the user's cancel: ``job.json`` goes)."""
        with self.db.connect() as conn:
            if req.batch_id is not None:
                rows = conn.execute("SELECT * FROM prep_jobs WHERE batch_id = ? AND state IN ('queued', 'running')",
                                    (req.batch_id,)).fetchall()
            else:
                if req.question_ids is not None:
                    ids = list(dict.fromkeys(req.question_ids))
                    qs = f"SELECT id FROM questions WHERE id IN ({','.join('?' * len(ids))})"
                    args: tuple = tuple(ids)
                else:
                    qs, args = "SELECT id FROM questions WHERE paper_id = ?", (req.paper_id,)
                rows = conn.execute(
                    f"SELECT * FROM prep_jobs WHERE state IN ('queued', 'running') AND (question_id IN ({qs}) OR "
                    f"lesson_id IN (SELECT lesson_id FROM questions WHERE id IN ({qs}) AND lesson_id IS NOT NULL))",
                    args + args).fetchall()
            rows = [dict(r) for r in rows]
        now = self.clock()
        for row in rows:
            if row["state"] == "running" and row["lesson_id"]:
                self._cancelling.add(row["lesson_id"])  # the job is stopping: the question is not being prepared
                self.runner.cancel(row["lesson_id"], user=True)
            self._set_state(row, "cancelled", reason="user", ended_at=now)
        for row in rows:
            if row["lesson_id"]:
                self._badge(row["lesson_id"])

        papers = {r["paper_id"] for r in (self.store.question_row(q) for q in {x["question_id"] for x in rows
                                                                               if x["question_id"]}) if r}
        for pid in sorted(papers):
            self.events.paper(self.store, pid)
        self.wake()
        self.publish()
        return self.state()

    # ================================================================== state and events

    def state(self) -> QueueState:
        now = self.clock()
        midnight = day_start(now)
        with self.db.connect() as conn:
            n = {r["state"]: r["c"] for r in conn.execute("SELECT state, COUNT(*) AS c FROM prep_jobs GROUP BY state")}
            today = {r["state"]: r["c"] for r in conn.execute(
                "SELECT state, COUNT(*) AS c FROM prep_jobs WHERE ended_at >= ? AND state IN ('done', 'failed') "
                "GROUP BY state", (midnight,))}
            jobs = [self._job(r) for r in conn.execute(
                "SELECT j.*, p.title AS paper_title, q.label AS q_label FROM prep_jobs j "
                "LEFT JOIN questions q ON q.id = j.question_id LEFT JOIN papers p ON p.id = q.paper_id "
                "WHERE j.state IN ('running', 'queued') ORDER BY j.state = 'queued', "
                "CASE WHEN j.state = 'queued' THEN j.priority END, j.id LIMIT ?", (MAX_JOBS,))]
            batches = [self._batch(conn, r) for r in conn.execute(
                "SELECT b.* FROM prep_batches b WHERE EXISTS (SELECT 1 FROM prep_jobs j WHERE j.batch_id = b.id "
                "AND j.state IN ('queued', 'running')) ORDER BY b.created_at DESC, b.id DESC LIMIT ?",
                (MAX_BATCHES,))]
        return QueueState(paused=self.paused, pause_reason=self.pause_reason,  # type: ignore[arg-type]
                          resume_at=self.resume_at, concurrency=self.concurrency, running=n.get("running", 0),
                          queued=n.get("queued", 0), done_today=today.get("done", 0),
                          failed_today=today.get("failed", 0), today=self.spend.today(now),
                          daily_cap=self.spend.daily_cap(), priced=self.spend.priced, jobs=jobs, batches=batches)

    @staticmethod
    def _job(r: sqlite3.Row) -> QueueJob:
        label = None
        if r["q_label"] is not None:
            label = f"{r['paper_title'] or '未命名试卷'} · 第 {r['q_label']} 题"
        return QueueJob(id=r["id"], question_id=r["question_id"], lesson_id=r["lesson_id"], state=r["state"],
                        priority=r["priority"], batch_id=r["batch_id"], attempts=r["attempts"],
                        next_at=r["next_at"] if r["state"] == "queued" else None, reason=r["reason"], label=label)

    def _batch(self, conn: sqlite3.Connection, b: sqlite3.Row) -> QueueBatch:
        c = {r["state"]: r["c"] for r in conn.execute(
            "SELECT state, COUNT(*) AS c FROM prep_jobs WHERE batch_id = ? GROUP BY state", (b["id"],))}
        unit = b["cap_unit"] or self.spend.unit
        cap = Cost(amount=b["cap_amount"], unit=b["cap_unit"]) if b["cap_amount"] is not None else None  # type: ignore[arg-type]
        spent = Cost(amount=self.spend.batch_spent(b["id"], unit), unit=unit)  # type: ignore[arg-type]
        return QueueBatch(id=b["id"], total=b["total"], done=c.get("done", 0), failed=c.get("failed", 0),
                          cancelled=c.get("cancelled", 0), cap=cap, spent=spent, created_at=b["created_at"])

    def publish(self, force: bool = False) -> None:
        """The ``queue`` event, at most once a second (a trailing one is sent when changes came in between)."""
        if self._closed and not force:
            return
        now = time.monotonic()
        wait = self._last_pub + self.min_publish_interval - now
        if force or wait <= 0:
            self._flush()
        elif self._pub_timer is None:
            try:
                self._pub_timer = asyncio.get_running_loop().call_later(wait, self._flush)
            except RuntimeError:
                pass

    def _flush(self) -> None:
        self._pub_timer = None
        self._last_pub = time.monotonic()
        if self.events.subscribers:
            self.events.publish("queue", self.state())


__all__ = ["PrepQueue", "RETRY_DELAYS"]
