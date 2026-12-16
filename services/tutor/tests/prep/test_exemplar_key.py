"""WP12-6: the lesson cache key of a lesson written with exemplar lessons (docs/V12-ARCH.md §7, §10.6 item 3,
§11.2 WP12-6).

The key is the v1.1 key plus ``{"exemplars": {prompt, digest, cut, picks}}`` only when picks were used; ``job.json``
keeps the base key; a job that ends ready is remembered under its final key with the picks in ``cache.json``; a lookup
recomputes the key from those picks (``stored_key``) and never retrieves. Mocks only: the scripted g01 scenario,
``FolderExemplars`` over packages cut from the evaluation scripts, the real compiler.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from contracts import LessonState

from tutor.prep import pipeline as pl
from tutor.prep.exemplars import FolderExemplars
from tutor.prep.exemplars import eligible as el
from tutor.prep.exemplars import retrieve as rt
from tutor.prep.exemplars.cut import Cut
from tutor.prep.pipeline import (CACHE_PROMPTS, HARNESS_PROMPTS, LESSON_CACHE_FILE, lesson_key, prompt_digests,
                                 remember_lesson, stored_key)
from tutor.prep.runner import PrepRunner
from tutor.prep.store import JOB_FILE, LessonStore
from tutor.prep.toolchain import load_toolchain
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat

from .test_exemplar_retrieve import write_pack
from .test_v06_stream import G01, make_deps

PICKS = [["stanza", "lg02", "9cae130a1bfb2332"]]
GOLDEN = Path(__file__).resolve().parents[4] / "fixtures" / "golden" / "p01.lesson.json"
MODEL = SimpleNamespace(name="eval:scripted")


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("LT_PREP_REVIEW", "off")
    monkeypatch.delenv("LT_PREP_ANALYZE", raising=False)
    monkeypatch.delenv("LT_PREP_BUDGET", raising=False)
    monkeypatch.setenv("LT_PREP_EXEMPLARS", "stanza")


# ---------------------------------------------------------------- the key


def v11_key(model, *, text, material_sha, engine="legacy") -> str:
    """The v1.1 formula, written out (docs/handoff/CACHE.md; PREP-HARNESS §4.2 step A)."""
    from tutor.prep.harness import analyze

    vision = getattr(getattr(model, "provider", model), "label", None)
    harness = engine != "legacy"
    basis = {"text": " ".join((text or "").split()), "material": material_sha,
             "prompts": prompt_digests(CACHE_PROMPTS + HARNESS_PROMPTS if harness else CACHE_PROMPTS),
             "writer": getattr(model, "name", None), "vision": vision("vision") if callable(vision) else None}
    if harness:
        basis["engine"] = "harness"
        basis["analyze"] = (analyze.task_model(model) or "writer") if analyze.enabled(model) else None
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@pytest.mark.parametrize("engine", ["legacy", "harness"])
@pytest.mark.parametrize("text, sha", [(G01.problem, None), (None, "a" * 64), ("  a  b ", None)])
def test_without_picks_the_key_is_v11s(engine, text, sha):
    want = v11_key(MODEL, text=text, material_sha=sha, engine=engine)
    assert lesson_key(MODEL, text=text, material_sha=sha, engine=engine) == want
    assert lesson_key(MODEL, text=text, material_sha=sha, engine=engine, exemplars=None) == want
    assert lesson_key(MODEL, text=text, material_sha=sha, engine=engine, exemplars=[]) == want


def test_picks_change_the_key_deterministically():
    base = lesson_key(MODEL, text=G01.problem, material_sha=None, engine="harness")
    one = lesson_key(MODEL, text=G01.problem, material_sha=None, engine="harness", exemplars=PICKS)
    assert one != base
    assert one == lesson_key(MODEL, text=G01.problem, material_sha=None, engine="harness",
                             exemplars=[tuple(p) for p in PICKS])
    other = [["stanza", "lg02", "0" * 16]]  # the exemplar was prepared again: another script
    assert lesson_key(MODEL, text=G01.problem, material_sha=None, engine="harness", exemplars=other) != one


def test_the_basis_is_retrieves_key_basis():
    cut = Cut(step="stanza", problem="题", script="s", stanzas=("b1", "b2"))
    picks = [rt.ExemplarPick(step="stanza", lesson_id="lb", sha="2" * 16, score=5.0, depth=0, cut=cut),
             rt.ExemplarPick(step="fig", lesson_id="la", sha="1" * 16, score=6.0, depth=0,
                             cut=dataclasses.replace(cut, step="fig"))]
    basis = rt.key_basis(picks)
    record = rt.record(None, picks, mode="all")
    assert pl.exemplar_picks(record) == basis["picks"] == [["fig", "la", "1" * 16], ["stanza", "lb", "2" * 16]]
    assert pl.exemplar_basis(basis["picks"]) == basis
    assert pl.exemplar_basis([]) is None and pl.exemplar_picks({}) == [] and pl.exemplar_picks(None) == []


def test_stored_key_recomputes_from_cache_json(tmp_path):
    folder = tmp_path / "lx"
    folder.mkdir()
    (folder / "lesson.json").write_text("{}", encoding="utf-8")
    ready = SimpleNamespace(status="ready", lesson=SimpleNamespace(warnings=[]))
    final = lesson_key(MODEL, text=None, material_sha="a" * 64, engine="harness", exemplars=PICKS)
    assert remember_lesson(folder, ready, final, PICKS)  # type: ignore[arg-type]
    assert json.loads((folder / LESSON_CACHE_FILE).read_text()) == {"key": final, "exemplars": {"picks": PICKS}}
    assert stored_key(folder, MODEL, None, "a" * 64, "harness") == final
    assert stored_key(folder, MODEL, None, "b" * 64, "harness") != final  # another file
    # without picks cache.json is v1.1's and there is nothing to recompute
    assert remember_lesson(folder, ready, "k" * 64)  # type: ignore[arg-type]
    assert json.loads((folder / LESSON_CACHE_FILE).read_text()) == {"key": "k" * 64}
    assert stored_key(folder, MODEL, None, "a" * 64, "harness") is None


# ---------------------------------------------------------------- the runner (§10.6 item 3)


@pytest.fixture
def pack(tmp_path_factory):
    root = tmp_path_factory.mktemp("pack")
    write_pack(root, "lg02", "g02", el.default_toolchain())
    return root


class Bench:
    """A ``PrepRunner`` over the real pipeline (streamed harness, scripted g01) with ``FolderExemplars(pack)``."""

    def __init__(self, tmp_path: Path, toolchain, pack: Path, *, marks=None) -> None:
        self.store = LessonStore(tmp_path / "lessons")
        self.store.dir.mkdir(parents=True, exist_ok=True)
        self.sc = v05.from_case(G01)
        self.chat = FakeChat(self.sc.chat)
        deps = make_deps(self.store.dir, self.sc, toolchain, engine="harness", chat=self.chat, speeds=())
        self.deps = dataclasses.replace(deps, exemplars=FolderExemplars(pack, recompile=False, marks=marks))
        self.runner = PrepRunner(self.store, lambda: self.deps, speeds=())
        self.jobs: list[dict] = []
        self.runner.on_start(lambda lid: self.jobs.append(json.loads((self.store.dir / lid / JOB_FILE).read_text())))

    def request(self, lesson_id: str = "lx", *, force: bool = False, text: str = G01.problem) -> str:
        async def go() -> str:
            got = await self.runner.request(lesson_id, None, text, force=force)
            while self.runner.jobs:
                await asyncio.gather(*self.runner.jobs.values(), return_exceptions=True)
            return got

        return asyncio.run(go())

    def resume(self) -> list[str]:
        async def go() -> list[str]:
            started = self.runner.resume_jobs()
            while self.runner.jobs:
                await asyncio.gather(*self.runner.jobs.values(), return_exceptions=True)
            return started

        return asyncio.run(go())

    def cache(self, lesson_id: str = "lx") -> dict:
        return json.loads((self.store.dir / lesson_id / LESSON_CACHE_FILE).read_text(encoding="utf-8"))

    def meta(self, lesson_id: str = "lx") -> dict:
        return json.loads((self.store.dir / lesson_id / "meta.json").read_text(encoding="utf-8"))

    def base(self, text: str = G01.problem) -> str:
        return lesson_key(self.deps.model, text=text, material_sha=None, engine="harness")


def test_job_json_keeps_the_base_key_and_cache_json_the_final_one(tmp_path, toolchain, pack):
    b = Bench(tmp_path, toolchain, pack)
    assert b.request() == "started"
    assert b.store.get("lx").status == "ready"
    base = b.base()
    assert b.jobs[0]["key"] == base and "sha" not in b.jobs[0]  # a typed problem has no material sha
    picks = pl.exemplar_picks(b.meta()["exemplars"])
    assert picks and picks[0][:2] == ["stanza", "lg02"]
    cache = b.cache()
    final = lesson_key(b.deps.model, text=G01.problem, material_sha=None, engine="harness", exemplars=picks)
    assert cache == {"key": final, "exemplars": {"picks": picks}} and final != base
    assert stored_key(b.store.dir / "lx", b.deps.model, G01.problem, None, "harness") == cache["key"]


def test_a_lookup_hits_without_retrieving_whatever_the_library_does(tmp_path, toolchain, pack, monkeypatch):
    b = Bench(tmp_path, toolchain, pack)
    b.request()
    calls = len(b.chat.calls)
    key = b.cache()["key"]

    def no(*a, **kw):
        raise AssertionError("a lookup retrieved")

    monkeypatch.setattr(rt, "first_stage", no)
    assert b.request() == "cached" and len(b.chat.calls) == calls
    # a more similar lesson joins the library, the exemplar is banned, the switch is turned off: still a hit
    write_pack(pack, "lg01b", "g01", el.default_toolchain())
    b.deps = dataclasses.replace(b.deps, exemplars=FolderExemplars(pack, recompile=False, marks={"lg02": "ban"}))
    assert b.request() == "cached"
    monkeypatch.setenv("LT_PREP_EXEMPLARS", "off")
    assert b.request() == "cached"
    assert b.cache()["key"] == key and len(b.chat.calls) == calls


def test_a_changed_exemplar_prompt_misses(tmp_path, toolchain, pack, monkeypatch):
    b = Bench(tmp_path, toolchain, pack)
    b.request()
    calls = len(b.chat.calls)
    other = tmp_path / "prompts"
    other.mkdir()
    shutil.copy(rt.HERE / "exemplar.v1.md", other / "exemplar.v1.md")
    with open(other / "exemplar.v1.md", "a", encoding="utf-8") as f:
        f.write("\n（改过的说明）\n")
    monkeypatch.setattr(rt, "HERE", other)  # prompt_digest reads the file from here
    monkeypatch.setenv("LT_PREP_EXEMPLARS", "off")  # the re-prep is then written without exemplars
    assert b.request() == "started" and len(b.chat.calls) > calls
    assert b.cache() == {"key": b.base()}


def test_another_problem_misses(tmp_path, toolchain, pack):
    b = Bench(tmp_path, toolchain, pack)
    b.request()
    calls = len(b.chat.calls)
    assert not b.runner.cached("lx", b.base("另一道题"), text="另一道题")
    assert len(b.chat.calls) == calls


def test_a_resumed_job_retrieves_the_same_picks(tmp_path, toolchain, pack):
    b = Bench(tmp_path, toolchain, pack)
    b.request()
    first = b.cache()
    # the same request left behind by a process that died: job.json with the base key, no package
    folder = b.store.dir / "ly"
    folder.mkdir()
    (folder / JOB_FILE).write_text(json.dumps({"material_id": None, "text": G01.problem, "run": 1, "key": b.base()}),
                                   encoding="utf-8")
    assert b.resume() == ["ly"]
    assert b.jobs[-1]["key"] == b.base() and b.jobs[-1]["run"] == 2
    assert b.store.get("ly").status == "ready"
    assert b.cache("ly") == first  # same picks, same final key
    assert pl.exemplar_picks(b.meta("ly")["exemplars"]) == pl.exemplar_picks(b.meta()["exemplars"])
    # force prepares again: retrieved again, the same picks
    assert b.request(force=True) == "started"
    assert b.cache() == first


def test_material_requests_keep_the_sha_for_the_final_key(tmp_path, monkeypatch):
    """A photo problem: ``job.json`` has the material sha, the final key is made from it; without it (a job.json
    from before v1.2) a lesson written with exemplars is not remembered rather than remembered under a wrong key."""
    store = LessonStore(tmp_path / "lessons")
    store.dir.mkdir(parents=True)
    picks = [["stanza", "lg02", "1" * 16]]

    async def fake(lesson_id, deps, *, on_state=lambda s: None, **kw):
        folder = store.dir / lesson_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "lesson.json").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
        (folder / "meta.json").write_text(json.dumps({"exemplars": {"picks": {"stanza": [
            {"id": "lg02", "sha": "1" * 16, "score": 9.0, "chars": 900}]}}}), encoding="utf-8")
        lesson = SimpleNamespace(warnings=[])
        state = LessonState(id=lesson_id, status="ready")
        monkeypatch.setattr(pl, "complete_lesson", lambda lesson: True)
        on_state(state)
        return SimpleNamespace(status="ready", lesson=lesson)

    class Materials:
        async def get(self, material_id):
            return SimpleNamespace(index=SimpleNamespace(sha256="f" * 64))

    deps = SimpleNamespace(materials=Materials(), model=MODEL, engine="harness")
    runner = PrepRunner(store, lambda: deps, prepare_fn=fake, speeds=())
    jobs: list[dict] = []
    runner.on_start(lambda lid: jobs.append(json.loads((store.dir / lid / JOB_FILE).read_text())))

    async def go(coro):
        got = await coro
        while runner.jobs:
            await asyncio.gather(*runner.jobs.values(), return_exceptions=True)
        return got

    assert asyncio.run(go(runner.request("lp", "m1", None))) == "started"
    assert jobs[0]["sha"] == "f" * 64
    final = lesson_key(MODEL, text=None, material_sha="f" * 64, engine="harness", exemplars=picks)
    assert json.loads((store.dir / "lp" / LESSON_CACHE_FILE).read_text()) == {"key": final, "exemplars": {"picks": picks}}
    assert asyncio.run(go(runner.request("lp", "m1", None))) == "cached"
    # an old job.json without the sha
    (store.dir / "lq").mkdir()
    (store.dir / "lq" / JOB_FILE).write_text(json.dumps({"material_id": "m1", "text": None, "run": 1, "key": "k" * 64}))
    async def resume() -> list[str]:
        return runner.resume_jobs()

    assert asyncio.run(go(resume())) == ["lq"]
    assert store.get("lq").status == "ready"
    assert not (store.dir / "lq" / LESSON_CACHE_FILE).exists()
