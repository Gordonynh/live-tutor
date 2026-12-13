"""Prep harness, phase 4 (docs/PREP-HARNESS.md §3 step F, §9): a task model reviews each pushed stanza against its scheme
part and the stanza before it. Record-only: the remarks go into meta.json (counts, kinds) and review.json (the remarks),
never into a repair round; a review never holds a stanza back, never takes the calls the stanzas need and never fails a
prep. Without a task model of its own (``LT_PREP_REVIEW=auto``) nothing is asked."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from tutor.modelport.provider import ProviderModel
from tutor.prep.harness import review as rv
from tutor.prep.prompts import MARKERS
from tutor.prep.toolchain import load_toolchain
from tutor.providers.base import ProviderError
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat, FakeHub

from .test_v06_stream import G01, Run

H = {"engine": "harness"}
REMARK = "第二句说「代进去」，没交代代的是哪个公式"
REMARKS = json.dumps({"skip": REMARK, "repeat": "", "off_brief": "", "unclear": ""}, ensure_ascii=False)


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(autouse=True)
def _auto(monkeypatch):
    monkeypatch.delenv(rv.ENV, raising=False)
    monkeypatch.delenv("LT_PREP_BUDGET", raising=False)


def _meta(run: Run) -> dict:
    return json.loads((run.folder / "meta.json").read_text())


def _reviews(chat: FakeChat) -> list:
    return [c for c in chat.calls if v05.classify(c.system) == "review"]


def _with_review(*answers: str) -> v05.Scenario:
    sc = v05.from_case(G01)
    sc.answers["review"] = answers
    return sc


# ---------------------------------------------------------------- the remarks


def test_read_remarks_takes_the_four_kinds_and_nothing_else():
    assert rv.read_remarks(REMARKS) == {"skip": REMARK, "repeat": "", "off_brief": "", "unclear": ""}
    assert rv.read_remarks('```json\n{"repeat": "又讲了一遍通项", "unclear": null}\n```') == {
        "skip": "", "repeat": "又讲了一遍通项", "off_brief": "", "unclear": ""}
    assert len(rv.read_remarks(json.dumps({"skip": "长" * 200}))["skip"]) == rv.MAX_REMARK
    for bad, code in (("不是 JSON", "json"), ("[1, 2]", "json"), ('{"skip": "", "verdict": "好"}', "schema"),
                      ('{"skip": 3}', "schema")):
        with pytest.raises(rv.ReviewError) as e:
            rv.read_remarks(bad)
        assert e.value.code == code


def test_review_runs_only_with_a_task_model_of_its_own_or_when_switched_on():
    class Model:
        def __init__(self, task: str | None) -> None:
            self.task = task

        def label(self, step: str) -> str | None:
            return self.task if step == "review" else "eval:writer"

    assert rv.enabled(Model("eval:small"), {}) and not rv.enabled(Model("eval:writer"), {})
    assert not rv.enabled(Model("eval:small"), {rv.ENV: "off"}) and rv.enabled(Model("eval:writer"), {rv.ENV: "on"})
    assert rv.mode({rv.ENV: "whatever"}) == "auto"


def test_the_prompt_says_its_fixed_phrase_and_asks_for_the_four_kinds():
    from tutor.prep.prompts import prompt

    p = prompt("review")
    assert p.id == "review@v1" and p.role == "task" and MARKERS["review"] in p.render()
    assert all(f'"{k}"' in p.render() for k in rv.KINDS)


# ---------------------------------------------------------------- the prep


def test_with_a_task_model_every_pushed_stanza_is_reviewed_and_recorded(tmp_path, toolchain, caplog):
    caplog.set_level(logging.INFO, logger="tutor")
    sc = _with_review(v05.DEFAULT_REVIEW, REMARKS)  # b1 fine, b2… one remark each
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    written = [s for s in run.ids if s != "b0"]
    assert run.final.status == "ready" and len(written) == 6
    reqs = _reviews(chat)
    assert len(reqs) == len(written) and sc.repairs["review"] == 0
    assert all(c.model == "scripted-small" and c.effort == "low" for c in reqs)  # the task role's model
    by_unit = {}
    for c in reqs:
        body = c.messages[0].text
        sid = body.split("<stanza>\nstanza ", 1)[1].split()[0]
        by_unit[sid] = body
        assert "<scheme_part>" in body and "<previous_stanza>" in body and "<problem>" not in body
    assert sorted(by_unit) == written
    assert '"brief": "代入通项公式求第十项"' in by_unit["b3"]  # its own scheme part
    assert by_unit["b3"].split("<previous_stanza>\n", 1)[1].startswith("stanza b2")  # the stanza before it
    assert "这是第一段" in by_unit["b1"]
    # as the student meets it: the compiled sentences (slots read out, no cues) and the board writing under them
    stanza = by_unit["b3"].split("<stanza>\n", 1)[1]
    assert "{=W." not in stanza and "@1" not in stanza and "> 令 n 等于十" in stanza
    assert "  [板书] a_{10}=3\\times10-1=29" in stanza
    meta = _meta(run)
    review = meta["harness"]["review"]
    assert review["prompt"] == "review@v1" and review["asked"] == review["ok"] == 6
    assert review["flagged"] == 5 and review["remarks"] == {"skip": 5} and "why" not in review
    assert meta["prompts"].get("review") is None  # record-only: not a prompt the lesson was written with
    assert sum(r["step"] == "review" for r in meta["calls"]) == 6
    assert REMARK not in json.dumps(meta, ensure_ascii=False)  # never remark text in meta
    remarks = json.loads((run.folder / "review.json").read_text())
    assert len(remarks) == 5 and all(n == {"skip": REMARK} for n in remarks.values())
    assert REMARK not in caplog.text and G01.problem.splitlines()[0] not in caplog.text
    # never a repair round: the stanzas were asked once each
    assert sc.repairs["stanza"] == 0


def test_without_a_task_model_nothing_is_reviewed(tmp_path, toolchain):
    sc = v05.from_case(G01)
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready" and _reviews(chat) == []
    assert "review" not in _meta(run)["harness"] and not (run.folder / "review.json").exists()


def test_switched_off_nothing_is_reviewed_even_with_a_task_model(tmp_path, toolchain, monkeypatch):
    monkeypatch.setenv(rv.ENV, "off")
    sc = v05.from_case(G01)
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    assert run.final.status == "ready" and _reviews(chat) == [] and sc.calls["analyze"] == 1


class SlowReviews(FakeChat):
    """Reviews take ``delay`` seconds; every other request answers at once."""

    def __init__(self, replies, delay: float) -> None:
        super().__init__(replies)
        self.delay = delay

    async def _wait(self, req) -> None:
        if MARKERS["review"] in (req.system or ""):
            await asyncio.sleep(self.delay)

    async def chat(self, req):
        await self._wait(req)
        return await super().chat(req)

    async def stream(self, req):
        await self._wait(req)
        async for delta in super().stream(req):
            yield delta


def test_a_slow_review_holds_back_no_stanza_and_is_cut_off_when_the_lesson_is_written(tmp_path, toolchain,
                                                                                      monkeypatch):
    monkeypatch.setattr(rv, "GRACE_S", 0.3)
    sc = v05.from_case(G01)
    run = Run(tmp_path, sc, toolchain, chat=SlowReviews(sc.chat, delay=30.0), task=True, **H)
    assert run.final.status == "ready" and len(run.ids) == 7
    assert run.events[-1][0] < 5.0  # every stanza pushed long before one review could answer
    review = _meta(run)["harness"]["review"]
    assert review["asked"] == 6 and review["ok"] == 0 and review["why"] == {"late": 6}
    assert not (run.folder / "review.json").exists()


def test_a_review_never_takes_the_calls_the_stanzas_need(tmp_path, toolchain, monkeypatch):
    # A, fig, scheme, dual, six stanzas and qa: 11 calls; with 13 there is never room for a review and the reserve
    monkeypatch.setenv("LT_PREP_BUDGET", "calls=13")
    sc = v05.from_case(G01)
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    assert run.final.status == "ready" and len(run.ids) == 7 and not any(n.code == "prep_tail" for n in run.notices)
    assert _reviews(chat) == []
    review = _meta(run)["harness"]["review"]
    assert review["asked"] == 0 and review["why"] == {"budget": 6}


def test_a_review_that_fails_changes_nothing(tmp_path, toolchain):
    sc = _with_review("这段写得不错。", REMARKS)  # b1 answers prose, the rest a provider error (below)
    calls = {"n": 0}

    def reply(req):
        if MARKERS["review"] in req.system:
            calls["n"] += 1
            if calls["n"] > 1:
                raise ProviderError("rate_limited", "busy")
        return sc.chat(req)

    run = Run(tmp_path, sc, toolchain, chat=FakeChat(reply), task=True, **H)
    assert run.final.status == "ready" and len(run.ids) == 7
    review = _meta(run)["harness"]["review"]
    assert review["asked"] == 6 and review["ok"] == 0 and review["why"] == {"json": 1, "provider:rate_limited": 5}


def test_a_hub_without_the_task_role_never_asks(tmp_path, toolchain):
    """``ProviderModel.label`` is the writer's for review without a task model: auto stays off."""
    hub = FakeHub({"lesson_writer": ("eval", "scripted")})
    assert rv.task_model(ProviderModel(hub)) is None
