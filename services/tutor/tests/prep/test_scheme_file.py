"""V1.2 WP12-1 (docs/V12-ARCH.md §2.3, §3.2): a lesson with a scheme also writes ``scheme.json`` (``LessonScheme``) into
its folder, like ``card.json``: lesson text, never in a log line nor in ``meta.json``. A lesson without a scheme writes
none; every other file of the package is byte for byte what it was; the lesson key does not change."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from pathlib import Path

import pytest
from contracts import LessonScheme

from tutor.prep import pipeline
from tutor.prep.pipeline import lesson_key, prepare, remember_lesson, reusable_lesson
from tutor.prep.toolchain import load_toolchain
from tutor.testing import scenarios_v05 as v05

from .test_v06_stream import G01, Run, make_deps

SCHEME = "scheme.json"
H = {"engine": "harness"}


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setenv("LT_PREP_REVIEW", "off")
    monkeypatch.delenv("LT_PREP_ANALYZE", raising=False)


def _flat(tmp_path: Path, sc, toolchain, lesson_id: str = "lx"):
    """One prep written in one piece (``write_package``), not streamed."""
    deps = dataclasses.replace(make_deps(tmp_path, sc, toolchain), stream=False)
    final = asyncio.run(prepare(lesson_id, deps, text=sc.problem))
    return final, tmp_path / lesson_id


def _texts(scheme: LessonScheme) -> list[str]:
    """The scheme's own words (aim, titles, briefs), longer than a word or two."""
    out = [scheme.aim, *(p.title for p in scheme.parts), *(p.brief for p in scheme.parts)]
    return [t for t in out if len(t) >= 4]


G01_SCHEME = LessonScheme.model_validate_json(G01.scheme)


def _dropped() -> v05.Scenario:
    answers = dict(v05.case_answers(G01))
    answers["scheme"] = ("not json",)  # every repair answers the same: the scheme is dropped
    return v05.Scenario("no_scheme", G01.problem, answers)


# ---------------------------------------------------------------- a lesson with a scheme


@pytest.mark.parametrize("kw", [{}, H], ids=["legacy", "harness"])
def test_a_streamed_lesson_with_a_scheme_writes_it_and_it_reads_back(tmp_path, toolchain, kw):
    run = Run(tmp_path, v05.from_case(G01), toolchain, **kw)
    assert run.final.status == "ready", run.final.message
    scheme = LessonScheme.model_validate_json((run.folder / SCHEME).read_text(encoding="utf-8"))
    assert scheme == G01_SCHEME
    assert scheme.aim == run.final.lesson.aim
    meta = (run.folder / "meta.json").read_text(encoding="utf-8")
    assert SCHEME not in meta and not any(t in meta for t in _texts(scheme))  # never in meta.json


def test_a_lesson_written_in_one_piece_writes_its_scheme_too(tmp_path, toolchain):
    final, folder = _flat(tmp_path, v05.from_case(G01), toolchain)
    assert final.status == "ready", final.message
    assert LessonScheme.model_validate_json((folder / SCHEME).read_text(encoding="utf-8")) == G01_SCHEME
    meta = (folder / "meta.json").read_text(encoding="utf-8")
    assert not any(t in meta for t in _texts(G01_SCHEME))


# ---------------------------------------------------------------- a lesson without one


@pytest.mark.parametrize("kw", [{}, H], ids=["legacy", "harness"])
def test_a_lesson_whose_scheme_was_dropped_writes_no_scheme_file(tmp_path, toolchain, kw):
    run = Run(tmp_path, _dropped(), toolchain, **kw)
    assert run.final.status == "ready", run.final.message
    assert any(w.startswith("scheme_dropped") for w in run.final.lesson.warnings)
    assert (run.folder / "lesson.json").is_file() and not (run.folder / SCHEME).exists()


def test_a_flat_lesson_without_a_scheme_writes_none(tmp_path, toolchain):
    final, folder = _flat(tmp_path, _dropped(), toolchain)
    assert final.status == "ready" and not (folder / SCHEME).exists()


def test_a_one_step_writer_has_no_scheme_and_writes_none(tmp_path, deps, p01_text):
    """The replay writer (no two-step prep, no scheme) leaves the package as it was."""
    deps.lessons_dir = tmp_path
    deps.package_meta = True
    final = asyncio.run(prepare("p1", deps, text=p01_text))
    assert final.status == "ready", final.message
    assert (tmp_path / "p1" / "lesson.json").is_file() and not (tmp_path / "p1" / SCHEME).exists()


