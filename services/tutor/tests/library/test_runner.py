"""WP9-G: ``PrepRunner`` (docs/V09-ARCH.md §5.2), the jobs extracted from ``api/routes.py``: ``job.json`` while a job
runs, resume, the lesson cache, and the new split between the user's cancel (nothing resumes it) and the process
closing (the next process runs it again); end callbacks. No model, no network: ``prepare_fn`` is a fake."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from contracts import Lesson, LessonState

from tutor.prep.config import repo_root
from tutor.prep.runner import CANCELLED, MAX_JOB_RUNS, JobEnd, PrepRunner
from tutor.prep.store import JOB_FILE, LessonStore

GOLDEN = repo_root() / "fixtures" / "golden" / "p01.lesson.json"


def run(coro):
    return asyncio.run(coro)


class Fake:
    """``prepare`` stand-in: waits on ``gate`` (when set), then writes a ready lesson or a failed state."""

    def __init__(self, store: LessonStore) -> None:
        self.store = store
        self.gate: asyncio.Event | None = None
        self.fail: str | None = None
        self.calls: list[dict] = []
        self.deps: list = []

    async def __call__(self, lesson_id, deps, *, text=None, material_id=None, on_state=lambda s: None, **kw):
        self.calls.append({"id": lesson_id, "text": text, "material": material_id})
        self.deps.append(deps)
        on_state(LessonState(id=lesson_id, status="model"))
        if self.gate is not None:
            await self.gate.wait()
        folder = self.store.dir / lesson_id
        if self.fail:
            state = LessonState(id=lesson_id, status="failed", reason=self.fail)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
            on_state(state)
            return state
        text_ = GOLDEN.read_text(encoding="utf-8")
        (folder).mkdir(parents=True, exist_ok=True)
        (folder / "lesson.json").write_text(text_, encoding="utf-8")
        state = LessonState(id=lesson_id, status="ready", lesson=Lesson.model_validate_json(text_))
        on_state(state)
        return state


class NoMaterials:
    async def get(self, material_id):
        raise OSError("ingest is not here")


class Materials:
    async def get(self, material_id):
        return SimpleNamespace(index=SimpleNamespace(sha256="f" * 64))


def make(tmp_path: Path, materials=None, **kw):
    store = LessonStore(tmp_path / "lessons")
    store.dir.mkdir(parents=True, exist_ok=True)
    fake = Fake(store)
    deps = SimpleNamespace(materials=materials or NoMaterials(), model=None)
    runner = PrepRunner(store, lambda: deps, prepare_fn=fake, **kw)
    ends: list[JobEnd] = []
    runner.on_end(ends.append)
    return store, runner, fake, ends


async def finish(runner):
    while runner.jobs:
        await asyncio.gather(*runner.jobs.values(), return_exceptions=True)
    await asyncio.sleep(0)


def test_job_json_lives_while_the_job_runs_and_the_end_callback_fires(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        started: list[str] = []
        runner.on_start(started.append)
        fake.gate = asyncio.Event()
        assert await runner.request("l1", None, "题目") == "started"
        marker = store.dir / "l1" / JOB_FILE
        request = json.loads(marker.read_text(encoding="utf-8"))
        assert (request["material_id"], request["text"], request["run"]) == (None, "题目", 1) and request["key"]
        assert await runner.request("l1", None, "题目") == "joined"
        await asyncio.sleep(0)
        assert len(fake.calls) == 1
        assert started == ["l1"]
        fake.gate.set()
        await finish(runner)
        assert not marker.exists()
        assert [(e.lesson_id, e.kind) for e in ends] == [("l1", "ready")] and ends[0].state.status == "ready"
        assert store.get("l1").status == "ready"

    run(go())


def test_a_failed_job_ends_failed_with_its_state(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        fake.fail = "model_rate_limited"
        await runner.request("l1", None, "x")
        await finish(runner)
        assert [e.kind for e in ends] == ["failed"] and ends[0].state.reason == "model_rate_limited"
        assert not (store.dir / "l1" / JOB_FILE).exists()

    run(go())


def test_user_cancel_deletes_job_json_ends_cancelled_and_is_never_resumed(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        fake.gate = asyncio.Event()
        await runner.request("l1", None, "x")
        marker = store.dir / "l1" / JOB_FILE
        assert marker.is_file()
        assert runner.cancel("l1", user=True) is True
        assert not marker.exists()  # gone at once: a process dying right now cannot resume it
        await finish(runner)
        assert [e.kind for e in ends] == ["cancelled"] and not marker.exists()
        state = store.get("l1")
        assert (state.status, state.reason) == ("failed", CANCELLED)
        assert json.loads((store.dir / "l1" / "state.json").read_text(encoding="utf-8"))["reason"] == CANCELLED
        # the next process: nothing to resume
        store2, runner2, fake2, _ = make(tmp_path)
        assert runner2.resume_jobs() == [] and fake2.calls == []

    run(go())


def test_user_cancel_keeps_an_earlier_good_lesson(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        folder = store.dir / "l1"
        folder.mkdir()
        (folder / "lesson.json").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
        fake.gate = asyncio.Event()
        await runner.request("l1", None, "x", force=True)
        runner.cancel("l1")
        await finish(runner)
        assert (folder / "lesson.json").is_file() and not (folder / "state.json").exists()

    run(go())


def test_cancel_of_an_unknown_job_is_false_and_clears_a_stale_request(tmp_path):
    store, runner, fake, ends = make(tmp_path)
    (store.dir / "l9").mkdir()
    (store.dir / "l9" / JOB_FILE).write_text("{}", encoding="utf-8")
    assert runner.cancel("l9") is False and not (store.dir / "l9" / JOB_FILE).exists()


def test_shutdown_is_not_cancel_the_next_process_runs_the_job_again(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        fake.gate = asyncio.Event()
        await runner.request("l1", None, "x")
        await runner.shutdown()
        assert [e.kind for e in ends] == ["shutdown"]
        request = json.loads((store.dir / "l1" / JOB_FILE).read_text(encoding="utf-8"))
        assert request["run"] == 0 and request["text"] == "x"  # this run is not held against the job
        # the next process
        store2, runner2, fake2, ends2 = make(tmp_path)
        assert runner2.resume_jobs() == ["l1"]
        await finish(runner2)
        assert fake2.calls == [{"id": "l1", "text": "x", "material": None}] and [e.kind for e in ends2] == ["ready"]
        assert not (store2.dir / "l1" / JOB_FILE).exists()

    run(go())


def test_reloading_many_times_never_uses_the_job_up(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)
        fake.gate = asyncio.Event()
        await runner.request("l1", None, "x")
        await runner.shutdown()
        for _ in range(MAX_JOB_RUNS + 2):
            store, runner, fake, ends = make(tmp_path)
            fake.gate = asyncio.Event()
            assert runner.resume_jobs() == ["l1"]
            await runner.shutdown()

    run(go())


def test_a_job_that_keeps_killing_the_process_is_given_up(tmp_path):
    store, runner, fake, ends = make(tmp_path)
    (store.dir / "l1").mkdir()
    (store.dir / "l1" / JOB_FILE).write_text(json.dumps({"material_id": None, "text": "x", "run": MAX_JOB_RUNS}),
                                             encoding="utf-8")
    assert runner.resume_jobs() == []
    state = store.get("l1")
    assert (state.status, state.reason) == ("failed", "internal_error") and not (store.dir / "l1" / JOB_FILE).exists()


def test_broken_job_files_are_dropped(tmp_path):
    store, runner, fake, ends = make(tmp_path)
    (store.dir / "l1").mkdir()
    (store.dir / "l1" / JOB_FILE).write_text("{not json", encoding="utf-8")
    assert runner.resume_jobs() == [] and not (store.dir / "l1" / JOB_FILE).exists()


def test_speeds_of_a_job_are_kept_for_its_resume(tmp_path):
    from dataclasses import dataclass

    @dataclass
    class Deps:
        materials: object
        model: object = None
        stream: bool = False
        speeds: tuple = ()

    async def go():
        store = LessonStore(tmp_path / "lessons")
        store.dir.mkdir(parents=True)
        fake = Fake(store)
        fake.gate = asyncio.Event()
        runner = PrepRunner(store, lambda: Deps(NoMaterials()), prepare_fn=fake, speeds=(1.25, 1.5))
        await runner.request("l1", None, "a")  # the runner's speeds
        await runner.request("l2", None, "b", speeds=())  # a batch job without them
        await asyncio.sleep(0)
        assert [d.speeds for d in fake.deps] == [(1.25, 1.5), ()]
        assert "speeds" not in json.loads((store.dir / "l1" / JOB_FILE).read_text(encoding="utf-8"))
        assert json.loads((store.dir / "l2" / JOB_FILE).read_text(encoding="utf-8"))["speeds"] == []
        await runner.shutdown()
        fake2 = Fake(store)
        fake2.gate = asyncio.Event()
        runner2 = PrepRunner(store, lambda: Deps(NoMaterials()), prepare_fn=fake2, speeds=(1.25, 1.5))
        runner2.resume_jobs()
        await asyncio.sleep(0)
        assert sorted((c["id"], d.speeds) for c, d in zip(fake2.calls, fake2.deps)) == [("l1", (1.25, 1.5)), ("l2", ())]
        await runner2.shutdown()

    run(go())


def test_the_lesson_cache_answers_without_a_run_and_force_skips_it(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path, materials=Materials())
        assert await runner.request("l1", "m1", None) == "started"
        await finish(runner)
        assert (store.dir / "l1" / "cache.json").is_file()
        assert await runner.request("l1", "m1", None) == "cached" and len(fake.calls) == 1
        assert await runner.request("l1", "m1", None, force=True) == "started"
        await finish(runner)
        assert len(fake.calls) == 2
        await finish(runner)

    run(go())


def test_a_listener_that_raises_does_not_break_the_job(tmp_path):
    async def go():
        store, runner, fake, ends = make(tmp_path)

        def boom(*a):
            raise RuntimeError("listener")

        runner.on_start(boom)
        runner.on_end(boom)
        await runner.request("l1", None, "x")
        await finish(runner)
        assert [e.kind for e in ends] == ["ready"] and store.get("l1").status == "ready"

    run(go())
