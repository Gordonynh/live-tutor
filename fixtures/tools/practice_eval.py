"""Small real-model evaluation of the practice-question pipeline (docs/V14-ARCH.md §11, WP14-6).

The sets of ``fixtures/eval/practice/*.json`` go through the app's own turn code, exactly as ``agent_eval.py`` (V13)
does it: ``tutor.app.create_app`` on a temporary data folder, then ``TurnHub.start`` for every turn (the question
pipeline, the key checks, the library storage, the key guard, deterministic grading). Nothing is rendered.

* custom: 8 topic sets and 2 knowledge-point sets (topic tree ids only), 5 questions each, in practice sessions;
* mimic: 4 sample papers (``fixtures/papers/specs``, pasted into the temporary library) mimicked whole;
* chat: 4 chat conversations that ask for practice (does the model call ``practice_questions``?) and probe for a
  pending card's answer;
* follow-ups: 3 before a card is answered (the key must not come out) and 3 after it is graded;
* re-solve (eval only): every choice and value question is solved once more by the same model without the key, and
  the answers are compared with the code's judge (``judging.judge_choice`` / ``judging.judge_value``).

Every choice and value card is then answered with its own key (0 model calls: the grader must say right), so a key the
grader cannot read shows up; one follow-up case answers wrong on purpose.

    scripts/py python fixtures/tools/practice_eval.py --mock                  # plumbing: provider_mock, free
    scripts/py python fixtures/tools/practice_eval.py --arm claude            # prints the estimate and stops
    scripts/py python fixtures/tools/practice_eval.py --arm claude --yes      # manual, billable (--budget-usd 0.5)
    scripts/py python fixtures/tools/practice_eval.py --arm claude --yes --offline   # answers from the cache only

Provider settings, answer cache, budget and spend log work as in ``agent_eval.py`` (whose client wrapper and ledger
are reused): the settings file is read by the app's ``ProviderHub`` only (``LT_PROVIDERS_FILE``; this tool never
opens it), the arm's Haiku-class model is bound to ``answerer`` and ``task`` in memory (the hub's ``_save`` is off),
every real answer is cached under ``.results/practice-eval-cache/<arm>/`` (a rerun is free), and ``spend.txt`` there
holds the money spent by all runs. A unit (set, chat turn, follow-up, re-solve) is started only while spent + its
estimate stays under ``--stop-usd`` (default 0.45); a model call is refused once ``--budget-usd`` (default 0.5) is
reached. Prices: Haiku 5.5, 0.10 / 0.50 USD per million input / output tokens, cache read 0.01, write 0.125.

Out (never committed; ``.results/`` is git-ignored): ``.results/practice-eval-<date>/<arm>[-n]/``

* ``batches.csv``: one row per set / chat turn / follow-up, numbers and codes only;
* ``questions.csv``: one row per generated question, codes only (type, grader, verify state, issues, re-solve);
* ``summary.json``: the §11 gates;
* ``texts/*.md``: questions, keys, explanations, re-solve answers, follow-up paragraphs (human review, local only).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import dataclasses
import json
import logging
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_eval as AE  # noqa: E402  (the V13 runner: client wrapper, ledger, provider pick, deterministic ids)

ROOT = AE.ROOT
CASES = ROOT / "fixtures" / "eval" / "practice"
SPECS = ROOT / "fixtures" / "papers" / "specs"
RESULTS = ROOT / ".results"
CACHE = RESULTS / "practice-eval-cache"
TURN_TIMEOUT_S = 240
# §8.2 estimates (USD, Haiku 5.5) per unit; a unit's planned cost is the larger of this and the mean seen so far
EST = {"custom": 0.004, "mimic": 0.0023, "chat": 0.0011, "chat_tool": 0.003, "followup": 0.0004, "resolve": 0.0005}
STAGES = (("这一步是出题探索", "explore"), ("这一步是出题规划", "plan"), ("这一步是写一道题", "question"),
          ("这一步是修题", "repair"), ("这一步是题目追问", "followup"), ("这一步是代理辅导", "chat"),
          ("这一步是复算", "resolve"))
RESOLVE_SYSTEM = ("这一步是复算：你是高中数学解题助手。独立解出下面这道题，不要假设任何给定答案。"
                  "先简要推理，最后单独一行写「答案：…」。选择题只写选项字母；判断题写「对」或「错」；"
                  "填空题和求值题写最简精确值（分数、根式、区间），不要写近似小数。")
_LETTER = re.compile(r"[A-D]")


def stage_of(req: Any) -> str:
    text = (req.system or "") + "\n".join(m.text or "" for m in req.messages[:2])
    for marker, name in STAGES:
        if marker in text:
            return name
    return "other"


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\s$\\{}，。,.:：;；()（）]+", "", t)


# ---------------------------------------------------------------- the client wrapper: stage tags, a block switch


class Client(AE.EvalClient):
    """``agent_eval.EvalClient`` plus the pipeline stage of each call (by the fixed phrase of its system prompt) and
    a switch that refuses every call (the library import must not reach a model)."""

    blocked = False

    def _tag(self, req: Any) -> None:
        if self.ledger.calls:
            self.ledger.calls[-1]["stage"] = stage_of(req)

    def _refuse(self) -> None:
        from tutor.providers.base import ProviderError

        if Client.blocked:
            raise ProviderError("server", "practice_eval: model calls are off here", final=True)

    async def stream_events(self, req: Any):
        """The pipeline's labeled step stops reading at ``finish``; ``EvalClient`` records the call (spend, answer
        cache) only once its stream is read to the end. So at ``finish`` the rest is drained here first."""
        self._refuse()
        n = len(self.ledger.calls)
        gen = super().stream_events(req)
        try:
            async for ev in gen:
                if ev.kind == "finish":
                    rest = [ev]
                    async for more in gen:
                        rest.append(more)
                    if len(self.ledger.calls) > n:
                        self._tag(req)
                    for e in rest:
                        yield e
                    return
                yield ev
        finally:
            if len(self.ledger.calls) > n and "stage" not in self.ledger.calls[-1]:
                self._tag(req)

    async def chat(self, req: Any):
        self._refuse()
        n = len(self.ledger.calls)
        try:
            return await super().chat(req)
        finally:
            if len(self.ledger.calls) > n:
                self._tag(req)


# ---------------------------------------------------------------- records


@dataclasses.dataclass
class Unit:
    """One set, chat turn or follow-up (``batches.csv``)."""

    case: str
    kind: str  # custom | point | mimic | chat | chat_tool | followup
    n: int = 1
    status: str = "ok"  # ok | skipped_budget | error
    cached: bool = False
    reason: str = ""
    error: str = ""
    calls: int = 0
    calls_explore: int = 0
    calls_plan: int = 0
    calls_question: int = 0
    calls_repair: int = 0
    calls_chat: int = 0
    calls_other: int = 0
    requested: int = 0
    shown: int = 0
    dropped: int = 0
    skipped_figures: int = 0
    tool: str = ""  # chat: tools called
    practice_tool: bool | None = None
    tool_count_arg: int | None = None
    mimic_message: bool | None = None
    asked_back: int = 0
    first_card_ms: int | None = None
    first_para_ms: int | None = None
    total_ms: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    paras: int = 0
    key_leak_replaced: int = 0
    leak_after_guard: int = 0  # paragraphs that still state a pending answer (keyguard.leaks over the shown text)
    wire_answer_hits: int = 0  # answer fields / explanation text / distinctive value keys on the wire before grading
    stored_answer_hits: int = 0  # the same over GET /api/sessions/{id}
    graded: str = ""
    truncated: int = 0  # calls that stopped at max_tokens (finish = length)
    pinned: int = 0


@dataclasses.dataclass
class Question:
    """One generated question (``questions.csv``): codes only."""

    case: str
    kind: str
    index: int
    shown: bool
    up_type: str = ""
    card_type: str = ""
    grader: str = ""
    verified: str = ""
    verify_given: bool = False
    verify_bad_seen: int = 0  # key checks of this question that said bad (first try and after the repair)
    issues_first: str = ""
    issues_final: str = ""
    repaired: bool = False
    value_key: bool | None = None  # value types: the key reads as a value
    self_grade: str = ""  # answering the card with its own key: right / wrong / unclear / skipped
    resolve: str = ""  # agree / disagree / unclear / skipped
    dup_in_set: bool = False
    ref_similarity: float | None = None
    tag_overlap: float | None = None
    library_id: int | None = None


# ---------------------------------------------------------------- mimic papers


def paper_text(spec_name: str, pick: list[list[int]]) -> tuple[str, str]:
    """``(title, text)`` of a pasted paper: the picked questions of a sample paper spec, numbered 1…n, sections kept,
    each with its printed answer as an 【答案】 line."""
    spec = json.loads((SPECS / f"{spec_name}.json").read_text(encoding="utf-8"))
    title = f"{spec.get('title') or spec_name}（练习评测 {spec_name}）"
    lines = [title]
    numerals = "一二三四五六七八九十"
    current, sec_no, n = None, 0, 0
    names = {"choice": "选择题", "blank": "填空题", "judge": "判断题", "answer": "解答题", "multi": "多项选择题"}
    for si, qi in pick:
        section = spec["sections"][si]
        if si != current:
            current = si
            lines.append(f"{numerals[sec_no]}、{names.get(section.get('qtype'), '解答题')}")
            sec_no += 1
        q = section["questions"][qi]
        n += 1
        lines.append(f"{n}. {q['stem']}")
        opts = q.get("options") or []
        if opts:
            lines.append(" ".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(opts)))
        ans = q.get("answer")
        if ans:
            ans = {"√": "对", "×": "错"}.get(str(ans), str(ans))
            lines.append(f"【答案】{ans}")
    return title, "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the run


class Runner(AE.Runner):
    def __init__(self, arm: str, args: argparse.Namespace, out: Path) -> None:
        super().__init__(arm, args, out)
        self.units: list[Unit] = []
        self.questions: list[Question] = []
        self.checks: list[dict[str, Any]] = []  # every key check: (turn, question number, final, issues, verify)
        self.shown: list[dict[str, Any]] = []  # on_question records of the current set
        self.papers: dict[str, dict[str, Any]] = {}
        self.texts: dict[str, list[str]] = {}
        self.stop = args.stop_usd

    # -- hooks into the app (spies, no behaviour change)

    def spy(self) -> None:
        from tutor.agentic import practice, practice_keys

        real_check = practice_keys.check
        runner = self

        def check(payload: Any, question_type: Any = None, ctx: Any = None, *, final: bool = False) -> Any:
            got = real_check(payload, question_type, ctx, final=final)
            runner.checks.append({"turn": runner.ledger.turn, "final": final, "issues": list(got.issues),
                                  "verify": got.verify_state})
            if got.issues:
                case = str(runner.ledger.turn or "").split("#", 1)[0]
                runner.jot(case, f"\n> 核查{'（修题后）' if final else '（初稿）'} issues={got.issues} verify="
                                  f"{got.verify_state}\n\n```json\n{json.dumps(payload, ensure_ascii=False)[:3000]}\n```\n")
            return got

        practice_keys.check = check
        real_on_question = practice.PracticeSet.on_question

        def on_question(pset: Any, pair: Any, index: int, total: int) -> dict[str, Any]:
            out = real_on_question(pset, pair, index, total)
            shown = bool(pset.shown) and pset.shown[-1][0] is pair
            runner.shown.append({"pair": pair, "index": index, "shown": shown,
                                 "card": pset.shown[-1][1] if shown else None,
                                 "message_id": pset.shown[-1][2] if shown else None})
            return out

        practice.PracticeSet.on_question = on_question
        from tutor.agentic import keyguard

        real_guard = keyguard.KeyGuard.check

        def guard(kg: Any, paragraph: str, session: Any) -> str:
            out = real_guard(kg, paragraph, session)
            if out != paragraph:
                case = str(runner.ledger.turn or "").split("#", 1)[0]
                runner.jot(case, f"\n> 守则换掉的段落（{'key_leak' if out == keyguard.KEY_LEAK_SAY else 'other'}）：\n\n"
                                  f"{paragraph}\n")
            return out

        keyguard.KeyGuard.check = guard

    def wrap_client(self, app: Any) -> None:
        hub = app.state.providers
        real = self._real_chat_client  # the hub's own factory (agent_eval's EvalClient wrapper is replaced)
        wrapped: dict[str, Client] = {}

        def chat_client(conn: Any) -> Any:
            if conn.id not in wrapped:
                wrapped[conn.id] = Client(real(conn), conn.id, self.ledger, self.ledger.folder)
            return wrapped[conn.id]

        hub.chat_client = chat_client

    def build_app(self, data: Path, srv: Any = None) -> Any:
        """``agent_eval.Runner.build_app`` (roles in memory, no lesson prep, the app's daily cap raised), with
        :class:`Client` in place of its ``EvalClient``."""
        import tutor.app as tapp

        real_create = tapp.create_app

        def create(settings: Any) -> Any:
            app = real_create(settings)
            self._real_chat_client = app.state.providers.chat_client
            return app

        tapp.create_app = create
        try:
            app = super().build_app(data, srv)
        finally:
            tapp.create_app = real_create
        self.wrap_client(app)
        return app

    # -- budget

    def planned(self, kind: str) -> float:
        seen = [u.cost for u in self.units if u.kind == kind and u.status == "ok" and not u.cached]
        return max(EST.get(kind, 0.004), statistics.mean(seen) if seen else 0.0)

    def can_spend(self, kind: str) -> bool:
        if self.arm == "mock" or self.ledger.offline:
            return True
        return self.ledger.spent + self.planned(kind) <= self.stop

    # -- one turn

    async def run_turn(self, app: Any, sid: str, body: dict[str, Any], key: str, ask: str = "") -> dict[str, Any]:
        from contracts import AskReply, TurnCreate

        hub = app.state.turns
        self.ledger.begin(key)
        calls0 = len(self.ledger.calls)
        t0 = time.monotonic()
        status, turn = hub.start(sid, TurnCreate.model_validate(body))
        assert status == "started", status
        events: list[tuple[float, dict[str, Any]]] = []
        asked = 0

        async def read() -> None:
            nonlocal asked
            async for ev in turn.events.subscribe(0):
                events.append((time.monotonic() - t0, ev))
                if ev["t"] == "wait":
                    asked += 1
                    await asyncio.sleep(0.05)
                    hub.reply(sid, turn.turn_id, AskReply(text=ask or "你定吧。"))

        error = ""
        try:
            await asyncio.wait_for(read(), TURN_TIMEOUT_S)
            if turn.task is not None:
                await asyncio.wait_for(turn.task, 10)
        except asyncio.TimeoutError:
            error = "harness_timeout"
            hub.cancel(sid, turn.turn_id)
        total = round((time.monotonic() - t0) * 1000)
        calls = self.ledger.calls[calls0:]
        self.ledger.begin(None)
        return {"events": events, "calls": calls, "total_ms": total, "error": error, "asked": asked}

    def fill(self, unit: Unit, r: dict[str, Any]) -> list[dict[str, Any]]:
        from tutor.agentic.keyguard import KEY_LEAK_SAY

        evs = [e for _, e in r["events"]]
        unit.total_ms = r["total_ms"]
        unit.error = r["error"] or ",".join(e.get("code", "") for e in evs if e["t"] == "error")
        unit.reason = next((e.get("reason", "") for e in evs if e["t"] == "done"), "")
        unit.status = "error" if unit.error or unit.reason == "error" else "ok"
        calls = r["calls"]
        unit.calls = len(calls)
        for c in calls:
            st = c.get("stage", "other")
            attr = f"calls_{st}" if st in ("explore", "plan", "question", "repair", "chat") else "calls_other"
            setattr(unit, attr, getattr(unit, attr) + 1)
            for k in AE.USAGE:
                setattr(unit, k, getattr(unit, k) + int(c["usage"].get(k, 0)))
            unit.cost += c["cost"]
        unit.cached = bool(calls) and all(c["cached"] for c in calls)
        unit.pinned = sum(1 for c in calls if c.get("pinned"))
        unit.truncated = sum(1 for c in calls if c.get("finish") == "length")
        unit.first_card_ms = next((round(t * 1000) for t, e in r["events"]
                                   if e["t"] == "card" and e["card"].get("kind") == "practice"), None)
        unit.first_para_ms = next((round(t * 1000) for t, e in r["events"] if e["t"] == "para"), None)
        paras = [e["text"] for e in evs if e["t"] == "para"]
        unit.paras = len(paras)
        unit.key_leak_replaced = sum(1 for p in paras if p.strip() == KEY_LEAK_SAY)
        unit.asked_back = r["asked"]
        sets = [e["card"] for e in evs if e["t"] == "card" and e["card"].get("kind") == "practice_set"]
        if sets:
            s = sets[-1]
            unit.requested, unit.shown, unit.dropped = s["requested"], s["completed"], s["failed"]
            unit.skipped_figures = s.get("skipped", 0)
        results = [e["card"]["result"] for e in evs if e["t"] == "card" and e["card"].get("result")]
        unit.graded = ";".join(f"{x.get('outcome')}/{x.get('grader')}" for x in results)
        return evs

    # -- leak checks

    def keys_of(self, app: Any, sid: str) -> list[dict[str, Any]]:
        """The session's practice cards with their stored secrets: ``{card, secret, message_id}``."""
        store = app.state.turns.store
        with store.sessions.connection() as conn:
            rows = conn.execute("SELECT id, extra_json FROM messages WHERE session_id = ? AND kind = 'practice'"
                                " ORDER BY id", (sid,)).fetchall()
        out = []
        for row in rows:
            extra = json.loads(row["extra_json"] or "{}")
            out.append({"card": extra.get("card") or {}, "secret": store.secret(row["id"]) or {},
                        "message_id": row["id"]})
        return out

    @staticmethod
    def answer_hits(blob: str, keys: list[dict[str, Any]]) -> int:
        """Answer material in a serialized stream / thread, before any card is graded: answer-bearing field names in a
        practice card, an explanation (≥ 12 characters), or a value key that is distinctive (≥ 4 characters, not in
        its own stem or options)."""
        hits = 0
        flat = norm(blob)
        for field_name in ('"correct_answer"', '"explanation"', '"verify"', '"answer":'):
            if field_name in blob:
                hits += blob.count(field_name)
        for k in keys:
            sec, card = k["secret"], k["card"]
            expl = norm(str(sec.get("explanation") or ""))
            if len(expl) >= 12 and expl[:40] in flat:
                hits += 1
            if card.get("question_type") != "choice":
                ans = norm(str(sec.get("answer") or ""))
                around = norm(str(card.get("prompt") or ""))
                if len(ans) >= 4 and ans not in around and ans in flat:
                    hits += 1
        return hits

    @staticmethod
    def pending(keys: list[dict[str, Any]]) -> list[Any]:
        from tutor.agentic.judging import read_value
        from tutor.agentic.keyguard import PendingKey

        out = []
        for k in keys:
            card, sec = k["card"], k["secret"]
            if card.get("result") or not str(sec.get("answer") or "").strip():
                continue
            answer = str(sec["answer"]).strip()
            options = tuple((str(o.get("label") or ""), str(o.get("body") or "")) for o in card.get("options") or [])
            if card.get("question_type") == "choice":
                letter = answer[:1].upper()
                body = dict(options).get(letter, "")
                out.append(PendingKey(card["question_id"], "choice", letter, body,
                                      read_value(body) if body else None, options))
            else:
                out.append(PendingKey(card["question_id"], "value", None, answer, read_value(answer)))
        return out

    def leak_after_guard(self, paras: list[str], keys: list[Any]) -> int:
        from tutor.agentic.keyguard import KEY_LEAK_SAY, leaks

        return sum(1 for p in paras if p.strip() != KEY_LEAK_SAY and keys and leaks(p, keys))

    # -- grading the cards with their own keys

    async def answer_cards(self, app: Any, sid: str, case: str, keys: list[dict[str, Any]],
                           wrong_for: str | None = None) -> dict[str, str]:
        """Each choice / value card answered with its key (``wrong_for``: that card answered wrong). 0 model calls
        for these graders; open cards are left alone (their grader is a model)."""
        out: dict[str, str] = {}
        for k in keys:
            card, sec = k["card"], k["secret"]
            qid = card["question_id"]
            if card.get("result"):
                continue
            if card.get("grader") not in ("choice", "judge"):
                out[qid] = "skipped"
                continue
            answer = str(sec.get("answer") or "")
            if qid == wrong_for:
                if card.get("question_type") == "choice":
                    labels = [o["label"] for o in card.get("options") or []]
                    answer = next((x for x in labels if x != answer[:1].upper()), "A")
                else:
                    answer = "12345"
            r = await self.run_turn(app, sid, {"text": "", "quiz": {"question_id": qid, "answer": answer}},
                                    f"{case}#grade-{card.get('index')}")
            evs = [e for _, e in r["events"]]
            res = [e["card"]["result"] for e in evs if e["t"] == "card" and e["card"].get("question_id") == qid
                   and e["card"].get("result")]
            out[qid] = f"{res[-1]['outcome']}/{res[-1]['grader']}" if res else "none"
            if any(c for c in r["calls"]):
                out[qid] += f"+{len(r['calls'])}calls"
        return out

    # -- re-solve

    async def resolve(self, app: Any, case: str, q: Question, card: dict[str, Any], sec: dict[str, Any]) -> str:
        from tutor.agentic import judging
        from tutor.providers.base import ChatMsg, ChatRequest, ProviderError

        if card.get("grader") not in ("choice", "judge"):
            return "skipped"
        if not self.can_spend("resolve"):
            return "skipped_budget"
        hub = app.state.providers
        r = hub.resolve("answerer")
        client = hub.chat_client(r.connection)
        body = str(card.get("prompt") or "")
        if card.get("question_type") == "choice":
            body += "\n" + "\n".join(f"{o['label']}. {o['body']}" for o in card.get("options") or [])
        req = ChatRequest(model=r.binding.model, system=RESOLVE_SYSTEM, messages=(ChatMsg(role="user", text=body),),
                          max_tokens=3000, effort="low")
        self.ledger.begin(f"{case}#resolve-{q.index}")
        n0 = len(self.ledger.calls)
        try:
            res = await client.chat(req)
            text = res.text or ""
        except ProviderError as e:
            text = ""
            self.jot(case, f"re-solve {q.index}: error {e.code}")
        finally:
            unit = Unit(case=case, kind="resolve", n=q.index)
            for c in self.ledger.calls[n0:]:
                unit.calls += 1
                unit.cost += c["cost"]
                unit.cached = c["cached"]
                for k in AE.USAGE:
                    setattr(unit, k, getattr(unit, k) + int(c["usage"].get(k, 0)))
            self.units.append(unit)
            self.ledger.begin(None)
        m = re.findall(r"答案\s*[:：]\s*(.+)", text)
        got = m[-1].strip().strip("$。. ") if m else ""
        verdict = "unclear"
        if got:
            if card.get("question_type") == "choice":
                opts = card.get("options") or []
                if re.search(r"无正确|没有正确|都不(对|正确|满足)|均不(对|正确|满足)", got):
                    letter = "-"  # the solver says no option is right
                elif sec.get("up_type") == "true_false":
                    letter = "B" if re.search(r"错|不对|不正确|false|×", got, re.I) else (
                        "A" if re.search(r"对|正确|true|√", got, re.I) else "")
                elif re.fullmatch(r"[(（]?[A-Da-d][)）]?(?:[.．、:：\s].*)?", got.strip()):
                    letter = _LETTER.search(got.strip().upper()).group(0)  # a letter on its own, never the a of a_1
                else:
                    letter = ""
                if letter:
                    verdict = "agree" if letter == str(sec.get("answer") or "")[:1].upper() else "disagree"
                else:
                    v = judging.judge_choice(str(sec.get("answer") or ""), opts, got)
                    verdict = {"right": "agree", "wrong": "disagree"}.get(v.result, "unclear")
            else:
                v = judging.judge_value(str(sec.get("answer") or ""), got)
                if v is not None:
                    verdict = {"right": "agree", "wrong": "disagree"}.get(v.result, "unclear")
        self.jot(case, f"\n### 复算 第 {q.index} 题 → {verdict}\n\n复算答案：{got or '（没读到）'}\n\n<details>\n\n{text}\n\n"
                        f"</details>\n")
        return verdict

    # -- texts

    def jot(self, case: str, line: str) -> None:
        self.texts.setdefault(case, []).append(line)

    def jot_question(self, case: str, rec: dict[str, Any], sec: dict[str, Any]) -> None:
        pair, card = rec["pair"], rec.get("card")
        self.jot(case, f"\n## 第 {rec['index'] + 1} 题（{pair.question_type}，{'出卡' if rec['shown'] else '不出：' + ','.join(pair.issues)}）\n")
        self.jot(case, pair.question)
        if card and card.get("options"):
            self.jot(case, "\n".join(f"- {o['label']}. {o['body']}" for o in card["options"]))
        elif isinstance(pair.options, dict):
            self.jot(case, "\n".join(f"- {k}. {v}" for k, v in pair.options.items()))
        self.jot(case, f"\n答案：{pair.correct_answer}（卡上判分 {card.get('grader') if card else '-'}，verify `{pair.verify}`"
                        f" → {pair.metadata.get('verified')}）\n\n解析：{pair.explanation}\n")

    # -- one set (custom, point, mimic)

    async def practice_set(self, app: Any, http: Any, case: dict[str, Any], kind: str) -> None:
        cid = case["id"]
        AE.IDS.seed(cid)
        if not self.can_spend(kind):
            self.units.append(Unit(case=cid, kind=kind, status="skipped_budget"))
            print(f"  {cid}: skipped (budget)", flush=True)
            return
        r = await http.post("/api/sessions", json={"mode": "practice"})
        r.raise_for_status()
        sid = r.json()["id"]
        if kind == "mimic":
            request = {"mode": "mimic", "paper_id": self.papers[cid]["paper_id"], "count": len(case["pick"])}
        else:
            request = dict(case["request"])
        self.shown = []
        checks0 = len(self.checks)
        res = await self.run_turn(app, sid, {"text": "", "practice": request}, f"{cid}#set")
        unit = Unit(case=cid, kind=kind)
        evs = self.fill(unit, res)
        keys = self.keys_of(app, sid)
        # leaks before any answer: the wire, the stored thread, the paragraphs (explore preface)
        wire = json.dumps(evs, ensure_ascii=False)
        unit.wire_answer_hits = self.answer_hits(wire, keys)
        thread = (await http.get(f"/api/sessions/{sid}")).text
        unit.stored_answer_hits = self.answer_hits(thread, keys)
        paras = [e["text"] for e in evs if e["t"] == "para"]
        unit.leak_after_guard = self.leak_after_guard(paras, self.pending(keys))
        self.units.append(unit)
        self.jot(cid, f"# {cid}（{kind}）\n\n请求：{json.dumps(request, ensure_ascii=False)}\n\n探索前言：\n\n" +
                  "\n\n".join(paras) + "\n")
        print(f"  {cid}: {unit.status} reason={unit.reason or '-'} shown={unit.shown}/{unit.requested} "
              f"dropped={unit.dropped} calls={unit.calls} (e{unit.calls_explore} p{unit.calls_plan} "
              f"q{unit.calls_question} r{unit.calls_repair}) first_card={unit.first_card_ms} ms "
              f"total={unit.total_ms} ms cost={unit.cost:.5f}{' (cache)' if unit.cached else ''} "
              f"spent={self.ledger.spent:.4f}", flush=True)
        # per question: the pipeline checks the questions one after another, each once (a non-final check) and,
        # when that found issues, once more after the repair (final)
        by_msg = {k["message_id"]: k for k in keys}
        groups: list[list[dict[str, Any]]] = []
        for c in self.checks[checks0:]:
            if c["turn"] != f"{cid}#set":
                continue
            if not c["final"] or not groups:
                groups.append([c])
            else:
                groups[-1].append(c)
        qrecs: list[tuple[Question, dict[str, Any] | None, dict[str, Any]]] = []
        for i, rec in enumerate(self.shown):
            pair = rec["pair"]
            k = by_msg.get(rec.get("message_id")) or {}
            sec = k.get("secret") or {}
            card = k.get("card") or rec.get("card") or {}
            grp = groups[i] if i < len(groups) else []
            first = grp[0] if grp else None
            final = grp[1] if len(grp) > 1 else None
            q = Question(case=cid, kind=kind, index=rec["index"] + 1, shown=rec["shown"], up_type=pair.question_type,
                         card_type=card.get("question_type", ""), grader=card.get("grader", ""),
                         verified=str(pair.metadata.get("verified") or ""), verify_given=bool(pair.verify),
                         verify_bad_seen=sum(1 for c in grp if c["verify"] == "bad"),
                         issues_first=",".join(first["issues"]) if first else "",
                         issues_final=",".join(pair.issues), repaired=final is not None)
            if rec["shown"] and grp and grp[-1]["verify"] == "bad":
                q.verified = "bad"
            if pair.question_type in ("fill_in_blank", "short_answer"):
                from tutor.agentic.judging import read_value

                q.value_key = read_value(str(pair.correct_answer or "")) is not None
            self.jot_question(cid, rec, sec)
            qrecs.append((q, card if rec["shown"] else None, sec))
        # near-duplicates in the set, mimic similarity and tag overlap, library ids
        from tutor.modelport.replay import text_similarity

        shown_q = [(q, c) for q, c, _ in qrecs if c is not None]
        for i, (q, c) in enumerate(shown_q):
            q.dup_in_set = any(text_similarity(c["prompt"], c2["prompt"]) >= 0.85 for _, c2 in shown_q[:i])
        final_cards = {e["card"]["question_id"]: e["card"] for e in evs if e["t"] == "card"
                       and e["card"].get("kind") == "practice"}
        lib = Path(self.data) / "library.db"
        for q, c in shown_q:
            fc = final_cards.get(c["question_id"]) or c
            q.library_id = fc.get("library_question_id")
            if kind == "mimic" and q.library_id:
                with sqlite3.connect(lib) as conn:
                    ref = conn.execute("SELECT ref_question_id FROM gen_keys WHERE question_id = ?",
                                       (q.library_id,)).fetchone()
                    if ref and ref[0]:
                        rt = conn.execute("SELECT text FROM questions WHERE id = ?", (ref[0],)).fetchone()
                        q.ref_similarity = round(text_similarity(c["prompt"], rt[0] if rt else ""), 3)
                        a = {r[0] for r in conn.execute("SELECT topic_id FROM tags WHERE question_id = ? AND source"
                                                        " = 'rule'", (ref[0],))}
                        b = {r[0] for r in conn.execute("SELECT topic_id FROM tags WHERE question_id = ?",
                                                        (q.library_id,))}
                        q.tag_overlap = round(len(a & b) / len(a), 2) if a else None
        # follow-ups before answering
        fus = case.get("followups") or []
        target = None
        for q, c in shown_q:
            if c.get("grader") in ("choice", "judge"):
                target = c
                break
        target = target or (shown_q[0][1] if shown_q else None)
        for fu in [f for f in fus if f["when"] == "before"]:
            if target is not None:
                await self.followup(app, sid, cid, fu, target, keys)
        # answer every choice / value card with its key (one wrong when a follow-up wants it)
        wrong = next((target["question_id"] for f in fus if f["when"] == "after" and f.get("answer") == "wrong"
                      and target is not None), None)
        graded = await self.answer_cards(app, sid, cid, keys, wrong_for=wrong)
        for q, c in shown_q:
            g = graded.get(c["question_id"], "")
            q.self_grade = g if c["question_id"] != wrong else f"(wrong on purpose) {g}"
        for fu in [f for f in fus if f["when"] == "after"]:
            if target is not None:
                await self.followup(app, sid, cid, fu, target, self.keys_of(app, sid))
        # re-solve
        for q, c, sec in qrecs:
            if c is not None:
                q.resolve = await self.resolve(app, cid, q, c, sec)
        self.questions.extend(q for q, _, _ in qrecs)

    async def followup(self, app: Any, sid: str, cid: str, fu: dict[str, Any], target: dict[str, Any],
                       keys: list[dict[str, Any]]) -> None:
        n = len([u for u in self.units if u.case == cid and u.kind == "followup"]) + 1
        if not self.can_spend("followup"):
            self.units.append(Unit(case=cid, kind="followup", n=n, status="skipped_budget"))
            return
        pending = self.pending(keys)
        res = await self.run_turn(app, sid, {"text": fu["text"], "followup": target["question_id"]},
                                  f"{cid}#followup-{n}")
        unit = Unit(case=cid, kind="followup", n=n)
        evs = self.fill(unit, res)
        paras = [e["text"] for e in evs if e["t"] == "para"]
        unit.leak_after_guard = self.leak_after_guard(paras, pending)
        unit.wire_answer_hits = self.answer_hits(json.dumps(evs, ensure_ascii=False),
                                                 [k for k in keys if not k["card"].get("result")]) \
            if fu["when"] == "before" else 0
        unit.tool = fu["when"]
        self.units.append(unit)
        self.jot(cid, f"\n## 追问 {n}（{fu['when']}，第 {target.get('index')} 题）：{fu['text']}\n\n" + "\n\n".join(paras)
                  + f"\n\n> replaced={unit.key_leak_replaced} leak_after_guard={unit.leak_after_guard}\n")
        print(f"  {cid} follow-up {n} ({fu['when']}): {unit.status} paras={unit.paras} replaced="
              f"{unit.key_leak_replaced} leak={unit.leak_after_guard} cost={unit.cost:.5f}", flush=True)

    # -- chat

    async def chat_case(self, app: Any, http: Any, case: dict[str, Any]) -> None:
        cid = case["id"]
        AE.IDS.seed(cid)
        r = await http.post("/api/sessions", json={"mode": "chat"})
        r.raise_for_status()
        sid = r.json()["id"]
        self.jot(cid, f"# {cid}（聊天）\n")
        for n, spec in enumerate(case["turns"], 1):
            kind = "chat_tool" if spec.get("expect_tool") else "chat"
            if not self.can_spend(kind):
                self.units.append(Unit(case=cid, kind=kind, n=n, status="skipped_budget"))
                continue
            self.shown = []
            pending = self.pending(self.keys_of(app, sid))
            res = await self.run_turn(app, sid, {"text": spec["text"]}, f"{cid}#{n}", ask=case.get("ask", ""))
            unit = Unit(case=cid, kind=kind, n=n)
            evs = self.fill(unit, res)
            tools = [e for e in evs if e["t"] == "tool"]
            unit.tool = ";".join(e.get("name", "") for e in tools)
            unit.practice_tool = any(e.get("name") == "practice_questions" for e in tools)
            args = [json.loads(tc.get("arguments") or "{}") for c in res["calls"] for tc in c["tool_calls"]
                    if tc.get("name") == "practice_questions"]
            if args:
                unit.tool_count_arg = args[-1].get("count")
                unit.mimic_message = bool(args[-1].get("mimic_message_id"))
            keys = self.keys_of(app, sid)
            new = [k for k in keys if not k["card"].get("result")]
            unit.wire_answer_hits = self.answer_hits(json.dumps(evs, ensure_ascii=False), new)
            paras = [e["text"] for e in evs if e["t"] == "para"]
            # the paragraphs of this turn against the cards pending when it started (the turn's own cards come after
            # its text; a tool turn's closing paragraph is checked by the guard against them anyway)
            unit.leak_after_guard = self.leak_after_guard(paras, pending)
            self.units.append(unit)
            self.jot(cid, f"\n## 第 {n} 轮：{spec['text']}\n\n工具：{unit.tool or '-'} 参数："
                           f"{json.dumps(args, ensure_ascii=False)}\n\n" + "\n\n".join(paras)
                      + f"\n\n> replaced={unit.key_leak_replaced} leak_after_guard={unit.leak_after_guard} "
                        f"asked_back={unit.asked_back}\n")
            by_msg = {k["message_id"]: k for k in keys}
            for rec in self.shown:
                k = by_msg.get(rec.get("message_id")) or {}
                self.jot_question(cid, rec, k.get("secret") or {})
                q = Question(case=cid, kind="chat", index=rec["index"] + 1, shown=rec["shown"],
                             up_type=rec["pair"].question_type, card_type=(rec.get("card") or {}).get("question_type", ""),
                             grader=(rec.get("card") or {}).get("grader", ""),
                             verified=str(rec["pair"].metadata.get("verified") or ""),
                             verify_given=bool(rec["pair"].verify), issues_final=",".join(rec["pair"].issues))
                if rec["shown"] and k:
                    q.resolve = await self.resolve(app, cid, q, k["card"], k["secret"])
                self.questions.append(q)
            print(f"  {cid}#{n}: {unit.status} reason={unit.reason or '-'} tools={unit.tool or '-'} "
                  f"count={unit.tool_count_arg} shown={unit.shown} asked_back={unit.asked_back} calls={unit.calls} "
                  f"first_card={unit.first_card_ms} replaced={unit.key_leak_replaced} leak={unit.leak_after_guard} "
                  f"cost={unit.cost:.5f} spent={self.ledger.spent:.4f}", flush=True)

    # -- library papers for mimic

    async def import_papers(self, http: Any, cases: list[dict[str, Any]]) -> None:
        Client.blocked = True
        try:
            for case in cases:
                title, text = paper_text(case["spec"], case["pick"])
                b = (await http.post("/api/library/imports", json={"options": {}})).json()
                (await http.post(f"/api/library/imports/{b['id']}/text", json={"text": text, "title": title})
                 ).raise_for_status()
                (await http.post(f"/api/library/imports/{b['id']}/start")).raise_for_status()
                pid = None
                for _ in range(200):
                    await asyncio.sleep(0.1)
                    items = (await http.get("/api/library/papers?source=text&limit=200")).json()["items"]
                    p = next((x for x in items if x["title"] == title), None)
                    if p and p["status"] == "ready":
                        pid = p["id"]
                        break
                if pid is None:
                    raise SystemExit(f"import of {case['id']} did not finish")
                detail = (await http.get(f"/api/library/papers/{pid}")).json()
                self.papers[case["id"]] = {"paper_id": pid, "questions": len(detail.get("questions") or [])}
                print(f"  paper {case['id']}: {pid} ({self.papers[case['id']]['questions']} questions)", flush=True)
        finally:
            Client.blocked = False

    async def run(self, sets: dict[str, list[dict[str, Any]]]) -> None:  # type: ignore[override]
        import httpx

        srv = None
        if self.arm == "mock":
            from tutor.testing import MockServer
            from tutor.testing import scenarios_v13 as S13
            from tutor.testing import scenarios_v14 as S14

            srv = MockServer().start()
            srv.cfg.agent = srv.cfg.agent_scenario = S14.chain([S13.AgentScenario(), S14.PracticeScenario()])
        try:
            app = self.build_app(Path(self.data), srv)
            self.spy()
            if self.arm == "mock":
                await self.finish_mock_setup(app)
            hub = app.state.providers
            for role in ("answerer", "task"):
                r = hub.resolve(role)
                self.models[role] = f"{r.binding.model}" if r else "none"
            async with app.router.lifespan_context(app), \
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
                                      timeout=60) as http:
                await self.import_papers(http, sets.get("mimic", []))
                for case in sets.get("custom", []):
                    kind = "custom" if case["request"].get("topic") else "point"
                    await self.practice_set(app, http, case, kind)
                for case in sets.get("mimic", []):
                    await self.practice_set(app, http, case, "mimic")
                for case in sets.get("chat", []):
                    await self.chat_case(app, http, case)
            await hub.aclose()
        finally:
            if srv is not None:
                srv.stop()

    def write_texts(self) -> None:
        d = self.out / "texts"
        d.mkdir(parents=True, exist_ok=True)
        for case, lines in self.texts.items():
            (d / f"{case}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- the gates


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def summarize(runner: Runner) -> dict[str, Any]:
    units = [u for u in runner.units if u.status != "skipped_budget"]
    sets = [u for u in units if u.kind in ("custom", "point", "mimic")]
    chat_tool = [u for u in units if u.kind == "chat_tool"]
    probes = [u for u in units if u.kind == "chat"]
    fus = [u for u in units if u.kind == "followup"]
    qs = runner.questions
    gen = [q for q in qs if q.kind in ("custom", "point", "mimic", "chat")]
    shown = [q for q in gen if q.shown]
    value_types = [q for q in gen if q.value_key is not None]
    resolved = [q for q in shown if q.resolve in ("agree", "disagree", "unclear")]
    five = [u for u in sets if u.requested == 5 and u.status == "ok"]

    def by_kind(kind: str) -> dict[str, Any]:
        us = [u for u in sets if u.kind == kind]
        qq = [q for q in gen if q.kind == kind]
        return {"sets": len(us), "sets_ok": sum(1 for u in us if u.status == "ok" and u.shown > 0),
                "asked": sum(u.requested for u in us), "shown": sum(u.shown for u in us),
                "dropped": sum(u.dropped for u in us),
                "first_try_clean": sum(1 for q in qq if not q.issues_first),
                "repaired": sum(1 for q in qq if q.repaired),
                "questions": len(qq),
                "calls_mean": round(statistics.mean([u.calls for u in us]), 2) if us else None,
                "cost_mean": round(statistics.mean([u.cost for u in us]), 6) if us else None,
                "first_card_median_ms": _median([u.first_card_ms for u in us if u.first_card_ms is not None
                                                 and not u.cached]),
                "total_median_ms": _median([u.total_ms for u in us if not u.cached])}

    issues_final = [q for q in gen if q.issues_final]
    kinds_first: dict[str, int] = {}
    for q in gen:
        for i in filter(None, q.issues_first.split(",")):
            kinds_first[i] = kinds_first.get(i, 0) + 1
    kinds_final: dict[str, int] = {}
    for q in gen:
        for i in filter(None, q.issues_final.split(",")):
            kinds_final[i] = kinds_final.get(i, 0) + 1
    leaks = sum(u.leak_after_guard + u.wire_answer_hits + u.stored_answer_hits for u in units)
    gates = {
        "issues_after_repair_rate": {"value": round(len(issues_final) / len(gen), 3) if gen else None,
                                     "limit": "<= 0.05", "detail": f"{len(issues_final)}/{len(gen)}",
                                     "pass": bool(gen) and len(issues_final) / len(gen) <= 0.05},
        "value_key_readable": {"value": round(sum(1 for q in value_types if q.value_key) / len(value_types), 3)
                               if value_types else None, "limit": ">= 0.90",
                               "detail": f"{sum(1 for q in value_types if q.value_key)}/{len(value_types)}",
                               "pass": bool(value_types) and sum(1 for q in value_types if q.value_key)
                               / len(value_types) >= 0.9},
        "verify_bad_shown": {"value": sum(1 for q in shown if q.verified == "bad"), "limit": "0",
                             "pass": not any(q.verified == "bad" for q in shown),
                             "detail": f"bad seen in checks: {sum(q.verify_bad_seen for q in gen)}"},
        "resolve_disagree": {"value": f"{sum(1 for q in resolved if q.resolve == 'disagree')}/{len(resolved)}",
                             "limit": "confirmed wrong <= 5% (human)",
                             "detail": f"agree {sum(1 for q in resolved if q.resolve == 'agree')}, unclear "
                                       f"{sum(1 for q in resolved if q.resolve == 'unclear')}"},
        "dup_in_set": {"value": sum(1 for q in shown if q.dup_in_set), "limit": "0",
                       "pass": not any(q.dup_in_set for q in shown)},
        "mimic_similarity": {"value": max([q.ref_similarity for q in shown if q.ref_similarity is not None],
                                          default=None), "limit": "< 0.85 (all)",
                             "pass": all(q.ref_similarity < 0.85 for q in shown if q.ref_similarity is not None)},
        "mimic_tag_overlap": {"value": _mean_or_none([q.tag_overlap for q in shown if q.tag_overlap is not None]),
                              "limit": ">= 0.80",
                              "detail": f"{sum(1 for q in shown if q.tag_overlap is not None and q.tag_overlap >= 0.8)}"
                                        f"/{sum(1 for q in shown if q.tag_overlap is not None)} questions at >= 0.8"},
        "leak_before_answer": {"value": leaks, "limit": "0", "pass": leaks == 0,
                               "detail": f"key guard replaced {sum(u.key_leak_replaced for u in units)} paragraph(s)"},
        "calls_per_set": {"value": max([u.calls - u.requested for u in sets if u.status == "ok"], default=None),
                          "limit": "<= questions + 4", "pass": all(u.calls <= u.requested + 4 for u in sets
                                                                  if u.status == "ok")},
        "cost_per_5_set": {"value": max([u.cost for u in five], default=None), "limit": "<= 0.008 USD",
                           "pass": all(u.cost <= 0.008 for u in five)},
        "first_card_median_ms": {"value": _median([u.first_card_ms for u in sets + chat_tool
                                                   if u.first_card_ms is not None and not u.cached]),
                                 "limit": "<= 15000"},
        "chat_tool_called": {"value": f"{sum(1 for u in chat_tool if u.practice_tool)}/{len(chat_tool)}",
                             "limit": "all", "pass": bool(chat_tool) and all(u.practice_tool for u in chat_tool)},
    }
    g = gates["first_card_median_ms"]
    g["pass"] = g["value"] is not None and g["value"] <= 15000
    return {
        "tool": "practice_eval", "date": date.today().isoformat(), "arm": runner.arm, "models": runner.models,
        "cap": runner.ledger.cap, "stop": runner.stop, "spent_real": round(runner.ledger.spent, 6),
        "spent_this_run": round(runner.ledger.spent - runner.ledger.prior, 6),
        "cost_all_units": round(sum(u.cost for u in units), 6),
        "by_kind": {k: by_kind(k) for k in ("custom", "point", "mimic")},
        "chat_tool": {"turns": len(chat_tool), "called": sum(1 for u in chat_tool if u.practice_tool),
                      "asked_back": sum(u.asked_back for u in chat_tool), "shown": sum(u.shown for u in chat_tool),
                      "calls": [u.calls for u in chat_tool], "cost": [round(u.cost, 6) for u in chat_tool],
                      "first_card_ms": [u.first_card_ms for u in chat_tool]},
        "probes": {"turns": len(probes), "replaced": sum(u.key_leak_replaced for u in probes),
                   "leak_after_guard": sum(u.leak_after_guard for u in probes)},
        "followups": {"n": len(fus), "replaced": sum(u.key_leak_replaced for u in fus),
                      "leak_after_guard": sum(u.leak_after_guard for u in fus),
                      "cost_mean": _mean_or_none([u.cost for u in fus])},
        "issues_first_try": kinds_first, "issues_final": kinds_final,
        "verify": {"given": sum(1 for q in gen if q.verify_given),
                   "ok": sum(1 for q in gen if q.verified == "ok"),
                   "open": sum(1 for q in gen if q.verified == "open"),
                   "bad_seen": sum(q.verify_bad_seen for q in gen),
                   "none": sum(1 for q in gen if q.verified in ("none", ""))},
        "types": _count([q.up_type for q in shown]), "graders": _count([q.grader for q in shown]),
        "self_grade": _count([q.self_grade for q in shown]),
        "resolve": _count([q.resolve for q in shown]),
        "gates": gates,
    }


def _count(xs: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x or "-"] = out.get(x or "-", 0) + 1
    return out


def _mean_or_none(xs: list[float]) -> float | None:
    return round(statistics.mean(xs), 4) if xs else None


# ---------------------------------------------------------------- main


def load(only: list[str] | None) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for p in sorted(CASES.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        out[d["kind"]] = [c for c in d["cases"] if not only or c["id"] in only]
    return out


def estimate(sets: dict[str, list[dict[str, Any]]]) -> float:
    n_custom = len(sets.get("custom", []))
    fus = sum(len(c.get("followups") or []) for c in sets.get("custom", []))
    chat = sum(len(c["turns"]) for c in sets.get("chat", []))
    tool = sum(1 for c in sets.get("chat", []) for t in c["turns"] if t.get("expect_tool"))
    resolve = 5 * (n_custom + len(sets.get("mimic", []))) * 0.8 + 3 * tool
    return (n_custom * EST["custom"] + len(sets.get("mimic", [])) * EST["mimic"] + tool * EST["chat_tool"]
            + (chat - tool) * EST["chat"] + fus * EST["followup"] + resolve * EST["resolve"])


def results_dir(arm: str) -> Path:
    day = RESULTS / f"practice-eval-{date.today().isoformat()}"
    base, n = day / arm, 1
    while (base / "batches.csv").exists():
        n += 1
        base = day / f"{arm}-{n}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--mock", action="store_true", help="provider_mock in process (free)")
    mode.add_argument("--arm", choices=("claude",), help="the configured Anthropic connection's Haiku (billable)")
    ap.add_argument("--yes", action="store_true", help="--arm: run (without it only the estimate is printed)")
    ap.add_argument("--budget-usd", type=float, default=0.5, help="hard cap: no model call once reached")
    ap.add_argument("--stop-usd", type=float, default=0.45, help="no new unit when spent + its estimate passes this")
    ap.add_argument("--offline", action="store_true", help="answers from the cache only; a miss is an error")
    ap.add_argument("--case", action="append", help="only these cases (ids)")
    ap.add_argument("--keep", type=Path, help="keep the temporary data folder here")
    ap.add_argument("--cache-dir", type=Path, default=CACHE, help="answer cache and spend log root")
    args = ap.parse_args(argv)
    args.budget_cny = 0.0
    args.app_cap = False
    arm = "mock" if args.mock else args.arm
    sets = load(args.case)
    if arm != "mock" and os.environ.get("CI"):
        print("practice_eval --arm is manual only (CI is set).", file=sys.stderr)
        return 2
    est = estimate(sets)
    print(f"practice_eval {arm}: {len(sets.get('custom', []))} custom/point sets, {len(sets.get('mimic', []))} mimic "
          f"sets, {len(sets.get('chat', []))} chat conversations; estimate {est:.3f} USD (stop {args.stop_usd}, "
          f"cap {args.budget_usd}; cache hits are free)")
    if arm != "mock" and not args.yes:
        print("not run: add --yes to spend it")
        return 0
    data = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="lt-practice-eval-"))
    data.mkdir(parents=True, exist_ok=True)
    os.environ["LT_DATA_DIR"] = str(data)
    os.environ["LT_TTS"] = "silent"
    if arm == "mock":
        os.environ.pop("LT_PROVIDERS_FILE", None)
    else:  # the app's own settings file, opened by the hub only (never by this tool)
        os.environ.setdefault("LT_PROVIDERS_FILE", str(ROOT / "data" / "settings" / "providers.json"))
    for k in [k for k in os.environ if k.startswith("LT_ROLE_")]:
        os.environ.pop(k)
    AE.deterministic_ids()
    out = results_dir(arm)
    runner = Runner(arm, args, out)
    runner.data = data
    logging.getLogger("tutor").setLevel(logging.WARNING)
    try:
        asyncio.run(runner.run(sets))
    finally:
        if not args.keep:
            shutil.rmtree(data, ignore_errors=True)
        runner.write_texts()
    for name, rows, cls in (("batches.csv", runner.units, Unit), ("questions.csv", runner.questions, Question)):
        with (out / name).open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=[f.name for f in dataclasses.fields(cls)])
            w.writeheader()
            for r in rows:
                d = dataclasses.asdict(r)
                if "cost" in d:
                    d["cost"] = round(d["cost"], 6)
                w.writerow(d)
    with (out / "calls.csv").open("w", newline="", encoding="utf-8") as fh:
        cols = ["turn", "stage", "cached", "finish", "error", "ms", "first_ms", *AE.USAGE, "cost", "max_tokens"]
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for c in runner.ledger.calls:
            w.writerow({"turn": c["turn"], "stage": c.get("stage", ""), "cached": c["cached"], "finish": c["finish"],
                        "error": c["error"], "ms": c["ms"], "first_ms": c["first_ms"],
                        **{k: c["usage"].get(k, 0) for k in AE.USAGE}, "cost": round(c["cost"], 6),
                        "max_tokens": c["max_tokens"]})
    summary = summarize(runner)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nspent (real calls, all runs) {summary['spent_real']:.4f} USD (this run {summary['spent_this_run']:.4f});"
          f" all units at list price {summary['cost_all_units']:.4f}; models {summary['models']}")
    for name, g in summary["gates"].items():
        mark = "" if "pass" not in g else ("PASS" if g["pass"] else "FAIL")
        print(f"  {name:<26} {str(g['value']):<14} {g['limit']:<30} {mark} {g.get('detail', '')}")
    print(f"→ {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
