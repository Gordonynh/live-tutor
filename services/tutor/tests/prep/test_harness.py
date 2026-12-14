"""Prep harness, phase 1 (docs/PREP-HARNESS.md §3, §6, §9): a lesson written stanza by stanza behind the same player
contract. The streaming scenarios of ``test_v06_stream.py`` run again with ``engine="harness"``: what a page sees
(stanza order, polls with their stanza, prep_tail, script_error, one-piece general tier) must not change; what changes
is the requests (one per stanza, a qa request, small repairs, a shared prefix) and the budget."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from contracts import LessonScheme, SchemePoll

from tutor.prep import stream
from tutor.prep.prompts import GENERAL_LAYER, prompt
from tutor.prep.harness import BudgetSpent, BudgetedModel, HarnessRun, Meter, PrepBudget
from tutor.prep.harness import stanza as st
from tutor.prep.harness.retry import UnitFailed, UnitRetryManager
from tutor.prep.toolchain import load_toolchain
from tutor.providers.base import ProviderError
from tutor.testing import scenarios_v05 as v05
from tutor.testing import scenarios_v06 as v06
from tutor.testing.fakes import FakeChat

from .test_v06_stream import BAD_B1, BAD_B4, Run, scenario_with

H = {"engine": "harness"}


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


def _meta(run: Run) -> dict:
    return json.loads((run.folder / "meta.json").read_text())


def test_stanzas_come_one_request_each_with_their_polls(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    for k in range(len(run.events)):
        lesson = run.pushed(k)
        assert [p.id for p in lesson.polls] == ([] if k < 2 else ["k1"])  # k1 comes in the same event as b2
        if k:
            assert lesson.model_dump(mode="json")["stanzas"][:k] == run.pushed(k - 1).model_dump(mode="json")["stanzas"]
    assert v06.verify_polls(sc, run.final) == []
    assert dict(sc.calls) == {"fig": 1, "scheme": 1, "dual": 1, "stanza": 6, "qa": 1}  # no whole-lesson request
    assert [q.id for q in run.final.lesson.qas] == ["q1", "_fallback", "_filler"]
    meta = _meta(run)
    assert meta["engine"] == "harness" and meta["prompts"]["stanza"] == "stanza@v8" and meta["prompts"]["qa"] == "qa@v6"
    assert [(r["step"], r["unit"]) for r in meta["calls"] if r["step"] == "stanza"] == \
        [("stanza", f"b{i}") for i in range(1, 7)]
    assert all(u["status"] == "done" and u["calls"] == 1 for u in meta["harness"]["units"])
    assert meta["harness"]["budget"]["calls"] == 10 and meta["harness"]["budget"]["spent"] is None


def test_the_shared_prefix_is_byte_identical_and_marked_for_caching(tmp_path, toolchain):
    sc = v06.scenario("poll_leak_then_fix")  # b2 needs one repair
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready"
    kinds = [(v05.classify(c.system, c.messages), v05.is_repair([(m.role, m.text) for m in c.messages]), c) for c in chat.calls]
    stanzas = [c for k, _, c in kinds if k == "stanza"]
    qa = next(c for k, _, c in kinds if k == "qa")
    assert len({c.system for c in stanzas}) == 1 and all(c.cache_prefix == 1 for c in stanzas + [qa])
    assert len({c.messages[0].text for c in stanzas + [qa]}) == 1  # part 2: problem, model layer, facts, scheme
    (repair,) = [c for k, rep, c in kinds if k == "stanza" and rep]
    assert sc.repairs["stanza"] == 1 and "stanza b2" in repair.messages[1].text
    draft, fix = repair.messages[2].text, repair.messages[3].text
    assert draft.startswith("stanza b2") and "stanza b1" not in draft and "stanza b3" not in draft
    assert "stanza b1" not in fix and "qa _fallback" not in fix  # only this stanza, never the lesson so far
    assert [p.id for p in run.pushed(run.ids.index("b2")).polls] == ["k1"]


def test_qa_sends_the_stanza_system_and_prefix_byte_for_byte_and_its_task_after_them(tmp_path, toolchain, monkeypatch):
    """§11 item 32: qa@v6 reads the cache entry the stanza requests write. Its system prompt and first user message are
    the stanza request's, byte for byte, with the cache breakpoints on them; its own instructions come after. On the
    wire (Anthropic blocks) the cached part of the qa request is the cached part of a stanza request."""
    from tutor.prep.harness import qa as qa_mod
    from tutor.prep.prompts import MARKERS
    from tutor.providers.anthropic import EPHEMERAL, convert_messages

    monkeypatch.delenv("LT_PREP_QA_SHARED", raising=False)
    sc = v06.scenario("series_poll")
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready" and sc.calls["qa"] == 1 and sc.calls["stanza"] == 6
    kinds = [(v05.classify(c.system, c.messages), c) for c in chat.calls]
    stanzas = [c for k, c in kinds if k == "stanza"]
    (qa,) = [c for k, c in kinds if k == "qa"]
    assert v05.classify(qa.system) == "stanza"  # the system prompt alone no longer tells qa apart
    assert all(qa.system == c.system for c in stanzas) and qa.cache_prefix == 1
    assert all(qa.messages[0].text == c.messages[0].text for c in stanzas)
    assert len(qa.messages) == 2 and qa.messages[1].text == qa_mod.qa_task() == prompt("qa").render()
    assert MARKERS["qa"] in qa.messages[1].text and MARKERS["qa"] not in qa.system
    assert "qa _fallback" in qa.messages[1].text and qa.messages[1].text.rstrip().endswith("不要写 stanza 和 poll。")
    wire_qa, wire_b1 = convert_messages(qa.messages, qa.cache_prefix), convert_messages(stanzas[0].messages, 1)
    assert wire_qa[0]["content"][0] == wire_b1[0]["content"][0]  # the first block with its breakpoint
    assert wire_qa[0]["content"][0]["cache_control"] == EPHEMERAL and "cache_control" not in wire_qa[0]["content"][1]
    meta = _meta(run)
    assert meta["prompts"]["qa"] == "qa@v6" and [r["prompt"] for r in meta["calls"] if r["step"] == "qa"] == ["qa@v6"]


def test_qa_switched_off_is_the_qa_v5_layout(tmp_path, toolchain, monkeypatch):
    """``LT_PREP_QA_SHARED=off``: qa@v5 as the system prompt, the shared prefix, ``QA_TASK``; the lesson is the same."""
    from tutor.prep.harness import qa as qa_mod

    monkeypatch.setenv("LT_PREP_QA_SHARED", "off")
    sc = v06.scenario("series_poll")
    chat = FakeChat(sc.chat)
    off = Run(tmp_path / "off", sc, toolchain, chat=chat, **H)
    (qa,) = [c for c in chat.calls if v05.classify(c.system, c.messages) == "qa"]
    stanza = next(c for c in chat.calls if v05.classify(c.system, c.messages) == "stanza")
    assert qa.system != stanza.system and v05.classify(qa.system) == "qa" and qa.messages[1].text == qa_mod.QA_TASK
    assert qa.messages[0].text == stanza.messages[0].text and _meta(off)["prompts"]["qa"] == "qa@v5"
    monkeypatch.delenv("LT_PREP_QA_SHARED")
    on = Run(tmp_path / "on", v06.scenario("series_poll"), toolchain, **H)
    assert (on.folder / "script.bs").read_text() == (off.folder / "script.bs").read_text()
    assert qa_mod.shared({}) and not any(qa_mod.shared({"LT_PREP_QA_SHARED": v}) for v in ("off", "0", " No "))


@pytest.mark.parametrize("name",["choice_poll", "poll_late_then_fix", "poll_dual_differ", "rewrites"])
def test_the_poll_scenarios_end_as_with_the_legacy_writer(tmp_path, toolchain, name):
    legacy = Run(tmp_path / "legacy", v06.scenario(name), toolchain)
    sc = v06.scenario(name)
    run = Run(tmp_path / "harness", sc, toolchain, **H)
    assert run.final.status == legacy.final.status == "ready" and v06.verify_polls(sc, run.final) == []
    assert run.ids == legacy.ids
    assert [p.id for p in run.final.lesson.polls] == [p.id for p in legacy.final.lesson.polls]
    codes = lambda r: sorted(w.split(":", 1)[0] for w in r.final.lesson.warnings)  # noqa: E731
    assert codes(run) == codes(legacy)


def test_a_stanza_that_cannot_be_fixed_gets_one_fresh_draft_then_the_lesson_stops(tmp_path, toolchain):
    sc = scenario_with(BAD_B4)  # b4 says S_10 = 154 in every answer
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", stream.CLOSING_ID]
    final = run.final.lesson
    assert any(w.startswith("prep_tail") and "b4" in w and "b3" in w and "重写一次" in w for w in final.warnings)
    assert [n.code for n in run.notices] == ["prep_tail"]
    assert not any("154" in e[2] for e in run.events)
    meta = _meta(run)
    b4 = next(u for u in meta["harness"]["units"] if u["id"] == "b4")
    assert (b4["status"], b4["calls"], b4["repairs"], b4["fresh"], b4["stop"]) == \
        ("failed", 1 + stream.UNIT_FIXES + 1, stream.UNIT_FIXES, True, "check")
    assert meta["stream"]["stopped"] == "b4" and meta["stream"]["stanzas"][-1] == stream.CLOSING_ID
    assert meta["stream"]["closing_answer"]  # §11 item 28: the closing states the answer b4 would have given
    assert run.final.lesson.stanzas[-1].utts[0].say == stream.CLOSING_ANSWER.format(answer="一百五十五")
    assert sc.calls["stanza"] == 3 + 1 + stream.UNIT_FIXES + 1  # b1–b3, then b4: draft, repairs, fresh draft


def test_nothing_after_b0_passes_is_a_script_error(tmp_path, toolchain):
    run = Run(tmp_path, scenario_with(BAD_B1), toolchain, delay=0.2, **H)
    assert (run.final.status, run.final.reason) == ("failed", "script_error")
    assert run.ids == ["b0"] and not (run.folder / "lesson.json").is_file()


# ---------------------------------------------------------------- phase 5: the general tier without a model layer


def _streamed_unchanged(run: Run) -> None:
    """Every push carries the stanzas pushed before it unchanged, and the final lesson carries them all unchanged."""
    for k in range(1, len(run.events)):
        assert run.pushed(k).model_dump(mode="json")["stanzas"][:k] == run.pushed(k - 1).model_dump(mode="json")["stanzas"]
    last = run.pushed(len(run.events) - 1).model_dump(mode="json")["stanzas"]
    assert run.final.lesson.model_dump(mode="json")["stanzas"] == last


def test_unsupported_asks_for_a_general_layer_reads_it_twice_then_writes_stanza_by_stanza(tmp_path, toolchain):
    sc = v05.scenario("unsupported")  # fig: !unsupported, then g01's calc; scheme: factless, then g01's; dual: a10 = 29
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready" and run.final.tier == "general"
    assert run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]  # one push per stanza, not one piece
    _streamed_unchanged(run)
    assert sc.calls["fig"] == 2 and sc.repairs["fig"] == 0 and sc.calls["script"] == 0
    assert sc.calls["stanza"] == 6 and sc.calls["qa"] == 1 and sc.calls["dual"] == 1
    steps = [step for step, _ in sc.log]
    assert steps.index("scheme") < steps.index("dual") < steps.index("stanza")  # read twice after C, before D
    layer = [c for c in chat.calls if v05.classify(c.system) == "fig"][1]
    assert layer.messages[-1].text.endswith(GENERAL_LAYER)
    meta = _meta(run)
    assert meta["fallback_from"] == "unsupported" and meta["dual"] == "agree" and meta["engine"] == "harness"
    assert meta["harness"]["general"] == {"from": "unsupported", "layer": "calc", "layer_attempts": 1, "path": "stanzas"}
    assert "one_piece" not in meta["harness"] and len(meta["harness"]["units"]) == 6
    assert [r["unit"] for r in meta["calls"] if r["step"] == "fig"] == [None, "general"]


def test_a_template_that_kept_failing_gets_the_general_layer_too(tmp_path, toolchain):
    sc = v05.scenario("fig_fail")  # four broken templates, then g01's calc
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    assert sc.calls["fig"] == 5 and sc.calls["script"] == 0 and sc.calls["stanza"] == 6
    meta = _meta(run)
    assert meta["fallback_from"] == "fig_failed" and meta["dual"] == "agree"
    assert meta["harness"]["general"]["layer"] == "calc"
    assert any(w.startswith("fig_fallback") for w in run.final.lesson.warnings)


def test_a_second_reading_that_differs_marks_the_answer_before_any_stanza_is_pushed(tmp_path, toolchain):
    sc = v05.scenario("unsupported_differ")  # the dual misreads the problem (goal 59048)
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids[1:] == ["b1", "b2", "b3", "b4", "b5", "b6"]
    _streamed_unchanged(run)  # legacy marked the answer only after the whole script: here the pushes already have it
    assert _meta(run)["dual"] == "differ" and sc.calls["script"] == 0
    first = run.pushed(run.ids.index("b3")).model_dump(mode="json")
    b3 = next(s for s in first["stanzas"] if s["id"] == "b3")
    assert any(u.get("vet") == "open" for u in b3["utts"] if "第十项" in u.get("say", ""))  # a10 open when pushed


def _literal(script: str) -> str:
    """g01's script without its calc block and with every slot said and written as a number (no model layer)."""
    head, _, rest = script.partition("fig W calc")
    rest = rest[rest.index("stanza b1"):]
    return (head + rest).replace("{=W.a10}", "二十九").replace("{=W.s10}", "一百五十五")


