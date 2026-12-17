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

v0.6 (docs/V05-ARCH.md §3.2, §3.4, §3.5, §5.5):

* **Preparing while playing** (``PrepDeps.stream``, turned on by the REST routes): for a model-written lesson
  the reading stanza ``b0`` (``reading.py``) is compiled, voiced and pushed right after the material is
  resolved (``on_stanza(StanzaReady)``), while the model writes; ``script@v2`` is streamed and every stanza
  (with the polls written right after it) is pushed as soon as it passes compile and vet (``stream.py``). A stanza
  that cannot be repaired stops the lesson there: a fixed closing stanza is pushed (it states the kernel's answer when
  no pushed stanza said it, ``stream.closing``), the lesson is ``ready`` with
  ``prep_tail`` in its warnings and ``on_notice(Notice{code: "prep_tail"})``. Pushed stanzas never change. Their
  audio goes straight into ``<folder>/audio/`` under names tagged with the run (``<tag>-<utt id>.mp3``), so an
  earlier package in the folder keeps its own files until the new ``lesson.json`` replaces it.
* **Polls**: their sentences are voiced like the others. The audio of the ``right`` and ``reveal`` sentences (they
  state the answer and never go to a page before the judge decides) is named
  ``sha256(lesson id + utt id + a random salt of this run)[:24]``: nothing a page has leads to them.
  ``lesson.json`` on disk is the server copy (the session reads the answers from it); every exit towards a page
  trims it (``api/routes.py``).
* **Speeds** (``PrepDeps.speeds``, e.g. ``(1.25, 1.5)``): the lesson is voiced again through the engine's own speed
  parameter (``tts.at_speed``) and baked per speed into ``lesson@<x>.json`` with ``Lesson.speed``; same ids, other
  audio and times. All or nothing per speed: a speed with a missing sentence is not written (the page then hides
  it). A silent lesson gets silent speed packages.

Caching (docs/handoff/CACHE.md):

* **Lesson cache** (``lesson_key`` / ``reusable_lesson`` / ``remember_lesson``, used by ``POST /api/lessons``): a
  ready, complete lesson remembers the key it was made from (``<folder>/cache.json``): the problem (normalized text,
  or the material's file sha256), the digests of the writing prompts and the lesson_writer / vision models. The same
  key again returns that lesson without any model call; ``force`` prepares it again. v1.2 (docs/V12-ARCH.md §7): a
  lesson written with exemplar lessons is remembered under the key with its picks (``exemplars``), the picks beside it;
  a lookup recomputes that key from the stored picks (``stored_key``), never by retrieving again.
* **Model answers** (``modelport.provider``): every model request is cached by its full content, so a prep whose
  fig / scheme requests are unchanged replays them and asks the model only from the first changed step.
* **Step artifacts** (``harness.cache``, ``PrepDeps.step_cache``; harness only): the stanzas and qa branches that
  passed, keyed on what each can depend on, so a re-prep whose scheme changed in one part asks the model only from
  that stanza on (docs/PREP-HARNESS.md §7, phase 3).
* ``prepare`` records the prep's token totals (calls, uncached input, cache read / write, output, answer-cache
  hits) in ``meta.json`` (``usage``) and the log, and one row per model call (``calls``: step, unit, attempt, tokens,
  ms to the first delta and in all, result code; docs/PREP-HARNESS.md §8); counts only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

from contracts import (Lesson, LessonState, MaterialDetail, Notice, Poll, PrepProgress, Qa, Stanza, StanzaReady, TtsPort,
                       TtsResult, Utt, VetCount)

from ..modelport import ModelNotConfigured, ModelPort, ModelRequest, Msg
from ..modelport.provider import CALLS, USAGE
from ..providers.base import ProviderError
from ..tts.base import TtsError, TtsUnavailable
from . import failure, generate, reading, stream
from .causes import repair_causes
from .config import exemplar_mode, repo_root
from .materials import MaterialBundle, MaterialError, MaterialSource
from .prompts import HERE as PROMPTS_DIR
from .store import JOB_FILE
from .toolchain import Compiled, ScriptError, Toolchain
from .tts import at_speed, is_silent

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
    "truncated": "model_truncated", "not_configured": "model_not_configured",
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
    # v0.6: write a model's lesson while it plays (b0 first, then stanza by stanza; the REST routes turn it on)
    stream: bool = False
    speeds: tuple[float, ...] = ()  # v0.6: playback speeds besides 1 to voice and bake (lesson@<x>.json)
    # v0.8 (WP8-G, optional, default off): ``() -> (switch on, image port or None)``, read once per lesson after
    # ``ready``; None = no generated pictures at all (every ``pic gen`` card is marked failed).
    pictures: Callable[[], tuple[bool, object | None]] | None = None
    # docs/PREP-HARNESS.md §9: legacy | harness | harness+fallback (``Settings.prep_engine``); streamed lessons only
    engine: str = "legacy"
    # docs/PREP-HARNESS.md §7, phase 3: the harness's step artifact cache (``harness.cache.StepCache``,
    # ``<data>/cache/prep``); None = none (tests, the eval tool)
    step_cache: Any = None
    # docs/V12-ARCH.md §9.3 (WP12-5): where exemplar lessons come from (``prep.exemplars.ExemplarSource``: the app's
    # ``LibraryExemplars``, the eval's ``FolderExemplars``); used by the harness only while ``LT_PREP_EXEMPLARS`` is
    # ``stanza`` / ``all`` (read per lesson); None = no exemplars
    exemplars: Any = None


def writer_of(model: ModelPort, problem: str, hint: str | None) -> ModelPort:
    """The model that will write this problem (``ReplayFirst`` decides per problem)."""
    pick = getattr(model, "pick", None)
    return pick(problem, hint) if callable(pick) else model


def _lines(index) -> list[str]:
    from ..modelport.replay import normalize_text

    return [t for t in (normalize_text(ln.text) for b in index.blocks for ln in b.lines) if t]


