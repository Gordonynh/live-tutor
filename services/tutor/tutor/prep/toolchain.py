"""Thin adapters over the script compiler (``boardscript``, WP2) and the math kernel
(``kernel``, WP1), both imported in-process. The prep pipeline only sees ``Toolchain``.

v0.5 (docs/V05-ARCH.md §2.3.1, §2.4): ``MemoKernel`` passes the vet layer through (``vet``, only when the
inner kernel has it) and keeps verdicts per claim; ``compile(..., dual=DualMark(...))`` marks the answer
of a calc block whose second reading (``dual@v1``) did not agree: ``CalcFig.dual`` and the answer fact's
``Fact.vet = "open"`` / ``vet_why = "model"`` are written into the kernel result *before* the compiler
sees it, so the compiler only has to read ``Fact.vet``. ``same_answer`` (optional on a toolchain)
compares the two readings with the kernel (``kernel.calc.same_answer``, WP5-B).

v0.6 (§4.2, §9.2 WP6-M): ``boardLint``. After a strict compile succeeds, ``BoardScriptToolchain`` lays the lesson
out once in Node (``scripts/board-lint.mjs``, a subprocess fed on stdin) and turns every problem (a formula MathJax
cannot typeset, a formula that must shrink below 0.6, a table whose text must shrink below 0.8, a piece wider than
the column) into a ``ScriptError`` diagnostic on the script line of its op, so it goes into the repair loop like a
compile error. A non-strict compile (the last repair round, every live answer) is not linted. When Node or the
script cannot run, the lesson passes unlinted (the board still shows it, only less well).
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

from contracts import Claim, Fact, KernelPort, KernelResult, Lesson, TtsResult, VetBasis, VetVerdict

from .materials import MaterialBundle

log = logging.getLogger("tutor.prep")


class ScriptError(Exception):
    """The script did not compile. ``diagnostics`` are human/model readable, with line numbers."""

    def __init__(self, diagnostics: list[str]):
        super().__init__("\n".join(diagnostics))
        self.diagnostics = diagnostics


@dataclass(frozen=True)
class DualMark:
    """Result of the second reading of a calc block's answer (v0.5, docs/V05-ARCH.md §2.3.1)."""

    fig: str  # the calc block, "W"
    fact: str  # the answer's fact name, "s10"
    result: Literal["agree", "differ", "skipped"]
    value: str | None = None  # FIX5 #3: the answer's exact form the two readings agreed on


def _same_exact(a: str, b: str) -> bool:
    return "".join(a.split()) == "".join(b.split())


def mark_dual(res: KernelResult, mark: DualMark) -> KernelResult:
    """``res`` with the dual result written in: ``CalcFig.dual``; for differ / skipped also the answer
    fact's ``vet = "open"``, ``vet_why = "model"`` (rather mark too much than too little). FIX5 #3: an
    ``agree`` holds only for the value that was agreed on: a compiled answer fact that is missing or has
    another exact form is ``differ``."""
    if res.name != mark.fig or getattr(res.fig, "kind", None) != "calc":
        return res
    res = res.model_copy(deep=True)
    fact = res.facts.get(mark.fact)
    result = mark.result
    if result == "agree" and mark.value is not None and (fact is None or not _same_exact(fact.exact, mark.value)):
        result = "differ"
    res.fig.dual = result  # type: ignore[union-attr]
    if fact is not None and result != "agree":
        fact.vet, fact.vet_why = "open", "model"
    return res


def compiled_dual(compiled: "Compiled", mark: DualMark | None) -> str | None:
    """The dual result as the compiled lesson carries it (``mark_dual`` may have turned agree into differ)."""
    if mark is None:
        return None
    res = compiled.kernel.get(mark.fig)
    got = getattr(getattr(res, "fig", None), "dual", None) if res is not None else None
    return got or mark.result


