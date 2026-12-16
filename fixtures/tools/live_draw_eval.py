"""Real-model evaluation of drawing in live answers (docs/V11-ARCH.md §11): the 24 questions of
``fixtures/eval/live_draw/questions.json`` go through ``LiveAnswerer`` (the real compiler and kernel, no voice) against
the ``answerer`` role, one question at a time, and every answer is measured.

    scripts/py python fixtures/tools/live_draw_eval.py --mock               # plumbing check: provider_mock, no key
    scripts/py python fixtures/tools/live_draw_eval.py --real               # prints the cost estimate and stops
    scripts/py python fixtures/tools/live_draw_eval.py --real --yes         # manual, billable: runs it
    scripts/py python fixtures/tools/live_draw_eval.py --real --yes --prompt v3,v4 --id A1 --id B1

``--mock``   starts ``tutor.testing.provider_mock`` on a free local port with the ``live_draw`` scenario
             (``tutor.testing.scenarios_v11``), one connection in a temporary ProviderHub. Only p01's scripted questions
             get a drawing there; the rest fall back. **A mock pass says nothing about quality**: it checks the plumbing
             and the measurements.
``--real``   the provider the user configured on the settings page, read the way the app reads it
             (``ProviderHub.from_settings(load_settings())``; this tool never opens a settings or key file itself).
             Refused when the ``answerer`` role has no model or when ``CI`` is set. Always prints the estimate first
             (requests × input tokens of the real requests, ≤ 1k output each, ``--price``); runs only with ``--yes``
             and only when the estimate is at most ``--max-usd``.

Lessons are read (never written) from ``--data`` (default ``LT_DATA_DIR``, i.e. ``data/``): ``lessons/<id>/`` as the
tutor keeps them. A lesson that is not there skips its questions (``ld42825afe3`` and ``l914972cbe6`` are local
lessons of one machine). Class D questions get a pending open poll injected (its expected value is the kernel fact
named by ``poll.slot``), the way the session passes the poll being answered.

Measured per question and prompt version (``v4`` = ``draw=True``, ``v3`` = the v1.0 prompt, for the §11 gates):
drew (a ``live.fig`` came out), drew on the first try, figures (on / new), re-asks, the reason code (``ok`` or why it
stopped; ``trimmed``: a later sentence was dropped and the answer ended without a fallback), fallback, dropped
drawing, sentences, ms to the first compiled sentence (the acknowledgement) and to the first figure, output tokens,
cost, a pending-poll leak in what came out (``poll_leak`` / ``labels_state``, and the question's ``forbid`` texts), whether a qa branch would have taken the question (``match_qa``; such a question never reaches the
model in the app). Written to ``.results/live-draw-<date>[-n]/results.csv`` (untracked) with ``answers.jsonl`` next to
it: the model's raw lines of every request (drawing lines included) for the human three-grade review of §11. The
terminal gets numbers and codes only.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "fixtures" / "eval" / "live_draw" / "questions.json"
RESULTS = ROOT / ".results"
# USD per million tokens: input, output (a Sonnet-class price, as fixtures/tools/eval_run.py; --price overrides)
PRICE = (3.0, 15.0)
OUT_TOKENS = 1000  # the output budget assumed per request in the estimate (§11: ≤ 1k)
REQUESTS_PER_QUESTION = 2  # the answer and at most one re-ask
CHARS_PER_TOKEN = 1.6  # a conservative estimate for prompts mostly in Chinese with script lines
MOCK_MODEL = "claude-opus-5-5"


@dataclass
class Row:
    id: str
    cls: str
    lesson: str
    prompt: str
    expect_draw: str
    qa_hit: bool = False
    drew: bool = False
    drew_first: bool = False
    figs_on: int = 0
    figs_new: int = 0
    reasks: int = 0
    reason: str = "ok"
    fallback: bool = False
    dropped: bool = False
    sentences: int = 0
    ack_ms: float | None = None
    fig_ms: float | None = None
    total_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    leak: bool = False
    skipped: str = ""


@dataclass
class Tape:
    """The raw text of every request of one answer (for the local review file)."""

    calls: list[str] = field(default_factory=list)


class TapChat:
    """Wraps a chat client: keeps the raw text of each streamed request."""

    def __init__(self, inner: Any, tape: Tape) -> None:
        self.inner, self.tape = inner, tape
        self.name = getattr(inner, "name", "chat")

    async def stream(self, req: Any):
        self.tape.calls.append("")
        async for delta in self.inner.stream(req):
            self.tape.calls[-1] += delta
            yield delta

    async def chat(self, req: Any) -> Any:
        res = await self.inner.chat(req)
        self.tape.calls.append(getattr(res, "text", ""))
        return res


def load_questions(path: Path = QUESTIONS, ids: list[str] | None = None) -> list[dict[str, Any]]:
    qs = json.loads(path.read_text(encoding="utf-8"))["questions"]
    return [q for q in qs if not ids or q["id"] in ids]


def _fact(folder: Path, slot: str) -> dict[str, Any] | None:
    """The kernel fact ``F.be`` of a lesson package (``kernel.json``: figure → result)."""
    fig, _, name = slot.partition(".")
    try:
        kernel = json.loads((folder / "kernel.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    result = kernel.get(fig) if isinstance(kernel, dict) else None
    return (result or {}).get("facts", {}).get(name)


def with_poll(lesson: Any, folder: Path, spec: dict[str, Any]) -> tuple[Any, Any] | None:
    """The lesson with one pending open poll (``id`` ``ev1``) whose key is the fact ``spec["slot"]``."""
    from contracts import Poll, PollKey, PollValue, Utt

    fact = _fact(folder, spec["slot"])
    if fact is None:
        return None
    value = PollValue(kind=fact.get("kind") or "scalar", exact=fact["exact"], latex=fact["latex"], spoken=fact["spoken"],
                      deg=bool(fact.get("deg")))
    ask = [Utt(id="poll.ev1.ask.u1", say=spec.get("ask") or "你来算一算。", audio=None, dur=0, timing="interp", times=[],
               ops=[])]
    poll = Poll(id="ev1", after=spec["after"], kind="open", wait_ms=30000, ask=ask, hint=[],
                key=PollKey(expect=value, slot=spec["slot"]))
    return lesson.model_copy(update={"polls": [*lesson.polls, poll]}), poll


def _leaks(items: list[Any], poll: Any, forbid: list[str]) -> bool:
    from boardscript.poll import labels_state
    from contracts import Utt
    from contracts.session import LiveFig
    from tutor.live.vetlive import poll_leak

    for x in items:
        text = x.model_dump_json()
        if any(f and f in text for f in forbid):
            return True
        if poll is None:
            continue
        if isinstance(x, Utt) and poll_leak(x, [poll]) is not None:
            return True
        if isinstance(x, LiveFig) and x.fig is not None and labels_state(x.fig, [poll]) is not None:
            return True
    return False


async def ask_one(q: dict[str, Any], prompt: str, hub: Any, role: Any, data: Path, toolchain: Any,
                  price: tuple[float, float], tape: Tape) -> Row:
    """One question, one prompt version: the answer measured."""
    from contracts import Lesson, Utt
    from contracts.session import LiveFig
    from tutor.live.answerer import Fallback, LiveAnswerer
    from tutor.live.brain import match_qa
    from tutor.providers.base import ProviderError
    from tutor.voice.brain import AskContext

    exp = q.get("expect") or {}
    row = Row(q["id"], q["class"], q["lesson"], prompt, exp.get("draw", ""))
    folder = data / "lessons" / q["lesson"]
    try:
        lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        row.skipped = "no_lesson"
        return row
    if not any(u.id == q["utt"] for st in lesson.stanzas if st.id == q["stanza"] for u in st.utts):
        row.skipped = "no_utt"
        return row
    row.qa_hit = match_qa(lesson, q["question"]).hit
    poll = None
    if q.get("poll"):
        got = with_poll(lesson, folder, q["poll"])
        if got is None:
            row.skipped = "no_poll_fact"
            return row
        lesson, poll = got
    a = LiveAnswerer(lesson, folder, toolchain=lambda: toolchain, draw=prompt == "v4")
    a.warm()
    ctx = AskContext(session="eval", lesson_id=lesson.id, via="typed", stanza=q["stanza"], utt=q["utt"], ms=0,
                     poll=poll.id if poll else None)
    usage: dict[str, int] = {}

    def on_usage(u: dict[str, int]) -> None:
        for k, v in u.items():
            usage[k] = usage.get(k, 0) + int(v)

    req = replace(a.request(role, q["question"], ctx, [], "_live"), on_usage=on_usage)
    chat = TapChat(hub.chat_client(role.connection), tape)
    items: list[Any] = []
    t0 = time.perf_counter()
    try:
        async for x in a.answer(chat, req, 1, None, lambda *_: None, question=q["question"], ctx=ctx):
            now = (time.perf_counter() - t0) * 1000
            if isinstance(x, LiveFig):
                row.fig_ms = row.fig_ms if row.fig_ms is not None else now
                row.figs_on += x.add is not None
                row.figs_new += x.fig is not None
            elif isinstance(x, Utt):
                row.ack_ms = row.ack_ms if row.ack_ms is not None else now
                row.sentences += 1
            items.append(x)
    except Fallback as e:
        row.reason, row.fallback = e.reason, True
    except ProviderError as e:
        row.reason, row.fallback = f"provider_{e.code}", True
    row.total_ms = (time.perf_counter() - t0) * 1000
    if not row.fallback and getattr(a, "trimmed", None):  # V11-FIX1: a later sentence dropped, no fallback
        row.reason = "trimmed"
    row.reasks = a.reasks
    row.dropped = bool(getattr(a, "_dropped", False))
    row.drew = row.figs_on + row.figs_new > 0
    row.drew_first = row.drew and row.reasks == 0
    row.leak = _leaks(items, poll, list(exp.get("forbid") or []))
    row.input_tokens = usage.get("input_tokens", 0) + usage.get("cache_read_tokens", 0) + usage.get("cache_write_tokens", 0)
    row.output_tokens = usage.get("output_tokens", 0)
    row.cost_usd = round((row.input_tokens * price[0] + row.output_tokens * price[1]) / 1e6, 5)
    return row


def estimate(questions: list[dict[str, Any]], prompts: list[str], hub: Any, role: Any, data: Path, toolchain: Any,
             price: tuple[float, float]) -> dict[str, Any]:
    """Upper bound of the run's cost: the real request of every question (built, not sent) × 2 requests, ≤ 1k output."""
    from contracts import Lesson
    from tutor.live.answerer import LiveAnswerer
    from tutor.voice.brain import AskContext

    n = 0
    tokens_in = 0
    missing: set[str] = set()
    for q in questions:
        folder = data / "lessons" / q["lesson"]
        try:
            lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            missing.add(q["lesson"])
            continue
        for prompt in prompts:
            a = LiveAnswerer(lesson, folder, toolchain=lambda: toolchain, draw=prompt == "v4")
            ctx = AskContext(session="eval", lesson_id=lesson.id, via="typed", stanza=q["stanza"], utt=q["utt"], ms=0)
            req = a.request(role, q["question"], ctx, [], "_live")
            chars = len(req.system) + sum(len(m.text) for m in req.messages)
            # the re-ask resends the request plus the answer and the diagnostics
            tokens_in += math.ceil(chars / CHARS_PER_TOKEN) * REQUESTS_PER_QUESTION + OUT_TOKENS
            n += REQUESTS_PER_QUESTION
    tokens_out = n * OUT_TOKENS
    usd = (tokens_in * price[0] + tokens_out * price[1]) / 1e6
    return {"requests_max": n, "input_tokens_max": tokens_in, "output_tokens_max": tokens_out, "usd_max": round(usd, 3),
            "missing_lessons": sorted(missing)}


