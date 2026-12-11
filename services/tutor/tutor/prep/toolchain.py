"""Thin adapters over the script compiler (``boardscript``, WP2) and the math kernel
(``kernel``, WP1), both imported in-process. The prep pipeline only sees ``Toolchain``.

v0.5 (docs/V05-ARCH.md §2.3.1, §2.4): ``MemoKernel`` passes the vet layer through (``vet``, only when the
inner kernel has it) and keeps verdicts per claim; ``compile(..., dual=DualMark(...))`` marks the answer
of a calc block whose second reading (``dual@v1``) did not agree: ``CalcFig.dual`` and the answer fact's
``Fact.vet = "open"`` / ``vet_why = "model"`` are written into the kernel result *before* the compiler
sees it, so the compiler only has to read ``Fact.vet``. ``same_answer`` (optional on a toolchain)
compares the two readings with the kernel (``kernel.calc.same_answer``, WP5-B).
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Literal, Protocol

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
        ``mark_dual`` to that block's kernel result before compiling against it."""
        ...

    def bake(self, lesson: Lesson, voiced: dict[str, TtsResult]) -> Lesson:
        """Align ops to the word timings of the voiced utterances (``Utt.id`` → result).
        Utterances that are not in ``voiced`` keep / get the interpolated silent timeline."""
        ...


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
    changes one line re-vets only what that line can affect. Timeouts are never kept."""

    def __init__(self, inner: KernelPort, size: int = 64, vet_size: int = 4096):
        self.inner = inner
        self.size, self.vet_size = size, vet_size
        self._cache: OrderedDict[str, KernelResult] = OrderedDict()
        self._verdicts: OrderedDict[str, VetVerdict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0
        self.vet_hits = self.vet_misses = 0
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
            with self._lock:
                self.vet_misses += len(todo)
                for c, v in zip(asked, verdicts):
                    if c.id not in got:
                        got[c.id] = v
                    if v.why != "timeout":
                        self._verdicts[keys[c.id]] = v
                while len(self._verdicts) > self.vet_size:
                    self._verdicts.popitem(last=False)
        with self._lock:
            self.vet_hits += len(claims) - len(todo)
        return [got[c.id].model_copy(update={"claim": c.id}) for c in claims]


class BoardScriptToolchain:
    """The real thing: ``boardscript.compile`` / ``bake`` with an in-process kernel."""

    name = "boardscript"

    def __init__(self, kernel: KernelPort):
        self.kernel = kernel

    def compile(self, src, materials, *, problem_text=None, strict=True, dual: DualMark | None = None) -> Compiled:
        import boardscript

        kernel = DualKernel(self.kernel, dual) if dual is not None else self.kernel
        try:
            out = boardscript.compile_detailed(
                src,
                kernel,
                [b.index for b in materials.values()],
                problem_text=problem_text,
                materials={alias: b.material for alias, b in materials.items()},
                strict_checks=strict,
                strict_quotes=True,  # FIX3 §1: a script that quotes Aa where the material says aa is not this problem's
                # FIX5 #10: rule G4 (too many open claims) is an error in the early rounds, a warning in the last
                open_rule="error" if strict else "warn",
            )
        except boardscript.ScriptError as e:
            raise ScriptError([str(d) for d in e.diags]) from e
        except Exception as e:  # noqa: BLE001 - model input must never crash prep (V05-A §6.2)
            log.exception("compiler crashed on a script")
            raise ScriptError([f"第1行 编译器处理不了这份脚本（{type(e).__name__}）：这种写法暂时不支持，请换一种写法"]) from e
        return Compiled(out.lesson, dict(out.results))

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


def load_toolchain(memo: bool = True) -> Toolchain:
    """The real compiler with an in-process kernel; ``memo`` keeps solved scenes (``MemoKernel``)."""
    from kernel import Kernel  # imports SymPy: keep it off the module import path

    return BoardScriptToolchain(MemoKernel(Kernel()) if memo else Kernel())
