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

from ..prep.materials import MaterialBundle, MaterialSource, text_material
from ..prep.prompts import LIVE_MODE, RULES, RULES_GENERAL, cheatsheet, prompt
from ..prep.toolchain import ScriptError, Toolchain
from ..providers.base import ChatMsg, ChatRequest, ProviderError, ResolvedRole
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
REASK = frozenset({"number", "relation", "compile", "vet", "calc", "sanitize", "too_long", "poll"})
# v0.6: the reason code a dropped answer leaves for the next prompt (live@v2 <last>); others leave none
LAST_CODE = {"number": "number", "poll": "number", "relation": "relation", "vet": "vet", "timeout": "timeout",
             "compile": "compile", "calc": "compile", "sanitize": "compile", "too_long": "compile"}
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


def splice(script: str, turn: int, sentences: Sequence[Sentence],
           calc: Sequence[str] = ()) -> tuple[str, list[tuple[int, list[int]]]]:
    """The lesson script with ``qa live<turn>`` appended; for each sentence its say line number and
    its action line numbers (1-based, in the spliced text). v0.6: the ``% `` lines ``calc`` go right under
    the ``qa`` line, before the first sentence (their numbers: ``calc_lines``)."""
    base = script.rstrip("\n").splitlines()
    lines = [*base, "", f"qa live{turn} 现场回答", *calc]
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


def calc_lines(script: str, calc: Sequence[str]) -> list[int]:
    """Line numbers of the ``% `` lines in ``splice(script, …, calc)``."""
    head = len(script.rstrip("\n").splitlines()) + 2
    return list(range(head + 1, head + 1 + len(calc)))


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