def test_no_general_layer_either_writes_the_stanzas_without_a_calc(tmp_path, toolchain):
    case = v05.g01()
    answers = dict(v05.case_answers(case))
    answers.update(fig=(v05.UNSUPPORTED,), scheme=(v05.factless(case.scheme),), script=(_literal(case.script),))
    sc = v05.Scenario("no_layer", case.problem, answers)
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    _streamed_unchanged(run)
    assert sc.calls["fig"] == 2 and sc.calls["dual"] == 0 and sc.calls["script"] == 0  # nothing to read twice
    assert not [f for f in run.final.lesson.figs.values() if f.kind == "calc"]
    meta = _meta(run)
    assert meta["harness"]["general"] == {"from": "unsupported", "layer": "none", "layer_attempts": 1, "why": "unsupported",
                                          "path": "stanzas"}
    assert meta["fallback_from"] == "unsupported" and meta["dual"] is None


def test_no_layer_and_no_scheme_is_written_in_one_piece_as_before(tmp_path, toolchain):
    case = v05.g01()
    answers = dict(v05.case_answers(case))
    answers.update(fig=(v05.UNSUPPORTED,), scheme=("这不是 JSON",), dual=(v05.DUAL_A10,))
    sc = v05.Scenario("no_layer_no_scheme", case.problem, answers)
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids[1:] == [s.id for s in run.final.lesson.stanzas[1:]]
    assert sc.calls["script"] == 1 and sc.calls["stanza"] == 0 and sc.calls["scheme"] == 3  # scheme asked once only
    meta = _meta(run)
    assert meta["harness"]["one_piece"] is True and meta["harness"]["general"]["one_piece_why"] == "scheme_dropped"
    assert meta["dual"] == "agree"  # the calc came with the script: the late reading, as before


