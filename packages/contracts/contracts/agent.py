"""Agent turns in the chat thread (docs/V13-ARCH.md §4.4, §4.5; WP13-0).

A session with ``mode`` chat or mastery (``ChatSessionCreate``) is driven by the agent loop. One student message
starts a **turn**: ``POST /api/sessions/{sid}/turns`` (``TurnCreate``) answers with ``text/event-stream``; every SSE
event is named by ``t`` and its data is the matching model of ``AgentEvent`` (``seq`` counts from 0 within the turn).
``GET /api/sessions/{sid}/turns/{tid}/events?from=n`` reads on from event ``n`` (for 10 minutes after the turn ends,
then the thread's messages are the record); ``POST …/turns/{tid}/reply`` (``AskReply``) answers an ``ask_user`` card;
``POST …/turns/{tid}/cancel`` stops the turn (``done.reason = cut``). Answering a quiz or check card starts the next
turn (``TurnCreate.quiz``). ``POST /api/sessions/{sid}/lessons`` (``SessionLessonCreate``) turns an offer card into a
lesson.

What a page sees: only text that was let through paragraph by paragraph (``para``), the vet marks of its formulas
(``marks``), tool rows (name, label, a short summary; never tool arguments beyond a few whitelisted display fields)
and cards. Never the model's thinking, never an expected answer: a quiz or check card carries ``result`` (with the
right answer) only once it was graded or revealed. The same cards are stored with the thread messages
(``ChatMessage.extra``); expected answers live in the server-only ``messages.secret_json``, which no route returns.

v1.4 (docs/V14-ARCH.md §4.2, §4.3, §6.1; WP14-0): a third mode ``practice`` runs the question pipeline ported from
DeepTutor. ``TurnCreate.practice`` (``PracticeRequest``) asks for a set of questions, ``TurnCreate.followup`` asks
about one question card. Practice question cards are ``AgentQuiz`` with ``kind`` practice (``set_id``, ``index``,
``total``, ``library_question_id``) and the set closes with an ``AgentPracticeSet`` card. As before, no card carries
an expected answer or an explanation until it was graded (``result``); the keys stay in ``secret_json`` and in the
library's ``gen_keys``. New fields are left out when absent, so v1.3 cards, events and requests keep their bytes.

V13-UX1 (docs/handoff/V13-UX1.md): answering tools for guided learning. ``TurnCreate.intent`` carries a quick reply
of the mastery page (「不会，先讲给我听」 = teach, 「给个提示」 = hint, 「举个例子」 = example, 「懂了，下一个」 = next)
as a structured flag next to its visible text. An ``ask_user`` card posted in a learn / review turn is an answer form
(``AgentAsk.form``): it ends the turn like a quiz card, and its answers arrive as the next turn
(``TurnCreate.form``); each answer may carry ``AskAnswer.mark`` (the one-tap 「不会」 / 「不确定」).
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from .common import Model

AgentMode = Literal["chat", "mastery", "practice"]
"""How an agent session is driven: chat = the exploring chat loop; mastery = guided learning along a mastery path
(the same loop with the tutor's prompt pack and the mastery tools); practice (v1.4) = the question pipeline: a message
asks for a set of practice questions (``TurnCreate.practice``, or plain text taken as the topic) or about one of them
(``TurnCreate.followup``)."""

TurnIntent = Literal["teach", "hint", "example", "next"]
"""V13-UX1: what a mastery quick reply asks for. teach = 「不会，先讲给我听」 (teach the point now, no test first); hint
= 「给个提示」; example = 「举个例子」; next = 「懂了，下一个」 (check what was taught, then move on)."""

AskMark = Literal["dont_know", "unsure"]
"""V13-UX1: a form answer given with one tap: dont_know = 「不会」, unsure = 「不确定」."""

MasteryStage = Literal["plan", "learn", "review"]
"""The three modes of a mastery path (upstream ``mode.py``): plan the outline, learn objective by objective, review
what is due."""

DoneReason = Literal["end", "cut", "cap", "budget", "no_model", "timeout", "error"]
"""Why a turn ended (``done.reason``): end = it finished; cut = cancelled (the text so far is kept, the message is
marked ``cut``); cap = the daily tutoring spend cap was reached (no model call was made); budget = a per-turn limit
(rounds, tools, tokens, time) ran out and the loop settled with what it had; no_model = no ``answerer`` is
configured; timeout = an ``ask_user`` card waited 10 minutes; error = see the ``error`` event before it."""

AgentErrorCode = Literal["model_not_configured", "model_auth", "model_rate_limited", "model_error", "tool_error",
                         "busy", "internal", "plan_unusable", "quiz_failed", "topic_required", "mimic_empty"]
"""Reason code of an ``error`` event (never upstream text): the first four as ``LessonState.reason``; tool_error = a
tool failed in a way the loop could not recover from; busy = the session already runs a turn (also HTTP 409).
v1.4 practice: plan_unusable = the plan held no usable question template; quiz_failed = no question of the set came
out right; topic_required = a set was asked for without a topic, topic ids or knowledge point; mimic_empty = none of
the reference questions could be used (all missing or with figures)."""

Grader = Literal["choice", "judge", "model"]
"""Who grades a quiz or check answer (§6.3): choice = by option letter (or the option said by value); judge = the
deterministic ``live/judge.py`` (numbers, expressions, sets, intervals); model = open answers graded by the ``task``
model (shown as 「模型判分」, never scored in the learner profile)."""

QuizOutcome = Literal["right", "wrong", "partial", "unclear"]
"""Result of grading: unclear = no answer could be read (the student is asked again, not counted as wrong)."""

MarkState = Literal["ok", "bad"]
"""A formula's vet mark in an answer: ok = checked (✓); bad = shown wrong (red, with the kernel's counterexample).
Formulas that could not be checked get no mark."""

PracticeMode = Literal["custom", "mimic"]
"""v1.4: how a practice set is made (upstream ``mode``): custom = from a topic, topic ids or a knowledge point
(explore → plan → one call per question); mimic = one new question per reference question of the library (no explore
or plan)."""

PracticeQType = Literal["choice", "true_false", "fill_in_blank", "short_answer", "written"]
"""v1.4: the pipeline's question types (upstream, without coding; upstream's true/false type is named true_false
here). Graded as choice (choice, true_false), judge (fill_in_blank, short_answer that read as a value) or model
(written and other open answers)."""

PracticeDifficulty = Literal["easy", "medium", "hard"]
"""v1.4: difficulty of a practice question (upstream values)."""


# ---------------------------------------------------------------- v1.4 practice request (``TurnCreate.practice``)


class PracticePointRef(Model):
    """v1.4: a knowledge point of a mastery path (the topic page's 「给这个知识点出几道题」)."""

    path_id: str = Field(min_length=1, max_length=64)
    point_id: str = Field(min_length=1, max_length=64)


class PracticeRequest(Model):
    """v1.4 (§4.2, §5.1): what ``TurnCreate.practice`` asks the question pipeline for. custom: ``topic`` (one
    sentence), ``topic_ids`` (topic tree ids) and / or ``point_ref``; an empty topic is answered at run time with the
    error code topic_required. mimic: ``question_ids`` (library questions) or ``paper_id`` (a whole paper, its first
    questions without figures), not both. ``count`` is at most 10 (the chat tool allows 5)."""

    mode: PracticeMode = "custom"
    topic: str = Field(default="", max_length=200, description="custom: the topic in the student's words")
    topic_ids: list[str] = Field(default_factory=list, max_length=10,
                                 description='custom: topic ids, "math.seq.arith"; the questions are tagged with them')
    point_ref: PracticePointRef | None = Field(default=None, exclude_if=lambda v: v is None,
                                               description="custom: a knowledge point of a mastery path")
    question_ids: list[int] = Field(default_factory=list, max_length=10, description="mimic: library questions")
    paper_id: str | None = Field(default=None, exclude_if=lambda v: v is None, max_length=64,
                                 description="mimic: a library paper")
    count: int = Field(default=5, ge=1, le=10, description="questions in the set (mimic: one per reference question)")
    question_types: list[PracticeQType] = Field(default_factory=list, max_length=5,
                                                description="allowed types; empty = the planner chooses")
    difficulty: PracticeDifficulty | None = Field(default=None, exclude_if=lambda v: v is None,
                                                  description="absent = the planner chooses")

    @model_validator(mode="after")
    def _source_fits_mode(self) -> "PracticeRequest":
        if self.mode == "mimic":
            if bool(self.question_ids) == (self.paper_id is not None):
                raise ValueError("mimic needs question_ids or paper_id (not both)")
        elif self.question_ids or self.paper_id is not None:
            raise ValueError("question_ids / paper_id need mode mimic")
        return self


# ---------------------------------------------------------------- cards (SSE ``card`` and ``ChatMessage.extra.card``)


class QuizOption(Model):
    label: str = Field(description='"A", "B", …')
    body: str


class QuizResult(Model):
    """The grade of a quiz / check answer, sent once graded (the right answer may show from here on)."""

    question_id: str
    outcome: QuizOutcome
    grader: Grader
    learner_answer: str = Field(default="", description="what the student answered, as received")
    correct_label: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                      description="choice: the right option's label")
    correct_body: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                     description="the right answer in words / LaTeX")
    explanation: str | None = Field(default=None, exclude_if=lambda v: v is None)


