"""Cross-package Python ports (not exported to JSON Schema / TS)."""

from __future__ import annotations

from collections.abc import AsyncIterator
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


class TtsChunk(BaseModel):
    """v0.8 (docs/V05-ARCH.md §6.7): one piece of a streamed sentence from ``TtsPort.stream``.

    ``pcm``: PCM16LE mono at ``contracts.session.STREAM_RATE`` (24 kHz), an even number of bytes, following the
    previous chunk without gap or overlap; may be empty when a chunk only brings word boundaries. An adapter whose
    provider sends another rate resamples before yielding. ``words``: boundaries that became known with this chunk
    (not the ones before), ms from the first sample of the sentence, as ``TtsResult.words``; the session collects
    them and maps them onto characters with ``tutor.tts.timing`` for ``live.times``."""

    pcm: bytes = b""
    words: list[TtsWord] = []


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

    # v0.8 (docs/V05-ARCH.md §6.7). Declared for type checkers only, like ``KernelPort.vet``: ``isinstance(t, TtsPort)``
    # keeps checking ``name`` and ``synthesize`` alone, so edge-tts and every v0.7 engine still are TtsPorts. Code that
    # streams checks ``isinstance(t, StreamTtsPort)``.
    if TYPE_CHECKING:
        def stream(self, say: str) -> AsyncIterator[TtsChunk]:
            """See ``StreamTtsPort.stream``."""
            ...


@runtime_checkable
class StreamTtsPort(Protocol):
    """The streaming method of ``TtsPort`` (v0.8) as its own runtime-checkable protocol. Implementations: the
    OpenAI-compatible ``/audio/speech`` with ``response_format: "pcm"`` read in chunks (main), DashScope CosyVoice
    WebSocket and Volcengine V3 SSE (optional adapters, each with a wire-format mock in ``tutor.testing``). edge-tts
    gives MP3 only and stays on the whole-sentence path."""

    name: str

    def stream(self, say: str) -> AsyncIterator[TtsChunk]:
        """Voice one sentence and yield its audio as it is made (an async generator; iterate with ``async for``).
        ``say`` is the final spoken text of a sentence that was **compiled and vetted** (``Utt.say`` of a compiled
        live answer); a model's tokens never go here (tutor/live/answerer.py states it and a test enforces it).
        The first chunk should come as early as the provider allows (the v0.8 target: compiled sentence → first
        audible sample ≤ 300 ms, model time not counted). Ends when the sentence is complete. Raises
        ``tutor.tts.TtsUnavailable`` / ``TtsError`` or ``tutor.providers.ProviderError`` on failure, before or after
        some chunks; the session then voices the sentence with ``synthesize`` if nothing was sent yet, else ends the
        stream early with ``live.sealed``. Closing the iterator early (``aclose()``, the turn was cancelled) must
        stop the provider request. Nothing is written to disk."""
        ...


@runtime_checkable
class SttPort(Protocol):
    """Server speech recognition (v0.4). Replaces ``tutor.voice.asr.AsrPort``. Never stores the audio."""

    name: str

    async def transcribe(self, audio: bytes, mime: str, *, language: str | None = "zh",
                         words: bool = False) -> SttResult:
        """``words=True`` asks for word timestamps (verbose_json + timestamp_granularities=word);
        raises if the model cannot give them. Failures raise ``tutor.providers.ProviderError``."""
        ...


@runtime_checkable
class SttStream(Protocol):
    """One streamed utterance being recognised (v0.7, docs/V05-ARCH.md §6.7; handoff docs/handoff/V07-contracts.md §6).
    Holds the audio in memory only (on its way to the provider); nothing is written to disk or logged, and it is
    dropped on ``close`` / ``abort``. The session keeps its own in-memory copy (at most 20 s) for a whole-utterance
    fallback and drops it with the result. Used by one task at a time, except that ``partials`` is read by a second
    task while the first one feeds."""

    async def feed(self, pcm: bytes) -> None:
        """Raw PCM16LE mono audio at the rate given to ``open``, any even number of bytes (the session passes the
        page's 1024-byte frames as they come). Order is the order of calls. The session never feeds more than
        ``contracts.session.UTTER_MAX_BYTES`` in all. Raises ``tutor.providers.ProviderError`` when the provider
        failed (handshake refused, error event, connection lost); after that only ``abort`` is valid."""
        ...

    def partials(self) -> AsyncIterator[str]:
        """The recogniser's current guess, each time it changes: the whole text so far (not a difference). Ends
        when the stream is closed, aborted or failed; never raises for a provider failure (``feed`` / ``close``
        do). May yield nothing at all. The session throttles to ``asr.partial`` (150 ms); this does not."""
        ...

    async def close(self) -> SttResult:
        """No more audio: finish and return the final transcript (``text`` may be empty; ``dur`` = ms of audio fed).
        Raises ``ProviderError`` on failure (the session may then transcribe its own copy with ``SttPort``).
        The caller bounds it with a timeout and calls ``abort`` if it expires."""
        ...

    async def abort(self) -> None:
        """Drop the audio and the provider connection without a result. Idempotent, never raises, safe after
        ``close`` or a failure."""
        ...


@runtime_checkable
class StreamSttPort(Protocol):
    """Streaming server speech recognition (v0.7, §6.7): implementations are the OpenAI-compatible realtime
    transcription session (main), the DashScope realtime adapter (optional) and a sherpa-onnx stub (local). Each
    networked one has a wire-format mock in ``tutor.testing``."""

    name: str  # e.g. "openai-realtime:gpt-4o-transcribe"; shown in ready.stt

    async def open(self, rate: int = 16000, language: str | None = "zh", *,
                   hotwords: list[str] | None = None) -> SttStream:
        """Start one utterance. ``rate`` is ``contracts.session.UTTER_RATE``; ``hotwords`` are the lesson's terms
        (at most 200 characters in all), passed where the provider has a prompt or vocabulary, else ignored.
        Raises ``ProviderError`` when the provider cannot be reached or refuses; the session then falls back to
        whole-utterance recognition."""
        ...
