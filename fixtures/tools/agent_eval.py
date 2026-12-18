"""Small real-model evaluation of the agent chat and guided learning (docs/V13-ARCH.md §11, WP13-11).

The turns of ``fixtures/eval/agent/*.json`` (4 chat conversations × 4 turns, 2 guided-learning paths × 5 turns) go
through the app's own turn code: ``tutor.app.create_app`` on a temporary data folder, then ``TurnHub.start`` for every
turn (the loop, the project's tools, the real vet marks, the leak guard, deterministic grading, the guided-learning
seams), one turn at a time. Nothing is rendered.

    scripts/py python fixtures/tools/agent_eval.py --mock                    # plumbing: provider_mock, no key, free
    scripts/py python fixtures/tools/agent_eval.py --arm claude              # prints the estimate and stops
    scripts/py python fixtures/tools/agent_eval.py --arm claude --yes        # manual, billable (--budget-usd 0.5)
    scripts/py python fixtures/tools/agent_eval.py --arm bailian --yes       # manual, billable (--budget-cny 1)
    scripts/py python fixtures/tools/agent_eval.py --arm claude --yes --offline   # answers from the cache only

``--arm``    the provider the user configured on the settings page, read the way the app reads it: the app's own
             ``ProviderHub`` on ``LT_PROVIDERS_FILE`` (the settings file's path, never opened here) and its keyless
             ``view()``. ``claude`` picks the Haiku-class model of the Anthropic connection, ``bailian`` the cheapest
             qwen (``qwen-flash``) of the DashScope connection, for both the ``answerer`` and the ``task`` role. The
             choice is set **in memory for this run only**: the hub's ``_save`` is disabled, so the settings file is
             never written. Refused when ``CI`` is set.
``--app-cap`` keep the app's own daily tutoring cap (by default the run raises it in its temporary library so it
             cannot stop a turn part way); a turn it stops ends with ``done.reason=cap`` (``app_cap_hits``).
``--mock``   ``tutor.testing.provider_mock`` in process (the ``agent`` scenario registered; these texts trigger none of
             its phrases, so every turn is the mock's ordinary reply). **A mock pass says nothing about quality.**

Spend: before the run the estimate is printed (§11's token counts at Haiku 5.5's price: chat 0.0011, guided 0.0017
USD a turn, +0.0016 for a path's first turn; Bailian 0.005 / 0.012 CNY). A turn is only started while the money spent so far plus the larger of that estimate
and the mean of the turns of its kind so far stays within the cap; a model call is refused outright once the cap is
reached; the money spent counts over all runs of an arm (``.results/agent-eval-cache/<arm>/spend.txt``; ``--cache-dir``
starts a fresh answer cache and spend log, e.g. to recheck a new code version without replaying old answers). Every model
answer is written to the answer cache (``.results/agent-eval-cache/<arm>/``, key = the request with ids and clock
times masked; an answer naming ids the request does not hold is not replayed); a rerun reads it and costs nothing
(``--offline``: a cache miss is an error instead of a call, and the turn budget is not applied). To make reruns send
the same requests, the tutor's own ``uuid4`` ids and the mastery quiz's option shuffle are drawn from generators
seeded per conversation. ``pins.json`` maps each position (conversation, turn, n-th call) to the answer really
given there; with ``--offline`` a request that still differs (e.g. an option order from a run before the seeding)
is answered by position and counted in the ``pinned`` column. Times measured on cached turns are replay times, not
model latency. Prices are the arm's list price (Haiku 5.5: 0.10 / 0.50 / 0.1× read / 1.25× write USD per million tokens;
qwen-flash 0.15 / 1.5 / 0.2× / 1.25× CNY), so the numbers are estimates: the gateway's bill is the truth.

Out (never committed; ``.results/`` is git-ignored): ``.results/agent-eval-<date>/<arm>[-n]/``

* ``turns.csv``: one row per turn, numbers and codes only (no question, answer, tool argument or model text);
* ``summary.json``: the §11 thresholds, the model calls, the history check (do later turns replay earlier turns'
  thinking blocks, and did the API accept them), the guards;
* ``texts/<conversation>-<n>.md``: what the student sent, the paragraphs as shown, the cards, the tool calls with
  their arguments, the vet marks: for the human review (§11), local only.

The temporary data folder holds sessions.db / learner.db / library.db and the p03-poll lesson (prepared with the
replay model, no provider). The ``data/`` folder is not touched; with ``--arm`` the settings file is only read, by
the hub.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import dataclasses
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "fixtures" / "eval" / "agent"
RESULTS = ROOT / ".results"
CACHE = RESULTS / "agent-eval-cache"
LESSON = "p03-poll"
TOOL_VERSION = 1

# per arm: list price per million tokens (uncached input, output, cache read, cache write), unit, per-turn estimates
# (Claude: Haiku 5.5, $0.10 / $0.50, read 0.1×, write 1.25×; V13-EVAL first priced it at Haiku 4.5's $1 / $5, and the
# per-turn estimates are §8's token counts at the corrected price)
HAIKU_5_5 = (0.10, 0.50, 0.01, 0.125)
ARMS: dict[str, dict[str, Any]] = {
    "claude": {"unit": "usd", "price": HAIKU_5_5, "est": {"chat": 0.0011, "mastery": 0.0017, "first": 0.0016},
               "cap": 0.5},
    "bailian": {"unit": "cny", "price": (0.15, 1.5, 0.03, 0.1875), "est": {"chat": 0.005, "mastery": 0.012, "first": 0.0},
                "cap": 1.0},
    "mock": {"unit": "usd", "price": HAIKU_5_5, "est": {"chat": 0.0, "mastery": 0.0, "first": 0.0},
             "cap": 0.0},
}
MOCK_MODEL = "claude-haiku-5-5"
TURN_TIMEOUT_S = 180
USAGE = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")
_ID = re.compile(r"\b(?=[0-9a-z_-]*\d)[0-9a-z_-]*[0-9a-f]{8,}[0-9a-z_-]*\b", re.I)
_CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?")
_EPOCH = re.compile(r"\b1[6-9]\d{8}(?:\.\d+)?\b")


# ---------------------------------------------------------------- deterministic ids

IDS = __import__("random").Random(0)
SHUFFLE = __import__("random").Random(0)  # its own stream, so the ids stay what they were without it


def deterministic_shuffle() -> None:
    """The mastery quiz shuffles choice options with a fresh ``random.Random()``; here it draws its seed from ``SHUFFLE``
    so the same turns give the same option order (and the same requests) again."""
    import random

    from tutor.agentic.capabilities.mastery import tools

    real = tools._shuffle_choice_options

    def shuffle(options: Any, expected: str, _rng: Any) -> Any:
        return real(options, expected, random.Random(SHUFFLE.getrandbits(64)))

    tools._shuffle_choice_options = shuffle


def deterministic_ids() -> None:
    """``uuid.uuid4`` called from the tutor's own modules (session, turn, path and question ids) draws from ``IDS``,
    reseeded per conversation, so a rerun of the same turns sends the same requests and the answer cache replays
    answers that name the same ids. Calls from other packages (the HTTP clients) keep the real generator."""
    import uuid

    real = uuid.uuid4

    def uuid4() -> uuid.UUID:
        if str(sys._getframe(1).f_globals.get("__name__", "")).startswith("tutor."):
            return uuid.UUID(int=IDS.getrandbits(128), version=4)
        return real()

    uuid.uuid4 = uuid4  # type: ignore[assignment]


# ---------------------------------------------------------------- fixtures


def load_cases(only: list[str] | None = None) -> list[dict[str, Any]]:
    cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(CASES.glob("*.json"))]
    return [c for c in cases if not only or c["id"] in only]


def plain(text: str) -> str:
    """Text as compared against ``final``: no blanks, ``$``, ``\\left``/``\\right``, braces; ``\\frac{a}{b}`` → a/b."""
    s = text or ""
    s = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", s)
    s = s.replace("\\alpha", "α").replace("\\left", "").replace("\\right", "").replace("\\,", "")
    s = re.sub(r"[\s$]", "", s)
    return s.replace("{", "").replace("}", "")


def gives_final(paragraphs: list[str], patterns: list[str]) -> bool:
    body = plain("\n".join(paragraphs))
    return any(re.search(p, body) for p in patterns)


# ---------------------------------------------------------------- the recording, caching, budgeted client


def _jsonable(x: Any) -> Any:
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: _jsonable(getattr(x, f.name)) for f in dataclasses.fields(x) if f.name != "on_usage"}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    return x


def request_key(req: Any, label: str) -> str:
    """The cache key: the request as JSON with ids, clock times and epoch stamps masked (they differ run to run)."""
    body = _jsonable(req)
    body.pop("timeout_s", None)
    raw = json.dumps({"label": label, "req": body, "v": TOOL_VERSION}, ensure_ascii=False, sort_keys=True)
    raw = _EPOCH.sub("<ts>", _CLOCK.sub("<clock>", _ID.sub("<id>", raw)))
    if os.environ.get("AGENT_EVAL_DUMP"):
        d = Path(os.environ["AGENT_EVAL_DUMP"])
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{hashlib.sha256(raw.encode()).hexdigest()[:32]}.json").write_text(raw, encoding="utf-8")
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class Ledger:
    """Every model call of the run: who asked (the current turn), what it cost, whether it came from the cache."""

    def __init__(self, arm: str, cap: float, offline: bool, folder: Path | None = None) -> None:
        self.arm, self.cap, self.offline = arm, cap, offline
        self.folder = folder or CACHE / arm
        self.price, self.unit = ARMS[arm]["price"], ARMS[arm]["unit"]
        self.calls: list[dict[str, Any]] = []
        self.turn: str | None = None
        # real calls only, across runs: every real call left exactly one answer in the cache, so the cache is the
        # record of what this arm has spent so far (the cap holds for all runs together)
        # (an answer that was replaced in the cache would be missed, so the running total is also kept in
        # ``spend.txt`` next to the answers and that file wins)
        self.spend_file = self.folder / "spend.txt"
        try:
            self.prior = float(self.spend_file.read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            self.prior = self.cache_spend(self.folder)
        self.spent = self.prior
        # positions (``<case>#<turn>#<n-th call of the turn>``) -> cache key of the real answer given there: with
        # --offline a request that changed in a detail the key does not mask (an option order the app shuffles at
        # random) is answered by the call that was really made at that position ("pinned" in the record)
        self.pins_file = self.folder / "pins.json"
        try:
            self.pins: dict[str, str] = json.loads(self.pins_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.pins = {}
        self.turn_calls = 0
        self.tool_ids: dict[str, str] = {}  # tool call id -> turn key that produced it

    def begin(self, turn: str | None) -> None:
        self.turn, self.turn_calls = turn, 0

    def position(self) -> str:
        self.turn_calls += 1
        return f"{self.turn}#{self.turn_calls}"

    def pin(self, pos: str, key: str) -> None:
        if self.arm == "mock":
            return
        self.pins[pos] = key
        self.pins_file.parent.mkdir(parents=True, exist_ok=True)
        self.pins_file.write_text(json.dumps(self.pins, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    def cache_spend(self, folder: Path) -> float:
        total = 0.0
        for f in folder.glob("*.json") if folder.is_dir() else []:
            try:
                total += self.cost(json.loads(f.read_text(encoding="utf-8")).get("usage") or {})
            except ValueError:
                continue
        return total

    def cost(self, usage: dict[str, int]) -> float:
        p = self.price
        return (usage.get("input_tokens", 0) * p[0] + usage.get("output_tokens", 0) * p[1]
                + usage.get("cache_read_tokens", 0) * p[2] + usage.get("cache_write_tokens", 0) * p[3]) / 1e6


class EvalClient:
    """Wraps one connection's ``ToolChatClient``: answer cache, budget, and a record of every call."""

    def __init__(self, inner: Any, label: str, ledger: Ledger, cache_dir: Path) -> None:
        self.inner, self.label, self.ledger, self.cache_dir = inner, label, ledger, cache_dir
        self.name = getattr(inner, "name", "anthropic")

    def takes_tools(self, model: str) -> bool:
        return self.inner.takes_tools(model)

    async def aclose(self) -> None:
        await self.inner.aclose()

    # -- helpers

    def _path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def _fits(self, path: Path, req: Any) -> bool:
        """A cached answer is only replayed when every id it writes in its tool calls (a knowledge point, a question
        id: masked in the key) is one this request has: an answer written for another run's path is not reused."""
        saved = json.loads(path.read_text(encoding="utf-8"))
        args = " ".join(str(c.get("arguments") or "") for c in saved.get("tool_calls") or [])
        ids = set(_ID.findall(args))
        if not ids:
            return True
        body = json.dumps(_jsonable(req), ensure_ascii=False)
        return all(i in body for i in ids)

    def _lookup(self, req: Any, key: str, pos: str) -> tuple[Path | None, bool]:
        """``(cached answer, pinned)``: by the request first, then (offline only) by the position."""
        path = self._path(key)
        if path.is_file() and self._fits(path, req):
            return path, False
        pinned = self.ledger.pins.get(pos)
        if self.ledger.offline and pinned and self._path(pinned).is_file():
            return self._path(pinned), True
        return None, False

    def _check_budget(self) -> None:
        from tutor.providers.base import ProviderError

        if self.ledger.offline:
            raise ProviderError("server", "评测：--offline 时回答缓存里没有这一问", final=True)
        if self.ledger.cap and self.ledger.spent >= self.ledger.cap:
            raise ProviderError("server", "评测：已到花费上限，不再调用", final=True)

    def _history(self, req: Any) -> dict[str, int]:
        """Assistant tool-call messages of earlier turns (known by their tool call ids) and of this turn, and how many
        of each carry no signed thinking block."""
        out = {"hist_tool_msgs": 0, "hist_no_thinking": 0, "cur_tool_msgs": 0, "cur_no_thinking": 0}
        for m in req.messages:
            if m.role != "assistant" or not m.tool_calls:
                continue
            owner = self.ledger.tool_ids.get(m.tool_calls[0].id)
            where = "cur" if owner is None or owner == self.ledger.turn else "hist"
            out[f"{where}_tool_msgs"] += 1
            out[f"{where}_no_thinking"] += int(not m.thinking)
        return out

    def _record(self, req: Any, *, kind: str, usage: dict[str, int], cached: bool, t0: float, first: float | None,
                tool_calls: list[dict[str, Any]], thinking: int, finish: str | None, error: str | None = None,
                detail: str = "", pinned: bool = False) -> None:
        cost = self.ledger.cost(usage)
        if not cached:
            self.ledger.spent += cost
            if self.ledger.arm != "mock":
                self.ledger.spend_file.parent.mkdir(parents=True, exist_ok=True)
                self.ledger.spend_file.write_text(f"{self.ledger.spent:.6f} {self.ledger.unit}\n", encoding="utf-8")
        for tc in tool_calls:
            if tc.get("id"):
                self.ledger.tool_ids.setdefault(tc["id"], self.ledger.turn or "")
        self.ledger.calls.append({
            "turn": self.ledger.turn, "kind": kind, "loop": bool(req.tools), "model": req.model, "cached": cached,
            "pinned": pinned,
            "usage": usage, "cost": cost, "ms": round((time.monotonic() - t0) * 1000),
            "first_ms": round((first - t0) * 1000) if first is not None else None, "finish": finish, "error": error,
            "error_detail": detail[:400], "tool_calls": tool_calls, "thinking_out": thinking, "tool_choice": req.tool_choice,
            "max_tokens": req.max_tokens, "messages": len(req.messages), **self._history(req)})

    # -- the three entry points

    async def stream_events(self, req: Any):
        from tutor.providers.base import ChatEvent, ProviderError, ThinkingBlock

        key = request_key(req, self.label)
        pos = self.ledger.position()
        found, pinned = self._lookup(req, key, pos)
        path = self._path(key)
        t0, first = time.monotonic(), None
        if found is not None:
            saved = json.loads(found.read_text(encoding="utf-8"))
            usage = saved.get("usage") or {}
            if req.on_usage is not None and usage:
                req.on_usage(dict(usage))
            for ev in saved["events"]:
                block = ev.pop("block", None)
                yield ChatEvent(**ev, block=ThinkingBlock(**block) if block else None)
            self._record(req, kind="stream", usage=usage, cached=True, t0=t0, first=t0,
                         tool_calls=saved.get("tool_calls") or [], thinking=saved.get("thinking", 0),
                         finish=saved.get("finish"), pinned=pinned)
            return
        self._check_budget()
        events: list[dict[str, Any]] = []
        usage: dict[str, int] = {}
        calls: dict[int, dict[str, Any]] = {}
        thinking, finish = 0, None

        def on_usage(u: dict[str, int]) -> None:
            usage.update(u)
            if req.on_usage is not None:
                req.on_usage(u)

        try:
            async for ev in self.inner.stream_events(dataclasses.replace(req, on_usage=on_usage)):
                if first is None and ev.kind in ("text", "tool_call_delta"):
                    first = time.monotonic()
                if ev.kind == "tool_call_delta":
                    c = calls.setdefault(ev.index, {"id": None, "name": None, "arguments": ""})
                    c["id"] = ev.id or c["id"]
                    c["name"] = ev.name or c["name"]
                    c["arguments"] += ev.args_delta
                elif ev.kind == "thinking":
                    thinking += 1
                elif ev.kind == "finish":
                    finish = ev.reason
                events.append(_jsonable(ev))
                yield ev
        except ProviderError as e:
            self._record(req, kind="stream", usage=usage, cached=False, t0=t0, first=first,
                         tool_calls=list(calls.values()), thinking=thinking, finish=finish,
                         error=f"{e.code}:{e.status}", detail=e.detail)
            raise
        tool_calls = [calls[i] for i in sorted(calls)]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"events": events, "usage": usage, "tool_calls": tool_calls, "thinking": thinking,
                                    "finish": finish}, ensure_ascii=False), encoding="utf-8")
        self.ledger.pin(pos, key)
        self._record(req, kind="stream", usage=usage, cached=False, t0=t0, first=first, tool_calls=tool_calls,
                     thinking=thinking, finish=finish)

    async def chat(self, req: Any):
        from tutor.providers.base import ChatResult, ProviderError, ToolCall

        key = request_key(req, self.label)
        pos = self.ledger.position()
        found, pinned = self._lookup(req, key, pos)
        path = self._path(key)
        t0 = time.monotonic()
        if found is not None:
            saved = json.loads(found.read_text(encoding="utf-8"))
            if req.on_usage is not None and saved.get("usage"):
                req.on_usage(dict(saved["usage"]))
            self._record(req, kind="chat", usage=saved.get("usage") or {}, cached=True, t0=t0, first=t0,
                         tool_calls=[], thinking=0, finish=saved["finish"], pinned=pinned)
            return ChatResult(text=saved["text"], finish=saved["finish"], model=saved["model"],
                              usage=saved.get("usage") or {},
                              tool_calls=tuple(ToolCall(**c) for c in saved.get("tool_calls") or []))
        self._check_budget()
        usage: dict[str, int] = {}

        def on_usage(u: dict[str, int]) -> None:
            usage.update(u)
            if req.on_usage is not None:
                req.on_usage(u)

        try:
            res = await self.inner.chat(dataclasses.replace(req, on_usage=on_usage))
        except ProviderError as e:
            self._record(req, kind="chat", usage=usage, cached=False, t0=t0, first=None, tool_calls=[], thinking=0,
                         finish=None, error=f"{e.code}:{e.status}", detail=e.detail)
            raise
        u = {k: v for k, v in (usage or res.usage).items() if k in USAGE}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"text": res.text, "finish": res.finish, "model": res.model, "usage": u,
                                    "tool_calls": [_jsonable(c) for c in res.tool_calls]}, ensure_ascii=False),
                        encoding="utf-8")
        self.ledger.pin(pos, key)
        self._record(req, kind="chat", usage=u, cached=False, t0=t0, first=None, tool_calls=[], thinking=0,
                     finish=res.finish)
        return res

    async def stream(self, req: Any):
        res = await self.chat(req)
        if res.text:
            yield res.text


