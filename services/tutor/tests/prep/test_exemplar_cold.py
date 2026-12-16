"""WP12-7: cold start (docs/V12-ARCH.md §8, §10.6 item 1, §11.2 WP12-7).

Every scripted scenario of ``scenarios_v05`` (the g01 family with its repairs, fallbacks and differing second
readings, ``ineq`` = g04, ``prob`` = g07, ``chain_premise``) is prepared with the harness and with the legacy writer,
with the switch unset / ``off`` (a source that would be used is there), on with an empty index, and on with an index
whose lessons are all below the threshold (``stanza`` and ``all``). Every request the pipeline built
(``ModelRequest``) and the provider got (``ChatRequest``), every file of the lesson package, the scenario's own
verdict and the lesson key are the same as the run without any source; ``meta.json`` only gains
``exemplars.state = empty / none``. Mocks only: the compiler and kernel are the real ones.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from tutor.modelport.provider import step_of
from tutor.prep import pipeline as pl
from tutor.prep.exemplars import eligible as el
from tutor.prep.pipeline import CACHE_PROMPTS, HARNESS_PROMPTS, lesson_key, prompt_digests
from tutor.prep.toolchain import load_toolchain
from tutor.testing import scenarios_v05 as v05

from .test_exemplar_key import MODEL, v11_key
from .test_exemplar_pipeline import OPEN, Prep, run
from .test_exemplar_retrieve import write_pack

ENV = "LT_PREP_EXEMPLARS"
# the exemplar of each family (g01 -> lg02, g04 -> lg05, g07 -> lg08) and lessons none of them reaches (§3.3 threshold)
GOOD = ("g02", "g05", "g08")
BLOCKED = ("g09", "g10", "g12")
NAMES = v05.NAMES
VOLATILE_CALL = ("ms", "first_ms")  # timings of meta.json's call rows
AUDIO_RUN = re.compile(rb"audio/[0-9a-f]{6}-")  # lesson.json audio names carry a random per-run prefix


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(scope="module")
def packs(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("cold-packs")
    tc = el.default_toolchain()
    for name, ids in (("good", GOOD), ("blocked", BLOCKED), ("empty", ())):
        (root / name).mkdir()
        for cid in ids:
            write_pack(root / name, f"l{cid}", cid, tc)
    return root


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("LT_PREP_REVIEW", "off")
    monkeypatch.delenv("LT_PREP_ANALYZE", raising=False)
    monkeypatch.delenv("LT_PREP_BUDGET", raising=False)
    monkeypatch.delenv(ENV, raising=False)


def prep_scenario(tmp_path: Path, toolchain, monkeypatch, name: str, *, task: bool = True, **kw) -> Prep:
    """``test_exemplar_pipeline.run`` for the named v0.5 scenario (a fresh instance: its counters start at zero).
    ``task``: a task model of its own, so step A (analyze) runs and the query has the problem card's methods (g07
    reaches its exemplar only through them)."""
    sc = v05.scenario(name)
    with monkeypatch.context() as m:
        m.setattr(v05, "from_case", lambda case: sc)  # run() builds its scenario with v05.from_case(case)
        return run(tmp_path, toolchain, monkeypatch, case=SimpleNamespace(problem=sc.problem), task=task, **kw)


def package(prep: Prep) -> dict[str, bytes]:
    """Every file of the lesson package but ``meta.json``, audio names without their per-run prefix."""
    return {p.name: AUDIO_RUN.sub(b"audio/*-", p.read_bytes()) for p in sorted(prep.folder.iterdir())
            if p.is_file() and p.name != "meta.json"}


def steady_meta(prep: Prep) -> dict:
    """``meta.json`` without ``exemplars`` and the wall-clock numbers (call rows sorted: qa runs beside stanzas)."""
    meta = prep.meta
    meta.pop("exemplars", None)
    meta["calls"] = sorted(json.dumps({k: v for k, v in row.items() if k not in VOLATILE_CALL}, sort_keys=True)
                           for row in meta.get("calls") or [])
    (meta.get("harness") or {}).get("budget", {}).pop("wall_s", None)
    return meta


def same_as(r: Prep, base: Prep, label: str) -> None:
    assert r.final.status == base.final.status and r.final.reason == base.final.reason, label
    assert r.dumps() == base.dumps(), label  # every ModelRequest, byte for byte
    assert sorted(map(repr, r.chats)) == sorted(map(repr, base.chats)), label  # what the provider got
    assert not any(OPEN in m.content for q in r.reqs for m in q.messages), label
    assert package(r) == package(base), label  # script.bs, lesson.json, card.json, scheme.json, …
    assert steady_meta(r) == steady_meta(base), label
    assert Counter(r.scenario.log) == Counter(base.scenario.log), label
    assert v05.verify(r.scenario, r.final, r.meta) == v05.verify(base.scenario, base.final, base.meta), label
    # the lesson's key: no picks, the v1.1 key
    assert pl.lesson_picks(r.folder) == [], label
    assert lesson_key(r.deps.model, text=r.scenario.problem, material_sha=None, engine=r.deps.engine,
                      exemplars=pl.lesson_picks(r.folder)) == \
        lesson_key(base.deps.model, text=base.scenario.problem, material_sha=None, engine=base.deps.engine), label


# ---------------------------------------------------------------- §8 rows 1 and 2, harness


@pytest.mark.parametrize("name", NAMES)
def test_cold_start_is_byte_identical(tmp_path, toolchain, monkeypatch, packs, name):
    base = prep_scenario(tmp_path / "base", toolchain, monkeypatch, name)
    runs = {
        "unset": prep_scenario(tmp_path / "unset", toolchain, monkeypatch, name, pack=packs / "good"),
        "off": prep_scenario(tmp_path / "off", toolchain, monkeypatch, name, mode="off", pack=packs / "good"),
        "empty": prep_scenario(tmp_path / "empty", toolchain, monkeypatch, name, mode="stanza", pack=packs / "empty"),
        "blocked": prep_scenario(tmp_path / "blocked", toolchain, monkeypatch, name, mode="stanza",
                                 pack=packs / "blocked"),
        "blocked-all": prep_scenario(tmp_path / "blocked-all", toolchain, monkeypatch, name, mode="all",
                                     pack=packs / "blocked"),
    }
    assert base.final.status == "ready", base.final.message
    assert "exemplars" not in base.meta and "analyze" in {step_of(q) for q in base.reqs}
    for label, r in runs.items():
        same_as(r, base, f"{name}/{label}")
    assert "exemplars" not in runs["unset"].meta and "exemplars" not in runs["off"].meta
    assert runs["empty"].meta["exemplars"]["state"] == "empty"
    for label in ("blocked", "blocked-all"):
        rec = runs[label].meta["exemplars"]
        assert rec["state"] == "none" and rec["candidates"] == 0 and rec["depth"] == 0, label
        assert rec["picks"] == {"fig": [], "outline": [], "stanza": []}, label


def test_the_good_pack_is_used_when_on(tmp_path, toolchain, monkeypatch, packs):
    """The ``off`` rows above are not vacuous: the same source, switched on, gives each family its exemplar."""
    for name, want in (("series", "lg02"), ("ineq", "lg05"), ("prob", "lg08")):
        r = prep_scenario(tmp_path / name, toolchain, monkeypatch, name, mode="stanza", pack=packs / "good")
        assert r.final.status == "ready", (name, r.final.message)
        rec = r.meta["exemplars"]
        assert rec["state"] == "used" and [p["id"] for p in rec["picks"]["stanza"]] == [want], name
        assert all(q.messages[0].content.startswith(OPEN) for q in r.of("stanza", "qa")), name


# ---------------------------------------------------------------- §8 row 3: the legacy writer never retrieves


@pytest.mark.parametrize("name", ["series", "ineq", "prob", "vet_bad_then_fix", "dual_differ", "unsupported"])
def test_the_legacy_writer_never_retrieves(tmp_path, toolchain, monkeypatch, packs, name):
    base = prep_scenario(tmp_path / "base", toolchain, monkeypatch, name, engine="legacy")
    for mode in ("stanza", "all"):
        r = prep_scenario(tmp_path / mode, toolchain, monkeypatch, name, engine="legacy", mode=mode,
                          pack=packs / "good")
        same_as(r, base, f"{name}/{mode}")
        assert "exemplars" not in r.meta


# ---------------------------------------------------------------- digests and keys


def test_prompts_init_is_untouched():
    path = Path(pl.PROMPTS_DIR) / "__init__.py"
    assert hashlib.sha256(path.read_bytes()).hexdigest()[:16] == "714c68c6afc39cb7"


def test_prompt_digests_ignore_the_exemplar_prompt(tmp_path, monkeypatch):
    """``prompt_digests()`` (and so every v1.1 lesson key) is what it is without ``exemplar.v*.md`` on disk."""
    names = (CACHE_PROMPTS, CACHE_PROMPTS + HARNESS_PROMPTS)
    now = [prompt_digests(n) for n in names]
    assert not [k for d in now for k in d if k.startswith("exemplar")]
    bare = tmp_path / "prompts"
    shutil.copytree(pl.PROMPTS_DIR, bare, ignore=shutil.ignore_patterns("exemplar.*", "__pycache__"))
    assert list(Path(pl.PROMPTS_DIR).glob("exemplar.v*.md")) and not list(bare.glob("exemplar.*"))
    monkeypatch.setattr(pl, "PROMPTS_DIR", bare)
    assert [prompt_digests(n) for n in names] == now
    assert prompt_digests() == now[0]


@pytest.mark.parametrize("mode", [None, "off", "stanza", "all"])
@pytest.mark.parametrize("engine", ["legacy", "harness"])
def test_the_switch_never_touches_the_v11_key(monkeypatch, mode, engine):
    if mode is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, mode)
    for text, sha in ((v05.g01().problem, None), (None, "a" * 64)):
        want = v11_key(MODEL, text=text, material_sha=sha, engine=engine)
        for picks in (None, []):
            assert lesson_key(MODEL, text=text, material_sha=sha, engine=engine, exemplars=picks) == want

