"""Session messages on the FastAPI WebSocket ``/ws/session`` (MVP-ARCH §5 as amended by §9.3).
Every frame is one JSON object ``{t, …}``.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model
from .lesson import Utt

PlayState = Literal["playing", "paused", "answering"]

# ------------------------------------------------------------ client -> server


class ClientCaps(Model):
    aec: bool = Field(description="echoCancellation is on for the microphone track")
    route: Literal["local", "rtc"] = Field(description="audio route; v0.1 is always local")
    asr: Literal["speech", "server", "none"] = Field(
        description="speech = browser Web Speech API; server = the page records the question and sends it as "
                    "utter + one binary frame, the server transcribes (docs/V04-ARCH.md §5.3)")
    vad: Literal["silero", "rms", "none"]


class Greet(Model):
    t: Literal["greet"]
    lesson_id: str
    caps: ClientCaps


class Pos(Model):
    """Playback position; sent on change and once a second."""

    t: Literal["pos"]
    stanza: str | None
    utt: str | None
    ms: int = Field(description="audible ms inside utt")
    state: PlayState


class BargeOnset(Model):
    t: Literal["barge.onset"]
    utt: str | None
    ms: int


class Halt(Model):
    t: Literal["halt"]
    by: Literal["vad", "button"]
    utt: str | None
    ms: int


class Ask(Model):
    """A question from the student: final Web Speech transcript, or typed text."""

    t: Literal["ask"]
    text: str
    via: Literal["speech", "typed"]


class Typed(Model):
    """§5 name for a typed question; servers treat it as ``ask`` with via=typed."""

    t: Literal["typed"]
    text: str


class Resume(Model):
    t: Literal["resume"]


class Utter(Model):
    """One recorded question (v0.4, docs/V04-ARCH.md §5.3). The next WebSocket frame is binary: exactly
    ``bytes`` bytes of audio. The server transcribes it with the ``stt`` role and answers
    ``asr.final`` (same ``id``) or ``error`` (asr_failed / asr_unavailable / audio_too_long); the page
    then sends ``ask {via: "speech"}`` as with browser recognition. The audio is never stored."""

    t: Literal["utter"]
    id: str = Field(description="client-chosen, echoed in asr.final")
    mime: Literal["audio/wav"] = Field(description="v0.4: 16-bit mono PCM in a WAV container")
    rate: int = Field(description="sample rate, Hz (16000)")
    ms: int = Field(description="length of the recording")
    bytes: int = Field(description="size of the binary frame that follows; at most 1 MB")


UpMsg = Annotated[Union[Greet, Pos, BargeOnset, Halt, Ask, Typed, Resume, Utter], Field(discriminator="t")]

# ------------------------------------------------------------ server -> client


class Ready(Model):
    t: Literal["ready"]
    session: str
    asr: str = Field(description='e.g. "web-speech"')
    tts: str = Field(description='e.g. "edge-tts:zh-CN-XiaoxiaoNeural" or "none"')
    model: str = Field(description='e.g. "replay", or "replay+anthropic:claude-opus-5-5" when live answers can use a model')
    stt: str | None = Field(default=None, exclude_if=lambda v: v is None, description='server speech recognition, e.g. "openai:whisper-1"; None: none (v0.4)')
    tier: Literal["exact", "general"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.5: teaching tier of the lesson; the page shows the vet legend for general. Absent = exact")


class AsrFinal(Model):
    """Transcript of an ``utter`` (v0.4). Empty text: nothing was recognised."""

    t: Literal["asr.final"]
    text: str
    id: str | None = Field(default=None, exclude_if=lambda v: v is None, description="the utter id")


class Ruling(Model):
    t: Literal["ruling"]
    verdict: Literal["commit", "resume"]
    text: str | None = Field(default=None, description="the accepted question (commit)")
    reason: str | None = Field(default=None, description='resume: "echo" | "empty" | "noise"')
    qa: str | None = Field(default=None, description="commit: id of the matched qa branch")


class LiveUtt(Model):
    """One sentence of a live answer: a complete, baked ``Utt``."""

    t: Literal["live.utt"]
    seq: int = Field(description="0-based index within this answer")
    utt: Utt


class ResumeAt(Model):
    stanza: str
    utt: str


class TurnEnd(Model):
    t: Literal["turn.end"]
    resume: ResumeAt | None = Field(description="replay from the start of this utterance")


class ErrorMsg(Model):
    t: Literal["error"]
    code: str
    message: str


DownMsg = Annotated[Union[Ready, AsrFinal, Ruling, LiveUtt, TurnEnd, ErrorMsg], Field(discriminator="t")]
