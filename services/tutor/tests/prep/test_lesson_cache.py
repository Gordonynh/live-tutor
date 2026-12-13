"""The lesson cache (docs/handoff/CACHE.md): POST /api/lessons returns a ready lesson made from the same problem,
prompts and model without any model call; ``force`` prepares it again; anything that changes the key re-prepares."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from tutor.app import create_app
from tutor.prep import pipeline
from tutor.prep.pipeline import LESSON_CACHE_FILE, complete_lesson, lesson_key
from tutor.prep.store import lesson_id_for

from .test_api import wait_done


class Counting:
    """The replay model, counting the model calls."""

    def __init__(self, inner, name: str = "replay") -> None:
        self.inner, self.name, self.calls = inner, name, 0

    async def complete(self, req):
        self.calls += 1
        return await self.inner.complete(req)


def test_same_problem_returns_the_ready_lesson_without_a_model_call(settings, deps, p01_text, voiced_tts):
    deps.tts = voiced_tts
    model = deps.model = Counting(deps.model)
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
        assert wait_done(client, lesson_id).status == "ready"
        first = model.calls
        assert first >= 1
        folder = settings.lessons_dir / lesson_id
        assert json.loads((folder / LESSON_CACHE_FILE).read_text())["key"] == lesson_key(model, text=p01_text,
                                                                                          material_sha=None)
        mtime = (folder / "lesson.json").stat().st_mtime_ns

        # the same problem (other whitespace): the same lesson at once, no model call, the package untouched
        again = client.post("/api/lessons", json={"text": "  " + p01_text.replace("\n", "\n  ") + " "})
        assert again.status_code == 200 and again.json()["lesson_id"] == lesson_id
        assert client.get(f"/api/lessons/{lesson_id}").json()["status"] == "ready"
        assert model.calls == first
        assert (folder / "lesson.json").stat().st_mtime_ns == mtime

        # force: the pipeline runs again
        forced = client.post("/api/lessons", json={"text": p01_text, "force": True}).json()["lesson_id"]
        assert forced == lesson_id
        assert wait_done(client, lesson_id).status == "ready"
        assert model.calls == 2 * first


def test_another_model_or_prompt_changes_the_key(settings, deps, p01_text, voiced_tts, monkeypatch):
    deps.tts = voiced_tts
    model = deps.model = Counting(deps.model)
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
        wait_done(client, lesson_id)
        first = model.calls

        model.name = "replay+other:model"  # the lesson_writer binding changed
        client.post("/api/lessons", json={"text": p01_text})
        assert wait_done(client, lesson_id).status == "ready"
        assert model.calls == 2 * first

        digests = pipeline.prompt_digests()
        monkeypatch.setattr(pipeline, "prompt_digests", lambda: {**digests, "script@v9": "changed"})
        client.post("/api/lessons", json={"text": p01_text})
        assert wait_done(client, lesson_id).status == "ready"
        assert model.calls == 3 * first


def test_a_photo_problem_keys_on_the_file_hash(deps):
    a = lesson_key(deps.model, text=None, material_sha="a" * 64)
    assert a == lesson_key(deps.model, text=None, material_sha="a" * 64)
    assert a != lesson_key(deps.model, text=None, material_sha="b" * 64)
    assert lesson_id_for("m123", None) == lesson_id_for("m123", None)  # the folder still comes from the request


def test_a_failed_or_incomplete_lesson_is_not_reused(settings, deps, p01_text):
    class Broken:
        name = "broken"

        async def complete(self, req):
            return "这不是脚本"

    deps.model = Broken()
    with TestClient(create_app(settings, lambda: deps)) as client:
        lesson_id = client.post("/api/lessons", json={"text": p01_text}).json()["lesson_id"]
        assert wait_done(client, lesson_id).status == "failed"
        assert not (settings.lessons_dir / lesson_id / LESSON_CACHE_FILE).exists()


def test_complete_lesson_rules(deps):
    from types import SimpleNamespace

    def lesson(*warnings: str):
        return SimpleNamespace(warnings=list(warnings))

    assert complete_lesson(lesson())
    assert complete_lesson(lesson("未配音：3/3 句无声，按字数插值时间轴"))  # no voice engine, by choice
    assert not complete_lesson(lesson("配音不可用（x）：3/3 句无声，按字数插值时间轴"))
    assert not complete_lesson(lesson("prep_tail: 第 b3 段修复 2 次仍没有通过检查"))
