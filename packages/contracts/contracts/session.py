"""Session messages on the FastAPI WebSocket ``/ws/session`` (MVP-ARCH §5 as amended by §9.3).
Every frame is one JSON object ``{t, …}``.

v0.6 (docs/V05-ARCH.md §3.4, §5.4, §7; handoff docs/handoff/V06-A.md): up ``reply`` and ``poll.timeout``,
``pos.state = "polling"``; down ``poll.result``, ``tutor.state``, ``notice``, and ``turn`` on ``ruling`` /
``live.utt`` / ``turn.end``. New fields are left out of the JSON when absent, and either side ignores a ``t`` it
does not know, so v0.5 pages and servers keep working. No message carries a poll's expected answer.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field

from .common import Model
from .lesson import Utt

PlayState = Literal["playing", "paused", "answering", "polling"]
"""What the page is doing. v0.6 adds ``polling``: a poll's question has been played and the page waits for the
student's answer (countdown running, microphone open without barging in)."""

PollOutcome = Literal["right", "wrong", "unclear", "question", "skipped", "timeout"]
"""How the server judged a poll answer (``poll.result.outcome``): right; wrong; unclear (no answer could be read,
not counted as wrong); question (the student asked something instead: answered as a question, then the same poll
again); skipped (not waited for: two polls in a row timed out, the poll is revealed at once); timeout (the reply to
``poll.timeout``)."""

PollPlay = Literal["right", "hint", "reveal", "ask", "none"]
"""What the page plays after ``poll.result``: hint / ask = the pre-baked sentences of ``Poll.hint`` / ``Poll.ask`` in
its lesson; right / reveal = the sentences in ``poll.result.utts`` (the page's lesson does not have them); none =
nothing from the poll (with ``utts`` present, play those)."""

NoticeCode = Literal["model_fallback", "vet_cut", "tts_silent", "stt_degraded", "prep_tail"]
"""``notice.code``: model_fallback = a live answer fell back (``text`` gives the kind only, never the question);
vet_cut = stanzas were cut because a claim failed the vet; tts_silent = the voice service failed, the lesson plays
silent; stt_degraded = server speech recognition failed, the page uses Web Speech; prep_tail = preparing while
playing stopped before the end, the lesson ends early."""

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
    """Playback position; sent on change and once a second. While a poll plays or waits (v0.6) ``utt`` is the poll
    sentence (``poll.k1.ask.u1``) and ``stanza`` is the poll's ``after`` stanza; ``state`` is ``polling`` once the
    question has been played."""

    t: Literal["pos"]
    stanza: str | None
    utt: str | None
    ms: int = Field(description="audible ms inside utt; v0.6: never includes the user's sync offset (syncMs)")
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


class Reply(Model):
    """The student's answer to a poll (v0.6, §3.4): spoken (final transcript), typed, or a tapped option. While
    ``polling`` the page sends this instead of ``ask`` / ``typed``. The server judges it and answers
    ``poll.result``; the text is kept only in session memory, never logged."""

    t: Literal["reply"]
    poll: str = Field(description="Poll.id")
    text: str | None = Field(default=None, exclude_if=lambda v: v is None, description="what was said or typed")
    pick: str | None = Field(default=None, exclude_if=lambda v: v is None, description='letter of the tapped option, "B"')
    via: Literal["speech", "typed", "tap"]


class PollTimeout(Model):
    """The page's countdown for a poll ran out with no answer (v0.6). The page freezes the countdown while the
    input box is not empty and does not send this then. The server answers ``poll.result{outcome: "timeout"}``."""

    t: Literal["poll.timeout"]
    poll: str = Field(description="Poll.id")
    n: int = Field(description="1 for the first timeout of this poll, 2 for the second")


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


UpMsg = Annotated[Union[Greet, Pos, BargeOnset, Halt, Ask, Typed, Resume, Utter, Reply, PollTimeout],
                  Field(discriminator="t")]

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
    turn: int | None = Field(default=None, exclude_if=lambda v: v is None,
                             description="v0.6: number of the answer turn, +1 at every commit (first commit = 1); "
                                         "absent from v0.5 servers")


class LiveUtt(Model):
    """One sentence of a live answer: a complete, baked ``Utt``."""

    t: Literal["live.utt"]
    seq: int = Field(description="0-based index within this answer")
    utt: Utt
    turn: int | None = Field(default=None, exclude_if=lambda v: v is None,
                             description="v0.6: the turn this sentence answers (ruling.turn); the page drops a sentence "
                                         "whose turn is lower than the current one")


class ResumeAt(Model):
    stanza: str
    utt: str


class TurnEnd(Model):
    t: Literal["turn.end"]
    resume: ResumeAt | None = Field(description="replay from the start of this utterance")
    turn: int | None = Field(default=None, exclude_if=lambda v: v is None,
                             description="v0.6: the turn that ended (ruling.turn)")


class PollResult(Model):
    """The server's judgement of a ``reply`` or ``poll.timeout`` (v0.6, §3.4). ``utts`` carries the sentences the
    page's lesson does not have (``Poll.right`` for play = right, ``Poll.reveal`` for play = reveal) as complete,
    baked utterances (ops, times, audio URL with a salted file name); also the one fixed sentence of an
    ``unclear`` outcome (「你能说一下算出来的数吗？」), when the server voiced it."""

    t: Literal["poll.result"]
    poll: str = Field(description="Poll.id")
    outcome: PollOutcome
    play: PollPlay
    tries: int = Field(description="wrong answers plus timeouts of this poll so far, this one included "
                                   "(unclear and question do not count)")
    pick: str | None = Field(default=None, exclude_if=lambda v: v is None,
                             description="choice: the letter the server judged (tap, or read from speech / typing); the "
                                         "card draws a tick (right) or a cross on it")
    utts: list[Utt] | None = Field(default=None, exclude_if=lambda v: v is None,
                                   description="sentences to play now, in order; absent = play from the lesson as play says")


class TutorState(Model):
    """What the server is doing that the page cannot know (v0.6): thinking = a model is writing an answer or TTS
    is voicing it; speaking = the server is streaming sentences; idle = nothing in flight."""

    t: Literal["tutor.state"]
    state: Literal["thinking", "speaking", "idle"]


class Notice(Model):
    """A short message for the notice stack (v0.6). ``text`` is Chinese, at most 80 characters, and never quotes
    the student's question or answer or a model's reply."""

    t: Literal["notice"]
    code: NoticeCode
    text: str


class ErrorMsg(Model):
    t: Literal["error"]
    code: str
    message: str


DownMsg = Annotated[Union[Ready, AsrFinal, Ruling, LiveUtt, TurnEnd, ErrorMsg, PollResult, TutorState, Notice],
                    Field(discriminator="t")]