class LiveAnswerer:
    """One session's model answers. ``package`` is loaded once (lazily, thread-safe). ``quote`` (v0.6): put the
    student's question on the board at the top of each answer (``jot quote``)."""

    def __init__(self, lesson: Lesson, folder: Path | None, *, toolchain: Callable[[], Toolchain] = shared_toolchain,
                 quote: bool = False, learner: LearnerBlock | None = None):
        self.lesson = lesson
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
                self._toolchain().compile(pkg.script, {ALIAS: pkg.bundle}, problem_text=pkg.problem, strict=False)
        except Exception as e:  # noqa: BLE001
            log.info("live: warm-up compile failed (%s)", type(e).__name__)

    def close_turn(self, reason: str) -> None:
        """Remember how the last answer ended (``ok`` or a Fallback reason) for the next prompt."""
        self.last_reason = None if reason == "ok" else LAST_CODE.get(reason)

    # ------------------------------------------------------------ prompt

    def request(self, r: ResolvedRole, question: str, ctx: Any, history: Sequence[tuple[str, str | None]],
                live_id: str) -> ChatRequest:
        pkg = self.package()
        assert pkg is not None
        p = prompt("live")
        figs = "\n\n".join(pkg.view.figs.values()) or "（没有图）"
        general = pkg.tier == "general"
        values = dict(cheatsheet=cheatsheet("live"), rules=RULES_GENERAL if general else RULES,
                      problem=pkg.problem.strip() or "（无）", figs=figs, facts=facts_table(pkg.results),
                      entities=entity_list(pkg.results))
        if "mode" in p.inputs:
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
            "请用一到三句回答，第一句不超过二十个字：只输出 `%` 演算行（可选，放在最前面）、`> ` 讲稿行和 `@n` 动作行；"
            "答不了就只输出 !fallback。"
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
        fix = (f"<diagnostics>\n{diags}\n</diagnostics>\n\n"
               "上面的回答没有通过检查，还没有播给学生。请改正后重新回答一到三句，第一句不超过二十个字：只输出 `%` 演算行、"
               "`> ` 讲稿行和 `@n` 动作行；改不好就只输出 !fallback。")
        said = "\n".join(lines).strip() or "（空）"
        return replace(req, messages=(*req.messages, ChatMsg(role="assistant", text=said), ChatMsg(role="user", text=fix)))

    # ------------------------------------------------------------ compile one more sentence

    def compile_sentence(self, turn: int, done: list[Sentence], new: Sentence, *, calc: Sequence[str] = (),
                         quote: str | None = None, at: tuple = (None, None)) -> tuple[Utt, Sentence]:
        """Compile ``done + [new]`` spliced into the script; return the new sentence's utterance and
        the form of the sentence that compiled (its actions are dropped when only they were wrong).
        v0.6: ``calc`` are the answer's ``% `` lines, ``quote`` the ``jot quote`` line of the first sentence,
        ``at`` the (stanza, poll[, closed polls]) the student asked at (the polls whose answer must not be said)."""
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
            src, where = splice(pkg.script, turn, [*done, attempt], need)
            say_no, act_nos = where[-1]
            mine = {say_no, *act_nos}
            ours = mine | {n for _, acts in where[:-1] for n in acts} | {s for s, _ in where[:-1]}
            calcs = set(calc_lines(pkg.script, need))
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
                if any(n not in ours | calcs for n in lines):
                    raise Fallback("script_broken") from e  # the lesson itself no longer compiles
                diags = _for_model(e.diagnostics, text)
                if vet_bad:
                    raise Fallback("vet", diags) from e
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

    # ------------------------------------------------------------ the answer

    async def answer(self, chat: Any, req: ChatRequest, turn: int, tts: TtsPort | None,
                     put: Callable[[str, bytes, str], str | None], *, question: str | None = None,
                     ctx: Any = None) -> AsyncIterator[Utt]:
        """Yield compiled, voiced sentences; raise Fallback / ProviderError to stop (the caller plays
        the fallback). The model's stream is read in a task, so it keeps writing while a sentence is
        being compiled and voiced. v0.6: a fixable failure before the first sentence asks once more with
        diagnostics (``REASK``), within the same overall time limit."""
        pkg = self.package()
        quote = quote_line(question, pkg.tier if pkg else "exact") if self.quote else None
        at = (getattr(ctx, "stanza", None), getattr(ctx, "poll", None), tuple(getattr(ctx, "closed", None) or ()))
        end = asyncio.get_running_loop().time() + TOTAL_S
        run = _Run()
        retry: ChatRequest | None = None
        try:
            async for utt in self._attempt(chat, req, turn, tts, put, end, run, quote, at):
                yield utt
        except Fallback as e:
            if run.sent or e.reason not in REASK or not e.diagnostics:
                raise
            log.info("live turn %d: re-ask with diagnostics (%s)", turn, e.reason)
            self.reasks += 1
            retry = self.reask(req, run.lines, e)
        if retry is not None:
            async for utt in self._attempt(chat, retry, turn, tts, put, end, _Run(), quote, at):
                yield utt

    async def _attempt(self, chat: Any, req: ChatRequest, turn: int, tts: TtsPort | None,
                       put: Callable[[str, bytes, str], str | None], end: float, run: _Run,
                       quote: str | None, at: tuple[str | None, str | None]) -> AsyncIterator[Utt]:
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
        done: list[Sentence] = []
        calc: list[str] = []
        given = strict.given_numbers(self._pkg.problem if self._pkg else "")
        pending: Sentence | None = None
        first = True

        async def finish(sent: Sentence) -> Utt:
            utt = await self._finish(turn, done, sent, tts, put, calc, quote, at)
            run.sent += 1
            return utt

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
                        yield await finish(pending)
                        pending = None
                        if len(done) == MAX_SENTENCES:
                            break
                    continue
                run.lines.append(item)
                kind = classify(item)
                if kind == "skip":
                    continue
                if kind == "bad":
                    raise Fallback("sanitize", [f"「{item.strip()[:80]}」：这一行不是 % 演算行、> 讲稿行或 @n 动作行（动词只许 "
                                                f"{' / '.join(QA_VERBS)}）"])
                if kind == "fallback":
                    raise Fallback("model_declined")
                if kind == "calc":
                    if pending is not None or done or len(calc) >= MAX_CALC_LINES:
                        raise Fallback("sanitize", [f"「{item.strip()[:80]}」：% 行只能写在第一句讲稿前面，最多 "
                                                    f"{MAX_CALC_LINES} 行"])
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
                if pending is not None:
                    yield await finish(pending)
                    if len(done) == MAX_SENTENCES:
                        pending = None
                        break
                pending = Sentence(item.strip())
                if len(_SAY.match(pending.say).group(1)) > MAX_SAY_CHARS:  # type: ignore[union-attr]
                    raise Fallback("too_long", [f"「{pending.say[:40]}…」：一句讲稿不能超过 {MAX_SAY_CHARS} 个字"])
            if pending is not None and len(done) < MAX_SENTENCES:
                yield await finish(pending)
            if not done:
                raise Fallback("empty")
        finally:
            task.cancel()

    async def _finish(self, turn: int, done: list[Sentence], sent: Sentence, tts: TtsPort | None,
                      put: Callable[[str, bytes, str], str | None], calc: Sequence[str] = (),
                      quote: str | None = None, at: tuple[str | None, str | None] = (None, None)) -> Utt:
        # compile + vet first: the only way a sentence gets to a voice engine (module docstring, v0.8)
        utt, kept = await asyncio.to_thread(self.compile_sentence, turn, list(done), sent,
                                            calc=list(calc), quote=quote, at=at)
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


__all__ = ["LAST_CODE", "REASK", "STREAM_SINK", "Fallback", "LiveAnswerer", "LiveStreams", "Package", "ProviderError",
           "StreamedUtt", "calc_lines", "can_stream", "classify", "load_package", "needed_calc", "quote_line", "splice",
           "without_polls"]