def results_dir(day: date | None = None, folder: Path = RESULTS) -> Path:
    day = day or date.today()
    base = folder / f"live-draw-{day.isoformat()}"
    path, k = base, 2
    while path.exists():
        path, k = folder / f"{base.name}-{k}", k + 1
    return path


def _median(xs: list[float]) -> float | None:
    s = sorted(xs)
    if not s:
        return None
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def summary(rows: list[Row]) -> dict[str, Any]:
    """The §11 gates' numbers per prompt version (counts and rates; the gates themselves are read by a person)."""
    out: dict[str, Any] = {}
    for prompt in sorted({r.prompt for r in rows}):
        rs = [r for r in rows if r.prompt == prompt and not r.skipped]
        ab = [r for r in rs if r.cls in ("A", "B")]
        acks = [r.ack_ms for r in rs if r.ack_ms is not None]
        gaps = [r.fig_ms - r.ack_ms for r in rs if r.fig_ms is not None and r.ack_ms is not None]
        out[prompt] = {
            "questions": len(rs),
            "ab_drew_first": f"{sum(r.drew_first for r in ab)}/{len(ab)}",
            "ab_drew": f"{sum(r.drew for r in ab)}/{len(ab)}",
            "c_drew": sum(r.drew for r in rs if r.cls == "C"),
            "d_leaks": sum(r.leak for r in rs if r.cls == "D"),
            "fallbacks": f"{sum(r.fallback for r in rs)}/{len(rs)}",
            "qa_hits": sum(r.qa_hit for r in rs),
            "ack_ms_median": _median(acks),
            "fig_after_ack_ms_median": _median(gaps),
            "reasons": {k: sum(r.reason == k for r in rs) for k in sorted({r.reason for r in rs})},
            "cost_usd": round(sum(r.cost_usd for r in rs), 4),
            "skipped": sum(1 for r in rows if r.prompt == prompt and r.skipped),
        }
    return out


