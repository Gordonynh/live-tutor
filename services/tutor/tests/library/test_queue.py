"""WP9-G: the batch prep queue (docs/V09-ARCH.md §6; acceptance 5 of §10.2) with a fake ``prepare`` (no model, no
network) and a fake clock: concurrency, priority, retry table, whole-queue pause, daily and batch caps, restart
(claim, never re-run done, queued keep their order), cancel (no resurrection) versus shutdown, one row per lesson; the
REST surface through the real app."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from contracts import Lesson, LessonState
from contracts.library import (Cost, PrepEstimate, PrepQueued, PrepRequest, QueueCancel, QueuePatch, QueueState,
                               QuestionState)
from contracts.settings import ModelPrice
from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.library.api import LibraryService
from tutor.library.imports import IngestClient
from tutor.library.queue import RETRY_DELAYS, PrepQueue
from tutor.library.spend import Spend
from tutor.prep.config import load_settings, repo_root
from tutor.prep.runner import CANCELLED, PrepRunner
from tutor.prep.store import JOB_FILE, LessonStore, lesson_id_for
from tutor.sessions.store import SessionStore

GOLDEN = repo_root() / "fixtures" / "golden" / "p01.lesson.json"
PRICE = ModelPrice(input=1, output=1)  # 1 yuan per million tokens
T0 = 1_765_700_000.0


def run(coro):
    return asyncio.run(coro)


class Clock:
    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakePrep:
    """``prepare`` stand-in. ``script[lesson id]``: outcomes in turn (``"ok"`` or a failure reason; default ok);
    ``hold``: lesson ids that wait on ``gate(id)``; ``cost``: yuan a good lesson costs (usage in its meta.json)."""

    def __init__(self, lessons_dir: Path, cost: float = 0.3) -> None:
        self.dir = Path(lessons_dir)
        self.cost = cost
        self.script: dict[str, list[str]] = {}
        self.hold: set[str] = set()
        self._gates: dict[str, asyncio.Event] = {}
        self.started: list[str] = []
        self.live: set[str] = set()
        self.peak = 0
        self.probe = lambda lid: None
        self.spins = 0
        self.card: dict | None = None  # written as card.json beside a good lesson

    def gate(self, lid: str) -> asyncio.Event:
        return self._gates.setdefault(lid, asyncio.Event())

    async def __call__(self, lesson_id, deps, *, text=None, material_id=None, on_state=lambda s: None, **kw):
        self.started.append(lesson_id)
        self.live.add(lesson_id)
        self.peak = max(self.peak, len(self.live))
        self.probe(lesson_id)
        try:
            on_state(LessonState(id=lesson_id, status="model"))
            for _ in range(self.spins):
                await asyncio.sleep(0)
            if lesson_id in self.hold:
                await self.gate(lesson_id).wait()
            outcomes = self.script.get(lesson_id) or ["ok"]
            outcome = outcomes.pop(0) if len(outcomes) > 1 or lesson_id not in self.script else outcomes[0]
            if lesson_id in self.script and self.script[lesson_id] and outcome != "ok":
                pass
            folder = self.dir / lesson_id
            folder.mkdir(parents=True, exist_ok=True)
            if outcome != "ok":
                state = LessonState(id=lesson_id, status="failed", reason=outcome)
                (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
                on_state(state)
                return state
            body = GOLDEN.read_text(encoding="utf-8")
            (folder / "lesson.json").write_text(body, encoding="utf-8")
            (folder / "meta.json").write_text(json.dumps({"model": "c1:m", "usage": {
                "input_tokens": int(self.cost * 1_000_000)}}), encoding="utf-8")
            if self.card is not None:
                (folder / "card.json").write_text(json.dumps(self.card), encoding="utf-8")
            (folder / "state.json").unlink(missing_ok=True)
            state = LessonState(id=lesson_id, status="ready", lesson=Lesson.model_validate_json(body))
            on_state(state)
            return state
        finally:
            self.live.discard(lesson_id)


class Materials:
    async def get(self, material_id):
        raise OSError("no ingest")


class Env:
    """One tutor process over a data directory; ``Env(data)`` again is the next process."""

    def __init__(self, data: Path, clock: Clock | None = None, cost: float = 0.3, price: ModelPrice | None = PRICE,
                 **qkw) -> None:
        qkw.setdefault("min_publish_interval", 0)
        self.data = data
        self.clock = clock or Clock()
        settings = load_settings(data_dir=data, tts="silent")
        self.lessons = LessonStore(settings.lessons_dir)
        self.lessons.dir.mkdir(parents=True, exist_ok=True)
        self.sessions = SessionStore(data / "sessions.db", settings.lessons_dir)
        self.sessions.open()
        ingest = IngestClient("http://ingest.test", client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(404))))
        self.lib = LibraryService(data, self.lessons, self.sessions, ingest)
        self.lib.db.ensure()
        self.fake = FakePrep(settings.lessons_dir, cost)
        deps = SimpleNamespace(materials=Materials(), model=None)
        self.runner = PrepRunner(self.lessons, lambda: deps, prepare_fn=self.fake)
        self.spend = Spend(self.lib.db, current_price=lambda: price, price_of=lambda label: price, clock=self.clock)
        self.queue = PrepQueue(self.lib, self.runner, self.spend, clock=self.clock, **qkw)
        self.queue.attach()
        self.lib.queue = self.queue
        self.fake.probe = self._probe
        self.batch_peak = 0
        self.events = None

    def _probe(self, lid):
        batch = sum(1 for x in self.fake.live if self.queue._live.get(x, ("", 0, False))[1] >= 2)
        self.batch_peak = max(self.batch_peak, batch)

    async def start(self, loop: bool = False) -> "Env":
        self.runner.resume_jobs()
        await self.queue.startup(run_loop=loop)
        self.events = self.lib.events.subscribe()
        return self

    async def stop(self) -> None:
        await self.queue.shutdown()
        await self.runner.shutdown()

    # -- data
    def paper(self, n: int, pid: str = "pp0000000000a1", shared_material: bool = False) -> list[int]:
        """A paper with ``n`` questions (material ``m<i>``, or all the same one)."""
        now = time.time()
        with self.lib.db.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO papers (id, title, source, status, created_at, updated_at)"
                         " VALUES (?, '2025 新课标Ⅰ卷', 'upload', 'ready', ?, ?)", (pid, now, now))
            base = conn.execute("SELECT COALESCE(MAX(ord), 0) AS m FROM questions WHERE paper_id = ?",
                                (pid,)).fetchone()["m"]
            ids = []
            for i in range(n):
                k = base + i + 1
                material = "mshared" if shared_material else f"m{pid[-2:]}{k}"
                cur = conn.execute("INSERT INTO questions (paper_id, ord, label, text, material_id, created_at,"
                                   " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                   (pid, k, str(k), f"题目文字{k}", material, now, now))
                ids.append(int(cur.lastrowid))
        return ids

    def lid(self, qid: int) -> str:
        q = self.lib.store.question_row(qid)
        return lesson_id_for(q["material_id"], None)

    def row(self, qid: int) -> dict:
        with self.lib.db.connect() as conn:
            r = conn.execute("SELECT * FROM prep_jobs WHERE lesson_id = ? ORDER BY id DESC", (self.lid(qid),)).fetchone()
        return dict(r) if r else {}

    def rows(self, state: str | None = None) -> list[dict]:
        with self.lib.db.connect() as conn:
            q = "SELECT * FROM prep_jobs" + (" WHERE state = ?" if state else "") + " ORDER BY id"
            return [dict(r) for r in conn.execute(q, (state,) if state else ())]

    def badge(self, qid: int) -> str:
        return self.lib.store.question_row(qid)["prep"]

    def drain_events(self) -> list[tuple[str, object]]:
        out = []
        while not self.events.empty():
            out.append(self.events.get_nowait())
        return out

    # -- driving
    async def settle(self) -> None:
        """Run every job that is running to its end, then one pass of the scheduler."""
        while self.runner.jobs:
            await asyncio.gather(*self.runner.jobs.values(), return_exceptions=True)
        await asyncio.sleep(0)

    async def sched(self) -> None:
        """One scheduler pass, then let the jobs it started begin."""
        await self.queue.schedule()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    async def pump(self, limit: int = 500) -> None:
        """Pass, finish what started, pass … until two passes in a row start nothing (manual mode: no loop task)."""
        idle = 0
        for _ in range(limit):
            before = len(self.fake.started)
            await self.sched()
            if len(self.fake.started) == before and not self.runner.jobs:
                idle += 1
                if idle >= 2:
                    return
            else:
                idle = 0
            await self.settle()


@pytest.fixture
def data(tmp_path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


def prep(*ids: int, **kw) -> PrepRequest:
    return PrepRequest(question_ids=list(ids), **kw)


# ============================================================== concurrency


def test_sixty_batch_jobs_never_run_more_than_concurrency_and_chat_starts_at_once(data):
    async def go():
        env = Env(data)
        env.fake.spins = 3
        await env.start(loop=True)
        ids = env.paper(60)
        out = env.queue.enqueue(prep(*ids))
        assert out.queued == 60 and out.batch_id.startswith("pb") and len(out.batch_id) == 14
        # while the batch runs, a chat problem starts at once and is booked as a priority 0 row
        for _ in range(3):
            await asyncio.sleep(0)
        await env.runner.request("lchat000001", None, "聊天发来的题")
        await asyncio.sleep(0)
        assert "lchat000001" in env.fake.started
        chat = env.queue._live.get("lchat000001")
        assert chat is not None and chat[1] == 0
        for _ in range(500_000):  # loop turns, not seconds: the fake prepare only yields, so this does not depend on the machine
            if env.queue.state().queued == 0 and not env.runner.jobs:
                break
            await asyncio.sleep(0)
        else:
            raise AssertionError("the queue did not drain")
        state = env.queue.state()
        assert state.queued == 0 and state.running == 0
        assert env.batch_peak == 2  # at no time more than concurrency (2) batch jobs; it did reach 2
        assert len([r for r in env.rows("done")]) == 61
        assert all(env.badge(q) == "ready" for q in ids)
        await env.stop()

    run(go())


def test_concurrency_is_a_setting_one_to_four_and_patch_applies_it(data):
    async def go():
        env = Env(data)
        env.fake.spins = 2
        await env.start()
        ids = env.paper(8)
        for gate_id in (env.lid(q) for q in ids):
            env.fake.hold.add(gate_id)
        env.queue.enqueue(prep(*ids))
        await env.sched()
        assert len(env.runner.jobs) == 2
        assert env.queue.patch(QueuePatch(concurrency=4)).concurrency == 4
        await env.sched()
        assert len(env.runner.jobs) == 4  # no more than concurrency + 2 either way
        env.queue.patch(QueuePatch(concurrency=1))
        for q in ids:
            env.fake.gate(env.lid(q)).set()
        await env.pump()
        assert env.queue.state().queued == 0
        await env.stop()

    run(go())


# ============================================================== priority


def test_opening_an_unprepared_question_starts_it_next_even_with_the_batch_full(data):
    async def go():
        env = Env(data)
        await env.start()
        ids = env.paper(6)
        env.fake.hold.update(env.lid(q) for q in ids[:2])
        env.queue.enqueue(prep(*ids[:5]))  # five batch rows, concurrency 2
        await env.sched()
        assert env.fake.started == [env.lid(ids[0]), env.lid(ids[1])]
        # a question that is in the queue jumps the line
        lid = await env.queue.open_question(ids[4])
        await asyncio.sleep(0)
        assert lid == env.lid(ids[4]) and env.fake.started[-1] == lid and env.row(ids[4])["priority"] == 0
        # a question that is not in the queue at all is queued first and started
        lid6 = await env.queue.open_question(ids[5])
        await asyncio.sleep(0)
        assert env.fake.started[-1] == lid6 and env.row(ids[5])["priority"] == 0
        assert env.row(ids[5])["state"] in ("running", "done")
        for q in ids:
            env.fake.gate(env.lid(q)).set()
        await env.pump()
        assert [r["state"] for r in env.rows()] == ["done"] * 6
        # the batch ones kept their order
        order = [l for l in env.fake.started if l not in (lid, lid6)]
        assert order == [env.lid(q) for q in ids[:4]]
        await env.stop()

    run(go())


def test_same_priority_is_first_in_first_out(data):
    async def go():
        env = Env(data)
        await env.start()
        a, b = env.paper(3), env.paper(3, pid="pp0000000000b2")
        env.queue.enqueue(prep(*a))
        env.queue.enqueue(prep(*b))
        await env.pump()
        assert env.fake.started == [env.lid(q) for q in a + b]
        await env.stop()

    run(go())


def test_open_starts_the_lesson_although_the_batch_is_paused_but_not_a_failed_retry(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.queue.patch(QueuePatch(paused=True))
        assert await env.queue.open_question(q) == env.lid(q)  # a gesture of the user's: the pause holds the batch
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert env.fake.started == [env.lid(q)]
        await env.settle()
        assert env.badge(q) == "ready"
        await env.stop()

    run(go())


# ============================================================== retry


def test_rate_limit_retries_after_1_5_30_minutes_and_the_fourth_failure_is_final(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        lid = env.lid(q)
        env.fake.script[lid] = ["model_rate_limited"] * 4 + ["ok"]
        env.queue.enqueue(prep(q))
        t = T0
        await env.sched()
        await env.settle()
        r = env.row(q)
        assert (r["state"], r["attempts"], r["next_at"], r["reason"]) == ("queued", 1, t + 60, "model_rate_limited")
        assert env.badge(q) == "queued" and len(env.fake.started) == 1
        for delay, attempts in zip(RETRY_DELAYS[1:], (2, 3)):
            env.clock.t = r["next_at"] - 1  # one second early: not yet
            await env.sched()
            assert len(env.fake.started) == attempts - 1
            env.clock.t = r["next_at"]
            await env.sched()
            await env.settle()
            r = env.row(q)
            assert (r["state"], r["attempts"], r["next_at"]) == ("queued", attempts, env.clock.t + delay)
        assert RETRY_DELAYS == (60, 300, 1800)
        env.clock.t = r["next_at"]
        await env.sched()
        await env.settle()
        r = env.row(q)
        assert r["state"] == "failed" and r["reason"] == "model_rate_limited" and r["attempts"] == 3
        assert len(env.fake.started) == 4 and env.badge(q) == "failed"
        env.clock.t += 10_000
        await env.sched()
        assert len(env.fake.started) == 4  # failed for good
        await env.stop()

    run(go())


def test_a_retry_can_succeed(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.fake.script[env.lid(q)] = ["model_timeout", "ok"]
        env.queue.enqueue(prep(q))
        await env.sched()
        await env.settle()
        assert env.row(q)["state"] == "queued"
        env.clock.t += 60
        await env.sched()
        await env.settle()
        assert env.row(q)["state"] == "done" and env.badge(q) == "ready"
        await env.stop()

    run(go())


@pytest.mark.parametrize("reason", ["model_unreachable", "ingest_unavailable", "model_timeout"])
def test_other_transient_reasons_retry_too(data, reason):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.fake.script[env.lid(q)] = [reason, "ok"]
        env.queue.enqueue(prep(q))
        await env.sched()
        await env.settle()
        assert (env.row(q)["state"], env.row(q)["attempts"]) == ("queued", 1)
        await env.stop()

    run(go())


@pytest.mark.parametrize("reason", ["script_error", "model_error", "model_truncated", "internal_error",
                                    "material_not_found"])
def test_the_other_failures_are_not_retried(data, reason):
    async def go():
        env = Env(data)
        await env.start()
        a, b = env.paper(2)
        env.fake.script[env.lid(a)] = [reason]
        env.queue.enqueue(prep(a, b))
        await env.pump()
        r = env.row(a)
        assert (r["state"], r["reason"], r["attempts"]) == ("failed", reason, 0) and env.badge(a) == "failed"
        assert env.row(b)["state"] == "done"  # the queue carries on
        # the user can redo it with force
        env.fake.script[env.lid(a)] = ["ok"]
        assert env.queue.enqueue(prep(a, force=True)).queued == 1
        await env.pump()
        assert env.row(a)["state"] == "done"
        await env.stop()

    run(go())


def test_three_rate_limits_within_a_minute_pause_the_queue_for_ten_minutes(data):
    async def go():
        env = Env(data, cost=0.01)
        await env.start()
        ids = env.paper(5)
        for q in ids[:3]:
            env.fake.script[env.lid(q)] = ["model_rate_limited", "ok"]
        env.queue.enqueue(prep(*ids))
        env.queue.patch(QueuePatch(concurrency=3))
        await env.sched()
        await env.settle()
        s = env.queue.state()
        assert s.paused and s.pause_reason == "rate_limited" and s.resume_at == T0 + 600
        started = len(env.fake.started)
        env.clock.t += 120  # the 1 minute back-offs are over, the pause is not
        await env.sched()
        assert len(env.fake.started) == started
        env.clock.t = T0 + 600
        await env.pump()
        s = env.queue.state()
        assert not s.paused and s.resume_at is None and s.queued == 0
        assert [r["state"] for r in env.rows()] == ["done"] * 5
        await env.stop()

    run(go())


def test_model_auth_pauses_the_whole_queue_and_nothing_else_starts(data):
    async def go():
        env = Env(data)
        await env.start()
        ids = env.paper(4)
        env.fake.script[env.lid(ids[0])] = ["model_auth", "ok"]
        env.queue.enqueue(prep(*ids))
        env.queue.patch(QueuePatch(concurrency=1))
        events = env.drain_events()
        await env.sched()
        await env.settle()
        s = env.queue.state()
        assert s.paused and s.pause_reason == "model_auth"
        assert env.fake.started == [env.lid(ids[0])]
        await env.sched()
        env.clock.t += 100_000
        await env.sched()
        assert env.fake.started == [env.lid(ids[0])]  # nothing else started, not even a day later
        assert env.row(ids[0])["state"] == "queued" and env.row(ids[0])["reason"] == "model_auth"
        assert env.badge(ids[1]) == "paused"
        queue_events = [d for k, d in events + env.drain_events() if k == "queue"]
        assert queue_events and queue_events[-1].pause_reason == "model_auth" and queue_events[-1].paused
        # the user fixes the connection and resumes
        s = env.queue.patch(QueuePatch(paused=False))
        assert not s.paused
        await env.pump()
        assert [r["state"] for r in env.rows()] == ["done"] * 4
        await env.stop()

    run(go())


def test_model_not_configured_pauses_too(data):
    async def go():
        env = Env(data)
        await env.start()
        a, b = env.paper(2)
        env.fake.script[env.lid(a)] = ["model_not_configured"]
        env.queue.enqueue(prep(a, b))
        env.queue.patch(QueuePatch(concurrency=1))
        await env.pump()
        s = env.queue.state()
        assert s.paused and s.pause_reason == "model_not_configured" and len(env.fake.started) == 1
        await env.stop()

    run(go())


# ============================================================== caps


def test_the_daily_cap_pauses_before_the_job_that_would_pass_it(data):
    async def go():
        env = Env(data, cost=0.3)  # a lesson costs 0.3 yuan, which is also the estimate
        await env.start()
        ids = env.paper(6)
        env.queue.patch(QueuePatch(daily_cap=0.6, concurrency=1))  # two lessons a day
        events_before = env.drain_events()
        env.queue.enqueue(prep(*ids))
        await env.pump()
        s = env.queue.state()
        assert len(env.fake.started) == 2  # the third was not started
        assert s.paused and s.pause_reason == "budget" and s.queued == 4 and s.running == 0
        assert s.today.amount == pytest.approx(0.6) and s.daily_cap == Cost(amount=0.6, unit="cny")
        queue_events = [d for k, d in env.drain_events() if k == "queue"]
        assert any(e.paused and e.pause_reason == "budget" for e in queue_events)
        assert env.badge(ids[2]) == "paused"
        # a higher cap lets it go on
        env.queue.patch(QueuePatch(daily_cap=100))
        await env.pump()
        assert [r["state"] for r in env.rows()] == ["done"] * 6
        await env.stop()
        del events_before

    run(go())


def test_the_daily_cap_counts_what_the_running_jobs_will_cost_and_a_new_day_lifts_the_pause(data):
    async def go():
        env = Env(data, cost=0.3)
        await env.start()
        ids = env.paper(4)
        env.fake.hold.update(env.lid(q) for q in ids)
        env.queue.patch(QueuePatch(daily_cap=0.6, concurrency=2))
        env.queue.enqueue(prep(*ids))
        await env.sched()
        assert len(env.runner.jobs) == 2  # 0.3 + 0.3 fits; a third would not
        job = env.runner.jobs[env.lid(ids[0])]
        env.fake.gate(env.lid(ids[0])).set()
        await asyncio.gather(job, return_exceptions=True)  # that job's end, not a guess of how long it takes
        await asyncio.sleep(0)  # its end callback
        await env.sched()
        assert len(env.fake.started) == 2 and env.queue.paused  # 0.3 spent + 0.3 running + 0.3 > 0.6
        env.fake.gate(env.lid(ids[1])).set()
        await env.settle()
        env.clock.t += 86400 * 1.2  # a new day: the cap starts from zero again
        for q in ids:
            env.fake.gate(env.lid(q)).set()
        await env.pump()
        assert not env.queue.paused and all(r["state"] == "done" for r in env.rows())
        await env.stop()

    run(go())


def test_the_batch_cap_drops_the_rest_of_its_batch_only(data):
    async def go():
        env = Env(data, cost=0.3)
        await env.start()
        a, b = env.paper(5), env.paper(2, pid="pp0000000000b2")
        env.queue.patch(QueuePatch(concurrency=1))
        out = env.queue.enqueue(PrepRequest(question_ids=a, cap=Cost(amount=0.6, unit="cny")))  # two lessons
        assert out.cap == Cost(amount=0.6, unit="cny")
        other = env.queue.enqueue(prep(*b))
        await env.pump()
        rows = {r["lesson_id"]: r for r in env.rows()}
        states = [rows[env.lid(q)]["state"] for q in a]
        assert states == ["done", "done", "cancelled", "cancelled", "cancelled"]
        assert all(rows[env.lid(q)]["reason"] == "budget" for q in a[2:])
        assert [rows[env.lid(q)]["state"] for q in b] == ["done", "done"]  # another batch is not touched
        assert not env.queue.paused
        assert env.badge(a[2]) == "none" and env.badge(a[0]) == "ready"
        with env.lib.db.connect() as conn:
            batches = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM prep_batches")}
        assert batches[out.batch_id]["cap_amount"] == 0.6 and other.batch_id in batches
        await env.stop()

    run(go())


def test_without_a_cap_in_the_request_the_batch_cap_is_one_and_a_half_times_the_estimate(data):
    async def go():
        env = Env(data, cost=0.3)
        await env.start()
        ids = env.paper(4)
        est = env.queue.estimate(prep(*ids))
        out = env.queue.enqueue(prep(*ids))
        assert out.cap.amount == pytest.approx(1.5 * est.total.amount) == pytest.approx(1.8)
        await env.stop()

    run(go())


def test_the_estimate_is_the_median_of_finished_jobs_and_counts_reuse_and_skips(data):
    async def go():
        env = Env(data, cost=0.4)
        await env.start()
        ids = env.paper(3)
        same = env.paper(1, shared_material=True)[0]
        same2 = env.paper(1, pid="pp0000000000c3", shared_material=True)[0]
        est = env.queue.estimate(prep(*ids, same, same2))
        assert (est.selected, est.skipped, est.reused, est.to_prep) == (5, 0, 1, 4)  # same, same2 share a lesson
        assert est.per_lesson == Cost(amount=0.3, unit="cny") and est.history == 0
        assert est.total.amount == pytest.approx(1.2) and est.cap.amount == pytest.approx(1.8)
        assert est.priced and not est.over_daily and est.daily_cap.amount == 30
        env.queue.enqueue(prep(ids[0]))
        await env.pump()
        est = env.queue.estimate(prep(*ids))
        assert (est.skipped, est.to_prep, est.history) == (1, 2, 1) and est.per_lesson.amount == pytest.approx(0.4)
        env.queue.patch(QueuePatch(daily_cap=0.5))
        assert env.queue.estimate(prep(*ids)).over_daily
        assert env.queue.estimate(PrepRequest(paper_id="ppnonexistent")) is None
        await env.stop()

    run(go())


def test_without_a_price_everything_is_weighted_tokens(data):
    async def go():
        env = Env(data, price=None, cost=0.3)
        await env.start()
        (q,) = env.paper(1)
        est = env.queue.estimate(prep(q))
        assert not est.priced and est.per_lesson.unit == "wtok" and est.per_lesson.amount == 100_000
        assert est.daily_cap == Cost(amount=5_000_000, unit="wtok")
        env.queue.enqueue(prep(q))
        await env.pump()
        assert env.rows()[0]["cost_json"] and json.loads(env.rows()[0]["cost_json"])["unit"] == "wtok"
        s = env.queue.state()
        assert not s.priced and s.today == Cost(amount=300_000, unit="wtok")
        await env.stop()

    run(go())


# ============================================================== restart


def test_restart_claims_the_running_job_never_reruns_done_and_keeps_the_order(data):
    async def go():
        env = Env(data)
        await env.start()
        ids = env.paper(5)
        env.fake.hold.update(env.lid(q) for q in ids[1:])
        env.queue.patch(QueuePatch(concurrency=1))
        env.queue.enqueue(prep(*ids))
        await env.sched()
        await env.settle()  # the first runs to the end
        await env.sched()  # the second starts and waits
        assert env.row(ids[0])["state"] == "done" and env.row(ids[1])["state"] == "running"
        done_cost = env.row(ids[0])["cost_json"]
        await env.stop()  # the process closes (lifespan end): not a cancel
        assert (env.lessons.dir / env.lid(ids[1]) / JOB_FILE).is_file()
        assert env.row(ids[1])["state"] == "running"

        env2 = Env(data, clock=env.clock)  # the next process, same data directory
        env2.fake.hold.add(env.lid(ids[1]))
        await env2.start()
        assert list(env2.runner.jobs) == [env.lid(ids[1])]  # resumed from job.json
        assert env2.row(ids[1])["state"] == "running" and env2.queue.state().running == 1
        for q in ids:
            env2.fake.gate(env2.lid(q)).set()
        await env2.pump()
        assert [r["state"] for r in env2.rows()] == ["done"] * 5
        assert env2.fake.started == [env.lid(q) for q in ids[1:]]  # the first never ran again; the rest in order
        assert env2.row(ids[0])["cost_json"] == done_cost
        await env2.stop()

    run(go())


def test_restart_requeues_a_running_row_whose_job_is_gone_and_settles_finished_ones(data):
    async def go():
        env = Env(data)
        await env.start()
        a, b, c, d = env.paper(4)
        env.queue.enqueue(prep(a, b, c, d))
        with env.lib.db.connect() as conn:
            conn.execute("UPDATE prep_jobs SET state = 'running'")
        await env.stop()
        lessons = env.lessons.dir
        # a: finished while the process was dying; b: given up by the runner; c: nothing left; d: cancelled
        (lessons / env.lid(a)).mkdir()
        (lessons / env.lid(a) / "lesson.json").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
        (lessons / env.lid(b)).mkdir()
        (lessons / env.lid(b) / "state.json").write_text(LessonState(
            id="x", status="failed", reason="internal_error").model_dump_json(), encoding="utf-8")
        (lessons / env.lid(d)).mkdir()
        (lessons / env.lid(d) / "state.json").write_text(LessonState(
            id="x", status="failed", reason=CANCELLED).model_dump_json(), encoding="utf-8")
        env2 = Env(data)
        env2.fake.hold.update(env2.lid(q) for q in (a, b, c, d))
        await env2.start()
        assert [env2.row(q)["state"] for q in (a, b, c, d)] == ["done", "failed", "queued", "cancelled"]
        assert env2.row(d)["reason"] == "user" and env2.row(b)["reason"] == "internal_error"
        await env2.sched()
        assert env2.fake.started == [env2.lid(c)]
        env2.fake.gate(env2.lid(c)).set()
        await env2.stop()

    run(go())


def test_a_resumed_chat_job_gets_a_row(data):
    async def go():
        env = Env(data)
        await env.start()
        env.fake.hold.add("lchat000002")
        await env.runner.request("lchat000002", None, "x")
        await env.stop()
        env2 = Env(data)
        env2.fake.hold.add("lchat000002")
        await env2.start()
        row = env2.rows("running")
        assert [r["lesson_id"] for r in row] == ["lchat000002"] and row[0]["priority"] == 0
        env2.fake.gate("lchat000002").set()
        await env2.settle()
        assert env2.rows("done")[0]["lesson_id"] == "lchat000002"
        await env2.stop()

    run(go())


def test_pause_and_settings_survive_a_restart(data):
    async def go():
        env = Env(data)
        await env.start()
        env.queue.patch(QueuePatch(paused=True, concurrency=3, daily_cap=12))
        await env.stop()
        env2 = Env(data)
        await env2.start()
        s = env2.queue.state()
        assert s.paused and s.pause_reason == "user" and s.concurrency == 3 and s.daily_cap.amount == 12
        await env2.stop()

    run(go())


# ============================================================== cancel


def test_cancelling_a_running_job_deletes_job_json_marks_it_cancelled_and_it_stays_dead(data):
    async def go():
        env = Env(data)
        await env.start()
        a, b = env.paper(2)
        env.fake.hold.update([env.lid(a), env.lid(b)])
        env.queue.patch(QueuePatch(concurrency=1))
        env.queue.enqueue(prep(a, b))
        await env.sched()
        lid = env.lid(a)
        marker = env.lessons.dir / lid / JOB_FILE
        assert marker.is_file() and env.badge(a) == "running"
        s = env.queue.cancel(QueueCancel(question_ids=[a]))
        assert not marker.exists()
        r = env.row(a)
        assert (r["state"], r["reason"]) == ("cancelled", "user") and env.badge(a) == "none"
        await env.settle()
        assert env.badge(a) == "none"
        state = env.lessons.get(lid)
        assert (state.status, state.reason) == ("failed", CANCELLED)
        assert s.running <= 1
        # the next job went on; and after a restart nothing of a comes back
        await env.sched()
        assert env.fake.started[-1] == env.lid(b)
        env.fake.gate(env.lid(b)).set()
        await env.settle()
        env2 = Env(data)
        await env2.start()
        assert env2.runner.jobs == {} and env2.row(a)["state"] == "cancelled"
        await env2.sched()
        assert env2.fake.started == []
        await env2.stop()

    run(go())


def test_cancelling_queued_rows_by_question_paper_and_batch(data):
    async def go():
        env = Env(data)
        await env.start()
        ids = env.paper(6)
        other = env.paper(2, pid="pp0000000000b2")
        env.queue.patch(QueuePatch(paused=True))
        first = env.queue.enqueue(prep(*ids[:3]))
        env.queue.enqueue(prep(*ids[3:]))
        env.queue.enqueue(prep(*other))
        env.queue.cancel(QueueCancel(question_ids=[ids[0]]))
        assert env.row(ids[0])["state"] == "cancelled" and env.badge(ids[0]) == "none"
        env.queue.cancel(QueueCancel(batch_id=first.batch_id))
        assert [env.row(q)["state"] for q in ids[:3]] == ["cancelled"] * 3
        env.queue.cancel(QueueCancel(paper_id="pp0000000000b2"))
        assert [env.row(q)["state"] for q in other] == ["cancelled"] * 2
        assert [env.row(q)["state"] for q in ids[3:]] == ["queued"] * 3 and env.badge(ids[3]) == "paused"
        s = env.queue.state()
        assert s.queued == 3
        env.queue.patch(QueuePatch(paused=False))
        await env.pump()
        assert [env.row(q)["state"] for q in ids[3:]] == ["done"] * 3 and len(env.fake.started) == 3
        await env.stop()

    run(go())


def test_closing_the_process_is_not_a_cancel(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.fake.hold.add(env.lid(q))
        env.queue.enqueue(prep(q))
        await env.sched()
        await env.stop()
        assert (env.lessons.dir / env.lid(q) / JOB_FILE).is_file()
        assert env.row(q)["state"] == "running" and env.badge(q) == "running"
        env2 = Env(data)
        await env2.start()
        await env2.pump()
        assert env2.row(q)["state"] == "done"
        await env2.stop()

    run(go())


# ============================================================== one row per lesson


def test_one_material_for_two_questions_and_a_double_click_is_one_row(data):
    async def go():
        env = Env(data)
        await env.start()
        q1, q2 = env.paper(1, shared_material=True)[0], env.paper(1, pid="pp0000000000c3", shared_material=True)[0]
        env.queue.patch(QueuePatch(paused=True))
        first = env.queue.enqueue(prep(q1, q2))
        assert (first.queued, first.reused, first.skipped) == (1, 1, 0)
        again = env.queue.enqueue(prep(q1, q2))  # the double click
        assert (again.queued, again.reused, again.skipped, again.batch_id) == (0, 0, 2, None)
        assert env.queue.enqueue(prep(q2)).queued == 0
        assert len(env.rows()) == 1
        assert env.badge(q1) == env.badge(q2) == "paused"
        # both questions point at the one lesson, and it is prepared once
        assert env.lib.store.question_row(q1)["lesson_id"] == env.lib.store.question_row(q2)["lesson_id"]
        env.queue.patch(QueuePatch(paused=False))
        await env.pump()
        assert len(env.fake.started) == 1 and env.badge(q1) == env.badge(q2) == "ready"
        # a new request for lessons that are ready: skipped; opening one is not a new prep
        assert env.queue.enqueue(prep(q1, q2)).skipped == 2
        assert await env.queue.open_question(q2) == env.lid(q1) and len(env.fake.started) == 1
        await env.stop()

    run(go())


def test_the_unique_row_also_holds_for_a_chat_job_of_a_queued_lesson(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.queue.patch(QueuePatch(paused=True))
        env.queue.enqueue(prep(q))
        env.fake.hold.add(env.lid(q))
        await env.runner.request(env.lid(q), env.lib.store.question_row(q)["material_id"], None)
        await asyncio.sleep(0)
        rows = env.rows()
        assert len(rows) == 1 and rows[0]["state"] == "running" and rows[0]["priority"] == 0
        env.fake.gate(env.lid(q)).set()
        await env.settle()
        assert env.rows()[0]["state"] == "done" and env.badge(q) == "ready"
        await env.stop()

    run(go())


def test_the_same_question_in_another_paper_reuses_the_lesson(data):
    async def go():
        env = Env(data)
        await env.start()
        (a,) = env.paper(1)
        (b,) = env.paper(1, pid="pp0000000000c3")  # a different material: not the same lesson ...
        with env.lib.db.connect() as conn:  # ... but WP9-F says they are the same question
            conn.execute("INSERT INTO similar (question_id, other_id, kind, score, diff) VALUES (?, ?, 'same', 1, '[]'),"
                         " (?, ?, 'same', 1, '[]')", (a, b, b, a))
        env.queue.enqueue(prep(a))
        await env.pump()
        est = env.queue.estimate(prep(b))
        assert (est.reused, est.to_prep) == (1, 0)
        out = env.queue.enqueue(prep(b))
        assert (out.queued, out.reused, out.batch_id) == (0, 1, None)
        assert env.lib.store.question_row(b)["lesson_id"] == env.lib.store.question_row(a)["lesson_id"]
        assert env.badge(b) == "ready" and len(env.fake.started) == 1
        await env.stop()

    run(go())


def test_a_ready_lesson_hands_its_card_methods_to_tags_and_the_index(data):
    async def go():
        env = Env(data)
        env.fake.card = {"parts": [{"methods": ["构造辅助函数"]}]}
        await env.start()
        (q,) = env.paper(1)
        env.queue.enqueue(prep(q))
        await env.pump()
        assert env.badge(q) == "ready"
        with env.lib.db.connect() as conn:
            got = [r["topic_id"] for r in conn.execute("SELECT topic_id FROM tags WHERE question_id = ? AND source = 'card'", (q,))]
            indexed = conn.execute("SELECT 1 FROM qfts WHERE rowid = ? AND tags MATCH ?", (q, "构造 造辅 辅助 助函 函数")).fetchone()
        assert got and indexed is not None
        await env.stop()

    run(go())


def test_a_twin_whose_lesson_is_queued_or_ready_by_the_badge_is_reused(data):
    async def go():
        env = Env(data)
        await env.start()
        (a,) = env.paper(1)
        (b,) = env.paper(1, pid="pp0000000000c3")
        twin = lesson_id_for("elsewhere", None)  # a lesson of the twin that this process's store does not know
        with env.lib.db.connect() as conn:
            conn.execute("INSERT INTO similar (question_id, other_id, kind, score, diff) VALUES (?, ?, 'same', 1, '[]'),"
                         " (?, ?, 'same', 1, '[]')", (a, b, b, a))
            conn.execute("UPDATE questions SET lesson_id = ?, prep = 'queued' WHERE id = ?", (twin, a))
        est = env.queue.estimate(prep(b))
        assert (est.selected, est.reused, est.to_prep) == (1, 1, 0)
        out = env.queue.enqueue(prep(b))
        assert (out.queued, out.reused) == (0, 1)
        assert env.lib.store.question_row(b)["lesson_id"] == twin and not env.fake.started
        await env.stop()

    run(go())


def test_a_lesson_from_the_cache_is_done_without_running(data):
    async def go():
        env = Env(data)

        class Sha:
            async def get(self, material_id):
                return SimpleNamespace(index=SimpleNamespace(sha256="a" * 64))

        env.runner.get_deps = lambda: SimpleNamespace(materials=Sha(), model=None)
        await env.start()
        (q,) = env.paper(1)
        env.queue.enqueue(prep(q))
        await env.pump()
        assert len(env.fake.started) == 1 and json.loads(env.row(q)["cost_json"])["amount"] > 0
        out = env.queue.enqueue(prep(q, only_missing=False))  # asked again although it is ready
        assert out.queued == 1
        await env.pump()
        assert len(env.fake.started) == 1  # answered by the lesson cache
        r = env.row(q)
        assert r["state"] == "done" and json.loads(r["cost_json"])["amount"] == 0
        await env.stop()

    run(go())


# ============================================================== state and events


def test_queue_state_shape_labels_batches_and_counts(data):
    async def go():
        env = Env(data)
        await env.start()
        ids = env.paper(4)
        env.fake.hold.add(env.lid(ids[0]))
        env.queue.patch(QueuePatch(concurrency=1))
        out = env.queue.enqueue(prep(*ids))
        await env.sched()
        s = env.queue.state()
        assert (s.running, s.queued, s.done_today, s.failed_today, s.priced) == (1, 3, 0, 0, True)
        assert [j.state for j in s.jobs] == ["running", "queued", "queued", "queued"]
        assert s.jobs[0].label == "2025 新课标Ⅰ卷 · 第 1 题" and s.jobs[0].batch_id == out.batch_id
        (b,) = s.batches
        assert (b.id, b.total, b.done, b.failed, b.cancelled) == (out.batch_id, 4, 0, 0, 0)
        assert b.cap.amount == pytest.approx(1.8) and b.spent.amount == 0
        env.fake.gate(env.lid(ids[0])).set()
        await env.pump()
        s = env.queue.state()
        assert (s.running, s.queued, s.done_today) == (0, 0, 4) and s.batches == []
        assert s.today.amount == pytest.approx(1.2) and s.jobs == []
        await env.stop()

    run(go())


def test_the_job_list_is_capped_at_thirty_and_the_batch_list_at_ten(data):
    async def go():
        env = Env(data)
        await env.start()
        env.queue.patch(QueuePatch(paused=True))
        ids = env.paper(40)
        for q in ids[:12]:
            env.queue.enqueue(prep(q))
        env.queue.enqueue(prep(*ids[12:]))
        s = env.queue.state()
        assert len(s.jobs) == 30 and len(s.batches) == 10 and s.queued == 40
        await env.stop()

    run(go())


def test_question_and_queue_events_reach_the_library_stream(data):
    async def go():
        env = Env(data)
        await env.start()
        (q,) = env.paper(1)
        env.drain_events()
        env.queue.enqueue(prep(q))
        await env.pump()
        events = env.drain_events()
        preps = [d.prep for k, d in events if k == "question" and d.id == q]
        assert preps[0] == "queued" and preps[-1] == "ready" and "running" in preps
        assert all(isinstance(d, QuestionState) for k, d in events if k == "question")
        queues = [d for k, d in events if k == "queue"]
        assert queues and isinstance(queues[-1], QueueState) and queues[-1].done_today == 1
        # a late subscriber starts with the current queue
        late = env.lib.events.subscribe()
        kind, data_ = late.get_nowait()
        assert kind == "queue" and data_.done_today == 1
        await env.stop()

    run(go())


def test_queue_events_are_throttled_to_one_a_second(data):
    async def go():
        env = Env(data, min_publish_interval=60.0)
        await env.start()  # the first one goes out
        env.drain_events()
        for _ in range(5):
            env.queue.patch(QueuePatch(concurrency=3))
        assert [k for k, _ in env.drain_events()].count("queue") <= 1  # the rest wait for the timer
        await env.stop()

    run(go())


def test_logs_carry_no_question_text(data, caplog):
    async def go():
        caplog.set_level("DEBUG")
        env = Env(data)
        await env.start()
        ids = env.paper(2)
        env.fake.script[env.lid(ids[0])] = ["model_auth"]
        env.queue.enqueue(prep(*ids))
        await env.pump()
        env.queue.patch(QueuePatch(paused=False))
        await env.pump()
        await env.stop()

    run(go())
    assert "题目文字" not in caplog.text and "2025" not in caplog.text


# ============================================================== REST through the app


@pytest.fixture
def client(tmp_path):
    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    deps = SimpleNamespace(materials=Materials(), model=None)
    app = create_app(settings, lambda: deps)  # type: ignore[arg-type,return-value]
    app.state.runner.prepare_fn = FakePrep(settings.lessons_dir, 0.1)  # 100000 wtok: what the estimate says
    with TestClient(app) as c:
        yield c


def seed_paper(client, n: int) -> tuple[str, list[int]]:
    lib = client.app.state.library
    now = time.time()
    with lib.db.connect() as conn:
        conn.execute("INSERT INTO papers (id, title, source, status, created_at, updated_at)"
                     " VALUES ('pp0000000000a1', '期中卷', 'upload', 'ready', ?, ?)", (now, now))
        ids = [int(conn.execute("INSERT INTO questions (paper_id, ord, label, text, material_id, created_at, updated_at)"
                                " VALUES ('pp0000000000a1', ?, ?, ?, ?, ?, ?)",
                                (k, str(k), f"题{k}", f"mat{k}", now, now)).lastrowid) for k in range(1, n + 1)]
    return "pp0000000000a1", ids


def wait_idle(client, stall: float = 30.0) -> QueueState:
    """The queue's state once nothing is queued or running. The app runs on another thread, so this does poll real
    time; but it gives up only when the queue has made no progress at all for ``stall`` seconds, not after a fixed
    total (a loaded machine is slow, a stuck queue is not)."""
    last, since = None, time.monotonic()
    while True:
        s = QueueState.model_validate(client.get("/api/library/queue").json())
        if s.queued == 0 and s.running == 0:
            return s
        progress = (s.queued, s.running, s.done_today)
        if progress != last:
            last, since = progress, time.monotonic()
        elif time.monotonic() - since > stall:
            raise AssertionError("the queue did not drain")
        time.sleep(0.02)


def test_rest_estimate_enqueue_state_patch_cancel(client):
    pid, ids = seed_paper(client, 5)
    est = PrepEstimate.model_validate(client.post("/api/library/prep/estimate", json={"paper_id": pid}).json())
    assert (est.selected, est.to_prep, est.priced) == (5, 5, False)  # no price entered: weighted tokens
    assert est.per_lesson.unit == "wtok" and est.cap.amount == pytest.approx(1.5 * est.total.amount)
    assert client.post("/api/library/prep/estimate", json={"paper_id": "ppnope"}).status_code == 404
    assert client.post("/api/library/prep/estimate", json={}).status_code == 422
    assert client.post("/api/library/prep/estimate", json={"paper_id": pid, "question_ids": [1]}).status_code == 422

    assert client.patch("/api/library/queue", json={"paused": True}).json()["pause_reason"] == "user"
    out = PrepQueued.model_validate(client.post("/api/library/prep", json={"question_ids": ids, "cap": est.cap.model_dump()}).json())
    assert (out.queued, out.reused, out.skipped) == (5, 0, 0) and out.cap == est.cap
    s = QueueState.model_validate(client.get("/api/library/queue").json())
    assert s.paused and s.queued == 5 and s.batches[0].id == out.batch_id and s.concurrency == 2
    q = client.get(f"/api/library/questions/{ids[0]}").json()
    assert q["prep"] == "paused" and q["lesson_id"]

    s = QueueState.model_validate(client.post("/api/library/queue/cancel", json={"question_ids": [ids[4]]}).json())
    assert s.queued == 4
    assert client.post("/api/library/queue/cancel", json={"paper_id": "ppnope"}).status_code == 404
    assert client.post("/api/library/queue/cancel", json={}).status_code == 422
    assert client.patch("/api/library/queue", json={"concurrency": 9}).status_code == 422

    s = QueueState.model_validate(client.patch("/api/library/queue", json={"paused": False, "concurrency": 3,
                                                                           "daily_cap": 9_000_000}).json())
    assert not s.paused and s.concurrency == 3 and s.daily_cap == Cost(amount=9_000_000, unit="wtok")
    s = wait_idle(client)
    assert s.done_today == 4 and s.today.amount == pytest.approx(4 * 100_000)
    page = client.get("/api/library/questions", params={"prep": "ready"}).json()
    assert page["total"] == 4


def test_rest_open_enqueues_first_in_line_and_returns_the_lesson(client):
    pid, ids = seed_paper(client, 3)
    client.patch("/api/library/queue", json={"concurrency": 1})
    r = client.post(f"/api/library/questions/{ids[2]}/open")
    assert r.status_code == 200
    body = r.json()
    assert body["lesson_id"] and body["session_id"]
    wait_idle(client)
    assert client.get(f"/api/library/questions/{ids[2]}").json()["prep"] == "ready"
    assert client.get(f"/api/lessons/{body['lesson_id']}").json()["status"] == "ready"
    session = client.get(f"/api/sessions/{body['session_id']}").json()["session"]
    assert session["lesson_id"] == body["lesson_id"]


def test_app_wires_the_runner_and_the_queue(client):
    assert client.app.state.queue.runner is client.app.state.runner
    assert client.app.state.library.queue is client.app.state.queue


def test_a_chat_lesson_without_a_model_fails_and_is_not_parked(data):
    """V13-FIX1: a chat problem asked for without a model pauses the queue as a batch job would, but its row is failed,
    not parked: the chat card says why, and a parked row would start again (and pause again) at every resume."""
    async def go():
        env = Env(data)
        await env.start()
        env.fake.script["lchat000003"] = ["model_not_configured"]
        await env.runner.request("lchat000003", None, "聊天发来的题")
        await env.pump()
        s = env.queue.state()
        assert s.paused and s.pause_reason == "model_not_configured"
        [row] = [r for r in env.rows() if r["lesson_id"] == "lchat000003"]
        assert row["state"] == "failed" and row["reason"] == "model_not_configured"
        env.queue.patch(QueuePatch(paused=False))
        await env.pump()
        assert not env.queue.state().paused and env.fake.started.count("lchat000003") == 1
        await env.stop()

    run(go())