def test_a_crash_on_the_new_path_writes_the_lesson_in_one_piece(tmp_path, toolchain, monkeypatch):
    from tutor.prep.harness import general

    def boom(*a, **kw):
        raise RuntimeError("bug")

    monkeypatch.setattr(general, "layer_request", boom)
    sc = v05.scenario("unsupported")
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids[1:] == [s.id for s in run.final.lesson.stanzas[1:]]
    assert sc.calls["script"] == 1 and sc.calls["stanza"] == 0
    meta = _meta(run)
    assert meta["harness"]["one_piece"] is True and meta["harness"]["general"]["one_piece_why"] == "crash"
    assert meta["fallback_from"] == "unsupported" and meta["dual"] == "agree"


def test_the_legacy_engine_still_writes_the_general_tier_without_a_layer_in_one_piece(tmp_path, toolchain):
    sc = v05.scenario("unsupported")
    run = Run(tmp_path, sc, toolchain)
    assert run.final.status == "ready" and sc.calls["fig"] == 1 and sc.calls["script"] == 1
    assert sc.calls["stanza"] == 0 and v05.verify(sc, run.final, _meta(run)) == []


def test_the_budget_stops_new_requests_and_keeps_what_was_pushed(tmp_path, toolchain, monkeypatch):
    monkeypatch.setenv("LT_PREP_BUDGET", "calls=6")  # fig, scheme, dual, qa, b1, b2: nothing more
    sc = v06.scenario("series_poll")
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids[-1] == stream.CLOSING_ID and "b1" in run.ids
    assert sum(sc.calls.values()) <= 6
    meta = _meta(run)
    assert meta["harness"]["budget"]["spent"] == "calls"
    assert any(w.startswith("prep_tail") and "预算" in w for w in run.final.lesson.warnings)