class AgentQuiz(Model):
    """A question card: ``quiz`` = posed by ``mastery_quiz`` (guided learning), ``check`` = by ``check_question``
    (chat), ``practice`` (v1.4) = one question of a practice set (the pipeline, or ``practice_questions`` in chat).
    Posing a quiz or check card ends the turn; practice cards of a set stream one by one and are answered one by one.
    The answer comes back as ``TurnCreate.quiz``. Never holds the expected answer or the explanation until
    ``result``."""

    kind: Literal["quiz", "check", "practice"]
    question_id: str
    prompt: str = Field(description="the question (Markdown with $…$ maths)")
    question_type: Literal["choice", "short", "open"]
    options: list[QuizOption] = Field(default_factory=list, description="choice only, usually four")
    objective: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                  description="quiz: the objective (knowledge point) it tests")
    difficulty: str | None = Field(default=None, exclude_if=lambda v: v is None)
    attempt: int | None = Field(default=None, exclude_if=lambda v: v is None,
                                description="quiz: the n-th question on that objective")
    grader: Grader
    verified: bool = Field(default=False, description="the expected answer was checked by the vet layer "
                                                      "(「答案已核对」)")
    result: QuizResult | None = Field(default=None, exclude_if=lambda v: v is None)
    # v1.4 practice cards (absent on quiz / check cards)
    set_id: str | None = Field(default=None, exclude_if=lambda v: v is None,
                               description='practice: the set (generation batch) it belongs to, "gb" + 12 hex')
    index: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None,
                              description="practice: its number within the set, from 1 (「第 2/5 题」)")
    total: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None,
                              description="practice: questions asked for in the set")
    library_question_id: int | None = Field(default=None, exclude_if=lambda v: v is None,
                                            description="practice: the question's id in the library (its gen paper); "
                                                        "absent when it was not stored")