def sample_bundle(writer: ModelPort, materials: Any, bundle: MaterialBundle, problem: str, hint: str | None
                  ) -> MaterialBundle:
    """V09: a material that is the very problem of a sample fixture (``same_problem``, FIX3 §1) but not laid out as
    the fixture's picture (a question cropped from a paper: other line breaks, its printed number) is replayed on the
    fixture's golden material: the hand-written script quotes the fixture's lines one by one and would not compile on
    the crop. A material whose lines are the fixture's (a photo of the sample itself) keeps its own."""
    from ..modelport import ReplayModel

    if not isinstance(writer, ReplayModel) or writer.match(problem, hint) is None:
        return bundle
    find = getattr(materials, "fixture_for_text", None)
    golden = find(problem) if callable(find) else None
    if golden is None or golden.material.id == bundle.material.id or _lines(golden.index) == _lines(bundle.index):
        return bundle
    log.info("material %s is the sample %s: replaying on the sample's material", bundle.material.id,
             golden.material.id)
    from .materials import summarize

    return MaterialBundle(golden.material, golden.index, golden.summary or summarize(golden.material, golden.index))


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
    return ModelRequest(role="repair", system=first.system, messages=messages, effort="high",
                        causes=repair_causes(diagnostics))


def all_utts(lesson: Lesson) -> Iterator[Utt]:
    """Every sentence: stanzas, qa branches and (v0.6) every group of every poll."""
    for stanza in lesson.stanzas:
        yield from stanza.utts
    for qa in lesson.qas:
        yield from qa.utts
    for poll in lesson.polls:
        for group in POLL_GROUPS:
            yield from getattr(poll, group)


POLL_GROUPS = ("ask", "hint", "right", "reveal")
SECRET_GROUPS = (".right.", ".reveal.")  # poll sentences that state the answer: salted audio names


def secret(utt_id: str) -> bool:
    return utt_id.startswith("poll.") and any(g in utt_id for g in SECRET_GROUPS)


def speed_file(speed: float) -> str:
    """The package of one playback speed, next to ``lesson.json``."""
    return f"lesson@{speed:g}.json"


@dataclass
class AudioNames:
    """Where the audio of a sentence goes (relative to the lesson folder). ``tag`` (streamed lessons): a prefix
    unique to the prep run; ``salt``: the secret of the salted names of right / reveal sentences."""

    lesson_id: str
    salt: str = field(default_factory=lambda: secrets.token_hex(16))
    tag: str | None = None

    def name(self, utt_id: str, mime: str, speed: float = 1.0) -> str:
        ext = EXT.get(mime, "mp3")
        at = "" if speed == 1 else f"@{speed:g}x"
        if secret(utt_id):
            key = hashlib.sha256(f"{self.lesson_id}\n{utt_id}{at}\n{self.salt}".encode()).hexdigest()[:24]
            return f"audio/{key}.{ext}"
        head = f"{self.tag}-" if self.tag else ""
        return f"audio/{head}{utt_id}{at}.{ext}"

    def names(self, voiced: dict[str, TtsResult], speed: float = 1.0) -> dict[str, str]:
        return {uid: self.name(uid, res.mime, speed) for uid, res in voiced.items() if res.audio}


def with_audio(lesson: Lesson, names: dict[str, str]) -> Lesson:
    """``lesson`` with every ``Utt.audio`` set from ``names`` (None for a sentence without audio)."""
    for utt in all_utts(lesson):
        utt.audio = names.get(utt.id)
    return lesson


def bake_at(toolchain: Toolchain, lesson: Lesson, voiced: dict[str, TtsResult], speed: float = 1.0) -> Lesson:
    """``Toolchain.bake``; another speed goes to ``boardscript.bake(…, speed=)`` when the toolchain does not take
    the keyword (WP6-I's bake has it; ``prep/toolchain.py`` does not pass it yet)."""
    if speed == 1:
        return toolchain.bake(lesson, voiced)
    if stream._accepts(toolchain.bake, "speed"):
        return toolchain.bake(lesson, voiced, speed=speed)  # type: ignore[call-arg]
    import boardscript

    return boardscript.bake(lesson, voiced, speed=speed)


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
        raise PrepFailed("model_error", type(e).__name__) from e
    raise AssertionError("unreachable")


async def voice(lesson: Lesson, tts: TtsPort) -> tuple[dict[str, TtsResult], list[str]]:
    return await voice_utts(list(all_utts(lesson)), tts)


async def voice_utts(utts: list[Utt], tts: TtsPort) -> tuple[dict[str, TtsResult], list[str]]:
    """Synthesize every utterance (stanzas, qa branches, fallback, fillers), 4 at a time.

    A sentence the engine failed on (an exception, or a result without audio) is tried again in up
    to ``len(TTS_RETRY_DELAYS_S)`` later passes; ``TTS_OUTAGE_AFTER`` failures in a row end a pass
    early, so an engine that is down costs a few timeouts, not one per sentence. The result is all
    or nothing: if a sentence is still missing after the retries, *no* audio is returned and the
    whole lesson is baked silent, with the reason in the returned warnings. It never fails the
    lesson. Sentences with nothing to speak (``TtsError`` that is not ``TtsUnavailable``) are left
    silent without counting as a failure. (v0.6: ``voice_utts`` voices any list of sentences the same way, a
    streamed stanza at a time.)"""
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
                  extra: dict[str, str] | None = None, *, names: AudioNames | None = None,
                  speeds: dict[float, tuple[Lesson, dict[str, TtsResult]]] | None = None) -> None:
    """Write the package next to its final place, then swap it in. ``extra``: more files (v0.4
    ``material.json``, ``meta.json``) by name. v0.6: ``names`` decides the audio file names (default: plain
    ``audio/<utt id>.mp3``; right / reveal sentences of polls are always salted); ``speeds``: the baked lesson and
    the voiced sentences of every other playback speed (``lesson@<x>.json``)."""
    names = names or AudioNames(lesson.id)
    tmp = folder.with_name(folder.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "audio").mkdir(parents=True)
    for speed, (pkg, said) in sorted({1.0: (lesson, voiced), **(speeds or {})}.items()):
        paths = names.names(said, speed)
        with_audio(pkg, paths)
        for uid, path in paths.items():
            (tmp / path).write_bytes(said[uid].audio)
        if speed != 1:
            (tmp / speed_file(speed)).write_text(pkg.model_dump_json(), encoding="utf-8")
    (tmp / "lesson.json").write_text(lesson.model_dump_json(), encoding="utf-8")
    (tmp / "script.bs").write_text(script, encoding="utf-8")
    kernel = {name: r.model_dump(mode="json") for name, r in compiled.kernel.items()}
    (tmp / "kernel.json").write_text(json.dumps(kernel, ensure_ascii=False), encoding="utf-8")
    for name, text in (extra or {}).items():
        (tmp / name).write_text(text, encoding="utf-8")
    shutil.rmtree(folder, ignore_errors=True)
    tmp.rename(folder)