def test_harness_fallback_runs_the_legacy_writer_after_a_crash(tmp_path, toolchain, monkeypatch):
    async def boom(self):
        raise RuntimeError("bug")

    monkeypatch.setattr(HarnessRun, "go", boom)
    run = Run(tmp_path / "fb", v06.scenario("series_poll"), toolchain, engine="harness+fallback")
    assert run.final.status == "ready" and _meta(run)["engine"] == "legacy"
    plain = Run(tmp_path / "plain", v06.scenario("series_poll"), toolchain, **H)
    assert (plain.final.status, plain.final.reason) == ("failed", "internal_error")


def test_a_truncated_stanza_gets_a_fresh_draft(tmp_path, toolchain):
    sc = v06.scenario("series_poll")
    cut = {"done": False}

    def reply(req):
        system, msgs = req.system, [(m.role, m.text) for m in req.messages]
        if v05.classify(system) == "stanza" and "请只写 stanza b3" in msgs[-1][1] and not cut["done"]:
            cut["done"] = True
            raise ProviderError("truncated", "回答被截断")
        return sc.chat(req)

    run = Run(tmp_path, sc, toolchain, chat=FakeChat(reply), **H)
    assert run.final.status == "ready" and run.ids == ["b0", "b1", "b2", "b3", "b4", "b5", "b6"]
    b3 = next(u for u in _meta(run)["harness"]["units"] if u["id"] == "b3")
    assert b3["fresh"] and b3["status"] == "done"


