"""Learner profile and long-term memory contracts, v1.0 (WP10-0; docs/V10-ARCH.md §3, §4, §7.1, §8; handoff
docs/handoff/V10-0.md).

Everything here is about one person and lives in the tutor's ``data/learner.db`` (never in ``library.db`` or the
lesson cache). REST under ``/api/learners`` (§8.1); the learner of a request is the path's ``{lid}``, the chat routes
take the header ``X-Learner``. Three layers:

* evidence (layer 0, append-only, deletable): what happened while studying, written by the lesson session
  (``study`` / ``play`` / ``ask`` / ``check``) or by the page (``self``). Only ``check`` and ``self`` carry a
  ``quality``. Evidence never holds audio, a typed answer's text, question text, or a model's answer.
* topic stats (layer 1): mastery and review state per topic, computed from evidence (``TopicStat``).
* memory entries (layer 2): one readable sentence each, written by the learner (``user``), by templates (``rule``) or
  by the optional model pass (``model``), always citing evidence or topics (``EntryRef``).

Times are seconds since the epoch (float). Free text written by the learner or the model is data, never an
instruction: the tutor cleans it before it reaches any prompt."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from .common import Model
from .lesson import PollKind, SchemeKind
from .library import Cost, QuestionSummary, Subject

# ---------------------------------------------------------------- limits

WORDS_MAX = 300
"""Characters of a question's words kept in ``ask`` evidence (after ``as_data``)."""
ENTRY_TEXT_MAX = 120
"""Characters of one memory entry."""
LEARNER_NAME_MAX = 20

# ---------------------------------------------------------------- literals

LearnerStyle = Literal["idea_first", "step_by_step", "brief"]
"""How the learner likes explanations (§4.4): idea_first 「先讲思路」, step_by_step 「一步一步来」, brief 「简短直接」."""

EvidenceKind = Literal["study", "play", "ask", "check", "self"]
"""Kind of an evidence row (§3.1): study (a lesson started), play (the playback summary of one connection), ask (a
question settled by ``ruling.commit``), check (the end of a poll), self (the learner's own rating)."""

CheckOutcome = Literal["right", "reveal", "timeout", "skipped"]
"""How a poll ended (§3.2): right (answered right, at try ``tries``), reveal (wrong twice, the answer was shown),
timeout (no answer, revealed), skipped (two polls in a row timed out; not graded)."""

AskAnswerBy = Literal["qa", "model", "fallback"]
"""Who answered a question: qa = a pre-written qa branch, model = the live answerer, fallback = the fixed reply."""

SelfValue = Literal["understood", "unsure", "known"]
"""A self rating: understood 「听懂了」 (0.7), unsure 「还不太懂」 (0.2), known 「我会了」 in the library (0.8)."""

TopicState = Literal["weak", "maybe_weak", "due", "ok", "mastered"]
"""Verdict on a topic (§4.2): weak (≥ 2 graded and mastery < 0.6), maybe_weak (few graded but many questions asked),
due (forgetting risk ≥ 0.5 or past ``due_at``), mastered (≥ 3 graded and mastery ≥ 0.8), ok (none of these)."""

EntrySection = Literal["goals", "style", "habits", "stuck"]
"""The four fixed sections of memory entries: goals 「目标与背景」, style 「讲法偏好」, habits 「学习习惯」,
stuck 「常见卡点」."""

EntrySource = Literal["user", "rule", "model"]
"""Who wrote an entry: user (the learner, or any entry the learner edited), rule (a template over the stats, keyed by
``rule_key``), model (the optional consolidation pass)."""

EntryStatus = Literal["active", "hidden", "orphan"]
"""active; hidden (the learner hid it; a hidden rule entry stays hidden by its ``rule_key``); orphan (every piece of
evidence it cited was deleted: not used until the learner keeps or deletes it)."""

EntryRefKind = Literal["ev", "topic", "user"]
"""What an entry cites: ev (one evidence row), topic (a topic's stats), user (the learner said so)."""

ConsolidateStatus = Annotated[
    Literal["queued", "running", "done", "failed", "cancelled"],
    Field(description="state of a consolidation run (§6): queued, running, done, failed (the batch was rejected "
                      "twice or the model failed; no entry changed), cancelled"),
]


# ---------------------------------------------------------------- learner


