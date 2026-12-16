"""Evaluation run of the general tier (docs/V05-ARCH.md §9.4 WP8-I; TEACH §19.6): the twelve problems of
``fixtures/eval/general/*.case`` go through the app's own path — ``ProviderHub`` → ``ProviderModel`` → the
prep pipeline (real compiler, kernel and vet layer) → the live answerer — and every case is measured.

    scripts/py python fixtures/tools/eval_run.py                    # = --mock (CI): provider_mock, no key, no network
    scripts/py python fixtures/tools/eval_run.py --mock --case g05 --json
    scripts/py python fixtures/tools/eval_run.py --real             # manual only, billable, see below

``--mock`` (default)  starts ``tutor.testing.provider_mock`` on a free local port, adds one connection to a
                      ProviderHub in a temporary data folder through the hub's own API (``upsert`` / ``detect`` /
                      ``assign``), and serves each case's scripted answers (``scenarios_v05.from_case``) over the
                      Anthropic wire protocol. Exit 1 unless every case is ready, the expected value is among
                      the kernel facts, no spoken number is unsourced and every live answer plays.
                      **A mock pass says nothing about quality** (V05-ARCH R1): it checks the plumbing and the
                      measurements.
``--real``            the provider the user configured on the settings page, read the way the app reads it
                      (``ProviderHub.from_settings(load_settings())``; the roles are listed from its keyless
                      ``view()``). This tool never opens a settings or key file itself. Refused when the
                      ``lesson_writer`` role has no model or when ``CI`` is set. The model writes every lesson
                      from scratch (the scripted answers are not used; nothing is cached), lessons go to a
                      temporary folder, TTS is silent unless ``--voice``. Writes ``.results/eval-<date>.json``
                      at the repository root (``-2``, ``-3``… when that day already has one) and exits 0 whatever
                      the numbers: it is a measurement, never part of any acceptance.

Measured per case (all numbers, codes and ids; never problem, script, question or answer text):

* ``status`` / ``reason`` (``LessonState``), ``tier``, ``dual``, ``answer_hit`` (the case's expected value is the
  exact value of some kernel fact; in real mode the slot names are the model's, so this is by value),
* model requests and repair rounds per step (``fig`` / ``scheme`` / ``dual`` / ``script`` / ``live``), model time
  per step, the whole preparation time,
* the vet counts of the lesson (``ok`` / ``open``, ``open`` ratio, ``vet_why`` of the open blocks), ``[核验]``
  diagnostics sent to repair rounds, sentences and ``Utt.vet = open`` sentences, spoken numbers by source
  (``vet_report.py``'s rules) and how many are unsourced or break rule G2, ``Lesson.warnings`` codes,
* the live answer to the case's ``heard`` question, or ``DEFAULT_QUESTION`` (one turn, ``live@v2``): ``ok`` or the fallback code, sentences,
  ms to the first compiled sentence (and, with ``--voice``, voiced), total ms, re-asks.

Totals: ready / answer-hit / live-ok rates, repair rounds per case, overall ``open`` ratio (G4 wants < 40 %),
p50 / p95 of preparation and first-live-sentence times.

Engines (docs/PREP-HARNESS.md §8, §9): without ``--engine`` a lesson is written in one piece (``generate.write_unknown``,
as before). ``--engine legacy`` / ``--engine harness`` prepare it the way the app does, while it plays (``PrepDeps.stream``),
with the legacy streamed writer or the per-stanza harness; ``--engine both`` runs every case with each and prints a
comparison. With an engine every case also reports its cost (``meta.json``-style call rows priced with ``--price``),
token counts (and, phase 3, the provider prompt-cache hit rate: cache read / all input, overall and per step), the time
of the first model-written stanza (``stanza.ready`` after b0), repair rounds per stanza and the
``[讲法]`` diagnostics sent back to repair rounds. Every case (with or without an engine) reports ``repair_causes``: the
rule ids / categories of the diagnostics its repair rounds sent back (``tutor.prep.causes``, counts only), summed per
engine and printed as a "top repair causes" line. Phase 2 (step A, the task model's ProblemCard): with the harness, when
the ``task`` role has a model of its own (the mock's connection lists a Haiku, so ``--mock`` runs step A; the scripted
card is each case's ``analyze`` section), every case reports ``card`` (``meta.json`` ``harness.card``: ok, attempts,
counts) and each engine ``fig_attempts_avg`` and ``cards_ok / cards``; ``LT_PREP_ANALYZE=off`` (or ``on``) forces step A
off (or on, even on the writer's model) to compare. Phase 4: every case reports ``cross_repeat`` (``meta.json``
``teaching``: sentences that say again what an earlier stanza said, recorded only) and, with the harness and a task model,
``review`` (step F: reviews asked / answered, remarks per kind, why a review gave none; ``LT_PREP_REVIEW``); each engine
sums them into a "review remarks … cross-stanza repeats" line. The old-vs-new comparison on five problems (manual, billable):

    scripts/py python fixtures/tools/eval_run.py --real --engine both --no-live --case g01 --case g02 --case g04 --case g07 --case g10

v1.2 (docs/V12-ARCH.md §10, WP12-0), for the upstream-frozen paired exemplar experiment; without these flags a run and its
JSON are as before (new per-case fields aside):

``--answer-cache DIR``   the response cache of ``ProviderModel`` in DIR (off by default: nothing is cached, also with
                         ``--real``). Every request is written there; with ``--mock`` the connection gets a fixed id so a
                         second mock run has the same labels (the label is part of the key). Live answers are never cached.
``--replay-steps a,b``   only these steps (``analyze``, ``fig``, ``scheme``, ``dual``…: the accounting step of each request)
                         read the answer cache; every step still writes it. Without it every step reads. Needs
                         ``--answer-cache``. ``cache_hits`` per case counts the requests answered from the cache (they cost
                         nothing and are not provider calls).
``--exemplars DIR|none`` ``none``: the control arm, ``LT_PREP_EXEMPLARS=off`` while the run lasts. DIR: a folder of lesson
                         packages (e.g. ``<--keep of R0>/harness/lessons``) given to the pipeline as ``PrepDeps.exemplars =
                         FolderExemplars(DIR)`` with ``LT_PREP_EXEMPLARS=<--exemplar-steps>`` (``stanza``, default, or
                         ``all``). Until the pipeline side exists (WP12-2 / WP12-5) DIR is refused (exit 2), never ignored.
``--budget-usd X``       no new case is opened once the estimated cost so far (``--price``, all steps, cache hits free)
                         reaches X; the case running when it is reached finishes. Skipped cases are listed under ``budget``.

Per case, new: ``cache_hits`` (step -> requests answered from the answer cache), ``unit_first_pass`` (harness: stanzas,
stanzas without a repair round, their ratio), ``exemplars`` (``meta.json``'s record: state, mode, picks ids and numbers)
and ``copy_ratio`` (share of the lesson's spoken clauses of at least 8 characters, read as ``teaching._plain``, that one of
its exemplars says word for word; None without exemplars). ``fixtures/tools/exemplar_ab.py`` compares the result files.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import importlib.util
import json
import math
import os
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "fixtures" / "eval" / "general"
RESULTS = ROOT / ".results"
STEPS = ("analyze", "fig", "scheme", "dual", "script", "stanza", "qa", "review", "live")
ENGINES = ("legacy", "harness")
# USD per million tokens: uncached input, output, cache read, cache write (docs/PREP-HARNESS.md §8; a Sonnet-class price,
# only for relative numbers: the gateway's bill is the truth). ``--price`` overrides.
PRICE = (3.0, 15.0, 0.3, 3.75)
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
MOCK_MODEL = "claude-opus-5-5"  # a model the provider mock lists (any of its Anthropic models works)
TOOL_VERSION = 1
# asked when a case has no ``heard`` line: a plain follow-up any lesson can take (fixed text, never the student's)
DEFAULT_QUESTION = "这一步为什么这样做？"
MOCK_CONN_ID = "conn-evalmock"  # --mock with --answer-cache: a fixed connection id, so labels (and cache keys) repeat
EXEMPLAR_ENV = "LT_PREP_EXEMPLARS"  # docs/V12-ARCH.md §13: off | stanza | all
EXEMPLAR_STEPS = ("stanza", "all")
COPY_MIN = 8  # copy_ratio: clauses of at least this many plain characters (docs/V12-ARCH.md §10.4)


def _vet_report():
    """``fixtures/tools/vet_report.py`` (read-only reuse of its counting rules)."""
    name = "_lt_vet_report"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("vet_report.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up while the class is built
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- what one case gives


@dataclass
class LiveRun:
    asked: bool = False
    outcome: str = "-"  # ok | <Fallback reason> | provider:<code> | error:<type> | no_answerer | no_package
    sentences: int = 0
    first_ms: float | None = None  # first compiled sentence (unvoiced unless --voice)
    total_ms: float | None = None
    reasks: int = 0


@dataclass
class CaseRun:
    id: str
    topic: str
    status: str = "?"
    reason: str | None = None
    tier: str | None = None
    dual: str | None = None
    answer_hit: bool | None = None
    prep_ms: float = 0.0
    calls: dict[str, int] = field(default_factory=dict)
    repairs: dict[str, int] = field(default_factory=dict)
    model_ms: dict[str, float] = field(default_factory=dict)
    vet: dict[str, int] = field(default_factory=dict)
    open_ratio: float | None = None
    open_why: dict[str, int] = field(default_factory=dict)
    vet_diagnostics: int = 0
    utts: int = 0
    utts_open: int = 0
    numbers: dict[str, int] = field(default_factory=dict)
    unsourced: int = 0
    g2_unflagged: int = 0
    warnings: list[str] = field(default_factory=list)
    live: LiveRun = field(default_factory=LiveRun)
    # with --engine (docs/PREP-HARNESS.md §8)
    engine: str | None = None
    tokens: dict[str, int] = field(default_factory=dict)
    step_tokens: dict[str, dict[str, int]] = field(default_factory=dict)  # per step (phase 3: prompt-cache hits)
    cost_usd: float | None = None
    first_unit_ms: float | None = None  # first model-written stanza.ready (after b0), from the start of the prep
    unit_repairs: dict[str, int] = field(default_factory=dict)  # stanza id -> repair rounds (harness rows)
    teaching_diags: int = 0  # [讲法] diagnostics sent back to repair rounds
    # rule id / category -> diagnostics of that kind sent back by repair rounds (meta.json calls[].causes; ids only)
    repair_causes: dict[str, int] = field(default_factory=dict)
    # harness: kind -> slips fixed in code before a check, no repair round (meta.json harness.normalized)
    normalized: dict[str, int] = field(default_factory=dict)
    # harness step A (docs/PREP-HARNESS.md §3): meta.json harness.card (ok, attempts, why, counts; never card text);
    # empty when step A did not run (no task model of its own, LT_PREP_ANALYZE)
    card: dict[str, Any] = field(default_factory=dict)
    # phase 4 (docs/PREP-HARNESS.md §3 step F): meta.json harness.review (asked, ok, remarks per kind, why; never remark text);
    # empty when step F did not run (no task model of its own, LT_PREP_REVIEW)
    review: dict[str, Any] = field(default_factory=dict)
    # phase 4: [讲法] 跨段重复 warnings of the lesson (meta.json teaching.cross_repeat; recorded, never repaired)
    cross_repeat: int = 0
    # the prompt versions this case was prepared with (meta.json prompts: name -> "<file>@v<n>"), so a run whose prompts
    # changed part-way is visible (docs/PREP-HARNESS.md §11 items 29, 30)
    prompts: dict[str, str] = field(default_factory=dict)
    # every model request of the case in order: step, unit (stanza id), start and length in ms from the start of the
    # prep (docs/PREP-HARNESS.md §11 item 30: which requests ran one after another before the first stanza)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    # v1.2 (docs/V12-ARCH.md §10.4): step -> requests answered from the answer cache (--answer-cache), not provider calls
    cache_hits: dict[str, int] = field(default_factory=dict)
    # harness: {"units": stanzas asked, "first_pass": stanzas without a repair round, "rate"}; None without stanza rows
    unit_first_pass: dict[str, Any] | None = None
    # meta.json ``exemplars`` (state, mode, picks: ids and numbers only); empty when the pipeline wrote none
    exemplars: dict[str, Any] = field(default_factory=dict)
    # share of the lesson's spoken clauses (>= COPY_MIN plain characters) said word for word by one of its exemplars
    copy_ratio: float | None = None

    @property
    def passed(self) -> bool:
        """The mock gate: everything a scripted case is built to do."""
        return (self.status == "ready" and self.answer_hit is True and self.unsourced == 0
                and self.g2_unflagged == 0 and (not self.live.asked or self.live.outcome == "ok"))

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["passed"] = self.passed
        return d


# ---------------------------------------------------------------- the model, timed


def _step_of(req: Any) -> str:
    """fig | scheme | dual | script | live of one ModelRequest (``req.prompt`` is ``<file>@<version>``)."""
    if req.role == "live":
        return "live"
    name = (req.prompt or "").split("@", 1)[0]
    if name in STEPS:
        return name
    from tutor.testing.scenarios_v05 import classify

    return classify(req.system, req.messages)


def _timed_model(hub: Any, cache_dir: Path | None = None, read_steps: frozenset[str] | None = None) -> Any:
    """A ``ProviderModel`` that counts requests, repair rounds and time per step. No response cache unless
    ``cache_dir`` (``--answer-cache``); ``read_steps`` (``--replay-steps``): only these steps read it."""
    from tutor.modelport.provider import ProviderModel

    class TimedModel(ProviderModel):
        def __init__(self) -> None:
            super().__init__(hub, cache_dir=cache_dir, read_steps=read_steps)
            self.calls: Counter[str] = Counter()
            self.repairs: Counter[str] = Counter()
            self.ms: Counter[str] = Counter()
            self.vet_lines = 0
            self.teaching_lines = 0
            self.rows: list[dict[str, Any]] = []
            self.on_call = self.rows.append  # the accounting rows (tokens per call), counts only
            self.t_case: float | None = None  # perf_counter at the start of the case's prep (run_case sets it)
            self.timeline: list[dict[str, Any]] = []

        def take_timeline(self) -> list[dict[str, Any]]:
            out = sorted(self.timeline, key=lambda r: r["at_ms"])
            self.timeline = []
            return out

        def take(self) -> tuple[dict[str, int], dict[str, int], dict[str, float], int]:
            out = dict(self.calls), dict(self.repairs), {k: round(v, 1) for k, v in self.ms.items()}, self.vet_lines
            self.calls, self.repairs, self.ms, self.vet_lines = Counter(), Counter(), Counter(), 0
            return out

        def take_rows(self) -> tuple[list[dict[str, Any]], int]:
            rows, n = list(self.rows), self.teaching_lines
            self.rows.clear()
            self.teaching_lines = 0
            return rows, n

        def _count(self, req: Any, t0: float) -> None:
            step = _step_of(req)
            repair = req.role == "repair" or any(m.role == "assistant" for m in req.messages)
            self.calls[step] += 1
            self.repairs[step] += int(repair)
            self.ms[step] += (time.perf_counter() - t0) * 1000
            if self.t_case is not None:  # step and stanza id only, never text
                self.timeline.append({"step": step, "unit": getattr(req, "unit", None), "repair": repair,
                                      "at_ms": round((t0 - self.t_case) * 1000), "ms": round((time.perf_counter() - t0) * 1000)})
            if repair and req.messages:  # counted, the prompt itself is not kept
                self.vet_lines += len(_vet_report().vet_lines(req.messages[-1].content))
                self.teaching_lines += req.messages[-1].content.count("[讲法]")

        async def complete(self, req: Any) -> str:
            t0 = time.perf_counter()
            try:
                return await super().complete(req)
            finally:
                self._count(req, t0)

        async def stream(self, req: Any):  # the legacy streamed script request
            t0 = time.perf_counter()
            try:
                async for delta in super().stream(req):
                    yield delta
            finally:
                self._count(req, t0)

    return TimedModel()


class TimedChat:
    """The answerer's ``ChatClient`` with the live request counted on the same ``TimedModel``."""

    def __init__(self, client: Any, model: Any) -> None:
        self.client, self.model = client, model

    async def stream(self, req: Any):
        t0 = time.perf_counter()
        self.model.calls["live"] += 1
        self.model.repairs["live"] += int(any(m.role == "assistant" for m in req.messages))
        try:
            async for delta in self.client.stream(req):
                yield delta
        finally:
            self.model.ms["live"] += (time.perf_counter() - t0) * 1000


