"""Writing the lesson of an unknown problem with a model (v0.4 docs/V04-ARCH.md §4.3; v0.5 docs/V05-ARCH.md §2.6).

    ocr ─▶ [vision] ─▶ fig (fig@v2) ─▶ compile the model layer, kernel ─┐ errors: repair@v2, ≤ 3 rounds
           │  (a) template figures ──────────────────────────────────────┴─▶ exact tier
           │  (b) only calc / line1d / diagram ──────────────────────────────▶ general tier
           │  (c) one line ``!unsupported <reason>`` (no repair round) ──────▶ general tier
           │  template figures still failing after 3 repairs ────────────────▶ general tier (warning fig_fallback)
           ▼
    exact:   scheme (scheme@v2, ≤ 2 repairs) ─▶ script (script@v3, exact mode) ─▶ compile ≤ 3 rounds
    general: scheme ─▶ second reading of the answer (dual@v1, step "vet") ─▶ script (script@v3, general
             mode) ─▶ compile + vet ≤ 3 rounds ─▶ ready, or cut at the first stanza with a claim that
             stayed bad (``vet_cut``), or ``script_error`` when the cut would leave no solving stanza.

The model's text is untrusted: everything it writes goes through the compiler (and, in the general
tier, the vet layer) with every rule on. ``!unsupported`` is a routing signal (``Unsupported``, not a
ScriptError, so ``_step`` never spends a repair round on it); its reason is only logged by length.

Progress (``PrepProgress``) never carries problem text: ``detail`` is the first diagnostic with
quotes and anything copied from the problem masked.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from contracts import Fact, KernelResult, LessonScheme, PrepProgress, VetCount

from ..live.board import entity_list, facts_table
from ..modelport import Image, ModelPort, ModelRequest, Msg
from .causes import repair_causes
from .materials import MaterialBundle
from .pictures import writer_rules
from .prompts import (GENERAL_EXAMPLE, KIND_EXAMPLE, RULES, RULES_GENERAL, SCRIPT_MODE, card_block, card_rules,
                      cheatsheet, example, guess_kind, prompt)
from .scheme import (SchemeError, answer_of, apply_scheme, kinds_of, read_scheme, scheme_text, tidy_scheme,
                     script_diagnostics)
from .teaching import check_teaching, cross_repeats, net_keys, utt_lines
from .toolchain import Compiled, DualMark, ScriptError, Toolchain, compiled_dual, plain_same

log = logging.getLogger("tutor.prep")

ALIAS = "D1"
MAX_FIXES = 3  # repair rounds per step
MAX_ATTEMPTS = 1 + MAX_FIXES
MAX_SCHEME_FIXES = 2  # v0.5: the scheme gets at most two repair rounds (§3.2)
STEP_TIMEOUT_S = 600.0  # per model call; a streamed 32K-token answer at ~60 tokens/s is ~9 min (FIX4 #2)
DUAL_TIMEOUT_S = 60.0  # v0.5: the second reading, model call and kernel together (§2.3.1)
# Output budget of one fig / script / repair answer (FIX4 #2). Opus 5.5 always thinks and thinking
# counts toward max_tokens; a hand-written script is 4.6K–10.3K characters. The provider clamps it
# to the model's listed output cap; a reply that still hits it fails as ``truncated``.
WRITE_MAX_TOKENS = 32_000
SCHEME_MAX_TOKENS = 8_000
VISION_MAX_TOKENS = 8_000
TEMPLATE_KINDS = frozenset({"solid3d", "plot2d", "chem", "pedigree", "mol3d", "plane2d"})  # = boardscript.parser.TEMPLATE_KINDS
FIG_PART = "lesson、use 和 fig 块"
SCRIPT_PART = "stanza 和 qa（呈现层）"
CLOSING = "后面的计算我们核对清楚再讲。"  # vet_cut: the fixed last sentence (§2.7)
VET_TAG = "[核验]"
_FENCE = re.compile(r"^\s*```")
_FIG_LINE = re.compile(r"^fig\s+\S+\s+(\S+)", re.M)
_SECTION_LINE = re.compile(r"^(stanza|qa)\s")
_HEAD_LINE = re.compile(r"^(lesson|use|tier|aim)\s")
_LINE_NO = re.compile(r"^第(\d+)行")
_UNSUPPORTED = re.compile(r"^\s*`*\s*!unsupported\b`*[ \t]*(.*?)`*\s*$", re.M)  # matched on NFKC text (！→!)
# Presentation layer appended to a fig-only script so the compiler can check the model layer alone.
_PROBE = "\n\nstanza s0 检查\n> 检查。\n\nqa _fallback\n> 好。\n"
_PROBE_ONLY = ("脚本里没有任何 stanza", "缺少 qa _fallback", "没有被引用过")  # what the probe itself causes
KIND_ZH = {"scalar": "一个数", "set": "有限个值（解集）", "interval": "区间或区间的并", "expr": "一个式子",
           "truth": "真或假", "count": "一个整数"}

Emit = Callable[..., None]  # emit(status, progress, **state) — ``tier=…`` once it is known (v0.5)


class StepFailed(Exception):
    """A step used up its attempts. ``diagnostics`` are those of the last attempt, ``src`` what it compiled."""

    def __init__(self, step: str, diagnostics: list[str], src: str = ""):
        super().__init__("\n".join(diagnostics))
        self.step, self.diagnostics, self.src = step, diagnostics, src


class Unsupported(Exception):
    """The fig answer says the templates cannot express the problem (``!unsupported <reason>``). Not a
    ScriptError: ``_step`` does not catch it, so it routes to the general tier at once (§2.6.2)."""

    def __init__(self, reason: str):
        super().__init__("unsupported")
        self.reason = reason[:80]


@dataclass
class Written:
    script: str
    compiled: Compiled
    prompts: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)
    # v0.5
    tier: str = "exact"
    fallback_from: str | None = None  # "unsupported" | "fig_failed" | None
    dual: str | None = None  # "agree" | "differ" | "skipped" | None (not compared)
    cut: int = 0  # stanzas cut by vet_cut
    scheme: LessonScheme | None = None
    warnings: list[str] = field(default_factory=list)  # for Lesson.warnings: fig_fallback, vet_cut, scheme_dropped

    @property
    def vet(self) -> VetCount | None:
        return vet_count(self.compiled, self.cut) if self.tier == "general" else None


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


def drop_figs(body: str) -> str:
    """``body`` without its header lines and fig blocks (a ``fig`` line and the indented lines under it)."""
    out, in_fig = [], False
    for ln in body.splitlines():
        if ln and not ln[0].isspace():
            in_fig = bool(_FIG_LINE.match(ln))
            if in_fig or _HEAD_LINE.match(ln):
                continue
        elif in_fig:
            continue
        out.append(ln)
    return "\n".join(out).strip()


def assemble(fig_src: str, out: str, keep_figs: bool = True) -> str:
    """The whole script of step 2: the model's answer as it is when it rewrote the fig blocks too,
    else the checked header and fig blocks followed by its stanzas and qa branches. ``keep_figs=False``
    (FIX5 #3, the general tier after a checked model layer and its second reading): the model's fig blocks
    are always dropped and the checked ones used, so the script step cannot change the calc the second
    reading agreed with."""
    body = strip_fences(out)
    if keep_figs and _FIG_LINE.search(body):
        return ensure_head(body)
    rest = drop_figs(body)
    return fig_src.rstrip() + "\n\n" + rest + "\n"


def numbered(src: str) -> str:
    return "\n".join(f"{i:>3}| {ln}" for i, ln in enumerate(src.splitlines(), 1))


def fig_kind(src: str) -> str | None:
    m = _FIG_LINE.search(src)
    return m.group(1) if m else None


def fig_kinds(src: str) -> list[str]:
    return _FIG_LINE.findall(src)


def with_tier(src: str, tier: str) -> str:
    """The script with exactly the header line its tier needs: ``tier general`` after ``use`` for the
    general tier, no tier line for the exact one (the model does not choose the tier, prep does)."""
    lines = [ln for ln in src.splitlines() if not re.match(r"^tier(\s|$)", ln)]
    if tier == "general":
        at = next((i for i, ln in enumerate(lines) if ln.startswith("use ")), 0)
        lines.insert(at + 1, "tier general")
    return "\n".join(lines).rstrip() + "\n"


def finish(src: str, tier: str, scheme: LessonScheme | None) -> str:
    """What the script step compiles: the tier line, then the scheme's aim, titles and briefs."""
    src = with_tier(src, tier)
    return apply_scheme(src, scheme) if scheme is not None else src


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


DRAWN_KINDS = TEMPLATE_KINDS | {"diagram"}  # figure kinds that draw the problem's picture (calc / line1d do not)


def has_figure(bundle: MaterialBundle, problem: str) -> bool:
    """The problem comes with a picture: the OCR found a figure block, or the text says 如图 / 见图."""
    return any(b.kind == "figure" for b in bundle.index.blocks) or bool(re.search(r"[如见下右左]图", problem or ""))


def figure_missing(fig_src: str, bundle: MaterialBundle, problem: str) -> str | None:
    """A diagnostic when the problem has a picture and the model layer draws none (only calc / line1d): a
    geometry lesson without its figure on the board cannot point at anything."""
    if not has_figure(bundle, problem) or DRAWN_KINDS & set(fig_kinds(fig_src)):
        return None
    return ("第1行 [规则F] 这道题有图（如图），模型层必须把图画出来，不能只写 calc。立体几何用 solid3d："
            "两个共底面的棱锥（八面体）写 solid bipyramid apex=E apex2=F base=square(A,B,C,D; side=2) "
            "over=center height=h 和 param h > 0；其他模板之外的立体用模板加 let 点拼出来；长度未知就用 param。"
            "平面图形用 plane2d；实在画不了就加一个 diagram 示意图。calc 块可以保留，和图一起写。")


def check_figs(toolchain: Toolchain, fig_src: str, bundle: MaterialBundle, problem: str,
               strict: bool) -> dict[str, KernelResult]:
    """Compile the model layer alone (with a throw-away presentation layer) and solve it. Raises
    ``Unsupported`` for an ``!unsupported`` line (first answer or a repair, §2.6.2), ScriptError with
    the diagnostics that are about the fig blocks."""
    m = _UNSUPPORTED.search(unicodedata.normalize("NFKC", fig_src))
    if m:
        raise Unsupported(m.group(1).strip())
    if not _FIG_LINE.search(fig_src):
        raise ScriptError(["第1行 没有 fig 块：请写出模型层（fig <名> <种类> 和缩进的语句），"
                           "模板和 calc 都表达不了这道题就输出一行 !unsupported <原因>"])
    missing = figure_missing(fig_src, bundle, problem)
    if missing:
        raise ScriptError([missing])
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


def _compile(toolchain: Toolchain, src: str, bundle: MaterialBundle, problem: str, strict: bool,
             dual: DualMark | None) -> Compiled:
    kw = {"dual": dual} if dual is not None else {}  # only general-tier toolchains know the keyword
    return toolchain.compile(src, {ALIAS: bundle}, problem_text=problem, strict=strict, **kw)


def check_script(toolchain: Toolchain, src: str, bundle: MaterialBundle, problem: str, strict: bool,
                 scheme: LessonScheme | None = None, dual: DualMark | None = None) -> Compiled:
    """Compile the whole script; a rule-2 warning is a failure (it goes to the repair prompt, and
    a step whose last attempt still has one fails). v0.5: the stanzas must follow the scheme. In a strict round the
    ``[讲法]`` checks (``teaching``) are failures too."""
    if scheme is not None:
        wrong = script_diagnostics(src, scheme)
        if wrong:
            raise ScriptError(wrong)
    compiled = _compile(toolchain, src, bundle, problem, strict, dual)
    wrong = number_problems(compiled) + (teaching(src, compiled, scheme) if strict else [])
    if wrong:
        raise ScriptError(wrong)
    return compiled


def teaching(src: str, compiled: Compiled, scheme: LessonScheme | None) -> list[str]:
    """``[讲法]`` diagnostics of a compiled script (``teaching.check_teaching``: a clause said twice in one sentence, a
    解得 / 列出方程 with no equation on the board, a read stanza that reads the problem out, a hedged verdict on an option,
    the net before the stanza that unfolds). Strict rounds only: the last round never fails over them."""
    order = [(p.id, p.kind, p.brief) for p in scheme.parts] if scheme is not None else None
    return check_teaching(src, compiled.lesson, kinds_of(scheme), order)


def cross_stanza(written: "Written") -> dict[str, Any]:
    """meta.json ``teaching``: the ``[讲法] 跨段重复`` warnings of a written lesson (``teaching.cross_repeats``: a
    sentence that says again what an earlier stanza said; the summary stanza and the qa branches are left alone).
    Recorded only (docs/PREP-HARNESS.md §9 phase 4, §10 item 4): never a repair round, never a failure. Ids and line
    numbers, never the sentence."""
    try:
        lines = utt_lines(written.script, written.compiled.lesson)
        found = cross_repeats(written.compiled.lesson, lines, kinds_of(written.scheme))
    except Exception:  # noqa: BLE001 - a measurement: it never fails a prep
        log.info("cross-stanza check could not run")
        return {}
    return {"cross_repeat": len(found),
            "cross_repeat_at": [{"stanza": sid, "first": first, "line": line} for line, sid, first, _ in found]}


def vet_count(compiled: Compiled, cut: int = 0) -> VetCount:
    """Vet marks of the blocks on the board (stanzas; qa branches are not counted)."""
    ok = opened = 0
    for stanza in compiled.lesson.stanzas:
        for utt in stanza.utts:
            for op in utt.ops:
                ok += op.vet == "ok"
                opened += op.vet == "open"
    return VetCount(ok=ok, open=opened, cut=cut)


def vet_timeouts(compiled: Compiled) -> int:
    return sum(op.vet_why == "timeout" for st in compiled.lesson.stanzas for u in st.utts for op in u.ops)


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
                        timeout_s=first.timeout_s, prompt=f"{p.id}+{first.prompt}", step=first.step, unit=first.unit,
                        causes=repair_causes(diagnostics),
                        messages=[first.messages[0], Msg(role="assistant", content=out), Msg(role="user", content=fix)])


