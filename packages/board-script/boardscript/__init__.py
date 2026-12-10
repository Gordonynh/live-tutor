"""Board-script (``.bs``): parse → compile (through a ``KernelPort``) → bake. MVP-ARCH §4, §9.2;
figure kinds (``FIG_KINDS``) ``solid3d`` / ``plot2d`` / ``chem``: docs/V02-ARCH.md §2; ``pedigree`` /
``mol3d``: docs/V03-ARCH.md §2.

    script = parse(text)                         # AST; script.scenes are the kernel inputs
    lesson = compile(text, kernel, anchors)      # unbaked contracts.Lesson, or ScriptError
    lesson = bake(lesson, {utt_id: TtsResult})   # timeline from TTS words, or interpolated
"""

from .bake import bake, bake_utt
from .compiler import Compiled, compile, compile_detailed, lint
from .errors import Diag, ScriptError
from .nodes import Script
from .parser import FIG_KINDS, parse

__all__ = ["FIG_KINDS", "Compiled", "Diag", "Script", "ScriptError", "bake", "bake_utt", "compile", "compile_detailed",
           "lint", "parse"]
