"""REST payloads of the tutor service (MVP-ARCH §5, §9.1).

v0.6 (docs/V05-ARCH.md §3.5, §7.3; handoff docs/handoff/V06-A.md): the prep event stream gains the named SSE event
``stanza.ready`` (``StanzaReady``), sent while the lesson is still being prepared; ``GET /api/lessons/{id}`` and
every payload a page receives carry the lesson with ``Poll.key`` / ``Poll.right`` / ``Poll.reveal`` removed;
``GET /api/lessons/{id}/speed/{x}`` returns the ``Lesson`` voiced for speed x (404 when there is none).

v1.1 (docs/V11-ARCH.md §7; handoff docs/handoff/V11-0.md): an answer that drew figures is saved with a static board
(``AnswerBoard``) in ``ChatMessageCreate.board`` and read back in ``ChatMessage.board``; absent otherwise, so a
message without it keeps its v1.0 bytes.

v1.3 (docs/V13-ARCH.md §4.5; WP13-0): sessions without a lesson, driven by the agent loop (``contracts.agent``).
``ChatSessionCreate.lesson_id`` is optional and ``mode`` (chat / mastery) and ``path_id`` are new (an old page that
sends only ``lesson_id`` gets what it got before); ``ChatStatus`` gains chat / mastery (an agent session with no
lesson); ``ChatSession.path_id``; ``ChatMessage.kind`` gains chat (the student's message to the agent), reply (the
agent's answer of one turn), quiz / check (question cards), offer (a lesson offer), handoff (to guided learning), asku
(an ``ask_user`` card; the lesson's typed question stays ``ask``), and ``ChatMessage.extra`` (``MessageExtra``). New
fields are left out when absent, so v1.2 messages and sessions keep their bytes.

v1.4 (docs/V14-ARCH.md §1.2, §4.2; WP14-0): ``mode`` practice (``AgentMode``) and ``ChatStatus`` practice;
``ChatMessage.kind`` gains practice_req (user: the request card of a practice set, ``extra.practice``), practice (tutor:
one practice question card) and practice_set (tutor: the card closing a set)."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from .agent import AgentMode, MessageExtra
from .anchor import AnchorIndex
from .common import Model
from .lesson import AnyFig, Lesson, Material, OpFigMark, OpFigMeas, OpFigPulse, OpFigShow

LessonStatus = Literal["ocr", "model", "script", "tts", "ready", "failed"]


class MaterialCreated(Model):
    material_id: str


class MaterialDetail(Model):
    """``GET /api/materials/{id}``. Page images: ``/api/materials/{id}/<Page.img>``."""

    material: Material
    index: AnchorIndex
    summary: str = Field(description="the text-only anchor digest shown to the model, §4.5")


class LessonCreate(Model):
    material_id: str | None = None
    text: str | None = None
    force: bool = Field(False, description="prepare again even when a ready lesson made from the same problem, "
                                           "prompts and model exists (the lesson cache)")


class LessonCreated(Model):
    lesson_id: str


class PrepProgress(Model):
    """Finer prep status for the page (v0.4, docs/V04-ARCH.md §4.3). Never carries problem text."""

    step: Literal["vision", "analyze", "fig", "script", "repair", "compile", "tts", "align", "scheme", "vet"] = Field(
        description="v0.5 adds scheme (writing the scheme, prompt scheme@v1) and vet (checking claims; the "
                    "second reading dual@v1 counts as part of this step); the prep harness adds analyze (reading "
                    "the problem into a ProblemCard, prompt analyze@v1)")
    attempt: int = Field(default=1, description="1-based; repair rounds count up")
    max_attempts: int = 1
    detail: str | None = Field(default=None, description="Chinese, at most 200 characters, e.g. the first compiler diagnostic")


class VetCount(Model):
    """v0.5: vet marks of a general-tier lesson (also in its meta.json)."""

    ok: int = Field(description="blocks marked 已核验")
    open: int = Field(description="blocks marked 未核验")
    cut: int = Field(default=0, description="stanzas cut because a bad claim could not be repaired (vet_cut)")


class LessonState(Model):
    """``GET /api/lessons/{id}`` and each SSE event of ``…/events``.
    Audio: ``/api/lessons/{id}/<Utt.audio>``."""

    id: str
    status: LessonStatus
    reason: str | None = Field(default=None, description='failed: e.g. "model_not_configured", "model_error", '
                                                     '"model_auth", "model_rate_limited", "script_error"')
    message: str | None = None
    lesson: Lesson | None = Field(default=None, description="present when status = ready")
    progress: PrepProgress | None = None
    model: str | None = Field(default=None, description='who wrote the script: "replay" or "<connection>:<model>"')
    tier: Literal["exact", "general"] | None = Field(default=None, exclude_if=lambda v: v is None,
                                                     description="v0.5: the teaching tier of the lesson; absent before "
                                                                 "the tier is known")
    vet: VetCount | None = Field(default=None, exclude_if=lambda v: v is None,
                                 description="v0.5 general tier: how many blocks were marked; absent for the exact tier")
    dual: Literal["agree", "differ", "skipped"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.5 general tier: result of the second reading of the problem (CalcFig.dual); absent = not compared")
    speeds: list[float] | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="v0.6 (V05-ARCH §5.5): the playback speeds besides 1 that have a package "
                    "(GET /api/lessons/{id}/speed/{x}); absent = none, the page offers 1× only")


class StanzaReady(Model):
    """Data of the named SSE event ``stanza.ready`` on ``/api/lessons/{id}/events`` (v0.6, preparing while
    playing). The ordinary unnamed events (``LessonState``) go on as before. ``lesson`` is the page's copy (no poll
    answers) of everything playable so far: materials, figures, every ready stanza in order (``b0`` first) with
    the polls that follow them, and the qa branches written so far (at least ``_fallback``). A stanza once sent
    never changes; the page appends the new ones to its timeline."""

    stanza: str = Field(description='id of the stanza that just became playable, "b0", "b1", …')
    lesson: Lesson = Field(description="the playable part of the lesson, without poll answers")


# ---------------------------------------------------------------- chat sessions (docs/handoff/CHAT.md)
# The web app is a chat client: each problem the student sends is a session (left sidebar) whose thread holds the
# problem, the lesson card and the typed questions and answers asked while the lesson was open. Stored by the tutor
# in data/sessions.db (``tutor.sessions``). Only what the feature needs: problem text or material id, lesson id,
# typed Q&A text, titles, timestamps; never audio.

ChatStatus = Literal["preparing", "ready", "failed", "missing", "chat", "mastery", "practice"]
"""A session's state, read from its lesson: preparing / ready / failed, missing = the lesson folder is gone. v1.3: an
agent session with no lesson is chat or mastery (its mode); v1.4 adds practice."""

ANSWER_BOARD_MAX_BYTES = 64 * 1024  # the server drops a board whose JSON is larger and keeps only the text (V11 §7)

FigOp = Annotated[Union[OpFigShow, OpFigPulse, OpFigMark, OpFigMeas], Field(discriminator="k")]


class AnswerFig(Model):
    """v1.1: one figure a live answer drew, as it stood when the answer ended."""

    fig: AnyFig = Field(description="the figure: the new one whole, or the page's copy of the lesson figure (labels "
                                    "of unanswered polls removed) with the answer's additions merged in")
    base: str | None = Field(description="the lesson figure the answer drew on (the key of this entry); null for the "
                                         "new figure Y")
    ops: list[FigOp] = Field(description="every fig.* op of the answer on this figure (show / pulse / mark / meas), in "
                                         "order; the thread draws them all at progress 1")


class AnswerBoard(Model):
    """v1.1: the static board of one live answer that drew figures (docs/V11-ARCH.md §7), stored with the answer
    message (``board_json``) and drawn as a card under it in the thread. No question text, no audio."""

    v: Literal[1]
    figs: dict[str, AnswerFig] = Field(description='figure name -> figure ("Y", "F"); only the figures the answer drew')


class ChatSession(Model):
    """One row of ``GET /api/sessions``. ``status`` is read from the lesson (not stored): ``missing`` = the lesson
    folder is gone (deleted by the uploaded-lesson TTL, or never existed)."""

    id: str
    title: str = Field(description="the lesson title once ready (unless renamed), else the start of the problem text")
    lesson_id: str | None = None
    pinned: bool = False
    created_at: float = Field(description="seconds since the epoch")
    updated_at: float = Field(description="seconds since the epoch; the list is ordered by it (pinned first)")
    status: ChatStatus
    reason: str | None = Field(default=None, description="failed: LessonState.reason")
    match: str | None = Field(default=None, exclude_if=lambda v: v is None,
                              description="search only: a short excerpt around the first match in the thread")
    path_id: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                description="v1.3, mastery sessions: the mastery path")


class ChatMessage(Model):
    """One entry of a thread. ``problem``: what the student sent (``text`` and / or ``material_id``); ``lesson``:
    the lesson card (``lesson_id``); ``ask`` / ``answer``: a question and the tutor's answer. ``spoken``: the question