# ---------------------------------------------------------------- lesson cache

LESSON_CACHE_FILE = "cache.json"
CACHE_PROMPTS = ("fig", "scheme", "script", "repair", "dual", "vision")  # what writes a lesson (not live)
HARNESS_PROMPTS = ("stanza", "qa", "analyze")  # what the prep harness adds (docs/PREP-HARNESS.md §4.2, step A)


def prompt_digests(names: tuple[str, ...] = CACHE_PROMPTS) -> dict[str, str]:
    """``{"fig@v2": sha256[:16], …}`` of the newest file of each writing prompt, read from disk (an edit without a
    new version counts too), plus ``prompts/__init__.py`` (rules, modes, cheatsheets, examples picking)."""
    out: dict[str, str] = {}
    for name in names:
        files = [(int(p.stem.rsplit(".v", 1)[1]), p) for p in PROMPTS_DIR.glob(f"{name}.v*.md")
                 if p.stem.rsplit(".v", 1)[-1].isdigit() and p.stem.rsplit(".v", 1)[0] == name]
        if files:
            v, path = max(files)
            out[f"{name}@v{v}"] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    init = PROMPTS_DIR / "__init__.py"
    if init.is_file():
        out["prompts"] = hashlib.sha256(init.read_bytes()).hexdigest()[:16]
    return out


def exemplar_basis(picks: Any) -> dict[str, Any] | None:
    """``basis["exemplars"]`` of a lesson key (docs/V12-ARCH.md §7.1) from the picks ``[[step, lesson id, script
    sha16], …]`` (fig, outline, stanza order, as ``exemplar_picks`` reads them): the newest ``exemplar.v*.md`` (id and
    sha256[:16]) and the cut, read now; None without picks. The same dict as ``exemplars.retrieve.key_basis``."""
    got = [[str(step), str(lid), str(sha)] for step, lid, sha in (picks or ())]
    if not got:
        return None
    from .exemplars import retrieve

    return {"prompt": retrieve.prompt_id(), "digest": retrieve.prompt_digest(), "cut": retrieve.CUT, "picks": got}


def exemplar_picks(record: Any) -> list[list[str]]:
    """The key picks of a meta.json ``exemplars`` record (§7.4): ``[[step, id, sha], …]`` by step (fig, outline,
    stanza), each in rank order; [] for none or a record that is not one."""
    picks = record.get("picks") if isinstance(record, dict) else None
    if not isinstance(picks, dict):
        return []
    out: list[list[str]] = []
    for step in ("fig", "outline", "stanza"):
        for p in picks.get(step) or ():
            if isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("sha"), str):
                out.append([step, p["id"], p["sha"]])
    return out


def lesson_picks(folder: Path) -> list[list[str]]:
    """The exemplar picks the package in ``folder`` was written with (its ``meta.json``); [] for none."""
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return exemplar_picks(meta.get("exemplars")) if isinstance(meta, dict) else []


def stored_picks(folder: Path) -> list[list[str]]:
    """The picks ``cache.json`` recorded with its key (``remember_lesson``); [] for none."""
    try:
        data = json.loads((folder / LESSON_CACHE_FILE).read_text(encoding="utf-8"))
        picks = data.get("exemplars", {}).get("picks") if isinstance(data, dict) else None
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(picks, list):
        return []
    return [[str(x) for x in p] for p in picks if isinstance(p, list) and len(p) == 3]


def stored_key(folder: Path, model: ModelPort, text: str | None, material_sha: str | None,
               engine: str = "legacy") -> str | None:
    """docs/V12-ARCH.md §7.2: the key of this request with the exemplar picks ``cache.json`` recorded (no retrieval:
    the library may have changed since); None when the package recorded none. Equal to the stored ``key`` exactly
    when the problem, the writing prompts (``exemplar.v*.md`` too), the models and the cut are those it was made
    from."""
    picks = stored_picks(folder)
    if not picks:
        return None
    return lesson_key(model, text=text, material_sha=material_sha, engine=engine, exemplars=picks)


def lesson_key(model: ModelPort, *, text: str | None, material_sha: str | None, engine: str = "legacy",
               exemplars: Any = None) -> str:
    """What a lesson is made from: the problem (whitespace-normalized text; for a photo or PDF the sha256 of the
    file, which also covers a material id reused for other bytes), the writing prompts and the models bound to
    lesson_writer and vision; with the prep harness also its engine and prompts (legacy keys are unchanged).
    Compiler or kernel changes are not in it: ``force`` re-prepares. v1.2 (§7.1): ``exemplars``, the picks
    ``[[step, id, sha], …]`` the lesson was written with, add ``basis["exemplars"]``; None or [] is the v1.1 key."""
    vision = getattr(getattr(model, "provider", model), "label", None)
    harness = engine != "legacy"
    basis = {"text": " ".join((text or "").split()), "material": material_sha,
             "prompts": prompt_digests(CACHE_PROMPTS + HARNESS_PROMPTS if harness else CACHE_PROMPTS),
             "writer": getattr(model, "name", None), "vision": vision("vision") if callable(vision) else None}
    if harness:
        basis["engine"] = "harness"
        from .harness import analyze  # step A runs or not, and on which task model (phase 2)

        basis["analyze"] = (analyze.task_model(model) or "writer") if analyze.enabled(model) else None
    ex = exemplar_basis(exemplars)
    if ex is not None:
        basis["exemplars"] = ex
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def complete_lesson(lesson: Lesson) -> bool:
    """A lesson worth reusing: not cut short (``prep_tail``), not silent because the voice engine failed (a
    re-prep fills the gaps from the TTS cache). A lesson silent by choice (no TTS engine) is complete."""
    return not any(w.startswith("prep_tail") or ("按字数插值时间轴" in w and not w.startswith("未配音"))
                   for w in lesson.warnings)


