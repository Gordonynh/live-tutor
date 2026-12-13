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
from tutor.prep.prompts import prompt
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
    assert meta["engine"] == "harness" and meta["prompts"]["stanza"] == "stanza@v2" and meta["prompts"]["qa"] == "qa@v2"
    assert [(r["step"], r["unit"]) for r in meta["calls"] if r["step"] == "stanza"] == \
        [("stanza", f"b{i}") for i in range(1, 7)]
    assert all(u["status"] == "done" and u["calls"] == 1 for u in meta["harness"]["units"])
    assert meta["harness"]["budget"]["calls"] == 10 and meta["harness"]["budget"]["spent"] is None


def test_the_shared_prefix_is_byte_identical_and_marked_for_caching(tmp_path, toolchain):
    sc = v06.scenario("poll_leak_then_fix")  # b2 needs one repair
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready"
    kinds = [(v05.classify(c.system), v05.is_repair([(m.role, m.text) for m in c.messages]), c) for c in chat.calls]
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


@pytest.mark.parametrize("name", ["choice_poll", "poll_late_then_fix", "poll_dual_differ", "rewrites"])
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
    assert sc.calls["stanza"] == 3 + 1 + stream.UNIT_FIXES + 1  # b1–b3, then b4: draft, repairs, fresh draft


def test_nothing_after_b0_passes_is_a_script_error(tmp_path, toolchain):
    run = Run(tmp_path, scenario_with(BAD_B1), toolchain, delay=0.2, **H)
    assert (run.final.status, run.final.reason) == ("failed", "script_error")
    assert run.ids == ["b0"] and not (run.folder / "lesson.json").is_file()


def test_the_general_tier_without_a_model_layer_is_still_one_piece(tmp_path, toolchain):
    sc = v05.scenario("unsupported")
    run = Run(tmp_path, sc, toolchain, **H)
    assert run.final.status == "ready" and run.ids[1:] == [s.id for s in run.final.lesson.stanzas[1:]]
    assert _meta(run)["harness"]["one_piece"] is True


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


def test_reusing_a_wiped_tag_fails_the_compiler_and_the_repair_row_says_why(tmp_path, toolchain):
    """The cause stanza@v1 left open: its board listed the tags still on the board, but a tag is unique in the whole
    lesson (compiler rule 1), so a stanza reusing a wiped one failed and went to repair. The repair rows now carry
    the rule (``causes``), and the stanza@v2 task lists the wiped tag as taken."""
    base = v06.scenario("rewrites")  # b2 wipes #r1
    script = base.answers["script"][0]
    assert "wipe #r1" in script and "@1 eq #c3 :=" in script
    sc = v05.Scenario("reuse", base.problem, {**base.answers, "script": (script.replace("@1 eq #c3 :=", "@1 eq #r1 :="),)})
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    meta = _meta(run)
    rows = [r for r in meta["calls"] if r["step"] == "stanza" and r["unit"] == "b4" and r["repair"]]
    assert rows and all(r["causes"] == {"1:tag_dup": 1} for r in rows)
    assert all("causes" not in r for r in meta["calls"] if not r["repair"])
    asks = [c for c in chat.calls if v05.classify(c.system) == "stanza" and "请只写 stanza b4" in c.messages[1].text]
    assert asks and "#r1" in asks[0].messages[1].text.rsplit("已经用过的标签名", 1)[1].splitlines()[0]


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
    assert prompt("stanza").id == "stanza@v2" and prompt("stanza", 1).id == "stanza@v1"  # the old file stays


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