class AgentPracticeSet(Model):
    """v1.4: the card that closes a practice set (§4.3): what was asked for, what came out, where it was stored.
    Never an answer."""

    kind: Literal["practice_set"]
    set_id: str = Field(description='the generation batch, "gb" + 12 hex')
    mode: PracticeMode
    topic: str = Field(default="", description="the topic as the student wrote it, or the knowledge point's name")
    requested: int = Field(ge=0, description="questions asked for")
    completed: int = Field(ge=0, description="questions that came out right and were shown")
    failed: int = Field(default=0, ge=0, description="questions dropped (unrepaired issues, a bad key, a duplicate)")
    skipped: int = Field(default=0, ge=0, description="mimic: reference questions skipped because they have figures")
    question_ids: list[str] = Field(default_factory=list, description="the set's practice cards, in order")
    paper_id: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                 description="the library's gen paper holding the set; absent = not stored")
    paper_title: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                    description='e.g. 「练习 · 等差数列 · 12-17」')


class AgentOffer(Model):
    """An offer to teach a problem as a lesson (``start_lesson``'s default result, §5): the student starts it with
    ``SessionLessonCreate``."""

    kind: Literal["offer"]
    source: Literal["user_message", "library", "practice"]
    message_id: int | None = Field(default=None, exclude_if=lambda v: v is None,
                                   description="user_message: the student's message holding the problem")
    question_id: int | None = Field(default=None, exclude_if=lambda v: v is None,
                                    description="library (or a practice problem matched to the library): the question")
    title: str = Field(description='e.g. 「某卷 · 第 9 题」 or the start of the problem')
    excerpt: str = Field(default="", description="the problem's first 200 characters")
    prepared: bool = Field(default=False, description="a ready lesson exists: starting costs nothing")
    reason: str | None = Field(default=None, exclude_if=lambda v: v is None,
                               description="one sentence for the student, written by the model")
    state: Literal["open", "taken", "dismissed"] = "open"
    lesson_id: str | None = Field(default=None, exclude_if=lambda v: v is None, description="taken: the lesson")


class AgentLesson(Model):
    """A lesson card started from the thread (a ``lesson`` message; a session may hold several)."""

    kind: Literal["lesson"]
    lesson_id: str
    prepared: bool = Field(default=False, description="the lesson was ready (reused), nothing was spent")


