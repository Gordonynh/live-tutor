"""Answering a question no qa branch matched, with the ``answerer`` model (docs/V04-ARCH.md §4.2).

    prompt live@v1 (problem, kernel facts, entities, the interrupted stanza, the board, last turns)
      → stream → per sentence: sanitize → splice into the lesson script as `qa live<turn>` and
        compile the whole script (every compiler rule) → number check → TTS → bake → yield
      any failure → stop; the lesson's `_fallback` is played (after the sentences already sent)

The model's text never reaches the student on its own: it has to be lines of the presentation
layer (a sentence ``> …`` and actions ``@n pulse|mark|show|jot|meas|grid …``), and the compiler
checks them against the lesson exactly as it checks a hand-written qa branch: entities exist,
relations hold, numbers come from the problem or a kernel slot. Rule 2's Chinese-numeral scan is
a warning in lessons; here a warning on a spliced line is a failure. Before the compiler, every
sentence passes the stricter live rules of ``live.strict`` (FIX4 #4): no bare number at all, even
one of the problem text, and no relation word without a ``{?F.x}`` slot. Nothing of the question
or the answer is logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from contracts import AnchorIndex, KernelResult, Lesson, Material, MaterialDetail, TtsPort, Utt

from ..prep.materials import MaterialBundle, MaterialSource, text_material
from ..prep.prompts import RULES, cheatsheet, prompt
from ..prep.toolchain import ScriptError, Toolchain
from ..providers.base import ChatMsg, ChatRequest, ProviderError, ResolvedRole
from . import strict
from .board import ScriptView, Sentence, entity_list, facts_table, kernel_results

log = logging.getLogger("tutor.live")

ALIAS = "D1"
MAX_SENTENCES = 3  # a qa branch has 1–3 sentences (MVP-ARCH §9.2)
MAX_SAY_CHARS = 120
FIRST_LINE_S = 20.0  # no line from the model by then: fallback
TOTAL_S = 45.0
TTS_S = 15.0
# Output budget of a live answer, thinking included (FIX4 #2): three short sentences are ~400 tokens,
# and a model that thinks before writing (Opus 5.5 even at effort low) needs room for that first.
LIVE_MAX_TOKENS = 4096
QA_VERBS = ("pulse", "mark", "show", "jot", "meas", "grid")
_SAY = re.compile(r"^>\s?(.*\S)\s*$")
_ACT = re.compile(r"^@(\d+)\s+(" + "|".join(QA_VERBS) + r")\b.*$")
_FENCE = re.compile(r"^\s*```")
_DIAG_LINE = re.compile(r"^第(\d+)行")
_PAYLOAD_VERBS = ("jot", "meas")  # actions that write text on the board
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
MAX_QUESTION_CHARS = 300


def as_data(text: str, limit: int = MAX_QUESTION_CHARS) -> str:
    """Student words for the prompt (FIX4 #14): no tags (``<``/``>`` become full-width, so a
    question cannot close ``<question>`` or open a tag of its own), no control or direction
    characters, no ``!fallback`` / ``>`` / ``@n`` line starts, at most ``limit`` characters."""
    text = _CONTROL.sub("", text).replace("<", "＜").replace(">", "＞").strip()
    text = " ".join(line.strip().lstrip("!@") for line in text.splitlines() if line.strip())
    return text[:limit]
_NEXT = object()  # stream marker: a line starting with ">" has begun
_COMPILE = threading.Lock()  # one compile at a time: the warm-up and a first answer share the kernel's work


class Fallback(Exception):
    """Stop the model answer; ``reason`` is a short code for the log (never question text)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- the lesson package


@dataclass
class Package:
    script: str
    view: ScriptView
    results: dict[str, KernelResult]
    bundle: MaterialBundle
    problem: str


def _golden_dir() -> Path:
    from ..prep.config import repo_root

    return repo_root() / "fixtures" / "golden"


