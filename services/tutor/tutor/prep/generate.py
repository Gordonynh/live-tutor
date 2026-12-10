"""Writing the lesson of an unknown problem with a model (v0.4, docs/V04-ARCH.md §4.3).

    ocr ─▶ [vision] ─▶ fig (fig@v1) ─▶ compile the model layer, kernel ─┐ errors: repair@v1, ≤ 3 rounds
                                                                       ▼
          script (script@v1, with the kernel facts and the entities) ─▶ compile the whole script ─┐ ≤ 3 rounds
                                                                                                 ▼
                                                                                       (pipeline: tts, bake)

Two steps because the model layer is where a model goes wrong most, and the second step needs
what the kernel made of it: the facts it may cite as slots, the entities it may point at. Each
step gets at most ``MAX_FIXES`` repair rounds with the compiler's line-numbered diagnostics; the
last attempt is lenient about ``check`` mismatches (the kernel value wins, rule 6), exactly like
v0.3. The model's text is untrusted: everything it writes goes through the compiler with every
rule on, so a lesson that reaches ``ready`` states only kernel numbers and verified relations.

Progress (``PrepProgress``) never carries problem text: ``detail`` is the first diagnostic with
quotes and anything copied from the problem masked.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from contracts import KernelResult, PrepProgress

from ..live.board import entity_list, facts_table
from ..modelport import Image, ModelPort, ModelRequest, Msg
from .materials import MaterialBundle
from .prompts import RULES, cheatsheet, example, guess_kind, prompt
from .toolchain import Compiled, ScriptError, Toolchain

log = logging.getLogger("tutor.prep")

ALIAS = "D1"
MAX_FIXES = 3  # repair rounds per step
MAX_ATTEMPTS = 1 + MAX_FIXES
STEP_TIMEOUT_S = 600.0  # per model call; a streamed 32K-token answer at ~60 tokens/s is ~9 min (FIX4 #2)
# Output budget of one fig / script / repair answer (FIX4 #2). Opus 5.5 always thinks and thinking
# counts toward max_tokens; a hand-written script is 4.6K–10.3K characters. The provider clamps it
# to the model's listed output cap; a reply that still hits it fails as ``truncated``.
WRITE_MAX_TOKENS = 32_000
VISION_MAX_TOKENS = 8_000
_FENCE = re.compile(r"^\s*```")
_FIG_LINE = re.compile(r"^fig\s+\S+\s+(\S+)", re.M)
_SECTION_LINE = re.compile(r"^(stanza|qa)\s")
_HEAD_LINE = re.compile(r"^(lesson|use)\s")
_LINE_NO = re.compile(r"^第(\d+)行")
# Presentation layer appended to a fig-only script so the compiler can check the model layer alone.
_PROBE = "\n\nstanza s0 检查\n> 检查。\n\nqa _fallback\n> 好。\n"
_PROBE_ONLY = ("脚本里没有任何 stanza", "缺少 qa _fallback", "没有被引用过")  # what the probe itself causes

Emit = Callable[[str, PrepProgress], None]


class StepFailed(Exception):
    """A step used up its attempts. ``diagnostics`` are those of the last attempt."""

    def __init__(self, step: str, diagnostics: list[str]):
        super().__init__("\n".join(diagnostics))
        self.step, self.diagnostics = step, diagnostics


@dataclass
class Written:
    script: str
    compiled: Compiled
    prompts: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------- text handling


def strip_fences(text: str) -> str:
    return "\n".join(ln for ln in text.replace("\r\n", "\n").splitlines() if not _FENCE.match(ln)).strip("\n")


def ensure_head(src: str) -> str:
    lines = src.splitlines()
    if not any(ln.startswith("lesson ") for ln in lines):
        lines.insert(0, "lesson gen 讲题")
    if not any(ln.startswith("use ") for ln in lines):
        at = next(i for i, ln in enumerate(lines) if ln.startswith("lesson "))
        lines.insert(at + 1, f"use {ALIAS}")
    return "\n".join(lines).strip() + "\n"


def fig_part(out: str) -> str:
    """The header and the fig blocks of a model's answer (anything from the first stanza / qa on is
    dropped: this step only asks for the model layer)."""
    lines = strip_fences(out).splitlines()
    cut = next((i for i, ln in enumerate(lines) if _SECTION_LINE.match(ln)), len(lines))
    return ensure_head("\n".join(lines[:cut]))


def assemble(fig_src: str, out: str) -> str:
    """The whole script of step 2: the model's answer as it is when it rewrote the fig blocks too,
    else the checked header and fig blocks followed by its stanzas and qa branches."""
    body = strip_fences(out)
    if _FIG_LINE.search(body):
        return ensure_head(body)
    rest = "\n".join(ln for ln in body.splitlines() if not _HEAD_LINE.match(ln)).strip()
    return fig_src.rstrip() + "\n\n" + rest + "\n"


def numbered(src: str) -> str:
    return "\n".join(f"{i:>3}| {ln}" for i, ln in enumerate(src.splitlines(), 1))


def fig_kind(src: str) -> str | None:
    m = _FIG_LINE.search(src)
    return m.group(1) if m else None


def public_detail(diag: str, problem: str, limit: int = 200) -> str:
    """A diagnostic that is safe to show in progress events: quotes and any run of six or more
    characters copied from the problem text are replaced by「…」."""
    s = re.sub(r'~?"[^"\n]*"|“[^”\n]*”|「[^」\n]*」', "「…」", diag)
    hay = "".join(problem.split())
    out, i = [], 0
    while i < len(s):
        n = 0
        while i + n < len(s) and len(s[i:i + n + 1].strip()) == n + 1 and s[i:i + n + 1] in hay:
            n += 1
        if n >= 6:
            out.append("…")
            i += n
        else:
            out.append(s[i])
            i += 1
    return "".join(out)[:limit]


# ---------------------------------------------------------------- checks


def check_figs(toolchain: Toolchain, fig_src: str, bundle: MaterialBundle, problem: str,
               strict: bool) -> dict[str, KernelResult]:
    """Compile the model layer alone (with a throw-away presentation layer) and solve it. Raises
    ScriptError with the diagnostics that are about the fig blocks."""
    if not _FIG_LINE.search(fig_src) and "!unsupported" not in fig_src:
        raise ScriptError(["第1行 没有 fig 块：请写出模型层（fig <名> <种类> 和缩进的语句），"
                           "模板表达不了这道题就输出一行 !unsupported <原因>"])
    results: dict[str, KernelResult] = {}
    try:
        results = dict(toolchain.compile(fig_src.rstrip() + _PROBE, {ALIAS: bundle}, problem_text=problem,
                                         strict=strict).kernel)
    except ScriptError as e:
        errors = [d for d in e.diagnostics if not any(p in d for p in _PROBE_ONLY)]
        if errors:
            raise ScriptError(errors) from e
    if not results:
        evaluate = getattr(toolchain, "evaluate_figs", None)
        if callable(evaluate):
            results = evaluate(fig_src)
    return results


def number_problems(compiled: Compiled) -> list[str]:
    """Rule 2's Chinese-numeral findings (「所以 BE 等于七」): warnings for a hand-written lesson, but
    a model-written one has no author to vouch for them, so prep treats them as errors (FIX4 #1),
    exactly as the live answerer does for a spliced sentence."""
    return [w for w in compiled.lesson.warnings if "[规则2]" in w]


def check_script(toolchain: Toolchain, src: str, bundle: MaterialBundle, problem: str, strict: bool) -> Compiled:
    """Compile the whole script; a rule-2 warning is a failure (it goes to the repair prompt, and
    a step whose last attempt still has one fails)."""
    compiled = toolchain.compile(src, {ALIAS: bundle}, problem_text=problem, strict=strict)
    numbers = number_problems(compiled)
    if numbers:
        raise ScriptError(numbers)
    return compiled


# ---------------------------------------------------------------- requests


def _problem_block(problem: str, bundle: MaterialBundle, reading: str | None) -> str:
    parts = [f"<problem>\n{problem.strip()}\n</problem>", f"<anchors>\n{bundle.summary}\n</anchors>"]
    if reading:
        parts.append(f"<photo_reading>\n{reading.strip()}\n</photo_reading>\n（照片的校对文字和题图描述只作参考；引文以锚点摘要为准。）")
    return "\n".join(parts)


def repair_request(first: ModelRequest, out: str, src: str, diagnostics: list[str], part: str) -> ModelRequest:
    p = prompt("repair")
    fix = p.render(part=part, numbered=numbered(src), diagnostics="\n".join(diagnostics))
    return ModelRequest(role="repair", system=first.system, max_tokens=first.max_tokens, effort=first.effort,
                        timeout_s=first.timeout_s, prompt=f"{p.id}+{first.prompt}",
                        messages=[first.messages[0], Msg(role="assistant", content=out), Msg(role="user", content=fix)])


async def _ask(model: ModelPort, req: ModelRequest) -> str:
    return await asyncio.wait_for(model.complete(req), req.timeout_s + 5)


async def _step(name: str, part: str, model: ModelPort, first: ModelRequest, build: Callable[[str], str],
                check: Callable[[str, bool], object], problem: str, emit: Emit) -> tuple[str, object, int]:
    """Ask, compile, repair with the diagnostics; at most MAX_ATTEMPTS answers."""
    emit("model", PrepProgress(step=name, attempt=1, max_attempts=MAX_ATTEMPTS))
    out = await _ask(model, first)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        src = build(out)
        emit("script", PrepProgress(step="compile", attempt=attempt, max_attempts=MAX_ATTEMPTS))
        try:
            return src, await asyncio.to_thread(check, src, attempt < MAX_ATTEMPTS), attempt
        except ScriptError as e:
            diagnostics = e.diagnostics or ["编译失败（没有诊断）"]
            log.info("%s rejected (attempt %d/%d): %d diagnostics", name, attempt, MAX_ATTEMPTS, len(diagnostics))
            if attempt == MAX_ATTEMPTS:
                raise StepFailed(name, diagnostics) from e
            emit("model", PrepProgress(step="repair", attempt=attempt + 1, max_attempts=MAX_ATTEMPTS,
                                       detail=public_detail(diagnostics[0], problem)))
            out = await _ask(model, repair_request(first, out, src, diagnostics[:30], part))
    raise AssertionError("unreachable")


async def read_photo(model: ModelPort, images: list[tuple[bytes, str]], ocr_text: str) -> str | None:
    """The ``vision`` role: a proofread transcription and a description of the figure. Only a hint
    for the writer; None when the role has no model or the call fails."""
    p = prompt("vision")
    pics = [Image(mime="image/jpeg" if "jpeg" in mime or "jpg" in mime else "image/png",
                  data_b64=base64.b64encode(data).decode()) for data, mime in images]
    req = ModelRequest(role="vision", system=p.render(), prompt=p.id, max_tokens=VISION_MAX_TOKENS, timeout_s=120,
                       messages=[Msg(role="user", content=f"<ocr>\n{ocr_text.strip()}\n</ocr>", images=pics)])
    try:
        return (await _ask(model, req)).strip() or None
    except Exception as e:  # noqa: BLE001 - optional step: the writer works from the OCR text alone
        log.info("vision skipped: %s", type(e).__name__)
        return None


async def write_unknown(model: ModelPort, toolchain: Toolchain, bundle: MaterialBundle, problem: str, *,
                        examples_dir: Path, emit: Emit, reading: str | None = None,
                        timeout_s: float | None = None) -> Written:
    """Both steps. Raises StepFailed (→ ``script_error``), ModelNotConfigured, ProviderError,
    asyncio.TimeoutError (``timeout_s`` per model call, default ``STEP_TIMEOUT_S``)."""
    timeout_s = timeout_s or STEP_TIMEOUT_S
    head = _problem_block(problem, bundle, reading)

    fig_p = prompt("fig")
    guess = guess_kind(problem)
    fig_req = ModelRequest(
        role="script", prompt=fig_p.id, effort="high", timeout_s=timeout_s, max_tokens=WRITE_MAX_TOKENS,
        system=fig_p.render(cheatsheet=cheatsheet("model"), rules=RULES, example=example(examples_dir, guess, figs_only=True)),
        messages=[Msg(role="user", content=f"{head}\n\n请写出这道题的 lesson、use 和 fig 块。")],
    )
    fig_src, results, fig_tries = await _step(
        "fig", "lesson、use 和 fig 块", model, fig_req, fig_part,
        lambda src, strict: check_figs(toolchain, src, bundle, problem, strict), problem, emit)

    kind = fig_kind(fig_src) or guess
    script_p = prompt("script")
    facts = facts_table(results)  # type: ignore[arg-type]
    ents = entity_list(results)  # type: ignore[arg-type]
    script_req = ModelRequest(
        role="script", prompt=script_p.id, effort="high", timeout_s=timeout_s, max_tokens=WRITE_MAX_TOKENS,
        system=script_p.render(cheatsheet=cheatsheet("all"), rules=RULES, example=example(examples_dir, kind)),
        messages=[Msg(role="user", content=(
            f"{head}\n\n<model_layer>\n{fig_src.strip()}\n</model_layer>\n\n<kernel_facts>\n{facts}\n</kernel_facts>\n\n"
            f"<entities>\n{ents}\n</entities>\n\n请写出这节课全部的 stanza 和 qa（含 qa _fallback 和 qa _filler）。"))],
    )
    script, compiled, script_tries = await _step(
        "script", "stanza 和 qa（呈现层）", model, script_req, lambda out: assemble(fig_src, out),
        lambda src, strict: check_script(toolchain, src, bundle, problem, strict), problem, emit)

    prompts = {"fig": fig_p.id, "script": script_p.id}
    if fig_tries > 1 or script_tries > 1:
        prompts["repair"] = prompt("repair").id
    return Written(script, compiled, prompts, {"fig": fig_tries, "script": script_tries})  # type: ignore[arg-type]
