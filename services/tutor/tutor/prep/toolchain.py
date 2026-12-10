"""Thin adapters over the script compiler (``boardscript``, WP2) and the math kernel
(``kernel``, WP1), both imported in-process. The prep pipeline only sees ``Toolchain``.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Protocol

from contracts import KernelPort, KernelResult, Lesson, TtsResult

from .materials import MaterialBundle


class ScriptError(Exception):
    """The script did not compile. ``diagnostics`` are human/model readable, with line numbers."""

    def __init__(self, diagnostics: list[str]):
        super().__init__("\n".join(diagnostics))
        self.diagnostics = diagnostics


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
        mismatch into a warning (kernel value wins, rule 6). Raises ScriptError."""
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
    Results are returned as deep copies: a caller that edits one cannot change the cache."""

    def __init__(self, inner: KernelPort, size: int = 64):
        self.inner = inner
        self.size = size
        self._cache: OrderedDict[str, KernelResult] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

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


class BoardScriptToolchain:
    """The real thing: ``boardscript.compile`` / ``bake`` with an in-process kernel."""

    name = "boardscript"

    def __init__(self, kernel: KernelPort):
        self.kernel = kernel

    def compile(self, src, materials, *, problem_text=None, strict=True) -> Compiled:
        import boardscript

        try:
            out = boardscript.compile_detailed(
                src,
                self.kernel,
                [b.index for b in materials.values()],
                problem_text=problem_text,
                materials={alias: b.material for alias, b in materials.items()},
                strict_checks=strict,
                strict_quotes=True,  # FIX3 §1: a script that quotes Aa where the material says aa is not this problem's
            )
        except boardscript.ScriptError as e:
            raise ScriptError([str(d) for d in e.diags]) from e
        return Compiled(out.lesson, dict(out.results))

    def bake(self, lesson, voiced) -> Lesson:
        import boardscript

        return boardscript.bake(lesson, voiced)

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
