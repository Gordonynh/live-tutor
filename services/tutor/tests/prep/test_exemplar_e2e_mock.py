"""WP12-7: the whole pipeline with exemplar lessons, mocks only (docs/V12-ARCH.md §10.6 items 2–4, §11.2 WP12-7).

* Injection points (item 2) for g01, g04 and g07 (each with its own exemplar: lg02, lg05, lg08) in ``stanza`` and
  ``all`` mode, and for every scripted scenario of ``scenarios_v05`` (repairs, fallbacks, differing second readings)
  in ``stanza`` mode: one block, first in every stanza / qa request, inside the cached prefix; the other requests
  byte for byte the ``off`` run's.
* Keys (item 3) for g04 and g07 through ``PrepRunner`` (``test_exemplar_key.Bench``).
* ``eval_run --mock --engine harness --exemplars DIR`` (item 4): twelve cases ready and passed, the live turn
  without a block; ``--answer-cache`` + ``--replay-steps`` asks the provider nothing upstream.

The exemplar packages are built the way ``test_exemplar_retrieve.write_pack`` builds them (a mock-written package
records the scripted model and is not eligible: ``not_model``).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import shutil
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import pytest

from tutor.modelport.provider import step_of
from tutor.prep import pipeline as pl
from tutor.prep.exemplars import FolderExemplars
from tutor.prep.exemplars import eligible as el
from tutor.prep.exemplars import retrieve as rt
from tutor.prep.pipeline import lesson_key, stored_key
from tutor.prep.runner import PrepRunner
from tutor.prep.store import JOB_FILE, LessonStore
from tutor.prep.toolchain import load_toolchain
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat

from .test_exemplar_cold import prep_scenario
from .test_exemplar_key import Bench
from .test_exemplar_pipeline import OPEN, PREFIXED, Prep, block_of, run
from .test_exemplar_retrieve import CASES, write_pack
from .test_v06_stream import make_deps

ROOT = Path(__file__).resolve().parents[4]
ENV = "LT_PREP_EXEMPLARS"
FAMILIES = {"g01": "lg02", "g04": "lg05", "g07": "lg08"}  # case -> its exemplar in the pack
NO_BLOCK = ("analyze", "fig", "scheme", "dual", "review")  # the off run's requests in stanza mode
UPSTREAM = ("analyze", "fig", "scheme", "dual")
# the scenarios that reach an exemplar in stanza mode: all but chain_premise (no sibling in the pack); the
# !unsupported and fig-fallback ones through the model layer written later (phase 5)
USED = set(v05.NAMES) - {"chain_premise"}


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    """lg02, lg05, lg08: the exemplars of the three families."""
    root = tmp_path_factory.mktemp("e2e-pack")
    tc = el.default_toolchain()
    for lid in FAMILIES.values():
        write_pack(root, lid, lid[1:], tc)
    return root


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("LT_PREP_REVIEW", "on")  # step F runs (on the task model): its request must have no block
    monkeypatch.delenv("LT_PREP_ANALYZE", raising=False)
    monkeypatch.delenv("LT_PREP_BUDGET", raising=False)
    monkeypatch.delenv(ENV, raising=False)


def firsts(prep: Prep) -> set[str]:
    return {r.messages[0].content for r in prep.of(*PREFIXED)}


def assert_stanza_injection(on: Prep, off: Prep, label: str) -> str:
    """§10.6 item 2 on one pair of runs (``stanza`` mode against ``off``); the block."""
    assert on.meta["exemplars"]["state"] == "used", label
    block = block_of(on)
    prefixed = on.of(*PREFIXED)
    assert {step_of(r) for r in prefixed} == {"stanza", "qa"}, label
    # first drafts, repairs and qa: the same first user message, the off run's prefix after the block
    assert firsts(on) == {f"{block}\n\n{f}" for f in firsts(off)}, label
    assert len(firsts(on)) == 1, label
    assert {r.system for r in prefixed} == {r.system for r in off.of(*PREFIXED)}, label
    # the provider got the block inside the cached prefix, once per stanza / qa request
    marked = [c for c in on.chats if c.messages and c.messages[0].text.startswith(OPEN)]
    assert len(marked) == len(prefixed) and all(c.cache_prefix == 1 for c in marked), label
    assert all(c.messages[0].text.count(OPEN) == 1 for c in marked), label
    others = sorted({step_of(r) for r in on.reqs} - set(PREFIXED))
    assert on.dumps(*others) == off.dumps(*others), label
    assert not any(OPEN in m.content for r in on.of(*others) for m in r.messages), label
    assert Counter(on.scenario.log) == Counter(off.scenario.log), label
    assert on.final.status == off.final.status, label
    return block


# ---------------------------------------------------------------- §10.6 item 2: g01, g04, g07


@pytest.mark.parametrize("cid", sorted(FAMILIES))
def test_stanza_mode_on_each_family(tmp_path, toolchain, monkeypatch, pack, cid):
    case, want = CASES[cid], FAMILIES[cid]
    off = run(tmp_path / "off", toolchain, monkeypatch, case=case, task=True)
    on = run(tmp_path / "on", toolchain, monkeypatch, mode="stanza", pack=pack, case=case, task=True)
    assert off.final.status == on.final.status == "ready", on.final.message
    block = assert_stanza_injection(on, off, cid)
    assert set(NO_BLOCK) <= {step_of(r) for r in on.reqs}
    # the exemplar is the family's sibling: its problem, not the lesson's own
    def flat(s: str) -> str:  # the cut shows the problem NFKC-normalized
        return "".join(unicodedata.normalize("NFKC", s).split())

    assert "<exemplar_problem>" in block and flat(CASES[want[1:]].problem)[:12] in flat(block)
    assert flat(case.problem)[:12] not in flat(block) and want not in block
    assert [p["id"] for p in on.meta["exemplars"]["picks"]["stanza"]] == [want]
    assert on.meta["exemplars"]["picks"]["fig"] == on.meta["exemplars"]["picks"]["outline"] == []
    assert (on.folder / "script.bs").read_bytes() == (off.folder / "script.bs").read_bytes()


@pytest.mark.parametrize("cid", sorted(FAMILIES))
def test_all_mode_on_each_family(tmp_path, toolchain, monkeypatch, pack, cid):
    case, want = CASES[cid], FAMILIES[cid]
    off = run(tmp_path / "off", toolchain, monkeypatch, case=case, task=True)
    on = run(tmp_path / "on", toolchain, monkeypatch, mode="all", pack=pack, case=case, task=True)
    assert on.final.status == "ready", on.final.message
    rec = on.meta["exemplars"]
    assert rec["mode"] == "all" and rec["state"] == "used"
    assert [p["id"] for s in ("fig", "outline", "stanza") for p in rec["picks"][s]] == [want] * 3
    for step, tail, head in (("fig", "\n\n请写出这道题的 lesson、use 和 fig 块。", "下面是同类题的模型层。"),
                             ("scheme", "\n\n<model_layer>", "下面是同类题的分段。")):
        (mine,), (theirs,) = on.of(step), off.of(step)
        assert mine.system == theirs.system and len(mine.messages) == len(theirs.messages)
        text, base = mine.messages[0].content, theirs.messages[0].content
        before, _, after = base.partition(tail)
        assert text.startswith(f"{before}\n\n{OPEN}") and text.endswith(f"</exemplars>{tail}{after}"), step
        assert text.count(OPEN) == 1 and head in text, step
    assert all(r.messages[0].content.startswith(OPEN) for r in on.of(*PREFIXED))
    for step in ("analyze", "dual", "review"):
        assert on.dumps(step) == off.dumps(step), step
        assert not any(OPEN in m.content for r in on.of(step) for m in r.messages), step
    assert Counter(on.scenario.log) == Counter(off.scenario.log)


# ---------------------------------------------------------------- §10.6 item 2: every scripted scenario


@pytest.mark.parametrize("name", v05.NAMES)
def test_every_scenario_in_stanza_mode(tmp_path, toolchain, monkeypatch, pack, name):
    """Repairs, fallbacks to the general tier, a second reading that differs, ``!unsupported``: when the lesson used
    an exemplar every stanza / qa request (repairs too) carries the one block first and nothing else changes; when it
    did not, every request is the off run's."""
    off = prep_scenario(tmp_path / "off", toolchain, monkeypatch, name)
    on = prep_scenario(tmp_path / "on", toolchain, monkeypatch, name, mode="stanza", pack=pack)
    rec = on.meta["exemplars"]
    if rec["state"] == "used":
        assert_stanza_injection(on, off, name)
        repairs = [r for r in on.of("stanza") if len(r.messages) > 1]
        assert all(r.messages[0].content.startswith(OPEN) for r in repairs)
    else:
        assert rec["state"] == "none" and on.dumps() == off.dumps(), name
        assert not any(OPEN in m.content for r in on.reqs for m in r.messages)
    assert on.final.status == off.final.status
    assert (on.folder / "script.bs").exists() == (off.folder / "script.bs").exists()
    if (off.folder / "script.bs").exists():
        assert (on.folder / "script.bs").read_bytes() == (off.folder / "script.bs").read_bytes()
    assert (rec["state"] == "used") == (name in USED), (name, rec["state"])