def test_nothing_of_the_problem_or_the_answer_is_logged(tmp_path, toolchain, caplog):
    caplog.set_level(logging.DEBUG)
    Run(tmp_path, scenario_with(BAD_B4), toolchain, **H)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "等差数列" not in text and "S_{10}" not in text and "154" not in text


# ---------------------------------------------------------------- units


def test_board_shows_live_blocks_formulas_and_every_tag_taken():
    units = ["stanza b1 x\n> a\n@1 eq #c1 := a=1\n@1 jot derive #j1 := 文字", "stanza b2 y\n@1 wipe #j1\n@1 eq #c2 := b=2",
             "stanza b3 z\n@0 page\n> c\n@1 eq #c3 := c=3\n@1 swap #c3 := c=4\npoll k1 after=b3 open expect={=W.x}\n"
             "> 问\n= 揭晓\n@1 eq #p1 := x=5"]
    b = st.board_state(units[:2])
    assert list(b.live) == ["c1", "c2"] and b.used == ["c1", "j1", "c2"]
    b = st.board_state(units)
    assert b.live == {"c3": ("eq", "c=4")} and b.used == ["c1", "j1", "c2", "c3", "p1"] and b.polls == ["k1"]
    assert ("b3", "x=5") not in b.written  # a poll's blocks show only when it is asked
    text = st.board(units)
    assert "#c3（eq）c=4" in text and "b1: a=1" in text
    assert text.splitlines()[-1].endswith("#c1 #j1 #c2 #c3 #p1")  # stanza@v1 listed only #c3: reusing #j1 / #c1 failed
    assert "（没有）" in st.board([])


# rule-1 slips of a single stanza / qa request, each sent back to a repair round before normalize.py (§11 item 15)
SLIPS = (("@1 eq #c3 :=", "@1 eq #r1 :=", "1:tag_dup"),  # b4 reuses #r1, wiped in b2 (tags are unique in the lesson)
         ("> 化简以后，@1只留下结果。", "> 化简以后，只留下结果。", "1:cue_missing"),  # swap's @1 not in its sentence
         ("@1 jot conclusion := $a_{10}=29$，$S_{10}=155$",  # b6 wipes #c2, written before b5's page
          "@1 jot conclusion := $a_{10}=29$，$S_{10}=155$\n@1 wipe #c2", "1:tag_paged"),
         ("> 公差就是后一项减前一项的差，等差数列里每一对相邻项的差都等于它。",  # the qa reuses the stanzas' #c1
          "> 公差就是后一项减前一项的差，@1每一对相邻项的差都等于它。\n@1 jot derive #c1 := $d=a_{n+1}-a_n$", "1:tag_dup"),
         ("qa _filler", "qa _filler 等一下", "qa_shape:reserved"),  # a reserved branch with a trigger phrase
         ("qa _fallback\n> 这个问题我先记下来",  # an eq in a qa branch (the general tier's {{mode}} asks stanzas for eq)
          "qa q2 公差怎么算 | 怎么求公差\n> 用后一项减前一项，@1就是公差。\n@1 eq := d=a_2-a_1\n\n"
          "qa _fallback\n> 这个问题我先记下来", "qa_shape:verb"))
FIXED = ("tag_renamed", "cue_added", "wipe_dropped", "tag_renamed", "qa_reserved", "qa_eq_jot")


def _slips(which: range | list[int]) -> v05.Scenario:
    base = v06.scenario("rewrites")  # b2 wipes #r1, b5 turns the page
    script = base.answers["script"][0]
    for old, new, _ in (SLIPS[i] for i in which):
        assert script.count(old) == 1, old
        script = script.replace(old, new)
    return v05.Scenario("slips", base.problem, {**base.answers, "script": (script,)})


@pytest.mark.parametrize("k", range(len(SLIPS)))
def test_each_rule1_slip_cost_a_repair_and_is_now_fixed_in_code(tmp_path, toolchain, monkeypatch, k):
    """Before: the draft checked as written goes to a repair round, whose row names the rule-1 kind. Now: the
    normalizer fixes it before the check (no repair round), and ``harness.normalized`` counts the fix."""
    with monkeypatch.context() as m:
        m.setattr(HarnessRun, "_tidy", lambda self, text: text)
        m.setattr(HarnessRun, "_tidy_qa", lambda self, qa: qa)
        before = _meta(Run(tmp_path / "before", _slips([k]), toolchain, **H))
    assert SLIPS[k][2] in {c for r in before["calls"] if r["repair"] for c in r["causes"]}
    run = Run(tmp_path / "after", _slips([k]), toolchain, **H)
    meta = _meta(run)
    assert run.final.status == "ready" and not [r for r in meta["calls"] if r["repair"]]
    assert meta["harness"]["normalized"] == {FIXED[k]: 1}


