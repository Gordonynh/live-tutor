"""FakeModel: scripted responses for tests. Records every request in ``calls``."""

from __future__ import annotations

from typing import AsyncIterator, Callable, Sequence

from . import ModelRequest


class FakeModel:
    name = "fake"

    def __init__(self, responses: Sequence[str | Exception] | Callable[[ModelRequest], str]):
        """``responses``: one entry per call (the last one repeats; an Exception is raised),
        or a function of the request."""
        self.responses = responses
        self.calls: list[ModelRequest] = []

    async def complete(self, req: ModelRequest) -> str:
        self.calls.append(req)
        if callable(self.responses):
            return self.responses(req)
        out = self.responses[min(len(self.calls), len(self.responses)) - 1]
        if isinstance(out, Exception):
            raise out
        return out

    async def stream(self, req: ModelRequest) -> AsyncIterator[str]:
        for line in (await self.complete(req)).splitlines(keepends=True):
            yield line
