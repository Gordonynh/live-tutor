"""Cross-package Python ports (not exported to JSON Schema / TS)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from .kernel import AnyScene, Call, KernelResult


class TtsWord(BaseModel):
    text: str
    t0: int  # ms
    t1: int  # ms


class TtsResult(BaseModel):
    audio: bytes
    mime: str = "audio/mpeg"
    dur: int  # ms
    words: list[TtsWord]  # empty when the engine gives no boundaries


@runtime_checkable
class KernelPort(Protocol):
    def evaluate(self, scene: AnyScene) -> KernelResult:
        """Solve one fig block of any kind (``Scene`` / ``PlotScene`` / ``ChemScene``). Raises
        ``KernelError`` (kernel package) with ``.line`` on bad input."""
        ...

    def holds(self, scene: AnyScene, rel: Call) -> bool | None:
        """Three-valued check of a relation in the solved scene, same vocabulary as that kind's
        ``prove`` (solid3d: ``perp``, ``parallel``, ``coplanar``, ``eq``). True = proved, False =
        refuted, None = unknown. The compiler uses it before emitting a relation mark (§4.1 rule 3)."""
        ...


@runtime_checkable
class TtsPort(Protocol):
    name: str

    async def synthesize(self, say: str) -> TtsResult: ...