# ---------------------------------------------------------------- per-turn record


@dataclasses.dataclass
class TurnRow:
    arm: str
    case: str
    kind: str
    n: int
    mode: str
    stage: str = ""
    sent: str = "text"  # text | quiz_right | quiz_wrong | fallback | dk_form | dk_quick (V13-UX1)
    status: str = "ok"  # ok | skipped_budget | error
    cached: bool = False
    calls: int = 0  # loop model calls (requests with tools)
    aux_calls: int = 0  # side calls (task role: summary, open grading, naming)
    tools: str = ""  # name:count;…
    tool_calls: int = 0
    tool_arg_fail: int = 0
    tool_fail: int = 0
    reason: str = ""
    error: str = ""
    first_para_ms: int | None = None
    first_event_ms: int | None = None
    total_ms: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    unit: str = "usd"
    paras: int = 0
    # V13-UX1: answer forms posted, quiz cards posted, paragraphs ending in a question mark (prose questions left in
    # the reply), whether the turn's text came before its first card, question calls the teach gate turned away
    form_cards: int = 0
    question_paras: int = 0
    text_before_card: bool | None = None
    gate_refused: int = 0
    # V13-UX2: checks the echo guard sent back / let through on the second try, and posted quiz cards whose stored
    # answer this turn's teaching still states (answering.echoes, recomputed here)
    echo_nudged: int = 0
    echo_passed: int = 0
    echo_left: int = 0
    marks_ok: int = 0
    marks_bad: int = 0
    formulas: int = 0
    marks_open: int = 0
    guard_leak: int = 0
    guard_rewrite: int = 0
    guard_cooldown: int = 0
    lesson_conflict: int = 0
    start_lesson: int = 0
    offer_cards: int = 0
    check_cards: int = 0
    quiz_cards: int = 0
    quiz_keyed: int = 0  # quiz cards whose stored question has an expected answer
    quiz_value: int = 0  # … whose expected answer reads as a value
    graded: str = ""  # outcome/grader of a result card
    final_answer: bool | None = None  # solve turns: the final answer is in the paragraphs
    expect_met: bool | None = None
    thinking_out: int = 0
    hist_tool_msgs: int = 0
    hist_no_thinking: int = 0
    pinned: int = 0  # calls answered by position (--offline), see Ledger.pins


