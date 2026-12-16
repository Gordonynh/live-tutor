"""Writing a lesson while it plays (v0.6, docs/V05-ARCH.md §3.5): ``script@v2`` as a streamed request, checked
stanza by stanza.

    fig ─▶ scheme ─▶ [dual] ─▶ script@v2, streamed ─┬─ stanza b1 (+ its polls) ─▶ compile + vet ─▶ on_unit ─▶ voice, push
                                                   ├─ stanza b2 (+ its polls) ─▶ …   (repair ≤ 2, this stanza only)
                                                   ├─ …                              (still failing: stop, prep_tail)
                                                   └─ qa branches ─▶ whole-lesson compile (rule 6, qa, polls, scheme)

The model and compile side is here; voicing, baking, files and the ``stanza.ready`` events are the pipeline's
(``pipeline._Publisher``), reached through ``on_unit(lesson, stanza id)``.

* A **unit** is a ``stanza`` with the ``poll`` blocks written right after it (revision 11: a poll is compiled and
  pushed with its ``after`` stanza). A unit is complete when the next ``stanza`` or ``qa`` line arrives.
* Each unit is compiled with the model layer, every unit that passed before it and a temporary ``qa _fallback`` /
  ``qa _filler`` (``reading.TEMP_QAS``), with the compiler's ``partial=True`` (no rule 6, no qa structure, no G5,
  the scheme cut to the stanzas written so far; P1–P4 and vet are on). Rule-2 findings are errors, as in
  ``generate.check_script``; so are, in strict rounds, the ``[讲法]`` findings (``teaching``) of the unit being checked
  (of the qa part in the whole-lesson compile), never those of a stanza already pushed.
* A unit that fails is repaired alone, at most ``UNIT_FIXES`` times, with the units before it as context. When it
  still fails and every remaining error is inside its poll blocks, the polls are dropped (``poll_dropped``) and the
  stanza goes on; otherwise the lesson stops before it (``prep_tail``): what was pushed stays, the pipeline adds a
  fixed closing sentence. A stanza once pushed never changes.
* After the last unit the whole script (with the model's qa branches) is compiled once more without ``partial``;
  qa errors get ``QA_FIXES`` repair rounds; when the whole-lesson compile still fails, the lesson keeps what was
  pushed and the temporary qa branches.

The general tier without a checked model layer (``!unsupported``, template figures that kept failing) is not
streamed here: the calc comes with the script there and its second reading may mark the answer after the whole script
is compiled, which would change stanzas already played. Those lessons are written as in v0.5
(``generate.write_general``) and pushed in one piece. The prep harness streams them (``no_layer``,
``harness/general.py``): it asks for a general model layer first, so the second reading is done before any stanza.

Nothing here logs problem, script or answer text; diagnostics that mention a poll never reach a progress event or
a warning (P1–P3 diagnostics quote the expected answer).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from contracts import KernelResult, Lesson, LessonScheme, PrepProgress, ProblemCard

from ..live.board import entity_list, facts_table
from ..modelport import ModelPort, ModelRequest, Msg
from . import generate
from .generate import (ALIAS, FIG_PART, MAX_ATTEMPTS, MAX_FIXES, STEP_TIMEOUT_S, TEMPLATE_KINDS, StepFailed, Unsupported,
                       Written, _Job, assemble, fig_kind, fig_kinds, finish, numbered, strip_fences)
from .causes import repair_causes
from .materials import MaterialBundle
from .pictures import writer_rules
from .prompts import RULES, RULES_GENERAL, SCRIPT_MODE, cheatsheet, example, prompt
from .reading import TEMP_QAS
from .scheme import answer_of, script_diagnostics
from .toolchain import Compiled, DualKernel, DualMark, ScriptError, Toolchain, compiled_dual

log = logging.getLogger("tutor.prep")

UNIT_FIXES = 2  # repair rounds of one streamed stanza (§3.5)
QA_FIXES = 2  # repair rounds of the qa branches in the whole-lesson compile
POLL_MAX = 4  # = boardscript.poll.POLL_MAX: a streamed lesson never pushes a fifth poll
CLOSING = "后面的步骤我还没有核对好，这节课先讲到这里。"  # prep_tail: the fixed last sentence
CLOSING_ID = "end"  # the stanza that carries it
# prep_tail before the answer was said (§11 item 28): the closing sentence states the kernel's answer, so a lesson cut
# short never ends without it
CLOSING_ANSWER = "后面的步骤我还没有核对好，先告诉你结果：答案是{answer}。这节课先讲到这里。"
POLL_DETAIL = "提问块（poll）没有通过检查"  # what a progress event says instead of a poll diagnostic
_SECTION = re.compile(r"^(stanza|qa|poll)\s+(\S+)")
_STANZA_ID = re.compile(r"^stanza\s+(\S+)", re.M)
_FENCE = re.compile(r"^\s*```")
_LINE_NO = re.compile(r"^第(\d+)行")
_POLL_RULE = re.compile(r"\[规则(P\d?)\]")

OnUnit = Callable[[Lesson, str], Awaitable[None]]
# no_layer(job, reason=…, fallback_from=…, run=…, on_unit=…): the general tier without a model layer (write_streamed)
NoLayer = Callable[..., Awaitable["Outcome"]]


# ---------------------------------------------------------------- cutting the streamed answer


class Splitter:
    """Cuts a streamed script answer into the preamble (header lines, fig blocks), units (one stanza and the poll
    blocks after it) and the qa part. ``feed`` returns the units it completed."""

    def __init__(self) -> None:
        self.buf = ""
        self.pre: list[str] = []
        self.qa: list[str] = []
        self._unit: list[str] | None = None
        self._in_qa = False

    def feed(self, delta: str) -> list[str]:
        self.buf += delta.replace("\r\n", "\n")
        *lines, self.buf = self.buf.split("\n")
        return [u for ln in lines if (u := self._line(ln)) is not None]

    def end(self) -> list[str]:
        out = []
        if self.buf:
            line, self.buf = self.buf, ""
            if (u := self._line(line)) is not None:
                out.append(u)
        if (u := self._close()) is not None:
            out.append(u)
        return out

    def _line(self, line: str) -> str | None:
        if _FENCE.match(line):
            return None
        if self._in_qa:
            self.qa.append(line)
            return None
        m = _SECTION.match(line)
        if m and m.group(1) == "stanza":
            done = self._close()
            self._unit = [line]
            return done
        if m and m.group(1) == "qa":
            done = self._close()
            self._in_qa = True
            self.qa.append(line)
            return done
        if self._unit is None:
            self.pre.append(line)
        else:
            self._unit.append(line)
        return None

    def _close(self) -> str | None:
        if self._unit is None:
            return None
        text = "\n".join(self._unit).rstrip()
        self._unit = None
        return text

    @property
    def qa_text(self) -> str:
        return "\n".join(self.qa).strip()


def stanza_id(unit: str) -> str:
    m = _STANZA_ID.search(unit)
    return m.group(1) if m else "?"


def polls_of(unit: str) -> list[tuple[str, int, int]]:
    """``(poll id, first line, end line)`` of every poll block of a unit (0-based lines of the unit, end exclusive)."""
    lines = unit.splitlines()
    starts = [(i, m.group(2)) for i, ln in enumerate(lines) if (m := _SECTION.match(ln)) and m.group(1) == "poll"]
    return [(pid, i, starts[k + 1][0] if k + 1 < len(starts) else len(lines)) for k, (i, pid) in enumerate(starts)]


def without_polls(unit: str, ids: set[str]) -> str:
    lines = unit.splitlines()
    cut = {i for pid, a, b in polls_of(unit) if pid in ids for i in range(a, b)}
    return "\n".join(ln for i, ln in enumerate(lines) if i not in cut).rstrip()


def unit_in(out: str, sid: str) -> str | None:
    """The unit of stanza ``sid`` in a model answer (a repair may answer with the whole script)."""
    sp = Splitter()
    units = sp.feed(strip_fences(out) + "\n") + sp.end()
    return next((u for u in units if stanza_id(u) == sid), None)


def qa_in(out: str) -> str | None:
    """The qa part of a model answer (from its first ``qa`` line on)."""
    sp = Splitter()
    sp.feed(strip_fences(out) + "\n")
    sp.end()
    return sp.qa_text or None


def diag_line(d: str) -> int | None:
    m = _LINE_NO.match(d)
    return int(m.group(1)) if m else None


def own_lines(src: str, diags: list[str], partial: bool) -> list[str]:
    """The ``[讲法]`` diagnostics a check may raise: those in the part it is checking, from the last ``stanza`` line on
    (a unit, ``partial``) or from the first ``qa`` line on (the whole lesson). Stanzas pushed before were accepted,
    maybe by a last, non-strict round, and can no longer change: their findings must not fail what comes after."""
    pat = r"^stanza\s" if partial else r"^qa\s"
    starts = [no for no, ln in enumerate(src.splitlines(), 1) if re.match(pat, ln)]
    if not starts:
        return []
    start = starts[-1] if partial else starts[0]
    return [d for d in diags if (diag_line(d) or 0) >= start]


def poll_rules(diags: list[str]) -> list[str]:
    """The rule codes (P, P1 … P4) of poll diagnostics: all a warning may say about them."""
    return sorted({m.group(1) for d in diags for m in _POLL_RULE.finditer(d)})


def public(diag: str, problem: str) -> str:
    """A diagnostic safe for a progress event: nothing about a poll (its diagnostics quote the answer), quotes and
    problem text masked (``generate.public_detail``)."""
    if "poll" in diag or "[规则P" in diag:
        return POLL_DETAIL
    return generate.public_detail(diag, problem)


# ---------------------------------------------------------------- compiling


def _accepts(fn: Callable, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def compile_with(toolchain: Toolchain, src: str, bundle: MaterialBundle, problem: str, *, strict: bool,
                 dual: DualMark | None = None, scheme: LessonScheme | None = None, partial: bool = False) -> Compiled:
    """``Toolchain.compile`` with the v0.6 keywords ``partial`` and ``scheme`` (the compiler's poll and scheme rules).

    A toolchain that takes them gets them. ``prep/toolchain.py`` (WP6-M) does not yet: for the real one (it has a
    ``kernel``) the same call is made to ``boardscript.compile_detailed`` with the same options it uses
    (strict quotes, rule G4 a warning only, the dual mark applied to the kernel). G4 was still an error in strict rounds
    here after the toolchain made it a warning (dffa238): every streamed / harness prep with a scheme spent repairs on
    it that a stanza could not fix (the vet layer's own blind spots, 2026-12-13 eval: G4×4). Any other toolchain
    (the test stand-ins) compiles the whole script without them."""
    fn = toolchain.compile
    kw: dict = {"dual": dual} if dual is not None else {}
    want = {"partial": partial} if partial else {}
    if scheme is not None:
        want["scheme"] = scheme
    if all(_accepts(fn, k) for k in want):
        return fn(src, {ALIAS: bundle}, problem_text=problem, strict=strict, **kw, **want)
    kernel = getattr(toolchain, "kernel", None)
    if kernel is None:
        return fn(src, {ALIAS: bundle}, problem_text=problem, strict=strict, **kw)
    import boardscript

    k = DualKernel(kernel, dual) if dual is not None else kernel
    try:
        out = boardscript.compile_detailed(
            src, k, [bundle.index], problem_text=problem, materials={ALIAS: bundle.material}, strict_checks=strict,
            strict_quotes=True, open_rule="warn", scheme=scheme, partial=partial)
    except boardscript.ScriptError as e:
        raise ScriptError([str(d) for d in e.diags]) from e
    except Exception as e:  # noqa: BLE001 - model input must never crash prep (V05-A §6.2)
        log.exception("compiler crashed on a streamed script")
        raise ScriptError([f"第1行 编译器处理不了这份脚本（{type(e).__name__}）：这种写法暂时不支持，请换一种写法"]) from e
    return Compiled(out.lesson, dict(out.results))


def _scheme_prefix(scheme: LessonScheme, ids: list[str]) -> LessonScheme:
    from boardscript.poll import scheme_prefix

    return scheme_prefix(scheme, ids)


def _scheme_without_polls(scheme: LessonScheme, after: set[str]) -> LessonScheme:
    from boardscript.poll import scheme_without_polls

    return scheme_without_polls(scheme, after) if after else scheme


# ---------------------------------------------------------------- the result


@dataclass
class Outcome:
    written: Written  # script: the whole final script; compiled: the whole-lesson compile (figs, qa, kernel)
    streamed: bool  # False: written in one piece (see the module docstring), the pipeline pushes it at once
    units: list[str] = field(default_factory=list)  # stanza ids pushed through on_unit, in order
    stopped: str | None = None  # prep_tail: the stanza the lesson stopped before
    dropped: list[str] = field(default_factory=list)  # poll ids dropped (poll_dropped)
    repairs: int = 0  # unit and qa repair rounds asked
    harness: dict | None = None  # the prep harness's summary for meta.json (docs/PREP-HARNESS.md), None for legacy
    card: ProblemCard | None = None  # the prep harness's step A card (the lesson folder's card.json), None without one
    review: Any = None  # the prep harness's step F (``harness.review.Reviewer``): finished before meta.json, or None
    # the prep harness's meta.json ``exemplars`` record (docs/V12-ARCH.md §7.4: ids, numbers, state); None = none written
    exemplars: dict | None = None


def closing(written: Written) -> tuple[str, str | None]:
    """The closing sentence of a lesson cut short (prep_tail) and the answer slot it states (None: ``CLOSING`` as it
    was). The answer is the scheme's ``answer`` or, without one, the ask of the model layer's last ``check`` (the
    kernel's value, checked against the model's own); it is stated only when no pushed stanza has said its slot."""
    results = written.compiled.kernel or {}
    slot = answer_of(written.scheme, results) or answer_of(None, results) or generate.last_calc_ask(results)
    if slot is None or re.search(r"\{=" + re.escape(slot) + r"[}:]", written.script):
        return CLOSING, None
    fig, _, name = slot.partition(".")
    fact = results[fig].facts.get(name) if fig in results else None
    if fact is None:
        return CLOSING, None
    from boardscript.nodes import slot_form  # an angle in degrees, as a slot would say it

    form, _ = slot_form(fact, None)
    spoken = getattr(form, "spoken", None)
    return (CLOSING_ANSWER.format(answer=spoken), slot) if spoken else (CLOSING, None)


# ---------------------------------------------------------------- the whole writing


async def write_streamed(model: ModelPort, toolchain: Toolchain, bundle: MaterialBundle, problem: str, *,
                         examples_dir: Path, emit: Callable[..., None], on_unit: OnUnit,
                         reading: str | None = None, timeout_s: float | None = None,
                         run: Callable[..., "_Run"] | None = None, card: str | None = None,
                         card_figure: str | None = None, no_layer: NoLayer | None = None, exemplars: Any = None,
                         exemplar_fig: str = "", exemplar_outline: str = "") -> Outcome:
    """``generate.write_unknown`` with the script step streamed (see the module docstring). Raises what
    ``write_unknown`` raises (StepFailed, ModelNotConfigured, ProviderError, asyncio.TimeoutError); StepFailed with
    step "script" when not even the first streamed stanza passes. ``run``: what writes the stanzas once fig and scheme
    passed (default ``_Run``, the one streamed script request; the prep harness passes its per-stanza writer).
    ``card`` / ``card_figure``: the prep harness's ProblemCard (step A) as text and its figure kind, for fig@v4 and
    scheme@v6; None = today's requests. ``no_layer``: what writes the general tier without a model layer
    (``!unsupported``, a template that kept failing): default ``generate.write_general`` in one piece; the prep harness
    passes its own (``harness/general.py``: a general model layer and its second reading before any stanza).
    ``exemplars`` / ``exemplar_fig`` / ``exemplar_outline``: the prep harness's exemplar plan and the fig / outline blocks
    (docs/V12-ARCH.md §6.3), kept on the ``_Job``; the defaults leave every request as it was."""
    run_cls = run or _Run
    job = _Job(model, toolchain, bundle, problem, Path(examples_dir), emit,
               generate._problem_block(problem, bundle, reading), timeout_s or STEP_TIMEOUT_S,
               card=card, card_figure=card_figure, exemplar_fig=exemplar_fig, exemplar_outline=exemplar_outline,
               exemplars=exemplars)
    guess = job.guess()
    fig_req = job.fig_request()
    try:
        fig = await job.step("fig", FIG_PART, fig_req, generate.fig_part,
                             lambda src, strict: generate.check_figs(toolchain, src, bundle, problem, strict))
    except Unsupported as e:
        log.info("fig: the model says unsupported (%d characters) -> general tier, not streamed", len(e.reason))
        job.attempts["fig"] = job.repairs
        if no_layer is not None:
            return await no_layer(job, reason=e.reason, fallback_from="unsupported", run=run_cls, on_unit=on_unit)
        return Outcome(await generate.write_general(job, reason=e.reason, fallback_from="unsupported"), streamed=False)
    except StepFailed as e:
        log.info("fig: still failing after %d repairs (%d diagnostics) -> general tier, not streamed",
                 MAX_FIXES, len(e.diagnostics))
        job.attempts["fig"] = MAX_ATTEMPTS
        job.prompts["repair"] = prompt("repair").id
        job.warnings.append(f"fig_fallback: 模板图修复 {MAX_FIXES} 次仍未通过编译，改用通用讲法")
        if no_layer is not None:
            return await no_layer(job, reason=None, fallback_from="fig_failed", run=run_cls, on_unit=on_unit)
        return Outcome(await generate.write_general(job, fallback_from="fig_failed"), streamed=False)
    job.used("fig", fig)
    results: dict[str, KernelResult] = dict(fig.value)  # type: ignore[arg-type]

    if TEMPLATE_KINDS & set(fig_kinds(fig.src)):
        job.tier = "exact"
        scheme = await generate.write_scheme(job, fig.src, results, "exact")
        ex = example(job.examples_dir, fig_kind(fig.src) or guess)
        writer = run_cls(job, "exact", fig.src, results, scheme, ex, "", None, True, on_unit)
        return await writer.go()
    return await general_streamed(job, fig, run_cls, on_unit)


async def general_streamed(job: _Job, fig: generate.Step, run_cls: Callable[..., "_Run"], on_unit: OnUnit, *,
                           late: bool = False) -> Outcome:
    """The general tier with a checked model layer (``generate.write_general`` up to the script step): scheme, the
    second reading of the answer (before any stanza), then ``run_cls`` writes the stanzas; the script may not bring fig
    blocks of its own. ``late``: the model layer was written after a fallback (the prep harness's general model layer,
    ``harness/general.py``), so the answer read twice is picked as ``generate.late_reading`` picks it: the scheme's,
    else the last check's, else the last ask."""
    job.tier = "general"
    results: dict[str, KernelResult] = dict(fig.value)  # type: ignore[arg-type]
    fig_src = fig.src
    scheme = await generate.write_scheme(job, fig_src, results, "general")
    dual: str | None = None
    mark: DualMark | None = None
    extra = ""  # no hedging instruction when the second reading differed (see generate.write_general)

    def ex_of(src: str) -> str:
        return example(job.examples_dir, "line1d" if "line1d" in fig_kinds(src) else "calc")

    writer: _Run | None = None
    answer = answer_of(scheme, results) or (answer_of(None, results) if late else None) or generate.last_calc_ask(results)
    if answer is not None and generate._fact(results, answer) is not None:
        reading = generate.second_reading(job, fig, scheme, answer)
        if getattr(run_cls, "head_start", False):
            # the prep harness (docs/PREP-HARNESS.md §11 item 30): the first stanza's request needs the model layer,
            # the facts and the scheme, not the second reading (whose mark only its check uses), so it is sent now and
            # runs beside the second reading; a second reading that repaired the model layer drops it (asked again)
            writer = run_cls(job, "general", fig_src, results, scheme, ex_of(fig_src), extra, None, False, on_unit)
            writer.head_start()  # type: ignore[attr-defined]
            try:
                dual, read_src, results = await reading
            except BaseException:
                writer.drop_head_start()  # type: ignore[attr-defined]
                raise
            if read_src != fig_src:
                writer.drop_head_start()  # type: ignore[attr-defined]
                writer = None
            fig_src = read_src
        else:
            dual, fig_src, results = await reading
        name, fact = answer.split(".", 1)
        agreed = generate._fact(results, answer)
        mark = DualMark(name, fact, dual, agreed.exact if dual == "agree" and agreed is not None else None)  # type: ignore[arg-type]
    if writer is None:
        writer = run_cls(job, "general", fig_src, results, scheme, ex_of(fig_src), extra, mark, False, on_unit)
    else:
        writer.dual = mark  # before go(): every check of the head start's draft compiles with it
    outcome = await writer.go()
    outcome.written.dual = compiled_dual(outcome.written.compiled, mark) if mark is not None else None
    return outcome


async def _deltas(model: ModelPort, req: ModelRequest) -> AsyncIterator[str]:
    """The model's answer as it streams; a port without streaming answers in one piece."""
    stream = getattr(model, "stream", None)
    if not callable(stream):
        yield await model.complete(req)
        return
    try:
        agen = stream(req)
    except NotImplementedError:
        yield await model.complete(req)
        return
    async for delta in agen:
        yield delta


class _Run:
    """One streamed script step."""

    unit_fixes = UNIT_FIXES  # repair rounds of one unit (the prep harness gives a fresh draft none)

    def __init__(self, job: _Job, tier: str, fig_src: str, results: dict[str, KernelResult],
                 scheme: LessonScheme | None, ex: str, extra: str, dual: DualMark | None, keep_figs: bool,
                 on_unit: OnUnit) -> None:
        self.job, self.tier, self.fig_src, self.results = job, tier, fig_src, results
        self.scheme, self.ex, self.extra, self.dual, self.keep_figs = scheme, ex, extra, dual, keep_figs
        self.on_unit = on_unit
        self.split = Splitter()
        self.accepted: list[str] = []  # unit sources that passed, in order
        self.dropped: list[str] = []
        self.dropped_after: set[str] = set()  # stanzas whose polls were dropped
        self.repairs = 0
        self.req = self._request()
        self.check_step = "vet" if tier == "general" else "compile"

    # ------------------------------------------------------------ building

    def _request(self) -> ModelRequest:
        """The same script@v2 request as ``generate._write_script``."""
        job, results, scheme = self.job, self.results, self.scheme
        p = prompt("script")
        rules = writer_rules(RULES_GENERAL if self.tier == "general" else RULES, job.toolchain)  # FIX8 #6
        plan = (json.dumps(scheme.model_dump(mode="json"), ensure_ascii=False, indent=1) if scheme is not None
                else "（没有课纲：按 审题 → 思路 → 求解 → 小结 自己分段，有真正的检验时在小结前加一段检验，stanza id 依次是 b1、b2……）")
        req = job.request(p.id, p.render(mode=SCRIPT_MODE[self.tier], cheatsheet=cheatsheet("all"), rules=rules,
                                         example=self.ex), (
            f"{job.head}\n\n<model_layer>\n{finish(self.fig_src, self.tier, None).strip()}\n</model_layer>\n\n"
            f"<kernel_facts>\n{facts_table(results)}\n</kernel_facts>\n\n<entities>\n{entity_list(results)}\n</entities>\n\n"
            f"<scheme>\n{plan}\n</scheme>{self.extra}\n\n请按课纲写出这节课全部的 stanza 和 qa（含 qa _fallback 和 qa _filler）。"))
        job.used("script")
        return req

    def build(self, units: list[str], qa: str) -> str:
        """The script a check compiles: the model's preamble, the units, the qa part; then the checked model layer,
        the tier line and the scheme's aim, titles and briefs (``generate.finish``)."""
        body = "\n".join(self.split.pre).strip()
        text = "\n\n".join([body, *units, qa.strip()]).strip() + "\n"
        return finish(assemble(self.fig_src, text, self.keep_figs), self.tier, self.scheme)

    def _scheme(self) -> LessonScheme | None:
        return _scheme_without_polls(self.scheme, self.dropped_after) if self.scheme is not None else None

    def check(self, src: str, strict: bool, partial: bool = True) -> Compiled:
        """``generate.check_script`` for a streamed stanza: the stanza ids against the scheme (cut to the stanzas
        written so far), the compiler with ``partial``, rule-2 findings as errors, and in strict rounds the ``[讲法]``
        checks of the part being checked (``own_lines``)."""
        job = self.job
        scheme = self._scheme()
        if scheme is not None:
            ids = _STANZA_ID.findall(src)
            wrong = script_diagnostics(src, _scheme_prefix(scheme, ids) if partial else scheme)
            if wrong:
                raise ScriptError(wrong)
        compiled = compile_with(job.toolchain, src, job.bundle, job.problem, strict=strict, dual=self.dual,
                                scheme=scheme, partial=partial)
        wrong = generate.number_problems(compiled) + (own_lines(src, generate.teaching(src, compiled, scheme), partial)
                                                      if strict else [])
        if wrong:
            raise ScriptError(wrong)
        return compiled

    def _poll_ranges(self, src: str, sid: str) -> dict[str, range]:
        """1-based line ranges of the poll blocks of stanza ``sid`` in a built script."""
        lines = src.splitlines()
        at = next((i for i, ln in enumerate(lines) if _STANZA_ID.match(ln) and stanza_id(ln) == sid), None)
        if at is None:
            return {}
        end = next((i for i in range(at + 1, len(lines)) if re.match(r"^(stanza|qa)\s", lines[i])), len(lines))
        unit = "\n".join(lines[at:end])
        return {pid: range(at + a + 1, at + b + 1) for pid, a, b in polls_of(unit)}

    # ------------------------------------------------------------ the stream

    async def go(self) -> Outcome:
        job = self.job
        job.say("model", PrepProgress(step="script", attempt=1, max_attempts=1 + UNIT_FIXES))
        queue: asyncio.Queue = asyncio.Queue()

        async def produce() -> None:
            try:
                async with asyncio.timeout(self.req.timeout_s + 5):
                    async for delta in _deltas(job.model, self.req):
                        for unit in self.split.feed(delta):
                            queue.put_nowait(("unit", unit))
                for unit in self.split.end():
                    queue.put_nowait(("unit", unit))
                queue.put_nowait(("end", None))
            except asyncio.CancelledError:
                raise
            except BaseException as e:  # noqa: BLE001 - handed to the consumer, which raises it
                queue.put_nowait(("error", e))

        task = asyncio.create_task(produce())
        stopped: str | None = None
        last: list[str] = []
        try:
            while True:
                kind, item = await queue.get()
                if kind == "error":
                    raise item
                if kind == "end":
                    break
                ok, last = await self.unit(item)
                if not ok:
                    stopped = stanza_id(item)
                    break
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        job.attempts["script"] = 1 + self.repairs
        if self.repairs:
            job.prompts["repair"] = prompt("repair").id
        if not self.accepted:
            raise StepFailed("script", [d for d in last if not ("poll" in d or "[规则P" in d)] or
                             ["第1行 第一段讲稿修复后仍没有通过检查"], self.build([], TEMP_QAS))
        if stopped is not None:
            src = self.build(self.accepted, TEMP_QAS)
            try:  # the same script the last pushed stanza passed with, so it passes again
                compiled = await asyncio.to_thread(self.check, src, False)
            except ScriptError as e:
                raise StepFailed("script", [d for d in e.diagnostics if not ("poll" in d or "[规则P" in d)], src) from e
            prev = stanza_id(self.accepted[-1])
            job.warnings.append(f"prep_tail: 第 {stopped} 段修复 {UNIT_FIXES} 次仍没有通过检查，这节课讲到 {prev} 为止，"
                                f"补了收尾句「{CLOSING}」")
        else:
            src, compiled = await self.whole()
        units = [stanza_id(u) for u in self.accepted]
        written = Written(src, compiled, job.prompts, job.attempts, tier=self.tier, scheme=self.scheme,
                          warnings=job.warnings)
        return Outcome(written, True, units, stopped, self.dropped, self.repairs)

    async def unit(self, text: str) -> tuple[bool, list[str]]:
        """Check one unit (repair ≤ UNIT_FIXES, then drop its polls if only they fail) and hand it on. Returns
        (passed, the last diagnostics)."""
        job, sid = self.job, stanza_id(text)
        text = self._cap_polls(self._tidy(text))
        attempts = 1 + self.unit_fixes
        diags: list[str] = []
        compiled: Compiled | None = None
        for attempt in range(1, attempts + 1):
            src = self.build([*self.accepted, text], TEMP_QAS)
            job.say("script", PrepProgress(step=self.check_step, attempt=attempt, max_attempts=attempts))
            try:
                if attempt < attempts and (missing := self._missing_poll(src, sid, text)):
                    raise ScriptError(missing)
                compiled = await asyncio.to_thread(self.check, src, attempt < attempts)
                break
            except ScriptError as e:
                diags = e.diagnostics or ["第1行 编译失败（没有诊断）"]
                log.info("stanza %s rejected (attempt %d/%d): %d diagnostics", sid, attempt, attempts, len(diags))
            if attempt == attempts:
                compiled, text = await self._drop_polls(src, sid, text, diags)
                break
            job.say("model", PrepProgress(step="repair", attempt=attempt + 1, max_attempts=attempts,
                                          detail=public(diags[0], job.problem)))
            self.repairs += 1
            out = await generate._ask(job.model, self._repair(src, diags, f"stanza {sid}（连同紧跟在它后面的 poll 块；"
                                                                           "只输出这一段，不要输出别的段）"))
            text = self._cap_polls(self._tidy(unit_in(out, sid) or text))
        if compiled is None:
            return False, diags
        self.accepted.append(text)
        await self.on_unit(compiled.lesson, sid)
        return True, diags

    def _tidy(self, text: str) -> str:
        """A unit draft before it is checked; the prep harness fixes unambiguous slips here (``harness/normalize.py``)."""
        return text

    def _tidy_qa(self, qa: str | None) -> str | None:
        return qa

    def _missing_poll(self, src: str, sid: str, text: str) -> list[str]:
        """Revision 11: a stanza the scheme asks a poll after is not pushed without it while repairs are left (once
        pushed, its poll could never be asked). The last attempt lets it go without (``poll_dropped``)."""
        part = next((p for p in self.scheme.parts if p.id == sid), None) if self.scheme is not None else None
        if part is None or part.poll is None or sid in self.dropped_after or polls_of(text):
            return []
        line = next((no for no, ln in enumerate(src.splitlines(), 1) if _STANZA_ID.match(ln) and stanza_id(ln) == sid), 1)
        return [f"第{line}行 [规则P] 课纲要求 {sid} 段讲完后提问（{part.poll.kind}，期望 {part.poll.expect}）：在 stanza {sid} "
                f"的最后一句后面紧接着写 poll 块（边备边播时它和这一段一起推出，之后就不能再补）"]

    def _cap_polls(self, text: str) -> str:
        """At most POLL_MAX polls in the whole lesson: the ones beyond are dropped before checking."""
        have = sum(len(polls_of(u)) for u in self.accepted)
        extra = {pid for k, (pid, _, _) in enumerate(polls_of(text)) if have + k >= POLL_MAX}
        if not extra:
            return text
        self._dropped(stanza_id(text), sorted(extra), ["P"])
        return without_polls(text, extra)

    def _dropped(self, sid: str, ids: list[str], rules: list[str]) -> None:
        self.dropped += ids
        self.dropped_after.add(sid)
        why = "、".join(f"规则{r}" for r in rules) or "编译"
        self.job.warnings.append(f"poll_dropped: {' '.join(ids)}（{why}）没有通过检查，已去掉；{sid} 段照常讲")
        log.info("stanza %s: dropped %d poll(s)", sid, len(ids))

    async def _drop_polls(self, src: str, sid: str, text: str, diags: list[str]) -> tuple[Compiled | None, str]:
        """The unit failed its last attempt: when every error is inside its poll blocks, check it without them."""
        ranges = self._poll_ranges(src, sid)
        if not ranges:
            return None, text
        bad: set[str] = set()
        for d in diags:
            line = diag_line(d)
            hit = next((pid for pid, r in ranges.items() if line is not None and line in r), None)
            if hit is None:
                return None, text  # an error outside the polls: dropping them cannot help
            bad.add(hit)
        lean = without_polls(text, bad)
        try:
            compiled = await asyncio.to_thread(self.check, self.build([*self.accepted, lean], TEMP_QAS), False)
        except ScriptError:
            return None, text
        self._dropped(sid, sorted(bad), poll_rules(diags))
        return compiled, lean

    def _repair(self, src: str, diags: list[str], part: str) -> ModelRequest:
        """repair@v2 for one part, with the units before it as context (the assistant turn is the script so far)."""
        p = prompt("repair")
        first = self.req
        fix = p.render(part=part, numbered=numbered(src), diagnostics="\n".join(diags[:30]))
        return ModelRequest(role="repair", system=first.system, max_tokens=first.max_tokens, effort=first.effort,
                            timeout_s=first.timeout_s, prompt=f"{p.id}+{first.prompt}", causes=repair_causes(diags),
                            messages=[first.messages[0], Msg(role="assistant", content=src),
                                      Msg(role="user", content=fix)])

    # ------------------------------------------------------------ the whole lesson

    async def whole(self) -> tuple[str, Compiled]:
        """The whole-lesson compile (rule 6, qa structure, G5, the poll count and the scheme's polls), with the qa
        part repaired up to QA_FIXES times. When it does not pass, the lesson keeps what was pushed: the stanzas
        compiled with ``partial`` and the model's qa branches, else the temporary ones."""
        job = self.job
        missing = set()
        if self.scheme is not None:  # a scheme poll whose stanza went out without one cannot be asked any more
            have = {stanza_id(u) for u in self.accepted if polls_of(u)}
            missing = {p.id for p in self.scheme.parts if p.poll is not None and p.id not in have}
            missing -= self.dropped_after
            for pid in sorted(missing):
                job.warnings.append(f"poll_dropped: 课纲要求 {pid} 段讲完后提问，讲稿没有写，已略过")
            self.dropped_after |= missing
        qa = self._tidy_qa(self.split.qa_text) or None
        attempts = 1 + QA_FIXES
        diags: list[str] = []
        for attempt in range(1, attempts + 1):
            src = self.build(self.accepted, qa or TEMP_QAS)
            job.say("script", PrepProgress(step=self.check_step, attempt=attempt, max_attempts=attempts))
            try:
                return src, await asyncio.to_thread(self.check, src, attempt < attempts, False)
            except ScriptError as e:
                diags = e.diagnostics or []
            qa_start = next((i for i, ln in enumerate(src.splitlines(), 1) if re.match(r"^qa\s", ln)), None)
            in_qa = [d for d in diags if qa_start is not None and (diag_line(d) or 0) >= qa_start]
            if qa is None or attempt == attempts or len(in_qa) < len(diags):
                break
            job.say("model", PrepProgress(step="repair", attempt=attempt + 1, max_attempts=attempts,
                                          detail=public(diags[0], job.problem)))
            self.repairs += 1
            out = await generate._ask(job.model, self._repair(src, diags, "全部 qa 分支（问答分支，含 qa _fallback 和 "
                                                                           "qa _filler；只输出 qa 分支）"))
            qa = self._tidy_qa(qa_in(out) or qa)
        log.info("whole-lesson compile: %d diagnostics left, keeping the pushed stanzas", len(diags))
        for qa_try in ([qa] if qa else []) + [TEMP_QAS]:
            src = self.build(self.accepted, qa_try)
            try:
                compiled = await asyncio.to_thread(self.check, src, False)
            except ScriptError:
                continue
            job.warnings.append(f"整节课的完整编译没有通过（{len(diags)} 条诊断），已讲出的段不变"
                                + ("" if qa_try == qa else "，问答分支只保留兜底回答"))
            return src, compiled
        raise StepFailed("script", [d for d in diags if not ("poll" in d or "[规则P" in d)], src)
