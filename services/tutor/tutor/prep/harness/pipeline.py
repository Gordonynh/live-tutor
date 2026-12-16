# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/agents/math_animator/pipeline.py (MathAnimatorPipeline: fixed stages in code, one prompt per stage,
# a trace callback; _record_only_review) and agents/math_animator/retry_manager.py (repair_agent falls back to the main
# model), structure only. Stages here: [analyze] → fig → scheme → stanza × N (+ poll) ∥ qa → whole-lesson compile.
"""The prep harness, phases 1–5 (docs/PREP-HARNESS.md §3, §7, §9): a lesson written stanza by stanza.

    [analyze (task model) ─▶ ProblemCard] ─▶ fig ─▶ scheme ─▶ [dual] ─┬─ stanza b1 ─▶ check ─▶ repair ≤ 2 ─▶ on_unit
                                                                    ├─ stanza b2 ─▶ …   (one call per stanza, in order)
                                                                    └─ qa (one call, once b1's request is back) ─▶ whole-lesson compile

The general tier's second reading (dual) runs beside the first stanza's request, not before it (§11 item 30,
``HarnessRun.head_start``; ``LT_PREP_EARLY_STANZA=off`` restores the order): b1's request needs the model layer, the facts
and the scheme, the dual mark only b1's check, which waits for it. A second reading that repaired the model layer drops
that draft and b1 is asked again. The path to the first push is analyze → fig → scheme → b1.

The qa request (§11 item 32, ``qa.py``; ``LT_PREP_QA_SHARED=off`` restores qa@v5) sends the stanza system prompt and the
shared prefix byte for byte, its own instructions after them, and goes out when the lesson's first stanza request is back
(answered or failed), so it reads the provider cache entry that request wrote instead of writing its own. It is off the
path to the first push and, with six stanzas after it, off the path to the whole-lesson compile too.

Step A (``analyze.py``, phase 2) runs only with a task model of its own (``LT_PREP_ANALYZE``); its card is a reading
aid for fig@v4 and scheme@v6. Without a card (no task model, or A failed) everything below is phase 1 unchanged.

``write_harnessed`` returns the same ``stream.Outcome`` as ``stream.write_streamed``, so the pipeline, the player and
the pushes (``on_unit`` → ``_Publisher.unit`` → ``stanza.ready``) do not change. Reused unchanged: the fig, scheme and
dual steps (``stream.write_streamed``), the per-unit check, repair, poll cap
and poll drop (``stream._Run.unit``), the whole-lesson compile (``stream._Run.whole``). New: each stanza is its own
request (``stanza@v2``) with the lesson's shared prefix first, a repair sends only that stanza and its diagnostics, the
qa branches are one request (``qa@v2``), every call goes through the prep's budget, and no step is ever retried as a
whole lesson. A stanza still failing after its repairs gets one fresh draft (the budget permitting), then the lesson
stops before it (``prep_tail``). A lesson whose scheme was dropped has no plan to write by: it is written by the
legacy streamed request (deviation from §3, see the doc).

Phase 4 (``review.py``, step F): with a task model of its own (``LT_PREP_REVIEW``), each pushed stanza is reviewed against
its scheme part and the stanza before it while the next one is written; the remarks are recorded (``Outcome.review``,
collected by the pipeline before meta.json), never acted on.

Phase 3 (``cache.py``, ``PrepDeps.step_cache``): a stanza or qa part that passed in an earlier prep with the same inputs is
reused (checked again, strictly, before it is pushed) instead of asked; a changed scheme part re-asks that stanza and the
ones after it.

Phase 5 (``general.py``): the general tier without a model layer (``!unsupported``, a template that kept failing) is
written stanza by stanza too: one more fig request for a general model layer (calc), so its second reading is done after
the scheme and before the first stanza; without one the stanzas are written against an empty model layer. A dropped
scheme, or a crash before the first stanza, writes that lesson in one piece as before.

v1.2 (docs/V12-ARCH.md §3.4, §6.3, §7.4; ``LT_PREP_EXEMPLARS``, default off): with an ``ExemplarSource`` and the
switch on, the first retrieval stage runs after step A (``ExemplarUse.start``; ``all`` also cuts the fig and outline
blocks for fig and scheme), the second once the tier and the model layer are known (``HarnessRun`` builds the stanza /
qa block before its first request: the same string goes to ``_request`` and ``_unit_key``). ``Outcome.exemplars`` is the
meta.json record. Switch off or no source: nothing is retrieved and every request is as before. A retrieval error never
fails the prep: that lesson has no exemplar (record state ``error``).

Nothing here logs problem, script or answer text.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from contracts import KernelResult, LessonScheme, PrepProgress, SchemePart

from ...modelport import ModelPort, ModelRequest
from ...providers.base import ProviderError
from .. import generate, stream
from ..generate import StepFailed, Written
from ..materials import MaterialBundle
from ..pictures import writer_rules
from ..prompts import RULES, RULES_GENERAL, SCRIPT_MODE, cheatsheet, prompt
from ..reading import TEMP_QAS
from ..toolchain import DualMark, ScriptError, Toolchain
from . import analyze as an
from . import general
from . import normalize
from . import qa as qa_mod
from . import review as rv
from . import stanza as st
from .budget import BudgetedModel, BudgetSpent, Meter, PrepBudget
from .cache import StepCache
from .review import Reviewer
from .retry import UnitFailed, UnitRetryManager
from .session import PrepSession

log = logging.getLogger("tutor.prep")

ENGINE = "harness"


def early_stanza(env: Mapping[str, str] | None = None) -> bool:
    """``LT_PREP_EARLY_STANZA`` (default on; ``off`` / ``0`` turns it off): the first stanza's request is sent as soon
    as the scheme passed, beside the second reading (§11 item 30), instead of after it."""
    v = (os.environ if env is None else env).get("LT_PREP_EARLY_STANZA", "on").strip().lower()
    return v not in ("0", "off", "no", "false")


@dataclass
class ExemplarUse:
    """One lesson's exemplars (docs/V12-ARCH.md §3.4, §6.3, §7.4): the source, the switch (``stanza`` / ``all``), the
    first-stage plan and the picks of each step. Ids and numbers only are logged or recorded."""

    source: Any
    mode: str
    exclude: str | None = None  # the id of the lesson being prepared (``force`` re-prep: it is the closest)
    plan: Any = None  # retrieve.ExemplarPlan, None until ``start`` (or when retrieval failed)
    fig: Any = None  # retrieve.ExemplarPick of the fig block (``all``)
    outline: list[Any] = field(default_factory=list)  # picks of the outline block (``all``)
    stanza: Any = None  # the pick of the stanza / qa block (the last ``HarnessRun`` built)
    failed: str | None = None  # the exception type name when retrieval failed

    def start(self, problem: str, card: Any) -> None:
        """§3.4 first stage (after step A, before fig); ``all``: the fig and outline picks too. Never raises."""
        from ..exemplars import retrieve as rt
        from ..exemplars.features import query_features

        try:
            self.plan = rt.first_stage(self.source, query_features(problem, card), exclude=self.exclude)
            if self.mode == "all":
                self.fig = rt.fig_pick(self.source, self.plan)
                self.outline = rt.outline_picks(self.source, self.plan)
        except Exception as e:  # noqa: BLE001 - an index problem never fails the prep: no exemplar this time
            self._fail(e)

    def _fail(self, e: BaseException) -> None:
        log.warning("exemplars: retrieval failed (%s), none used", type(e).__name__)
        self.failed = type(e).__name__
        self.plan, self.fig, self.outline, self.stanza = None, None, [], None

    def block(self, step: str) -> str:
        """The rendered block of ``fig`` / ``outline`` ("" for none)."""
        from ..exemplars import retrieve as rt

        picks = [self.fig] if step == "fig" and self.fig is not None else (self.outline if step == "outline" else [])
        return rt.block(picks) if picks else ""

    def stanza_block(self, tier: str, fig_src: str | None) -> str:
        """§3.4 second stage for the writer about to be built (its tier and model layer; ``fig_src`` None: no scheme,
        the legacy request, no block). The pick replaces an earlier writer's. Never raises."""
        from ..exemplars import retrieve as rt

        self.stanza = None
        if self.plan is None or fig_src is None:
            return ""
        try:
            self.stanza = rt.stanza_pick(self.source, self.plan, tier=tier, fig_src=fig_src)
        except Exception as e:  # noqa: BLE001
            self._fail(e)
            return ""
        return rt.block([self.stanza]) if self.stanza is not None else ""

    def picks(self) -> list[Any]:
        return [p for p in (self.fig, *self.outline, self.stanza) if p is not None]

    def record(self) -> dict[str, Any]:
        """meta.json ``exemplars`` (§7.4)."""
        from ..exemplars import retrieve as rt

        out = rt.record(self.plan, self.picks(), mode=self.mode)
        if self.failed is not None:
            out.update(state="error", error=self.failed)
        log.info("exemplars: %s, %d candidates, picks %s", out["state"], out["candidates"],
                 " ".join(f"{p.step}:{p.lesson_id}:{p.score}:{p.chars}" for p in self.picks()) or "none")
        return out