def load_package(lesson: Lesson, folder: Path | None) -> Package | None:
    """``script.bs``, ``kernel.json`` and ``material.json`` of a package. A package written before
    v0.4 has no ``material.json``: the material comes from the lesson (its anchors from the golden
    fixtures or, for typed text, from the text itself; else none, and material actions are dropped)."""
    if folder is None or not (folder / "script.bs").is_file():
        return None
    script = (folder / "script.bs").read_text(encoding="utf-8")
    results: dict[str, KernelResult] = {}
    if (folder / "kernel.json").is_file():
        results = kernel_results(json.loads((folder / "kernel.json").read_text(encoding="utf-8")))
    bundle: MaterialBundle | None = None
    if (folder / "material.json").is_file():
        d = MaterialDetail.model_validate_json((folder / "material.json").read_text(encoding="utf-8"))
        bundle = MaterialBundle(d.material, d.index, d.summary)
    else:
        material: Material | None = lesson.materials.get(ALIAS)
        if material is not None:
            if material.kind == "text":
                bundle = text_material(material.text)
            else:
                d = MaterialSource("", _golden_dir()).fixture(material.id)
                bundle = MaterialBundle(material, d.index if d else None, d.summary if d else "")  # type: ignore[arg-type]
    if bundle is None:
        empty = AnchorIndex(material="none", sha256="", pages=[], blocks=[])
        bundle = MaterialBundle(Material(id="none", kind="text", pages=[], text=""), empty, "")
    return Package(script, ScriptView.parse(script), results, bundle, bundle.material.text)


@cache
def shared_toolchain() -> Toolchain:
    """One compiler + memoizing kernel for every live session of the process."""
    from ..prep.toolchain import load_toolchain

    return load_toolchain(memo=True)


# ---------------------------------------------------------------- sanitizing


def classify(line: str) -> str:
    """``say`` | ``act`` | ``fallback`` | ``skip`` (blank, code fence) | ``bad`` (anything else)."""
    s = line.strip()
    if not s or _FENCE.match(s):
        return "skip"
    if s == "!fallback":
        return "fallback"
    if _SAY.match(s):
        return "say"
    if _ACT.match(s):
        return "act"
    return "bad"


def splice(script: str, turn: int, sentences: Sequence[Sentence]) -> tuple[str, list[tuple[int, list[int]]]]:
    """The lesson script with ``qa live<turn>`` appended; for each sentence its say line number and
    its action line numbers (1-based, in the spliced text)."""
    base = script.rstrip("\n").splitlines()
    lines = [*base, "", f"qa live{turn} 现场回答"]
    where: list[tuple[int, list[int]]] = []
    for sent in sentences:
        lines.append(sent.say)
        say_no = len(lines)
        acts = []
        for act in sent.actions:
            lines.append(act)
            acts.append(len(lines))
        where.append((say_no, acts))
    return "\n".join(lines) + "\n", where


def _diag_lines(diags: Sequence[str]) -> list[int]:
    out = []
    for d in diags:
        m = _DIAG_LINE.match(d)
        out.append(int(m.group(1)) if m else 0)
    return out


# ---------------------------------------------------------------- the answerer


