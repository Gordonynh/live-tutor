"""Per-operator time limit.

SymPy is pure Python and cannot be cancelled cooperatively, so each operator runs in a short-lived
worker thread. If it overruns, an exception is injected into that thread (it lands at the next
bytecode boundary, which is enough for SymPy) and the caller gets ``KernelTimeout``. This works from
any thread, unlike ``signal.alarm`` (main thread only), so the kernel can be called from a FastAPI
worker. Worker threads get a large stack because SymPy recurses deeply and macOS gives secondary
threads only 512 KB.
"""

from __future__ import annotations

import ctypes
import threading
from typing import Callable, TypeVar

from .errors import KernelTimeout

T = TypeVar("T")
_STACK_BYTES = 64 * 1024 * 1024
_stack_lock = threading.Lock()


class _Abort(BaseException):
    """Injected into an overrunning worker. BaseException so library ``except Exception`` won't eat it."""


def call_with_timeout(fn: Callable[[], T], seconds: float | None, label: str = "op") -> T:
    """Run ``fn()``; raise ``KernelTimeout`` if it takes longer than ``seconds`` (None/<=0: no limit)."""
    if not seconds or seconds <= 0:
        return fn()
    box: dict[str, object] = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except _Abort:
            pass
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller
            box["e"] = e

    with _stack_lock:
        old = threading.stack_size(_STACK_BYTES)
        try:
            t = threading.Thread(target=run, name=f"kernel-op:{label}", daemon=True)
            t.start()
        finally:
            threading.stack_size(old)
    t.join(seconds)
    if t.is_alive():
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(t.ident), ctypes.py_object(_Abort))
        t.join(0.5)
        raise KernelTimeout(label, seconds)
    if "e" in box:
        raise box["e"]  # type: ignore[misc]
    return box["v"]  # type: ignore[return-value]