def _safe(diags: list[str]) -> list[str]:
    return [d for d in diags if not ("poll" in d or "[规则P" in d)]


class HarnessRun(stream._Run):
    """The stanza writing of one harness prep (``stream.write_streamed`` builds it once fig and scheme passed)."""

    def __init__(self, job: generate._Job, tier: str, fig_src: str, results: dict[str, KernelResult],
                 scheme: LessonScheme | None, ex: str, extra: str, dual: DualMark | None, keep_figs: bool,
                 on_unit: stream.OnUnit, *, meter: Meter, budget: PrepBudget, cache: StepCache | None = None,
                 review: Reviewer | None = None) -> None:
        self.meter, self.budget, self.cache, self.review = meter, budget, cache, review
        self.cached: dict[str, Counter[str]] = {"stanza": Counter(), "qa": Counter()}  # hit / miss / stale (phase 3)
        self._qa_key: str | None = None
        self._qa_cached = False  # the qa branches came from the step cache
        self._last_qa: str | None = None  # the qa branches the whole-lesson compile checked last
        self.session = PrepSession.plan(scheme) if scheme is not None else PrepSession()
        self.retry = UnitRetryManager(meter)
        self._cur: str | None = None  # the stanza being checked / repaired
        self._early: tuple[str, asyncio.Task[str]] | None = None  # the first stanza's draft, sent early (head_start)
        self._reqs: dict[str, ModelRequest] = {}  # the last draft request of each stanza (repairs extend it)
        self._qa_req: ModelRequest | None = None
        self.qa_shared = qa_mod.shared()  # §11 item 32: qa reads the stanzas' cached prefix (LT_PREP_QA_SHARED)
        self._prefix_back = asyncio.Event()  # the lesson's first stanza request is back: its prefix is in the cache
        self.asks: list[str] = []  # the model layer's asks rule 6 needs a slot for (stanza@v2 lists the ones left)
        self.calls = {"stanza": 0, "qa": 0}
        self.normalized: Counter[str] = Counter()  # deterministic fixes made before checks (normalize.py)
        # docs/V12-ARCH.md §3.4 second stage, §6.3: the stanza / qa exemplar block ("" = none), before the first request
        use: ExemplarUse | None = getattr(job, "exemplars", None)
        self.exemplars = use.stanza_block(tier, fig_src if scheme is not None else None) if use is not None else ""
        super().__init__(job, tier, fig_src, results, scheme, ex, extra, dual, keep_figs, on_unit)
        self._pushed: Any = None  # the compiled lesson the last stanza was pushed with (step F reads it)
        inner = self.on_unit

        async def pushed(lesson: Any, sid: str) -> None:
            self._pushed = lesson
            await inner(lesson, sid)

        self.on_unit = pushed

    # ------------------------------------------------------------ requests

    def _request(self) -> ModelRequest:
        if self.scheme is None:  # no plan: the legacy streamed script request (see the module docstring)
            return super()._request()
        job = self.job
        rules = writer_rules(RULES_GENERAL if self.tier == "general" else RULES, job.toolchain)  # FIX8 #6
        values = dict(mode=SCRIPT_MODE[self.tier], cheatsheet=cheatsheet("all"), rules=rules, example=self.ex)
        sp, qp = prompt("stanza"), qa_mod.qa_prompt(self.qa_shared)
        self.stanza_system = sp.render(**values)
        # qa@v6: the stanza system prompt, byte for byte (its own instructions go after the shared prefix)
        self.qa_system = self.stanza_system if self.qa_shared else qp.render(**values)
        self.prefix = st.shared_prefix(job.head, self.fig_src, self.tier, self.results, self.scheme, self.extra,
                                       self.exemplars)
        self.asks = st.asks_of(self.fig_src)
        job.prompts["stanza"], job.prompts["qa"] = sp.id, qp.id
        self._qa_req = qa_mod.qa_request(self.qa_system, self.prefix, timeout_s=self.budget.timeout("qa"),
                                         on=self.qa_shared)
        if self.cache is not None:
            self._qa_key = self.cache.key("qa", qp.id, self._label(), f"{st.EFFORT}/{qa_mod.QA_MAX_TOKENS}",
                                          self.qa_system, self.prefix, qa_mod.qa_task(self.qa_shared))
        return self._qa_req

    # ------------------------------------------------------------ step cache (phase 3, cache.py)

    def _label(self) -> str:
        label = getattr(self.job.model, "label", None)
        got = label("script") if callable(label) else None
        return got or str(getattr(self.job.model, "name", "?"))

    def _unit_key(self, part: SchemePart) -> str | None:
        """What stanza ``part`` can depend on (cache.py): the shared prefix with the scheme cut after this part, and
        the stanza's own task as its first draft would get it."""
        if self.cache is None or self.scheme is None:
            return None
        parts = self.scheme.parts
        at = next((i for i, p in enumerate(parts) if p.id == part.id), len(parts))
        cut = self.scheme.model_copy(update={"parts": parts[:at + 1]})
        prefix = st.shared_prefix(self.job.head, self.fig_src, self.tier, self.results, cut, self.extra,
                                  self.exemplars)
        prev = self.accepted[-1] if self.accepted else None
        task = st.stanza_task(part, prev, self.accepted, scheme=self.scheme, results=self.results, asks=self.asks)
        return self.cache.key("stanza", prompt("stanza").id, self._label(), f"{st.EFFORT}/{st.STANZA_MAX_TOKENS}",
                              self.stanza_system, prefix, task)

    async def _reuse(self, part: SchemePart, key: str | None) -> bool:
        """Push the cached stanza for ``key`` when it passes the strict check a first draft gets (no repair); False
        when there is none or it no longer passes (the stanza is then written as without a cache)."""
        if key is None or self.cache is None:
            return False
        text = self.cache.get("stanza", key)
        if text is None:
            self.cached["stanza"]["miss"] += 1
            return False
        text = self._cap_polls(text)
        src = self.build([*self.accepted, text], TEMP_QAS)
        try:
            if missing := self._missing_poll(src, part.id, text):
                raise ScriptError(missing)
            compiled = await asyncio.to_thread(self.check, src, True)
        except ScriptError:
            self.cached["stanza"]["stale"] += 1
            log.info("stanza %s: the cached stanza no longer passes, writing it again", part.id)
            return False
        self.cached["stanza"]["hit"] += 1
        self.accepted.append(text)
        self.session.unit(part.id).cached = True
        await self.on_unit(compiled.lesson, part.id)
        return True

    def _repair(self, src: str, diags: list[str], part: str) -> ModelRequest:
        """repair@v2 for the stanza being checked, or for the qa part (``whole``): only that part, numbered as in the
        whole script, after its own request (never the lesson so far)."""
        if self.scheme is None:
            return super()._repair(src, diags, part)
        lines = src.splitlines()
        if part.startswith("全部 qa") or self._cur is None:
            base, span = self._qa_req, qa_mod.qa_range(src)
            self.calls["qa"] += 1
        else:
            base, span = self._reqs[self._cur], st.unit_range(src, self._cur)
            self.calls["stanza"] += 1
            self.session.asked(self._cur, repair=True)
        first, end = span or (1, len(lines) + 1)
        draft = "\n".join(lines[first - 1:end - 1])
        assert base is not None
        return st.repair_request(base, draft, st.excerpt(src, first, end), diags, part)

    async def _draft(self, part: SchemePart, fresh: bool) -> str:
        job = self.job
        prev = self.accepted[-1] if self.accepted else None
        req = st.stanza_request(self.stanza_system, self.prefix, part, prev, self.accepted,
                                timeout_s=self.budget.timeout("stanza"), fresh=fresh, scheme=self.scheme,
                                results=self.results, asks=self.asks)
        self._reqs[part.id] = req
        self.calls["stanza"] += 1
        self.session.asked(part.id, fresh=fresh)
        job.say("model", PrepProgress(step="script", attempt=1, max_attempts=1 + self.unit_fixes))
        try:
            return await generate._ask(job.model, req)
        finally:  # answered, failed or cancelled: whatever the provider cached of the prefix is there now
            self._prefix_back.set()

    def head_start(self) -> None:
        """Send the first stanza's first draft now (§11 item 30): ``stream.general_streamed`` calls this before the
        second reading is back. The request is the one ``go`` would send (it needs the model layer, the facts and the
        scheme; the second reading's mark only changes the check, set before ``go``); ``go`` takes its answer instead of
        asking again. Nothing is sent without a scheme (the legacy request) or when the step cache has the stanza."""
        if self.scheme is None or not self.scheme.parts or self._early is not None:
            return
        part = self.scheme.parts[0]
        key = self._unit_key(part)
        if key is not None and self.cache is not None and self.cache.get("stanza", key) is not None:
            return
        self._early = (part.id, asyncio.create_task(self._draft(part, False)))

    def drop_head_start(self) -> None:
        """The early draft is not wanted (the second reading repaired the model layer, or failed): cancel it."""
        if self._early is not None:
            task = self._early[1]
            self._early = None
            task.cancel()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())  # never "exception was never retrieved"

    async def _first_draft(self, part: SchemePart, fresh: bool) -> str:
        """``_draft``, or the head start's answer for its stanza's first draft."""
        early = self._early
        if early is not None and early[0] == part.id and not fresh:
            self._early = None
            return await early[1]
        return await self._draft(part, fresh)

    def _review(self, part: SchemePart, left: int) -> None:
        """Step F for the stanza just pushed: as the student meets it (the compiled sentences and board writing), next
        to the stanza before it; the script text when the compiled lesson does not have it."""
        assert self.review is not None
        lesson = self._pushed
        prev_id = stream.stanza_id(self.accepted[-2]) if len(self.accepted) > 1 else None
        unit = rv.spoken(lesson, part.id) or self.accepted[-1]
        prev = (rv.spoken(lesson, prev_id) or self.accepted[-2]) if prev_id is not None else None
        self.review.submit(part, prev, unit, left)

    # ------------------------------------------------------------ units

    def _tidy(self, text: str) -> str:
        if self.scheme is None:  # the legacy streamed request: unchanged
            return text
        out, n = normalize.unit(text, self.accepted, normalize.figs_of(self.results))
        self.normalized.update(n)
        return out

    def _tidy_qa(self, qa: str | None) -> str | None:
        if self.scheme is None or not qa:
            return qa
        out, n = normalize.qa(qa, self.accepted, normalize.figs_of(self.results))
        self.normalized.update(n)
        self._last_qa = out
        return out

    async def unit(self, text: str) -> tuple[bool, list[str]]:
        self._cur = stream.stanza_id(text)
        try:
            return await super().unit(text)
        finally:
            self._cur = None

    async def _check(self, sid: str, text: str, fixes: int) -> tuple[bool, list[str]]:
        """``stream._Run.unit`` for a stanza draft: the id must be the one asked for (an answer without it fails the
        check), ``fixes`` repair rounds (-1: the default)."""
        unit = stream.unit_in(text, sid)
        if unit is None:  # another id (the scheme check reports it) or no stanza line at all (the scheme gives the title)
            sp = stream.Splitter()
            units = sp.feed(generate.strip_fences(text) + "\n") + sp.end()
            unit = units[0] if units else f"stanza {sid}\n{generate.strip_fences(text).strip()}"
        old = self.unit_fixes
        if fixes >= 0:
            self.unit_fixes = fixes
        try:
            return await self.unit(unit)
        finally:
            self.unit_fixes = old

    async def _write_qa(self) -> str | None:
        """Step E: the qa branches, or None (failed, timed out, out of budget: the whole-lesson compile uses the
        temporary branches)."""
        assert self._qa_req is not None
        if self.cache is not None and self._qa_key is not None:
            kept = self.cache.get("qa", self._qa_key)
            if kept is not None:  # checked by the whole-lesson compile like a model's answer (repaired there if need be)
                self.cached["qa"]["hit"] += 1
                self._qa_cached = True
                return kept
            self.cached["qa"]["miss"] += 1
        if self.qa_shared:  # read the prefix the first stanza request wrote, never race it (§11 item 32)
            await self._prefix_back.wait()
        self.calls["qa"] += 1
        try:
            out = await generate._ask(self.job.model, self._qa_req)
        except (ProviderError, asyncio.TimeoutError, TimeoutError, BudgetSpent) as e:
            log.info("qa: no answer (%s), keeping the temporary branches", type(e).__name__)
            self.job.warnings.append("qa_temp: 问答分支没有写成，只保留兜底回答")
            return None
        return stream.qa_in(out)

    # ------------------------------------------------------------ the whole writing

    async def go(self) -> stream.Outcome:
        if self.scheme is None:
            outcome = await super().go()
            outcome.harness = self.summary(legacy_script=True)
            return outcome
        job = self.job
        qa_task = asyncio.create_task(self._write_qa())
        stopped: str | None = None
        last: list[str] = []
        try:
            for k, part in enumerate(self.scheme.parts):
                key = self._unit_key(part)
                if await self._reuse(part, key):
                    self.session.done(part.id)
                    if self.review is not None:
                        self.review.cached += 1
                    continue
                try:
                    await self.retry.run(part.id, lambda fresh, p=part: self._first_draft(p, fresh),
                                         lambda text, fixes, sid=part.id: self._check(sid, text, fixes))
                    self.session.done(part.id)
                    if key is not None and self.cache is not None:
                        self.cache.put("stanza", key, self.accepted[-1])
                    if self.review is not None:  # step F: beside the next stanza, never in front of a push
                        self._review(part, len(self.scheme.parts) - k - 1)
                except UnitFailed as e:
                    last = e.diagnostics
                    self.session.failed(part.id, e.why)
                    stopped = part.id
                    log.info("stanza %s: stopping the lesson (%s)", part.id, e.why)
                    break
                except ProviderError as e:  # not retried (§6); the step fails
                    self.session.failed(part.id, f"provider:{e.code}")
                    if not self.accepted:
                        raise
                    stopped = part.id
                    break
        except BaseException:
            self.drop_head_start()
            qa_task.cancel()
            await asyncio.gather(qa_task, return_exceptions=True)
            raise
        self.drop_head_start()  # not taken (the first stanza came from the step cache): nothing waits for it
        self._prefix_back.set()  # every stanza came from the step cache: no request to wait for
        if stopped is not None:
            qa_task.cancel()
            await asyncio.gather(qa_task, return_exceptions=True)
        job.attempts.update({k: v for k, v in self.calls.items() if v})
        if self.repairs:
            job.prompts["repair"] = prompt("repair").id
        if not self.accepted:
            why = self.session.unit(stopped or "b1").stop or "check"
            raise StepFailed("script", _safe(last) or [f"第1行 第一段讲稿没有通过检查（{why}）"], self.build([], TEMP_QAS))
        if stopped is not None:
            src = self.build(self.accepted, TEMP_QAS)
            try:  # the same script the last pushed stanza passed with, so it passes again
                compiled = await asyncio.to_thread(self.check, src, False)
            except ScriptError as e:
                raise StepFailed("script", _safe(e.diagnostics), src) from e
            prev = stream.stanza_id(self.accepted[-1])
            state = self.session.unit(stopped)
            why = state.stop or "check"
            if why == "check":
                reason = f"修复 {stream.UNIT_FIXES} 次{'、重写一次' if state.fresh else ''}仍没有通过检查"
            else:
                reason = "备课预算用完" if why.startswith("budget") else "模型没有写出这一段"
            job.warnings.append(f"prep_tail: 第 {stopped} 段{reason}，这节课讲到 {prev} 为止，补了收尾句「{stream.CLOSING}」")
        else:
            qa = await qa_task
            self.split.qa = qa.splitlines() if qa else []
            src, compiled = await self.whole()
        units = [stream.stanza_id(u) for u in self.accepted]
        written = Written(src, compiled, job.prompts, job.attempts, tier=self.tier, scheme=self.scheme,
                          warnings=job.warnings)
        return stream.Outcome(written, True, units, stopped, self.dropped, self.repairs, harness=self.summary())

    async def whole(self) -> tuple[str, Any]:
        """``stream._Run.whole``; a qa repair the budget or the provider cannot give keeps the temporary branches. qa
        branches that passed (strict or on the last round, not the fallbacks) go into the step cache."""
        try:
            warned = len(self.job.warnings)
            src, compiled = await super().whole()
            qa = self._last_qa
            if self.cache is not None and self._qa_key is not None and qa and len(self.job.warnings) == warned \
                    and qa.strip() in src:
                self.cache.put("qa", self._qa_key, qa)
            return src, compiled
        except (BudgetSpent, ProviderError, asyncio.TimeoutError, TimeoutError) as e:
            log.info("whole-lesson compile: qa repair not possible (%s), keeping the temporary branches", type(e).__name__)
            src = self.build(self.accepted, TEMP_QAS)
            compiled = await asyncio.to_thread(self.check, src, False)
            self.job.warnings.append("qa_temp: 问答分支没有修好，只保留兜底回答")
            return src, compiled

    def summary(self, legacy_script: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {"units": self.session.summary(), "calls": dict(self.calls), "budget": self.meter.summary()}
        normalized = Counter(self.job.normalized) + self.normalized  # the scheme's (tidy_scheme) and the stanzas'
        if normalized:
            out["normalized"] = dict(normalized)
        if legacy_script:
            out["legacy_script"] = True  # no scheme: written by the legacy streamed request
        if self.cache is not None:
            out["cache"] = {k: dict(v) for k, v in self.cached.items() if v}
        return out


async def write_harnessed(model: ModelPort, toolchain: Toolchain, bundle: MaterialBundle, problem: str, *,
                          examples_dir: Path, emit: Callable[..., None], on_unit: stream.OnUnit,
                          reading: str | None = None, budget: PrepBudget | None = None,
                          step_cache: StepCache | None = None, exemplars: Any = None, exemplar_mode: str = "off",
                          lesson_id: str | None = None) -> stream.Outcome:
    """Same arguments, result and exceptions as ``stream.write_streamed``; the prep's budget (``LT_PREP_BUDGET``) applies
    to every model call. Running out before any stanza passed is a ``StepFailed`` (script_error). Step A (``analyze``)
    runs first when ``analyze.enabled``: its card goes to fig and scheme, its summary to ``harness.card`` and the card
    itself to ``Outcome.card`` (the lesson folder's ``card.json``); without a card the prep is phase 1's. ``step_cache``
    (phase 3, ``cache.py``): stanzas and qa branches that passed in an earlier prep are reused instead of asked.
    ``exemplars`` (an ``ExemplarSource``) with ``exemplar_mode`` ``stanza`` / ``all`` (docs/V12-ARCH.md): exemplar
    lessons retrieved after step A (``lesson_id`` is never its own exemplar), the record in ``Outcome.exemplars``."""
    budget = budget or PrepBudget.from_env()
    meter = Meter(budget)
    bm = BudgetedModel(model, meter)
    runs: list[HarnessRun] = []
    found: an.Analysis | None = None
    if an.enabled(model):  # step A (phase 2): a card for fig and scheme, or None and today's requests
        found = await an.analyze(bm, generate._problem_block(problem, bundle, reading), problem, bundle, emit=emit,
                                 timeout_s=budget.timeout("analyze"))
    card = found.card if found is not None else None
    use: ExemplarUse | None = None
    if exemplars is not None and exemplar_mode in ("stanza", "all"):
        use = ExemplarUse(exemplars, exemplar_mode, exclude=lesson_id)
        await asyncio.to_thread(use.start, problem, card)  # the index may read packages and recompile (first use)
    # step F (phase 4): remarks on each pushed stanza, record-only, beside the writing
    review = Reviewer(bm, meter, timeout_s=budget.timeout("review")) if rv.enabled(model) else None

    def run(*args: Any) -> HarnessRun:
        r = HarnessRun(*args, meter=meter, budget=budget, cache=step_cache, review=review)
        runs.append(r)
        return r

    run.head_start = early_stanza()  # type: ignore[attr-defined]  # stream.general_streamed reads it

    try:
        outcome = await stream.write_streamed(bm, toolchain, bundle, problem, examples_dir=examples_dir, emit=emit,
                                              on_unit=on_unit, reading=reading, timeout_s=budget.timeout("fig"), run=run,
                                              card=an.card_text(card) if card is not None else None,
                                              card_figure=card.figure if card is not None else None,
                                              no_layer=general.write_no_layer, exemplars=use,
                                              exemplar_fig=use.block("fig") if use is not None else "",
                                              exemplar_outline=use.block("outline") if use is not None else "")
    except BudgetSpent as e:
        if review is not None:
            review.cancel()
        raise StepFailed("script", [f"第1行 备课预算用完（{e.what}），没有写出能讲的段"]) from e
    except BaseException:
        if review is not None:
            review.cancel()
        raise
    if review is not None:
        outcome.review = review
    if outcome.harness is None:  # written in one piece (the general tier without a model layer and without a scheme)
        outcome.harness = {"one_piece": True}
    outcome.harness.setdefault("budget", meter.summary())
    if use is not None:
        outcome.exemplars = use.record()
    if found is not None:
        outcome.harness["card"] = found.summary(_fig_src(outcome.written.script))
        outcome.card = card
        outcome.written.prompts["analyze"] = prompt("analyze").id
    return outcome


def _fig_src(script: str) -> str:
    """The model layer of a whole script (its fig blocks), for counting the card's quantities that got an ask."""
    return generate.fig_part(script) if script else ""


__all__ = ["ENGINE", "ExemplarUse", "HarnessRun", "write_harnessed"]