class LiveAnswerer:
    """One session's model answers. ``package`` is loaded once (lazily, thread-safe)."""

    def __init__(self, lesson: Lesson, folder: Path | None, *, toolchain: Callable[[], Toolchain] = shared_toolchain):
        self.lesson = lesson
        self.folder = folder
        self._toolchain = toolchain
        self._pkg: Package | None = None
        self._loaded = False
        self._lock = threading.Lock()
        self.said: list[str] = []  # what each live turn ended up saying (session memory only)

    def package(self) -> Package | None:
        with self._lock:
            if not self._loaded:
                try:
                    self._pkg = load_package(self.lesson, self.folder)
                except Exception:  # noqa: BLE001 - a broken package means fallbacks, not a dead session
                    log.exception("live: cannot read the lesson package")
                    self._pkg = None
                self._loaded = True
            return self._pkg

    def warm(self) -> None:
        """Read the package and compile the lesson once, so the first answer does not pay for the
        kernel (run in a worker thread when the session starts)."""
        pkg = self.package()
        if pkg is None:
            return
        try:
            with _COMPILE:
                self._toolchain().compile(pkg.script, {ALIAS: pkg.bundle}, problem_text=pkg.problem, strict=False)
        except Exception as e:  # noqa: BLE001
            log.info("live: warm-up compile failed (%s)", type(e).__name__)

    # ------------------------------------------------------------ prompt

    def request(self, r: ResolvedRole, question: str, ctx: Any, history: Sequence[tuple[str, str | None]],
                live_id: str) -> ChatRequest:
        pkg = self.package()
        assert pkg is not None
        p = prompt("live")
        figs = "\n\n".join(pkg.view.figs.values()) or "（没有图）"
        system = p.render(cheatsheet=cheatsheet("present"), rules=RULES, problem=pkg.problem.strip() or "（无）",
                          figs=figs, facts=facts_table(pkg.results), entities=entity_list(pkg.results))
        stanza, utt = getattr(ctx, "stanza", None), getattr(ctx, "utt", None)
        board = pkg.view.board(stanza, utt)
        turns = []
        live_n = 0
        for q, qa in history:
            if qa == live_id:
                said = self.said[live_n] if live_n < len(self.said) else ""
                live_n += 1
            else:
                said = pkg.view.said(qa) if qa else ""
            turns.append((q, said))
        recent = "\n".join(f"学生：{as_data(q)}\n老师：{a or '（没有回答）'}" for q, a in turns[-3:]) or "（没有）"
        user = (
            f"<position>\n当前段 {stanza or '未知'}，播到 {utt or '未知'}\n{pkg.view.stanza_text(stanza, utt)}\n</position>\n\n"
            f"<board>\n" + ("\n".join(board) if board else "（板面上还没有东西）") + "\n</board>\n\n"
            f"<recent>\n{recent}\n</recent>\n\n"
            f"<question>\n{as_data(question)}\n</question>\n\n"
            "请用一到三句回答：只输出 `> ` 讲稿行和 `@n` 动作行；答不了就只输出 !fallback。"
        )
        return ChatRequest(model=r.binding.model, system=system, messages=(ChatMsg(role="user", text=user),),
                           max_tokens=LIVE_MAX_TOKENS, effort=r.binding.effort or "low", timeout_s=TOTAL_S)

    # ------------------------------------------------------------ compile one more sentence

    def compile_sentence(self, turn: int, done: list[Sentence], new: Sentence) -> tuple[Utt, Sentence]:
        """Compile ``done + [new]`` spliced into the script; return the new sentence's utterance and
        the form of the sentence that compiled (its actions are dropped when only they were wrong)."""
        pkg = self.package()
        assert pkg is not None
        why = strict.problems(new.say)  # FIX4 #4: no bare number or unverified relation, before the compiler
        if why:
            raise Fallback("relation" if all(w in ("关系结论没有 {?} 槽位", "等于后面不是槽位", "选项答案") for w in why)
                           else "number")
        if any(strict.problems(act) for act in new.actions if _ACT.match(act) and _ACT.match(act).group(2) in _PAYLOAD_VERBS):
            new = Sentence(new.say)  # a number written on the board: keep the sentence, drop its actions
        tc = self._toolchain()
        for attempt in (new, Sentence(new.say)):
            src, where = splice(pkg.script, turn, [*done, attempt])
            say_no, act_nos = where[-1]
            mine = {say_no, *act_nos}
            try:
                with _COMPILE:
                    compiled = tc.compile(src, {ALIAS: pkg.bundle}, problem_text=pkg.problem, strict=False)
            except ScriptError as e:
                lines = _diag_lines(e.diagnostics)
                if attempt.actions and lines and set(lines) <= set(act_nos):
                    continue  # only the actions were wrong: keep the sentence, drop its actions
                if any(n not in mine for n in lines):
                    raise Fallback("script_broken") from e  # the lesson itself no longer compiles
                raise Fallback("number" if any("[规则2]" in d for d in e.diagnostics) else "compile") from e
            bad = [w for w in compiled.lesson.warnings
                   if (m := _DIAG_LINE.match(w)) and int(m.group(1)) in mine and "[规则2]" in w]
            if bad:
                raise Fallback("number")
            qa = next((q for q in compiled.lesson.qas if q.id == f"live{turn}"), None)
            if qa is None or len(qa.utts) != len(done) + 1:
                raise Fallback("compile")
            return qa.utts[-1], attempt
        raise Fallback("compile")

    # ------------------------------------------------------------ voice

    @staticmethod
    async def voice(utt: Utt, tts: TtsPort | None, put: Callable[[str, bytes, str], str | None]) -> Utt:
        import boardscript

        res = None
        if tts is not None and getattr(tts, "name", "none") != "none":
            try:
                res = await asyncio.wait_for(tts.synthesize(utt.say), TTS_S)
            except Exception as e:  # noqa: BLE001 - an unvoiced sentence still plays (interp timing)
                log.info("live: tts failed (%s)", type(e).__name__)
        url = put(utt.id, res.audio, res.mime) if res is not None and res.audio else None
        if url is None:
            return await asyncio.to_thread(boardscript.bake_utt, utt)
        return await asyncio.to_thread(lambda: boardscript.bake_utt(utt, res.words, dur=res.dur, audio=url))

    # ------------------------------------------------------------ the answer

    async def answer(self, chat: Any, req: ChatRequest, turn: int, tts: TtsPort | None,
                     put: Callable[[str, bytes, str], str | None]) -> AsyncIterator[Utt]:
        """Yield compiled, voiced sentences; raise Fallback / ProviderError to stop (the caller plays
        the fallback). The model's stream is read in a task, so it keeps writing while a sentence is
        being compiled and voiced."""
        q: asyncio.Queue[Any] = asyncio.Queue()

        async def produce() -> None:
            buf = ""
            signaled = False
            try:
                async for delta in chat.stream(req):
                    buf += delta
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        await q.put(line)
                        signaled = False
                    if not signaled and buf.lstrip().startswith(">"):
                        await q.put(_NEXT)  # the next sentence has begun: the one before it is complete
                        signaled = True
                if buf.strip():
                    await q.put(buf)
                await q.put(None)
            except BaseException as e:  # noqa: BLE001 - handed to the consumer
                await q.put(e)

        task = asyncio.create_task(produce())
        loop = asyncio.get_running_loop()
        end = loop.time() + TOTAL_S
        done: list[Sentence] = []
        pending: Sentence | None = None
        first = True
        try:
            while True:
                wait = min(FIRST_LINE_S if first else TOTAL_S, end - loop.time())
                try:
                    item = await asyncio.wait_for(q.get(), max(wait, 0.01))
                except asyncio.TimeoutError as e:
                    raise Fallback("timeout") from e
                if isinstance(item, BaseException):
                    raise item
                first = False
                if item is None:
                    break
                if item is _NEXT:
                    if pending is not None:
                        yield await self._finish(turn, done, pending, tts, put)
                        pending = None
                        if len(done) == MAX_SENTENCES:
                            break
                    continue
                kind = classify(item)
                if kind == "skip":
                    continue
                if kind == "bad":
                    raise Fallback("sanitize")
                if kind == "fallback":
                    raise Fallback("model_declined")
                if kind == "act":
                    if pending is None:
                        raise Fallback("sanitize")
                    pending.actions.append(item.strip())
                    continue
                # a new sentence: the previous one is complete
                if pending is not None:
                    yield await self._finish(turn, done, pending, tts, put)
                    if len(done) == MAX_SENTENCES:
                        pending = None
                        break
                pending = Sentence(item.strip())
                if len(_SAY.match(pending.say).group(1)) > MAX_SAY_CHARS:  # type: ignore[union-attr]
                    raise Fallback("too_long")
            if pending is not None and len(done) < MAX_SENTENCES:
                yield await self._finish(turn, done, pending, tts, put)
            if not done:
                raise Fallback("empty")
        finally:
            task.cancel()

    async def _finish(self, turn: int, done: list[Sentence], sent: Sentence, tts: TtsPort | None,
                      put: Callable[[str, bytes, str], str | None]) -> Utt:
        utt, kept = await asyncio.to_thread(self.compile_sentence, turn, list(done), sent)
        done.append(kept)
        return await self.voice(utt, tts, put)


__all__ = ["Fallback", "LiveAnswerer", "Package", "ProviderError", "classify", "load_package", "splice"]
