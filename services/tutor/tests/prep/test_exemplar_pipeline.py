"""WP12-5: exemplar lessons in the prep pipeline (docs/V12-ARCH.md §6.3, §7.4, §8, §10.6 item 2, §11.2 WP12-5).

Everything runs on mocks: the scripted scenario of evaluation case g01 behind ``FakeHub`` / ``FakeChat``, a folder of
lesson packages (``FolderExemplars``) cut from the evaluation scripts of g02 (g01's sibling: an exemplar) and g04
(another chapter: below the threshold). The compiler and kernel are the real ones. Every model request is recorded
as the pipeline sent it (``ModelRequest``, with its step) and as the provider got it (``ChatRequest``, with
``cache_prefix``).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections import Counter
from pathlib import Path

import pytest

from tutor.modelport.provider import ProviderModel, estimate_tokens, step_of
from tutor.prep import config, generate, stream
from tutor.prep.exemplars import FolderExemplars
from tutor.prep.exemplars import eligible as el
from tutor.prep.harness import pipeline as hp
from tutor.prep.harness import stanza as st
from tutor.prep.harness.cache import StepCache
from tutor.prep.pipeline import lesson_key, prepare
from tutor.prep.toolchain import load_toolchain
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat

from .test_exemplar_retrieve import CASES, write_pack
from .test_v06_stream import G01, make_deps

ENV = config.EXEMPLAR_ENV
OPEN = "<exemplars>"
PREFIXED = ("stanza", "qa")  # steps whose first user message is the shared prefix


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(scope="module")
def packs(tmp_path_factory):
    """``good``: g02 (g01's exemplar); ``blocked``: g04 (no shared topic, chapter or method word); ``empty``."""
    root = tmp_path_factory.mktemp("packs")
    tc = el.default_toolchain()
    for name, cid in (("good", "g02"), ("blocked", "g04")):
        (root / name).mkdir()
        write_pack(root / name, f"l{cid}", cid, tc)
    (root / "empty").mkdir()
    return root


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("LT_PREP_REVIEW", "off")
    monkeypatch.delenv("LT_PREP_ANALYZE", raising=False)
    monkeypatch.delenv("LT_PREP_BUDGET", raising=False)
    monkeypatch.delenv(ENV, raising=False)


@dataclasses.dataclass
class Prep:
    final: object
    folder: Path
    reqs: list  # ModelRequest, in the order sent
    chats: list  # ChatRequest, in the order the provider got them
    scenario: v05.Scenario
    deps: object

    @property
    def meta(self) -> dict:
        return json.loads((self.folder / "meta.json").read_text(encoding="utf-8"))

    def of(self, *steps: str) -> list:
        return [r for r in self.reqs if step_of(r) in steps]

    def dumps(self, *steps: str) -> list[str]:
        """The requests of ``steps`` (all when none) as JSON, sorted (the qa call runs beside the stanzas)."""
        return sorted(r.model_dump_json() for r in self.reqs if not steps or step_of(r) in steps)


def run(tmp_path: Path, toolchain, monkeypatch, *, mode: str | None = None, pack: Path | None = None,
        lesson_id: str = "lx", task: bool = False, step_cache=None, engine: str = "harness", case=G01,
        source=None) -> Prep:
    """One streamed g01 prep with ``LT_PREP_EXEMPLARS=mode`` (None: unset) and ``PrepDeps.exemplars`` over ``pack``."""
    if mode is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, mode)
    reqs: list = []
    complete, stream_ = ProviderModel.complete, ProviderModel.stream

    async def rec_complete(self, req):
        reqs.append(req)
        return await complete(self, req)

    def rec_stream(self, req):
        reqs.append(req)
        return stream_(self, req)

    monkeypatch.setattr(ProviderModel, "complete", rec_complete)
    monkeypatch.setattr(ProviderModel, "stream", rec_stream)
    sc = v05.from_case(case)
    chat = FakeChat(sc.chat)
    lessons = tmp_path / "lessons"
    lessons.mkdir(parents=True, exist_ok=True)
    deps = make_deps(lessons, sc, toolchain, engine=engine, task=task, chat=chat, speeds=(), step_cache=step_cache)
    if source is None and pack is not None:
        source = FolderExemplars(pack, recompile=False)
    deps = dataclasses.replace(deps, exemplars=source)
    final = asyncio.run(prepare(lesson_id, deps, text=case.problem))
    monkeypatch.setattr(ProviderModel, "complete", complete)
    monkeypatch.setattr(ProviderModel, "stream", stream_)
    return Prep(final, lessons / lesson_id, reqs, chat.calls, sc, deps)


