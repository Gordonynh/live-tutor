"""WP14-5 (docs/V14-ARCH.md §10): the ``practice`` scenario of the provider mock against the real tutor app.

The whole tutor (``tutor.app.create_app``, a temporary data directory) talks to the in-process provider mock over HTTP
through the provider layer the settings page configures (key ``lt-mock-key``); the mock serves
``tutor.testing.scenarios_v14`` (the question pipeline's requests by their fixed phrases) chained before
``tutor.testing.scenarios_v13`` (the chat loop). The browser test ``apps/web/e2e/v14-practice.spec.ts`` drives the same
scenario through the page; these tests pin the server side: event order, no answer on the wire before grading, the
repair and the dropped question, the follow-up guard, the library rows, mimic, the chat tool, guided learning,
cancel, and the spend of a set on both protocols.

The spend part also pins the usage order of both provider clients (the WP14-3a question): the labeled step of the
pipeline stops reading a stream at ``finish``, so a usage reported only after ``finish`` would be lost. Both clients
read the whole wire stream first and report usage (``ChatRequest.on_usage``, then the ``usage`` event) before the
``finish`` event, whatever order the wire has: OpenAI-compatible APIs send the ``include_usage`` chunk *after* the
``finish_reason`` chunk, Anthropic sends it in ``message_delta`` before ``message_stop``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tutor.testing import KEY, MockServer
from tutor.testing import scenarios_v13 as S13
from tutor.testing import scenarios_v14 as S
from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class Gate:
    """The scenario's ``sleep``: says when the mock is inside a slow question and holds it until released."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, seconds: float) -> None:
        self.entered.set()
        self.release.wait(timeout=seconds + 5)


@pytest.fixture
def gate() -> Gate:
    return Gate()


@pytest.fixture
def scenario(provider_mock: MockServer, gate: Gate) -> S.PracticeScenario:
    sc = S.PracticeScenario(sleep=gate)
    provider_mock.cfg.agent = provider_mock.cfg.agent_scenario = S.chain([S13.AgentScenario(), sc])
    return sc


@pytest.fixture
def app(tmp_path: Path, provider_mock: MockServer, scenario: S.PracticeScenario):
    from tutor.app import create_app
    from tutor.prep.config import load_settings

    settings = load_settings(data_dir=tmp_path / "data", tts="silent")
    with TestClient(create_app(settings)) as c:
        c.mock = provider_mock  # type: ignore[attr-defined]
        c.data_dir = tmp_path / "data"  # type: ignore[attr-defined]
        yield c


def connect(c: TestClient, *, kind: str = "anthropic", model: str | None = None) -> str:
    mock: MockServer = c.mock  # type: ignore[attr-defined]
    model = model or ("claude-haiku-5-5" if kind == "anthropic" else "deepseek-chat")
    base = mock.anthropic_base if kind == "anthropic" else mock.openai_base
    body: dict[str, Any] = {"name": f"mock {kind}", "kind": kind, "base_url": base, "api_key": KEY,
                            "preset": "custom_anthropic" if kind == "anthropic" else "custom"}
    r = c.post("/api/settings/connections", json=body)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert c.post(f"/api/settings/connections/{cid}/detect").status_code == 200
    r = c.put("/api/settings/roles", json={"assign": [{"role": "answerer", "binding": {"connection": cid, "model": model}}]})
    assert r.status_code == 200, r.text
    return cid


def sse(lines: list[str]) -> list[dict[str, Any]]:
    return [json.loads(x[5:]) for x in lines if x.startswith("data:")]


def turn(c: TestClient, sid: str, text: str = "", **body: Any) -> tuple[list[dict[str, Any]], str]:
    with c.stream("POST", f"/api/sessions/{sid}/turns", json={"text": text, **body}) as r:
        assert r.status_code == 200, r.read()
        lines = list(r.iter_lines())
    return sse(lines), "\n".join(lines)