class LearnerProfile(Model):
    """What the learner tells about themself (§4.4). Every field may be empty. There is no age, school or name: the
    display name of a ``Learner`` never reaches a prompt."""

    grade: str | None = Field(None, max_length=20, description='school year, from a fixed list in the page ("高二")')
    subjects: list[Subject] = Field(default_factory=list, description="empty = not limited")
    textbook: str | None = Field(None, max_length=40, description="textbook edition")
    goal: str | None = Field(None, max_length=80)
    style: LearnerStyle | None = None
    lang: str | None = Field(None, max_length=16, description='language of explanations, "zh"')


class LearnerPrefs(Model):
    """Playback preferences, one set per learner (§5.3); they replace the browser-wide ``lt.pref.*``. ``None`` =
    the page's default."""

    speed: float | None = Field(None, gt=0, le=4, description="playback rate")
    read_first: bool | None = Field(None, description="play the read stanza (题目朗读) first")
    volume: float | None = Field(None, ge=0, le=1)
    poll_wait_scale: float | None = Field(None, ge=0.5, le=3, description="factor on a poll's wait_ms (the page caps "
                                                                         "the result at 90 s)")


class LearnerSettings(Model):
    """Recording and memory switches (§0, §6.2, §7.2)."""

    keep_words: bool = Field(True, description="keep the words of a question in ask evidence (「记住我问过的原话」)")
    paused: bool = Field(False, description="「暂停记录」: no evidence is written at all")
    auto_consolidate: bool | None = Field(None, description="automatic consolidation; None = on when a task or lesson "
                                                            "writer model is configured")
    retention_days: Literal[30, 90, 365] | None = Field(365, description="evidence older than this is folded into the "
                                                                         "stats and deleted; None = kept for ever")
    daily_cap: Cost | None = Field(None, description="daily spend cap of consolidation; None = 0.5 yuan, or 100 000 "
                                                     "wtok for a model without a price")


class Learner(Model):
    """``GET /api/learners`` item. Ids are ``lr`` + 12 hex digits."""

    id: str
    name: str = Field(min_length=1, max_length=LEARNER_NAME_MAX, description="display name, only for switching")
    default: bool = Field(False, description="the learner created on first start (「我」); it cannot be deleted and "
                                             "owns sessions without a learner")
    profile: LearnerProfile = Field(default_factory=LearnerProfile)
    prefs: LearnerPrefs = Field(default_factory=LearnerPrefs)
    settings: LearnerSettings = Field(default_factory=LearnerSettings)
    created_at: float
    updated_at: float


class LearnerCreate(Model):
    """``POST /api/learners``."""

    name: str = Field(min_length=1, max_length=LEARNER_NAME_MAX)


class LearnerPatch(Model):
    """``PATCH /api/learners/{lid}``: each given part replaces the stored one as a whole."""

    name: str | None = Field(None, min_length=1, max_length=LEARNER_NAME_MAX)
    profile: LearnerProfile | None = None
    prefs: LearnerPrefs | None = None
    settings: LearnerSettings | None = None


# ---------------------------------------------------------------- evidence


class EvidenceTopic(Model):
    """A topic of the question, snapshotted from the library's tags when the evidence was written (§3.4)."""

    topic_id: str
    weight: float = Field(gt=0, le=1)


class _EvidenceBase(Model):
    id: str = Field(description="ULID (26 Crockford base-32 characters, time-ordered)")
    learner_id: str
    ts: float
    session_id: str | None = Field(None, description="chat session")
    conn: str | None = Field(None, description="lesson connection; with kind and ref the idempotency key")
    ref: str = Field(description='poll id (check), turn number (ask), "play", "study" or the evidence id (self)')
    lesson_id: str | None = None
    question_id: int | None = Field(None, description="library question; None when it could not be found")
    subject: Subject | None = None
    topics: list[EvidenceTopic] = Field(default_factory=list, max_length=5)
    quality: float | None = Field(None, ge=0, le=1, description="graded kinds only (check, self)")


class EvidenceStudy(_EvidenceBase):
    """A lesson started playing after ``greet``."""

    kind: Literal["study"]
    paper_id: str | None = None
    loose: bool = Field(False, description="the question is in 「零散题目」 (asked in the chat, not from a paper)")


