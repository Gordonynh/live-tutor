"""Kernel exceptions. Every error that comes from bad script input carries the source ``line``."""

from __future__ import annotations


class KernelError(Exception):
    """Bad input (unknown point, degenerate construction, unsupported template…).

    ``line`` is the 1-based source line of the offending statement (``None`` if unknown);
    ``str(err)`` is ``"line 9: …"`` so it can be sent straight back to the script author.
    """

    def __init__(self, msg: str, line: int | None = None):
        self.msg = msg
        self.line = line
        super().__init__(f"line {line}: {msg}" if line is not None else msg)


class KernelTimeout(KernelError):
    """One operator exceeded its time budget."""

    def __init__(self, label: str, seconds: float, line: int | None = None):
        self.label = label
        self.seconds = seconds
        super().__init__(f"{label}: timed out after {seconds:g}s", line)
