import asyncio

from contracts import LessonState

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


def test_ids_are_confined_to_the_lessons_dir(tmp_path):
    store = LessonStore(tmp_path)
    assert store.folder("p01") == tmp_path / "p01"
    for bad in ("..", "../x", "a/b", ".hidden", "", "x" * 80):
        assert store.folder(bad) is None and store.get(bad) is None
