import asyncio

from contracts import LessonState, PrepProgress

from tutor.prep.store import LessonStore


async def test_events_replay_the_current_state_then_follow_until_terminal(tmp_path):
    store = LessonStore(tmp_path)
    store.publish(LessonState(id="a", status="model"))
    got: list[str] = []

    async def subscriber():
        async for state in store.events("a"):
            got.append(state.status)

    task = asyncio.create_task(subscriber())
    await asyncio.sleep(0)
    for status in ("script", "tts"):
        store.publish(LessonState(id="a", status=status))
    store.publish(LessonState(id="b", status="failed", reason="x"))  # another lesson: not delivered
    store.publish(LessonState(id="a", status="failed", reason="model_not_configured"))
    await asyncio.wait_for(task, 1)
    assert got == ["model", "script", "tts", "failed"]
    assert [s.status async for s in store.events("a")] == ["failed"]
    assert [s async for s in store.events("unknown")] == []
    assert store.ids() == ["a", "b"]


async def test_a_late_subscriber_still_sees_every_progress_step_of_the_run(tmp_path):
    """v0.5: with a fast model the scheme and vet steps are over before the page subscribes."""
    store = LessonStore(tmp_path)
    steps = [("model", "fig"), ("model", "scheme"), ("model", "script"), ("script", "vet"), ("tts", "tts")]
    for status, step in steps:
        store.publish(LessonState(id="a", status=status, progress=PrepProgress(step=step)))
    store.publish(LessonState(id="a", status="tts", progress=PrepProgress(step="tts")))  # unchanged: one entry
    got: list[str] = []

    async def subscriber():
        async for state in store.events("a"):
            got.append(state.progress.step if state.progress else state.status)

    task = asyncio.create_task(subscriber())
    await asyncio.sleep(0)
    store.publish(LessonState(id="a", status="failed", reason="x"))
    await asyncio.wait_for(task, 1)
    assert got == ["fig", "scheme", "script", "vet", "tts", "failed"]
    # a new run of the same lesson starts a new trail
    store.publish(LessonState(id="a", status="model", progress=PrepProgress(step="fig")))
    store.publish(LessonState(id="a", status="failed", reason="y"))
    assert [s.progress.step if s.progress else s.status async for s in store.events("a")] == ["fig", "failed"]


def test_ids_are_confined_to_the_lessons_dir(tmp_path):
    store = LessonStore(tmp_path)
    assert store.folder("p01") == tmp_path / "p01"
    for bad in ("..", "../x", "a/b", ".hidden", "", "x" * 80):
        assert store.folder(bad) is None and store.get(bad) is None


def test_uploaded_lesson_ids_are_a_hash_of_the_request():
    from tutor.prep.store import GENERATED_ID, lesson_id_for

    a = lesson_id_for("m1", None)
    assert GENERATED_ID.fullmatch(a) and a == lesson_id_for("m1", "") == lesson_id_for("m1", "  \n")
    assert lesson_id_for(None, "求 x") == lesson_id_for(None, " 求\n x ")  # whitespace does not matter
    assert len({a, lesson_id_for("m2", None), lesson_id_for("m1", "求 x"), lesson_id_for(None, "求 x")}) == 4


def test_prune_counts_from_the_last_write_or_first_read(tmp_path, p01_lesson):
    import os
    import time

    from tutor.prep.store import LessonStore

    store = LessonStore(tmp_path)
    now = time.time()

    def package(name, age_s):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "lesson.json").write_text(p01_lesson.model_dump_json(), encoding="utf-8")
        for path in (folder / "lesson.json", folder):
            os.utime(path, (now - age_s,) * 2)
        return folder

    package("l000000000a", 500)
    package("l000000000b", 500)
    package("l000000000c", 50)
    package("l000000000d", 500)
    package("p01", 5000)
    package("lecture-draft", 5000)  # starts with "l" but is not a generated id
    assert store.get("l000000000b").status == "ready"  # read by this process: counts as used just now
    assert store.prune(100, keep={"l000000000d"}, now=now) == ["l000000000a"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["l000000000b", "l000000000c", "l000000000d", "lecture-draft", "p01"]
    assert store.prune(100, now=now + 1000) == ["l000000000b", "l000000000c", "l000000000d"]
    assert store.get("l000000000b") is None and store.ids() == ["lecture-draft", "p01"]
