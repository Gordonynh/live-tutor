"""Prep pipeline (§6 as amended by §9.1): material → model → compile (kernel) → TTS → bake →
``data/lessons/<id>/{lesson.json, script.bs, kernel.json, audio/}``.

Status machine: ocr → model → script → tts → ready | failed(reason).
Reasons: model_not_configured, model_error, script_error, material_not_found,
ingest_unavailable, internal_error.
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
from .materials import MaterialBundle, MaterialError, MaterialSource
from .toolchain import Compiled, ScriptError, Toolchain

log = logging.getLogger("tutor.prep")

SYSTEM = (
    "你是高中理科讲题老师。只输出一份板演脚本（.bs）：先是 fig 块（模型层），"
    "再是 beat 与 qa（呈现层，含 qa _fallback）。不要输出脚本以外的任何文字。"
)
MAX_REPAIRS = 2
TTS_CONCURRENCY = 4
TTS_TIMEOUT_S = 60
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
    for beat in lesson.beats:
        yield from beat.utts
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
    """Synthesize every utterance (beats, qa branches, fallback, fillers), 4 at a time. A failed
    or empty result leaves that utterance silent (interpolated timeline); it never fails the lesson."""
    utts = list(all_utts(lesson))
    sem = asyncio.Semaphore(TTS_CONCURRENCY)
    voiced: dict[str, TtsResult] = {}
    errors: list[str] = []

    async def one(utt: Utt) -> None:
        async with sem:
            if errors:  # the engine is down: do not wait for one timeout per sentence
                return
            try:
                res = await asyncio.wait_for(tts.synthesize(utt.say), TTS_TIMEOUT_S)
            except Exception as e:  # network, rate limit, engine error
                errors.append(f"{type(e).__name__}: {e}")
                return
            if res.audio:
                voiced[utt.id] = res

    await asyncio.gather(*(one(u) for u in utts))
    silent = len(utts) - len(voiced)
    if not silent:
        return voiced, []
    why = f"配音不可用（{errors[0]}）" if errors else "未配音" if tts.name == "none" else "配音不可用"
    return voiced, [f"{why}：{silent}/{len(utts)} 句无声，按字数插值时间轴"]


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