# ---------------------------------------------------------------- §10.6 item 3: keys on g04 and g07


class CaseBench(Bench):
    """``Bench`` for another evaluation case (``Bench`` itself is g01's)."""

    def __init__(self, tmp_path: Path, toolchain, pack: Path, case, *, marks=None) -> None:
        self.case = case
        self.store = LessonStore(tmp_path / "lessons")
        self.store.dir.mkdir(parents=True, exist_ok=True)
        self.sc = v05.from_case(case)
        self.chat = FakeChat(self.sc.chat)
        deps = make_deps(self.store.dir, self.sc, toolchain, engine="harness", chat=self.chat, speeds=(), task=True)
        self.deps = dataclasses.replace(deps, exemplars=FolderExemplars(pack, recompile=False, marks=marks))
        self.runner = PrepRunner(self.store, lambda: self.deps, speeds=())
        self.jobs: list[dict] = []
        self.runner.on_start(lambda lid: self.jobs.append(json.loads((self.store.dir / lid / JOB_FILE).read_text())))

    def request(self, lesson_id: str = "lx", *, force: bool = False, text: str | None = None) -> str:
        return super().request(lesson_id, force=force, text=text or self.case.problem)

    def base(self, text: str | None = None) -> str:
        return super().base(text or self.case.problem)