class DualKernel:
    """A kernel for one compile: ``evaluate`` of the marked calc block comes back with ``mark_dual``
    applied. ``holds`` and ``vet`` (when the inner kernel has it) are passed through."""

    def __init__(self, inner: KernelPort, mark: DualMark):
        self.inner, self.mark = inner, mark
        if callable(getattr(inner, "vet", None)):
            self.vet = inner.vet  # type: ignore[attr-defined]

    def evaluate(self, scene) -> KernelResult:
        res = self.inner.evaluate(scene)
        return mark_dual(res, self.mark) if getattr(scene, "name", None) == self.mark.fig else res

    def holds(self, scene, rel):
        return self.inner.holds(scene, rel)


def plain_same(a: Fact, b: Fact) -> bool:
    """Fallback comparison of two answers when the toolchain has no kernel comparison: the SymPy ``str()``
    forms must be identical. It can only call equal answers different (the answer is then marked 未核验),
    never the other way round."""
    return a.kind == b.kind and "".join(a.exact.split()) == "".join(b.exact.split())


@dataclass
class Compiled:
    lesson: Lesson  # unbaked: silent timeline
    kernel: dict[str, KernelResult] = field(default_factory=dict)  # fig name -> solved scene


class Toolchain(Protocol):
    name: str

    def compile(self, src: str, materials: dict[str, MaterialBundle], *, problem_text: str | None = None,
                strict: bool = True) -> Compiled:
        """``.bs`` → Lesson. ``materials`` is keyed by script alias (``D1``), in ``use`` order.
        ``problem_text`` is the "original problem" of rule 2. ``strict=False`` turns a ``check``
        mismatch into a warning (kernel value wins, rule 6). Raises ScriptError.

        v0.5: prep passes ``dual=DualMark(...)`` (keyword) only for a general-tier lesson whose calc
        answer was read twice; a toolchain that writes general lessons must accept it and apply
        ``mark_dual`` to that block's kernel result before compiling against it.

        v0.6: ``BoardScriptToolchain`` also takes ``partial=True`` (a streamed lesson compiled stanza by stanza,
        WP6-L) and ``vet_budget_ms`` (the vet budget of a live answer, WP6-K), and lints the board of a strict
        compile (``boardLint``): its problems are raised as ScriptError diagnostics with script lines."""
        ...

    def bake(self, lesson: Lesson, voiced: dict[str, TtsResult]) -> Lesson:
        """Align ops to the word timings of the voiced utterances (``Utt.id`` → result).
        Utterances that are not in ``voiced`` keep / get the interpolated silent timeline."""
        ...


def _deadline_hit() -> bool:
    """``kernel.guard.deadline_hit()`` without importing the kernel (and SymPy) here: a deadline can only be set
    through ``kernel.guard``, so while that module is not loaded there is none."""
    guard = sys.modules.get("kernel.guard")
    return bool(guard is not None and guard.deadline_hit())