class AgentHandoff(Model):
    """A card from chat to guided learning (upstream ``mastery_nav``); never followed automatically."""

    kind: Literal["handoff"]
    handoff: Literal["open", "new"] = Field(description="open = resume a mastery session; new = start one")
    path_id: str = ""
    path_name: str = ""
    session_id: str | None = Field(default=None, exclude_if=lambda v: v is None, description="open: the session")
    module_name: str | None = Field(default=None, exclude_if=lambda v: v is None)
    opening_message: str | None = Field(default=None, exclude_if=lambda v: v is None)
    reason: str | None = Field(default=None, exclude_if=lambda v: v is None, description="the card's headline")
    due_reviews: int = 0
    mastered: int = 0
    objectives: int = 0


class AskOption(Model):
    label: str
    description: str | None = None


class AskQuestion(Model):
    id: str
    prompt: str
    header: str | None = None
    options: list[AskOption] = Field(default_factory=list)
    multi_select: bool = False
    allow_free_text: bool = True
    placeholder: str | None = None


class AskAnswer(Model):
    question_id: str
    text: str = Field(max_length=2000)
    mark: AskMark | None = Field(default=None, exclude_if=lambda v: v is None,
                                 description="V13-UX1, form: the one-tap 「不会」 / 「不确定」 of this item")


class AgentAsk(Model):
    """``ask_user``: the turn pauses (``wait``) until ``AskReply`` or 10 minutes. One to four questions."""

    kind: Literal["ask"]
    call_id: str
    intro: str | None = None
    questions: list[AskQuestion] = Field(min_length=1, max_length=4)
    answers: list[AskAnswer] | None = Field(default=None, exclude_if=lambda v: v is None,
                                            description="once answered")
    form: bool = Field(default=False, exclude_if=lambda v: not v,
                       description="V13-UX1: an answer form of a learn / review turn. Nothing waits on it (the turn "
                                   "ended with it); its answers start the next turn (``TurnCreate.form``)")


AgentCard = Annotated[Union[AgentQuiz, AgentPracticeSet, AgentOffer, AgentLesson, AgentHandoff, AgentAsk],
                      Field(discriminator="kind")]


class ToolRow(Model):
    """One tool call of a turn as the thread shows it (folded): name, label, outcome; never its arguments."""

    call_id: str
    name: str = Field(description="tool name, e.g. library_questions")
    label: str = Field(description="Chinese label, e.g. 「查题库 · 二面角」")
    ok: bool | None = Field(default=None, description="null while running")
    summary: str = Field(default="", description="one line, e.g. 「3 道，2 道已备好课」")


class VetMark(Model):
    para: int = Field(description="paragraph index within the turn's text (0-based, as ``para.index``)")
    tex: str = Field(description="the formula as written (the TeX inside its $ delimiters)")
    state: MarkState
    why: str | None = Field(default=None, exclude_if=lambda v: v is None,
                            description="bad: the kernel's counterexample in Chinese")


class MessageExtra(Model):
    """``ChatMessage.extra``: display data of an agent message (``reply``, ``quiz``, ``check``, ``offer``,
    ``handoff``, ``asku``, a ``lesson`` card started from the thread; v1.4 ``practice`` / ``practice_set`` cards and
    the student's ``practice_req``). Absent fields are left out. Never an expected answer (that is ``secret_json``,
    server only)."""

    turn_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    card: AgentCard | None = Field(default=None, exclude_if=lambda v: v is None)
    tools: list[ToolRow] | None = Field(default=None, exclude_if=lambda v: v is None, description="reply: tool rows")
    marks: list[VetMark] | None = Field(default=None, exclude_if=lambda v: v is None, description="reply: vet marks")
    cut: bool | None = Field(default=None, exclude_if=lambda v: v is None, description="reply: the turn was cancelled")
    practice: PracticeRequest | None = Field(default=None, exclude_if=lambda v: v is None,
                                             description="v1.4, practice_req (user): the request the form sent")
    followup: str | None = Field(default=None, exclude_if=lambda v: v is None,
                                 description="v1.4, chat (user): the practice card the message asks about")


# ---------------------------------------------------------------- requests


class QuizReply(Model):
    """The answer to a quiz / check card."""

    question_id: str
    answer: str = Field(default="", max_length=2000, description='option label ("B") or the answer in words / TeX')
    parts: dict[str, str] | None = Field(default=None, exclude_if=lambda v: v is None,
                                         description="a grouped question: item question id -> answer")