@pytest.fixture
def own_pack(tmp_path, pack) -> Path:
    """A copy of the pack this test may change."""
    dst = tmp_path / "pack"
    shutil.copytree(pack, dst)
    return dst


@pytest.mark.parametrize("cid, more", [("g04", "g06"), ("g07", "g09")])
def test_keys_on_other_families(tmp_path, toolchain, own_pack, monkeypatch, cid, more):
    monkeypatch.setenv(ENV, "stanza")
    monkeypatch.setenv("LT_PREP_REVIEW", "off")
    case, want = CASES[cid], FAMILIES[cid]
    b = CaseBench(tmp_path, toolchain, own_pack, case)
    assert b.request() == "started" and b.store.get("lx").status == "ready"
    base = b.base()
    assert b.jobs[0]["key"] == base
    picks = pl.exemplar_picks(b.meta()["exemplars"])
    assert [p[:2] for p in picks] == [["stanza", want]]
    final = lesson_key(b.deps.model, text=case.problem, material_sha=None, engine="harness", exemplars=picks)
    assert final != base and b.cache() == {"key": final, "exemplars": {"picks": picks}}
    assert stored_key(b.store.dir / "lx", b.deps.model, case.problem, None, "harness") == final
    # the same input twice: the same picks and key (a second lesson, then force)
    assert b.request("ly") == "started" and b.cache("ly") == b.cache()
    assert b.request(force=True) == "started" and b.cache()["key"] == final
    calls = len(b.chat.calls)

    def no(*a, **kw):
        raise AssertionError("a lookup retrieved")

    # a lookup never retrieves: another lesson joins, the exemplar is banned, the switch is turned off
    with monkeypatch.context() as m:
        m.setattr(rt, "first_stage", no)
        assert b.request() == "cached"
        write_pack(own_pack, f"l{more}", more, el.default_toolchain())
        b.deps = dataclasses.replace(b.deps, exemplars=FolderExemplars(own_pack, recompile=False,
                                                                        marks={want: "ban"}))
        assert b.request() == "cached"
        m.setenv(ENV, "off")
        assert b.request() == "cached"
    assert len(b.chat.calls) == calls and b.cache()["key"] == final
    # another exemplar prompt: a miss (prepared again, here without exemplars)
    other = tmp_path / "prompts"
    other.mkdir()
    shutil.copy(rt.HERE / "exemplar.v1.md", other / "exemplar.v1.md")
    with open(other / "exemplar.v1.md", "a", encoding="utf-8") as f:
        f.write("\n（改过的说明）\n")
    monkeypatch.setattr(rt, "HERE", other)
    monkeypatch.setenv(ENV, "off")
    assert b.request() == "started" and len(b.chat.calls) > calls
    assert b.cache() == {"key": base}


# ---------------------------------------------------------------- §10.6 item 4: eval_run


def _eval_tool():
    name = "_lt_eval_run"  # the name fixtures/eval/general/test_eval_run.py loads it under
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "fixtures" / "tools" / "eval_run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def eval_pack(tmp_path_factory) -> Path:
    """Every evaluation case as a prepared lesson (``l<case>``): each case's own is excluded (same problem)."""
    root = tmp_path_factory.mktemp("eval-pack")
    tc = el.default_toolchain()
    for cid in sorted(CASES):
        write_pack(root, f"l{cid}", cid, tc)
    return root