async def _ask(model: ModelPort, req: ModelRequest) -> str:
    return await asyncio.wait_for(model.complete(req), req.timeout_s + 5)


@dataclass
class Step:
    src: str  # what the last attempt checked
    value: object  # what the check returned
    attempts: int
    out: str  # the model's last answer
    first: ModelRequest


async def _step(name: str, part: str, model: ModelPort, first: ModelRequest, build: Callable[[str], str],
                check: Callable[[str, bool], object], problem: str, emit: Emit, *,
                max_attempts: int = MAX_ATTEMPTS, check_step: str | None = "compile") -> Step:
    """Ask, check, repair with the diagnostics; at most ``max_attempts`` answers. ``Unsupported`` (or
    anything else that is not a ScriptError / SchemeError) leaves at once."""
    emit("model", PrepProgress(step=name, attempt=1, max_attempts=max_attempts))
    out = await _ask(model, first)
    for attempt in range(1, max_attempts + 1):
        src = build(out)
        if check_step:
            emit("script", PrepProgress(step=check_step, attempt=attempt, max_attempts=max_attempts))
        try:
            return Step(src, await asyncio.to_thread(check, src, attempt < max_attempts), attempt, out, first)
        except (ScriptError, SchemeError) as e:
            diagnostics = e.diagnostics or ["编译失败（没有诊断）"]
            log.info("%s rejected (attempt %d/%d): %d diagnostics", name, attempt, max_attempts, len(diagnostics))
            if attempt == max_attempts:
                raise StepFailed(name, diagnostics, src) from e
            emit("model", PrepProgress(step="repair", attempt=attempt + 1, max_attempts=max_attempts,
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


def exemplar_part(block: str) -> str:
    """An ``<exemplars>`` block as it goes into a fig / scheme request after ``head + card_block`` ("" for none, so the
    request is byte for byte today's; docs/V12-ARCH.md §6.3, §8)."""
    return f"\n\n{block}" if block else ""


@dataclass
class _Job:
    """What every step of one lesson shares."""

    model: ModelPort
    toolchain: Toolchain
    bundle: MaterialBundle
    problem: str
    examples_dir: Path
    emit: Emit
    head: str
    timeout_s: float
    prompts: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    tier: str | None = None  # once the fig step has decided; every later progress event carries it
    repairs: int = 1  # attempt number of the last repair round asked (the fig step's, until it is done)
    # prep harness step A (docs/PREP-HARNESS.md §3): the ProblemCard as fig@v4 / scheme@v6 see it, and its figure
    # kind (picks fig's example instead of ``guess_kind``); None = no card, the requests are today's
    card: str | None = None
    card_figure: str | None = None
    # deterministic fixes made before a check outside the stanzas (scheme.tidy_scheme: ``scheme:<kind>`` → count);
    # the harness adds them to ``harness.normalized``
    normalized: dict[str, int] = field(default_factory=dict)
    # docs/V12-ARCH.md §6.3 (LT_PREP_EXEMPLARS=all): the rendered ``<exemplars>`` blocks of the fig request (after
    # ``head + card_block``) and of the scheme request (before ``<model_layer>``); "" = none, the requests are today's
    exemplar_fig: str = ""
    exemplar_outline: str = ""
    # the prep harness's exemplar plan (``harness.pipeline.ExemplarUse``): ``HarnessRun`` takes the stanza / qa block
    # from it once the tier and the model layer are known (§3.4 second stage); None = no exemplars
    exemplars: Any = None

    def say(self, status: str, progress: PrepProgress) -> None:
        if progress.step == "repair":  # a repair round asked, whatever the step ends with
            self.prompts["repair"] = prompt("repair").id
            self.repairs = progress.attempt
        if self.tier is None:
            self.emit(status, progress)
        else:
            self.emit(status, progress, tier=self.tier)

    def used(self, name: str, step: Step | None = None) -> None:
        self.prompts[name] = prompt(name).id
        if step is not None:
            self.attempts[name] = step.attempts
            if step.attempts > 1:
                self.prompts["repair"] = prompt("repair").id

    def step(self, name: str, part: str, req: ModelRequest, build, check, **kw):
        return _step(name, part, self.model, req, build, check, self.problem, self.say, **kw)

    def request(self, prompt_id: str, system: str, content: str, max_tokens: int = WRITE_MAX_TOKENS) -> ModelRequest:
        return ModelRequest(role="script", prompt=prompt_id, effort="high", timeout_s=self.timeout_s,
                            max_tokens=max_tokens, system=system, messages=[Msg(role="user", content=content)])

    def guess(self) -> str:
        """The figure kind fig's example is picked by: the card's when it names one with an example, else the words."""
        if self.card_figure in KIND_EXAMPLE or self.card_figure in GENERAL_EXAMPLE:
            return self.card_figure  # type: ignore[return-value]
        return guess_kind(self.problem)

    def fig_request(self) -> ModelRequest:
        """fig@v4: without a card byte for byte the fig@v3 request (empty ``card_rules``, no ``<problem_card>``)."""
        p = prompt("fig")
        system = p.render(cheatsheet=cheatsheet("model"), rules=RULES,
                          example=example(self.examples_dir, self.guess(), figs_only=True),
                          card_rules=card_rules("fig", self.card))
        self.used("fig")
        return self.request(p.id, system, f"{self.head}{card_block(self.card)}{exemplar_part(self.exemplar_fig)}"
                                          "\n\n请写出这道题的 lesson、use 和 fig 块。")


async def write_unknown(model: ModelPort, toolchain: Toolchain, bundle: MaterialBundle, problem: str, *,
                        examples_dir: Path, emit: Emit, reading: str | None = None,
                        timeout_s: float | None = None) -> Written:
    """The whole writing (see the module docstring). Raises StepFailed (→ ``script_error``),
    ModelNotConfigured, ProviderError, asyncio.TimeoutError (``timeout_s`` per model call, default
    ``STEP_TIMEOUT_S``)."""
    job = _Job(model, toolchain, bundle, problem, Path(examples_dir), emit, _problem_block(problem, bundle, reading),
               timeout_s or STEP_TIMEOUT_S)
    guess = job.guess()
    fig_req = job.fig_request()
    try:
        fig = await job.step("fig", FIG_PART, fig_req, fig_part,
                             lambda src, strict: check_figs(toolchain, src, bundle, problem, strict))
    except Unsupported as e:
        log.info("fig: the model says unsupported (%d characters) -> general tier", len(e.reason))
        job.attempts["fig"] = job.repairs
        return await write_general(job, reason=e.reason, fallback_from="unsupported")
    except StepFailed as e:
        log.info("fig: still failing after %d repairs (%d diagnostics) -> general tier", MAX_FIXES, len(e.diagnostics))
        job.attempts["fig"] = MAX_ATTEMPTS
        job.prompts["repair"] = prompt("repair").id
        job.warnings.append(f"fig_fallback: 模板图修复 {MAX_FIXES} 次仍未通过编译，改用通用讲法")
        return await write_general(job, fallback_from="fig_failed")
    job.used("fig", fig)
    if not TEMPLATE_KINDS & set(fig_kinds(fig.src)):
        return await write_general(job, fig=fig)

    job.tier = "exact"
    results: dict[str, KernelResult] = fig.value  # type: ignore[assignment]
    scheme = await write_scheme(job, fig.src, results, "exact")
    kind = fig_kind(fig.src) or guess
    script, compiled = await _write_script(job, "exact", fig.src, results, scheme, example(job.examples_dir, kind))
    return Written(script, compiled, job.prompts, job.attempts, tier="exact", scheme=scheme, warnings=job.warnings)


async def write_general(job: _Job, *, fig: Step | None = None, reason: str | None = None,
                        fallback_from: str | None = None) -> Written:
    """The general tier (§2.6.3): the model layer the fig step passed with (calc / line1d / diagram) or
    none, scheme, the second reading of the answer, script@v2 in general mode, compile + vet, and the
    cut when a claim stays bad."""
    job.tier = "general"
    fig_src = fig.src if fig is not None else ensure_head("")
    results: dict[str, KernelResult] = dict(fig.value) if fig is not None else {}  # type: ignore[arg-type]
    scheme = await write_scheme(job, fig_src, results, "general")
    return await general_script(job, scheme, fig=fig, reason=reason, fallback_from=fallback_from)


def why_general(reason: str | None, fallback_from: str | None) -> str:
    """What the script request adds for a general-tier lesson without a model layer (empty with one)."""
    if reason is not None:
        return "\n\n<why_general>模板图表达不了这道题，改用通用讲法（没有内核算好的量，板上的式子由你来写）。</why_general>"
    if fallback_from == "fig_failed":
        return "\n\n<why_general>模板图没能写对，改用通用讲法（没有内核算好的量，板上的式子由你来写）。</why_general>"
    return ""


async def general_script(job: _Job, scheme: LessonScheme | None, *, fig: Step | None = None, reason: str | None = None,
                         fallback_from: str | None = None) -> Written:
    """``write_general`` once the scheme is written (or dropped): the second reading, the whole script, the late
    reading and the cut. The prep harness calls it directly for a lesson without a model layer whose scheme was
    dropped (it has no plan to write stanza by stanza)."""
    job.tier = "general"
    fig_src = fig.src if fig is not None else ensure_head("")
    results: dict[str, KernelResult] = dict(fig.value) if fig is not None else {}  # type: ignore[arg-type]
    dual: str | None = None
    mark: DualMark | None = None
    # FIX5 #4: with a calc there is always an answer to read twice: the scheme's, else the last check's,
    # else the last ask of the last calc block
    answer = answer_of(scheme, results) or last_calc_ask(results)
    if answer is not None and fig is not None and _fact(results, answer) is not None:
        dual, fig_src, results = await second_reading(job, fig, scheme, answer)
        name, fact = answer.split(".", 1)
        agreed = _fact(results, answer)
        mark = DualMark(name, fact, dual, agreed.exact if dual == "agree" and agreed is not None else None)  # type: ignore[arg-type]

    kinds = fig_kinds(fig_src)
    ex = example(job.examples_dir, "line1d" if "line1d" in kinds else "calc")
    extra = why_general(reason, fallback_from)
    # A second reading that did not agree is the checker's business, not the student's: the script is not told
    # to hedge (a tutor that says 「不一定」「不能保证」 teaches nothing); the vet layer still sends wrong steps back.
    # FIX5 #3: after a checked model layer the script step may not bring fig blocks of its own
    script, compiled, cut = await _write_script(job, "general", fig_src, results, scheme, ex, extra=extra, dual=mark,
                                                keep_figs=fig is None)
    if mark is None:  # the calc (if any) came with the script: read the problem again now
        dual, compiled = await late_reading(job, script, compiled, scheme, cut)
    else:
        dual = compiled_dual(compiled, mark)  # an agree turns into differ if the compiled answer is not the agreed one
    if cut:
        job.warnings.append(f"vet_cut: 有式子核验不过、修复 {MAX_FIXES} 次仍不成立，已截掉 {cut} 段，"
                            f"补了收尾句「{CLOSING}」")
    return Written(script, compiled, job.prompts, job.attempts, tier="general", fallback_from=fallback_from,
                   dual=dual, cut=cut, scheme=scheme, warnings=job.warnings)


# ---------------------------------------------------------------- scheme


TIER_HINT = {
    "exact": "",
    "general": "- 这节课走通用档：板上的式子会被符号计算逐条核验。answer 指向 calc 里那个所求的 ask（没有 calc 时写 null）；"
               "facts 只写内核事实里有的槽位，没有内核事实时每段的 facts 写 []。",
}


async def write_scheme(job: _Job, fig_src: str, results: dict[str, KernelResult], tier: str) -> LessonScheme | None:
    """``scheme@v2`` with up to ``MAX_SCHEME_FIXES`` repair rounds; None (and a ``scheme_dropped``
    warning) when it never passes: the lesson is still written, without a scheme."""
    p = prompt("scheme")
    net = net_keys(fig_src)  # 展开图: read / idea parts may not cite it
    req = job.request(p.id, p.render(tier_hint=TIER_HINT[tier], card_rules=card_rules("scheme", job.card)), (
        f"{job.head}{card_block(job.card)}{exemplar_part(job.exemplar_outline)}\n\n<model_layer>\n{fig_src.strip()}\n</model_layer>\n\n<kernel_facts>\n{facts_table(results)}\n"
        "</kernel_facts>\n\n请写出这节课的课纲（只输出 JSON）。"), max_tokens=SCHEME_MAX_TOKENS)
    job.used("scheme")
    try:
        def build(out: str) -> str:
            text, n = tidy_scheme(scheme_text(out), results, net)
            for k, v in n.items():
                job.normalized[k] = job.normalized.get(k, 0) + v
            return text

        step = await job.step("scheme", "课纲 JSON", req, build,
                              lambda src, strict: read_scheme(src, results, job.problem, tier, net),
                              max_attempts=1 + MAX_SCHEME_FIXES, check_step=None)
    except StepFailed as e:
        log.info("scheme: dropped after %d repairs (%d diagnostics)", MAX_SCHEME_FIXES, len(e.diagnostics))
        job.attempts["scheme"] = 1 + MAX_SCHEME_FIXES
        job.prompts["repair"] = prompt("repair").id
        job.warnings.append(f"scheme_dropped: 课纲修复 {MAX_SCHEME_FIXES} 次仍未通过校验，这节课没有课纲")
        return None
    job.used("scheme", step)
    return step.value  # type: ignore[return-value]


# ---------------------------------------------------------------- second reading (dual@v1)


def _fact(results: dict[str, KernelResult], key: str) -> Fact | None:
    name, _, fact = key.partition(".")
    r = results.get(name)
    return r.facts.get(fact) if r is not None else None


def last_calc_ask(results: dict[str, KernelResult]) -> str | None:
    """The last ask of the last calc block (FIX5 #4: the answer to read twice when neither a scheme nor a
    ``check`` names one); None without a calc."""
    calcs = [(n, r) for n, r in results.items() if getattr(r.fig, "kind", None) == "calc" and r.facts]
    if not calcs:
        return None
    name, r = calcs[-1]
    return f"{name}.{list(r.facts)[-1]}"


def goal_sentence(scheme: LessonScheme | None, answer: str) -> str:
    """FIX5 #12: one sentence that names the answer ask itself, not the lesson's aim (an aim often names two
    quantities). The ask's name and the scheme's sentence for the part that works it out; never a formula."""
    name = answer.partition(".")[2]
    brief = None
    if scheme is not None:
        for p in scheme.parts:
            if answer in p.facts and p.kind == "solve":
                brief = p.brief
        if brief is None:
            brief = next((p.brief for p in scheme.parts if answer in p.facts), None)
    if brief:
        return f"题目要求的量里，这次只求记作 {name} 的那一个（另一份理解里求它的那一步是：{brief.rstrip('。')}）。"
    return f"题目最后要求的那个量，记作 {name}；只求这一个。"


def dual_part(out: str) -> str:
    """The calc block of a ``dual@v1`` answer as a script of its own. Only ``var func let ask`` count
    (``prove`` / ``check`` lines are dropped); anything else is a ScriptError."""
    lines = strip_fences(out).splitlines()
    at = next((i for i, ln in enumerate(lines) if ln.startswith("fig ")), None)
    if at is None or (fig_kind(lines[at]) != "calc"):
        raise ScriptError(["第1行 第二次读题要写一个 fig <名> calc 块"])
    body = [lines[at]]
    for ln in lines[at + 1:]:
        if not ln.strip():
            continue
        if not ln[0].isspace():
            break
        head = ln.split()[0]
        if head in ("prove", "check"):
            continue
        if head not in ("var", "func", "let", "ask"):
            raise ScriptError([f"第{len(body) + 1}行 第二次读题的 calc 只许 var func let ask，不许 {head}"])
        body.append(ln)
    return ensure_head("\n".join(body))


def _goal(toolchain: Toolchain, src: str, bundle: MaterialBundle, problem: str) -> Fact:
    results = check_figs(toolchain, src, bundle, problem, strict=True)
    for r in results.values():
        if "goal" in r.facts:
            return r.facts["goal"]
    raise ScriptError(["第1行 第二次读题没有 ask goal"])


def same_answer(toolchain: Toolchain, fig_src: str, answer: str, fact: Fact, dual_src: str, goal: Fact) -> bool:
    """The kernel's comparison of the answer and ``goal`` when the toolchain has one (None = undecided =
    not the same), else ``plain_same`` on the two facts."""
    compare = getattr(toolchain, "same_answer", None)
    if callable(compare):
        name, _, fact_name = answer.partition(".")
        try:
            return compare(fig_src, name, fact_name, dual_src, "goal") is True
        except NotImplementedError:
            pass
    return plain_same(fact, goal)


def _ask_line(src: str, fact: str) -> int:
    for no, ln in enumerate(src.splitlines(), 1):
        if re.match(rf"^\s+ask\s+{re.escape(fact)}\s*=", ln):
            return no
    return 1


async def _read_again(job: _Job, scheme: LessonScheme | None, fact: Fact, answer: str) -> tuple[str, Fact] | None:
    """The ``dual@v1`` request and its solved ``goal``: (calc source, goal fact), or None when the second
    reading does not compile or takes longer than ``DUAL_TIMEOUT_S`` (the caller marks ``skipped``)."""
    job.say("model", PrepProgress(step="vet", attempt=1, max_attempts=1))
    p = prompt("dual")
    goal_text = goal_sentence(scheme, answer)
    req = job.request(p.id, p.render(cheatsheet=cheatsheet("calc")), (
        f"<problem>\n{job.problem.strip()}\n</problem>\n<goal>\n所求：{goal_text}\n"
        f"所求的类型：{KIND_ZH.get(fact.kind, '一个量')}\n</goal>\n\n请写出求所求的 calc 块（ask goal）。"),
        max_tokens=SCHEME_MAX_TOKENS)
    req = req.model_copy(update={"timeout_s": DUAL_TIMEOUT_S})
    job.used("dual")

    async def read() -> tuple[str, Fact]:
        out = await job.model.complete(req)
        src = dual_part(out)
        return src, await asyncio.to_thread(_goal, job.toolchain, src, job.bundle, job.problem)

    try:
        return await asyncio.wait_for(read(), DUAL_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - no second reading: mark the answer rather than fail the lesson
        log.info("dual: skipped (%s)", type(e).__name__)
        return None


async def late_reading(job: _Job, src: str, compiled: Compiled, scheme: LessonScheme | None,
                       cut: int) -> tuple[str | None, Compiled]:
    """``dual@v1`` for a calc block the *script* step wrote (after ``!unsupported`` or a template
    fallback the model layer had no calc, so the scheme had no answer and no second reading ran before
    the script). It runs whenever the script has a calc with an ask (FIX5 #4). The answer is the scheme's
    when it names an ask of that calc, else the ask of the last ``check``, else the last ask (FIX5 #11:
    the second reading is compared with that one ask only, never with whichever ask happens to match).
    The script step is over, so a difference gets no repair round: ``differ`` / ``skipped`` recompile the
    script with the answer marked open (``model``), which every block and sentence stating it inherits.
    Returns (dual, compiled)."""
    calcs = {n: r for n, r in compiled.kernel.items() if getattr(r.fig, "kind", None) == "calc"}
    answer = scheme.answer if scheme is not None and scheme.answer and _fact(calcs, scheme.answer) is not None else None
    answer = answer or answer_of(None, calcs) or last_calc_ask(calcs)
    if answer is None:
        return None, compiled
    fact = _fact(calcs, answer)
    assert fact is not None
    read = await _read_again(job, scheme, fact, answer)
    dual = "skipped"
    if read is not None:
        dual_src, goal = read
        same = await asyncio.to_thread(same_answer, job.toolchain, src, answer, fact, dual_src, goal)
        dual = "agree" if same else "differ"
    log.info("dual (late): %s", dual)
    name, fact_name = answer.split(".", 1)
    mark = DualMark(name, fact_name, dual, fact.exact if dual == "agree" else None)  # type: ignore[arg-type]
    for strict in (cut == 0, False):  # the lenient compile, like after a cut, when strict fails
        try:
            return dual, await asyncio.to_thread(check_script, job.toolchain, src, job.bundle, job.problem,
                                                 strict, scheme, mark)
        except ScriptError as e:
            last = e
            if not strict:
                break
    if dual == "agree":  # nothing to mark: keep the lesson as it compiled
        return dual, compiled
    # the answer could not be marked open: never show it as checked
    raise StepFailed("script", list(getattr(last, "diagnostics", [str(last)])), src)


async def second_reading(job: _Job, fig: Step, scheme: LessonScheme | None,
                         answer: str) -> tuple[str, str, dict[str, KernelResult]]:
    """``dual@v1`` (§2.3.1): an independent model call that sees only the problem and one sentence of
    what it asks writes its own calc block with ``ask goal``; the kernel compares ``goal`` with the
    answer fact. A difference goes back to the fig step as one more repair round (it counts against
    the fig step's limit, it does not get its own); still different → ``differ``. A second reading
    that does not compile, or takes longer than ``DUAL_TIMEOUT_S`` → ``skipped`` (marked like differ).
    Returns (dual, model layer, kernel results) — the model layer may be the repaired one."""
    results: dict[str, KernelResult] = fig.value  # type: ignore[assignment]
    fact = _fact(results, answer)
    assert fact is not None
    read = await _read_again(job, scheme, fact, answer)
    if read is None:
        return "skipped", fig.src, results
    dual_src, goal = read
    if await asyncio.to_thread(same_answer, job.toolchain, fig.src, answer, fact, dual_src, goal):
        return "agree", fig.src, results
    log.info("dual: the two readings differ")
    if fig.attempts >= MAX_ATTEMPTS:
        return "differ", fig.src, results

    name, fact_name = answer.split(".", 1)
    # FIX5 #5: the diagnostic does not show the second reading's calc (copying it would make the readings
    # one); and a repaired answer that now equals the revealed goal is confirmed by a fresh reading only
    diag = [f"第{_ask_line(fig.src, fact_name)}行 [双路] 另一次独立读题求出的所求和你的 calc 里 {fact_name}"
            f"（{fact.exact}）不一致。请逐句重读题目，检查已知量、定义域和所求；ask 的名字不要改。"]
    attempt = fig.attempts + 1
    job.attempts["fig"] = attempt
    job.prompts["repair"] = prompt("repair").id
    job.say("model", PrepProgress(step="repair", attempt=attempt, max_attempts=MAX_ATTEMPTS))
    out = await _ask(job.model, repair_request(fig.first, fig.out, fig.src, diag, FIG_PART))
    src2 = fig_part(out)
    try:
        results2 = await asyncio.to_thread(check_figs, job.toolchain, src2, job.bundle, job.problem, True)
    except (ScriptError, Unsupported):
        return "differ", fig.src, results
    fact2 = _fact(results2, answer)
    if fact2 is None or TEMPLATE_KINDS & set(fig_kinds(src2)) or \
            (scheme is not None and _scheme_breaks(scheme, results2, job.problem)):
        return "differ", fig.src, results  # the repair changed more than the formalisation: keep the first one
    same = await asyncio.to_thread(same_answer, job.toolchain, src2, answer, fact2, dual_src, goal)
    if not same:
        return "differ", src2, results2
    fresh = await _read_again(job, scheme, fact2, answer)  # independent again: it has seen nothing of either
    if fresh is None:
        return "differ", src2, results2
    agree = await asyncio.to_thread(same_answer, job.toolchain, src2, answer, fact2, *fresh)
    return ("agree" if agree else "differ"), src2, results2


def _scheme_breaks(scheme: LessonScheme, results: dict[str, KernelResult], problem: str) -> bool:
    from .scheme import check_scheme

    return bool(check_scheme(scheme, results, problem, "general"))


# ---------------------------------------------------------------- script (script@v3)


async def _write_script(job: _Job, tier: str, fig_src: str, results: dict[str, KernelResult],
                        scheme: LessonScheme | None, ex: str, *, extra: str = "", dual: DualMark | None = None,
                        keep_figs: bool = True):
    """script@v3 in ``tier`` mode. Returns (script, compiled) for the exact tier and (script, compiled,
    stanzas cut) for the general one."""
    p = prompt("script")
    rules = writer_rules(RULES_GENERAL if tier == "general" else RULES, job.toolchain)  # FIX8 #6
    plan = (json.dumps(scheme.model_dump(mode="json"), ensure_ascii=False, indent=1) if scheme is not None
            else "（没有课纲：按 审题 → 思路 → 求解 → 小结 自己分段，有真正的检验时在小结前加一段检验，stanza id 依次是 b1、b2……）")
    req = job.request(p.id, p.render(mode=SCRIPT_MODE[tier], cheatsheet=cheatsheet("all"), rules=rules, example=ex), (
        f"{job.head}\n\n<model_layer>\n{finish(fig_src, tier, None).strip()}\n</model_layer>\n\n<kernel_facts>\n"
        f"{facts_table(results)}\n</kernel_facts>\n\n<entities>\n{entity_list(results)}\n</entities>\n\n"
        f"<scheme>\n{plan}\n</scheme>{extra}\n\n请按课纲写出这节课全部的 stanza 和 qa（含 qa _fallback 和 qa _filler）。"))
    job.used("script")

    def build(out: str) -> str:
        return finish(assemble(fig_src, out, keep_figs), tier, scheme)

    def check(src: str, strict: bool) -> Compiled:
        return check_script(job.toolchain, src, job.bundle, job.problem, strict, scheme, dual)

    try:
        step = await job.step("script", SCRIPT_PART, req, build, check,
                              check_step="vet" if tier == "general" else "compile")
    except StepFailed as e:
        job.attempts["script"] = MAX_ATTEMPTS
        job.prompts["repair"] = prompt("repair").id
        if tier != "general":
            raise
        src, compiled, cut = await asyncio.to_thread(cut_script, job.toolchain, e, job.bundle, job.problem, scheme, dual)
        return src, compiled, cut
    job.used("script", step)
    if tier == "general":
        return step.src, step.value, 0
    return step.src, step.value


# ---------------------------------------------------------------- vet_cut (§2.7)


@dataclass
class _Section:
    kind: str  # stanza | qa
    id: str
    start: int  # 1-based line of the header
    end: int  # 1-based line after the last one


def sections(src: str) -> tuple[list[str], list[_Section]]:
    lines = src.splitlines()
    secs: list[_Section] = []
    for no, ln in enumerate(lines, 1):
        m = re.match(r"^(stanza|qa)\s+(\S+)", ln)
        if m:
            if secs:
                secs[-1].end = no
            secs.append(_Section(m.group(1), m.group(2), no, len(lines) + 1))
    return lines, secs


_TAG_DEF = re.compile(r"^@\d+\s+(?:jot|eq|tab)\b[^:]*?#([A-Za-z_]\w*)")
_TAG_REF = re.compile(r"(?<![\w{])#([A-Za-z_]\w*)")
_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
_WRITE = re.compile(r"^@\d+\s+(?:jot|eq|tab)\b")


def _diag_line(d: str) -> int | None:
    m = _LINE_NO.match(d)
    return int(m.group(1)) if m else None


def _within(secs: list[_Section], line: int | None) -> _Section | None:
    if line is None:
        return None
    return next((s for s in secs if s.start <= line < s.end), None)


def plan_cut(src: str, diagnostics: list[str], problem: str,
             kinds: dict[str, str]) -> tuple[str, int] | None:
    """The script cut at the first stanza a ``[核验]`` diagnostic points into (§2.7), with every later
    stanza that depends on a cut one (uses one of its ``#tag``s, or a number of its board lines that is
    not in the problem text) and every qa branch that does; ``CLOSING`` is appended to the last stanza
    left. None when it cannot be cut: a diagnostic that is not a vet one outside what is cut, a vet one
    outside a stanza or in a reserved qa branch, or the cut reaching the first solving stanza
    (``kinds``: stanza id → scheme kind; without a scheme a stanza with an ``eq`` line is a solving one)."""
    lines, secs = sections(src)
    stanzas = [s for s in secs if s.kind == "stanza"]
    vet = [d for d in diagnostics if VET_TAG in d]
    if not vet or not stanzas:
        return None
    bad_secs = {id(s) for d in vet if (s := _within(secs, _diag_line(d))) is not None}
    if any(_within(secs, _diag_line(d)) is None for d in vet):
        return None  # a bad claim in the header or a fig block
    if any(s.kind == "qa" and s.id.startswith("_") for s in secs if id(s) in bad_secs):
        return None
    bad_stanzas = [i for i, s in enumerate(stanzas) if id(s) in bad_secs]
    first = min(bad_stanzas) if bad_stanzas else len(stanzas)

    def body(s: _Section) -> list[str]:
        return lines[s.start - 1:s.end - 1]

    allowed = set(_NUM.findall(problem))
    cut_ids: set[int] = set()
    tags: set[str] = set()
    nums: set[str] = set()

    def take(s: _Section) -> None:
        cut_ids.add(id(s))
        for ln in body(s):
            if (m := _TAG_DEF.match(ln.strip())):
                tags.add(m.group(1))
            if _WRITE.match(ln.strip()):
                text = ln.split(":=", 1)[1] if ":=" in ln else ln
                nums.update(n for n in _NUM.findall(text) if n not in allowed)

    def depends(s: _Section) -> bool:
        for ln in body(s)[1:]:
            if tags & set(_TAG_REF.findall(ln)) or nums & set(_NUM.findall(ln)):
                return True
        return False

    for i, s in enumerate(stanzas):
        if i >= first and (i == first or id(s) in bad_secs or depends(s)):
            take(s)
    for s in secs:
        if s.kind == "qa" and (id(s) in bad_secs or (not s.id.startswith("_") and depends(s))):
            cut_ids.add(id(s))
    if any(s.kind == "qa" and s.id.startswith("_") and id(s) in cut_ids for s in secs):
        return None
    others = [d for d in diagnostics if VET_TAG not in d]
    if any(id(_within(secs, _diag_line(d))) not in cut_ids for d in others):
        return None  # a compile error the cut does not remove

    def solving(s: _Section) -> bool:
        if kinds:
            return kinds.get(s.id) == "solve"
        return any(re.match(r"^@\d+\s+eq\b", ln.strip()) for ln in body(s))

    solve_at = next((i for i, s in enumerate(stanzas) if solving(s)), None)
    kept = [s for s in stanzas if id(s) not in cut_ids]
    if solve_at is None or first <= solve_at or not any(solving(s) for s in kept) or not kept:
        return None
    out = lines[:secs[0].start - 1]
    for s in secs:
        if id(s) in cut_ids:
            continue
        part = body(s)
        while part and not part[-1].strip():
            part = part[:-1]
        out += part
        if s is kept[-1]:
            out.append(f"> {CLOSING}")
        out.append("")
    n = sum(1 for s in stanzas if id(s) in cut_ids)
    return "\n".join(out).rstrip() + "\n", n


def cut_script(toolchain: Toolchain, failed: StepFailed, bundle: MaterialBundle, problem: str,
               scheme: LessonScheme | None, dual: DualMark | None) -> tuple[str, Compiled, int]:
    """The general script step used up its repairs: cut and compile what is left (lenient: the cut
    removes the conclusion, so the last-round leniency applies). Raises StepFailed when it cannot be
    cut or what is left still does not compile."""
    src, diagnostics, total = failed.src, failed.diagnostics, 0
    kinds = kinds_of(scheme)
    for _ in range(src.count("\nstanza ") + 1):
        plan = plan_cut(src, diagnostics, problem, kinds)
        if plan is None:
            raise StepFailed("script", [*diagnostics[:20], "[核验] 核验不过的式子修不好，而且截掉它以后没有求解段可讲"], src)
        src, n = plan
        total += n
        try:  # FIX5 #13: the same checks as every other attempt (rule-2 numbers are errors in prep)
            compiled = check_script(toolchain, src, bundle, problem, False, None, dual)
        except ScriptError as e:
            diagnostics = e.diagnostics
            continue
        log.info("vet_cut: %d stanzas cut", total)
        return src, compiled, total
    raise StepFailed("script", diagnostics, src)