def block_of(prep: Prep) -> str:
    first = prep.of("stanza")[0].messages[0].content
    assert first.startswith(OPEN)
    return first[:first.index("</exemplars>") + len("</exemplars>")]


# ---------------------------------------------------------------- the switch


@pytest.mark.parametrize("raw, want", [(None, "off"), ("", "off"), ("off", "off"), ("stanza", "stanza"),
                                       (" ALL ", "all"), ("yes", "off"), ("1", "off")])
def test_the_switch_defaults_to_off(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)
    assert config.exemplar_mode() == want
    assert config.exemplar_mode(raw) == want


def test_wiring_injects_the_library_index_only_when_on_and_the_library_exists(tmp_path, monkeypatch):
    from tutor.library.exemplars import LibraryExemplars
    from tutor.prep.wiring import library_exemplars

    settings = config.load_settings(data_dir=tmp_path)
    monkeypatch.setenv(ENV, "stanza")
    assert library_exemplars(settings) is None  # no library.db: never created here
    assert not (tmp_path / "library.db").exists()
    (tmp_path / "library.db").write_bytes(b"")
    got = library_exemplars(settings)
    assert isinstance(got, LibraryExemplars) and got.lessons_dir == settings.lessons_dir
    monkeypatch.setenv(ENV, "off")
    assert library_exemplars(settings) is None


# ---------------------------------------------------------------- §10.6 item 2: stanza mode


def test_stanza_mode_puts_one_block_first_in_every_stanza_and_qa_prefix(tmp_path, toolchain, monkeypatch, packs):
    monkeypatch.setenv("LT_PREP_REVIEW", "on")  # steps A and F run on the task model
    off = run(tmp_path / "off", toolchain, monkeypatch, task=True)
    on = run(tmp_path / "on", toolchain, monkeypatch, mode="stanza", pack=packs / "good", task=True)
    assert off.final.status == on.final.status == "ready", on.final.message
    assert on.meta["exemplars"]["state"] == "used"
    block = block_of(on)
    assert "lg02" not in block and G01.problem.strip() not in block  # ids are not in the text; the problem is not g01
    assert "等比数列" in block and "<exemplar_problem>" in block  # g02's problem (normalized) and script

    # every stanza / qa request (first drafts, repairs, qa) starts with the same block and the same prefix
    prefixed = on.of(*PREFIXED)
    assert {step_of(r) for r in prefixed} == {"stanza", "qa"}
    firsts = {r.messages[0].content for r in prefixed}
    assert len(firsts) == 1
    off_first = {r.messages[0].content for r in off.of(*PREFIXED)}
    assert firsts == {f"{block}\n\n{next(iter(off_first))}"}
    # the system prompts are byte for byte the off run's (stanza@v8, and qa@v6 sends the same)
    assert {r.system for r in prefixed} == {r.system for r in off.of(*PREFIXED)}
    # the provider gets the block inside the cached prefix
    marked = [c for c in on.chats if c.messages and c.messages[0].text.startswith(OPEN)]
    assert len(marked) == len(prefixed) and all(c.cache_prefix == 1 for c in marked)
    # the other requests (analyze, fig, scheme, dual) are the off run's, and none has a block
    others = sorted({step_of(r) for r in on.reqs} - set(PREFIXED))
    assert {"analyze", "fig", "scheme", "dual", "review"} <= set(others)
    assert on.dumps(*others) == off.dumps(*others)
    assert not any(OPEN in m.content for r in on.of(*others) for m in r.messages)
    # the scripted mock told every request the same way, and the lesson is the same
    assert Counter(on.scenario.log) == Counter(off.scenario.log)
    assert (on.folder / "script.bs").read_text() == (off.folder / "script.bs").read_text()