def recorded_bodies(monkeypatch) -> list[tuple[str, str, list]]:
    """(case problem, step, messages) of every request ``provider_mock`` answers during ``eval_run --mock``."""
    seen: list[tuple[str, str, list]] = []
    real = v05.from_case

    def from_case(case, *a, **kw):
        sc = real(case, *a, **kw)
        reply = sc.reply

        def rec(body):
            system, msgs = v05.split_body(body)
            seen.append((case.id, v05.classify(system, msgs), msgs))
            return reply(body)

        sc.reply = rec  # type: ignore[method-assign]
        return sc

    monkeypatch.setattr(v05, "from_case", from_case)
    return seen


def test_eval_run_with_an_exemplar_folder(tmp_path, eval_pack, monkeypatch):
    ER = _eval_tool()
    seen = recorded_bodies(monkeypatch)
    out = tmp_path / "ex.json"
    code = ER.main(["--mock", "--json", "--out", str(out), "--engine", "harness", "--exemplars", str(eval_pack)])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert code == 0 and ENV not in os.environ  # the switch was set only while the run lasted
    assert data["exemplars"] == {"mode": "stanza", "pack": eval_pack.name}
    s = data["summary"]
    assert s["cases"] == 12 and s["ready"] == 12 and s["passed"] == 12 and s["live_ok"] == 12
    used = {c["id"]: c for c in data["cases"] if c["exemplars"].get("state") == "used"}
    assert set(used) == {c for c in CASES if c != "g09"}  # g09 reaches no lesson (§3.3 threshold)
    assert s["exemplars_used"] == len(used)
    for c in data["cases"]:
        assert c["status"] == "ready" and c["passed"], c["id"]
        assert c["exemplars"]["mode"] == "stanza" and set(c["exemplars"]) >= {"state", "picks", "candidates"}
        assert c["unit_first_pass"]["rate"] == 1.0, c["id"]
        assert (c["copy_ratio"] is not None) == (c["id"] in used), c["id"]
        ids = [p["id"] for p in c["exemplars"]["picks"]["stanza"]]
        assert f"l{c['id']}" not in ids  # never its own
    assert used["g01"]["exemplars"]["picks"]["stanza"][0]["id"] == "lg02"
    assert used["g04"]["exemplars"]["picks"]["stanza"][0]["id"] == "lg05"
    assert used["g07"]["exemplars"]["picks"]["stanza"][0]["id"] == "lg08"
    # over the wire: the block opens every stanza / qa request of a lesson that used one, and no other request
    steps = Counter(step for _, step, _ in seen)
    assert steps["live"] == 12 and steps["stanza"] and steps["qa"]
    for cid, step, msgs in seen:
        first = next((t for role, t in msgs if role == "user"), "")
        if step in PREFIXED and cid in used:
            assert first.startswith(OPEN) and first.count(OPEN) == 1, (cid, step)
        else:
            assert not any(OPEN in t for _, t in msgs), (cid, step)


def test_eval_run_replays_upstream_with_exemplars(tmp_path, eval_pack, monkeypatch):
    ER = _eval_tool()
    cache = tmp_path / "answers"
    base = ("--case", "g01", "--case", "g04", "--case", "g07", "--engine", "harness", "--no-live",
            "--exemplars", str(eval_pack), "--answer-cache", str(cache))

    def go(name: str, *flags: str) -> dict:
        out = tmp_path / f"{name}.json"
        assert ER.main(["--mock", "--json", "--out", str(out), *base, *flags]) == 0
        return json.loads(out.read_text(encoding="utf-8"))

    first = go("r0")
    second = go("r1", "--replay-steps", ",".join(UPSTREAM))
    assert second["answer_cache"] == {"replay_steps": sorted(UPSTREAM)}
    for a, c in zip(first["cases"], second["cases"]):
        assert c["status"] == "ready" and c["passed"], c["id"]
        for step in UPSTREAM:  # 0 provider calls upstream
            assert c["calls"][step] >= 1 and c["cache_hits"].get(step) == c["calls"][step], (c["id"], step)
        assert c["calls"]["stanza"] > 0 and "stanza" not in c["cache_hits"] and "qa" not in c["cache_hits"]
        # the same picks as the first run (retrieval is deterministic; the upstream answers are the same)
        assert c["exemplars"]["state"] == "used" and c["exemplars"]["picks"] == a["exemplars"]["picks"], c["id"]