# ---------------------------------------------------------------- never in a log


@pytest.mark.parametrize("kw", [{}, H], ids=["legacy", "harness"])
def test_no_log_line_carries_the_schemes_words(tmp_path, toolchain, caplog, kw):
    caplog.set_level(logging.DEBUG)
    run = Run(tmp_path, v05.from_case(G01), toolchain, **kw)
    assert (run.folder / SCHEME).is_file()
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert logged and not any(t in logged for t in _texts(G01_SCHEME))
    assert '"aim"' not in logged and '"parts"' not in logged


# ---------------------------------------------------------------- the rest of the package is unchanged


def _without_scheme_file(monkeypatch) -> None:
    """The package as written before WP12-1: the same ``extra`` files minus ``scheme.json``."""
    streamed, flat = pipeline._write_streamed, pipeline.write_package

    def write_streamed(pub, lesson, script, compiled, extra, speeds):
        return streamed(pub, lesson, script, compiled, {k: v for k, v in extra.items() if k != SCHEME}, speeds)

    def write_package(folder, lesson, script, compiled, voiced, extra=None, **kw):
        extra = None if extra is None else {k: v for k, v in extra.items() if k != SCHEME}
        return flat(folder, lesson, script, compiled, voiced, extra, **kw)

    monkeypatch.setattr(pipeline, "_write_streamed", write_streamed)
    monkeypatch.setattr(pipeline, "write_package", write_package)


def _drop(obj, keys: set[str]):
    if isinstance(obj, dict):
        return {k: _drop(v, keys) for k, v in obj.items() if k not in keys}
    if isinstance(obj, list):
        return [_drop(v, keys) for v in obj]
    return obj


def _files(folder: Path) -> dict[str, bytes]:
    """Every file of the package; in ``kernel.json`` and ``meta.json`` only the measured times are taken out (they
    differ from one run to the next whatever is written)."""
    out = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        data = path.read_bytes()
        if path.name == "kernel.json":
            data = json.dumps(_drop(json.loads(data), {"elapsed_ms"}), ensure_ascii=False).encode()
        elif path.name == "meta.json":
            meta = json.loads(data)
            meta.pop("calls", None)  # one row per model call with its times
            for k in ("budget", "latency", "times"):
                (meta.get("harness") or {}).pop(k, None)
            data = json.dumps(meta, ensure_ascii=False).encode()
        out[str(path.relative_to(folder))] = data
    return out


@pytest.mark.parametrize("how", ["legacy", "harness", "flat"])
def test_every_other_file_is_byte_for_byte_what_it_was(tmp_path, toolchain, monkeypatch, how):
    monkeypatch.setattr(pipeline.secrets, "token_hex", lambda n=16: "0" * (2 * n))  # the run's audio tag and salt

    def once(where: Path) -> Path:
        if how == "flat":
            return _flat(where, v05.from_case(G01), toolchain)[1]
        return Run(where, v05.from_case(G01), toolchain, **({} if how == "legacy" else H)).folder

    now = _files(once(tmp_path / "now"))
    with monkeypatch.context() as m:
        _without_scheme_file(m)
        before = _files(once(tmp_path / "before"))
    assert SCHEME in now and SCHEME not in before
    assert {k: v for k, v in now.items() if k != SCHEME} == before


# ---------------------------------------------------------------- the lesson key


@pytest.mark.parametrize("engine", ["legacy", "harness"])
def test_the_lesson_key_is_the_same_and_the_package_with_a_scheme_is_reused(tmp_path, toolchain, engine):
    sc = v05.from_case(G01)
    run = Run(tmp_path, sc, toolchain, engine=engine)
    model = run.deps.model
    key = lesson_key(model, text=sc.problem, material_sha=None, engine=engine)
    assert (run.folder / SCHEME).is_file()
    assert lesson_key(model, text=sc.problem, material_sha=None, engine=engine) == key  # nothing of the folder in it
    assert remember_lesson(run.folder, run.final, key) and reusable_lesson(run.folder, key)
    assert "scheme.json" not in json.dumps(pipeline.prompt_digests(pipeline.CACHE_PROMPTS))