def test_all_mode_adds_the_fig_and_outline_blocks(tmp_path, toolchain, monkeypatch, packs):
    off = run(tmp_path / "off", toolchain, monkeypatch)
    on = run(tmp_path / "on", toolchain, monkeypatch, mode="all", pack=packs / "good")
    assert on.final.status == "ready", on.final.message
    rec = on.meta["exemplars"]
    assert rec["mode"] == "all" and [p["id"] for s in ("fig", "outline", "stanza") for p in rec["picks"][s]] == \
        ["lg02"] * 3
    for step, tail in (("fig", "\n\n请写出这道题的 lesson、use 和 fig 块。"), ("scheme", "\n\n<model_layer>")):
        mine, theirs = on.of(step)[0], off.of(step)[0]
        assert mine.system == theirs.system
        text, base = mine.messages[0].content, theirs.messages[0].content
        head, _, rest = base.partition(tail)
        assert text.startswith(f"{head}\n\n{OPEN}") and text.endswith(f"</exemplars>{tail}{rest}")
        assert text.count(OPEN) == 1
    assert "下面是同类题的模型层。" in on.of("fig")[0].messages[0].content
    assert "下面是同类题的分段。" in on.of("scheme")[0].messages[0].content
    assert all(r.messages[0].content.startswith(OPEN) for r in on.of(*PREFIXED))
    assert not any(OPEN in m.content for r in on.of("dual") for m in r.messages)
    assert Counter(on.scenario.log) == Counter(off.scenario.log)


def test_unit_keys_use_the_requests_prefix(tmp_path, toolchain, monkeypatch, packs):
    """``_unit_key`` builds the shared prefix with the same block as the requests: the last stanza's key (the scheme
    uncut) and the qa key see exactly the prefix the requests sent."""
    seen: list[tuple] = []
    key = StepCache.key

    def spy(step, *parts):
        seen.append((step, *parts))
        return key(step, *parts)

    monkeypatch.setattr(StepCache, "key", staticmethod(spy))
    on = run(tmp_path, toolchain, monkeypatch, mode="stanza", pack=packs / "good",
             step_cache=StepCache(tmp_path / "steps", 7))
    assert on.final.status == "ready", on.final.message
    block = block_of(on)
    sent = {r.messages[0].content for r in on.of(*PREFIXED)}
    assert len(sent) == 1
    prefix = next(iter(sent))
    stanza_keys = [s for s in seen if s[0] == "stanza"]
    qa_keys = [s for s in seen if s[0] == "qa"]
    assert stanza_keys and qa_keys
    # cache.key(step, prompt, label, settings, system, prefix, task)
    assert all(s[5].startswith(f"{block}\n\n") for s in stanza_keys)
    assert stanza_keys[-1][5] == prefix
    assert qa_keys[0][5] == prefix
    assert {s[4] for s in stanza_keys} == {r.system for r in on.of("stanza")}


# ---------------------------------------------------------------- §8: nothing changes without an exemplar