class MemoKernel:
    """A kernel whose ``evaluate`` results are kept per scene (v0.4, docs/V04-ARCH.md §4.2).

    The live answerer compiles the whole lesson script again for every sentence of a model answer,
    and the prep repair loop compiles the same fig blocks several times; the scene is the same each
    time, so its solution is too. The key is the scene's JSON (every statement with its line), so a
    changed statement is a different scene. ``holds`` is passed through: it is cheap once the
    kernel has the scene, and it is what checks a relation mark the answer makes up.
    Results are returned as deep copies: a caller that edits one cannot change the cache.

    v0.5: ``vet`` exists only when the inner kernel has it (so ``isinstance(memo, VetPort)`` says
    whether vetting is possible). Verdicts are kept per claim under (fingerprint of the basis, the
    claim's normalised text, the keys of the claims before it in its chain): a repair round that
    changes one line re-vets only what that line can affect. Timeouts are never kept.

    v1.1 (docs/V11-ARCH.md §4.7, WP11-3): nothing computed while a kernel deadline (``kernel.guard.deadline``) cut
    an operator short is kept, scene or verdict (``kernel.guard.deadline_hit()``): a half-solved result must not be
    handed to a later answer. Such an ``evaluate`` still counts as a miss; ``cut`` counts them."""

    def __init__(self, inner: KernelPort, size: int = 64, vet_size: int = 4096):
        self.inner = inner
        self.size, self.vet_size = size, vet_size
        self._cache: OrderedDict[str, KernelResult] = OrderedDict()
        self._verdicts: OrderedDict[str, VetVerdict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0
        self.vet_hits = self.vet_misses = 0
        self.cut = 0
        if callable(getattr(inner, "vet", None)):
            self.vet = self._vet

    @staticmethod
    def _key(scene) -> str:
        dump = getattr(scene, "model_dump_json", None)
        return dump() if dump else repr(scene)

    def evaluate(self, scene) -> KernelResult:
        key = self._key(scene)
        with self._lock:
            got = self._cache.get(key)
            if got is not None:
                self._cache.move_to_end(key)
                self.hits += 1
                return got.model_copy(deep=True)
        res = self.inner.evaluate(scene)  # KernelError propagates and is not cached
        with self._lock:
            self.misses += 1
            if _deadline_hit():  # solved under a deadline that cut something short: not kept
                self.cut += 1
                return res
            self._cache[key] = res.model_copy(deep=True)
            while len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return res

    def holds(self, scene, rel):
        return self.inner.holds(scene, rel)

    @staticmethod
    def _claim_keys(basis: VetBasis, claims: list[Claim]) -> dict[str, str]:
        base = hashlib.sha256(basis.model_dump_json().encode()).hexdigest()
        keys: dict[str, str] = {}
        for c in claims:  # ``prev`` points at an earlier claim of the same call, or the verdict is "premise"
            prev = keys.get(c.prev, "missing") if c.prev else ""
            text = json.dumps([c.kind, ["".join(p.split()) for p in c.parts], c.join, c.ref, prev], ensure_ascii=False)
            keys[c.id] = hashlib.sha256(f"{base}|{text}".encode()).hexdigest()
        return keys

    def _vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]:
        keys = self._claim_keys(basis, claims)
        with self._lock:
            got = {c.id: self._verdicts[keys[c.id]] for c in claims if keys[c.id] in self._verdicts}
            for c in claims:
                if c.id in got:
                    self._verdicts.move_to_end(keys[c.id])
        todo = [c for c in claims if c.id not in got]
        if todo:
            by_id = {c.id: c for c in claims}
            need: set[str] = set()
            for c in todo:  # a claim is judged together with the steps before it in its chain
                while c is not None and c.id not in need:
                    need.add(c.id)
                    c = by_id.get(c.prev) if c.prev else None
            asked = [c for c in claims if c.id in need]
            verdicts = self.inner.vet(basis, asked, budget_ms)  # type: ignore[attr-defined]
            keep = not _deadline_hit()
            with self._lock:
                self.vet_misses += len(todo)
                for c, v in zip(asked, verdicts):
                    if c.id not in got:
                        got[c.id] = v
                    if keep and v.why != "timeout":
                        self._verdicts[keys[c.id]] = v
                while len(self._verdicts) > self.vet_size:
                    self._verdicts.popitem(last=False)
        with self._lock:
            self.vet_hits += len(claims) - len(todo)
        return [got[c.id].model_copy(update={"claim": c.id}) for c in claims]


# ---------------------------------------------------------------- v0.6 boardLint (WP6-M)

REPO = Path(__file__).resolve().parents[4]
LINT_SCRIPT = REPO / "scripts" / "board-lint.mjs"


@dataclass(frozen=True)
class BoardProblem:
    """One problem of ``boardLint`` (``LintProblem`` in ``packages/board-runtime/src/lint.ts``)."""

    op: str  # the op at fault: "b3.u2.1", "poll.k1.ask.u1.1", "qa.why.u1.2"
    code: Literal["math_failed", "math_scale", "tab_shrink", "unit_wide"]
    value: float  # math_scale: the scale; tab_shrink: size ÷ normal size; unit_wide: width px; math_failed: 0
    limit: float  # 0.6 / 0.8 / the column's inner width px
    what: str  # the formula, word, cell or option at fault (≤ 60 code points)
    cell: tuple[int, int] | None = None  # tab_shrink: (row, column), 0-based
    letter: str | None = None  # math_scale of a choice option