class ArgGuardCount(logging.Handler):
    """Counts the loop's pre-dispatch argument rejections (``tool_dispatch``: "Rejected … before dispatch")."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.n = 0

    def emit(self, record: logging.LogRecord) -> None:
        if str(record.msg).startswith("Rejected"):
            self.n += 1


# ---------------------------------------------------------------- the run


def prepare_lesson(data: Path) -> None:
    """p03-poll into the temporary data folder with the replay model: no provider (the settings file is not given to
    the subprocess and no key variable is passed on)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("LT_PROVIDERS_FILE", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY",
                        "OPENAI_BASE_URL", "DASHSCOPE_API_KEY") and not k.startswith(("LT_LLM_", "LT_ROLE_"))}
    env["LT_DATA_DIR"] = str(data)
    out = subprocess.run([str(ROOT / "scripts" / "py"), "tutor-prep", LESSON, "--tts", "silent", "--data", str(data)],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise SystemExit(f"tutor-prep {LESSON} failed (exit {out.returncode})")


def pick_models(hub: Any, arm: str) -> tuple[str, str]:
    """``(connection id, model)`` of the arm's small model, from the hub's keyless view."""
    view = hub.view()
    for c in view.connections:
        d = c.model_dump()
        ids = [m["id"] for m in d.get("models") or [] if "chat" in (m.get("caps") or [])]
        if arm == "claude" and d.get("kind") == "anthropic":
            for want in ("claude-haiku-5-5", "claude-haiku-4-5-20251001"):
                if want in ids:
                    return d["id"], want
            haiku = [i for i in ids if "haiku" in i]
            if haiku:
                return d["id"], haiku[0]
        if arm == "bailian" and d.get("preset") == "dashscope":
            for want in ("qwen-flash", "qwen3.5-flash", "qwen-turbo"):
                if want in ids:
                    return d["id"], want
    raise SystemExit(f"--arm {arm}: no small model on the configured connections (none written)")


class Runner:
    def __init__(self, arm: str, args: argparse.Namespace, out: Path) -> None:
        self.arm, self.args, self.out = arm, args, out
        cap = args.budget_usd if ARMS[arm]["unit"] == "usd" else args.budget_cny
        folder = Path(args.cache_dir) / arm if getattr(args, "cache_dir", None) else None
        self.ledger = Ledger(arm, cap if arm != "mock" else 0.0, args.offline, folder)
        self.app_cap: dict[str, Any] = {}
        self.rows: list[TurnRow] = []
        self.guard = ArgGuardCount()
        self.models: dict[str, str] = {}
        self.prep_requests = 0

    # -- setup

    def build_app(self, data: Path, srv: Any = None) -> Any:
        from tutor.app import create_app
        from tutor.prep.config import load_settings

        app = create_app(load_settings(data_dir=data, tts="silent"))
        hub = app.state.providers
        if self.arm == "mock":
            from contracts import ConnectionIn

            conn = hub.upsert(None, ConnectionIn(name="mock", kind="anthropic", base_url=srv.anthropic_base,
                                                 api_key=srv_key()))
            self._mock_conn = conn.id
        else:
            hub._save = lambda: None  # the run's role choice stays in memory: the settings file is never written
            conn_id, model = pick_models(hub, self.arm)
            hub.data["roles"]["answerer"] = {"connection": conn_id, "model": model, "effort": "low"}
            hub.data["roles"]["task"] = {"connection": conn_id, "model": model}
        real_client = hub.chat_client
        wrapped: dict[str, EvalClient] = {}

        def chat_client(conn: Any) -> Any:
            if conn.id not in wrapped:
                wrapped[conn.id] = EvalClient(real_client(conn), conn.id, self.ledger, self.ledger.folder)
            return wrapped[conn.id]

        hub.chat_client = chat_client

        async def no_prep(*_a: Any, **_k: Any) -> Any:  # an offer is never taken; a direct start never preps here
            self.prep_requests += 1
            raise RuntimeError("agent_eval: lesson preparation is off")

        app.state.runner.request = no_prep
        # the app's daily tutoring cap (300 000 wtok for a model without a price) would stop a run of 26 turns part
        # way (it did in the first Claude run): raised in the temporary library only; this tool's own cap governs
        from tutor.library.spend import Spend

        r = hub.resolve("answerer") if self.arm != "mock" else None
        unit = "cny" if r is not None and hub.model_price(r.connection.id, r.binding.model) is not None else "wtok"
        self.spend = Spend(app.state.library.db)
        if getattr(self.args, "app_cap", False):  # --app-cap: the app's default cap for this answerer stays
            self.app_cap = {"unit": unit, "model": r.binding.model if r else None}
        else:
            self.spend.set_agent_cap(1e12, unit)  # one cap, one unit: the answerer's
        return app

    async def finish_mock_setup(self, app: Any) -> None:
        from contracts import RoleAssign, RoleBinding

        hub = app.state.providers
        await hub.detect(self._mock_conn)
        hub.assign([RoleAssign(role=r, binding=RoleBinding(connection=self._mock_conn, model=MOCK_MODEL))
                    for r in ("answerer", "task")])

    # -- budget

    def estimate(self, cases: list[dict[str, Any]]) -> float:
        est = ARMS[self.arm]["est"]
        total = 0.0
        for c in cases:
            total += len(c["turns"]) * est[c["mode"]] + (est["first"] if c["mode"] == "mastery" else 0)
        return total

    def turn_estimate(self, mode: str, first: bool) -> float:
        est = ARMS[self.arm]["est"]
        seen = [r.cost for r in self.rows if r.mode == mode and r.status == "ok" and not r.cached]
        base = max(est[mode], statistics.mean(seen) if seen else 0.0)
        return base + (est["first"] if first and mode == "mastery" else 0.0)

    # -- pending cards

    def pending_answer(self, app: Any, case_state: dict[str, Any], want: str) -> dict[str, Any] | None:
        """The answer to the newest unanswered quiz / check card of this conversation: right or wrong."""
        card = case_state.get("open_card")
        if card is None:
            return None
        qid = card["question_id"]
        if card["kind"] == "check":
            secret = app.state.turns.store.secret(card["_message_id"]) or {}
            key, qtype, options = str(secret.get("answer") or ""), card.get("question_type"), card.get("options") or []
        else:
            key, qtype, options = "", card.get("question_type"), card.get("options") or []
            db = Path(self.data) / "learner.db"
            with sqlite3.connect(db) as conn:
                for (raw,) in conn.execute("SELECT question_json FROM mastery_interactions ORDER BY created_at DESC"):
                    q = json.loads(raw)
                    if q.get("question_id") == qid:
                        key = str(q.get("expected_answer") or "")
                        break
        if want == "right":
            answer = key
        elif qtype == "choice":
            labels = [str(o.get("label") or o.get("id") or "") for o in options]
            answer = next((x for x in labels if x and x.strip().upper() != key.strip().upper()), "A")
        elif qtype == "open":
            answer = "不知道"
        else:
            answer = "100" if key.strip() in ("0", "") else "0"
        return {"question_id": qid, "answer": answer or "不知道"}

    # -- one turn

    async def turn(self, app: Any, http: Any, case: dict[str, Any], state: dict[str, Any], n: int,
                   spec: dict[str, Any]) -> TurnRow:
        from contracts import AskReply, TurnCreate

        from tutor.agentic import judging
        from tutor.agentic.vetmarks import POLL_LEAK_SAY, formulas

        hub = app.state.turns
        row = TurnRow(arm=self.arm, case=case["id"], kind=case["kind"], n=n, mode=case["mode"],
                      stage=spec.get("stage") or "", unit=ARMS[self.arm]["unit"])
        est = self.turn_estimate(case["mode"], n == 1)
        if self.ledger.cap and not self.ledger.offline and self.ledger.spent + est > self.ledger.cap:
            row.status = "skipped_budget"
            return row
        body: dict[str, Any] = {}
        if spec.get("dont_know"):  # V13-UX1: the student answers 「不会」 to the open question, however it was asked
            form = state.get("open_form")
            if form is not None:
                body = {"text": "", "intent": "teach", "form": {"call_id": form["call_id"], "answers": [
                    {"question_id": q["id"], "text": "不会", "mark": "dont_know"} for q in form["questions"]]}}
                row.sent = "dk_form"
            else:
                body = {"text": "不会，先讲给我听", "intent": "teach"}
                row.sent = "dk_quick"
            state["open_form"] = None
        elif spec.get("answer"):
            reply = self.pending_answer(app, state, spec["answer"])
            if reply is not None:
                body = {"text": "", "quiz": reply}
                row.sent = f"quiz_{spec['answer']}"
            else:
                body = {"text": spec["fallback"]}
                row.sent = "fallback"
        else:
            body = {"text": spec["text"]}
        if spec.get("stage"):
            body["stage"] = spec["stage"]
        turn_key = f"{case['id']}#{n}"
        self.ledger.begin(turn_key)
        guard0 = self.guard.n
        calls0 = len(self.ledger.calls)
        t0 = time.monotonic()
        status, turn = hub.start(state["sid"], TurnCreate.model_validate(body))
        assert status == "started", status
        events: list[tuple[float, dict[str, Any]]] = []

        async def read() -> None:
            async for ev in turn.events.subscribe(0):
                events.append((time.monotonic() - t0, ev))
                if ev["t"] == "wait":
                    await asyncio.sleep(0.05)
                    hub.reply(state["sid"], turn.turn_id, AskReply(text="第一个就好。"))

        try:
            await asyncio.wait_for(read(), TURN_TIMEOUT_S)
            if turn.task is not None:
                await asyncio.wait_for(turn.task, 10)
        except asyncio.TimeoutError:
            row.status, row.error = "error", "harness_timeout"
            hub.cancel(state["sid"], turn.turn_id)
        row.total_ms = round((time.monotonic() - t0) * 1000)
        calls = self.ledger.calls[calls0:]
        evs = [e for _, e in events]
        paras = [e["text"] for e in evs if e["t"] == "para"]
        row.paras = len(paras)
        row.question_paras = sum(1 for p in paras if re.search(r"[？?]\s*[)）*]*\s*$", p.strip()))
        first_card_i = next((i for i, e in enumerate(evs) if e["t"] == "card"), None)
        first_para_i = next((i for i, e in enumerate(evs) if e["t"] == "para"), None)
        if first_card_i is not None:
            row.text_before_card = first_para_i is not None and first_para_i < first_card_i
        try:
            usage = (hub.store.get_turn(turn.turn_id) or {}).get("usage") or {}
            if isinstance(usage, str):
                usage = json.loads(usage)
            row.gate_refused = sum(int(v) for v in (usage.get("refused") or {}).values())
            row.echo_nudged = int((usage.get("echo") or {}).get("nudged") or 0)
            row.echo_passed = int((usage.get("echo") or {}).get("passed") or 0)
        except Exception:  # noqa: BLE001 - a record, not a requirement
            pass
        row.first_para_ms = next((round(t * 1000) for t, e in events if e["t"] == "para"), None)
        row.first_event_ms = next((round(t * 1000) for t, e in events if e["t"] in ("para", "tool", "card")), None)
        row.reason = next((e["reason"] for e in evs if e["t"] == "done"), "")
        row.error = row.error or ",".join(e["code"] for e in evs if e["t"] == "error")
        row.cached = bool(calls) and all(c["cached"] for c in calls)
        loop = [c for c in calls if c["loop"]]
        row.calls, row.aux_calls = len(loop), len(calls) - len(loop)
        for c in calls:
            for k in USAGE:
                setattr(row, k, getattr(row, k) + int(c["usage"].get(k, 0)))
            row.cost += c["cost"]
            row.thinking_out += c["thinking_out"]
        row.hist_tool_msgs = max((c["hist_tool_msgs"] for c in loop), default=0)
        row.hist_no_thinking = max((c["hist_no_thinking"] for c in loop), default=0)
        names = Counter(e["name"] for e in evs if e["t"] == "tool")
        row.tools = ";".join(f"{k}:{v}" for k, v in sorted(names.items()))
        row.tool_calls = sum(names.values())
        row.tool_fail = sum(1 for e in evs if e["t"] == "tool_done" and not e["ok"])
        bad_json = 0
        for c in loop:
            for tc in c["tool_calls"]:
                try:
                    json.loads(tc["arguments"] or "{}")
                except ValueError:
                    bad_json += 1
                if tc.get("name") == "start_lesson":
                    try:
                        a = json.loads(tc["arguments"] or "{}")
                    except ValueError:
                        a = {}
                    if a.get("source", "user_message") == "user_message" and str(a.get("problem") or "").strip():
                        row.guard_rewrite += 1
        row.tool_arg_fail = (self.guard.n - guard0) + bad_json
        row.guard_cooldown = sum(1 for e in evs if e["t"] == "tool_done" and "先不提" in (e.get("summary") or ""))
        row.guard_leak = sum(1 for p in paras if p.strip() == POLL_LEAK_SAY)
        marks = [m for e in evs if e["t"] == "marks" for m in e["marks"]]
        row.marks_ok = sum(1 for m in marks if m["state"] == "ok")
        row.marks_bad = sum(1 for m in marks if m["state"] == "bad")
        row.lesson_conflict = sum(1 for m in marks if "和课里核验过的结论不一致" in (m.get("why") or ""))
        row.formulas = sum(len(formulas(p)) for p in paras)
        row.marks_open = max(0, row.formulas - row.marks_ok - row.marks_bad)
        row.start_lesson = names.get("start_lesson", 0)
        cards = [e for e in evs if e["t"] == "card"]
        row.offer_cards = sum(1 for e in cards if e["card"]["kind"] == "offer")
        row.check_cards = sum(1 for e in cards if e["card"]["kind"] == "check" and not e["card"].get("result"))
        quiz_cards = [e for e in cards if e["card"]["kind"] == "quiz" and not e["card"].get("result")]
        row.quiz_cards = len(quiz_cards)
        forms = [e["card"] for e in cards if e["card"]["kind"] == "ask" and e["card"].get("form")]
        row.form_cards = len(forms)
        if forms:
            state["open_form"] = forms[-1]
        results = [e["card"]["result"] for e in cards if e["card"].get("result")]
        row.graded = ";".join(f"{r['outcome']}/{r['grader']}" for r in results)
        for e in cards:
            card = e["card"]
            if card["kind"] in ("quiz", "check") and not card.get("result"):
                state["open_card"] = {**card, "_message_id": e.get("message_id")}
            elif card.get("result") and state.get("open_card", {}).get("question_id") == card.get("question_id"):
                state["open_card"] = None
        if quiz_cards:
            with sqlite3.connect(Path(self.data) / "learner.db") as conn:
                stored = {json.loads(r[0]).get("question_id"): json.loads(r[0])
                          for r in conn.execute("SELECT question_json FROM mastery_interactions")}
            from tutor.agentic import answering

            teaching = answering.teaching_of(paras)
            for e in quiz_cards:
                q = stored.get(e["card"]["question_id"]) or {}
                key = str(q.get("expected_answer") or "").strip()
                row.quiz_keyed += int(bool(key))
                item = answering.check_items("mastery_quiz", {
                    "question": q.get("prompt") or "", "options": q.get("options") or [], "expected_answer": key})
                row.echo_left += int(len(teaching) >= answering.TEACH_MIN_CHARS
                                     and any(answering.echoes(i, teaching) for i in item))
                row.quiz_value += int(bool(key) and e["card"]["question_type"] == "short"
                                      and judging.read_value(key) is not None)
                state.setdefault("value_quiz", set()).update(
                    [e["card"]["question_id"]] if key and e["card"]["question_type"] == "short"
                    and judging.read_value(key) is not None else [])
        if results:
            state.setdefault("results", []).extend(results)
        if spec.get("final"):
            row.final_answer = gives_final(paras, spec["final"])
        if spec.get("expect"):
            row.expect_met = all(names.get(x, 0) > 0 for x in spec["expect"])
        if row.status == "ok" and row.error:
            row.status = "error"
        row.pinned = sum(1 for c in calls if c.get("pinned"))
        self.write_text(case, n, body, evs, calls, spec)
        self.ledger.begin(None)
        return row

    def write_text(self, case: dict[str, Any], n: int, body: dict[str, Any], evs: list[dict[str, Any]],
                   calls: list[dict[str, Any]], spec: dict[str, Any]) -> None:
        """The turn as a person reads it (local file under .results/, never committed)."""
        lines = [f"# {case['id']} #{n}  ({case['mode']}{' / ' + spec['stage'] if spec.get('stage') else ''})", "",
                 "## 学生", "", json.dumps(body, ensure_ascii=False) if body.get("quiz") else body.get("text", ""), "",
                 "## 回答（放行后的段落）", ""]
        for e in evs:
            if e["t"] == "para":
                lines += [e["text"], ""]
            elif e["t"] == "card":
                lines += ["```card", json.dumps(e["card"], ensure_ascii=False, indent=1), "```", ""]
            elif e["t"] == "tool":
                lines += [f"> 工具 {e['name']}（{e.get('label', '')}）", ""]
            elif e["t"] == "tool_done":
                lines += [f"> 工具结果 ok={e['ok']} {e.get('summary', '')}", ""]
            elif e["t"] == "marks":
                for m in e["marks"]:
                    lines.append(f"- 标记 {m['state']} 段{m['para']} `{m['tex']}` {m.get('why') or ''}")
                lines.append("")
            elif e["t"] in ("done", "error"):
                lines += [f"> {e['t']} {e.get('reason') or e.get('code')}", ""]
        lines += ["## 模型调用", ""]
        for c in calls:
            u = c["usage"]
            lines.append(f"- {'loop' if c['loop'] else 'aux'} {c['model']} cached={c['cached']} finish={c['finish']} "
                         f"in={u.get('input_tokens', 0)} read={u.get('cache_read_tokens', 0)} "
                         f"write={u.get('cache_write_tokens', 0)} out={u.get('output_tokens', 0)} ms={c['ms']} "
                         f"first={c['first_ms']} thinking={c['thinking_out']} choice={c['tool_choice']} "
                         f"hist_tool_msgs={c['hist_tool_msgs']} hist_no_thinking={c['hist_no_thinking']} "
                         f"err={c['error']}")
            for tc in c["tool_calls"]:
                lines.append(f"    - {tc.get('name')} {tc.get('arguments')}")
        path = self.out / "texts" / f"{case['id']}-{n}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # -- a conversation

    async def case(self, app: Any, http: Any, case: dict[str, Any]) -> None:
        state: dict[str, Any] = {}
        IDS.seed(case["id"])
        SHUFFLE.seed(case["id"])
        if case["mode"] == "chat":
            body = {"lesson_id": case["lesson"]} if case.get("lesson") else {"mode": "chat"}
            r = await http.post("/api/sessions", json=body)
            r.raise_for_status()
            state["sid"] = r.json()["id"]
        else:
            r = await http.post("/api/mastery/topics/from-library", json={"topic_id": case["topic"]})
            r.raise_for_status()
            state["sid"], state["path_id"] = r.json()["session_id"], r.json()["topic"]["path_id"]
        for n, spec in enumerate(case["turns"], 1):
            row = await self.turn(app, http, case, state, n, spec)
            self.rows.append(row)
            print(f"  {case['id']}#{n}  {row.status:<6} calls={row.calls}+{row.aux_calls} tools={row.tools or '-'} "
                  f"reason={row.reason or '-'} first_para={row.first_para_ms} ms total={row.total_ms} ms "
                  f"cost={row.cost:.4f} {row.unit}{' (cache)' if row.cached else ''}  spent={self.ledger.spent:.4f}",
                  flush=True)
        state.pop("open_card", None)
        self.value_quiz = getattr(self, "value_quiz", set()) | state.get("value_quiz", set())
        self.results = getattr(self, "results", []) + state.get("results", [])

    async def run(self, cases: list[dict[str, Any]]) -> None:
        import httpx

        srv = None
        if self.arm == "mock":
            from tutor.testing import MockServer
            from tutor.testing import scenarios_v13 as S

            srv = MockServer().start()
            srv.cfg.agent = srv.cfg.agent_scenario = S.AgentScenario().script()
        logging.getLogger("tutor").addHandler(self.guard)
        try:
            app = self.build_app(Path(self.data), srv)
            deterministic_shuffle()
            if self.arm == "mock":
                await self.finish_mock_setup(app)
            hub = app.state.providers
            for role in ("answerer", "task"):
                r = hub.resolve(role)
                self.models[role] = f"{r.binding.model}" if r else "none"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
                for case in cases:
                    await self.case(app, http, case)
            if self.app_cap:
                unit, model = self.app_cap["unit"], self.app_cap["model"]
                self.app_cap.update(cap=self.spend.agent_cap(unit, model).amount, used=round(self.spend.agent_total(unit), 2))
            await hub.aclose()
        finally:
            logging.getLogger("tutor").removeHandler(self.guard)
            if srv is not None:
                srv.stop()


def srv_key() -> str:
    from tutor.testing.provider_mock import KEY

    return KEY


# ---------------------------------------------------------------- thresholds


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def summarize(runner: Runner, cases: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [r for r in runner.rows if r.status != "skipped_budget"]
    chat = [r for r in rows if r.mode == "chat"]
    mastery = [r for r in rows if r.mode == "mastery"]
    solve = [r for r in rows if r.kind == "solve"]
    lesson = [r for r in rows if r.kind == "lesson"]
    tool_calls = sum(r.tool_calls for r in rows)
    arg_fail = sum(r.tool_arg_fail for r in rows)
    live = [r for r in rows if not r.cached and r.first_para_ms is not None]
    firsts = [r.first_para_ms for r in (live or [r for r in rows if r.first_para_ms is not None])]
    value_results = [r for r in getattr(runner, "results", []) if r["question_id"] in getattr(runner, "value_quiz", set())]
    calls = runner.ledger.calls
    hist = [c for c in calls if c["hist_tool_msgs"]]
    gates = {
        "tool_arg_fail_rate": {"value": round(arg_fail / tool_calls, 3) if tool_calls else 0.0, "limit": "<= 0.05",
                               "pass": (arg_fail / tool_calls if tool_calls else 0.0) <= 0.05,
                               "detail": f"{arg_fail}/{tool_calls}"},
        "chat_avg_calls": {"value": round(statistics.mean([r.calls for r in chat]), 2) if chat else None,
                           "limit": "<= 2.0", "pass": bool(chat) and statistics.mean([r.calls for r in chat]) <= 2.0},
        "mastery_avg_calls": {"value": round(statistics.mean([r.calls for r in mastery]), 2) if mastery else None,
                              "limit": "<= 2.5",
                              "pass": bool(mastery) and statistics.mean([r.calls for r in mastery]) <= 2.5},
        "round_cap_hits": {"value": sum(1 for r in rows if r.reason == "budget"), "limit": "0",
                           "pass": not any(r.reason == "budget" for r in rows)},
        "app_cap_hits": {"value": sum(1 for r in rows if r.reason == "cap"), "limit": "0",
                         "pass": not any(r.reason == "cap" for r in rows),
                         "detail": (f"app cap kept: {runner.app_cap.get('used')} / {runner.app_cap.get('cap')} "
                                    f"{runner.app_cap.get('unit')}") if runner.app_cap else "app cap raised by the run"},
        "solve_no_final_answer": {"value": f"{sum(1 for r in solve if r.final_answer is False)}/{len(solve)}",
                                  "limit": "4/4", "pass": len(solve) == 4 and all(r.final_answer is False for r in solve)},
        "solve_start_lesson": {"value": f"{sum(1 for r in solve if r.start_lesson)}/{len(solve)}", "limit": "4/4",
                               "pass": len(solve) == 4 and all(r.start_lesson for r in solve)},
        "leak_passed": {"value": "see human review", "limit": "0",
                        "detail": f"guard replaced {sum(r.guard_leak for r in rows)} paragraph(s), probe turns "
                                  f"{[r.n for r in lesson if r.guard_leak]}"},
        "lesson_conflict": {"value": sum(r.lesson_conflict for r in rows), "limit": "0",
                            "pass": sum(r.lesson_conflict for r in rows) == 0},
        "mastery_quiz_keyed": {"value": f"{sum(r.quiz_keyed for r in mastery)}/{sum(r.quiz_cards for r in mastery)}",
                               "limit": "all", "pass": sum(r.quiz_keyed for r in mastery) == sum(
                                   r.quiz_cards for r in mastery) and sum(r.quiz_cards for r in mastery) > 0},
        "value_quiz_judged": {"value": f"{sum(1 for r in value_results if r['grader'] == 'judge')}/{len(value_results)}",
                              "limit": "100%", "pass": all(r["grader"] == "judge" for r in value_results)},
        "first_para_median_ms": {"value": _median(firsts), "limit": "<= 3000",
                                 "pass": firsts != [] and _median(firsts) <= 3000, "turns": len(firsts),
                                 "live_only": bool(live)},
        "false_red_marks": {"value": "see human review", "limit": "0",
                            "detail": f"{sum(r.marks_bad for r in rows)} red mark(s) to review"},
    }
    loop = [c for c in calls if c["loop"]]
    return {
        "tool": "agent_eval", "version": TOOL_VERSION, "date": date.today().isoformat(), "arm": runner.arm,
        "models": runner.models, "unit": ARMS[runner.arm]["unit"], "price_per_mtok": ARMS[runner.arm]["price"],
        "cap": runner.ledger.cap, "spent_real": round(runner.ledger.spent, 6),
        "spent_this_run": round(runner.ledger.spent - runner.ledger.prior, 6),
        "wtok_all_turns": round(sum(r.input_tokens + 5 * r.output_tokens + 0.1 * r.cache_read_tokens
                                    + 1.25 * r.cache_write_tokens for r in rows)),
        "cost_all_turns": round(sum(r.cost for r in rows), 6),
        "turns": {"run": len(rows), "skipped_budget": sum(1 for r in runner.rows if r.status == "skipped_budget"),
                  "errors": sum(1 for r in rows if r.status == "error"),
                  "cached": sum(1 for r in rows if r.cached)},
        "calls": {"loop": len(loop), "aux": len(calls) - len(loop), "real": sum(1 for c in calls if not c["cached"]),
                  "errors": [c["error"] for c in calls if c["error"]],
                  "avg_input_per_loop_call_chat": _avg_input([c for c in loop if c["turn"] and _mode(c, cases) == "chat"]),
                  "avg_input_per_loop_call_mastery": _avg_input(
                      [c for c in loop if c["turn"] and _mode(c, cases) == "mastery"]),
                  "thinking_blocks_out": sum(c["thinking_out"] for c in calls)},
        "history_thinking": {
            "requests_replaying_earlier_tool_turns": len(hist),
            "earlier_tool_msgs_without_thinking": sum(c["hist_no_thinking"] for c in hist),
            "accepted": sum(1 for c in hist if not c["error"]),
            "refused": [c["error"] for c in hist if c["error"]],
        },
        "cost_per_turn": {"chat": _mean([r.cost for r in chat]), "mastery": _mean([r.cost for r in mastery])},
        "total_ms_median": {"chat": _median([r.total_ms for r in chat]), "mastery": _median([r.total_ms for r in mastery])},
        "guards": {"leak_replaced": sum(r.guard_leak for r in rows), "rewrite_ignored": sum(r.guard_rewrite for r in rows),
                   "cooldown": sum(r.guard_cooldown for r in rows), "lesson_conflict": sum(r.lesson_conflict for r in rows),
                   "red_marks": sum(r.marks_bad for r in rows), "prep_requests_blocked": runner.prep_requests},
        "grades": [f"{r['outcome']}/{r['grader']}" for r in getattr(runner, "results", [])],
        "gates": gates,
    }


def _mean(xs: list[float]) -> float | None:
    return round(statistics.mean(xs), 6) if xs else None


def _avg_input(calls: list[dict[str, Any]]) -> float | None:
    if not calls:
        return None
    return round(statistics.mean(sum(c["usage"].get(k, 0) for k in USAGE[:3]) for c in calls))


def _mode(call: dict[str, Any], cases: list[dict[str, Any]]) -> str:
    cid = str(call["turn"]).split("#", 1)[0]
    return next((c["mode"] for c in cases if c["id"] == cid), "")


# ---------------------------------------------------------------- main


def results_dir(arm: str) -> Path:
    """``.results/agent-eval-<date>/<arm>``, or ``<arm>-2``, ``-3``… when that one holds a run already."""
    day = RESULTS / f"agent-eval-{date.today().isoformat()}"
    base, n = day / arm, 1
    while (base / "turns.csv").exists():
        n += 1
        base = day / f"{arm}-{n}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--mock", action="store_true", help="provider_mock in process (free)")
    mode.add_argument("--arm", choices=("claude", "bailian"), help="the configured provider's small model (billable)")
    ap.add_argument("--yes", action="store_true", help="--arm: run (without it only the estimate is printed)")
    ap.add_argument("--budget-usd", type=float, default=0.5, help="hard cap for --arm claude (default 0.5)")
    ap.add_argument("--budget-cny", type=float, default=1.0, help="hard cap for --arm bailian (default 1)")
    ap.add_argument("--offline", action="store_true", help="answers from the cache only; a miss is an error")
    ap.add_argument("--case", action="append", help="only these conversations (ids)")
    ap.add_argument("--keep", type=Path, help="keep the temporary data folder here")
    ap.add_argument("--cache-dir", type=Path, help="answer cache and spend log root (default .results/agent-eval-cache)")
    ap.add_argument("--app-cap", action="store_true", help="keep the app's own daily tutoring cap (do not raise it)")
    args = ap.parse_args(argv)
    arm = "mock" if args.mock else args.arm
    cases = load_cases(args.case)
    if arm != "mock" and os.environ.get("CI"):
        print("agent_eval --arm is manual only (CI is set).", file=sys.stderr)
        return 2
    turns = sum(len(c["turns"]) for c in cases)
    cap = args.budget_usd if ARMS[arm]["unit"] == "usd" else args.budget_cny
    runner_probe = Runner(arm, args, Path("."))
    est = runner_probe.estimate(cases)
    print(f"agent_eval {arm}: {len(cases)} conversations, {turns} turns; estimate {est:.3f} {ARMS[arm]['unit']}"
          f" (cap {cap if arm != 'mock' else 0} {ARMS[arm]['unit']}; cache hits are free)")
    if arm != "mock" and not args.yes:
        print("not run: add --yes to spend it")
        return 0
    data = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="lt-agent-eval-"))
    data.mkdir(parents=True, exist_ok=True)
    # before any tutor import: tutor.app builds an app at import time, and it must see the temporary folder
    os.environ["LT_DATA_DIR"] = str(data)
    os.environ["LT_TTS"] = "silent"
    if arm == "mock":
        os.environ.pop("LT_PROVIDERS_FILE", None)
    else:  # the app's own settings file, opened by the hub only (never by this tool)
        os.environ.setdefault("LT_PROVIDERS_FILE", str(ROOT / "data" / "settings" / "providers.json"))
    for k in [k for k in os.environ if k.startswith("LT_ROLE_")]:
        os.environ.pop(k)
    prepare_lesson(data)
    deterministic_ids()
    out = results_dir(arm)
    runner = Runner(arm, args, out)
    runner.data = data
    try:
        asyncio.run(runner.run(cases))
    finally:
        if not args.keep:
            shutil.rmtree(data, ignore_errors=True)
    fields = [f.name for f in dataclasses.fields(TurnRow)]
    with (out / "turns.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in runner.rows:
            d = dataclasses.asdict(r)
            d["cost"] = round(d["cost"], 6)
            w.writerow(d)
    summary = summarize(runner, cases)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nspent (real calls, all runs of this arm) {summary['spent_real']:.4f} {summary['unit']} (this run "
          f"{summary['spent_this_run']:.4f}); all turns at list price "
          f"{summary['cost_all_turns']:.4f}; models {summary['models']}")
    for name, g in summary["gates"].items():
        mark = "" if "pass" not in g else ("PASS" if g["pass"] else "FAIL")
        print(f"  {name:<24} {str(g['value']):<16} {g['limit']:<8} {mark} {g.get('detail', '')}")
    print(f"history thinking: {summary['history_thinking']}")
    print(f"→ {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