class EvidencePlay(_EvidenceBase):
    """The playback summary of one connection, folded from its ``pos`` stream when it ends."""

    kind: Literal["play"]
    seen: list[str] = Field(default_factory=list, description="stanza ids reached, in lesson order")
    furthest: str | None = None
    finished: bool = False
    replays: int = Field(0, ge=0, description="jumps back to an earlier stanza")
    skipped: list[str] = Field(default_factory=list, description="stanzas jumped over")
    read_skipped: bool | None = Field(None, description="the read stanza was skipped; None = the lesson has none")
    rate: float | None = Field(None, gt=0, le=4, description="the last pos.rate")
    listen_ms: int = Field(0, ge=0, description="audible time")


class EvidenceAsk(_EvidenceBase):
    """A question settled by ``ruling.commit``."""

    kind: Literal["ask"]
    turn: int = Field(ge=0)
    stanza: str | None = None
    stanza_kind: SchemeKind | None = None
    in_poll: bool = Field(False, description="asked while a poll waited")
    answer_by: AskAnswerBy | None = None
    mode: Literal["voice", "typed"]
    words: str | None = Field(None, max_length=WORDS_MAX, description="what was asked; None when keep_words is off "
                                                                      "or the chat session was deleted")


class EvidenceCheck(_EvidenceBase):
    """The end of a poll. ``quality`` (§3.2): right at try 1 = 1.0, right at try 2 = 0.6, reveal = 0.0, timeout =
    0.1, skipped = None."""

    kind: Literal["check"]
    poll_id: str
    stanza: str | None = None
    stanza_kind: SchemeKind | None = None
    poll_kind: PollKind
    outcome: CheckOutcome
    tries: int = Field(ge=0, description="tries taken (right) or made")
    answer_ms: int | None = Field(None, ge=0, description="from the end of the question to the answer")
    pick: str | None = Field(None, max_length=4, description="letter of the chosen option; the text of an answer is "
                                                             "never kept")


class EvidenceSelf(_EvidenceBase):
    """The learner's own rating at the end of a lesson or in the library."""

    kind: Literal["self"]
    value: SelfValue


Evidence = Annotated[
    Union[EvidenceStudy, EvidencePlay, EvidenceAsk, EvidenceCheck, EvidenceSelf],
    Field(discriminator="kind"),
]
"""One evidence row (§3.1), by ``kind``."""


class EvidencePage(Model):
    """``GET /api/learners/{lid}/evidence``: newest first."""

    items: list[Evidence]
    next: str | None = Field(None, description="cursor of the next page; None = no more")


class SelfReport(Model):
    """``POST /api/learners/{lid}/evidence``: a self rating. At least one of the two ids."""

    question_id: int | None = None
    lesson_id: str | None = None
    value: SelfValue

    @model_validator(mode="after")
    def _one_id(self) -> SelfReport:
        if self.question_id is None and self.lesson_id is None:
            raise ValueError("give question_id or lesson_id")
        return self


class EvidenceDelete(Model):
    """``POST /api/learners/{lid}/evidence/delete``: delete every row matching all given conditions (at least one):
    one question's evidence and / or a time range."""

    question_id: int | None = None
    before: float | None = Field(None, description="ts < before")
    after: float | None = Field(None, description="ts >= after")

    @model_validator(mode="after")
    def _some(self) -> EvidenceDelete:
        if self.question_id is None and self.before is None and self.after is None:
            raise ValueError("give question_id, before or after")
        return self


class EvidenceDeleted(Model):
    """Answer of ``POST …/evidence/delete``."""

    deleted: int = Field(ge=0)


# ---------------------------------------------------------------- topic stats


class TopicStat(Model):
    """``GET /api/learners/{lid}/topics`` item: one topic's stats (§4.2)."""

    topic_id: str
    name: str = Field(description="from the library's topic tree; the id when unknown")
    subject: Subject | None = None
    studied: int = Field(0, ge=0, description="questions studied")
    lessons: int = Field(0, ge=0)
    listen_ms: int = Field(0, ge=0)
    graded: int = Field(0, ge=0, description="graded evidence (check, self): 「依据 n 条」; below 3 「还说不准」")
    mastery: float | None = Field(None, ge=0, le=1, description="None without graded evidence")
    risk: float | None = Field(None, ge=0, le=1, description="forgetting risk")
    due_at: float | None = Field(None, description="next review")
    asks_30d: int = Field(0, ge=0)
    replays_30d: int = Field(0, ge=0)
    skips: int = Field(0, ge=0, description="polls skipped")
    last_ts: float | None = None
    state: TopicState


