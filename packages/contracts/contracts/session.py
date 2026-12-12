"""Session messages on the FastAPI WebSocket ``/ws/session`` (MVP-ARCH §5 as amended by §9.3).
Every frame is one JSON object ``{t, …}``.

v0.6 (docs/V05-ARCH.md §3.4, §5.4, §7; handoff docs/handoff/V06-A.md): up ``reply`` and ``poll.timeout``,
``pos.state = "polling"``; down ``poll.result``, ``tutor.state``, ``notice``, and ``turn`` on ``ruling`` /
``live.utt`` / ``turn.end``. New fields are left out of the JSON when absent, and either side ignores a ``t`` it
does not know, so v0.5 pages and servers keep working. No message carries a poll's expected answer.

v0.7 (docs/V05-ARCH.md §6.7, §7; handoff docs/handoff/V07-contracts.md): streaming speech recognition. Up
``utter.open`` / ``utter.close`` around binary frames of raw PCM16LE at 16 kHz (no header, 1024 bytes = 512 samples
= 32 ms each, the first ``pre_ms`` of them pre-roll), ``caps.update`` (the whole ``ClientCaps`` again when the
microphone or the VAD changes after greet), ``ClientCaps.asr = "stream"``; down ``asr.partial`` (subtitle only) and
``ready.stream{asr, tts}``; ``error.id`` names the utterance an error is about. The whole-utterance path (``utter``
+ one WAV frame) is unchanged. A v0.6 server rejects ``caps.asr = "stream"`` in greet: page and server ship together.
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

# v0.7 streaming upstream (§7.1): binary frames between utter.open and utter.close
UTTER_RATE = 16000  # Hz, the only rate of a stream
UTTER_FRAME_BYTES = 1024  # what the page sends: 512 samples of PCM16LE mono, 32 ms
UTTER_MAX_FRAME_BYTES = 4096  # the server refuses a larger binary frame (and an odd or empty one) inside a stream
UTTER_MAX_MS = 20_000  # one stream, pre-roll included; same cap as a whole utterance (utter.ms)
UTTER_MAX_BYTES = UTTER_RATE * 2 * UTTER_MAX_MS // 1000  # 640 000 bytes = 625 frames
PRE_MS_MAX = 2000  # upper bound of utter.open.pre_ms (the page's pre-roll is 27 frames = 864 ms)
PARTIAL_GAP_MS = 150  # the server sends asr.partial for one id at most this often

NoticeCode = Literal["model_fallback", "vet_cut", "tts_silent", "stt_degraded", "prep_tail"]
"""``notice.code``: model_fallback = a live answer fell back (``text`` gives the kind only, never the question);
vet_cut = stanzas were cut because a claim failed the vet; tts_silent = the voice service failed, the lesson plays
silent; stt_degraded = server speech recognition failed, the page uses Web Speech; prep_tail = preparing while
playing stopped before the end, the lesson ends early."""

# ------------------------------------------------------------ client -> server


class ClientCaps(Model):
    aec: bool = Field(description="echoCancellation is on for the microphone track")
    route: Literal["local", "rtc"] = Field(description="audio route; v0.1 is always local")
    asr: Literal["speech", "server", "stream", "none"] = Field(
        description="speech = browser Web Speech API; server = the page records the question and sends it as "
                    "utter + one binary frame, the server transcribes (docs/V04-ARCH.md §5.3); stream (v0.7) = "
                    "the page can also stream it as utter.open + PCM frames + utter.close, and does so only when "
                    "ready.stream.asr is true (otherwise it uses utter + WAV as for server)")
    vad: Literal["silero", "rms", "none"]


class Greet(Model):
    t: Literal["greet"]
    lesson_id: str
    caps: ClientCaps


class CapsUpdate(Model):
    """v0.7: the page's capabilities changed after greet: the microphone became ready late (``aec`` now known), the
    VAD was upgraded to silero (or fell back to rms), or the page reconnected. ``caps`` is the whole set again, not a
    difference; the server replaces its copy and does not answer. Before greet it is an error like any message."""

    t: Literal["caps.update"]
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


class UtterOpen(Model):
    """v0.7: the speech gate opened; a streamed utterance starts. Every binary frame after it, until
    ``utter.close`` with the same ``id``, is raw audio of this utterance: PCM16LE, mono, 16 kHz, no header,
    ``UTTER_FRAME_BYTES`` (1024) bytes each, sent as WebSocket binary frames (never base64). The first ``pre_ms``
    of audio is pre-roll recorded before the gate opened, so the first syllable is not lost. Sent only after
    ``ready.stream.asr`` was true; when it interrupts the tutor, ``halt`` goes first. At most one stream is open:
    a new ``utter.open`` or ``utter`` aborts the open one (no ``asr.final`` for it). The server keeps the audio in
    memory only (at most ``UTTER_MAX_MS``) and answers ``asr.partial`` … ``asr.final`` with this id, or ``error``
    with this id; the page then sends ``ask`` / ``reply`` with ``via: "speech"`` exactly as after a v0.4 ``utter``."""

    t: Literal["utter.open"]
    id: str = Field(description="client-chosen, unique in the session (shared with utter ids); echoed in asr.partial, "
                                "asr.final and error")
    rate: Literal[16000] = Field(description="sample rate of the frames, Hz; the only value is 16000")
    pre_ms: int = Field(ge=0, le=PRE_MS_MAX,
                        description="ms of pre-roll at the start of the stream (27 frames = 864 ms when the pre-roll "
                                    "is full, less at the start of a lesson); the frames carry it like any other audio")


class UtterClose(Model):
    """v0.7: the streamed utterance ``id`` ends; no more binary frames belong to it. ``end`` / ``max``: the server
    finishes recognition and sends ``asr.final`` (same id). ``abort``: the audio is dropped, nothing is sent. A
    close for an id the server already finished (it reached ``UTTER_MAX_MS`` first) or does not know is ignored."""

    t: Literal["utter.close"]
    id: str = Field(description="the utter.open id")
    reason: Literal["end", "max", "abort"] = Field(
        description="end = the student stopped (the gate closed after its tail): finish and answer asr.final; max = "
                    "the stream reached 20 s: finish with what there is; abort = the page gives up (muted, echo, "
                    "leaving): drop the audio, send nothing for this id")


UpMsg = Annotated[Union[Greet, Pos, BargeOnset, Halt, Ask, Typed, Resume, Utter, Reply, PollTimeout,
                        CapsUpdate, UtterOpen, UtterClose],
                  Field(discriminator="t")]

# ------------------------------------------------------------ server -> client


class ReadyStream(Model):
    """v0.7 ``ready.stream``: which streaming paths the server offers this session."""

    asr: bool = Field(description="streaming recognition: the page may send utter.open + PCM frames + utter.close "
                                  "(only when caps.asr is stream); false: whole utterances (utter + WAV) only")
    tts: bool = Field(description="streamed audio of live answers (v0.8); always false in v0.7")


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
    stream: ReadyStream | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.7: streaming paths of this session; absent = none (v0.6 servers)")


class AsrPartial(Model):
    """v0.7: the recogniser's current guess for the streamed utterance ``id``: the whole text so far, which replaces
    the previous partial of that id (it may change earlier characters). Subtitle only: the page never acts on it.
    At most one per ``PARTIAL_GAP_MS`` (150 ms) per id, none after that id's ``asr.final``; a recogniser may give
    none at all. Never logged."""

    t: Literal["asr.partial"]
    id: str = Field(description="the utter.open id")
    text: str


class AsrFinal(Model):
    """Transcript of an ``utter`` (v0.4) or of a streamed utterance (v0.7, ``id`` = the utter.open id, sent after
    its ``utter.close`` with reason end / max, or when it reached ``UTTER_MAX_MS``). Empty text: nothing was
    recognised."""

    t: Literal["asr.final"]
    text: str
    id: str | None = Field(default=None, exclude_if=lambda v: v is None, description="the utter / utter.open id")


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
    """Codes about audio: asr_unavailable, asr_failed, audio_too_long, bad_message (handoff V07-contracts.md §5)."""

    t: Literal["error"]
    code: str
    message: str
    id: str | None = Field(default=None, exclude_if=lambda v: v is None,
                           description="v0.7: the utter / utter.open id the error is about; absent for other errors")


DownMsg = Annotated[Union[Ready, AsrFinal, Ruling, LiveUtt, TurnEnd, ErrorMsg, PollResult, TutorState, Notice,
                          AsrPartial],
                    Field(discriminator="t")]
