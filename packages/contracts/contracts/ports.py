"""Cross-package Python ports (not exported to JSON Schema / TS)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from pydantic import BaseModel

from .kernel import AnyScene, Call, Claim, KernelResult, VetBasis, VetVerdict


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

    # v0.5 (docs/V05-ARCH.md §2.4.1). Declared for type checkers only: ``isinstance(k, KernelPort)`` keeps
    # checking ``evaluate`` and ``holds`` alone, so a v0.4 kernel or test stub still is a KernelPort for the
    # exact tier. Code that needs vet (the general tier) checks ``isinstance(k, VetPort)``.
    if TYPE_CHECKING:
        def vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]:
            """See ``VetPort.vet``."""
            ...


@runtime_checkable
class VetPort(Protocol):
    """The vet method of ``KernelPort`` (v0.5) as its own runtime-checkable protocol."""

    def vet(self, basis: VetBasis, claims: list[Claim], budget_ms: int) -> list[VetVerdict]:
        """Check the claims of one lesson (or one live answer) against ``basis``. Returns exactly one
        verdict per claim, in the order of ``claims`` (``VetVerdict.claim`` = ``Claim.id``). Never raises for
        a claim that cannot be read or decided: that claim is ``open`` with a ``why``. ``budget_ms`` bounds
        the whole call (prep 20000, live 800 per sentence, §2.4.4); claims not reached in time are
        ``open`` / ``timeout``; per-claim limits (prep 400 ms, live 300 ms) are the kernel's. A claim whose
        ``prev`` is not an earlier claim of the same call is ``open`` / ``premise``. Results may be cached
        by (basis fingerprint, normalised claim text)."""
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