# ---------------------------------------------------------------- one case


def answer_hit(expected: str, kernel: dict[str, Any]) -> bool | None:
    """Is ``expected`` (SymPy ``str``) the exact value of some kernel fact? None: no facts at all."""
    exacts = [f.get("exact") for fig in kernel.values() if isinstance(fig, dict)
              for f in (fig.get("facts") or {}).values() if isinstance(f, dict) and f.get("exact")]
    if not exacts:
        return None
    want = expected.replace(" ", "")
    if any(str(e).replace(" ", "") == want for e in exacts):
        return True
    try:
        import sympy as sp

        target = sp.sympify(expected)
        for e in exacts:
            try:
                if sp.simplify(sp.sympify(str(e)) - target) == 0:
                    return True
            except (sp.SympifyError, TypeError, ValueError, SyntaxError, AttributeError):
                continue
    except (ImportError, TypeError, ValueError, SyntaxError):
        return False
    return False


async def _live(case: Any, lesson: Any, folder: Path, hub: Any, model: Any, voice: Any) -> LiveRun:
    """One live turn for the case's ``heard`` question (or ``DEFAULT_QUESTION``); only counts and times are kept."""
    from tutor.live.answerer import Fallback, LiveAnswerer
    from tutor.providers.base import ProviderError

    run = LiveRun(asked=True)
    r = hub.resolve("answerer")
    if r is None:
        run.outcome = "no_answerer"
        return run
    la = LiveAnswerer(lesson, folder)
    await asyncio.to_thread(la.warm)
    if la.package() is None:
        run.outcome = "no_package"
        return run
    chat = TimedChat(hub.chat_client(r.connection), model)
    question = case.heard or DEFAULT_QUESTION
    req = la.request(r, question, None, [], "live1")

    def put(_utt_id: str, _audio: bytes, _mime: str) -> str:
        return "mem:discarded"  # the eval keeps no audio (privacy: nothing on disk)

    t0 = time.perf_counter()
    try:
        async for _utt in la.answer(chat, req, 1, voice, put, question=question):
            run.sentences += 1
            if run.first_ms is None:
                run.first_ms = round((time.perf_counter() - t0) * 1000, 1)
        run.outcome = "ok" if run.sentences else "empty"
    except Fallback as e:
        run.outcome = e.reason
    except ProviderError as e:
        run.outcome = f"provider:{e.code}"
    except Exception as e:  # noqa: BLE001 - one broken answer is a measurement, not a crash
        run.outcome = f"error:{type(e).__name__}"
    run.total_ms = round((time.perf_counter() - t0) * 1000, 1)
    run.reasks = la.reasks
    return run