def reusable_lesson(folder: Path, key: str) -> bool:
    """The package in ``folder`` is a finished, complete lesson made from ``key``."""
    try:
        stored = json.loads((folder / LESSON_CACHE_FILE).read_text(encoding="utf-8")).get("key")
    except (OSError, ValueError, AttributeError):
        return False
    return stored == key and (folder / "lesson.json").is_file() and not (folder / JOB_FILE).exists()


def forget_lesson(folder: Path) -> None:
    (folder / LESSON_CACHE_FILE).unlink(missing_ok=True)


def remember_lesson(folder: Path, state: LessonState, key: str, exemplars: Any = None) -> bool:
    """After a prep run: record ``key`` when it ended ready with a complete lesson. ``exemplars``: the picks the key
    was made with (§7.2), kept next to it so a lookup recomputes the key without retrieving again."""
    if state.status != "ready":
        return False
    lesson = state.lesson
    if lesson is None:
        try:
            lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
    if not complete_lesson(lesson):
        return False
    picks = [[str(x) for x in p] for p in (exemplars or ())]
    _replace(folder / LESSON_CACHE_FILE, json.dumps({"key": key, "exemplars": {"picks": picks}} if picks else {"key": key}))
    return True


# ---------------------------------------------------------------- prepare


async def prepare(lesson_id: str, deps: PrepDeps, **kw) -> LessonState:
    """Build one lesson package (``_prepare``) and record the prep's model token totals: ``meta.json`` gets them
    as ``usage`` (written inside), the log a line. Counts only."""
    totals: dict[str, int] = {}
    token = USAGE.set(totals)
    calls_token = CALLS.set([])
    try:
        return await _prepare(lesson_id, deps, **kw)
    finally:
        USAGE.reset(token)
        CALLS.reset(calls_token)
        if totals:
            log.info("prep %s: model usage %s", lesson_id, " ".join(f"{k}={v}" for k, v in sorted(totals.items())))


async def _prepare(
    lesson_id: str,
    deps: PrepDeps,
    *,
    text: str | None = None,
    material_id: str | None = None,
    hint: str | None = None,
    on_state: Callable[[LessonState], None] = lambda s: None,
    on_stanza: Callable[[StanzaReady], None] = lambda r: None,
    on_notice: Callable[[Notice], None] = lambda n: None,
    on_lesson: Callable[[Lesson], None] = lambda lesson: None,
) -> LessonState:
    """Build one lesson package. Never raises: failures come back as ``status="failed"``.

    v0.6: ``on_stanza`` gets every ``stanza.ready`` of a lesson written while it plays (``deps.stream``; the
    lesson in it is the page copy, poll answers trimmed), ``on_notice`` the ``prep_tail`` notice. FIX6 #2:
    ``on_lesson`` gets the server copy (poll keys and right / reveal sentences included) of everything pushed so far,
    just before each ``stanza.ready``, for the session; it never goes to a page."""

    who: str | None = None  # LessonState.model, once the writer is known
    tier: str | None = None  # LessonState.tier, once the writing has decided (v0.5)
    last_step: str = "script"  # the step a failure is reported under (its debug detail rides on PrepProgress)
    problem = text or ""

    def emit(status: str, progress: PrepProgress | None = None, **kw) -> LessonState:
        nonlocal tier, last_step
        tier = kw.pop("tier", tier)
        if progress is not None:
            last_step = progress.step
        state = LessonState(id=lesson_id, status=status, progress=progress, model=who, tier=tier, **kw)
        on_state(state)
        return state

    def failed(reason: str, raw: str) -> LessonState:
        """A short sentence for the student (prep/failure.py); the masked diagnostics for the debug view only."""
        log.info("prep %s failed: %s %s", lesson_id, reason, failure.log_causes(raw) or "")
        detail = failure.debug_detail(raw, problem)
        progress = PrepProgress(step=last_step, detail=detail) if detail else None  # type: ignore[arg-type]
        return emit("failed", progress, reason=reason, message=failure.student_message(reason, raw))

    folder = deps.lessons_dir / lesson_id
    publisher: _Publisher | None = None
    try:
        emit("ocr")
        bundle = await deps.materials.resolve(material_id, text)
        problem = text if text and text.strip() else bundle.material.text  # (also masks the failure's detail)

        writer = writer_of(deps.model, problem, hint)
        if material_id:
            bundle = sample_bundle(writer, deps.materials, bundle, problem, hint)
        who = label_of(writer)
        if deps.stream and getattr(writer, "two_step", False):
            publisher = _Publisher(lesson_id, deps, bundle, problem, folder, on_stanza, on_lesson)
            state = await _prepare_streamed(publisher, writer, material_id, emit, on_notice)
            tier = state.tier
            return state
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
        raw = lesson
        voiced, warnings = await voice(lesson, deps.tts)
        lesson = await asyncio.to_thread(deps.toolchain.bake, lesson, voiced)
        lesson.warnings = [*lesson.warnings, *(written.warnings if written else []), *warnings]
        extra = _meta_files(deps, bundle, who, prompts, written) if deps.package_meta else None
        if extra is not None and written is not None and written.scheme is not None:  # lesson text, like card.json
            extra["scheme.json"] = written.scheme.model_dump_json(exclude_none=True)  # (never in meta or logs)
        names = AudioNames(lesson_id)
        await asyncio.to_thread(write_package, folder, lesson, script, compiled, voiced, extra, names=names)
        tier = lesson.tier
        ready = emit("ready", lesson=lesson, vet=vet, dual=dual)
        # v0.6 integration: the speed packages are voiced after `ready`, so they never delay the first playback
        # (an online engine voices the lesson twice more); LessonState.speeds names them once they are there
        await _add_speeds(deps, folder, names, raw, lesson, bool(voiced))
        await _pictures(deps, folder, lesson)
        return ready
    except ProviderError as e:  # docs/V04-ARCH.md §2.7: public text only, never the upstream body
        log.info("prep %s: model failed (%s)", lesson_id, e.code)
        state = failed(PROVIDER_REASON.get(e.code, "model_error"), e.public)
    except ModelNotConfigured as e:
        state = failed("model_not_configured", str(e))
    except (PrepFailed, MaterialError) as e:
        state = failed(e.reason, str(e))
    except Exception as e:  # a bug in a sibling package must not take the service down
        log.exception("prep %s crashed", lesson_id)
        state = failed("internal_error", type(e).__name__)
    finally:
        if publisher is not None:
            await publisher.close()
    # a streamed run that failed leaves its tagged audio (a page may still be playing the stanzas it pushed); they
    # never collide with an earlier package's files, and the next good run of this lesson removes them
    if not (folder / "lesson.json").is_file():  # keep an earlier good package
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    return state


