"""Prep pipeline (§6 as amended by §9.1): material → model → compile (kernel) → TTS → bake →
``data/lessons/<id>/{lesson.json, script.bs, kernel.json, audio/}``.

Status machine: ocr → model → script → tts → ready | failed(reason).
Reasons: model_not_configured, model_error, script_error, material_not_found,
ingest_unavailable, internal_error; v0.4 adds model_auth, model_rate_limited, model_timeout and
model_unreachable (docs/V04-ARCH.md §2.7).

v0.4 (docs/V04-ARCH.md §4.3): a model with ``two_step`` (``ProviderModel``, or ``ReplayFirst`` when
the problem is not a fixture) writes the lesson in two steps with up to three repair rounds each
(``generate.write_unknown``), reporting ``LessonState.progress``; every state says who wrote the
script (``LessonState.model``). Replay and the scripted test models keep the v0.3 single request.

v0.5 (docs/V05-ARCH.md §2.6): the writing routes to the exact or the general tier; every state after
the fig step carries ``LessonState.tier``, the ready one also ``vet`` (general tier: blocks marked
已核验 / 未核验, stanzas cut) and ``dual`` (the second reading of the answer). ``meta.json`` records
``tier``, ``fallback_from`` (unsupported / fig_failed / null), ``vet`` and ``dual``.

Voicing is all or nothing (see ``voice``): sentences the engine failed on are retried after the
batch, and if any is still missing the lesson is written fully silent (``timing: "interp"``, a line
in ``lesson.warnings``) instead of mixing voiced and silent sentences. It stays ``ready``: a silent
lesson is the documented offline path (§9.3), and the voiced sentences stay in the TTS cache, so
preparing the lesson again only asks the engine for the missing ones.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from contracts import Lesson, LessonState, MaterialDetail, PrepProgress, TtsPort, TtsResult, Utt, VetCount

from ..modelport import ModelNotConfigured, ModelPort, ModelRequest, Msg
from ..providers.base import ProviderError
from ..tts.base import TtsError, TtsUnavailable
from . import generate
from .config import repo_root
from .materials import MaterialBundle, MaterialError, MaterialSource
from .toolchain import Compiled, ScriptError, Toolchain

log = logging.getLogger("tutor.prep")

SYSTEM = (
    "你是高中理科讲题老师。只输出一份板演脚本（.bs）：先是 fig 块（模型层），"
    "再是 stanza 与 qa（呈现层，含 qa _fallback）。不要输出脚本以外的任何文字。"
)
MAX_REPAIRS = 2
TTS_CONCURRENCY = 4
TTS_TIMEOUT_S = 60
TTS_RETRY_DELAYS_S = (1.0, 3.0)  # one extra pass over the failed sentences per entry
TTS_OUTAGE_AFTER = 3  # failures in a row that end a pass early (the rest waits for the next pass)
ALIAS = "D1"  # v0.1: one material per lesson
EXT = {"audio/mpeg": "mp3", "audio/wav": "wav", "audio/x-wav": "wav", "audio/ogg": "ogg"}


# ProviderError.code -> LessonState.reason (docs/V04-ARCH.md §2.7)
PROVIDER_REASON = {
    "auth": "model_auth", "forbidden": "model_auth",
    "rate_limited": "model_rate_limited", "quota": "model_rate_limited",
    "timeout": "model_timeout", "unreachable": "model_unreachable",
    "truncated": "model_truncated",
}


class PrepFailed(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass
class PrepDeps:
    model: ModelPort
    toolchain: Toolchain
    tts: TtsPort
    materials: MaterialSource
    lessons_dir: Path
    # v0.4: also write material.json (the live answerer compiles against it) and meta.json
    # (who wrote and voiced the lesson). ``default_deps`` turns it on; the v0.3 tests keep the old layout.
    package_meta: bool = False
    examples_dir: Path | None = None  # hand-written lessons shown to the model (default fixtures/scripts)


def writer_of(model: ModelPort, problem: str, hint: str | None) -> ModelPort:
    """The model that will write this problem (``ReplayFirst`` decides per problem)."""
    pick = getattr(model, "pick", None)
    return pick(problem, hint) if callable(pick) else model


def label_of(model: ModelPort) -> str:
    """``LessonState.model``: "replay" or "<connection>:<model>"."""
    label = getattr(model, "label", None)
    got = label("script") if callable(label) else None
    return got or getattr(model, "name", "unknown")


def script_request(problem: str, summary: str, hint: str | None = None) -> ModelRequest:
    head = f'<problem id="{hint}">' if hint else "<problem>"
    content = f"{head}\n{problem.strip()}\n</problem>\n<anchors>\n{summary}\n</anchors>"
    return ModelRequest(role="script", system=SYSTEM, messages=[Msg(role="user", content=content)], effort="high")


def repair_request(first: ModelRequest, script: str, diagnostics: list[str]) -> ModelRequest:
    fix = "脚本没有通过编译，请按诊断修改后重新输出完整脚本。\n<diagnostics>\n" + "\n".join(diagnostics) + "\n</diagnostics>"
    messages = [*first.messages, Msg(role="assistant", content=script), Msg(role="user", content=fix)]
    return ModelRequest(role="repair", system=first.system, messages=messages, effort="high")


def all_utts(lesson: Lesson) -> Iterator[Utt]:
    for stanza in lesson.stanzas:
        yield from stanza.utts
    for qa in lesson.qas:
        yield from qa.utts


async def write_script(model: ModelPort, toolchain: Toolchain, req: ModelRequest, bundle: MaterialBundle,
                       problem: str, on_stage: Callable[[str], None] = lambda s: None) -> tuple[str, Compiled]:
    """Ask the model for a script and compile it; on errors send the diagnostics back, at most
    MAX_REPAIRS times. The last attempt is lenient about ``check`` mismatches (rule 6)."""
    try:
        on_stage("model")
        script = await asyncio.wait_for(model.complete(req), req.timeout_s)
        for attempt in range(MAX_REPAIRS + 1):
            on_stage("script")
            try:
                return script, await asyncio.to_thread(
                    toolchain.compile, script, {ALIAS: bundle}, problem_text=problem, strict=attempt < MAX_REPAIRS
                )
            except ScriptError as e:
                if attempt == MAX_REPAIRS:
                    raise PrepFailed("script_error", f"脚本修复 {MAX_REPAIRS} 次后仍未通过编译：\n{e}") from e
                log.info("script rejected (attempt %d): %s", attempt + 1, e.diagnostics[:3])
                on_stage("model")
                script = await asyncio.wait_for(model.complete(repair_request(req, script, e.diagnostics)), req.timeout_s)
    except ModelNotConfigured as e:
        raise PrepFailed("model_not_configured", str(e)) from e
    except (asyncio.TimeoutError, OSError) as e:
        raise PrepFailed("model_error", f"模型调用失败：{e!r}") from e
    raise AssertionError("unreachable")


async def voice(lesson: Lesson, tts: TtsPort) -> tuple[dict[str, TtsResult], list[str]]:
    """Synthesize every utterance (stanzas, qa branches, fallback, fillers), 4 at a time.

    A sentence the engine failed on (an exception, or a result without audio) is tried again in up
    to ``len(TTS_RETRY_DELAYS_S)`` later passes; ``TTS_OUTAGE_AFTER`` failures in a row end a pass
    early, so an engine that is down costs a few timeouts, not one per sentence. The result is all
    or nothing: if a sentence is still missing after the retries, *no* audio is returned and the
    whole lesson is baked silent, with the reason in the returned warnings. It never fails the
    lesson. Sentences with nothing to speak (``TtsError`` that is not ``TtsUnavailable``) are left
    silent without counting as a failure."""
    utts = list(all_utts(lesson))
    voiced: dict[str, TtsResult] = {}
    unspeakable: list[str] = []
    errors: list[str] = []

    async def attempt(batch: list[Utt]) -> list[Utt]:
        sem = asyncio.Semaphore(TTS_CONCURRENCY)
        failed: list[Utt] = []
        streak = 0

        async def one(utt: Utt) -> None:
            nonlocal streak
            async with sem:
                if streak >= TTS_OUTAGE_AFTER:  # the engine looks down: leave the rest to the next pass
                    failed.append(utt)
                    return
                try:
                    res = await asyncio.wait_for(tts.synthesize(utt.say), TTS_TIMEOUT_S)
                except TtsError as e:
                    if not isinstance(e, TtsUnavailable):  # bad input: trying again cannot help
                        unspeakable.append(utt.id)
                        return
                    res, error = None, str(e)
                except Exception as e:  # network, rate limit, engine bug
                    res, error = None, f"{type(e).__name__}: {e}"
                if res is not None and res.audio:
                    voiced[utt.id] = res
                    streak = 0
                    return
                if res is None:
                    errors.append(error)
                failed.append(utt)
                streak += 1

        await asyncio.gather(*(one(u) for u in batch))
        return failed

    missing = await attempt(utts)
    passes = 0
    if tts.name != "none":  # the silent engine has nothing to retry
        for delay in TTS_RETRY_DELAYS_S:
            if not missing or (passes and not voiced):  # done, or down from the start and still down
                break
            log.warning("tts: %d/%d sentences failed (%s); retry %d in %gs",
                        len(missing), len(utts), errors[-1] if errors else "no audio", passes + 1, delay)
            await asyncio.sleep(delay)
            reset = getattr(tts, "reset", None)
            if callable(reset):  # e.g. FallbackTts: forget the cool-down so the engine is really asked
                reset()
            missing = await attempt(missing)
            passes += 1

    warnings = [f"{len(unspeakable)} 句没有可读的文字，保持无声：{' '.join(sorted(unspeakable))}"] if unspeakable else []
    if not missing:
        return voiced, warnings
    why = f"（{errors[-1]}）" if errors else ""
    if tts.name == "none":
        return {}, [*warnings, f"未配音：{len(utts)}/{len(utts)} 句无声，按字数插值时间轴"]
    if not voiced:
        return {}, [*warnings, f"配音不可用{why}：{len(utts)}/{len(utts)} 句无声，按字数插值时间轴"]
    return {}, [*warnings, (
        f"配音不完整{why}：{len(missing)}/{len(utts)} 句重试 {passes} 次后仍然失败，整节课改为无声、"
        "按字数插值时间轴（不混播有声和无声的句子）；已配好的句子留在缓存里，重新备课即可补齐"
    )]


def write_package(folder: Path, lesson: Lesson, script: str, compiled: Compiled, voiced: dict[str, TtsResult],
                  extra: dict[str, str] | None = None) -> None:
    """Write the package next to its final place, then swap it in. ``extra``: more files (v0.4
    ``material.json``, ``meta.json``) by name."""
    tmp = folder.with_name(folder.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "audio").mkdir(parents=True)
    for utt in all_utts(lesson):
        res = voiced.get(utt.id)
        utt.audio = f"audio/{utt.id}.{EXT.get(res.mime, 'mp3')}" if res else None
        if res:
            (tmp / utt.audio).write_bytes(res.audio)
    (tmp / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    (tmp / "script.bs").write_text(script, encoding="utf-8")
    kernel = {name: r.model_dump(mode="json") for name, r in compiled.kernel.items()}
    (tmp / "kernel.json").write_text(json.dumps(kernel, ensure_ascii=False), encoding="utf-8")
    for name, text in (extra or {}).items():
        (tmp / name).write_text(text, encoding="utf-8")
    shutil.rmtree(folder, ignore_errors=True)
    tmp.rename(folder)


async def prepare(
    lesson_id: str,
    deps: PrepDeps,
    *,
    text: str | None = None,
    material_id: str | None = None,
    hint: str | None = None,
    on_state: Callable[[LessonState], None] = lambda s: None,
) -> LessonState:
    """Build one lesson package. Never raises: failures come back as ``status="failed"``."""

    who: str | None = None  # LessonState.model, once the writer is known
    tier: str | None = None  # LessonState.tier, once the writing has decided (v0.5)

    def emit(status: str, progress: PrepProgress | None = None, **kw) -> LessonState:
        nonlocal tier
        tier = kw.pop("tier", tier)
        state = LessonState(id=lesson_id, status=status, progress=progress, model=who, tier=tier, **kw)
        on_state(state)
        return state

    folder = deps.lessons_dir / lesson_id
    try:
        emit("ocr")
        bundle = await deps.materials.resolve(material_id, text)
        problem = text if text and text.strip() else bundle.material.text

        writer = writer_of(deps.model, problem, hint)
        who = label_of(writer)
        prompts: dict[str, str] = {}
        written: generate.Written | None = None
        if getattr(writer, "two_step", False):
            written = await _write_unknown(writer, deps, bundle, problem, material_id, emit)
            script, compiled, prompts = written.script, written.compiled, written.prompts
        else:
            req = script_request(problem, bundle.summary, hint)
            script, compiled = await write_script(writer, deps.toolchain, req, bundle, problem, emit)
        lesson = compiled.lesson
        lesson.id = lesson_id
        vet: VetCount | None = None
        dual: str | None = None
        if written is not None:
            lesson.tier = written.tier  # type: ignore[assignment]  # prep decides the tier, the header says the same
            vet, dual = written.vet, written.dual

        emit("tts", PrepProgress(step="tts") if prompts else None)
        voiced, warnings = await voice(lesson, deps.tts)
        lesson = await asyncio.to_thread(deps.toolchain.bake, lesson, voiced)
        lesson.warnings = [*lesson.warnings, *(written.warnings if written else []), *warnings]
        extra = _meta_files(deps, bundle, who, prompts, written) if deps.package_meta else None
        await asyncio.to_thread(write_package, folder, lesson, script, compiled, voiced, extra)
        tier = lesson.tier
        return emit("ready", lesson=lesson, vet=vet, dual=dual)
    except ProviderError as e:  # docs/V04-ARCH.md §2.7: public text only, never the upstream body
        log.info("prep %s: model failed (%s)", lesson_id, e.code)
        state = emit("failed", reason=PROVIDER_REASON.get(e.code, "model_error"), message=e.public)
    except ModelNotConfigured as e:
        state = emit("failed", reason="model_not_configured", message=str(e))
    except (PrepFailed, MaterialError) as e:
        state = emit("failed", reason=e.reason, message=str(e))
    except Exception as e:  # a bug in a sibling package must not take the service down
        log.exception("prep %s crashed", lesson_id)
        state = emit("failed", reason="internal_error", message=f"{type(e).__name__}: {e}")
    if not (folder / "lesson.json").is_file():  # keep an earlier good package
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    return state


async def _write_unknown(writer: ModelPort, deps: PrepDeps, bundle: MaterialBundle, problem: str,
                         material_id: str | None, emit: Callable[..., LessonState]) -> generate.Written:
    """v0.4 two-step writing (``generate.write_unknown``) with the optional photo reading first."""
    reading = None
    resolve = getattr(writer, "resolve", None)
    if material_id and bundle.material.pages and callable(resolve) and resolve("vision") is not None:
        emit("model", PrepProgress(step="vision"))
        images = []
        for page in bundle.material.pages[:2]:
            try:
                images.append(await deps.materials.file(material_id, page.img))
            except MaterialError:
                continue
        if images:
            reading = await generate.read_photo(writer, images, bundle.material.text)
    examples = deps.examples_dir or repo_root() / "fixtures" / "scripts"
    try:
        return await generate.write_unknown(writer, deps.toolchain, bundle, problem, examples_dir=examples,
                                            emit=lambda status, progress, **kw: emit(status, progress, **kw),
                                            reading=reading)
    except generate.StepFailed as e:
        what = {"fig": "模型层（fig 块）", "script": "讲稿（stanza 和 qa）"}.get(e.step, e.step)
        raise PrepFailed("script_error", f"{what}修复 {generate.MAX_FIXES} 次后仍未通过编译：\n"
                                         + "\n".join(e.diagnostics[:20])) from e
    except asyncio.TimeoutError as e:
        raise PrepFailed("model_timeout", "模型响应超时") from e


def _meta_files(deps: PrepDeps, bundle: MaterialBundle, who: str | None, prompts: dict[str, str],
                written: generate.Written | None = None) -> dict[str, str]:
    detail = MaterialDetail(material=bundle.material, index=bundle.index, summary=bundle.summary)
    meta = {"model": who, "prompts": prompts, "tts": getattr(deps.tts, "name", None),
            "align": getattr(deps.tts, "align_name", None)}
    if written is not None:  # v0.5 (§2.6.3): never the problem text, nor the model's unsupported reason
        vet = written.vet
        meta.update({"tier": written.tier, "fallback_from": written.fallback_from,
                     "vet": None if vet is None else {**vet.model_dump(), "timeout": generate.vet_timeouts(written.compiled)},
                     "dual": written.dual, "attempts": written.attempts})
    return {"material.json": detail.model_dump_json(), "meta.json": json.dumps(meta, ensure_ascii=False)}