def cost(rows: list[dict[str, Any]], price: tuple[float, float, float, float] = PRICE) -> tuple[dict[str, int], float]:
    """Token totals of the call rows (live answers excluded) and their price in USD (``price`` per million tokens:
    uncached input, output, cache read, cache write)."""
    tokens = {k: sum(int(r.get(k, 0)) for r in rows if r.get("step") != "live") for k in TOKEN_KEYS}
    usd = sum(tokens[k] * p for k, p in zip(TOKEN_KEYS, price)) / 1e6
    return tokens, round(usd, 4)


def cache_hit(tokens: dict[str, int]) -> float | None:
    """Provider prompt-cache hit rate: cache read / all input (uncached + cache read + cache write); None without input."""
    total = sum(int(tokens.get(k, 0)) for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
    return round(tokens.get("cache_read_tokens", 0) / total, 3) if total else None


def step_tokens(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Token totals per step (live answers excluded)."""
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        if r.get("step") == "live":
            continue
        got = out.setdefault(str(r.get("step")), {k: 0 for k in TOKEN_KEYS})
        for k in TOKEN_KEYS:
            got[k] += int(r.get(k, 0))
    return out


def repair_causes(rows: list[dict[str, Any]], step: str | None = None) -> dict[str, int]:
    """The ``causes`` of the repair rows (of one ``step``, or all), added up: which rules sent drafts back."""
    out: Counter[str] = Counter()
    for r in rows:
        if r.get("causes") and (step is None or r.get("step") == step):
            out.update(r["causes"])
    return dict(out)


def unit_repairs(rows: list[dict[str, Any]]) -> dict[str, int]:
    out: Counter[str] = Counter()
    for r in rows:
        if r.get("unit") and r.get("repair"):
            out[str(r["unit"])] += 1
    return dict(out)


def cache_hits(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Step -> requests answered from the answer cache (``result == "cached"``)."""
    return dict(Counter(str(r.get("step")) for r in rows if r.get("result") == "cached"))


def unit_first_pass(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Stanzas asked (``step == "stanza"`` rows with a unit) and how many of them never had a repair round."""
    units = {str(r["unit"]) for r in rows if r.get("step") == "stanza" and r.get("unit")}
    if not units:
        return None
    repaired = {str(r["unit"]) for r in rows if r.get("step") == "stanza" and r.get("unit") and r.get("repair")}
    first = len(units - repaired)
    return {"units": len(units), "first_pass": first, "rate": round(first / len(units), 3)}


_CLAUSE = re.compile(r"[。！？!?；;，,：:\n]")
_CUE = re.compile(r"@\d+")


def spoken_clauses(src: str) -> list[str]:
    """The spoken clauses (``> `` lines, cue marks dropped, split at sentence and clause marks) of a script, read as
    ``teaching._plain``, that have at least ``COPY_MIN`` characters."""
    from tutor.prep.teaching import _plain

    out = []
    for line in src.splitlines():
        s = line.strip()
        if not s.startswith(">"):
            continue
        for part in _CLAUSE.split(_CUE.sub("", s[1:])):
            p = _plain(part)
            if len(p) >= COPY_MIN:
                out.append(p)
    return out


def copy_ratio(src: str, exemplars: list[str]) -> float | None:
    """Share of ``src``'s spoken clauses that one of the ``exemplars`` scripts says word for word; None without
    exemplars or without clauses."""
    if not exemplars:
        return None
    mine = spoken_clauses(src)
    if not mine:
        return None
    theirs = {c for e in exemplars for c in spoken_clauses(e)}
    return round(sum(c in theirs for c in mine) / len(mine), 3)


def pick_ids(record: dict[str, Any]) -> list[str]:
    """Lesson ids of every pick of a ``meta.json`` ``exemplars`` record (any step), in order, once each."""
    picks = record.get("picks") or {}
    rows = [p for step in (picks.values() if isinstance(picks, dict) else [picks]) for p in (step or [])]
    ids = [p.get("id") if isinstance(p, dict) else (p[1] if isinstance(p, (list, tuple)) and len(p) > 1 else None)
           for p in rows]
    return list(dict.fromkeys(str(i) for i in ids if i))


# ---------------------------------------------------------------- v1.2: exemplars, answer cache, budget


@dataclass
class ExemplarArm:
    """What ``--exemplars`` hands to the pipeline: ``PrepDeps`` fields and the environment while the run lasts."""

    mode: str  # off | stanza | all
    pack: Path | None = None
    deps: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)

    def head(self) -> dict[str, Any]:
        return {"mode": self.mode, "pack": self.pack.name if self.pack else None}  # the folder's name, not its path


class ExemplarsUnavailable(RuntimeError):
    """``--exemplars DIR`` before the pipeline side (WP12-2 ``FolderExemplars``, WP12-5 ``PrepDeps.exemplars``) exists."""


def exemplar_arm(spec: str | None, steps: str = "stanza") -> ExemplarArm | None:
    """``--exemplars``: None (flag absent: nothing is touched), ``none`` (``LT_PREP_EXEMPLARS=off``) or a folder of
    lesson packages (``PrepDeps.exemplars = FolderExemplars(DIR)``, ``LT_PREP_EXEMPLARS=<steps>``)."""
    if spec is None:
        return None
    if spec == "none":
        return ExemplarArm("off", env={EXEMPLAR_ENV: "off"})
    pack = Path(spec)
    if not pack.is_dir():
        raise ExemplarsUnavailable(f"--exemplars {spec}: no such folder")
    from tutor.prep.pipeline import PrepDeps

    try:
        from tutor.prep.exemplars import FolderExemplars  # type: ignore[attr-defined]
    except ImportError:
        try:
            from tutor.prep.exemplars.source import FolderExemplars  # type: ignore[no-redef]
        except ImportError:
            FolderExemplars = None  # noqa: N806
    if FolderExemplars is None or "exemplars" not in {f.name for f in dataclasses.fields(PrepDeps)}:
        raise ExemplarsUnavailable("--exemplars DIR needs the pipeline side of docs/V12-ARCH.md (FolderExemplars, "
                                   "PrepDeps.exemplars: WP12-2, WP12-5), not there yet; only --exemplars none works")
    return ExemplarArm(steps, pack, deps={"exemplars": FolderExemplars(pack)}, env={EXEMPLAR_ENV: steps})


@contextlib.contextmanager
def _env(values: dict[str, str]) -> Iterator[None]:
    """Set environment variables for the run, then put the old values back."""
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextlib.contextmanager
def _fixed_conn_id(on: bool) -> Iterator[None]:
    """--mock with --answer-cache: the hub names its connection ``MOCK_CONN_ID`` instead of a random id."""
    if not on:
        yield
        return
    from tutor.providers import store

    real = store.new_conn_id
    store.new_conn_id = lambda taken: MOCK_CONN_ID if MOCK_CONN_ID not in taken else real(taken)
    try:
        yield
    finally:
        store.new_conn_id = real


class Budget:
    """``--budget-usd``: estimated spend so far; no new case is opened once it reaches ``usd`` (None: no cap)."""

    def __init__(self, usd: float | None = None) -> None:
        self.usd, self.spent, self.skipped = usd, 0.0, []

    def open(self, case_id: str, engine: str | None) -> bool:
        if self.usd is not None and self.spent >= self.usd:
            self.skipped.append({"case": case_id, "engine": engine})
            return False
        return True

    def add(self, run: "CaseRun") -> None:
        self.spent += float(getattr(run, "spent_usd", 0.0) or 0.0)

    def head(self) -> dict[str, Any]:
        if self.usd is None:
            return {}
        return {"budget": {"usd": self.usd, "spent_usd": round(self.spent, 4), "skipped": list(self.skipped)}}


async def run_case(case: Any, hub: Any, data_dir: Path, *, voice: Any = None, live: bool = True,
                   on_request: Callable[[Any], None] | None = None, engine: str | None = None,
                   price: tuple[float, float, float, float] = PRICE, answer_cache: Path | None = None,
                   replay_steps: frozenset[str] | None = None, arm: ExemplarArm | None = None) -> CaseRun:
    """Prepare one case through ``hub`` (whatever its connection serves) and measure it. ``engine``: prepare it while
    it plays with that writer (legacy | harness); None writes it in one piece. ``answer_cache`` / ``replay_steps`` /
    ``arm``: ``--answer-cache`` / ``--replay-steps`` / ``--exemplars`` (docs/V12-ARCH.md §10)."""
    from tutor.prep.pipeline import PrepDeps, prepare
    from tutor.prep.toolchain import load_toolchain
    from tutor.tts import SilentTts

    vr = _vet_report()
    model = _timed_model(hub, answer_cache, replay_steps)
    lessons = data_dir / "lessons"
    lessons.mkdir(parents=True, exist_ok=True)
    deps = PrepDeps(model=model, toolchain=load_toolchain(), tts=SilentTts(),
                    materials=vr._offline_materials(lessons), lessons_dir=lessons, package_meta=True,
                    examples_dir=ROOT / "fixtures" / "scripts", stream=engine is not None, engine=engine or "legacy",
                    **(arm.deps if arm else {}))
    out = CaseRun(case.id, case.topic, engine=engine)
    if on_request is not None:
        on_request(case)
    t0 = time.perf_counter()
    model.t_case = t0

    def on_stanza(r: Any) -> None:
        if out.first_unit_ms is None and r.stanza != "b0":
            out.first_unit_ms = round((time.perf_counter() - t0) * 1000, 1)

    final = await prepare(case.id, deps, text=case.problem, on_stanza=on_stanza)
    out.prep_ms = round((time.perf_counter() - t0) * 1000, 1)
    out.status, out.reason, out.tier, out.dual = final.status, final.reason, final.tier, final.dual
    folder = lessons / case.id
    if (folder / "meta.json").is_file():
        meta = json.loads((folder / "meta.json").read_text())
        out.prompts = {k: str(v) for k, v in sorted((meta.get("prompts") or {}).items())}
        out.cross_repeat = int((meta.get("teaching") or {}).get("cross_repeat") or 0)
        if engine is not None:
            harness = meta.get("harness") or {}
            out.normalized = dict(harness.get("normalized") or {})
            out.card = dict(harness.get("card") or {})
            out.review = dict(harness.get("review") or {})
        if isinstance(meta.get("exemplars"), dict):
            out.exemplars = dict(meta["exemplars"])
            ids = pick_ids(out.exemplars)
            pack = arm.pack if arm else None
            srcs = [(pack / i / "script.bs").read_text(encoding="utf-8") for i in ids
                    if pack is not None and (pack / i / "script.bs").is_file()]
            if ids and (folder / "script.bs").is_file():
                out.copy_ratio = copy_ratio((folder / "script.bs").read_text(encoding="utf-8"), srcs)
    if final.status == "ready" and (folder / "lesson.json").is_file():
        rep = vr.report_package(folder)
        _, kernel, _, _ = vr.load_package(folder)
        out.answer_hit = answer_hit(case.value, kernel)
        out.vet = {"ok": rep.blocks.get("ok", 0), "open": rep.blocks.get("open", 0)}
        out.open_ratio = None if rep.open_ratio is None else round(rep.open_ratio, 3)
        out.open_why = dict(rep.open_why)
        out.utts, out.utts_open = rep.utts, rep.utts_open
        out.numbers = {s: rep.numbers.get(s, 0) for s in vr.SOURCES}
        out.unsourced, out.g2_unflagged = len(rep.unsourced), len(rep.g2_unflagged)
        out.warnings = vr.warning_codes(rep.warnings)
        out.dual = out.dual or rep.dual
        if live and final.lesson is not None:
            out.live = await _live(case, final.lesson, folder, hub, model, voice)
    out.calls, out.repairs, out.model_ms, out.vet_diagnostics = model.take()
    out.timeline = model.take_timeline()
    rows, out.teaching_diags = model.take_rows()
    out.repair_causes = repair_causes(rows)
    out.cache_hits = cache_hits(rows)
    out.unit_first_pass = unit_first_pass(rows)
    tokens, usd = cost(rows, price)
    out.spent_usd = usd  # --budget-usd (not a field: not in the JSON; with an engine it is cost_usd)
    if engine is not None:
        out.tokens, out.cost_usd = tokens, usd
        out.step_tokens = step_tokens(rows)
        out.unit_repairs = unit_repairs(rows)
    return out


# ---------------------------------------------------------------- the two modes


def _cases(ids: list[str] | None) -> list[Any]:
    from tutor.testing.scenarios_v05 import load_cases

    cases = load_cases(str(CASES))
    unknown = [i for i in ids or [] if i not in cases]
    if unknown:
        raise SystemExit(f"unknown case {', '.join(unknown)}; there are {', '.join(cases)}")
    return [cases[i] for i in ids] if ids else list(cases.values())


async def run_mock(ids: list[str] | None = None, keep: Path | None = None, live: bool = True,
                   engines: tuple[str | None, ...] = (None,),
                   price: tuple[float, float, float, float] = PRICE, answer_cache: Path | None = None,
                   replay_steps: frozenset[str] | None = None, arm: ExemplarArm | None = None,
                   budget: Budget | None = None) -> tuple[list[CaseRun], dict[str, Any]]:
    """Every case against ``provider_mock`` through a real ProviderHub (temporary settings file)."""
    from contracts import ConnectionIn, RoleAssign, RoleBinding
    from tutor.providers import ProviderHub
    from tutor.testing.provider_mock import KEY, MockServer
    from tutor.testing.scenarios_v05 import from_case

    cases = _cases(ids)
    budget = budget or Budget()
    srv = MockServer().start()
    runs: list[CaseRun] = []
    try:
        with tempfile.TemporaryDirectory(prefix="lt-eval-") as tmp:
            base = Path(keep) if keep else Path(tmp)
            hub = ProviderHub(Path(tmp) / "settings" / "providers.json", env={})
            with _fixed_conn_id(answer_cache is not None):
                conn = hub.upsert(None, ConnectionIn(name="mock", kind="anthropic", base_url=srv.anthropic_base,
                                                     api_key=KEY))
            await hub.detect(conn.id)
            hub.assign([RoleAssign(role=role, binding=RoleBinding(connection=conn.id, model=MOCK_MODEL))
                        for role in ("lesson_writer", "answerer")])
            labels = _labels(hub)

            def serve(case: Any) -> None:
                sc = from_case(case)
                srv.cfg.reply = sc.reply

            try:
                for engine in engines:
                    for case in cases:
                        if not budget.open(case.id, engine):
                            continue
                        runs.append(await run_case(case, hub, base / (engine or "one-piece"), live=live, on_request=serve,
                                                   engine=engine, price=price, answer_cache=answer_cache,
                                                   replay_steps=replay_steps, arm=arm))
                        budget.add(runs[-1])
                        srv.cfg.log.clear()
            finally:
                await hub.aclose()
    finally:
        srv.stop()
    return runs, {"mode": "mock", **labels, **_head(answer_cache, replay_steps, arm, budget)}


def _head(answer_cache: Path | None, replay_steps: frozenset[str] | None, arm: ExemplarArm | None,
          budget: Budget) -> dict[str, Any]:
    """The v1.2 settings of a run, only those given (no paths: folder names at most)."""
    out: dict[str, Any] = {}
    if answer_cache is not None:
        out["answer_cache"] = {"replay_steps": sorted(replay_steps) if replay_steps is not None else "all"}
    if arm is not None:
        out["exemplars"] = arm.head()
    return {**out, **budget.head()}


def _labels(hub: Any) -> dict[str, Any]:
    """``<connection id>:<model>`` and source of the two model roles, from the hub's keyless view."""
    view = hub.view()
    out: dict[str, Any] = {}
    for st in view.roles:
        if st.role in ("lesson_writer", "task", "answerer", "tts"):
            b = st.binding
            out[st.role] = {"model": f"{b.connection}:{b.model}" if b else None, "source": st.source}
    return {"roles": out}


async def run_real(ids: list[str] | None = None, keep: Path | None = None, live: bool = True, voice: bool = False,
                   settings: Any = None, env: dict[str, str] | None = None, engines: tuple[str | None, ...] = (None,),
                   price: tuple[float, float, float, float] = PRICE, answer_cache: Path | None = None,
                   replay_steps: frozenset[str] | None = None, arm: ExemplarArm | None = None,
                   budget: Budget | None = None) -> tuple[list[CaseRun], dict[str, Any]]:
    """Every case with the configured provider. ``settings``: the app's ``Settings`` (default ``load_settings()``);
    ``env``: the environment the hub reads role overrides from (default the process environment, as in the app).
    Tests pass both, pointing at a settings file of their own that only knows the provider mock."""
    from tutor.prep.config import load_settings
    from tutor.providers import ProviderHub

    cases = _cases(ids)
    budget = budget or Budget()
    settings = settings or load_settings()
    hub = ProviderHub.from_settings(settings) if env is None else ProviderHub(settings.providers_file, env=env)
    runs: list[CaseRun] = []
    try:
        if hub.resolve("lesson_writer") is None:
            raise SystemExit("--real: 设置页里「备课写脚本」还没有模型（lesson_writer 未配置），不跑。")
        labels = _labels(hub)
        tts = hub.tts() if voice else None
        if voice and tts is None:
            raise SystemExit("--voice: 设置页里没有配置语音合成（tts 角色），不跑。")
        with tempfile.TemporaryDirectory(prefix="lt-eval-real-") as tmp:
            base = Path(keep) if keep else Path(tmp)
            for engine in engines:
                for case in cases:
                    if not budget.open(case.id, engine):
                        continue
                    runs.append(await run_case(case, hub, base / (engine or "one-piece"), voice=tts, live=live,
                                               engine=engine, price=price, answer_cache=answer_cache,
                                               replay_steps=replay_steps, arm=arm))
                    budget.add(runs[-1])
    finally:
        await hub.aclose()
    return runs, {"mode": "real", "voice": voice, **labels, **_head(answer_cache, replay_steps, arm, budget)}


# ---------------------------------------------------------------- totals and output


def _pct(values: list[float], p: float) -> float | None:
    """Nearest rank (sorted, index ceil(p·n) − 1, clamped)."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))]


def engine_summary(runs: list[CaseRun]) -> dict[str, Any]:
    """Cost, tokens, first model-written stanza and repairs of the runs of one engine."""
    n = len(runs)
    firsts = [r.first_unit_ms for r in runs if r.first_unit_ms is not None]
    usd = sum(r.cost_usd or 0 for r in runs)
    tokens = {k: sum(r.tokens.get(k, 0) for r in runs) for k in TOKEN_KEYS}
    by_step: dict[str, dict[str, int]] = {}
    for r in runs:
        for step, t in r.step_tokens.items():
            got = by_step.setdefault(step, {k: 0 for k in TOKEN_KEYS})
            for k in TOKEN_KEYS:
                got[k] += t.get(k, 0)
    return {
        "cost_usd": round(usd, 4), "cost_usd_per_case": round(usd / n, 4) if n else None,
        "tokens": tokens,
        # phase 3 (docs/PREP-HARNESS.md §7): provider prompt-cache hit rate, overall and per step
        "prompt_cache_hit": cache_hit(tokens),
        "prompt_cache_hit_by_step": {step: cache_hit(t) for step, t in sorted(by_step.items())},
        "first_unit_ms_p50": _pct(firsts, 0.5), "first_unit_ms_p95": _pct(firsts, 0.95),
        "unit_repairs": sum(sum(r.unit_repairs.values()) for r in runs),
        "teaching_diags": sum(r.teaching_diags for r in runs),
        "normalized": dict(sum((Counter(r.normalized) for r in runs), Counter())),
        # phase 2 acceptance: fig attempts per case (first answer + repair rounds), and step A's cards
        "fig_attempts_avg": round(sum(r.calls.get("fig", 0) for r in runs) / n, 2) if n else None,
        "cards": sum(bool(r.card) for r in runs), "cards_ok": sum(bool(r.card.get("ok")) for r in runs),
        # phase 4: step F's reviews (asked / answered, remarks by kind, why a review gave none)
        "reviews_asked": sum(r.review.get("asked", 0) for r in runs),
        "reviews_ok": sum(r.review.get("ok", 0) for r in runs),
        "review_remarks": dict(sum((Counter(r.review.get("remarks") or {}) for r in runs), Counter())),
        "review_why": dict(sum((Counter(r.review.get("why") or {}) for r in runs), Counter())),
    }


def causes_total(runs: list[CaseRun]) -> dict[str, int]:
    out: Counter[str] = Counter()
    for r in runs:
        out.update(r.repair_causes)
    return dict(out.most_common())


def summary(runs: list[CaseRun]) -> dict[str, Any]:
    n = len(runs)
    ready = [r for r in runs if r.status == "ready"]
    ok = sum(r.vet.get("ok", 0) for r in runs)
    opn = sum(r.vet.get("open", 0) for r in runs)
    asked = [r for r in runs if r.live.asked]
    firsts = [r.live.first_ms for r in asked if r.live.first_ms is not None]
    repairs = sum(sum(v for k, v in r.repairs.items() if k != "live") for r in runs)
    why: Counter[str] = Counter()
    for r in runs:
        why.update(r.open_why)
    return {
        "cases": n,
        "ready": len(ready),
        "ready_rate": round(len(ready) / n, 3) if n else None,
        "answer_hit": sum(r.answer_hit is True for r in runs),
        "answer_hit_rate": round(sum(r.answer_hit is True for r in runs) / n, 3) if n else None,
        "passed": sum(r.passed for r in runs),
        "repairs_per_case": round(repairs / n, 2) if n else None,
        "vet": {"ok": ok, "open": opn}, "open_ratio": round(opn / (ok + opn), 3) if ok + opn else None,
        "open_why": dict(why),
        "vet_diagnostics": sum(r.vet_diagnostics for r in runs),
        "unsourced": sum(r.unsourced for r in runs), "g2_unflagged": sum(r.g2_unflagged for r in runs),
        "failed_reasons": dict(Counter(r.reason or r.status for r in runs if r.status != "ready")),
        "prep_ms_p50": _pct([r.prep_ms for r in runs], 0.5), "prep_ms_p95": _pct([r.prep_ms for r in runs], 0.95),
        "live_asked": len(asked), "live_ok": sum(r.live.outcome == "ok" for r in asked),
        "live_outcomes": dict(Counter(r.live.outcome for r in asked)),
        "live_first_ms_p50": _pct(firsts, 0.5), "live_first_ms_p95": _pct(firsts, 0.95),
        "repair_causes": causes_total(runs),
        "cross_repeat": sum(r.cross_repeat for r in runs),  # phase 4: [讲法] 跨段重复 warnings (recorded only)
        "prompt_versions": prompt_versions(runs),
        # v1.2 (docs/V12-ARCH.md §10.4)
        "unit_first_pass": first_pass_total(runs),
        "exemplars_used": sum(r.exemplars.get("state") == "used" for r in runs),
        "copy_ratio_max": max((r.copy_ratio for r in runs if r.copy_ratio is not None), default=None),
        "cache_hits": dict(sum((Counter(r.cache_hits) for r in runs), Counter())),
    }


def first_pass_total(runs: list[CaseRun]) -> dict[str, Any] | None:
    """Pooled stanza first-pass rate: stanzas without a repair round / all stanzas, over the runs that have any."""
    got = [r.unit_first_pass for r in runs if r.unit_first_pass]
    if not got:
        return None
    units, first = sum(g["units"] for g in got), sum(g["first_pass"] for g in got)
    return {"units": units, "first_pass": first, "rate": round(first / units, 3) if units else None}


def prompt_versions(runs: list[CaseRun]) -> dict[str, list[str]]:
    """Prompt name -> the versions the cases used (meta.json prompts); a name with two versions means the prompts
    changed during the run."""
    seen: dict[str, set[str]] = {}
    for r in runs:
        for name, pid in r.prompts.items():
            seen.setdefault(name, set()).add(pid)
    return {k: sorted(v) for k, v in sorted(seen.items())}


def report(runs: list[CaseRun], head: dict[str, Any]) -> dict[str, Any]:
    out = {"tool": "eval_run", "version": TOOL_VERSION, "date": date.today().isoformat(), **head,
           "summary": summary(runs), "cases": [r.as_dict() for r in runs]}
    engines = [e for e in dict.fromkeys(r.engine for r in runs) if e is not None]
    if engines:
        out["engines"] = {e: {**summary([r for r in runs if r.engine == e]),
                              **engine_summary([r for r in runs if r.engine == e])} for e in engines}
    return out


def results_path(day: date | None = None, folder: Path = RESULTS) -> Path:
    """``.results/eval-<date>.json``; ``-2``, ``-3``… when that name is taken."""
    stem = f"eval-{(day or date.today()).isoformat()}"
    path, k = folder / f"{stem}.json", 2
    while path.exists():
        path, k = folder / f"{stem}-{k}.json", k + 1
    return path


def top_causes(counts: dict[str, int], n: int = 8) -> str:
    """``P3×5 tag_dup×3 …``: the most frequent repair causes (rule ids, never text)."""
    from tutor.prep.causes import top

    return top(counts, n)


def text_table(data: dict[str, Any]) -> str:
    def ms(v: float | None) -> str:
        return "-" if v is None else f"{v:.0f}"

    rows = [f"eval {data['mode']}  {data['date']}  lesson_writer={data['roles'].get('lesson_writer', {}).get('model')}  "
            f"task={data['roles'].get('task', {}).get('model')}  answerer={data['roles'].get('answerer', {}).get('model')}",
            f"{'case':<5} {'topic':<6} {'status':<20} {'tier':<8} {'dual':<7} {'hit':<4} {'calls':>5} {'rep':>4} "
            f"{'ok':>3} {'open':>4} {'unsrc':>5} {'prep_ms':>8} {'live':<14} {'1st_ms':>7}"]
    for c in data["cases"]:
        calls = sum(v for k, v in c["calls"].items() if k != "live")
        reps = sum(v for k, v in c["repairs"].items() if k != "live")
        status = c["status"] if c["status"] == "ready" else f"{c['status']}:{c['reason'] or '-'}"
        hit = {True: "yes", False: "NO", None: "-"}[c["answer_hit"]]
        rows.append(f"{c['id']:<5} {c['topic']:<6} {status[:20]:<20} {str(c['tier'] or '-'):<8} {str(c['dual'] or '-'):<7} "
                    f"{hit:<4} {calls:>5} {reps:>4} {c['vet'].get('ok', 0):>3} {c['vet'].get('open', 0):>4} "
                    f"{c['unsourced']:>5} {ms(c['prep_ms']):>8} {c['live']['outcome'][:14]:<14} {ms(c['live']['first_ms']):>7}")
    s = data["summary"]
    ratio = "-" if s["open_ratio"] is None else f"{100 * s['open_ratio']:.0f}%"
    rows.append(f"ready {s['ready']}/{s['cases']}  answer hit {s['answer_hit']}/{s['cases']}  passed {s['passed']}/{s['cases']}  "
                f"repairs/case {s['repairs_per_case']}  open {ratio}  unsourced {s['unsourced']}  "
                f"prep p50/p95 {ms(s['prep_ms_p50'])}/{ms(s['prep_ms_p95'])} ms  "
                f"live ok {s['live_ok']}/{s['live_asked']}  first sentence p50/p95 {ms(s['live_first_ms_p50'])}/{ms(s['live_first_ms_p95'])} ms")
    for e, es in (data.get("engines") or {}).items():
        rows.append(f"[{e}] ready {es['ready']}/{es['cases']}  answer hit {es['answer_hit']}/{es['cases']}  "
                    f"cost ${es['cost_usd']:.3f} (${es['cost_usd_per_case'] or 0:.3f}/case)  "
                    f"tokens in/out/cache r/w {es['tokens']['input_tokens']}/{es['tokens']['output_tokens']}/"
                    f"{es['tokens']['cache_read_tokens']}/{es['tokens']['cache_write_tokens']}  "
                    f"first stanza p50 {ms(es['first_unit_ms_p50'])} ms  repairs/case {es['repairs_per_case']}  "
                    f"stanza repairs {es['unit_repairs']}  [讲法] {es['teaching_diags']}  prep p50 {ms(es['prep_ms_p50'])} ms  "
                    f"fig attempts/case {es['fig_attempts_avg']}  cards {es['cards_ok']}/{es['cards']}")
        hit = es.get("prompt_cache_hit")
        steps = "  ".join(f"{k} {'-' if v is None else f'{100 * v:.0f}%'}"
                          for k, v in (es.get("prompt_cache_hit_by_step") or {}).items())
        rows.append(f"[{e}] prompt cache hit (cache read / input) {'-' if hit is None else f'{100 * hit:.0f}%'}  by step: {steps}")
        rows.append(f"[{e}] top repair causes: {top_causes(es.get('repair_causes') or {})}"
                    + (f"  fixed in code: {top_causes(es['normalized'])}" if es.get("normalized") else ""))
        remarks = es.get("review_remarks") or {}
        rows.append(f"[{e}] review remarks {sum(remarks.values())} ({top_causes(remarks) if remarks else 'none'}) from "
                    f"{es.get('reviews_ok', 0)}/{es.get('reviews_asked', 0)} reviews"
                    + (f" (no remarks: {top_causes(es['review_why'])})" if es.get("review_why") else "")
                    + f"  cross-stanza repeats {es.get('cross_repeat', 0)}")
    fp = s.get("unit_first_pass")
    if fp or s.get("cache_hits") or data.get("exemplars") or data.get("budget"):
        copy = s.get("copy_ratio_max")
        line = (f"stanza first pass {fp['first_pass']}/{fp['units']}" if fp else "stanza first pass -")
        line += f"  answer cache hits {sum((s.get('cache_hits') or {}).values())}"
        if data.get("exemplars"):
            line += (f"  exemplars {data['exemplars']['mode']} used {s.get('exemplars_used', 0)}/{s['cases']}"
                     f"  copy max {'-' if copy is None else f'{100 * copy:.0f}%'}")
        if data.get("budget"):
            b = data["budget"]
            line += f"  budget ${b['spent_usd']:.3f} of ${b['usd']:.3f}, skipped {len(b['skipped'])}"
        rows.append(line)
    mixed = {k: v for k, v in (s.get("prompt_versions") or {}).items() if len(v) > 1}
    if mixed:
        rows.append("prompts changed during the run: " + "  ".join(f"{k} {'/'.join(v)}" for k, v in mixed.items()))
    if not data.get("engines"):
        rows.append(f"top repair causes: {top_causes(s.get('repair_causes') or {})}  cross-stanza repeats {s.get('cross_repeat', 0)}")
    eng = data.get("engines") or {}
    if "legacy" in eng and "harness" in eng and eng["legacy"]["cost_usd"]:
        a, b = eng["legacy"], eng["harness"]
        gain = (None if a["first_unit_ms_p50"] is None or b["first_unit_ms_p50"] is None
                else a["first_unit_ms_p50"] - b["first_unit_ms_p50"])
        rows.append(f"harness / legacy: cost {100 * b['cost_usd'] / a['cost_usd']:.0f}%  "
                    f"first stanza earlier by {ms(gain)} ms  ready {b['ready']} vs {a['ready']}  "
                    f"fig attempts/case {b['fig_attempts_avg']} vs {a['fig_attempts_avg']}")
    return "\n".join(rows)


def main(argv: list[str] | None = None, *, settings: Any = None, env: dict[str, str] | None = None,
         results_dir: Path | None = None) -> int:
    """``settings`` / ``env`` / ``results_dir``: for tests of ``--real`` (see ``run_real``)."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="against provider_mock (default; CI)")
    mode.add_argument("--real", action="store_true", help="against the configured provider (manual, billable)")
    ap.add_argument("--case", action="append", help="only this case id (repeatable)")
    ap.add_argument("--no-live", action="store_true", help="skip the live answer of each case")
    ap.add_argument("--voice", action="store_true", help="--real: voice live answers with the tts role")
    ap.add_argument("--keep", type=Path, help="write the lesson packages here instead of a temporary folder")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--out", type=Path, help="also write the JSON here (--real always writes .results/eval-<date>.json)")
    ap.add_argument("--engine", choices=(*ENGINES, "both"),
                    help="prepare while playing with this writer (both: each case with each, plus a comparison)")
    ap.add_argument("--price", default=",".join(f"{p:g}" for p in PRICE),
                    help="USD per million tokens: input,output,cache_read,cache_write (default %(default)s)")
    ap.add_argument("--answer-cache", type=Path, metavar="DIR",
                    help="v1.2: cache model answers in DIR (every step writes; see --replay-steps for reads)")
    ap.add_argument("--replay-steps", metavar="a,b",
                    help="v1.2: only these steps read the answer cache (e.g. analyze,fig,scheme,dual); needs --answer-cache")
    ap.add_argument("--exemplars", metavar="DIR|none",
                    help="v1.2: none = control arm (LT_PREP_EXEMPLARS=off); DIR = exemplar lesson packages for the pipeline")
    ap.add_argument("--exemplar-steps", choices=EXEMPLAR_STEPS,
                    help="v1.2: with --exemplars DIR, which requests get an exemplar block (default stanza)")
    ap.add_argument("--budget-usd", type=float, metavar="X",
                    help="v1.2: open no new case once the estimated cost (--price) reaches X; the running case finishes")
    args = ap.parse_args(argv)
    engines: tuple[str | None, ...] = ENGINES if args.engine == "both" else ((args.engine,) if args.engine else (None,))
    try:
        price = tuple(float(x) for x in args.price.split(","))
        assert len(price) == 4
    except (ValueError, AssertionError):
        ap.error("--price wants four numbers: input,output,cache_read,cache_write")
    replay: frozenset[str] | None = None
    if args.replay_steps is not None:
        if args.answer_cache is None:
            ap.error("--replay-steps needs --answer-cache")
        replay = frozenset(x.strip() for x in args.replay_steps.split(",") if x.strip())
        unknown = sorted(replay - set(STEPS) - {"vision"})
        if unknown:
            ap.error(f"--replay-steps: unknown step {', '.join(unknown)}; steps are {', '.join(STEPS)}")
    if args.exemplar_steps and (args.exemplars is None or args.exemplars == "none"):
        ap.error("--exemplar-steps needs --exemplars DIR")
    if args.budget_usd is not None and args.budget_usd < 0:
        ap.error("--budget-usd wants a number >= 0")
    try:
        arm = exemplar_arm(args.exemplars, args.exemplar_steps or "stanza")
    except ExemplarsUnavailable as e:
        print(str(e), file=sys.stderr)
        return 2
    budget = Budget(args.budget_usd)
    v12 = {"answer_cache": args.answer_cache, "replay_steps": replay, "arm": arm, "budget": budget}

    if args.real:
        if os.environ.get("CI"):
            print("--real is manual only (CI is set): it calls a billable provider and is never part of acceptance.",
                  file=sys.stderr)
            return 2
        with _env(arm.env if arm else {}):
            runs, head = asyncio.run(run_real(args.case, args.keep, live=not args.no_live, voice=args.voice,
                                             settings=settings, env=env, engines=engines, price=price, **v12))
    else:
        if args.voice:
            ap.error("--voice needs --real")
        with _env(arm.env if arm else {}):
            runs, head = asyncio.run(run_mock(args.case, args.keep, live=not args.no_live, engines=engines, price=price,
                                             **v12))
    data = report(runs, head)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    print(text if args.json else text_table(data))
    targets = [args.out] if args.out else []
    if args.real:
        targets.append(results_path(folder=results_dir or RESULTS))
    for path in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {path}", file=sys.stderr)
    if args.real:
        return 0
    return 0 if all(r.passed for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
