"""Per-operator time limit, and an optional deadline for a whole stretch of work (v1.1, docs/V11-ARCH.md §4.7).

SymPy is pure Python and cannot be cancelled cooperatively, so each operator runs in a short-lived
worker thread. If it overruns, an exception is injected into that thread (it lands at the next
bytecode boundary, which is enough for SymPy) and the caller gets ``KernelTimeout``. This works from
any thread, unlike ``signal.alarm`` (main thread only), so the kernel can be called from a FastAPI
worker. Worker threads get a large stack because SymPy recurses deeply and macOS gives secondary
threads only 512 KB.

v1.1 (WP11-3): ``with deadline(seconds):`` bounds every operator run under it. ``call_with_timeout`` then
uses the smaller of the operator's own limit and the time left before the deadline; once the deadline has
passed (or has cut an operator short) every later call raises ``KernelTimeout`` at once without running
anything, so the kernels' one retry in fast mode times out immediately as well and the solve fails instead
of coming back degraded. ``deadline_hit()`` says whether the deadline cut something short, so a cache in
front of the kernel (``MemoKernel``) does not keep a result computed under it. The deadline lives in a
``ContextVar``: it belongs to the thread or asyncio task that set it (and is carried into the operator's
worker thread, so nested calls see it too); other threads and tasks are not affected. Outside a deadline
``call_with_timeout`` behaves exactly as before.
"""

from __future__ import annotations

import contextvars
import ctypes
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, TypeVar

from .errors import KernelTimeout

T = TypeVar("T")
_STACK_BYTES = 64 * 1024 * 1024
_stack_lock = threading.Lock()
_ABORT_JOIN_S = 0.5  # how long the caller waits for an aborted worker to unwind
_DEADLINE_ABORT_JOIN_S = 0.05  # the same under a deadline: the caller must be back soon after the deadline


class _Abort(BaseException):
    """Injected into an overrunning worker. BaseException so library ``except Exception`` won't eat it."""


class Deadline:
    """One ``with deadline(...)`` block: its end (``time.monotonic()``), its budget and whether it cut anything."""

    __slots__ = ("end", "seconds", "parent", "hit")

    def __init__(self, end: float, seconds: float, parent: "Deadline | None"):
        self.end, self.seconds, self.parent = end, seconds, parent
        self.hit = False

    def left(self) -> float:
        return self.end - time.monotonic()

    def mark(self) -> None:
        """A cut inside a nested deadline also cut the work of the blocks around it."""
        d: Deadline | None = self
        while d is not None:
            d.hit = True
            d = d.parent


_current: contextvars.ContextVar[Deadline | None] = contextvars.ContextVar("kernel_deadline", default=None)


@contextmanager
def deadline(seconds: float) -> Iterator[Deadline]:
    """Bound every kernel operator run in this block (this thread / task) to end by ``seconds`` from now.

    A nested deadline never extends the one around it. Yields the ``Deadline``; its ``hit`` stays readable
    after the block."""
    parent = _current.get()
    end = time.monotonic() + max(0.0, float(seconds))
    if parent is not None:
        end = min(end, parent.end)
    d = Deadline(end, float(seconds), parent)
    token = _current.set(d)
    try:
        yield d
    finally:
        _current.reset(token)


def deadline_hit() -> bool:
    """True when the current deadline (if any) has cut an operator short or refused one after it passed."""
    d = _current.get()
    return d is not None and d.hit


def call_with_timeout(fn: Callable[[], T], seconds: float | None, label: str = "op") -> T:
    """Run ``fn()``; raise ``KernelTimeout`` if it takes longer than ``seconds`` (None/<=0: no limit).

    Under ``deadline(...)`` the limit is also the time left before the deadline (see the module doc)."""
    dl = _current.get()
    if dl is None:
        if not seconds or seconds <= 0:
            return fn()
        return _threaded(fn, seconds, label, None)
    left = dl.left()
    if dl.hit or left <= 0:
        dl.mark()
        raise KernelTimeout(label, dl.seconds)
    if seconds and 0 < seconds < left:
        return _threaded(fn, seconds, label, None, contextvars.copy_context())  # the operator's own limit binds
    return _threaded(fn, left, label, dl, contextvars.copy_context())


def _threaded(fn: Callable[[], T], seconds: float, label: str, dl: Deadline | None,
              ctx: contextvars.Context | None = None) -> T:
    """``fn()`` in a worker thread for at most ``seconds``. ``dl``: the deadline that set this limit (it is marked
    hit on an overrun, and the error names its budget). ``ctx``: run the worker in this context (a deadline's)."""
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
            t = threading.Thread(target=run if ctx is None else ctx.run, args=() if ctx is None else (run,),
                                 name=f"kernel-op:{label}", daemon=True)
            t.start()
        finally:
            threading.stack_size(old)
    t.join(seconds)
    if t.is_alive():
        if dl is not None:
            dl.mark()
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(t.ident), ctypes.py_object(_Abort))
        t.join(_ABORT_JOIN_S if dl is None else _DEADLINE_ABORT_JOIN_S)
        raise KernelTimeout(label, seconds if dl is None else dl.seconds)
    if "e" in box:
        raise box["e"]  # type: ignore[misc]
    return box["v"]  # type: ignore[return-value]
