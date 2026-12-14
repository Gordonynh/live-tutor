"""Prep harness, phase 2 (docs/PREP-HARNESS.md §3 step A, §9): a task model reads the problem into a ``ProblemCard`` first,
fig@v4 and scheme@v6 get it as a reading aid. Without a task model of its own the prep is phase 1's, byte for byte in
the fig and scheme requests; step A failing never fails a prep."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from contracts import ProblemCard

from tutor.modelport import ModelRequest
from tutor.modelport.provider import ProviderModel
from tutor.prep import generate
from tutor.prep.harness import analyze as an
from tutor.prep.materials import text_material
from tutor.prep.pipeline import lesson_key
from tutor.prep.prompts import CARD_RULES, cheatsheet, example, prompt
from tutor.prep.toolchain import load_toolchain
from tutor.providers.base import ProviderError
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat, FakeHub

from .test_v06_stream import G01, Run

H = {"engine": "harness"}


@pytest.fixture(scope="module")
def toolchain():
    return load_toolchain()


@pytest.fixture(autouse=True)
def _auto(monkeypatch):
    monkeypatch.delenv(an.ENV, raising=False)
    monkeypatch.setenv("LT_PREP_REVIEW", "off")  # step F (phase 4, test_harness_review.py) would add task calls


def _meta(run: Run) -> dict:
    return json.loads((run.folder / "meta.json").read_text())


def _requests(chat: FakeChat) -> dict[str, list]:
    out: dict[str, list] = {}
    for c in chat.calls:
        out.setdefault(v05.classify(c.system, c.messages), []).append(c)
    return out


def _card(**kw) -> dict:
    card = json.loads(G01.analyze)
    card.update(kw)
    return card


def _check(card: dict, problem: str = G01.problem) -> list[str]:
    try:
        an.check_card(an.read_card(json.dumps(card, ensure_ascii=False)), problem,
                      an.anchor_lines(text_material(problem)))
    except an.CardError as e:
        return [*e.causes]
    return []


# ---------------------------------------------------------------- the card and its check


def test_every_eval_case_has_a_card_that_passes_and_names_its_asks():
    for cid, case in v05.load_cases().items():
        card = an.read_card(case.analyze)
        an.check_card(card, case.problem, an.anchor_lines(text_material(case.problem)))
        assert card.parts and an.matched(card, case.fig) == len(card.quantities), cid


def test_the_check_refuses_quotes_numbers_and_verdicts_not_in_the_problem():
    assert _check(_card()) == []
    givens = _card()["givens"]
    assert _check(_card(givens=[*givens, {"quote": "公差d=4"}])) == ["card:quote"]
    assert _check(_card(givens=[{"quote": "a_1=2", "anchor": "D1.q1.L2"}])) == ["card:anchor"]  # it is on L1
    assert _check(_card(givens=[{"quote": "a_1=2", "anchor": "D1.q9.L1"}])) == ["card:anchor"]
    assert _check(_card(givens=[{"quote": "a_1=2", "anchor": None}])) == []
    # nothing computed: a_10 = 29 and S_10 = 155 are not in the problem
    q = [{"name": "a_10", "meaning": "第十项，等于29"}]
    assert _check(_card(quantities=q)) == ["card:number"]
    assert _check(_card(parts=[{"id": "1", "asks": "求 S_10（答案 155）", "kind": "value"}])) == ["card:number"]
    for asks in ("选项 A 正确", "B 错", "正确的是 C", "故选 D", "答案是 A"):
        assert _check(_card(parts=[{"id": "A", "asks": asks, "kind": "judge"}])) == ["card:verdict"], asks
    assert _check(_card(parts=[{"id": "A", "asks": "判断 A 是否成立", "kind": "judge"}])) == []
    assert _check(_card(parts=[])) == ["card:parts"]
    dup = [{"name": "AO", "meaning": "对角线的一半"}, {"name": "A_O", "meaning": "同一个量"}]
    assert _check(_card(quantities=dup)) == ["card:dup"]
    assert _check(_card(parts=[{"id": "1", "asks": "求" * 61, "kind": "value"}])) == ["card:size"]


def test_read_card_takes_fences_and_nulls_and_refuses_other_shapes():
    card = an.read_card("```json\n" + json.dumps({**_card(), "quantities": None}) + "\n```")
    assert isinstance(card, ProblemCard) and card.quantities == []
    for bad, cause in (("好。", "card:json"), ('{"givens": [], "parts": []}', "card:schema"),
                       ('{"givens": [], "parts": [], "figure": "solid3d", "answer": "C"}', "card:schema")):
        with pytest.raises(an.CardError) as e:
            an.read_card(bad)
        assert cause in e.value.causes


def test_the_card_never_carries_an_answer_field():
    from contracts import CardGiven, CardPart, CardQuantity

    fields = {f for m in (ProblemCard, CardGiven, CardPart, CardQuantity) for f in m.model_fields}
    assert not fields & {"answer", "answers", "verdict", "correct", "result", "value_exact"}
    assert set(ProblemCard.model_fields) == {"givens", "parts", "quantities", "figure"}


def test_the_card_names_one_ask_per_quantity():
    assert an.quantity_key("h_c") == "hc" and an.quantity_key("BD′") == "bd" and an.quantity_key("S_10") == "s10"
    card = an.read_card(json.dumps({"givens": [], "parts": [{"id": "C", "asks": "AO 的长", "kind": "value"}],
                                    "quantities": [{"name": "AO", "meaning": "对角线的一半"},
                                                   {"name": "h_c", "meaning": "棱锥的高"}], "figure": "solid3d"}))
    assert an.matched(card, "fig W solid3d\n  ask hc = dist(E, plane(A, B, C))\n") == 1  # AO borrowed hc's fact
    assert an.matched(card, "fig W solid3d\n  ask hc = dist(E, plane(A, B, C))\n  ask ao = len(A, O)\n") == 2


# ---------------------------------------------------------------- when step A runs


def _model(roles: dict) -> ProviderModel:
    return ProviderModel(FakeHub(roles))


def test_step_a_runs_only_with_a_task_model_of_its_own(monkeypatch):
    writer = {"lesson_writer": ("c", "big")}
    assert not an.enabled(_model(writer))  # no task role: the hub falls back to the writer
    assert not an.enabled(_model({**writer, "task": ("c", "big")}))  # the task role resolved to the writer's model
    assert an.enabled(_model({**writer, "task": ("c", "small")}))
    assert an.task_model(_model({**writer, "task": ("c", "small")})) == "c:small"
    assert not an.enabled(generate.Written)  # anything without labels (replay, test doubles)
    monkeypatch.setenv(an.ENV, "on")
    assert an.enabled(_model(writer))
    monkeypatch.setenv(an.ENV, "off")
    assert not an.enabled(_model({**writer, "task": ("c", "small")}))
    assert an.mode({an.ENV: "bogus"}) == "auto"


def test_the_lesson_key_of_the_harness_changes_with_step_a_and_legacy_keys_ignore_it():
    writer = {"lesson_writer": ("c", "big")}
    plain, task = _model(writer), _model({**writer, "task": ("c", "small")})
    key = lambda m, e: lesson_key(m, text="题", material_sha=None, engine=e)  # noqa: E731
    assert key(plain, "legacy") == key(task, "legacy")
    assert key(plain, "harness") != key(task, "harness")
    assert key(task, "harness") != key(_model({**writer, "task": ("c", "other")}), "harness")


# ---------------------------------------------------------------- the prep without a task model: phase 1


def test_without_a_task_model_the_harness_sends_todays_fig_and_scheme_requests(tmp_path, toolchain):
    sc = v05.from_case(G01)
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, **H)
    assert run.final.status == "ready" and sc.calls["analyze"] == 0
    reqs = _requests(chat)
    (fig,), (scheme,) = reqs["fig"], reqs["scheme"]
    ex = example(run.deps.examples_dir or _examples(), "calc", figs_only=True)
    # fig@v5 (2026-12-13, item 20) added one rule; without a card its {{card_rules}} is empty, as fig@v4's (= fig@v3)
    assert fig.system == prompt("fig").render(cheatsheet=cheatsheet("model"), rules=generate.RULES, example=ex,
                                              card_rules="")
    assert prompt("fig", 4).render(cheatsheet=cheatsheet("model"), rules=generate.RULES, example=ex, card_rules="") \
        == prompt("fig", 3).render(cheatsheet=cheatsheet("model"), rules=generate.RULES, example=ex)
    # scheme@v7 (2026-12-13) changed one rule; without a card its {{card_rules}} is empty, as scheme@v6's (= scheme@v5)
    assert scheme.system == prompt("scheme").render(tier_hint=generate.TIER_HINT["general"], card_rules="")
    assert prompt("scheme", 6).render(tier_hint="", card_rules="") == prompt("scheme", 5).render(tier_hint="")
    assert all("<problem_card>" not in m.text for c in chat.calls for m in c.messages)
    meta = _meta(run)
    assert "card" not in meta["harness"] and "analyze" not in meta["prompts"]
    assert meta["prompts"]["fig"] == "fig@v7" and meta["prompts"]["scheme"] == "scheme@v9"
    assert not any(r["step"] == "analyze" for r in meta["calls"])
    assert not (run.folder / "card.json").exists()


def _examples():
    from tutor.prep.config import repo_root

    return repo_root() / "fixtures" / "scripts"


def test_the_legacy_engine_never_runs_step_a(tmp_path, toolchain):
    sc = v05.from_case(G01)
    run = Run(tmp_path, sc, toolchain, task=True)
    assert run.final.status == "ready" and sc.calls["analyze"] == 0 and "card" not in json.dumps(_meta(run))


# ---------------------------------------------------------------- the prep with a task model


def test_with_a_task_model_the_card_goes_to_fig_and_scheme_and_is_accounted(tmp_path, toolchain):
    sc = v05.from_case(G01)
    chat = FakeChat(sc.chat)
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    assert run.final.status == "ready" and run.ids[0] == "b0" and len(run.ids) > 2
    assert sc.calls["analyze"] == 1 and sc.repairs["analyze"] == 0 and sc.calls["fig"] == 1
    reqs = _requests(chat)
    (a,) = reqs["analyze"]
    assert a.model == "scripted-small" and a.effort == "low"  # the task role's model
    assert all(c.model == "scripted" for k in ("fig", "scheme", "stanza") for c in reqs[k])
    (fig,), (scheme,) = reqs["fig"], reqs["scheme"]
    assert CARD_RULES["fig"] in fig.system and CARD_RULES["scheme"] in scheme.system
    card = ProblemCard.model_validate_json(G01.analyze)
    for req in (fig, scheme):
        user = req.messages[0].text
        assert "<problem_card>" in user and an.card_text(card) in user
        assert user.index("</problem>") < user.index("<problem_card>")
    assert not any("<problem_card>" in m.text for c in reqs["stanza"] + reqs["qa"] for m in c.messages)  # A–C only
    meta = _meta(run)
    assert meta["prompts"]["analyze"] == "analyze@v1"
    rows = [r for r in meta["calls"] if r["step"] == "analyze"]
    assert len(rows) == 1 and rows[0]["prompt"] == "analyze@v1" and rows[0]["model"] == "eval:scripted-small"
    assert meta["harness"]["card"] == {"ok": True, "attempts": 1, "prompt": "analyze@v1", "figure": "calc", "givens": 3,
                                       "parts": 2, "quantities": 2, "methods": 2, "quantities_matched": 2}
    assert meta["harness"]["budget"]["calls"] == 1 + 1 + 1 + 1 + len(run.ids) - 1 + 1  # A, fig, scheme, dual, stanzas, qa
    assert ProblemCard.model_validate_json((run.folder / "card.json").read_text()) == card
    assert G01.problem.splitlines()[0][:6] not in json.dumps(meta, ensure_ascii=False)  # no problem text in meta


def test_an_invalid_card_gets_one_repair_then_the_prep_goes_on_without_it(tmp_path, toolchain, caplog):
    answers = dict(v05.case_answers(G01))
    bad = json.dumps(_card(quantities=[{"name": "a_10", "meaning": "第十项，等于29"}]), ensure_ascii=False)
    answers["analyze"] = (bad,)
    sc = v05.Scenario("bad_card", G01.problem, answers)
    chat = FakeChat(sc.chat)
    caplog.set_level(logging.INFO, logger="tutor.prep")
    run = Run(tmp_path, sc, toolchain, chat=chat, task=True, **H)
    assert run.final.status == "ready" and sc.calls["analyze"] == 2 and sc.repairs["analyze"] == 1
    reqs = _requests(chat)
    fix = reqs["analyze"][1].messages[-1].text
    assert "29" in fix and "不在题目原文里" in fix  # the finding goes back to the model …
    logged = "\n".join(caplog.messages)  # the messages, not the source line numbers caplog.text adds (analyze.py:291)
    assert "29" not in logged and "第十项" not in logged  # … never into the log
    assert all("<problem_card>" not in m.text for c in reqs["fig"] + reqs["scheme"] for m in c.messages)
    meta = _meta(run)
    assert meta["harness"]["card"] == {"ok": False, "attempts": 2, "prompt": "analyze@v1", "why": "invalid",
                                       "causes": {"card:number": 2}}
    rows = [r for r in meta["calls"] if r["step"] == "analyze"]
    assert [r["repair"] for r in rows] == [False, True] and rows[1]["causes"] == {"card:number": 1}
    assert not (run.folder / "card.json").exists()


def test_a_card_fixed_by_its_repair_is_used(tmp_path, toolchain):
    answers = dict(v05.case_answers(G01))
    answers["analyze"] = ("好的，我来读题。", G01.analyze)
    sc = v05.Scenario("late_card", G01.problem, answers)
    run = Run(tmp_path, sc, toolchain, task=True, **H)
    assert run.final.status == "ready" and sc.calls["analyze"] == 2
    card = _meta(run)["harness"]["card"]
    assert card["ok"] is True and card["attempts"] == 2 and card["causes"] == {"card:json": 1}


@pytest.mark.parametrize("error", [ProviderError("rate_limited", "限流"), asyncio.TimeoutError(), RuntimeError("bug")])
def test_a_failing_task_model_never_fails_the_prep(tmp_path, toolchain, error):
    sc = v05.from_case(G01)

    def reply(req):
        if v05.classify(req.system) == "analyze":
            raise error
        return sc.chat(req)

    run = Run(tmp_path, sc, toolchain, chat=FakeChat(reply), task=True, **H)
    assert run.final.status == "ready"
    card = _meta(run)["harness"]["card"]
    assert card["ok"] is False and card["attempts"] == 1 and card["why"] in ("provider:rate_limited", "timeout", "error")


def test_the_card_figure_picks_figs_example():
    job = generate._Job(None, None, None, G01.problem, _examples(), lambda *a, **k: None, "", 60.0)  # type: ignore[arg-type]
    assert job.guess() == "calc"  # the words of the problem
    job.card, job.card_figure = "{}", "solid3d"
    assert job.guess() == "solid3d"
    job.card_figure = "general"  # no example of its own: the words again
    assert job.guess() == "calc"


def test_analyze_request_is_small_and_cheap():
    req = an.request("<problem>\n题\n</problem>", 60.0)
    assert isinstance(req, ModelRequest) and req.role == "analyze" and req.step == "analyze"
    assert req.effort == "low" and req.max_tokens <= 4_000 and req.prompt == "analyze@v1"
    assert prompt("analyze").role == "task"


def test_analyze_carries_its_marker_and_no_other_prompt_has_it():
    from tutor.prep.prompts import HERE, MARKERS

    p = prompt("analyze")
    assert MARKERS["analyze"] in p.body and not [m for k, m in MARKERS.items() if k != "analyze" and m in p.body]
    others = [f.name for f in HERE.glob("*.md") if not f.name.startswith("analyze.") and MARKERS["analyze"] in f.read_text()]
    assert others == [] and v05.classify(p.render()) == "analyze"