def test_all_rule1_slips_together_need_no_repair(tmp_path, toolchain):
    """Renamed tags keep their uses (b4's #r1 → #r1_2), the cue added is not spoken, b4's task lists #r1 as taken."""
    chat = FakeChat(_slips(range(len(SLIPS))).chat)
    run = Run(tmp_path, _slips(range(len(SLIPS))), toolchain, chat=chat, **H)
    meta = _meta(run)
    assert run.final.status == "ready" and not [r for r in meta["calls"] if r["repair"]]
    assert meta["harness"]["normalized"] == {"tag_renamed": 2, "cue_added": 1, "wipe_dropped": 1, "qa_reserved": 1,
                                            "qa_eq_jot": 1}
    assert "化简以后，只留下结果。" in [u.say for st_ in run.final.lesson.stanzas for u in st_.utts]
    asks = [c for c in chat.calls if v05.classify(c.system) == "stanza" and "请只写 stanza b4" in c.messages[1].text]
    assert asks and "#r1" in asks[0].messages[1].text.rsplit("已经用过的标签名", 1)[1].splitlines()[0]


def test_normalize_unit_and_qa_directly():
    from tutor.prep.harness import normalize as nz

    before = ["stanza b1 x\n> 写上。@1\n@1 eq #e1 := a=1\n> 再写。@1\n@1 jot remark #r := 看\n> 擦掉。@1\n@1 wipe #r"]
    text = ("stanza b2 y\n> 先写。@1\n@1 eq #e1 := b=2\n> 标出来。\n@1 mark #e1\n> 擦掉旧的。@1\n@1 wipe #r\n"
            "> 改写，@2结果是{=V.a10}。\n@2 swap #e1 := b=3")
    out, n = nz.unit(text, before, {"W": ({"a10"}, set())})
    assert n == {"tag_renamed": 1, "cue_added": 1, "wipe_dropped": 1, "slot_fig": 1}
    assert "@1 eq #e1_2 := b=2" in out and "@1 mark #e1_2" in out and "@2 swap #e1_2 := b=3" in out
    assert "> 标出来。@1" in out and "wipe #r" not in out and "{=W.a10}" in out
    assert nz.unit("stanza b2 y\n> 写。@1\n@1 eq #e2 := c=1", before) == ("stanza b2 y\n> 写。@1\n@1 eq #e2 := c=1", {})
    # a lower cue missing while a higher one is there: it fires with the higher one (2026-12-13, cue_inserted)
    low, n = nz.unit("stanza b2 y\n> 写，@2好。\n@1 eq := c=1\n@2 eq := c=2", before)
    assert n == {"cue_inserted": 1} and "> 写，@1@2好。" in low
    # ambiguous: a fact two figures have, a wipe of a tag never written
    odd = "stanza b2 y\n> 写，@2好。\n@2 wipe #zz\n> 值{=X.a}。"
    assert nz.unit(odd, before, {"W": ({"a"}, set()), "V": ({"a"}, set())})[1] == {}
    qa, n = nz.qa("qa q1 为什么\n> 因为，@1这样。\n@1 jot derive #e1 := x\n> 再看@1。\n@1 mark #e1\nqa _fallback 嗯\n> 记下。",
                  before)
    assert n == {"tag_renamed": 1, "qa_reserved": 2} and "#qa_e1 := x" in qa and "@1 mark #qa_e1" in qa
    assert "qa _fallback\n" in qa and qa.rstrip().endswith("qa _filler\n> 我们稍等一下。")
    # an eq in a qa branch is the same formula as a jot (2026-12-13, qa_eq_jot); a continuation, a $ or a slot stays
    qa, n = nz.qa("qa q1 为什么\n> 因为@1这样，@2再这样。\n@1 eq #e1 chain=L2 := x=1\n@2 eq := =2\n@2 eq := y={=W.a}\n"
                  "@2 eq := $z$\nqa _fallback\n> 记下。\nqa _filler\n> 嗯。", before)
    assert n == {"qa_eq_jot": 1, "tag_renamed": 1} and "@1 jot derive #qa_e1 := $x=1$" in qa
    assert "@2 eq := =2" in qa and "@2 eq := y={=W.a}" in qa and "@2 eq := $z$" in qa


