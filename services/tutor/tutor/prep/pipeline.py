"""Prep pipeline (§6 as amended by §9.1): material → model → compile (kernel) → TTS → bake →
``data/lessons/<id>/{lesson.json, script.bs, kernel.json, audio/}``.

Status machine: ocr → model → script → tts → ready | failed(reason).
Reasons: model_not_configured, model_error, script_error, material_not_found,
ingest_unavailable, internal_error.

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

from contracts import Lesson, LessonState, TtsPort, TtsResult, Utt

from ..modelport import ModelNotConfigured, ModelPort, ModelRequest, Msg
from ..tts.base import TtsError, TtsUnavailable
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


def write_package(folder: Path, lesson: Lesson, script: str, compiled: Compiled, voiced: dict[str, TtsResult]) -> None:
    """Write the package next to its final place, then swap it in."""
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

    def emit(status: str, **kw) -> LessonState:
        state = LessonState(id=lesson_id, status=status, **kw)
        on_state(state)
        return state

    folder = deps.lessons_dir / lesson_id
    try:
        emit("ocr")
        bundle = await deps.materials.resolve(material_id, text)
        problem = text if text and text.strip() else bundle.material.text

        req = script_request(problem, bundle.summary, hint)
        script, compiled = await write_script(deps.model, deps.toolchain, req, bundle, problem, emit)
        lesson = compiled.lesson
        lesson.id = lesson_id

        emit("tts")
        voiced, warnings = await voice(lesson, deps.tts)
        lesson = await asyncio.to_thread(deps.toolchain.bake, lesson, voiced)
        lesson.warnings = [*lesson.warnings, *warnings]
        await asyncio.to_thread(write_package, folder, lesson, script, compiled, voiced)
        return emit("ready", lesson=lesson)
    except (PrepFailed, MaterialError) as e:
        state = emit("failed", reason=e.reason, message=str(e))
    except Exception as e:  # a bug in a sibling package must not take the service down
        log.exception("prep %s crashed", lesson_id)
        state = emit("failed", reason="internal_error", message=f"{type(e).__name__}: {e}")
    if not (folder / "lesson.json").is_file():  # keep an earlier good package
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    return state
