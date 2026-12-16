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

v0.6 (docs/V05-ARCH.md §3.3, §2.7; WP6-K), prompt ``live@v2``:

* **tiers.** An exact-tier lesson keeps every rule above. A general-tier lesson's answer may write literal formulas
  (``@1 jot derive := $…$``) and say their numbers: the strict number / relation rules are off
  (``strict.problems(line, "general")``), the compiler applies rules 2G and sends the claims to the vet layer with the
  live budget (``vetlive.live_toolchain``: 800 ms a sentence, 300 ms a claim). ``bad`` is a ``[核验]`` diagnostic, the
  answer is dropped (reason ``vet``); ``open`` is marked 「未核验」 and plays.
* **calc on the spot.** Lines ``% <calc statement>`` before the first ``>`` are spliced verbatim right under
  ``qa live<k>``; the parser makes them calc block ``Z`` (``% let t = F.be`` imports a fact's exact value, the
  compiler folds it in), the narration reads ``{=Z.u}`` as a slot. ``strict.calc_problems``: no number but 0, 1 and
  the problem's.
* **one re-ask.** A failure the model can fix (``REASK``) before any sentence went out sends the same request once
  more with the answer and line-addressed diagnostics; a second failure, or any failure after a sentence, stops the
  answer (the caller plays ``_fallback``; the session reports ``notice model_fallback``). ``last_reason`` keeps the
  reason code of a dropped answer (``number relation compile vet timeout``, never text) for the next prompt.
* **the poll guard.** No sentence may state the expected answer of a poll the student has not finished
  (``vetlive.poll_leak``); the model is told which poll is waiting, never its answer, and the prompt's view of the
  script has no poll blocks (their ``+`` / ``=`` lines carry the answer).
* **the question on the board.** With ``quote=True`` the first sentence gets ``@0 jot quote := <question>`` (the
  student's words, as data: no line breaks, no script syntax; in the exact tier only a question that states no
  number, since rule 2 reads every jot).

v0.8 streamed voice (docs/V05-ARCH.md §5.7, §6.7; WP8-A):

* **The rule.** Only a sentence that was compiled and vetted is ever voiced, streamed or not: ``tts.stream`` (and
  ``tts.synthesize``) get ``Utt.say`` of the utterance ``compile_sentence`` returned, after it returned, and nothing
  else. A model's tokens, a line still being written, a line that failed sanitizing, the strict rules, the compiler,
  the vet layer or the poll guard never reach a voice engine. ``LiveStreams.open`` takes the compiled ``Utt`` (not a
  string) and is called from ``_finish`` only, right after ``compile_sentence``; ``tests/voice/test_v08_stream.py``
  checks the order on every answer it runs.
* **When it streams.** The session sets ``STREAM_SINK`` (a ``LiveStreams`` for the turn) when the page can play
  streams (``ready.stream.tts``); the engine must be a ``contracts.ports.StreamTtsPort``. Then ``_finish`` opens the
  stream at once (the provider request starts while the sentence is baked on interpolated timing), and yields the
  baked sentence with ``audio`` null; the session takes the stream by the sentence id, sends ``live.utt{stream}``,
  the binary frames, ``live.times``, ``live.sealed`` (``tutor.voice.session``). Otherwise the sentence is voiced
  whole (``voice``), as in v0.7. A stream that fails before its first audio is voiced whole by its ``fallback``.

v1.0 the learner (docs/V10-ARCH.md §5.1; WP10-D), prompt ``live@v3``:

* **The ``<learner>`` block.** ``LiveAnswerer(learner=...)`` takes a callable ``(ctx, leaks) -> str | None``
  (``tutor.learner.recall.LearnerRecall``); ``request`` puts what it returns right before ``<recent>``. It is the only
  way learner data reaches a prompt (prep never sees it: ``pipeline.CACHE_PROMPTS`` has no ``live``). ``leaks`` is
  this module's poll guard over the polls still pending (``vetlive.poll_leak``), so no line of the block states a
  pending poll's answer. Without a learner, or when building the block fails (logged by exception type only), the
  user message is byte for byte the one without it. The block is in the user message only: the compiler, the number
  check, the strict rules, the poll guard of the sentences and the fallback never read it, so the same model reply
  gives the same sentences with or without it.

v1.1 drawing (docs/V11-ARCH.md §3, §4, §5, §8; WP11-4), prompt ``live@v4``:

* **When.** ``LiveAnswerer(draw=True)`` (the page said ``greet.caps.draw``; ``chain.brain_factory`` reads it from
  ``voice.session.CLIENT_CAPS``) on a lesson with a ``solid3d`` / ``plane2d`` figure (``drawing()``): the request is
  ``live@v4`` with ``drawing.LIVE_MODE_V4``, ``drawing.rules_v4`` and ``drawing.drawsheet``. Otherwise it is ``live@v3``
  and everything below is off: the system prompt, the user message and every compiled sentence are v1.0's byte for byte.