class BoardLint:
    """Runs ``node scripts/board-lint.mjs -`` on a lesson and returns its problems; ``None`` when it could not run
    (no Node, a crash, a timeout): the caller then lets the lesson pass. The lesson goes in on stdin (never to
    disk) with the polls' ``key`` left out; nothing of the lesson is logged. Results are kept per lesson JSON
    (the repair loop and the live answerer compile the same script again)."""

    def __init__(self, node: str | None = None, script: Path = LINT_SCRIPT, timeout_s: float = 20.0, size: int = 64):
        self.node = node if node is not None else shutil.which("node")
        self.script, self.timeout_s, self.size = script, timeout_s, size
        self._cache: OrderedDict[str, list[BoardProblem]] = OrderedDict()
        self._lock = threading.Lock()
        self.runs = self.hits = self.failures = 0
        self._warned = False

    @property
    def available(self) -> bool:
        return bool(self.node) and self.script.is_file()

    @staticmethod
    def payload(lesson: Lesson) -> str:
        """The lesson as the lint reads it: everything but the polls' answer keys."""
        data = lesson.model_dump(mode="json")
        for poll in data.get("polls") or []:
            poll.pop("key", None)
        return json.dumps(data, ensure_ascii=False, sort_keys=True)

    def _skip(self, why: str) -> None:
        self.failures += 1
        if not self._warned:  # once per instance: a missing Node would otherwise log on every compile
            self._warned = True
            log.warning("board lint skipped: %s", why)

    def run(self, lesson: Lesson) -> list[BoardProblem] | None:
        sentences = [u for st in lesson.stanzas for u in st.utts] + [u for qa in lesson.qas for u in qa.utts]
        sentences += [u for p in lesson.polls or [] for g in (p.ask, p.hint, p.right or [], p.reveal or []) for u in g]
        if not any(u.ops for u in sentences):  # nothing on the board (a fig probe): nothing to lay out
            return []
        if not self.available:
            self._skip("node or scripts/board-lint.mjs not found")
            return None
        text = self.payload(lesson)
        key = hashlib.sha256(text.encode()).hexdigest()
        with self._lock:
            got = self._cache.get(key)
            if got is not None:
                self._cache.move_to_end(key)
                self.hits += 1
                return list(got)
        try:
            out = subprocess.run([self.node, str(self.script), "-"], input=text.encode(), capture_output=True,
                                 timeout=self.timeout_s, cwd=str(REPO), check=False)
        except (OSError, subprocess.TimeoutExpired) as e:  # run() kills the child on a timeout
            self._skip(type(e).__name__)
            return None
        if out.returncode not in (0, 1):
            self._skip(f"exit {out.returncode}")
            return None
        try:
            report = json.loads(out.stdout)
            problems = [BoardProblem(op=p["op"], code=p["code"], value=float(p["value"]), limit=float(p["limit"]),
                                     what=str(p.get("what", "")),
                                     cell=tuple(p["cell"]) if p.get("cell") else None,  # type: ignore[arg-type]
                                     letter=p.get("letter"))
                        for p in report["problems"]]
        except (ValueError, KeyError, TypeError) as e:
            self._skip(f"unreadable report ({type(e).__name__})")
            return None
        with self._lock:
            self.runs += 1
            self._cache[key] = list(problems)
            while len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return problems