def test_off_no_source_empty_and_blocked_send_the_same_requests(tmp_path, toolchain, monkeypatch, packs):
    runs = {
        "unset": run(tmp_path / "a", toolchain, monkeypatch, pack=packs / "good"),
        "off": run(tmp_path / "b", toolchain, monkeypatch, mode="off", pack=packs / "good"),
        "no_source": run(tmp_path / "c", toolchain, monkeypatch, mode="stanza"),
        "empty": run(tmp_path / "d", toolchain, monkeypatch, mode="stanza", pack=packs / "empty"),
        "blocked": run(tmp_path / "e", toolchain, monkeypatch, mode="all", pack=packs / "blocked"),
    }
    base = runs["unset"]
    assert base.final.status == "ready"
    for name, r in runs.items():
        assert r.final.status == "ready", name
        assert r.dumps() == base.dumps(), name  # every request, byte for byte
        assert [c for c in r.chats] == [c for c in base.chats] or sorted(map(repr, r.chats)) == \
            sorted(map(repr, base.chats)), name
        assert not any(OPEN in m.content for q in r.reqs for m in q.messages), name
        assert (r.folder / "script.bs").read_bytes() == (base.folder / "script.bs").read_bytes(), name
        assert lesson_key(r.deps.model, text=G01.problem, material_sha=None, engine="harness") == \
            lesson_key(base.deps.model, text=G01.problem, material_sha=None, engine="harness")
    assert "exemplars" not in runs["unset"].meta and "exemplars" not in runs["off"].meta
    assert "exemplars" not in runs["no_source"].meta  # the switch on without a source is the switch off
    assert runs["empty"].meta["exemplars"]["state"] == "empty"
    blocked = runs["blocked"].meta["exemplars"]
    assert blocked["state"] == "none" and blocked["candidates"] == 0 and blocked["depth"] == 0
    assert blocked["picks"] == {"fig": [], "outline": [], "stanza": []}


def test_with_no_exemplar_the_requests_are_built_as_before():
    """The request builders with the new arguments at their defaults are the v1.1 formulas (byte for byte)."""
    from contracts import LessonScheme

    scheme = LessonScheme.model_validate_json(G01.scheme)
    plan = json.dumps(scheme.model_dump(mode="json"), ensure_ascii=False, indent=1)
    head, fig = "<problem>\n题\n</problem>", "fig W calc\n  let a = 1\n  ask s = a + 1"
    old = (f"{head}\n\n<model_layer>\n{generate.finish(fig, 'general', None).strip()}\n</model_layer>\n\n"
           f"<kernel_facts>\n{st.facts_table({})}\n</kernel_facts>\n\n<entities>\n{st.entity_list({})}\n</entities>\n\n"
           f"<scheme>\n{plan}\n</scheme>X")
    assert st.shared_prefix(head, fig, "general", {}, scheme, "X") == old
    assert st.shared_prefix(head, fig, "general", {}, scheme, "X", "") == old
    assert st.shared_prefix(head, fig, "general", {}, scheme, "X", "<exemplars>B</exemplars>") == \
        f"<exemplars>B</exemplars>\n\n{old}"
    assert generate.exemplar_part("") == ""
    assert generate.exemplar_part("<exemplars>B</exemplars>") == "\n\n<exemplars>B</exemplars>"


# ---------------------------------------------------------------- fallbacks, record, budget


def test_a_harness_crash_falls_back_to_legacy_without_exemplars(tmp_path, toolchain, monkeypatch, packs):
    async def crash(self):
        raise RuntimeError("bug")

    monkeypatch.setattr(hp.HarnessRun, "go", crash)
    r = run(tmp_path, toolchain, monkeypatch, mode="all", pack=packs / "good", engine="harness+fallback")
    assert r.final.status == "ready", r.final.message
    meta = r.meta
    assert meta["engine"] == "legacy" and "exemplars" not in meta
    legacy = [q for q in r.reqs if q.prompt and q.prompt.startswith("script@")]
    assert legacy and not any(OPEN in m.content for q in legacy for m in q.messages)


def test_a_retrieval_error_never_fails_the_prep(tmp_path, toolchain, monkeypatch):
    class Broken:
        def candidates(self, tier):
            raise OSError("index unreadable")

        def script(self, lesson_id):
            raise KeyError(lesson_id)

        def vet(self, lesson_id):
            raise KeyError(lesson_id)

    off = run(tmp_path / "off", toolchain, monkeypatch)
    r = run(tmp_path / "on", toolchain, monkeypatch, mode="stanza", source=Broken())
    assert r.final.status == "ready", r.final.message
    assert r.meta["exemplars"]["state"] == "error" and r.meta["exemplars"]["error"] == "OSError"
    assert r.dumps() == off.dumps()


