"""Exact geometry kernel (WP1): ``Scene`` -> ``KernelResult``.

    from kernel import Kernel, KernelError, evaluate, holds
    result = evaluate(scene)             # contracts.Scene or its dict form
    ok = holds(scene, Call(fn="perp", args=["DE", "PC"]))   # True / False / None

``Kernel`` satisfies ``contracts.KernelPort``. See docs/handoff/WP1.md.
"""

from .engine import Kernel, Solved, evaluate, holds
from .errors import KernelError, KernelTimeout

__all__ = ["Kernel", "KernelError", "KernelTimeout", "Solved", "evaluate", "holds"]