def op_lines(script: Any, lesson: Lesson) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """Script line of every op of ``lesson`` compiled from ``script`` (a parsed ``boardscript.Script``), and the line
    of every choice option ``(card op id, letter)``. An op sits on its action line when the sentence produced one op
    per action (the usual case), else on the line of its ``>`` sentence; a choice card on its ``poll`` line."""
    utts: dict[str, Any] = {}
    for st in lesson.stanzas:
        utts.update((u.id, u) for u in st.utts)
    for qa in lesson.qas:
        utts.update((u.id, u) for u in qa.utts)
    for poll in lesson.polls or []:
        for group in ("ask", "hint", "right", "reveal"):
            utts.update((u.id, u) for u in getattr(poll, group) or [])
    sections: list[tuple[str, list, Any]] = [(sec.id, sec.says, None) for sec in script.stanzas]
    sections += [(f"qa.{sec.id}", sec.says, None) for sec in script.qas]
    for pb in script.polls:
        sections += [(f"poll.{pb.id}.{group}", getattr(pb, group), pb) for group in ("ask", "right", "hint", "reveal")]
    lines: dict[str, int] = {}
    opts: dict[tuple[str, str], int] = {}
    for prefix, says, pb in sections:
        for i, say in enumerate(says, 1):
            utt = utts.get(f"{prefix}.u{i}")
            if utt is None:
                continue
            acted = [op for op in utt.ops if op.k != "poll"]
            same = len(acted) == len(say.actions)
            for n, op in enumerate(acted):
                lines[op.id] = say.actions[n].line if same else say.line
            for op in utt.ops:
                if op.k == "poll" and pb is not None:
                    lines[op.id] = pb.line
                    opts.update(((op.id, o.letter), o.line) for o in pb.opts)
    return lines, opts


def describe_problem(p: BoardProblem) -> str:
    """What the repair model reads about one problem (after "第N行 ")."""
    if p.code == "math_failed":
        return (f"[版面] 公式排不出来（MathJax 解析失败），板上只会显示源码：${p.what}$；检查花括号是否配对、命令是否拼对"
                "（只用常见的 LaTeX 数学命令和 \\ce{…}）")
    if p.code == "math_scale":
        where = f"选项 {p.letter} 的值" if p.letter else "这个公式"
        fix = "把选项写短（化简，或改问更短的量）" if p.letter else "在等号或加号处拆成几行 eq（续写行以 = 开头）"
        return f"[版面] {where}太长，要缩到 {p.value:.2f} 倍才放得下（下限 {p.limit:.1f}）：${p.what}$；请{fix}"
    if p.code == "tab_shrink":
        r, c = p.cell or (0, 0)
        return (f"[版面] 表格太宽，字要缩到 {p.value:.2f} 倍（下限 {p.limit:.1f}），最宽的是第{r + 1}行第{c + 1}列「{p.what}」；"
                "请减少列数，或把宽的格子写短（长式子放到表格外的 eq 里）")
    return (f"[版面] 「{p.what}」是一个不能断开的整体，宽 {p.value:.0f}px，超过板面一行的 {p.limit:.0f}px：行内公式请拆短，"
            "或改成单独的 eq 行（可在等号处分成几行）；长的英文或数字串请加空格")


def lint_diagnostics(script: Any, lesson: Lesson, problems: list[BoardProblem]) -> list[str]:
    """The problems as compiler-style diagnostics ``第N行 [版面] …``, in line order (line 1 for an op whose line is
    unknown)."""
    lines, opts = op_lines(script, lesson)
    out: list[tuple[int, str]] = []
    for p in problems:
        line = opts.get((p.op, p.letter), 0) if p.letter else 0
        line = line or lines.get(p.op) or 1
        out.append((line, f"第{line}行 {describe_problem(p)}"))
    return [d for _, d in sorted(out, key=lambda x: x[0])]