async def _speeds(deps: PrepDeps, raw: Lesson, baked: Lesson, voiced: bool,
                  utts: list[Utt] | None = None) -> dict[float, tuple[Lesson, dict[str, TtsResult]]]:
    """The other playback speeds of a lesson (``deps.speeds``): ``raw`` (unbaked) voiced through ``at_speed`` and
    baked at that speed, warnings as the 1x lesson's. A voiced lesson gets a speed only when every sentence was
    voiced again; a silent one gets silent packages."""
    out: dict[float, tuple[Lesson, dict[str, TtsResult]]] = {}
    for speed in deps.speeds:
        said: dict[str, TtsResult] = {}
        if voiced and not is_silent(deps.tts):
            engine = at_speed(deps.tts, speed)
            if engine is None:
                log.info("tts: the engine has no speed %g", speed)
                continue
            said, missing = await _voice_all(list(utts or all_utts(raw)), engine)
            if missing:
                log.warning("tts: speed %g left out (%d sentences missing)", speed, missing)
                continue
        pkg = await asyncio.to_thread(bake_at, deps.toolchain, raw, said, speed)
        pkg.warnings = list(baked.warnings)
        out[speed] = (pkg, said)
    return out


async def _add_speeds(deps: PrepDeps, folder: Path, names: AudioNames, raw: Lesson, baked: Lesson, voiced: bool) -> None:
    """The speed packages of a lesson that is already ``ready``: voiced, baked and written next to ``lesson.json``
    (audio first, each ``lesson@<x>.json`` last and atomically). Never fails the lesson: a problem only leaves
    that speed out."""
    if not deps.speeds:
        return
    try:
        speeds = await _speeds(deps, raw, baked, voiced)
        await asyncio.to_thread(write_speeds, folder, names, speeds)
    except Exception:  # noqa: BLE001 - the lesson is ready and stays so
        log.exception("speed packages of %s failed", baked.id)


def write_speeds(folder: Path, names: AudioNames, speeds: dict[float, tuple[Lesson, dict[str, TtsResult]]]) -> None:
    """Write speed packages into a finished lesson folder."""
    (folder / "audio").mkdir(parents=True, exist_ok=True)
    for speed, (pkg, said) in sorted(speeds.items()):
        paths = names.names(said, speed)
        with_audio(pkg, paths)
        for uid, path in paths.items():
            (folder / path).write_bytes(said[uid].audio)
        _replace(folder / speed_file(speed), pkg.model_dump_json())


async def _voice_all(utts: list[Utt], tts: TtsPort) -> tuple[dict[str, TtsResult], int]:
    """``voice_utts`` and how many sentences that have something to say are still missing."""
    voiced, _ = await voice_utts(utts, tts)  # all or nothing: {} when a sentence is still missing
    return voiced, sum(1 for u in utts if any(ch.isalnum() for ch in u.say) and u.id not in voiced)


# ---------------------------------------------------------------- v0.6: preparing while playing