class TopicStatRecord(Model):
    """A whole ``topic_stats`` row, for export / import (it holds the folded counts, which evidence cannot rebuild)."""

    topic_id: str
    studied: int = 0
    lessons: int = 0
    listen_ms: int = 0
    graded: int = 0
    mastery: float | None = None
    stability: float | None = None
    difficulty: float | None = None
    risk: float | None = None
    due_at: float | None = None
    asks_30d: int = 0
    replays_30d: int = 0
    skips: int = 0
    last_ts: float | None = None
    base: dict[str, float | None] = Field(default_factory=dict, description="counts and review state folded from evidence "
                                                                   "that the retention period deleted")


# ---------------------------------------------------------------- memory entries


class EntryRef(Model):
    """One citation of an entry, shown as a superscript that opens the evidence."""

    kind: EntryRefKind
    id: str | None = Field(None, description="evidence id (ev) or topic id (topic); None for user")
    label: str = Field("", description="display text filled by the tutor (time, paper and number, stanza, result)")
    days_ago: int | None = Field(None, ge=0, description="age of the cited evidence in whole days")


class MemoryEntry(Model):
    """One memory entry (§4.3). ``GET /api/learners/{lid}/entries`` item."""

    id: str = Field(description="m_<ULID>")
    section: EntrySection
    text: str = Field(max_length=ENTRY_TEXT_MAX)
    source: EntrySource
    rule_key: str | None = Field(None, description="rule entries: the template key, stable across refreshes")
    refs: list[EntryRef] = Field(default_factory=list)
    status: EntryStatus = "active"
    run_id: str | None = Field(None, description="model entries: the run that last wrote it")
    created_at: float
    updated_at: float


class EntryCreate(Model):
    """``POST /api/learners/{lid}/entries``: the learner writes an entry (source user)."""

    section: EntrySection
    text: str = Field(min_length=1, max_length=ENTRY_TEXT_MAX)


class EntryPatch(Model):
    """``PATCH /api/learners/{lid}/entries/{mid}``. Changing the text makes the entry the learner's (source user);
    ``status`` active keeps an orphan, hidden hides."""

    text: str | None = Field(None, min_length=1, max_length=ENTRY_TEXT_MAX)
    section: EntrySection | None = None
    status: Literal["active", "hidden"] | None = None


class MemoryAdd(Model):
    """Add an entry. ``refs`` use the syntax ``ev:<evidence id>``, ``topic:<topic id>`` or ``user``."""

    op: Literal["add"]
    section: EntrySection
    text: str = Field(max_length=ENTRY_TEXT_MAX)
    refs: list[str]


class MemoryEdit(Model):
    """Replace a model entry's text and citations."""

    op: Literal["edit"]
    target_id: str
    new_text: str = Field(max_length=ENTRY_TEXT_MAX)
    new_refs: list[str]


class MemoryDelete(Model):
    """Delete a model entry."""

    op: Literal["delete"]
    target_id: str
    reason: str = Field("", max_length=ENTRY_TEXT_MAX)


MemoryOp = Annotated[Union[MemoryAdd, MemoryEdit, MemoryDelete], Field(discriminator="op")]
"""One operation of a consolidation batch (same shape as DeepTutor's memory ops); a batch is validated whole."""


# ---------------------------------------------------------------- consolidation


class ConsolidateEstimate(Model):
    """``POST /api/learners/{lid}/consolidate/estimate``."""

    new_evidence: int = Field(ge=0, description="evidence since the last run")
    cost: Cost | None = Field(None, description="None when no model is configured")
    allowed: bool
    reason: str | None = Field(None, description="why not allowed: no_model, no_new_evidence, budget, running, "
                                                 "paused, lesson_open")


class ConsolidateRun(Model):
    """A consolidation run (§6): ``POST …/consolidate``, ``GET …/runs`` item. The newest 50 are kept."""

    id: str
    status: ConsolidateStatus
    started_at: float
    finished_at: float | None = None
    seq_from: int | None = Field(None, description="evidence seq range read (exclusive from, inclusive to)")
    seq_to: int | None = None
    ops: list[MemoryOp] = Field(default_factory=list, description="the applied batch (empty unless done)")
    cost: Cost | None = None
    reason: str | None = Field(None, description="reason code of a failure or cancellation")


# ---------------------------------------------------------------- uses