class AskReply(Model):
    """``POST /api/sessions/{sid}/turns/{tid}/reply``: the answers to the waiting ``ask_user`` card."""

    call_id: str | None = None
    answers: list[AskAnswer] = Field(default_factory=list, max_length=4)
    text: str | None = Field(default=None, max_length=4000, description="a free reply instead of the answers")


class TurnCreate(Model):
    """``POST /api/sessions/{sid}/turns``: one student message (or a card answer) starts a turn. 409 while the
    session runs one; a message sent then is read into the running turn instead (``drain_user_inputs``)."""

    text: str = Field(default="", max_length=4000)
    quiz: QuizReply | None = Field(default=None, exclude_if=lambda v: v is None)
    stage: MasteryStage | None = Field(default=None, exclude_if=lambda v: v is None,
                                       description="mastery: switch the path to this mode first")
    practice: PracticeRequest | None = Field(default=None, exclude_if=lambda v: v is None,
                                             description="v1.4, practice: make a set of questions")
    followup: str | None = Field(default=None, exclude_if=lambda v: v is None, min_length=1, max_length=64,
                                 description="v1.4, practice: ``text`` asks about this practice card (its "
                                             "question_id)")
    intent: TurnIntent | None = Field(default=None, exclude_if=lambda v: v is None,
                                      description="V13-UX1, mastery: the quick reply this message is (its visible "
                                                  "words are ``text``)")
    form: AskReply | None = Field(default=None, exclude_if=lambda v: v is None,
                                    description="V13-UX1, mastery: the answers to an answer form (``AgentAsk.form``); "
                                                "``text`` may be empty, the server writes the message")

    @model_validator(mode="after")
    def _one_kind_of_turn(self) -> "TurnCreate":
        if sum(x is not None for x in (self.quiz, self.practice, self.followup, self.form)) > 1:
            raise ValueError("quiz, practice, followup and form exclude each other")
        if self.followup is not None and not self.text.strip():
            raise ValueError("followup needs text")
        return self


class SessionLessonCreate(Model):
    """``POST /api/sessions/{sid}/lessons``: start the lesson an offer card proposed (the same function as
    ``POST /api/lessons``; a library question uses its material)."""

    offer: int = Field(description="message id of the offer card")
    force: bool = False


# ---------------------------------------------------------------- SSE events (``AgentEvent``)


class TurnEv(Model):
    t: Literal["turn"]
    seq: int
    turn_id: str
    message_id: int | None = Field(default=None, description="the student's message that started the turn")
    mode: AgentMode


class StageEv(Model):
    t: Literal["stage"]
    seq: int
    stage: str = Field(description='loop stage, e.g. "exploring", "responding"')
    state: Literal["start", "end"]


class ParaEv(Model):
    """One paragraph let through (cleaned, leak-checked). Paragraphs never change once sent."""

    t: Literal["para"]
    seq: int
    round: int = Field(description="loop round, 0-based")
    index: int = Field(description="paragraph index within the turn, 0-based")
    text: str = Field(description="Markdown with $…$ maths")


class MarksEv(Model):
    t: Literal["marks"]
    seq: int
    marks: list[VetMark]


class ToolEv(Model):
    t: Literal["tool"]
    seq: int
    call_id: str
    name: str
    label: str
    show: dict[str, str] | None = Field(default=None, exclude_if=lambda v: v is None,
                                        description="whitelisted display fields only (e.g. the search keyword)")


class ToolDoneEv(Model):
    t: Literal["tool_done"]
    seq: int
    call_id: str
    ok: bool
    summary: str = ""


class CardEv(Model):
    t: Literal["card"]
    seq: int
    message_id: int | None = Field(default=None, description="the thread message holding the card")
    card: AgentCard


class ProgressEv(Model):
    t: Literal["progress"]
    seq: int
    label: str
    done: int | None = None
    total: int | None = None


class WaitEv(Model):
    """The turn waits for ``AskReply`` on the ``ask`` card of ``call_id``."""

    t: Literal["wait"]
    seq: int
    call_id: str
    timeout_s: float = 600


class ResultEv(Model):
    t: Literal["result"]
    seq: int
    message_id: int = Field(description="the turn's reply message")


class ErrorEv(Model):
    t: Literal["error"]
    seq: int
    code: AgentErrorCode


class DoneEv(Model):
    t: Literal["done"]
    seq: int
    reason: DoneReason


AgentEvent = Annotated[Union[TurnEv, StageEv, ParaEv, MarksEv, ToolEv, ToolDoneEv, CardEv, ProgressEv, WaitEv,
                             ResultEv, ErrorEv, DoneEv], Field(discriminator="t")]