class _Publisher:
    """The pipeline side of a streamed lesson: voices, bakes and pushes each stanza (``stanza.ready``), keeps what
    was pushed exactly as it was, writes the audio into the lesson folder as it comes and the package at the end.
    Pushes are made one after the other, in order, by a chain of tasks: the next stanza is compiled while the one
    before it is being voiced."""

    def __init__(self, lesson_id: str, deps: PrepDeps, bundle: MaterialBundle, problem: str, folder: Path,
                 on_stanza: Callable[[StanzaReady], None],
                 on_lesson: Callable[[Lesson], None] = lambda lesson: None) -> None:
        self.lesson_id, self.deps, self.bundle, self.problem, self.folder = lesson_id, deps, bundle, problem, folder
        self.on_stanza = on_stanza
        self.on_lesson = on_lesson  # FIX6 #2: the server copy, for the session (never a page)
        self.names = AudioNames(lesson_id, tag=secrets.token_hex(3))
        self.raw: list[Stanza] = []  # unbaked, as compiled (speed packages are baked from these)
        self.stanzas: list[Stanza] = []  # baked, as pushed
        self.raw_polls: list[Poll] = []
        self.polls: list[Poll] = []
        self.raw_qas: list[Qa] = []
        self.qas: list[Qa] = []
        self.voiced: dict[str, TtsResult] = {}
        self.said: dict[str, str] = {}  # utt id -> the text its audio says (a final qa may reuse a temporary id)
        self.written: list[str] = []  # audio files of this run
        self.base: Lesson | None = None  # materials, figs, title, tier, aim of the latest compile
        self.warnings: list[str] = []
        self.silent = is_silent(deps.tts)  # the engine failed once: the rest of the lesson is silent
        self.pushed: list[str] = []
        self._chain: asyncio.Future | None = None
        self.first_push_at: float | None = None  # loop time of the first push (measured by the tests)

    # ------------------------------------------------------------ ordering

    def enqueue(self, job: Callable[[], Awaitable[None]]) -> None:
        prev = self._chain

        async def run() -> None:
            if prev is not None:
                await prev
            await job()

        self._chain = asyncio.ensure_future(run())

    async def drain(self) -> None:
        """Wait for every push enqueued so far (raises what a push raised)."""
        if self._chain is not None:
            await self._chain

    async def close(self) -> None:
        if self._chain is not None and not self._chain.done():
            self._chain.cancel()
            await asyncio.gather(self._chain, return_exceptions=True)

    # ------------------------------------------------------------ units

    def reading(self) -> None:
        """Compile, voice and push b0 (in the background: the model is asked meanwhile)."""
        src = reading.reading_script(self.bundle)
        if src is None:
            return

        async def push() -> None:
            try:
                compiled = await asyncio.to_thread(self.deps.toolchain.compile, src, {ALIAS: self.bundle},
                                                   problem_text=self.problem, strict=True)
            except Exception as e:  # noqa: BLE001 - no reading stanza: the lesson starts with b1
                log.info("b0 left out (%s)", type(e).__name__)
                return
            await self._push(compiled.lesson, reading.STANZA, base=False)

        self.enqueue(push)

    async def unit(self, lesson: Lesson, sid: str) -> None:
        """``stream.OnUnit``: a stanza (and its polls) passed; voice and push it after the ones before it."""
        self.enqueue(lambda: self._push(lesson, sid))

    def closing(self, say: str = stream.CLOSING) -> None:
        """prep_tail: the fixed closing stanza (no model text in it, nothing to check); ``say`` is ``stream.closing``'s
        sentence (the kernel's answer when no pushed stanza said it)."""
        utt = Utt(id=f"{stream.CLOSING_ID}.u1", say=say, audio=None, dur=0, timing="interp", times=[], ops=[])
        stanza = Stanza(id=stream.CLOSING_ID, title="收尾", utts=[utt])
        base = (self.base or Lesson(v=1, id=self.lesson_id, title="讲题", column_w=560, warnings=[], materials={},
                                    figs={}, stanzas=[], qas=[]))
        lesson = base.model_copy(update={"stanzas": [stanza], "polls": [], "qas": []})
        self.enqueue(lambda: self._push(lesson, stream.CLOSING_ID, base=False))

    async def _say(self, utts: list[Utt]) -> None:
        """Voice ``utts`` into the folder. The first stanza the engine fails on (after its retries) and every one
        after it stay silent: a stanza already played keeps its sound, so this is the one place a lesson may mix
        voiced and silent stanzas."""
        todo = [u for u in utts if self.said.get(u.id) != u.say]
        if self.silent or not todo:
            return
        said, missing = await _voice_all(todo, self.deps.tts)
        if missing:
            self.silent = True
            self.warnings.append(f"配音中途失败：从这里起 {missing} 句以后的句子无声，按字数插值时间轴")
            return
        paths = self.names.names(said)
        (self.folder / "audio").mkdir(parents=True, exist_ok=True)

        def write() -> None:
            for uid, path in paths.items():
                (self.folder / path).write_bytes(said[uid].audio)

        await asyncio.to_thread(write)
        self.written += list(paths.values())
        self.voiced.update(said)
        self.said.update({u.id: u.say for u in todo if u.id in said})

    def _bake(self, lesson: Lesson) -> Lesson:
        baked = self.deps.toolchain.bake(lesson, {u.id: self.voiced[u.id] for u in all_utts(lesson) if u.id in self.voiced})
        return with_audio(baked, self.names.names(self.voiced))

    async def _push(self, compiled: Lesson, sid: str, base: bool = True) -> None:
        stanza = next(st for st in compiled.stanzas if st.id == sid)
        polls = [p for p in compiled.polls if p.after == sid]
        if base:
            self.base = compiled
        temp = not self.raw_qas
        qas = list(compiled.qas) if temp else []
        utts = [*stanza.utts, *(u for p in polls for g in POLL_GROUPS for u in getattr(p, g)),
                *(u for q in qas for u in q.utts)]
        await self._say(utts)
        one = compiled.model_copy(update={"stanzas": [stanza], "polls": polls, "qas": qas})
        baked = await asyncio.to_thread(self._bake, one)
        self.raw.append(stanza)
        self.stanzas.append(baked.stanzas[0])
        self.raw_polls += polls
        self.polls += baked.polls
        if temp:
            self.raw_qas, self.qas = qas, list(baked.qas)
        self.pushed.append(sid)
        if self.first_push_at is None:
            self.first_push_at = asyncio.get_running_loop().time()
        server = self.lesson()
        try:
            self.on_lesson(server)
        except Exception:  # noqa: BLE001 - the session's copy is a convenience; the push goes on
            log.exception("on_lesson failed")
        self.on_stanza(StanzaReady(stanza=sid, lesson=_page(server)))

    def lesson(self, qas: list[Qa] | None = None, warnings: list[str] | None = None) -> Lesson:
        """Everything pushed so far as one lesson (server copy)."""
        base = self.base
        head = dict(title=base.title, figs=base.figs, tier=base.tier, aim=base.aim) if base else dict(title="讲题", figs={})
        return Lesson(v=1, id=self.lesson_id, column_w=560, materials={ALIAS: self.bundle.material}
                      if base is None else base.materials, stanzas=self.stanzas, polls=self.polls,
                      qas=self.qas if qas is None else qas, warnings=list(self.warnings if warnings is None else warnings),
                      **head)

    def raw_lesson(self, qas: list[Qa], warnings: list[str]) -> Lesson:
        return self.lesson(qas, warnings).model_copy(update={"stanzas": self.raw, "polls": self.raw_polls})


