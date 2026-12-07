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
    asr: Literal["speech", "none"] = Field(description="speech = browser Web Speech API")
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


UpMsg = Annotated[Union[Greet, Pos, BargeOnset, Halt, Ask, Typed, Resume], Field(discriminator="t")]

# ------------------------------------------------------------ server -> client


class Ready(Model):
    t: Literal["ready"]
    session: str
    asr: str = Field(description='e.g. "web-speech"')
    tts: str = Field(description='e.g. "edge-tts:zh-CN-XiaoxiaoNeural" or "none"')
    model: str = Field(description='e.g. "replay"')


class AsrFinal(Model):
    """Reserved for a server-side AsrPort; unused with browser ASR."""

    t: Literal["asr.final"]
    text: str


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
