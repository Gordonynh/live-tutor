"""The prep harness, phase 5 (docs/PREP-HARNESS.md §3, §9 row 5, §11 item 24): the general tier without a model layer
written stanza by stanza.

Before this, a lesson whose fig step answered ``!unsupported`` or whose template figure kept failing was written in one
piece (``generate.write_general``): its calc came with the script, and the second reading of the answer could only run
after the whole script was compiled, marking the answer open in stanzas that, streamed, would already have played. Here
the second reading is done after the scheme (C) and before the first stanza (D), so a pushed stanza never changes:

    fallback ─▶ L general model layer (one fig request, calc / line1d / diagram, 1 + 1) ─┬─ passed: scheme ─▶ dual ─▶ stanzas
                                                                                       │   (``stream.general_streamed``)
                                                                                       └─ none: scheme ─▶ stanzas, with no calc
                                                                                           (nothing to read twice; the
                                                                                           stanzas cannot bring fig blocks)

* **L** asks the fig prompt once more (same system prompt with the calc example, the user message's last line
  ``prompts.GENERAL_LAYER``): no template, a calc with an ask per quantity the board writes and the model's own answer
  as ``check``. It passes when the model layer compiles and solves (``generate.check_figs``, the 「题目有图」 rule too,
  a diagram satisfies it) without a template; one repair round. ``!unsupported`` again, or still failing: no layer.
* **With a layer** the lesson goes on exactly as the general tier with a checked model layer: scheme, second reading
  (which may repair the layer once more), stanzas; the answer read twice is picked as the late reading picks it.
* **Without a layer** the stanzas are written against an empty model layer (the script request's ``<why_general>``
  line in the shared prefix); ``keep_figs`` is off, so the stanzas cannot add a calc and no reading is left for after
  them. A dropped scheme leaves no plan to write by: that lesson is written in one piece as before
  (``generate.general_script``).
* **Fallback**: a crash (a bug, not a failed check, a provider error, a timeout or the budget) before any stanza was
  pushed writes the lesson in one piece as before (``generate.write_general``), like ``harness+fallback`` does for the
  whole prep.

``meta.json``'s ``harness.general`` records the path: ``{from, layer: calc | none, layer_attempts, why?, path: stanzas |
one_piece, one_piece_why?}`` (counts and codes only). Nothing here logs problem, script or answer text.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from typing import Any, Callable

from ...modelport import ModelNotConfigured, ModelRequest
from ...providers.base import ProviderError
from .. import generate, stream
from ..generate import FIG_PART, TEMPLATE_KINDS, StepFailed, Unsupported, ensure_head, fig_kinds
from ..prompts import GENERAL_LAYER, RULES, card_block, card_rules, cheatsheet, example, prompt
from ..toolchain import ScriptError
from .budget import BudgetSpent

log = logging.getLogger("tutor.prep")

LAYER_FIXES = 1  # repair rounds of step L (the fig step already had its own; a second failure means no layer)
NO_TEMPLATE = ("第1行 这一次不要写模板图（solid3d、plot2d、chem、pedigree、mol3d、plane2d）：只写一个 fig W calc 块"
               "（可以再加 line1d 数轴、diagram 示意图）；calc 也表达不了就只输出一行 !unsupported <原因>")
# not a bug: these end the prep (or the step) the same way with or without the harness
_EXPECTED = (StepFailed, ProviderError, ModelNotConfigured, BudgetSpent, asyncio.TimeoutError, TimeoutError)


def layer_request(job: generate._Job) -> ModelRequest:
    """Step L: the fig request with the calc example and ``GENERAL_LAYER`` as its last line (accounted as ``fig``,
    unit ``general``); the fig exemplar block (``LT_PREP_EXEMPLARS=all``) where the fig request has it."""
    p = prompt("fig")
    system = p.render(cheatsheet=cheatsheet("model"), rules=RULES,
                      example=example(job.examples_dir, "calc", figs_only=True), card_rules=card_rules("fig", job.card))
    req = job.request(p.id, system,
                      f"{job.head}{card_block(job.card)}{generate.exemplar_part(job.exemplar_fig)}\n\n{GENERAL_LAYER}")
    return req.model_copy(update={"step": "fig", "unit": "general"})


def check_layer(job: generate._Job, src: str, strict: bool) -> dict[str, Any]:
    """``generate.check_figs`` without templates (``Unsupported`` for an ``!unsupported`` line, as there)."""
    said_unsupported = generate._UNSUPPORTED.search(unicodedata.normalize("NFKC", src))
    if TEMPLATE_KINDS & set(fig_kinds(src)) and not said_unsupported:
        raise ScriptError([NO_TEMPLATE])
    return generate.check_figs(job.toolchain, src, job.bundle, job.problem, strict)


async def general_layer(job: generate._Job) -> tuple[generate.Step | None, dict[str, Any]]:
    """Step L: (the passed model layer as a fig ``Step``, or None; its summary for ``harness.general``)."""
    info: dict[str, Any] = {}
    job.repairs = 1  # the attempt number of L's last repair round (``_Job.say``); the fig step's was taken already
    try:
        step = await job.step("fig", FIG_PART, layer_request(job), generate.fig_part,
                              lambda src, strict: check_layer(job, src, strict), max_attempts=1 + LAYER_FIXES)
    except Unsupported:
        info.update(layer="none", layer_attempts=job.repairs, why="unsupported")
        log.info("general layer: unsupported again, writing the stanzas without a model layer")
        return None, info
    except StepFailed:
        info.update(layer="none", layer_attempts=1 + LAYER_FIXES, why="check")
        log.info("general layer: still failing after %d repair(s), writing the stanzas without a model layer", LAYER_FIXES)
        return None, info
    info.update(layer="calc", layer_attempts=step.attempts)
    return step, info


async def write_no_layer(job: generate._Job, *, reason: str | None, fallback_from: str,
                         run: Callable[..., stream._Run], on_unit: stream.OnUnit) -> stream.Outcome:
    """``stream.write_streamed``'s ``no_layer`` for the prep harness (see the module docstring)."""
    handed: list[str] = []

    async def pushed(lesson: Any, sid: str) -> None:
        handed.append(sid)
        await on_unit(lesson, sid)

    info: dict[str, Any] = {"from": fallback_from}
    try:
        outcome = await _write(job, reason, fallback_from, run, pushed, info)
    except _EXPECTED:
        raise
    except Exception:  # a bug in this path, before any stanza: the one-piece general tier, as before phase 5
        if handed:
            raise
        log.exception("general tier without a model layer: harness path crashed; writing it in one piece")
        info.update(path="one_piece", one_piece_why="crash")
        written = await generate.write_general(job, reason=reason, fallback_from=fallback_from)
        return stream.Outcome(written, streamed=False, harness={"one_piece": True, "general": info})
    outcome.written.fallback_from = fallback_from
    if outcome.harness is None:
        outcome.harness = {"one_piece": True}
    outcome.harness["general"] = info
    return outcome


async def _write(job: generate._Job, reason: str | None, fallback_from: str, run: Callable[..., stream._Run],
                 on_unit: stream.OnUnit, info: dict[str, Any]) -> stream.Outcome:
    job.tier = "general"
    layer, found = await general_layer(job)
    info.update(found)
    if layer is not None:
        info["path"] = "stanzas"
        return await stream.general_streamed(job, layer, run, on_unit, late=True)
    head = ensure_head("")
    scheme = await generate.write_scheme(job, head, {}, "general")
    if scheme is None:  # no plan to write stanza by stanza: the one-piece general tier (its calc comes with the script)
        info.update(path="one_piece", one_piece_why="scheme_dropped")
        written = await generate.general_script(job, None, reason=reason, fallback_from=fallback_from)
        return stream.Outcome(written, streamed=False)
    info["path"] = "stanzas"
    ex = example(job.examples_dir, "calc")
    writer = run(job, "general", head, {}, scheme, ex, generate.why_general(reason, fallback_from), None, False, on_unit)
    return await writer.go()


__all__ = ["GENERAL_LAYER", "LAYER_FIXES", "check_layer", "general_layer", "layer_request", "write_no_layer"]