def _page(lesson: Lesson) -> Lesson:
    """The copy a page may see: no poll answers, no right / reveal sentences (``boardscript.poll.trim_answers``)."""
    if not lesson.polls:
        return lesson
    from boardscript.poll import trim_answers

    return trim_answers(lesson)


async def _prepare_streamed(pub: _Publisher, writer: ModelPort, material_id: str | None,
                            emit: Callable[..., LessonState], on_notice: Callable[[Notice], None]) -> LessonState:
    """A model-written lesson, prepared while it plays (see the module docstring)."""
    deps, bundle, problem = pub.deps, pub.bundle, pub.problem
    pub.reading()
    photo = await _photo_reading(writer, deps, bundle, material_id, emit)
    examples = deps.examples_dir or repo_root() / "fixtures" / "scripts"
    engine = "harness" if deps.engine.startswith("harness") else "legacy"
    handed: list[str] = []  # stanzas handed to the publisher (harness+fallback: only before the first one)

    async def on_unit(lesson: Lesson, sid: str) -> None:
        handed.append(sid)
        await pub.unit(lesson, sid)

    def legacy() -> Awaitable[stream.Outcome]:
        return stream.write_streamed(writer, deps.toolchain, bundle, problem, examples_dir=examples,
                                     emit=lambda status, progress, **kw: emit(status, progress, **kw),
                                     on_unit=on_unit, reading=photo)

    try:
        if engine == "harness":
            from .harness import write_harnessed

            mode = exemplar_mode()  # docs/V12-ARCH.md §0 decision 8: off (the default) retrieves nothing
            try:
                outcome = await write_harnessed(writer, deps.toolchain, bundle, problem, examples_dir=examples,
                                                emit=lambda status, progress, **kw: emit(status, progress, **kw),
                                                on_unit=on_unit, reading=photo, step_cache=deps.step_cache,
                                                exemplars=deps.exemplars if mode != "off" else None,
                                                exemplar_mode=mode, lesson_id=pub.lesson_id)
            except (generate.StepFailed, asyncio.TimeoutError, ModelNotConfigured, ProviderError, PrepFailed):
                raise
            except Exception:  # a bug in the harness, not a check that failed (docs/PREP-HARNESS.md §6)
                if deps.engine != "harness+fallback" or handed:
                    raise
                log.exception("prep harness crashed before its first stanza; writing with the legacy engine")
                engine = "legacy"
                outcome = await legacy()
        else:
            outcome = await legacy()
    except generate.StepFailed as e:
        what = {"fig": "模型层（fig 块）", "script": "讲稿（stanza 和 qa）"}.get(e.step, e.step)
        safe = [d for d in e.diagnostics if not ("poll" in d or "[规则P" in d)]
        raise PrepFailed("script_error", f"{what}修复 {generate.MAX_FIXES} 次后仍未通过编译：\n"
                                         + "\n".join(safe[:20])) from e
    except asyncio.TimeoutError as e:
        raise PrepFailed("model_timeout", "") from e
    try:
        written = outcome.written
        final = written.compiled.lesson
        if not outcome.streamed:  # written in one piece: push all its stanzas now (after b0)
            for st in final.stanzas:
                await pub.unit(final, st.id)
        closing_answer = None
        if outcome.stopped is not None:
            say, closing_answer = stream.closing(written)
            pub.closing(say)
            if closing_answer is not None:
                pub.warnings.append(f"prep_tail: 收尾句说出了内核算出的答案（{closing_answer}）")
            on_notice(Notice(t="notice", code="prep_tail", text="这节课只备到这里：后面的步骤没能通过检查，先讲到这里"))
        emit("tts", PrepProgress(step="tts"), tier=written.tier)
        await pub.drain()

        # the qa branches of the whole-lesson compile (voiced and baked now), around the stanzas and polls as pushed
        qas = list(final.qas)
        await pub._say([u for q in qas for u in q.utts])
        pub.base = final if pub.base is None else pub.base.model_copy(update={"figs": final.figs, "title": final.title,
                                                                              "tier": final.tier, "aim": final.aim})
        raw_qa_lesson = final.model_copy(update={"stanzas": [], "polls": []})
        baked_qas = list((await asyncio.to_thread(pub._bake, raw_qa_lesson)).qas)
        warnings = [*final.warnings, *written.warnings, *pub.warnings]
        lesson = pub.lesson(baked_qas, warnings)
        lesson.tier = written.tier  # type: ignore[assignment]
        raw = pub.raw_lesson(qas, warnings)
        raw.tier = written.tier  # type: ignore[assignment]

        if outcome.review is not None:  # step F's remarks (record-only), collected once the lesson is written
            await outcome.review.finish()
            if outcome.harness is not None:
                outcome.harness["review"] = outcome.review.summary()  # counts and kinds only
        vet = generate.vet_count(Compiled(lesson), written.cut) if written.tier == "general" else None
        extra = _meta_files(deps, bundle, label_of(writer), written.prompts, written) if deps.package_meta else {}
        if extra:
            meta = json.loads(extra["meta.json"])
            if vet is not None:  # the counts of the lesson as played
                meta["vet"] = {**vet.model_dump(), "timeout": generate.vet_timeouts(Compiled(lesson))}
            meta["stream"] = {"stanzas": pub.pushed, "stopped": outcome.stopped, "polls_dropped": outcome.dropped}
            if closing_answer is not None:
                meta["stream"]["closing_answer"] = closing_answer
            meta["engine"] = engine  # docs/PREP-HARNESS.md §9 (legacy also when harness+fallback fell back)
            if outcome.harness is not None:
                meta["harness"] = outcome.harness
            if engine == "harness" and outcome.exemplars is not None:  # §7.4: ids, numbers and state only
                meta["exemplars"] = outcome.exemplars
            extra["meta.json"] = json.dumps(meta, ensure_ascii=False)
            if outcome.card is not None:  # step A's card (quotes the problem, like material.json; never in meta or logs)
                extra["card.json"] = outcome.card.model_dump_json(exclude_none=True)
            if outcome.review is not None and (remarks := outcome.review.file()) is not None:
                extra["review.json"] = remarks  # step F's remarks: lesson text, like card.json (never meta or logs)
            if written.scheme is not None:  # the lesson's scheme: lesson text, like card.json (never meta or logs)
                extra["scheme.json"] = written.scheme.model_dump_json(exclude_none=True)
        await asyncio.to_thread(_write_streamed, pub, lesson, written.script, written.compiled, extra, {})
        ready = emit("ready", lesson=lesson, vet=vet, dual=written.dual, tier=written.tier)
        # a lesson that went silent half way gets no speed package (it would not sound like the lesson); the packages
        # come after `ready` (see `_add_speeds`)
        if not (pub.voiced and pub.silent):
            await _add_speeds(deps, pub.folder, pub.names, raw, lesson, bool(pub.voiced))
        await _pictures(deps, pub.folder, lesson)
        return ready
    finally:
        if outcome.review is not None:
            outcome.review.cancel()