def test_the_task_gives_the_poll_id_the_later_answers_and_the_asks_left():
    case = v05.load_cases()["g01"]
    scheme = LessonScheme.model_validate(json.loads(case.scheme))
    scheme.parts[1].poll = SchemePoll(expect="W.a10", kind="open")
    scheme.parts[3].poll = SchemePoll(expect="W.s10", kind="open")
    asks = st.asks_of(case.script)
    assert asks == ["W.s10"]  # a10 is used by `check a10 == 29`: rule 6 counts it already
    first = st.stanza_task(scheme.parts[0], None, [], scheme=scheme, asks=asks)
    assert "不要写 poll" in first and "b2 讲完问 {=W.a10}" in first and "b4 讲完问 {=W.s10}" in first
    assert "还没有引用过的所求：{=W.s10}" in first and "最后一段" not in first
    b2 = "stanza b2 思路\n> 先写通项。\npoll k1 after=b2 open expect={=W.a10}\n> 问\n= {=W.a10}"
    b3 = "stanza b3 求第十项\n> 第十项是 {=W.a10}。"
    task = st.stanza_task(scheme.parts[3], b3, ["stanza b1 读题\n> 看题。", b2, b3], scheme=scheme, asks=asks)
    assert "id 写 k2" in task  # stanza@v1 said "k1、k2…" with no count: a second poll came back as k1 (parse error)
    assert "后面的段还要提问" not in task  # b4's own poll is the last one
    last = st.stanza_task(scheme.parts[5], None, ["stanza b4 x\n> 和是 {=W.s10}。"], scheme=scheme, asks=asks)
    assert "还没有引用过的所求" not in last
    assert "这是最后一段" in st.stanza_task(scheme.parts[5], None, [], scheme=scheme, asks=asks)


def test_the_qa_prompt_keeps_its_tags_apart_from_the_stanzas():
    assert "qa_" in prompt("qa").body and "qa_" in prompt("stanza").body
    assert prompt("stanza").id == "stanza@v8" and prompt("stanza", 7).id == "stanza@v7"  # the old files stay
    assert prompt("stanza", 6).id == "stanza@v6"
    assert prompt("stanza", 5).id == "stanza@v5" and prompt("script", 7).id == "script@v7"
    assert prompt("stanza", 4).id == "stanza@v4" and prompt("script").id == "script@v8" and prompt("script", 6).id == "script@v6"
    assert prompt("stanza", 3).id == "stanza@v3" and prompt("scheme", 4).id == "scheme@v4"
    assert prompt("script", 5).id == "script@v5"
    assert prompt("stanza", 2).id == "stanza@v2"
    assert prompt("qa").id == "qa@v6" and prompt("qa", 5).id == "qa@v5" and prompt("qa", 4).id == "qa@v4"
    assert prompt("qa", 3).id == "qa@v3" and prompt("qa", 2).id == "qa@v2"


def test_budget_from_env_and_meter():
    b = PrepBudget.from_env({"LT_PREP_BUDGET": "calls=3 output=10 wall=5 bogus=1 input=x"})
    assert (b.calls, b.output_tokens, b.wall_s, b.input_tokens) == (3, 10, 5.0, PrepBudget().input_tokens)
    t = [0.0]
    m = Meter(PrepBudget(calls=2, wall_s=10), clock=lambda: t[0])
    m.asked = 1
    assert m.affords() and not m.affords(2)
    t[0] = 11
    with pytest.raises(BudgetSpent) as e:
        m.check()
    assert e.value.what == "wall" and m.summary()["spent"] == "wall"


def test_budgeted_model_refuses_once_spent():
    class Echo:
        name = "echo"

        async def complete(self, req):
            return "x" * 30

    from tutor.modelport import ModelRequest, Msg

    m = Meter(PrepBudget(calls=1))
    model = BudgetedModel(Echo(), m)
    req = ModelRequest(role="script", system="s", messages=[Msg(role="user", content="u")])
    assert asyncio.run(model.complete(req)) == "x" * 30 and model.name == "echo"
    with pytest.raises(BudgetSpent):
        asyncio.run(model.complete(req))


def test_retry_manager_gives_up_after_the_fresh_draft_and_passes_provider_errors_on():
    m = Meter(PrepBudget())
    seen: list[tuple[bool, int]] = []

    async def draft(fresh: bool) -> str:
        return "stanza b1"

    async def bad(text: str, fixes: int):
        seen.append((True, fixes))
        return False, ["第3行 错"]

    with pytest.raises(UnitFailed) as e:
        asyncio.run(UnitRetryManager(m).run("b1", draft, bad))
    assert e.value.why == "check" and seen == [(True, -1), (True, 0)]

    async def auth(fresh: bool) -> str:
        raise ProviderError("auth", "密钥不对")

    with pytest.raises(ProviderError):
        asyncio.run(UnitRetryManager(m).run("b1", auth, bad))