def session(c: TestClient, mode: str = "practice", **body: Any) -> str:
    r = c.post("/api/sessions", json={"mode": mode, **body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def practice(c: TestClient, sid: str, topic: str = "等差数列", count: int = 3, **req: Any) -> tuple[list[dict[str, Any]], str]:
    return turn(c, sid, practice={"mode": "custom", "topic": topic, "count": count, **req})


def names(events: list[dict[str, Any]]) -> list[str]:
    return [e["t"] for e in events]


def cards(events: list[dict[str, Any]], kind: str | None = None) -> list[dict[str, Any]]:
    return [e["card"] for e in events if e["t"] == "card" and (kind is None or e["card"]["kind"] == kind)]


def paras(events: list[dict[str, Any]]) -> list[str]:
    return [e["text"] for e in events if e["t"] == "para"]


def done(events: list[dict[str, Any]]) -> str:
    assert events[-1]["t"] == "done"
    return events[-1]["reason"]


def requests(c: TestClient, stage: str | None = None) -> list[dict[str, Any]]:
    mock: MockServer = c.mock  # type: ignore[attr-defined]
    out = [e for e in mock.cfg.log if e["path"].endswith(("/v1/messages", "/chat/completions"))
           and isinstance(e["body"], dict)]
    return [e["body"] for e in out if stage is None or S.stage_of(e["body"]) == stage]


def last_cards(events: list[dict[str, Any]], kind: str = "practice") -> list[dict[str, Any]]:
    """The final state of each card (a card re-sent in place replaces the earlier one)."""
    by: dict[str, dict[str, Any]] = {}
    for e in events:
        if e["t"] == "card" and e["card"]["kind"] == kind:
            by[e["card"].get("question_id") or e["card"].get("set_id")] = e["card"]
    return list(by.values())


def db(c: TestClient, name: str) -> sqlite3.Connection:
    conn = sqlite3.connect(Path(c.data_dir) / name)  # type: ignore[attr-defined]
    conn.row_factory = sqlite3.Row
    return conn


def spend_rows(c: TestClient, scope: str) -> list[sqlite3.Row]:
    with db(c, "library.db") as conn:
        return conn.execute("SELECT * FROM spend WHERE scope = ?", (scope,)).fetchall()


SEED_PAPER = ("数列练习\n"
              "1. 等差数列 $\\{a_n\\}$ 中，$a_2=4$，$a_6=12$，求公差 $d$ 的值。\n"
              "2. 如图，在长方体 $ABCD-A_1B_1C_1D_1$ 中，$AB=2$，$AA_1=3$，求异面直线所成角的余弦值。\n"
              "3. 等比数列 $\\{b_n\\}$ 中，$b_1=3$，公比 $q=2$，求第 5 项 $b_5$ 的值。\n")


def seed_paper(c: TestClient) -> tuple[str, list[int]]:
    """A pasted paper of three questions, the second marked as having a figure; ``(paper id, question ids)``."""
    import time

    b = c.post("/api/library/imports", json={"options": {}}).json()
    assert c.post(f"/api/library/imports/{b['id']}/text", json={"text": SEED_PAPER, "title": "数列练习"}).status_code == 200
    assert c.post(f"/api/library/imports/{b['id']}/start").status_code == 200
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        papers = c.get("/api/library/papers?source=text").json()["items"]
        if papers and papers[0]["status"] == "ready":
            break
        time.sleep(0.1)
    pid = papers[0]["id"]
    with db(c, "library.db") as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM questions WHERE paper_id = ? ORDER BY ord", (pid,))]
        conn.execute("UPDATE questions SET has_figure = 1 WHERE id = ?", (ids[1],))
    assert len(ids) == 3, ids
    return pid, ids


def answer(c: TestClient, sid: str, card: dict[str, Any], text: str) -> tuple[dict[str, Any], str]:
    events, raw = turn(c, sid, quiz={"question_id": card["question_id"], "answer": text})
    graded = [x for x in cards(events) if x.get("question_id") == card["question_id"] and x.get("result")]
    assert graded, events
    return graded[-1], raw


SECRETS = tuple(S.EXPLANATIONS) + ("\\frac{9\\times(1+17)}{2}=81", "3+9\\times 4=39")


# ---------------------------------------------------------------- the scenario itself


def _chat_body(text: str) -> dict[str, Any]:
    return {"system": "……" + S13.AGENT_MARKER + "……", "messages": [{"role": "user", "content": text}]}


def test_chain_puts_practice_before_agent_and_falls_through() -> None:
    script = S.chain([S13.AgentScenario(), S.PracticeScenario()])
    r = script.next(_chat_body(S.CHAT_TRIGGER))
    assert [c.name for c in r.calls] == ["practice_questions"] and r.calls[0].args == {"topic": S.TOPIC_CHAT, "count": 2}
    r = script.next(_chat_body("考考我二面角"))
    assert [c.name for c in r.calls] == ["check_question"]  # the v1.3 scenario still answers its own triggers
    assert script.next({"system": "写一节课", "messages": [{"role": "user", "content": "x"}]}) is None
    plan = script.next({"system": S.PLAN_MARKER, "messages": [{"role": "user", "content":
                                                             "## 学生的请求\n等比数列\n- 题目数量：2"}]})
    body = json.loads(plan.text.split("\n", 1)[1])
    assert [t["topic"] for t in body["templates"]] == [S.B1.key, S.B2.key]


def test_the_command_line_registry_serves_practice_next_to_agent() -> None:
    from tutor.testing.scenarios import SCENARIOS
    from tutor.testing.scenarios_v13 import register as register_v13

    table = dict(SCENARIOS)
    register_v13(table)
    S.register(table)
    assert table["practice"]["agent"].order < getattr(table["agent"]["agent"], "order", 1)
    script = S.chain([table[n]["agent"] for n in ("agent", "practice")])
    assert script.next(_chat_body(S.CHAT_TRIGGER)).calls[0].name == "practice_questions"


# ---------------------------------------------------------------- the set, grading, the library, spend


def test_custom_set_in_order_no_answer_before_grading_graded_by_code_stored_and_spent(app: TestClient, caplog) -> None:
    connect(app)
    sid = session(app)
    events, raw = practice(app, sid)
    assert done(events) == "end"
    seq = [e["t"] if e["t"] != "stage" else f"stage:{e['stage']}:{e['state']}" for e in events]
    assert seq[:7] == ["turn", "stage:exploring:start", "tool", "tool_done", "para", "stage:exploring:end",
                       "stage:planning:start"]
    q = seq.index("stage:quizzing:start")
    assert seq[q + 1:q + 7] == ["progress", "card"] * 3
    assert seq[-3:] == ["card", "result", "done"] and cards(events)[-1]["kind"] == "practice_set"
    assert paras(events) == [S.PREFACE]
    assert [e["label"] for e in events if e["t"] == "progress"] == ["第 1/3 题", "第 2/3 题", "第 3/3 题"]

    # explore 2 (TOOL, FINISH) + plan 1 + 3 questions + 1 repair (A3's first JSON has no options)
    assert {k: len(requests(app, k)) for k in ("explore", "plan", "question", "repair")} == \
        {"explore": 2, "plan": 1, "question": 3, "repair": 1}
    (fixed,) = requests(app, "repair")
    assert "choice_options" in json.dumps(fixed, ensure_ascii=False)

    final = last_cards(events)
    assert [c["index"] for c in final] == [1, 2, 3] and all(c["library_question_id"] for c in final)
    assert [c["prompt"] for c in final] == [S.A1.question, S.A2.question, S.A3.question]
    assert all(c["verified"] for c in final)
    (set_card,) = cards(events, "practice_set")
    assert set_card["completed"] == 3 and set_card["requested"] == 3 and set_card["failed"] == 0
    assert set_card["paper_id"] and set_card["paper_title"].startswith("练习 · 等差数列")

    # nothing of an answer on the wire or in the stored thread before grading; no thinking anywhere
    thread = json.dumps(app.get(f"/api/sessions/{sid}").json(), ensure_ascii=False)
    for blob in (raw, thread):
        assert not any(s in blob for s in SECRETS) and S13.THINK not in blob

    # the library: one gen paper, three questions with keys, answers not searchable
    with db(app, "library.db") as conn:
        papers = conn.execute("SELECT id, source FROM papers WHERE source = 'gen'").fetchall()
        assert [p["id"] for p in papers] == [set_card["paper_id"]]
        keys = conn.execute("SELECT question_id, answer, verified, grader FROM gen_keys ORDER BY question_id").fetchall()
        assert [(k["answer"], k["verified"], k["grader"]) for k in keys] == \
            [("B", "ok", "choice"), ("\\frac{1}{2}", "ok", "judge"), ("C", "ok", "choice")]
    found = app.get("/api/library/questions", params={"find": "EXPL-A2"}).json()
    assert not found["items"]
    gen = app.get("/api/library/questions", params={"generated": "true"}).json()["items"]
    assert sorted(i["id"] for i in gen) == sorted(c["library_question_id"] for c in final)
    detail = app.get(f"/api/library/questions/{final[1]['library_question_id']}", params={"answer": 1}).json()
    assert detail["answer"] is None  # 「做过以后显示」

    # grading: by code, no model call; the graded card carries the answer and explanation
    before = len(requests(app))
    graded, _ = answer(app, sid, final[0], "B")
    assert graded["result"]["outcome"] == "right" and "EXPL-A1" in json.dumps(graded, ensure_ascii=False)
    graded, _ = answer(app, sid, final[1], "二分之一")
    assert graded["result"]["outcome"] == "right" and graded["result"]["grader"] == "judge", graded["result"]
    assert len(requests(app)) == before
    detail = app.get(f"/api/library/questions/{final[1]['library_question_id']}", params={"answer": 1}).json()
    assert detail["answer"]["source"] == "gen" and "EXPL-A2" in detail["answer"]["explanation"]

    # spend: the practice scope, today (unpriced: weighted tokens)
    rows = spend_rows(app, "practice")
    assert rows and sum(r["amount"] for r in rows) > 0 and rows[0]["ref"] == sid

    # logs: no topic, stem, answer or explanation
    for s in ("等差数列", "EXPL-", "a_3=5", "\\frac{1}{2}"):
        assert s not in caplog.text


def test_a_question_whose_verify_fails_twice_is_dropped(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, raw = practice(app, sid, topic="等比数列")
    assert done(events) == "end"
    final = last_cards(events)
    assert [c["prompt"] for c in final] == [S.B1.question, S.B2.question]
    (set_card,) = cards(events, "practice_set")
    assert (set_card["requested"], set_card["completed"], set_card["failed"]) == (3, 2, 1)
    assert [e["label"] for e in events if e["t"] == "progress"][-1].startswith("第 3/3 题没有出成")
    assert len(requests(app, "repair")) == 1 and "answer_fails_verify" in json.dumps(requests(app, "repair")[0],
                                                                                      ensure_ascii=False)
    assert S.B3.question not in raw and "EXPL-B3" not in raw
    with db(app, "library.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM gen_keys").fetchone()[0] == 2
        row = conn.execute("SELECT requested, completed, failed FROM gen_batches").fetchone()
        assert tuple(row) == (3, 2, 1)


# ---------------------------------------------------------------- the follow-up


def test_follow_up_before_grading_has_no_key_and_its_leak_is_replaced_after_grading_it_has(app: TestClient) -> None:
    from tutor.agentic.keyguard import KEY_LEAK_SAY

    connect(app)
    sid = session(app)
    events, _ = practice(app, sid)
    third = last_cards(events)[2]
    events, raw = turn(app, sid, "这道题怎么想？", followup=third["question_id"])
    assert done(events) == "end"
    assert paras(events) == [S.FOLLOW_PARAS[0], KEY_LEAK_SAY, S.FOLLOW_PARAS[2]]
    assert "$39$" not in raw and "选 C" not in raw
    (asked,) = requests(app, "followup")
    blob = json.dumps(asked, ensure_ascii=False)
    assert "Reference answer: (withheld" in blob and "Learner result:" not in blob and "EXPL-A3" not in blob

    graded, _ = answer(app, sid, third, "C")
    assert graded["result"]["outcome"] == "right"
    events, _ = turn(app, sid, "再讲讲", followup=third["question_id"])
    assert paras(events) == [S.FOLLOW_GRADED]
    blob = json.dumps(requests(app, "followup")[-1], ensure_ascii=False)
    assert "Reference answer: C" in blob and "EXPL-A3" in blob

    # what the browser test reads: GET /_mock/prompts names the stage and whether the key was sent (no text)
    import httpx

    infos = [p["practice"] for p in httpx.get(app.mock.url + "/_mock/prompts").json()]  # type: ignore[attr-defined]
    assert [i for i in infos if i and i["stage"] == "followup"] == [
        {"stage": "followup", "graded": False, "key": False}, {"stage": "followup", "graded": True, "key": True}]
    assert sum(1 for i in infos if i and i["stage"] == "repair") == 1


# ---------------------------------------------------------------- mimic and 「做这道题」


def test_mimic_a_paper_skips_explore_and_plan_and_the_figure_question(app: TestClient) -> None:
    connect(app)
    pid, ids = seed_paper(app)
    sid = session(app)
    events, raw = turn(app, sid, practice={"mode": "mimic", "paper_id": pid, "count": 3})
    assert done(events) == "end", events[-3:]
    assert not requests(app, "explore") and not requests(app, "plan")
    assert len(requests(app, "question")) == 2
    assert "参考题" in json.dumps(requests(app, "question")[0], ensure_ascii=False)
    (set_card,) = cards(events, "practice_set")
    assert set_card["completed"] == 2 and set_card["skipped"] == 1 and set_card["mode"] == "mimic"
    assert not any(e["t"] == "stage" and e["stage"] in ("exploring", "planning") for e in events)
    assert "EXPL-M" not in raw


def test_do_this_question_serves_the_stored_card_without_a_model(app: TestClient) -> None:
    cid = connect(app)
    sid = session(app)
    events, _ = practice(app, sid)
    lid = last_cards(events)[1]["library_question_id"]
    # no answerer at all: still served
    assert app.put("/api/settings/roles", json={"assign": [{"role": "answerer", "binding": None}]}).status_code == 200
    r = app.put(f"/api/settings/connections/{cid}", json={"name": "mock anthropic", "kind": "anthropic",
                                                          "base_url": app.mock.anthropic_base,  # type: ignore[attr-defined]
                                                          "preset": "custom_anthropic", "enabled": False})
    assert r.status_code == 200, r.text
    before = len(requests(app))
    other = session(app)
    events, raw = turn(app, other, practice={"mode": "mimic", "question_ids": [lid], "count": 1})
    assert done(events) == "end" and len(requests(app)) == before
    (card,) = last_cards(events)
    assert card["prompt"] == S.A2.question and card["library_question_id"] == lid and "EXPL-A2" not in raw
    graded, _ = answer(app, other, card, "0.5")
    assert graded["result"]["outcome"] == "right" and len(requests(app)) == before


# ---------------------------------------------------------------- the chat tool, guided learning


def test_chat_tool_streams_two_cards_in_the_same_turn(app: TestClient) -> None:
    connect(app)
    sid = session(app, mode="chat")
    events, raw = turn(app, sid, S.CHAT_TRIGGER)
    assert done(events) == "end"
    assert [e["t"] for e in events].count("turn") == 1
    final = last_cards(events)
    assert [c["prompt"] for c in final] == [S.D1.question, S.D2.question]
    (set_card,) = cards(events, "practice_set")
    assert set_card["completed"] == 2 and set_card["paper_id"]
    assert not requests(app, "explore") and len(requests(app, "plan")) == 1 and len(requests(app, "question")) == 2
    assert "EXPL-D" not in raw and S13.THINK not in raw
    rows = spend_rows(app, "chat")
    assert rows and sum(r["amount"] for r in rows) > 0  # the tool's set counts in the chat turn


def test_mastery_quiz_from_the_library_uses_the_library_key(app: TestClient) -> None:
    connect(app)
    sid = session(app)
    events, _ = practice(app, sid)
    lid = last_cards(events)[1]["library_question_id"]  # A2: 1/2, graded by the judge

    out = app.post("/api/mastery/topics/from-library", json={"topic_id": "math.solid.line_plane"}).json()
    msid = out["session_id"]
    events, _ = turn(app, msid, f"帮我把「{S13.M_POINT}」{S13.M_PLAN}。", stage="plan")
    assert S13.M_PLAN_DONE in paras(events)
    events, raw = turn(app, msid, f"用题库第 {lid} 题考我「{S13.M_POINT}」。", stage="learn")
    (card,) = [c for c in cards(events) if c["kind"] == "quiz"]
    assert card["prompt"] == S.A2.question and S.MODEL_STEM not in raw
    assert card.get("library_question_id") == lid
    events, raw = turn(app, msid, quiz={"question_id": card["question_id"], "answer": "二分之一"}, stage="learn")
    result = next(c["result"] for c in cards(events) if c.get("result"))
    assert result["outcome"] == "right" and result["grader"] == "judge", result  # the model's 80 was ignored
    assert S.MASTERY_GRADED in paras(events) and S13.THINK not in raw


# ---------------------------------------------------------------- cancel


def test_cancel_mid_set_keeps_the_shown_question_in_the_thread_and_the_library(app: TestClient, gate: Gate) -> None:
    connect(app)
    sid = session(app)
    got: dict[str, Any] = {}
    t = threading.Thread(target=lambda: got.update(events=practice(app, sid, topic="数列求和")[0]))
    t.start()
    assert gate.entered.wait(10)  # inside question 2
    tid = app.get(f"/api/sessions/{sid}/turns/current").json()["turn_id"]
    assert app.post(f"/api/sessions/{sid}/turns/{tid}/cancel").status_code == 204
    t.join(timeout=20)
    gate.release.set()
    assert done(got["events"]) == "cut"
    final = last_cards(got["events"])
    assert [c["prompt"] for c in final] == [S.S1.question]
    kinds = [m["kind"] for m in app.get(f"/api/sessions/{sid}").json()["messages"]]
    assert kinds.count("practice") == 1
    with db(app, "library.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM gen_keys").fetchone()[0] == 1


# ---------------------------------------------------------------- spend on both protocols (usage after finish)


@pytest.mark.parametrize("kind", ["anthropic", "openai"])
def test_a_set_records_spend_on_both_protocols(app: TestClient, kind: str) -> None:
    connect(app, kind=kind)
    sid = session(app)
    events, _ = practice(app, sid, count=2)
    assert done(events) == "end" and len(last_cards(events)) == 2
    sent = requests(app)
    assert len(sent) == 2 + 1 + 2
    if kind == "openai":
        assert all(b.get("stream_options", {}).get("include_usage") for b in sent)
    rows = spend_rows(app, "practice")
    assert len(rows) == 1 and rows[0]["ref"] == sid
    # every call counted: 25 input tokens a call (the mock's default) at least
    assert rows[0]["amount"] >= 25 * len(sent), rows[0]["amount"]


def _usage_round() -> Any:
    from tutor.testing.agent_script import Round

    return Round(text="``PLAN``\n{}", usage={"input_tokens": 1234, "output_tokens": 56})


@pytest.mark.parametrize("kind", ["anthropic", "openai"])
async def test_both_clients_report_usage_before_finish_whatever_the_wire_order(provider_mock: MockServer,
                                                                                 kind: str) -> None:
    """The real clients against the mock's wire: OpenAI sends the usage chunk after the ``finish_reason`` chunk,
    Anthropic in ``message_delta`` before ``message_stop``. Both clients report usage (callback, then the ``usage``
    event) before ``finish``; the labeled step, which stops at ``finish``, records it, and so does the adapter's
    spend callback."""
    import httpx

    from tutor.agentic.runtime.agentic.client import ProviderOpenAIAdapter
    from tutor.agentic.runtime.agentic.labeled_step import run_labeled_step
    from tutor.agentic.runtime.agentic.usage import UsageTracker
    from tutor.agentic.runtime.stream_bus import StreamBus
    from tutor.providers.anthropic import AnthropicChat
    from tutor.providers.base import ChatMsg, ChatRequest, ResolvedConnection
    from tutor.providers.openai_compat import OpenAICompatChat
    from tutor.testing.agent_script import AgentScript

    provider_mock.cfg.agent = AgentScript([_usage_round()])
    if kind == "openai":
        model = "deepseek-chat"
        conn = ResolvedConnection(id="o", name="O", kind="openai", base_url=provider_mock.openai_base, api_key=KEY)
        client: Any = OpenAICompatChat(conn)
        # the wire itself: finish_reason first, usage after it
        async with httpx.AsyncClient() as h:
            r = await h.post(provider_mock.openai_base + "/chat/completions",
                             headers={"Authorization": f"Bearer {KEY}"},
                             json={"model": model, "stream": True, "stream_options": {"include_usage": True},
                                   "messages": [{"role": "user", "content": "hi"}]})
        chunks = [json.loads(x[5:]) for x in r.text.splitlines() if x.startswith("data:") and x[5:].strip() != "[DONE]"]
        finish_at = next(i for i, c in enumerate(chunks) if c["choices"] and c["choices"][0].get("finish_reason"))
        usage_at = next(i for i, c in enumerate(chunks) if c.get("usage"))
        assert usage_at > finish_at
    else:
        model = "claude-haiku-5-5"
        conn = ResolvedConnection(id="a", name="A", kind="anthropic", base_url=provider_mock.anthropic_base,
                                  api_key=KEY)
        client = AnthropicChat(conn)

    seen: list[str] = []

    def on_usage(u: dict[str, int]) -> None:
        seen.append(f"usage-callback:{u['input_tokens']}")

    req = ChatRequest(model=model, system="s", messages=(ChatMsg(role="user", text="hi"),), max_tokens=200,
                      on_usage=on_usage)
    async for event in client.stream_events(req):
        seen.append(event.kind)
    tail = [k for k in seen if k not in ("text", "reasoning", "thinking")]
    assert tail == ["usage-callback:1234", "usage", "finish"], seen

    # through the pipeline's path: the adapter + the labeled step that stops reading at finish
    spent: list[dict[str, int]] = []
    adapter = ProviderOpenAIAdapter(client, model=model, on_usage=spent.append)
    tracker = UsageTracker(model=model)
    bus = StreamBus()
    await run_labeled_step(client=adapter, model=model, messages=[{"role": "user", "content": "hi"}],
                           completion_kwargs={"max_tokens": 200}, tool_schemas=None, allowed_labels=("PLAN",),
                           final_labels=frozenset({"PLAN"}), tool_label=None, stream=bus, source="t", stage="planning",
                           iter_meta={}, usage=tracker)
    await bus.close()
    assert [u["input_tokens"] for u in spent] == [1234]
    assert tracker.calls == 1 and tracker.prompt_tokens >= 1234 and tracker.completion_tokens == 56
    await client.aclose()


async def test_the_in_process_fake_reports_usage_before_finish_too() -> None:
    """``FakeChatClient`` (tutor.testing.agent_script) reports usage as the real clients do, so in-process tests of
    the pipeline record spend (it used to report after ``finish``)."""
    from tutor.providers.base import ChatMsg, ChatRequest
    from tutor.testing.agent_script import FakeChatClient

    seen: list[str] = []
    client = FakeChatClient([_usage_round()])
    req = ChatRequest(model="m", system="s", messages=(ChatMsg(role="user", text="hi"),), max_tokens=10,
                      on_usage=lambda u: seen.append("usage-callback"))
    async for event in client.stream_events(req):
        seen.append(event.kind)
        if event.kind == "finish":
            break
    assert [k for k in seen if k != "text"][-3:] == ["usage-callback", "usage", "finish"]