was asked aloud (its recognised text) and the answer is the one given to it; never audio. v1.3 agent kinds: ``chat``
(user: a message to the agent), ``reply`` (tutor: the text of one turn, ``extra.tools`` / ``marks``), ``quiz`` /
``check`` / ``offer`` / ``handoff`` / ``asku`` (tutor: a card in ``extra.card``). v1.4: ``practice_req`` (user: the
request of a practice set, ``extra.practice``), ``practice`` / ``practice_set`` (tutor: a card in ``extra.card``)."""

    id: int
    role: Literal["user", "tutor"]
    kind: Literal["problem", "lesson", "ask", "answer", "chat", "reply", "quiz", "check", "offer", "handoff", "asku",
                  "practice_req", "practice", "practice_set"]
    text: str = ""
    material_id: str | None = None
    lesson_id: str | None = None
    spoken: bool = False
    created_at: float
    board: AnswerBoard | None = Field(default=None, exclude_if=lambda v: v is None,
                                      description="v1.1, answer only: the figures it drew; absent = none")
    extra: MessageExtra | None = Field(default=None, exclude_if=lambda v: v is None,
                                       description="v1.3, agent messages: cards, tool rows, vet marks; absent = none")


class ChatSessionList(Model):
    sessions: list[ChatSession]


class ChatSessionDetail(Model):
    """``GET /api/sessions/{id}``."""

    session: ChatSession
    messages: list[ChatMessage]


class ChatSessionCreate(Model):
    """``POST /api/sessions``: after ``POST /api/lessons`` (prep runs on the server whether a page watches or not).
    Also used for a sample lesson (``lesson_id`` p01 …, no text). v1.3: an agent session gives ``mode`` (and, for
    mastery, ``path_id``) and may have no lesson; without ``mode`` a lesson is required, as before."""

    lesson_id: str | None = None
    text: str | None = Field(default=None, max_length=20000)
    material_id: str | None = None
    title: str | None = Field(default=None, max_length=100)
    mode: AgentMode | None = Field(default=None, exclude_if=lambda v: v is None,
                                   description="v1.3: chat or mastery (v1.4: or practice); absent = a lesson "
                                               "session")
    path_id: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                description="v1.3, mode mastery: the mastery path (absent: chosen in the session)")

    @model_validator(mode="after")
    def _lesson_or_mode(self) -> "ChatSessionCreate":
        if self.mode is None and not self.lesson_id:
            raise ValueError("a session needs lesson_id or mode")
        if self.path_id is not None and self.mode != "mastery":
            raise ValueError("path_id needs mode mastery")
        return self


class ChatSessionPatch(Model):
    """``PATCH /api/sessions/{id}``: rename (a title the user set is kept) and pin / unpin."""

    title: str | None = Field(default=None, max_length=100)
    pinned: bool | None = None


class ChatMessageCreate(Model):
    """``POST /api/sessions/{id}/messages``: a question (typed, or the recognised text of a spoken one) or the answer
    to it; ``spoken`` marks a spoken exchange."""

    role: Literal["user", "tutor"]
    kind: Literal["ask", "answer"]
    text: str = Field(min_length=1, max_length=4000)
    spoken: bool = False
    board: AnswerBoard | None = Field(default=None, exclude_if=lambda v: v is None,
                                      description="v1.1, answer only: the figures it drew; the server drops it (and keeps "
                                                  "the text) when its JSON is over ANSWER_BOARD_MAX_BYTES")