def test_the_lesson_cache_key_tells_the_engines_apart():
    from tutor.prep.pipeline import lesson_key
    from tutor.testing.fakes import FakeHub
    from tutor.modelport.provider import ProviderModel

    model = ProviderModel(FakeHub({"lesson_writer": ("eval", "scripted")}))
    legacy = lesson_key(model, text="题", material_sha=None)
    assert legacy == lesson_key(model, text="题", material_sha=None, engine="legacy")  # old keys still hit
    assert legacy != lesson_key(model, text="题", material_sha=None, engine="harness") == \
        lesson_key(model, text="题", material_sha=None, engine="harness+fallback")


# ---------------------------------------------------------------- phase 3: the step artifact cache (harness/cache.py)


def _g01(brief_b4: str | None = None) -> v05.Scenario:
    from .test_v06_stream import G01

    answers = dict(v05.case_answers(G01))
    if brief_b4 is not None:  # one part of the scheme changed: b4's brief
        answers["scheme"] = (G01.scheme.replace("用求和公式算前十项和", brief_b4),)
        assert answers["scheme"][0] != G01.scheme
    return v05.Scenario("g01", G01.problem, answers)


def test_a_changed_scheme_part_reprepares_only_that_stanza_and_the_ones_after(tmp_path, toolchain):
    from tutor.prep.harness.cache import StepCache

    cache = StepCache(tmp_path / "cache" / "prep")
    first = _g01()
    run = Run(tmp_path / "1", first, toolchain, step_cache=cache, **H)
    assert run.final.status == "ready" and first.calls["stanza"] == 6 and first.calls["qa"] == 1
    assert _meta(run)["harness"]["cache"] == {"stanza": {"miss": 6}, "qa": {"miss": 1}}
    stored = sorted(p.parent.name for p in (tmp_path / "cache" / "prep").glob("*/*.json"))
    assert stored == ["qa"] + ["stanza"] * 6

    # the same lesson again (a forced re-prep): no stanza or qa request, the same lesson
    again = _g01()
    run2 = Run(tmp_path / "2", again, toolchain, step_cache=cache, **H)
    assert run2.final.status == "ready" and again.calls["stanza"] == 0 and again.calls["qa"] == 0
    assert run2.ids == run.ids and _script(run2) == _script(run)
    meta = _meta(run2)
    assert meta["harness"]["cache"] == {"stanza": {"hit": 6}, "qa": {"hit": 1}}
    assert all(u["cached"] and u["calls"] == 0 and u["status"] == "done" for u in meta["harness"]["units"])

    # b4's part of the scheme changed: b1–b3 come from the cache, b4–b6 and the qa branches (whole plan) are asked
    changed = _g01("用等差数列求和公式算前十项和")
    run3 = Run(tmp_path / "3", changed, toolchain, step_cache=cache, **H)
    assert run3.final.status == "ready" and run3.ids == run.ids
    asked = [r["unit"] for r in _meta(run3)["calls"] if r["step"] == "stanza"]
    assert asked == ["b4", "b5", "b6"] and changed.calls["qa"] == 1
    assert _meta(run3)["harness"]["cache"] == {"stanza": {"hit": 3, "miss": 3}, "qa": {"miss": 1}}


def test_a_cached_stanza_that_no_longer_passes_is_written_again(tmp_path, toolchain):
    from tutor.prep.harness.cache import StepCache

    cache = StepCache(tmp_path / "cache")
    Run(tmp_path / "1", _g01(), toolchain, step_cache=cache, **H)
    for path in (tmp_path / "cache" / "stanza").glob("*.json"):  # what a changed check would now reject
        data = json.loads(path.read_text())
        if data["text"].startswith("stanza b2"):
            data["text"] += "\n> 这一句说了题目里没有的数七十七。\n"
            path.write_text(json.dumps(data, ensure_ascii=False))
    sc = _g01()
    run = Run(tmp_path / "2", sc, toolchain, step_cache=cache, **H)
    assert run.final.status == "ready" and sc.calls["stanza"] == 1  # only b2, and as a first draft (no repair)
    assert _meta(run)["harness"]["cache"]["stanza"] == {"hit": 5, "stale": 1}
    assert "七十七" not in _script(run)


def test_no_step_cache_means_phase_two_unchanged(tmp_path, toolchain):
    sc = _g01()
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and "cache" not in _meta(run)["harness"]
    assert not any(u["cached"] for u in _meta(run)["harness"]["units"])


def _script(run: Run) -> str:
    return (run.folder / "script.bs").read_text(encoding="utf-8")
