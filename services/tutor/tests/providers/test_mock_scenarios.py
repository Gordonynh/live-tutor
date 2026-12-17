"""The protocol mock serves every registered scenario, alone or several at once (v0.5 integration):
``--scenario cube,series`` lets one long-running mock run both browser flow tests (v0.4 cube, v0.5
series), and ``/_mock/info`` says which scenarios and problems it serves."""

from __future__ import annotations

import json

import httpx

from tutor.testing import KEY
from tutor.testing.scenarios import PROBLEM, SCENARIOS, SCHEME, combined
from tutor.testing.scenarios_v05 import scenario

A_HEADERS = {"x-api-key": KEY, "anthropic-version": "2023-06-01"}


def _body(system: str, problem: str) -> dict:
    return {"model": "claude-opus-5-5", "max_tokens": 32000, "system": system,
            "messages": [{"role": "user", "content": f"<problem>\n{problem}\n</problem>\n请写。"}]}


def test_every_v05_scenario_is_registered_with_its_problem():
    assert {"cube", "series", "ineq", "prob", "unsupported", "fig_fail", "vet_bad_then_fix", "vet_cut",
            "dual_differ", "chain_premise", "mixed_text"} <= set(SCENARIOS)
    assert SCENARIOS["cube"]["problem"] == PROBLEM
    assert SCENARIOS["series"]["problem"] == scenario("series").problem


def test_combined_routes_each_request_by_the_problem_it_quotes():
    series = scenario("series").problem
    reply = combined(["cube", "series"])
    assert json.loads(reply(_body("这一步只写课纲。", PROBLEM))) == json.loads(SCHEME)  # cube's scheme
    assert json.loads(reply(_body("这一步只写课纲。", series)))["answer"] == "W.s10"  # series' scheme
    # a request quoting no problem (a live question) goes to the scenario that answered last
    live = {"model": "m", "max_tokens": 10, "system": "学生在讲到一半时提问。", "messages": [{"role": "user", "content": "为什么"}]}
    assert reply(live) == SCENARIOS["series"]["reply"](live)


def test_info_lists_the_scenarios_and_their_problems(provider_mock):
    names = ["cube", "series"]
    cfg = provider_mock.cfg
    cfg.reply, cfg.scenario, cfg.scenarios = combined(names), names[0], names
    cfg.problems = {n: SCENARIOS[n]["problem"] for n in names}
    info = httpx.get(f"{provider_mock.url}/_mock/info").json()
    assert info["scenario"] == "cube" and info["scenarios"] == names
    assert info["problem"] == PROBLEM and info["problems"]["series"] == scenario("series").problem
    r = httpx.post(f"{provider_mock.anthropic_base}/v1/messages", headers=A_HEADERS,
                   json=_body("这一步只写课纲。", scenario("series").problem)).json()
    text = next(b["text"] for b in r["content"] if b["type"] == "text")  # after the thinking block
    assert json.loads(text)["answer"] == "W.s10"


def test_prep_step_names_each_current_prep_prompt():
    """V13-FIX1: ``/_mock/prompts`` labels a request with its prep step by the sentence its prompt opens with, so the
    browser flow tests count a lesson's calls per step. A newer prompt file that drops its marker fails here."""
    from tutor.prep.prompts import prompt
    from tutor.testing.provider_mock import prep_step

    text = {n: prompt(n).body for n in ("analyze", "fig", "scheme", "dual", "stanza", "qa", "review")}
    for name in ("analyze", "fig", "scheme", "dual", "stanza", "review"):
        assert prep_step(text[name]) == name, name
    assert prep_step(text["stanza"] + text["qa"]) == "qa"  # qa@v6 goes out after the stanza system prompt
    assert prep_step(text["review"] + text["stanza"]) == "review"
    assert prep_step(text["scheme"] + text["fig"]) == "scheme"
    assert prep_step("讲到一半，学生问：为什么") is None


def test_a_terminal_tool_result_with_the_learners_reply_starts_a_new_turn():
    """V13-FIX1: mastery_quiz ends the turn on its own result, which then travels in one user message with the learner's
    reply; the earlier call's thinking may be dropped there (as the real API accepted, docs/handoff/V13-EVAL.md). A
    message of tool results alone still continues the loop and needs the signed thinking block."""
    from tutor.testing.provider_mock import anthropic_tool_problem

    tools = [{"name": "mastery_quiz", "input_schema": {"type": "object"}}]
    call = {"role": "assistant", "content": [{"type": "text", "text": "来一道。"},
                                             {"type": "tool_use", "id": "t1", "name": "mastery_quiz", "input": {}}]}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": "this turn ends here"}
    first = {"role": "user", "content": "开始学"}
    reply = {"role": "user", "content": [result, {"type": "text", "text": "二分之根号二"}]}
    assert anthropic_tool_problem({"tools": tools, "messages": [first, call, reply]}, True, set()) is None
    alone = {"role": "user", "content": [result]}
    assert "thinking" in (anthropic_tool_problem({"tools": tools, "messages": [first, call, alone]}, True, set()) or "")