def test_the_record_holds_ids_numbers_and_state_only(tmp_path, toolchain, monkeypatch, packs, caplog):
    caplog.set_level(logging.DEBUG)
    r = run(tmp_path, toolchain, monkeypatch, mode="stanza", pack=packs / "good")
    rec = r.meta["exemplars"]
    assert set(rec) == {"state", "mode", "retriever", "cut", "prompt", "index", "candidates", "depth", "picks"}
    assert rec["state"] == "used" and rec["mode"] == "stanza" and rec["depth"] == 1 and rec["candidates"] == 1
    (pick,) = rec["picks"]["stanza"]
    assert set(pick) == {"id", "sha", "score", "chars"} and pick["id"] == "lg02"
    assert isinstance(pick["score"], float) and isinstance(pick["chars"], int)
    meta = (r.folder / "meta.json").read_text(encoding="utf-8")
    g02 = CASES["g02"]
    said = [ln[2:].strip() for ln in g02.script.splitlines() if ln.startswith("> ") and len(ln) > 12]
    words = ["等比数列", *said[:5], "<exemplar"]
    logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for w in words:
        assert w not in meta and w not in logs, w
    assert "lg02" in logs  # the log line names the pick


def test_the_exemplar_tokens_count_against_the_budget(tmp_path, toolchain, monkeypatch, packs):
    off = run(tmp_path / "off", toolchain, monkeypatch)
    on = run(tmp_path / "on", toolchain, monkeypatch, mode="stanza", pack=packs / "good")
    used_off = off.meta["harness"]["budget"]["input_tokens"]
    used_on = on.meta["harness"]["budget"]["input_tokens"]
    n = len(on.of(*PREFIXED))
    extra = estimate_tokens(len(block_of(on)) + 2)
    assert used_on - used_off >= n * (extra - 1)
    # an input budget the off run fits in and the run with exemplars does not: what the latter had used when it asked
    # for its last stanza (the off run had used (n - 1) blocks less by then)
    rows = on.meta["calls"]
    assert rows[-1]["step"] == "stanza"
    cap = used_on - rows[-1]["input_tokens"]
    assert used_off - off.meta["calls"][-1]["input_tokens"] < cap
    monkeypatch.setenv("LT_PREP_BUDGET", f"input={cap}")
    fits = run(tmp_path / "off2", toolchain, monkeypatch)
    assert fits.final.status == "ready" and not any(w.startswith("prep_tail") for w in fits.final.lesson.warnings)
    over = run(tmp_path / "on2", toolchain, monkeypatch, mode="stanza", pack=packs / "good")
    assert over.final.status == "ready" and any(w.startswith("prep_tail") for w in over.final.lesson.warnings)
    assert over.meta["harness"]["budget"]["spent"] == "input"


def test_a_lesson_is_never_its_own_exemplar(tmp_path, toolchain, monkeypatch, packs):
    """``force`` re-prep: the lesson being prepared is excluded by id (and by problem key)."""
    r = run(tmp_path, toolchain, monkeypatch, mode="stanza", pack=packs / "good", lesson_id="lg02",
            case=CASES["g02"])
    assert r.final.status == "ready"
    assert r.meta["exemplars"]["state"] in ("none", "empty")
    assert not any(OPEN in m.content for q in r.reqs for m in q.messages)


def test_the_outcome_record_comes_from_the_last_writer(tmp_path, toolchain, monkeypatch, packs):
    """``ExemplarUse.stanza_block`` replaces the pick of a writer built earlier (the head start dropped after a
    second reading that repaired the model layer) and gives none to a writer without a scheme."""
    src = FolderExemplars(packs / "good", recompile=False)
    use = hp.ExemplarUse(src, "stanza")
    use.start(G01.problem, None)
    fig_src = CASES["g01"].script.split("\nstanza ", 1)[0]
    assert use.stanza_block("general", fig_src).startswith(OPEN) and use.stanza is not None
    assert use.stanza_block("general", None) == "" and use.stanza is None
    assert use.stanza_block("exact", fig_src) == "" and use.record()["state"] == "none"
    assert stream.Outcome.__dataclass_fields__["exemplars"].default is None