async def _pictures(deps: PrepDeps, folder: Path, lesson: Lesson) -> None:
    """v0.8 (WP8-G): generate the lesson's ``pic gen`` pictures after ``ready`` (one at a time, 15 s each, never
    failing the lesson) and write their states into every package of the lesson. A page that already has the lesson
    sees them the next time it loads ``lesson.json`` (no message tells it; docs/handoff/V08.md gaps)."""
    from . import pictures as pics

    if not any(True for _ in pics.gen_ops(lesson)):
        return
    try:
        on, port = deps.pictures() if deps.pictures is not None else (False, None)
        report = await pics.make_pictures(lesson, folder, port, on=on)  # type: ignore[arg-type]
        await asyncio.to_thread(pics.patch_package, folder, report.states)
        log.info("prep pictures: %s", pics.summary(report.results))
    except Exception:  # noqa: BLE001 - a picture never fails the lesson
        log.exception("prep pictures failed")


def _write_streamed(pub: _Publisher, lesson: Lesson, script: str, compiled: Compiled, extra: dict[str, str],
                    speeds: dict[float, tuple[Lesson, dict[str, TtsResult]]]) -> None:
    """The package of a streamed lesson, in place (its audio is already there): the speed packages and their audio,
    then ``lesson.json`` last and atomically; audio files no package refers to any more are removed."""
    folder = pub.folder
    (folder / "audio").mkdir(parents=True, exist_ok=True)
    keep = {u.audio for u in all_utts(lesson) if u.audio}
    for speed, (pkg, said) in speeds.items():
        paths = pub.names.names(said, speed)
        with_audio(pkg, paths)
        for uid, path in paths.items():
            (folder / path).write_bytes(said[uid].audio)
        keep |= set(paths.values())
        _replace(folder / speed_file(speed), pkg.model_dump_json())
    for stale in folder.glob("lesson@*.json"):
        if stale.name not in {speed_file(s) for s in speeds}:
            stale.unlink(missing_ok=True)
    _replace(folder / "script.bs", script)
    kernel = {name: r.model_dump(mode="json") for name, r in compiled.kernel.items()}
    _replace(folder / "kernel.json", json.dumps(kernel, ensure_ascii=False))
    for name, body in extra.items():
        _replace(folder / name, body)
    _replace(folder / "lesson.json", lesson.model_dump_json())
    (folder / "state.json").unlink(missing_ok=True)
    for f in (folder / "audio").iterdir():
        if f"audio/{f.name}" not in keep:
            f.unlink(missing_ok=True)
    pub.written.clear()  # the package owns them now


def _replace(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


async def _photo_reading(writer: ModelPort, deps: PrepDeps, bundle: MaterialBundle, material_id: str | None,
                         emit: Callable[..., LessonState]) -> str | None:
    """The optional photo reading (``vision`` role) before the writing."""
    resolve = getattr(writer, "resolve", None)
    if not (material_id and bundle.material.pages and callable(resolve) and resolve("vision") is not None):
        return None
    emit("model", PrepProgress(step="vision"))
    images = []
    for page in bundle.material.pages[:2]:
        try:
            images.append(await deps.materials.file(material_id, page.img))
        except MaterialError:
            continue
    return await generate.read_photo(writer, images, bundle.material.text) if images else None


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
        raise PrepFailed("model_timeout", "") from e


def _meta_files(deps: PrepDeps, bundle: MaterialBundle, who: str | None, prompts: dict[str, str],
                written: generate.Written | None = None) -> dict[str, str]:
    detail = MaterialDetail(material=bundle.material, index=bundle.index, summary=bundle.summary)
    meta = {"model": who, "prompts": prompts, "tts": getattr(deps.tts, "name", None),
            "align": getattr(deps.tts, "align_name", None)}
    usage = USAGE.get()
    if usage:  # token counts of this prep's model calls so far (the writing is done by now)
        meta["usage"] = dict(usage)
    calls = CALLS.get()
    if calls:  # docs/PREP-HARNESS.md §8: one row per model call (step, unit, tokens, times, result; never text)
        meta["calls"] = [dict(r) for r in calls]
    if written is not None:  # v0.5 (§2.6.3): never the problem text, nor the model's unsupported reason
        vet = written.vet
        meta.update({"tier": written.tier, "fallback_from": written.fallback_from,
                     "vet": None if vet is None else {**vet.model_dump(), "timeout": generate.vet_timeouts(written.compiled)},
                     "dual": written.dual, "attempts": written.attempts})
        cross = generate.cross_stanza(written)  # docs/PREP-HARNESS.md §9 phase 4: recorded only
        if cross:
            meta["teaching"] = cross
            if cross["cross_repeat"]:
                log.info("prep: %d cross-stanza repeat(s) recorded", cross["cross_repeat"])
    return {"material.json": detail.model_dump_json(), "meta.json": json.dumps(meta, ensure_ascii=False)}