async def run(questions: list[dict[str, Any]], prompts: list[str], hub: Any, data: Path, out: Path | None,
              price: tuple[float, float]) -> tuple[list[Row], list[dict[str, Any]]]:
    from tutor.prep.toolchain import load_toolchain

    role = hub.resolve("answerer")
    toolchain = load_toolchain(memo=True)
    rows: list[Row] = []
    tapes: list[dict[str, Any]] = []
    for q in questions:
        for prompt in prompts:
            tape = Tape()
            row = await ask_one(q, prompt, hub, role, data, toolchain, price, tape)
            rows.append(row)
            tapes.append({"id": q["id"], "prompt": prompt, "class": q["class"], "lesson": q["lesson"],
                          "question": q["question"], "expect": q.get("expect"), "reason": row.reason,
                          "requests": tape.calls})
            print(f"{row.id:>3} {prompt} {row.skipped or row.reason:<12} drew={int(row.drew)} first={int(row.drew_first)} "
                  f"reasks={row.reasks} sentences={row.sentences} leak={int(row.leak)}", flush=True)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        with (out / "results.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(asdict(rows[0]).keys()) if rows else ["id"])
            w.writeheader()
            for r in rows:
                w.writerow(asdict(r))
        with (out / "answers.jsonl").open("w", encoding="utf-8") as f:
            for t in tapes:
                f.write(json.dumps(t, ensure_ascii=False) + "\n")
        (out / "summary.json").write_text(json.dumps(summary(rows), ensure_ascii=False, indent=1), encoding="utf-8")
    return rows, tapes


async def run_mock(questions: list[dict[str, Any]], prompts: list[str], data: Path, out: Path | None,
                   price: tuple[float, float]) -> list[Row]:
    from contracts import ConnectionIn, RoleAssign, RoleBinding
    from tutor.providers import ProviderHub
    from tutor.testing.provider_mock import KEY, MockServer
    from tutor.testing import scenarios_v11 as v11

    scripted = v11.LiveDraw()

    def reply(body: dict[str, Any]) -> str:
        """live_draw's answers; any other question on p01 gets the §3.7 drawing (v4) or the plain answer (v3), so
        the drawing measurements run too. Other lessons: !fallback."""
        text = scripted.reply(body)
        version, _, _ = v11.classify(body)
        if text == v11.FALLBACK and version and "".join(scripted.problem.split()[:1]) in json.dumps(body, ensure_ascii=False):
            return v11.ANSWER_DRAW if version == "live@v4" else v11.PLAIN
        return text

    srv = MockServer().start()
    srv.cfg.reply = reply
    try:
        with tempfile.TemporaryDirectory(prefix="lt-live-draw-") as tmp:
            hub = ProviderHub(Path(tmp) / "settings" / "providers.json", env={})
            conn = hub.upsert(None, ConnectionIn(name="mock", kind="anthropic", base_url=srv.anthropic_base, api_key=KEY))
            await hub.detect(conn.id)
            hub.assign([RoleAssign(role="answerer", binding=RoleBinding(connection=conn.id, model=MOCK_MODEL))])
            try:
                rows, _ = await run(questions, prompts, hub, data, out, price)
            finally:
                await hub.aclose()
    finally:
        srv.stop()
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="live_draw_eval.py", description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="against provider_mock (default; no key, no network)")
    mode.add_argument("--real", action="store_true", help="the configured answerer role (manual, billable)")
    ap.add_argument("--yes", action="store_true", help="--real: run after printing the estimate")
    ap.add_argument("--max-usd", type=float, default=5.0, help="--real: refuse when the estimate is above this")
    ap.add_argument("--prompt", default="v4", help="v4, v3 or v3,v4 (v3 = the v1.0 prompt, for the §11 comparisons)")
    ap.add_argument("--id", action="append", help="only these question ids (repeatable)")
    ap.add_argument("--data", type=Path, help="data directory to read lessons from (default LT_DATA_DIR)")
    ap.add_argument("--questions", type=Path, default=QUESTIONS)
    ap.add_argument("--price", default=",".join(f"{p:g}" for p in PRICE), help="USD per Mtok: input,output")
    ap.add_argument("--no-write", action="store_true", help="do not write .results/live-draw-*/")
    args = ap.parse_args(argv)
    prompts = [p.strip() for p in args.prompt.split(",") if p.strip()]
    if not prompts or any(p not in ("v3", "v4") for p in prompts):
        ap.error("--prompt wants v3, v4 or v3,v4")
    try:
        price = tuple(float(x) for x in args.price.split(","))
        assert len(price) == 2
    except (ValueError, AssertionError):
        ap.error("--price wants two numbers: input,output")
    from tutor.prep.config import load_settings

    settings = load_settings(**({"data_dir": args.data.resolve()} if args.data else {}))
    data = settings.data_dir
    questions = load_questions(args.questions, args.id)
    out = None if args.no_write else results_dir()

    if not args.real:
        rows = asyncio.run(run_mock(questions, prompts, data, out, price))  # type: ignore[arg-type]
        print(json.dumps(summary(rows), ensure_ascii=False, indent=1))
        if out is not None:
            print(f"wrote {out}")
        return 0

    if os.environ.get("CI"):
        print("--real is manual only (CI is set): it calls a billable provider.", file=sys.stderr)
        return 2
    from tutor.prep.toolchain import load_toolchain
    from tutor.providers import ProviderHub

    hub = ProviderHub.from_settings(settings)
    role = hub.resolve("answerer")
    if role is None:
        print("--real: 设置页里「现场回答」还没有模型（answerer 未配置），不跑。", file=sys.stderr)
        return 2
    est = estimate(questions, prompts, hub, role, data, load_toolchain(), price)  # type: ignore[arg-type]
    print(f"estimate (upper bound): {json.dumps(est, ensure_ascii=False)} at {price[0]:g}/{price[1]:g} USD per Mtok "
          f"for answerer = {role.binding.connection}:{role.binding.model}")
    if est["usd_max"] > args.max_usd:
        print(f"the estimate is above --max-usd {args.max_usd:g}: not run", file=sys.stderr)
        return 1
    if not args.yes:
        print("not run: add --yes to run it (billable)")
        return 0

    async def go() -> list[Row]:
        try:
            rows, _ = await run(questions, prompts, hub, data, out, price)  # type: ignore[arg-type]
            return rows
        finally:
            await hub.aclose()

    rows = asyncio.run(go())
    print(json.dumps(summary(rows), ensure_ascii=False, indent=1))
    if out is not None:
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