class BoardScriptToolchain:
    """The real thing: ``boardscript.compile`` / ``bake`` with an in-process kernel. v0.6: ``board_lint`` (None = off)
    lints the board of every strict compile."""

    name = "boardscript"

    def __init__(self, kernel: KernelPort, board_lint: BoardLint | None = None,
                 pic_gen: Callable[[], bool] | None = None):
        self.kernel = kernel
        self.board_lint = board_lint
        # v0.8 (WP8-G): read at every compile; True keeps the script's ``pic gen`` lines (the settings switch, default
        # off). None = off: the compiler drops those lines with a warning.
        self.pic_gen = pic_gen

    def compile(self, src, materials, *, problem_text=None, strict=True, dual: DualMark | None = None,
                partial: bool = False, vet_budget_ms: int | None = None) -> Compiled:
        import boardscript

        kernel = DualKernel(self.kernel, dual) if dual is not None else self.kernel
        extra: dict[str, Any] = {}
        if partial:  # v0.6 WP6-L: a streamed lesson, stanza by stanza (the compiler's partial=True)
            extra["partial"] = True
        if vet_budget_ms is not None:  # v0.6 WP6-K: a live answer's vet budget
            extra["vet_budget_ms"] = vet_budget_ms
        if self.pic_gen is not None and self._pics_on():
            extra["pic_gen"] = True
        try:
            out = boardscript.compile_detailed(
                src,
                kernel,
                [b.index for b in materials.values()],
                problem_text=problem_text,
                materials={alias: b.material for alias, b in materials.items()},
                strict_checks=strict,
                strict_quotes=True,  # FIX3 §1: a script that quotes Aa where the material says aa is not this problem's
                # Rule G4 (too many open claims) is only a warning: as an error it pushed the writer to turn every
                # spoken step into a checkable formula, a lesson that reads like a form. Wrong steps (bad) still fail.
                open_rule="warn",
                **extra,
            )
        except boardscript.ScriptError as e:
            raise ScriptError([str(d) for d in e.diags]) from e
        except Exception as e:  # noqa: BLE001 - model input must never crash prep (V05-A §6.2)
            log.exception("compiler crashed on a script")
            raise ScriptError([f"第1行 编译器处理不了这份脚本（{type(e).__name__}）：这种写法暂时不支持，请换一种写法"]) from e
        compiled = Compiled(out.lesson, dict(out.results))
        if strict:
            wrong = self.pacing(src, compiled.lesson) + self.lint_board(src, compiled.lesson)
            if extra.get("pic_gen"):
                wrong += self.picture_details(src, compiled.lesson)
            if wrong:
                raise ScriptError(wrong)
        elif extra.get("pic_gen"):
            leaning = self.picture_details(src, compiled.lesson)
            if leaning:  # the last round: the sentence ships, so say so (ids and lines only, never the narration)
                log.warning("prep: %d sentence(s) lean on a generated picture", len(leaning))
        return compiled

    def pictures_on(self) -> bool:
        """FIX8 #6: the settings switch as this toolchain reads it (False when it has none)."""
        return self.pic_gen is not None and self._pics_on()

    def picture_details(self, src: str, lesson: Lesson) -> list[str]:
        """FIX8 #6: narration next to a generated picture that points into it (「看图中左边的…」) as compiler-style
        diagnostics for the repair loop: the picture is only an illustration and may never arrive."""
        from .pictures import detail_utts

        found = detail_utts(lesson)
        if not found:
            return []
        import boardscript

        try:
            lines, _ = op_lines(boardscript.parse(src), lesson)
        except Exception:  # noqa: BLE001 - the check must never crash prep
            lines = {}
        ops = {u.id: [op.id for op in u.ops] for st in lesson.stanzas for u in st.utts}
        out = []
        for uid, pic in found:
            line = next((lines[o] for o in ops.get(uid, []) if o in lines), None) or lines.get(pic or "", 1)
            out.append(f"第{line}行 [插图] 讲稿依赖了生成插图里的细节（插图只作示意，可能没有生成出来）："
                       "不要说「看图中左边的…」，只说「这张图示意了…」，或者把要看的东西用 fig 块画出来")
        return out

    def _pics_on(self) -> bool:
        try:
            return bool(self.pic_gen())  # type: ignore[misc]
        except Exception:  # noqa: BLE001 - an unreadable switch is the default: off
            log.exception("pictures switch unreadable; off")
            return False

    def pacing(self, src: str, lesson: Lesson) -> list[str]:
        """v0.6 pacing check (V05-ARCH §5.2 item 3, ``boardscript.lint.pacing``) on the silent timeline: errors only,
        as diagnostics with script lines (``板书比语速快太多，请拆到下一句`` …). In a model-written lesson they go to
        repair; the last (non-strict) round and live answers are not checked."""
        import boardscript
        from boardscript.lint import pacing

        try:
            diags = pacing(lesson, boardscript.parse(src), strict=True)
        except Exception:  # noqa: BLE001 - the check must never crash prep; the bake still keeps one pen
            log.exception("pacing check failed")
            return []
        wrong = [str(d) for d in diags if d.severity == "error"]
        if wrong:
            log.info("pacing: %d problem(s)", len(wrong))  # counts only
        return wrong

    def lint_board(self, src: str, lesson: Lesson) -> list[str]:
        """v0.6 ``boardLint`` of a compiled lesson: diagnostics ``第N行 [版面] …`` (empty = fine, or lint off / not
        runnable). ``compile`` calls it after every strict compile; WP6-L / WP6-K may call it directly."""
        if self.board_lint is None:
            return []
        problems = self.board_lint.run(lesson)
        if not problems:
            return []
        import boardscript

        log.info("board lint: %d problem(s)", len(problems))  # counts only: no lesson text in logs
        return lint_diagnostics(boardscript.parse(src), lesson, problems)

    def bake(self, lesson, voiced) -> Lesson:
        import boardscript

        return boardscript.bake(lesson, voiced)

    def same_answer(self, a_src: str, a_fig: str, a_name: str, b_src: str, b_name: str = "goal") -> bool | None:
        """v0.5 ``dual@v1``: is ask ``a_name`` of calc block ``a_fig`` in script ``a_src`` the same answer as
        ask ``b_name`` of the (only) calc block of ``b_src``? True / False / None (undecided: treated as
        differ). Raises NotImplementedError when the kernel has no comparison yet (prep then compares the
        exact forms of the two facts)."""
        import boardscript

        try:
            from kernel.calc import same_answer as exact  # type: ignore[import-not-found]
        except ImportError as e:
            raise NotImplementedError("kernel.calc.same_answer") from e
        try:
            a = next(f.scene for f in boardscript.parse(a_src).figs if f.scene.name == a_fig)
            b = next(f.scene for f in boardscript.parse(b_src).figs if f.scene.kind == "calc")
            return exact(a, a_name, b, b_name)
        except Exception:  # noqa: BLE001 - a block that does not solve or parse: undecided
            log.info("same_answer: undecided")
            return None

    def evaluate_figs(self, src: str) -> dict[str, KernelResult]:
        """v0.4: the kernel results of the fig blocks of a script that may have no presentation layer
        yet (the first step of writing an unknown problem). Raises ScriptError on a syntax error;
        a fig the kernel cannot solve is left out (``compile`` reports it with its line)."""
        import boardscript

        try:
            script = boardscript.parse(src)
        except boardscript.ScriptError as e:
            raise ScriptError([str(d) for d in e.diags]) from e
        out: dict[str, KernelResult] = {}
        for fb in script.figs:
            try:
                out[fb.scene.name] = self.kernel.evaluate(fb.scene)
            except Exception:  # noqa: BLE001 - KernelError lives in the kernel package
                continue
        return out


def load_toolchain(memo: bool = True, lint: bool = True) -> Toolchain:
    """The real compiler with an in-process kernel; ``memo`` keeps solved scenes (``MemoKernel``); ``lint`` turns on
    ``boardLint`` for strict compiles (v0.6)."""
    from kernel import Kernel  # imports SymPy: keep it off the module import path

    return BoardScriptToolchain(MemoKernel(Kernel()) if memo else Kernel(), BoardLint() if lint else None)