class Recommendation(Model):
    """``GET /api/learners/{lid}/recommend`` item (§5.4)."""

    question: QuestionSummary
    score: float
    reasons: list[str] = Field(min_length=1, description="why, one line each")
    estimate: Cost | None = Field(None, description="cost of preparing its lesson; None when the lesson is ready")


class Primer(Model):
    """``GET /api/learners/{lid}/primer``: the card shown before a lesson (§5.2); 204 when there is nothing."""

    lines: list[str] = Field(min_length=1, max_length=4)


class LessonMastery(Model):
    """``GET /api/learners/{lid}/lesson-mastery?lesson_id&question_id`` (v1.0 fix, §5.3): has the learner mastered what
    the lesson teaches? A lesson's stanzas carry no topics of their own; they all teach the question's topics (§3.4:
    the topics of the question, snapshotted like evidence). When every one of them is ``mastered``, the scheme rail
    marks the lesson's recap stanzas 「已掌握，可跳过」 (a quiet marker: nothing is skipped). Empty lists when the lesson
    has no single library question, the question no graded topic, or the learner no data."""

    question_id: int | None = Field(None, description="the question the lesson was matched to; None when none")
    topics: list[str] = Field(default_factory=list, description="the question's graded topics (weight >= 0.5)")
    mastered: list[str] = Field(default_factory=list, description="those of them in state mastered")
    all_mastered: bool = Field(False, description="topics is not empty and every one is mastered")


class OverviewCounts(Model):
    evidence: int = Field(0, ge=0)
    questions: int = Field(0, ge=0, description="questions studied")
    lessons: int = Field(0, ge=0, description="lessons started")
    graded: int = Field(0, ge=0)
    entries: int = Field(0, ge=0, description="active entries")


class RecentStudy(Model):
    """A recently studied question; ``finished`` false = 「上次没听完的课」."""

    question_id: int | None = None
    lesson_id: str | None = None
    ts: float
    finished: bool = False


class Adjustment(Model):
    """A playback adjustment the tutor made or suggests (§5.3), shown with its reason and a switch."""

    key: str = Field(description="read_first, poll_wait, …")
    text: str = Field(description="what it does")
    because: str = Field(description="「因为…」")
    on: bool


class LearnerOverview(Model):
    """``GET /api/learners/{lid}/overview``: the 「概况」 tab and the home card."""

    counts: OverviewCounts = Field(default_factory=OverviewCounts)
    weak: list[TopicStat] = Field(default_factory=list)
    due: list[TopicStat] = Field(default_factory=list)
    recent: list[RecentStudy] = Field(default_factory=list)
    adjustments: list[Adjustment] = Field(default_factory=list)


MasteryRow = dict[str, str | int | float | None]


class MasteryExport(Model):
    """v1.3 (docs/V13-ARCH.md §4.5; WP13-7): the guided-learning rows of one learner, ``learner.db`` migration 0002,
    one object per row with the table's columns as stored (``*_json`` columns are JSON text; ``learner_id`` left
    out). Path leases are not exported: they belong to a running turn. On import every row must have exactly the
    table's columns."""

    paths: list[MasteryRow] = Field(default_factory=list, description="mastery_paths")
    topics: list[MasteryRow] = Field(default_factory=list, description="mastery_topic_meta")
    sessions: list[MasteryRow] = Field(default_factory=list, description="mastery_path_sessions")
    interactions: list[MasteryRow] = Field(default_factory=list, description="mastery_interactions")
    events: list[MasteryRow] = Field(default_factory=list, description="mastery_events (without id), by id")
    evidence: list[MasteryRow] = Field(default_factory=list, description="mastery_learning_evidence")


def _no_mastery(v: object) -> bool:
    """``exclude_if`` of ``LearnerExport.mastery``: a learner without guided learning exports the v1.0 bytes."""
    return v is None


class LearnerExport(Model):
    """``GET /api/learners/{lid}/export`` and ``POST …/import``: everything about one learner. Only files written by
    this project are imported (``v`` checked, every row validated)."""

    v: Literal[1]
    exported_at: float
    learner: Learner
    evidence: list[Evidence] = Field(default_factory=list, description="oldest first")
    topics: list[TopicStatRecord] = Field(default_factory=list)
    entries: list[MemoryEntry] = Field(default_factory=list)
    runs: list[ConsolidateRun] = Field(default_factory=list)
    mastery: MasteryExport | None = Field(None, exclude_if=_no_mastery,
                                          description="v1.3: guided learning (absent: the learner has none)")