* **The ``%`` block** is one run of ``%`` lines before the first sentence or right after it. Header lines cut it:
  ``% on F`` (draw on lesson figure F), ``% fig Y <kind>`` (a new figure), ``% calc`` (back to the calc block Z; the
  lines before any header are Z's, as in v0.6). A ``%`` in the stream completes the sentence before it, so the first
  sentence is compiled (without the drawing, as in v1.0) and voiced while the block is being written. Drawing lines
  pass ``strict.calc_problems`` (no number but 0, 1 and the problem's) before any compile.
* **Splice order** (``splice(..., draw=...)``): ``qa live<k>``, the drawing lines in the model's order, ``% calc`` and
  the calc lines ``needed_calc`` picks, then the sentences. The drawing lines keep their line numbers for every
  sentence of the answer, so the scenes of the drawn figures are the same keys and ``MemoKernel`` solves them once.
* **presolve.** When the sentence after the block begins (its ``>``), one compile of ``drawing + sentences sent`` runs
  in a worker thread under ``kernel.guard.deadline(DRAW_BUDGET_S)``; the next sentence's compile waits for it and then
  hits the cache. It also takes what goes to the page (``drawing.live_figs``: additions to F after the three checks,
  the new figure Y whole) and runs the drawing's poll guard (``drawing.poll_problems``). A ``LiveFig`` is yielded right
  before the first sentence that cites its figure; ``LiveBrain.answer`` passes it on (it is not a sentence).
* **Failures** (§5.5): ``draw`` (the drawing does not parse / compile, changes the lesson figure, a new point far out),
  ``draw_time`` (over the budget), ``draw_poll`` (a label states a pending poll's answer). Nothing sent yet: the whole
  answer is asked again once; only the first sentence sent: a continue-style re-ask (the first sentence is not said
  again, the model rewrites from the block on, drawing is optional); a drawing that fails after the re-ask is dropped
  and the rest is compiled without it (``_fallback`` only when a sentence cannot do without it). An answer that ended
  without its drawing leaves ``draw`` in ``<last>``. Logs carry reason codes, counts and milliseconds only.

V11-FIX1 (docs/V11-ARCH.md §15 items 1–2; ``live@v3`` and ``live@v4`` alike, it is answerer logic):

* **Re-ask after the acknowledgement for every fixable reason.** Only the first sentence went out and anything in
  ``REASK`` fails (number, relation, compile, vet, calc, sanitize, too_long, poll, draw…): the ``%`` block failed →
  ``reask_continue`` as in v1.1; a later sentence failed → ``reask_next``: everything written so far and the diagnostics,
  the model goes on from the second sentence; the block that passed (calc lines, drawing, figures not sent yet) is kept
  and must not be written again (v3: calc lines that failed are dropped). Still one re-ask per answer, within ``TOTAL_S``.
* **Drop a bad later sentence quietly.** A fixable failure once two sentences or more went out (the acknowledgement
  and one more) drops that sentence and ends the answer: no ``_fallback``, no ``notice model_fallback``. ``trimmed``
  keeps the reason (``<last>`` gets its code; ``LiveBrain`` logs ``trimmed``); nothing of the text is logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

from contracts import AnchorIndex, KernelResult, Lesson, Material, MaterialDetail, Poll, TtsPort, Utt
from contracts.ports import StreamTtsPort, TtsChunk
from contracts.session import LiveFig

from ..prep.materials import MaterialBundle, MaterialSource, text_material
from ..prep.prompts import LIVE_MODE, RULES, RULES_GENERAL, cheatsheet, prompt
from ..prep.toolchain import ScriptError, Toolchain
from ..providers.base import ChatMsg, ChatRequest, ProviderError, ResolvedRole
from . import drawing as dr
from . import strict
from .board import ScriptView, Sentence, entity_list, facts_table, kernel_results
from .vetlive import live_toolchain, pending_polls, poll_leak, vet_counts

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
MAX_CALC_LINES = 8
QUOTE_CHARS = 60
# v0.6: failures a second try with diagnostics can fix (before the first sentence, once)
REASK = frozenset({"number", "relation", "compile", "vet", "calc", "sanitize", "too_long", "poll",
                   *dr.DRAW_REASONS})  # v1.1: draw, draw_time, draw_poll
# v0.6: the reason code a dropped answer leaves for the next prompt (live@v2 <last>); others leave none
LAST_CODE = {"number": "number", "poll": "number", "relation": "relation", "vet": "vet", "timeout": "timeout",
             "compile": "compile", "calc": "compile", "sanitize": "compile", "too_long": "compile",
             "draw": "draw", "draw_time": "draw", "draw_poll": "number"}
_SAY = re.compile(r"^>\s?(.*\S)\s*$")
_CALC = re.compile(r"^%\s+\S")
_TIER = re.compile(r"^tier\s+general\s*$", re.M)
_POLL_HEAD = re.compile(r"^poll\s")
_SECTION_HEAD = re.compile(r"^(stanza|qa|poll)\s")
# the student's words on the board (jot quote): script syntax becomes its full-width look-alike
_QUOTE_SAFE = str.maketrans({"$": "＄", "{": "｛", "}": "｝", "*": "＊", "=": "＝", "_": "＿", "[": "［", "]": "］",
                             "~": "～", "\\": "＼", "|": "｜", "#": "＃", "@": "＠", "%": "％", "\"": "＂"})
_ACT = re.compile(r"^@(\d+)\s+(" + "|".join(QA_VERBS) + r")\b.*$")
_FENCE = re.compile(r"^\s*```")
_DIAG_LINE = re.compile(r"^第(\d+)行")
_PAYLOAD_VERBS = ("jot", "meas")  # actions that write text on the board
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
MAX_QUESTION_CHARS = 300
PRESOLVE_SAY = "> 我们看图。"  # v1.1: the stand-in sentence of a presolve before the first sentence
LIVE_BLOCK_MAX = 20  # v1.1: boardscript.parser.LIVE_BLOCK_MAX (% lines of one answer, headers and calc lines included)
# v1.1: the last line of the user message of live@v4 (§8.3)
TASK_V4 = ("请用一到三句回答，第一句不超过二十个字：只输出 `%` 块（演算或画图，可选，推荐放在第一句后面）、`> ` 讲稿行和 `@n` "
           "动作行；答不了就只输出 !fallback。")


def as_data(text: str, limit: int = MAX_QUESTION_CHARS) -> str:
    """Student words for the prompt (FIX4 #14): no tags (``<``/``>`` become full-width, so a
    question cannot close ``<question>`` or open a tag of its own), no control or direction
    characters, no ``!fallback`` / ``>`` / ``@n`` line starts, at most ``limit`` characters."""
    text = _CONTROL.sub("", text).replace("<", "＜").replace(">", "＞").strip()
    text = " ".join(line.strip().lstrip("!@") for line in text.splitlines() if line.strip())
    return text[:limit]
LEARNER_MAX_CHARS = 600  # tutor.learner.recall.MAX_CHARS (V10-ARCH §5.1)
_MINUS = str.maketrans({"\u2212": "-", "\ufe63": "-", "\uff0d": "-"})
LearnerBlock = Callable[[Any, "Callable[[str], bool] | None"], "str | None"]
"""v1.0: ``(ctx, leaks) -> "<learner>…</learner>" | None``; ``leaks(line)`` is True when a line states the answer of
a pending poll (``tutor.learner.recall.LearnerRecall.block``)."""


def learner_leak(polls: Sequence[Poll]) -> Callable[[str], bool]:
    """The poll guard for one line of the ``<learner>`` block (v1.0): True when it states a pending poll's answer, read
    as narration (Chinese readings, the right option's letter: ``poll_leak``) and as a formula (digits, ``-1``,
    ``\\frac{2}{5}``: a learner's typed words write numbers the way a formula does)."""
    from boardscript.poll import utt_states

    polls = list(polls)

    def leaks(text: str) -> bool:
        # as a formula: every non-ASCII character becomes a separator, so 「根是 -1 吗」 reads -1, not a subtraction
        tex = "".join(c if c.isascii() else "=" for c in unicodedata.normalize("NFKC", text).translate(_MINUS))
        if any(utt_states({"say": text, "ops": [{"k": "math", "tex": tex}]}, p) for p in polls):
            return True
        utt = Utt(id="learner", say=text, audio=None, dur=0, timing="interp", times=[], ops=[])
        return poll_leak(utt, polls) is not None

    return leaks


_NEXT = object()  # stream marker: a line starting with ">" has begun
_BLOCK = object()  # v1.1 stream marker: a line starting with "%" has begun (live@v4 only)
_END = object()  # end of a voice stream (LiveStreams)
_COMPILE = threading.Lock()  # one compile at a time: the warm-up and a first answer share the kernel's work


class Fallback(Exception):
    """Stop the model answer; ``reason`` is a short code for the log (never question text). ``diagnostics``
    (v0.6): what went wrong, line by line, for the one re-ask (they quote the model's own lines; never logged)."""

    def __init__(self, reason: str, diagnostics: Sequence[str] = ()):
        super().__init__(reason)
        self.reason = reason
        self.diagnostics = list(diagnostics)


# ---------------------------------------------------------------- the lesson package


@dataclass
class Package:
    script: str
    view: ScriptView  # v0.6: of the script without its poll blocks (what the model is shown)
    results: dict[str, KernelResult]
    bundle: MaterialBundle
    problem: str
    tier: str = "exact"  # v0.6: "general" for a `tier general` lesson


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
    tier = "general" if lesson.tier == "general" or _TIER.search(script) else "exact"
    return Package(script, ScriptView.parse(without_polls(script)), results, bundle, bundle.material.text, tier)


def without_polls(script: str) -> str:
    """The script without its ``poll`` blocks (v0.6): their ``+`` / ``=`` lines and ``expect=`` carry the answer,
    and the model is never shown it. A block runs from its ``poll`` line to the next stanza / qa / poll line."""
    out: list[str] = []
    skip = False
    for line in script.splitlines():
        s = line.strip()
        if _SECTION_HEAD.match(s):
            skip = bool(_POLL_HEAD.match(s))
        if not skip:
            out.append(line)
    return "\n".join(out) + "\n"


@cache
def shared_toolchain() -> Toolchain:
    """One compiler + memoizing kernel for every live session of the process."""
    from ..prep.toolchain import load_toolchain

    return load_toolchain(memo=True)


# ---------------------------------------------------------------- sanitizing


def classify(line: str) -> str:
    """``say`` | ``act`` | ``calc`` (v0.6: ``% <calc statement>``) | ``fallback`` | ``skip`` (blank, code fence) |
    ``bad`` (anything else)."""
    s = line.strip()
    if not s or _FENCE.match(s):
        return "skip"
    if s == "!fallback":
        return "fallback"
    if _SAY.match(s):
        return "say"
    if _ACT.match(s):
        return "act"
    if _CALC.match(s):
        return "calc"
    return "bad"


def block_lines(calc: Sequence[str] = (), draw: Sequence[str] = ()) -> list[str]:
    """The ``% `` lines under ``qa live<k>`` (v1.1, §4.1): the drawing lines first, then (after a ``% calc`` header when
    there are both) the calc lines. Without drawing lines: the calc lines, as in v0.6."""
    return [*draw, *(["% calc"] if draw and calc else []), *calc]


def splice(script: str, turn: int, sentences: Sequence[Sentence],
           calc: Sequence[str] = (), draw: Sequence[str] = ()) -> tuple[str, list[tuple[int, list[int]]]]:
    """The lesson script with ``qa live<turn>`` appended; for each sentence its say line number and
    its action line numbers (1-based, in the spliced text). v0.6: the ``% `` lines ``calc`` go right under
    the ``qa`` line, before the first sentence (their numbers: ``calc_lines``). v1.1: the drawing lines ``draw`` go
    before them (``block_lines``; their numbers: ``draw_lines``)."""
    base = script.rstrip("\n").splitlines()
    lines = [*base, "", f"qa live{turn} 现场回答", *block_lines(calc, draw)]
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


def calc_lines(script: str, calc: Sequence[str], draw: Sequence[str] = ()) -> list[int]:
    """Line numbers of the calc lines in ``splice(script, …, calc, draw)`` (v1.1: with the ``% calc`` header
    ``block_lines`` puts before them when there are drawing lines)."""
    head = len(script.rstrip("\n").splitlines()) + 2 + len(draw) + (1 if draw and calc else 0)
    return list(range(head + 1, head + 1 + len(calc)))


def draw_lines(script: str, draw: Sequence[str]) -> list[int]:
    """Line numbers of the drawing lines in ``splice(script, …, draw=draw)`` (v1.1)."""
    head = len(script.rstrip("\n").splitlines()) + 2
    return list(range(head + 1, head + 1 + len(draw)))


_CALC_STMT = re.compile(r"^%\s+(var|func|let|ask|prove|check)\s+([A-Za-z_]\w*)")
_LIVE_REF = re.compile(r"\{[=?]Z\.([A-Za-z_]\w*)")
_WORD = re.compile(r"[A-Za-z_]\w*")


def needed_calc(calc: Sequence[str], sentences: Sequence[Sentence]) -> list[str]:
    """The ``% `` lines a compile of ``sentences`` needs (v0.6). The answer is compiled sentence by sentence, and
    rule 6 wants every ``ask`` used: an ask the first sentence does not use yet (the second one will) would fail
    the first compile. So an ``ask`` / ``prove`` (and its ``check``) is spliced in only once a sentence cites it as
    ``{=Z.x}`` / ``{?Z.x}``, with the asks it is computed from; ``var`` / ``func`` / ``let`` lines go in whenever
    some ask does. None cited yet: no block at all."""
    if not calc:
        return []
    cited = {m for s in sentences for line in [s.say, *s.actions] for m in _LIVE_REF.findall(line)}
    stmts = [(m.group(1), m.group(2), line) if (m := _CALC_STMT.match(line.strip())) else ("", "", line) for line in calc]
    results = {name for head, name, _ in stmts if head in ("ask", "prove")}
    keep = set(cited) & results
    grew = True
    while grew:  # an ask computed from another ask needs it too
        grew = False
        for head, name, line in stmts:
            if head in ("ask", "prove") and name in keep:
                for dep in set(_WORD.findall(line.split("=", 1)[-1])) & results - keep:
                    keep.add(dep)
                    grew = True
    if not keep & {name for head, name, _ in stmts if head == "ask"}:
        return []
    return [line for head, name, line in stmts
            if head not in ("ask", "prove", "check") or name in keep]


def quote_line(question: str | None, tier: str = "exact") -> str | None:
    """``@0 jot quote := …`` with the student's question (v0.6, §2.3): one line, no script syntax, at most
    ``QUOTE_CHARS`` characters. None when there is nothing left, or (exact tier) when it states a number: rule 2
    checks every jot there, and the quote must never be why an answer fails."""
    text = as_data(question or "", QUOTE_CHARS * 2).translate(_QUOTE_SAFE).strip()
    if len(text) > QUOTE_CHARS:
        text = text[:QUOTE_CHARS - 1] + "…"
    if not text or (tier != "general" and not strict.number_free(text)):
        return None
    return f"@0 jot quote := {text}"


def _diag_lines(diags: Sequence[str]) -> list[int]:
    out = []
    for d in diags:
        m = _DIAG_LINE.match(d)
        out.append(int(m.group(1)) if m else 0)
    return out


# ---------------------------------------------------------------- v0.8 streamed voice


class StreamedUtt:
    """The voice of one compiled, vetted sentence, being synthesized as a stream (v0.8).

    ``utt``: the sentence as ``live.utt`` carries it (baked on interpolated timing, ``audio`` null); ``compiled``: as
    ``compile_sentence`` returned it (what ``fallback`` voices whole); ``compiled_at``: ``time.monotonic()`` when
    compile + vet returned (the start of the v0.8 latency measure). The provider stream runs in its own task from
    the moment the sentence is opened, its chunks queue up in memory until the session reads them with ``get``."""

    def __init__(self, compiled: Utt, tts: StreamTtsPort, fallback: Callable[[], Awaitable[Utt]],
                 compiled_at: float) -> None:
        self.id = compiled.id
        self.compiled = compiled
        self.utt = compiled
        self.compiled_at = compiled_at
        self.fallback = fallback
        self._q: asyncio.Queue[Any] = asyncio.Queue()
        self._task = asyncio.create_task(self._pump(tts, compiled.say))

    async def _pump(self, tts: StreamTtsPort, say: str) -> None:
        chunks: AsyncIterator[TtsChunk] | None = None
        try:
            chunks = tts.stream(say)
            async for chunk in chunks:
                self._q.put_nowait(chunk)
            self._q.put_nowait(_END)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - handed to the reader
            self._q.put_nowait(e)
        finally:
            aclose = getattr(chunks, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()

    async def get(self) -> TtsChunk | None:
        """The next chunk; None at the end of the stream; raises the stream's failure."""
        item = await self._q.get()
        if item is _END:
            self._q.put_nowait(_END)
            return None
        if isinstance(item, BaseException):
            self._q.put_nowait(item)
            raise item
        return item

    async def aclose(self) -> None:
        """Stop the provider stream (the turn was cancelled or is over) and drop what was not read."""
        task = self._task
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        while not self._q.empty():
            self._q.get_nowait()


class LiveStreams:
    """The streamed sentences of one turn (v0.8). The session makes one per turn and sets ``STREAM_SINK`` to it
    while it iterates the answer; ``_finish`` opens a stream per compiled sentence, the session ``take``s it by the
    sentence id when the sentence reaches it, and ``aclose`` stops whatever is still running."""

    def __init__(self) -> None:
        self._open: dict[str, StreamedUtt] = {}
        self._all: list[StreamedUtt] = []

    def open(self, compiled: Utt, tts: StreamTtsPort, fallback: Callable[[], Awaitable[Utt]],
             compiled_at: float) -> StreamedUtt:
        """Start voicing ``compiled`` (an utterance ``compile_sentence`` returned: compiled and vetted)."""
        job = StreamedUtt(compiled, tts, fallback, compiled_at)
        self._open[job.id] = job
        self._all.append(job)
        return job

    def take(self, utt_id: str) -> StreamedUtt | None:
        return self._open.pop(utt_id, None)

    async def aclose(self) -> None:
        jobs, self._all, self._open = self._all, [], {}
        for job in jobs:
            await job.aclose()


STREAM_SINK: ContextVar[LiveStreams | None] = ContextVar("live_streams", default=None)
"""Set by the session around one answer when the page plays streams (``ready.stream.tts``); None: voice whole."""


def can_stream(tts: TtsPort | None) -> bool:
    return tts is not None and getattr(tts, "name", "none") != "none" and isinstance(tts, StreamTtsPort)


# ---------------------------------------------------------------- the answerer


@dataclass
class _Run:
    """One model request of an answer: the lines it wrote (for a re-ask) and the sentences that went out."""

    lines: list[str] = field(default_factory=list)
    sent: int = 0
    done: list[Sentence] = field(default_factory=list)  # v1.1: the sentences compiled so far (kept forms)
    block_end: int = 0  # v1.1: len(lines) after the last line of the % block (what a continue re-ask repeats)
    # V11-FIX1: the % block as it stood when the request ended (a re-ask from the second sentence keeps it)
    calc: list[str] = field(default_factory=list)
    draw: list[str] = field(default_factory=list)
    state: str = "none"  # none | open | closed
    figs: list[LiveFig] | None = None  # solved and not sent yet (None: not solved)


class LiveAnswerer:
    """One session's model answers. ``package`` is loaded once (lazily, thread-safe). ``quote`` (v0.6): put the
    student's question on the board at the top of each answer (``jot quote``)."""

    def __init__(self, lesson: Lesson, folder: Path | None, *, toolchain: Callable[[], Toolchain] = shared_toolchain,
                 quote: bool = False, learner: LearnerBlock | None = None, draw: bool = False):
        self.lesson = lesson
        self.draw = draw  # v1.1: the page can show live figures (greet.caps.draw); see drawing()
        self.learner = learner  # v1.0: the <learner> block of the session (None: no block)
        self.folder = folder
        self._toolchain = toolchain
        self.quote = quote
        self._pkg: Package | None = None
        self._loaded = False
        self._lock = threading.Lock()
        self.said: list[str] = []  # what each live turn ended up saying (session memory only)
        self.last_reason: str | None = None  # v0.6: code of the last dropped answer (LAST_CODE), for live@v2 <last>
        self.reasks = 0  # v0.6: re-asks so far (measurement)
        self._base: dict[str, KernelResult] | None = None  # v1.1: the lesson's own kernel results (warm-up compile)
        self._dropped = False  # v1.1: this answer went on without its drawing
        self.trimmed: str | None = None  # V11-FIX1: reason of a later sentence dropped quietly (answer ended there)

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
        kernel (run in a worker thread when the session starts). v0.6: with the prep vet budget, so the
        lesson's own claims are in the memo cache and a live compile's budget goes to the answer."""
        pkg = self.package()
        if pkg is None:
            return
        try:
            with _COMPILE:
                compiled = self._toolchain().compile(pkg.script, {ALIAS: pkg.bundle}, problem_text=pkg.problem,
                                                     strict=False)
            self._base = dict(getattr(compiled, "kernel", None) or {})
        except Exception as e:  # noqa: BLE001
            log.info("live: warm-up compile failed (%s)", type(e).__name__)

    def close_turn(self, reason: str) -> None:
        """Remember how the last answer ended (``ok`` or a Fallback reason) for the next prompt. v1.1: an answer that
        went on without its drawing leaves ``draw``. V11-FIX1: an answer whose last sentence was dropped (``trimmed``)
        leaves that sentence's code."""
        if reason != "ok":
            self.last_reason = LAST_CODE.get(reason)
        elif self.trimmed:
            self.last_reason = LAST_CODE.get(self.trimmed)
        else:
            self.last_reason = "draw" if self._dropped else None

    def drawing(self) -> bool:
        """v1.1: this answerer asks with live@v4: the page can show live figures and the lesson has a figure an
        answer may draw on (solid3d, plane2d)."""
        return bool(self.draw) and bool(dr.drawable(self.lesson))

    # ------------------------------------------------------------ prompt

    def request(self, r: ResolvedRole, question: str, ctx: Any, history: Sequence[tuple[str, str | None]],
                live_id: str) -> ChatRequest:
        pkg = self.package()
        assert pkg is not None
        v4 = self.drawing()
        p = prompt("live") if v4 else prompt("live", 3)  # v1.1: live@v3 (v1.0 byte for byte) unless drawing
        figs = "\n\n".join(pkg.view.figs.values()) or "（没有图）"
        general = pkg.tier == "general"
        values = dict(cheatsheet=cheatsheet("live"), rules=RULES_GENERAL if general else RULES,
                      problem=pkg.problem.strip() or "（无）", figs=figs, facts=facts_table(pkg.results),
                      entities=entity_list(pkg.results))
        if p.version >= 4:  # live@v4: the drawing texts of live.drawing
            values.update(mode=dr.LIVE_MODE_V4[pkg.tier], rules=dr.rules_v4(pkg.tier),
                          drawsheet=dr.drawsheet(dr.drawable(self.lesson), dr.can_draw_new(self.lesson),
                                                   dr.has_round(self.lesson)))
        elif "mode" in p.inputs:
            values["mode"] = LIVE_MODE[pkg.tier]
        else:  # live@v1 (pinned by a test or a rollback): the v0.4 inputs
            values["cheatsheet"] = cheatsheet("present")
            values["rules"] = RULES
        system = p.render(**values)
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
            f"<brief>\n{self._brief(stanza)}\n</brief>\n\n"
            f"<board>\n" + ("\n".join(board) if board else "（板面上还没有东西）") + "\n</board>\n\n"
            f"<poll>\n{self._poll_state(ctx)}\n</poll>\n\n"
            + (f"{block}\n\n" if (block := self._learner_block(ctx)) else "")
            + f"<recent>\n{recent}\n</recent>\n\n"
            f"<last>\n{self.last_reason or '（没有）'}\n</last>\n\n"
            f"<question>\n{as_data(question)}\n</question>\n\n"
            + (TASK_V4 if v4 else
               "请用一到三句回答，第一句不超过二十个字：只输出 `%` 演算行（可选，放在最前面）、`> ` 讲稿行和 `@n` 动作行；"
               "答不了就只输出 !fallback。")
        )
        return ChatRequest(model=r.binding.model, system=system, messages=(ChatMsg(role="user", text=user),),
                           max_tokens=LIVE_MAX_TOKENS, effort=r.binding.effort or "low", timeout_s=TOTAL_S)

    def _learner_block(self, ctx: Any) -> str | None:
        """v1.0: the ``<learner>`` block, its lines checked against the polls still pending; None without one."""
        if self.learner is None:
            return None
        try:
            pending = pending_polls(self.lesson, getattr(ctx, "stanza", None), getattr(ctx, "poll", None),
                                    tuple(getattr(ctx, "closed", None) or ()))
            block = self.learner(ctx, learner_leak(pending) if pending else None)
        except Exception as e:  # noqa: BLE001 - an answer without the block is still an answer
            log.info("live: learner block failed (%s)", type(e).__name__)
            return None
        if (not block or not block.startswith("<learner>\n") or not block.endswith("\n</learner>")
                or block.count("<") != 2 or block.count(">") != 2 or len(block) > LEARNER_MAX_CHARS):
            return None  # one block, nothing inside it that looks like a tag (recall.render guarantees it)
        return block

    def _brief(self, stanza: str | None) -> str:
        st = next((s for s in self.lesson.stanzas if s.id == stanza), None)
        return (st.brief or st.title) if st is not None else "（未知）"

    def _poll_state(self, ctx: Any) -> str:
        """The poll the student is answering, as the page sees it (question, hint, options, tries); never its
        answer, its right or its reveal sentences."""
        pid = getattr(ctx, "poll", None)
        poll = next((p for p in self.lesson.polls if p.id == pid), None) if pid else None
        if poll is None:
            return "（学生没有在作答）"
        out = [f"学生正在作答小题 {poll.id}（{'选择题' if poll.kind == 'choice' else '填空题'}），"
               f"已经答错或超时 {int(getattr(ctx, 'tries', 0) or 0)} 次；这一次是在作答中途反问。",
               "问题：" + "".join(u.say for u in poll.ask)]
        if poll.opts:
            out.append("选项：" + "；".join(f"{o.letter}. {o.spoken}" for o in poll.opts))
        if poll.hint:
            out.append("预备的提示：" + "".join(u.say for u in poll.hint))
        out.append("不要说出这道小题的答案。")
        return "\n".join(out)

    def reask(self, req: ChatRequest, lines: Sequence[str], e: Fallback) -> ChatRequest:
        """The same request once more, with the answer and what was wrong with it (v0.6, §2.7)."""
        diags = "\n".join(f"- {d}" for d in e.diagnostics[:8])
        what = "`%` 块（演算或画图，可以不画）" if self.drawing() else "`%` 演算行"
        fix = (f"<diagnostics>\n{diags}\n</diagnostics>\n\n"
               f"上面的回答没有通过检查，还没有播给学生。请改正后重新回答一到三句，第一句不超过二十个字：只输出 {what}、"
               "`> ` 讲稿行和 `@n` 动作行；改不好就只输出 !fallback。")
        said = "\n".join(lines).strip() or "（空）"
        return replace(req, messages=(*req.messages, ChatMsg(role="assistant", text=said), ChatMsg(role="user", text=fix)))

    def reask_continue(self, req: ChatRequest, lines: Sequence[str], e: Fallback) -> ChatRequest:
        """v1.1 (§5.5): the drawing failed after the first sentence went out. The request once more with what was
        written (the first sentence and the ``%`` block) and the diagnostics; the model goes on from the block."""
        diags = "\n".join(f"- {d}" for d in e.diagnostics[:8])
        fix = (f"<diagnostics>\n{diags}\n</diagnostics>\n\n"
               "上面回答里的 `%` 块没有通过检查。第一句已经说给学生听了，不要重复；从 `%` 块开始重写，后面接一到两句讲稿；"
               "不画图也可以。只输出 `%` 块、`> ` 讲稿行和 `@n` 动作行；改不好就只输出 !fallback。")
        said = "\n".join(lines).strip() or "（空）"
        return replace(req, messages=(*req.messages, ChatMsg(role="assistant", text=said), ChatMsg(role="user", text=fix)))

    def reask_next(self, req: ChatRequest, lines: Sequence[str], e: Fallback, *, block: str) -> ChatRequest:
        """V11-FIX1 (§15 item 1): something after the first sentence failed for a reason other than the ``%`` block,
        and only the first sentence went out. The request once more with everything written so far and the
        diagnostics; the model goes on from the second sentence. ``block``: ``kept`` (the ``%`` block / calc lines
        passed and stay), ``dropped`` (v3: the calc lines failed and are gone), ``none`` (there was none)."""
        diags = "\n".join(f"- {d}" for d in e.diagnostics[:8])
        v4 = self.drawing()
        if block == "kept":
            remark = ("`%` 块已经通过检查，照样保留（可以接着引用里面画的和算的东西），不要再写 `%` 行；" if v4 else
                    "`%` 演算行已经通过检查，照样保留（可以接着引用 `{=Z.…}`），不要再写 `%` 行；")
        elif block == "dropped":
            remark = "`%` 演算行没有通过检查，已经去掉：不要再写 `%` 行，也不要引用 `{=Z.…}`；"
        else:
            remark = "需要的话可以先写 `%` 块（演算或画图，可以不画），再接讲稿；" if v4 else ""
        what = "`%` 块、`> ` 讲稿行和 `@n` 动作行" if v4 and block == "none" else "`> ` 讲稿行和 `@n` 动作行"
        fix = (f"<diagnostics>\n{diags}\n</diagnostics>\n\n"
               f"上面回答第一句之后的部分没有通过检查，没有播出。第一句已经说给学生听了，不要重复；{remark}"
               f"从第二句开始重写一到两句讲稿。只输出 {what}；改不好就只输出 !fallback。")
        said = "\n".join(lines).strip() or "（空）"
        return replace(req, messages=(*req.messages, ChatMsg(role="assistant", text=said), ChatMsg(role="user", text=fix)))

    # ------------------------------------------------------------ compile one more sentence

    def compile_sentence(self, turn: int, done: list[Sentence], new: Sentence, *, calc: Sequence[str] = (),
                         quote: str | None = None, at: tuple = (None, None),
                         draw: Sequence[str] = ()) -> tuple[Utt, Sentence]:
        """Compile ``done + [new]`` spliced into the script; return the new sentence's utterance and
        the form of the sentence that compiled (its actions are dropped when only they were wrong).
        v0.6: ``calc`` are the answer's ``% `` lines, ``quote`` the ``jot quote`` line of the first sentence,
        ``at`` the (stanza, poll[, closed polls]) the student asked at (the polls whose answer must not be said).
        v1.1: ``draw`` are the answer's drawing lines (already solved by ``presolve``); they count as the answer's own
        lines, a diagnostic on them only is reason ``draw``."""
        pkg = self.package()
        assert pkg is not None
        tier = pkg.tier
        why = strict.problems(new.say, tier)  # FIX4 #4: no bare number or unverified relation, before the compiler
        if why:
            reason = ("relation" if all(w in ("关系结论没有 {?} 槽位", "等于后面不是槽位", "选项答案") for w in why)
                      else "number")
            raise Fallback(reason, [f"「{new.say}」：{'、'.join(why)}"])
        if any(strict.problems(act, tier) for act in new.actions if (m := _ACT.match(act)) and m.group(2) in _PAYLOAD_VERBS):
            new = Sentence(new.say)  # a number written on the board: keep the sentence, drop its actions
        tc = live_toolchain(self._toolchain())
        head = [quote] if quote and not done else []
        attempts = [Sentence(new.say, [*head, *new.actions])]
        if new.actions:
            attempts.append(Sentence(new.say, head))
        if head:
            attempts.append(Sentence(new.say))
        for attempt in attempts:
            need = needed_calc(calc, [*done, attempt])
            src, where = splice(pkg.script, turn, [*done, attempt], need, draw)
            say_no, act_nos = where[-1]
            mine = {say_no, *act_nos}
            ours = mine | {n for _, acts in where[:-1] for n in acts} | {s for s, _ in where[:-1]}
            calcs = set(calc_lines(pkg.script, need, draw))
            draws = set(draw_lines(pkg.script, draw))
            if draw and need:
                calcs.add(min(calcs) - 1)  # the % calc header block_lines puts before them
            text = src.splitlines()
            try:
                with _COMPILE:
                    compiled = tc.compile(src, {ALIAS: pkg.bundle}, problem_text=pkg.problem, strict=False)
            except ScriptError as e:
                lines = _diag_lines(e.diagnostics)
                vet_bad = any("[核验]" in d for d in e.diagnostics)
                if attempt.actions and lines and set(lines) <= set(act_nos) and not vet_bad:
                    continue  # only the actions were wrong: keep the sentence, drop its actions
                # a formula the vet layer refutes is never just dropped: the answer was wrong (§2.7)
                if any(n not in ours | calcs | draws for n in lines):
                    raise Fallback("script_broken") from e  # the lesson itself no longer compiles
                diags = _for_model(e.diagnostics, text)
                if vet_bad:
                    raise Fallback("vet", diags) from e
                if draws and lines and set(lines) <= draws:
                    raise Fallback("draw", diags) from e
                if any("[规则2]" in d for d in e.diagnostics):
                    raise Fallback("number", diags) from e
                raise Fallback("calc" if lines and set(lines) <= calcs else "compile", diags) from e
            bad = [w for w in compiled.lesson.warnings
                   if (m := _DIAG_LINE.match(w)) and int(m.group(1)) in mine and "[规则2]" in w]
            if bad:
                if attempt.actions and {int(_DIAG_LINE.match(w).group(1)) for w in bad} <= set(act_nos):
                    continue
                raise Fallback("number", _for_model(bad, text))
            qa = next((q for q in compiled.lesson.qas if q.id == f"live{turn}"), None)
            if qa is None or len(qa.utts) != len(done) + 1:
                raise Fallback("compile")
            utt = qa.utts[-1]
            leaked = poll_leak(utt, pending_polls(compiled.lesson, *at))
            if leaked:
                raise Fallback("poll", [f"「{new.say}」：说出了学生还没有答完的小题 {leaked} 的答案；现在只能给思路，不能说答案"])
            return utt, attempt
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

    # ------------------------------------------------------------ v1.1: solve the drawing

    def _baseline(self, pkg: Package) -> dict[str, KernelResult]:
        """The lesson's own kernel results (from the warm-up compile; compiled here when there was none). Called
        under ``_COMPILE``."""
        if self._base is None:
            try:
                compiled = self._toolchain().compile(pkg.script, {ALIAS: pkg.bundle}, problem_text=pkg.problem,
                                                     strict=False)
                self._base = dict(getattr(compiled, "kernel", None) or {})
            except Exception as e:  # noqa: BLE001 - no baseline: drawing on a lesson figure fails, nothing else
                log.info("live: baseline compile failed (%s)", type(e).__name__)
                return {}
        return self._base

    def presolve(self, turn: int, done: list[Sentence], draw: Sequence[str], calc: Sequence[str] = (),
                 at: tuple = (None, None)) -> list[LiveFig]:
        """v1.1 (§4.4, §4.7): compile ``draw`` with the sentences sent so far, under the drawing deadline, so the
        drawn scenes are in the kernel cache before the next sentence is compiled; return what goes to the page.
        Raises Fallback ``draw`` / ``draw_time`` / ``draw_poll`` (diagnostics by the model's own lines)."""
        from kernel import guard

        pkg = self.package()
        assert pkg is not None
        need = needed_calc(calc, done)
        # before the first sentence (the block came first) a stand-in sentence: a qa branch needs one, and the
        # drawn scenes do not depend on the sentences, so they are the keys the real sentences will compile
        src, where = splice(pkg.script, turn, done or [Sentence(PRESOLVE_SAY)], need, draw)
        text = src.splitlines()
        draws = set(draw_lines(pkg.script, draw))
        ours = draws | set(calc_lines(pkg.script, need, draw)) | {n for s, acts in where for n in (s, *acts)}
        if draw and need:
            ours.add(min(calc_lines(pkg.script, need, draw)) - 1)
        tc = live_toolchain(self._toolchain())
        err: ScriptError | None = None
        compiled = None
        with _COMPILE:
            base = self._baseline(pkg)
            t0 = time.monotonic()
            with guard.deadline(dr.DRAW_BUDGET_S) as dl:
                try:
                    compiled = tc.compile(src, {ALIAS: pkg.bundle}, problem_text=pkg.problem, strict=False)
                except ScriptError as e:
                    err = e
            ms = (time.monotonic() - t0) * 1000
        log.info("live turn %d: drawing of %d lines solved in %.0f ms%s", turn, len(draw), ms,
                 " (deadline)" if dl.hit else "")
        if dl.hit:
            raise Fallback("draw_time", ["画图求解太慢（超过时间上限）：图画得太复杂了，少画几笔，或者不画图"])
        if err is not None:
            lines = _diag_lines(err.diagnostics)
            if any(n not in ours for n in lines):
                raise Fallback("script_broken") from err
            raise Fallback("draw", _for_model(err.diagnostics, text)) from err
        assert compiled is not None
        bad = [w for w in compiled.lesson.warnings
               if (m := _DIAG_LINE.match(w)) and int(m.group(1)) in draws and "[规则2]" in w]
        if bad:
            raise Fallback("draw", _for_model(bad, text))
        on, new = dr.targets(draw)
        figs, why = dr.live_figs(compiled, base, on, new)
        if why:
            raise Fallback("draw", why)
        leak = dr.poll_problems(figs, pending_polls(compiled.lesson, *at))
        if leak:
            raise Fallback("draw_poll", leak)
        return figs

    # ------------------------------------------------------------ the answer

    async def answer(self, chat: Any, req: ChatRequest, turn: int, tts: TtsPort | None,
                     put: Callable[[str, bytes, str], str | None], *, question: str | None = None,
                     ctx: Any = None) -> AsyncIterator[Utt | LiveFig]:
        """Yield compiled, voiced sentences; raise Fallback / ProviderError to stop (the caller plays
        the fallback). The model's stream is read in a task, so it keeps writing while a sentence is
        being compiled and voiced. v0.6: a fixable failure before the first sentence asks once more with
        diagnostics (``REASK``), within the same overall time limit. v1.1: ``LiveFig`` items come right before the
        first sentence citing their figure; a drawing that fails once only the first sentence went out asks once more
        to go on from the ``%`` block (``reask_continue``); after a re-ask a failing drawing is dropped. V11-FIX1: any
        other fixable failure after the first sentence asks once more to go on from the second sentence
        (``reask_next``); after two sentences a fixable failure ends the answer quietly (``_trim``)."""
        pkg = self.package()
        quote = quote_line(question, pkg.tier if pkg else "exact") if self.quote else None
        at = (getattr(ctx, "stanza", None), getattr(ctx, "poll", None), tuple(getattr(ctx, "closed", None) or ()))
        end = asyncio.get_running_loop().time() + TOTAL_S
        self._dropped = False
        self.trimmed = None
        run = _Run()
        retry: ChatRequest | None = None
        again = _Run()
        try:
            async for item in self._attempt(chat, req, turn, tts, put, end, run, quote, at):
                yield item
        except Fallback as e:
            if self._trim(turn, run, e):
                return
            if e.reason not in REASK or not e.diagnostics:
                raise
            if not run.sent:
                retry = self.reask(req, run.lines, e)
                log.info("live turn %d: re-ask with diagnostics (%s)", turn, e.reason)
            elif run.sent == 1 and self.drawing() and (e.reason in dr.DRAW_REASONS or e.reason == "calc"
                                                       or run.state == "open"):
                # the % block itself failed: the model rewrites it (drawing optional) and goes on
                retry = self.reask_continue(req, run.lines[:run.block_end], e)
                again = _Run(done=list(run.done))
                log.info("live turn %d: re-ask to go on from the %% block (%s)", turn, e.reason)
            elif run.sent == 1:
                # V11-FIX1: a later sentence failed; the block (if any) passed and is kept, the model goes on from
                # the second sentence. v3's calc lines that failed are dropped (v3 has no % line after a sentence).
                bad_calc = e.reason == "calc" and bool(run.calc)
                block = "dropped" if bad_calc else ("kept" if run.calc or run.state != "none" else "none")
                retry = self.reask_next(req, run.lines, e, block=block)
                again = _Run(done=list(run.done), calc=[] if bad_calc else list(run.calc), draw=list(run.draw),
                             state=run.state, figs=run.figs)
                log.info("live turn %d: re-ask to go on from the second sentence (%s)", turn, e.reason)
            else:
                raise
            self.reasks += 1
        if retry is not None:
            try:
                async for item in self._attempt(chat, retry, turn, tts, put, end, again, quote, at, lenient=True):
                    yield item
            except Fallback as e:
                if not self._trim(turn, again, e):
                    raise

    def _trim(self, turn: int, run: _Run, e: Fallback) -> bool:
        """V11-FIX1 (§15 item 1): a fixable failure once the acknowledgement and at least one more sentence went out.
        The failing sentence (and anything after it) is dropped and the answer ends there, without ``_fallback``:
        what went out compiled on its own (each sentence is compiled with only the ones before it), and a figure is
        sent right before the first sentence citing it, so one only a dropped sentence cites is never sent. The
        reason is kept in ``trimmed`` (``<last>`` gets its code); the log has the code only."""
        if len(run.done) < 2 or e.reason not in REASK:
            return False
        self.trimmed = e.reason
        log.info("live turn %d: later sentence dropped, answer ends (%s)", turn, e.reason)
        return True

    async def _attempt(self, chat: Any, req: ChatRequest, turn: int, tts: TtsPort | None,
                       put: Callable[[str, bytes, str], str | None], end: float, run: _Run,
                       quote: str | None, at: tuple[str | None, str | None], *,
                       lenient: bool = False) -> AsyncIterator[Utt | LiveFig]:
        q: asyncio.Queue[Any] = asyncio.Queue()
        v4 = self.drawing()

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
                    elif v4 and not signaled and buf.lstrip().startswith("%"):
                        await q.put(_BLOCK)  # v1.1: a % block after the first sentence completes it too
                        signaled = True
                if buf.strip():
                    await q.put(buf)
                await q.put(None)
            except BaseException as e:  # noqa: BLE001 - handed to the consumer
                await q.put(e)

        task = asyncio.create_task(produce())
        loop = asyncio.get_running_loop()
        done = run.done
        # V11-FIX1: a re-ask from the second sentence starts with the block that passed (run.calc / draw / state)
        calc: list[str] = list(run.calc)
        draw: list[str] = list(run.draw)  # v1.1: header and statement lines of the drawing, in the model's order
        section: str | None = None  # v1.1: the header the next % line is under (None: the calc block)
        state = run.state  # v1.1: the % block: none | open | closed
        lines_in_block = 0
        solve: asyncio.Task[list[LiveFig]] | None = None
        figs: list[LiveFig] | None = run.figs  # what the drawing sends, once solved; sent as sentences cite them
        if draw and figs is None:  # kept but not solved yet (the request ended first): solve it again (cache hit)
            solve = asyncio.create_task(asyncio.to_thread(self.presolve, turn, list(done), list(draw), list(calc), at))
            solve.add_done_callback(lambda t: t.cancelled() or t.exception())
        given = strict.given_numbers(self._pkg.problem if self._pkg else "")
        pending: Sentence | None = None
        first = True
        # V11-FIX1: a continue re-ask that writes a sentence already sent again: skip it and its actions
        repeat = {_said(s.say) for s in done}
        skipping = False

        def close_block() -> None:
            nonlocal state, solve
            if state != "open":
                return
            state = "closed"
            if draw:  # presolve: the drawing with the sentences sent so far, while the next sentence is written
                solve = asyncio.create_task(asyncio.to_thread(self.presolve, turn, list(done), list(draw), list(calc), at))
                solve.add_done_callback(lambda t: t.cancelled() or t.exception())

        async def finish(sent: Sentence) -> list[Utt | LiveFig]:
            nonlocal solve, figs, draw
            if solve is not None and figs is None:
                try:
                    figs = await solve
                except Fallback as e:
                    if not lenient or e.reason not in dr.DRAW_REASONS:
                        raise
                    log.info("live turn %d: drawing dropped (%s)", turn, e.reason)
                    self._dropped = True
                    solve, figs, draw = None, None, []
            use = draw if solve is not None or figs is not None else []
            utt = await self._finish(turn, done, sent, tts, put, calc, quote, at, use)
            out: list[Utt | LiveFig] = []
            if figs:
                kept = done[-1]
                for f in list(figs):
                    if dr.cites(f.name, [kept.say, *kept.actions]):
                        out.append(f)
                        figs.remove(f)
            run.sent += 1
            return [*out, utt]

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
                if item is _BLOCK:  # v1.1: the first sentence is complete once a % block follows it
                    if pending is not None and not done:
                        for x in await finish(pending):
                            yield x
                        pending = None
                    continue
                if item is _NEXT:
                    if pending is not None:
                        for x in await finish(pending):
                            yield x
                        pending = None
                        if len(done) == MAX_SENTENCES:
                            break
                    close_block()
                    continue
                run.lines.append(item)
                kind = classify(item)
                if kind == "skip":
                    continue
                if kind == "say" and pending is None and _said(item) in repeat:
                    skipping = True
                    continue
                if skipping and kind == "act":
                    continue
                skipping = False
                if kind == "bad":
                    raise Fallback("sanitize", [f"「{item.strip()[:80]}」：这一行不是 % 演算行、> 讲稿行或 @n 动作行（动词只许 "
                                                f"{' / '.join(QA_VERBS)}）"])
                if kind == "fallback":
                    raise Fallback("model_declined")
                if kind == "calc" and not v4:
                    if pending is not None or done or len(calc) >= MAX_CALC_LINES:
                        raise Fallback("sanitize", [f"「{item.strip()[:80]}」：% 行只能写在第一句讲稿前面，最多 "
                                                    f"{MAX_CALC_LINES} 行"])
                    why = strict.calc_problems(item, given)
                    if why:
                        raise Fallback("calc", [f"「{item.strip()}」：{'、'.join(why)}（只能用 0、1 和题目原文里的数，"
                                                f"别的量用 % let 导入槽位）"])
                    calc.append(item.strip())
                    continue
                if kind == "calc":  # v1.1: one % block, before the first sentence or right after it
                    if state == "closed":
                        raise Fallback("sanitize", [f"「{item.strip()[:80]}」：% 行要写成连续的一块（演算行和画图行放在一起），"
                                                    "写在第一句讲稿前面或者紧跟在第一句后面"])
                    if pending is not None and not done:
                        for x in await finish(pending):
                            yield x
                        pending = None
                    if pending is not None or len(done) > 1:
                        raise Fallback("sanitize", [f"「{item.strip()[:80]}」：% 块只能写在第一句讲稿前面，或者紧跟在第一句后面"])
                    state = "open"
                    lines_in_block += 1
                    run.block_end = len(run.lines)
                    if lines_in_block > LIVE_BLOCK_MAX:
                        raise Fallback("draw" if draw else "calc",
                                       [f"% 块最多 {LIVE_BLOCK_MAX} 行（头行、演算行、画图语句都算）；画不下就少画，或者不画"])
                    h = dr.header(item)
                    if h is not None:
                        section = h[0]
                        if h[0] != "calc":
                            draw.append(item.strip())
                        continue
                    if section in ("on", "fig"):
                        if strict.calc_problems(item, given):
                            raise Fallback("draw", [f"「{item.strip()}」：画图行里的数不在题目原文里（只能用 0、1 和题目原文里的数，"
                                                    f"别的量用事实槽位，如 h=W.hc）"])
                        draw.append(item.strip())
                        continue
                    if len(calc) >= MAX_CALC_LINES:
                        raise Fallback("calc", [f"「{item.strip()[:80]}」：演算行最多 {MAX_CALC_LINES} 行"])
                    why = strict.calc_problems(item, given)
                    if why:
                        raise Fallback("calc", [f"「{item.strip()}」：{'、'.join(why)}（只能用 0、1 和题目原文里的数，"
                                                f"别的量用 % let 导入槽位）"])
                    calc.append(item.strip())
                    continue
                if kind == "act":
                    if pending is None:
                        raise Fallback("sanitize", [f"「{item.strip()[:80]}」：动作行要跟在它那句讲稿下面"])
                    pending.actions.append(item.strip())
                    continue
                # a new sentence: the previous one is complete
                close_block()
                if pending is not None:
                    for x in await finish(pending):
                        yield x
                    if len(done) == MAX_SENTENCES:
                        pending = None
                        break
                pending = Sentence(item.strip())
                if len(_SAY.match(pending.say).group(1)) > MAX_SAY_CHARS:  # type: ignore[union-attr]
                    raise Fallback("too_long", [f"「{pending.say[:40]}…」：一句讲稿不能超过 {MAX_SAY_CHARS} 个字"])
            if pending is not None and len(done) < MAX_SENTENCES:
                for x in await finish(pending):
                    yield x
            if not done:
                raise Fallback("empty")
        finally:
            task.cancel()
            if solve is not None and not solve.done():
                solve.cancel()
            # V11-FIX1: the block as it stands, for a re-ask that keeps it (figs: solved, not sent)
            run.calc, run.draw, run.state = list(calc), list(draw), state
            run.figs = figs

    async def _finish(self, turn: int, done: list[Sentence], sent: Sentence, tts: TtsPort | None,
                      put: Callable[[str, bytes, str], str | None], calc: Sequence[str] = (),
                      quote: str | None = None, at: tuple[str | None, str | None] = (None, None),
                      draw: Sequence[str] = ()) -> Utt:
        # compile + vet first: the only way a sentence gets to a voice engine (module docstring, v0.8)
        extra = {"draw": list(draw)} if draw else {}  # v1.1: without a drawing the v1.0 call
        utt, kept = await asyncio.to_thread(self.compile_sentence, turn, list(done), sent,
                                            calc=list(calc), quote=quote, at=at, **extra)
        compiled_at = time.monotonic()
        done.append(kept)
        marks = vet_counts(utt)
        if marks["ok"] or marks["open"]:
            log.info("live turn %d: sentence %d vet ok=%d open=%d", turn, len(done), marks["ok"], marks["open"])
        streams = STREAM_SINK.get()
        if streams is not None and can_stream(tts):
            return await self.voice_stream(utt, tts, put, streams, compiled_at)  # type: ignore[arg-type]
        return await self.voice(utt, tts, put)

    @classmethod
    async def voice_stream(cls, utt: Utt, tts: StreamTtsPort, put: Callable[[str, bytes, str], str | None],
                           streams: LiveStreams, compiled_at: float | None = None) -> Utt:
        """v0.8: start streaming the voice of the compiled sentence ``utt`` and return it baked on interpolated
        timing (``audio`` null), as ``live.utt{stream}`` carries it. The provider request starts before the bake."""
        import boardscript

        job = streams.open(utt, tts, lambda: cls.voice(utt, tts, put),  # type: ignore[arg-type]
                           compiled_at if compiled_at is not None else time.monotonic())
        job.utt = await asyncio.to_thread(boardscript.bake_utt, utt)
        return job.utt


def _said(line: str) -> str:
    """The words of a ``> …`` line (V11-FIX1: to know a sentence already sent when a re-ask writes it again)."""
    m = _SAY.match(line.strip())
    return m.group(1).strip() if m else line.strip()


def _for_model(diags: Sequence[str], text: Sequence[str]) -> list[str]:
    """Compiler diagnostics addressed by the answer's own line instead of a line number of the spliced script."""
    out = []
    for d in diags:
        m = _DIAG_LINE.match(d)
        n = int(m.group(1)) if m else 0
        line = text[n - 1].strip() if 0 < n <= len(text) else ""
        msg = d[m.end():].strip() if m else d
        out.append(f"「{line}」：{msg}" if line else msg)
    return out


__all__ = ["LAST_CODE", "REASK", "STREAM_SINK", "TASK_V4", "Fallback", "LiveAnswerer", "LiveStreams", "Package",
           "ProviderError", "StreamedUtt", "block_lines", "calc_lines", "can_stream", "classify", "draw_lines",
           "load_package", "needed_calc", "quote_line", "splice", "without_polls"]
