"""Cross-package Python ports (not exported to JSON Schema / TS)."""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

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
    # v0.4: where ``words`` came from: the engine itself, or transcribing the audio with an STT model
    # that returns word timestamps (docs/V04-ARCH.md §5.2). Meaningless when ``words`` is empty.
    timing: Literal["engine", "aligned"] = "engine"


class SttResult(BaseModel):
    """v0.4 (docs/V04-ARCH.md §5.3). Times in ms from the start of the clip."""

    text: str
    words: list[TtsWord] = []  # only when asked for and the model gives them
    dur: int | None = None
    language: str | None = None


@runtime_checkable
class KernelPort(Protocol):
    def evaluate(self, scene: AnyScene) -> KernelResult:
        """Solve one fig block of any kind (a member of ``AnyScene``). Raises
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


@runtime_checkable
class SttPort(Protocol):
    """Server speech recognition (v0.4). Replaces ``tutor.voice.asr.AsrPort``. Never stores the audio."""

    name: str

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False) -> SttResult:
        """``words=True`` asks for word timestamps (verbose_json + timestamp_granularities=word);
        raises if the model cannot give them. Failures raise ``tutor.providers.ProviderError``."""
        ...
