"""Thin adapters over the script compiler (``boardscript``, WP2) and the math kernel
(``kernel``, WP1), both imported in-process. The prep pipeline only sees ``Toolchain``.
"""

from __future__ import annotations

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


def load_toolchain() -> Toolchain:
    from kernel import Kernel  # imports SymPy: keep it off the module import path

    return BoardScriptToolchain(Kernel())
