"""Question library contracts, v0.9a part (WP9-0; docs/V09-ARCH.md §3, §4.2, §9; handoff docs/handoff/V09-0.md).

Whole papers are imported, split into questions and kept in the tutor's ``data/library.db``. Three groups of types:

* ingest → tutor (``PageLayout``, ``SplitPlan`` and the requests / answers of the page-level ingest routes,
  §9.4). Both services import these models, so they have one definition.
* tutor REST under ``/api/library`` (§9.1): import batches, papers, questions, opening a question.
* SSE events of ``GET /api/library/events`` (§9.2): ``import`` (``ImportProgress``), ``paper`` (``PaperChanged``),
  ``question`` (``QuestionState``).

Geometry: every ``Rect`` and ``Quad`` here is page-normalised 0..1 of the page image it belongs to (x right, y down,
origin top-left), like the anchor index. Pages of a paper are numbered from 0 across all its source files.
Line ids are ``p<n>.L<k>`` (page n from 0, k from 1 in reading order), figure ids ``p<n>.fig<k>``.

Answers printed on the paper (the 「参考答案」 zone and 【答案】【解析】 lines inside a question) never enter a
question's ``text``, its question material or the search index; they travel only in ``SplitQuestion.answer`` and
``QuestionDetail.answer`` (asked for explicitly). Names from the paper header are never in any of these models.

Later milestones extend this module (v0.9b WP9-E0: search fields, topics, queue and spend; v0.9c WP9-I0: split edits,
``answer_check``, handoff docs/handoff/V09-I0.md); fields they add are left out of the JSON when absent so v0.9a
payloads keep their bytes."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_serializer, model_validator

from .anchor import AnchorChar
from .common import Model, Quad



def _unset(v: object) -> bool:
    """``exclude_if`` of the fields v0.9b added to v0.9a models: ``None`` is left out of the JSON, so a v0.9a payload
    keeps its exact bytes."""
    return v is None


# ---------------------------------------------------------------- limits and thresholds

PAPER_MAX_BYTES = 100 * 1024 * 1024
"""One file of a library import (the chat upload keeps its 40 MB)."""
PAPER_MAX_PAGES = 200
"""Pages of one PDF of a library import (the chat upload keeps its 20)."""
REVIEW_BELOW = 0.8
"""A page whose split confidence is below this is 「待校对」; also the bar for the chat's one-photo-many-questions
choice (§7.6)."""
ASSIST_CONFIDENCE = 0.85
"""The confidence written for a page whose split was taken from the model pass (v0.9c); a user's split is 1.0."""
SPLIT_KEEP = 20
"""Split revisions kept per paper (v0.9c, §3.7): the newest ones; the current revision is never pruned."""
SPLIT_EDITS_MAX = 200
"""Edits in one ``SplitEditRequest``."""

Rect = Annotated[
    tuple[float, float, float, float],
    Field(description="[x0,y0,x1,y1] left, top, right, bottom; page-normalised 0..1"),
]

# ---------------------------------------------------------------- shared literals

QType = Literal["choice", "multi", "blank", "answer", "judge", "other"]
"""Question type: choice 单选, multi 多选, blank 填空, answer 解答, judge 判断, other."""

Subject = Literal["math", "physics", "chem", "bio", "chinese", "english", "history", "geo", "politics", "other"]
"""School subject of a paper. Topic trees (v0.9b) exist for math, physics, chem and bio only."""

PaperSource = Literal["upload", "text", "chat", "gen"]
"""upload: files (PDF / photos); text: pasted whole-paper text; chat: the virtual paper 「零散题目」 holding the
problems sent in chat (one per library); gen (v1.4, docs/V14-ARCH.md §4.5): one virtual paper per generated practice
set, 「练习 · {主题} · MM-DD」, status ready."""

PaperStatus = Literal["importing", "ready", "review", "partial", "failed"]
"""importing: pages still being read; ready: every page done, none below ``REVIEW_BELOW``; review: done but some page
is 「待校对」; partial: some page or question failed, the rest is in; failed: nothing usable."""

QuestionPrep = Literal["none", "queued", "paused", "running", "ready", "failed"]
"""The badge of a question's lesson (§6.1), deliberately not ``LessonStatus``: none 未备, queued 排队中,
paused 已暂停 (queued while the whole queue is paused), running 备课中, ready 可以听, failed 失败. v0.9a has no
queue, so it only uses none / running / ready / failed."""

TextSource = Literal["pdf_text", "ocr"]
"""Where a page's text came from: the PDF text layer (super / subscripts restored) or OCR."""

LineKind = Literal["section", "qstart", "part", "option", "answer_head", "answer_inline", "caption", "title", "noise",
                   "text"]
"""Class of a layout line (§3.3 step 7): section 大题 heading; qstart a line starting with a question number;
part 小问 「(1)」; option 选项 (a line may hold several); answer_head the heading of the answer zone; answer_inline
【答案】【解析】…; caption 「图 n」; title the paper title; noise page header / footer / page number; text any other
line. A ``qstart`` the splitter does not accept stays ``qstart`` here (the split decides)."""

SplitAuthor = Literal["rule", "model", "user"]
"""Who wrote a split revision: the deterministic splitter, the model pass (v0.9c) or a review edit (v0.9c)."""

SplitFlag = Literal["gap", "tall", "figure_unassigned", "mid_column", "unassigned_lines", "no_questions",
                    "cross_page", "assist_rejected", "failed"]
"""Why a page or question may need review (§3.4 step 7): gap = a number skipped in the sequence; tall = one question
takes over 60% of the height of a multi-column page; figure_unassigned = a figure no question owns; mid_column = a
question number in the middle of a column; unassigned_lines = body lines outside every question; no_questions = a
page without questions; cross_page = the question continues on another page or column (informational);
assist_rejected = the model pass was rejected; failed = the page could not be read."""

ImportStatus = Literal["open", "running", "done", "cancelled"]
"""Import batch: open = accepting files (``POST …/files``, ``…/text``) until ``…/start``; running; done = every item
finished (each item has its own state, some may have failed); cancelled."""

ImportItemState = Literal["queued", "running", "done", "partial", "duplicate", "failed", "cancelled"]
"""Import item: queued (uploaded, waiting); running; done; partial (some pages failed, the paper is in);
duplicate (the file is already in the library, ``duplicate_of`` names the paper, nothing is redone); failed;
cancelled."""

ImportStep = Literal["pages", "layout", "split", "crop", "store"]
"""What an import item is doing: rasterising pages, reading page layouts, splitting, cropping question materials,
writing the library."""

AnswerSource = Literal["key_section", "inline"]
"""Where a printed answer came from: the 「参考答案」 zone at the end, or 【答案】【解析】 lines in the question."""

KeyStatus = Literal["ok", "open", "none"]
"""v1.4: the check of a generated question's key (``gen_keys.verified``): ok = the vet layer confirmed it
(「答案已核对」); open = it could not be checked (an open answer, no ``verify``); none = never checked."""

TagSource = Literal["rule", "card", "model", "user"]
"""Where a topic tag came from (§4.4): ``rule`` keyword rules, ``card`` harvested from the lesson's card.json,
``model`` the optional tagging prompt, ``user`` added by the teacher."""

TopicKind = Literal["solid3d", "plot2d", "chem", "pedigree", "mol3d", "plane2d"]
"""Template figure kinds a topic leaf may carry (§4.3 「可能走精确档」); only a hint."""

QuestionSort = Literal["relevance", "paper", "recent"]
"""Order of ``GET /api/library/questions``: relevance = bm25 (only with ``find``; otherwise falls back to paper),
paper = paper title, then printed order, recent = paper ``updated_at`` desc, then printed order. Ties always break by
paper id and ``ord``."""

SearchMode = Literal["list", "fts", "scan"]
"""How a ``QuestionPage`` was produced: list (no ``find``), fts (bigram phrases through ``qfts``), scan (``find``
was only single characters: ``instr`` scan over ``questions.text``)."""

CostUnit = Literal["cny", "wtok"]
"""Unit of a ``Cost``: cny = yuan (the model has a ``ModelPrice``), wtok = weighted tokens
(input + 5 × output + 0.1 × cache read + 1.25 × cache write)."""

QueuePauseReason = Literal["user", "model_auth", "model_not_configured", "budget", "rate_limited"]
"""Why the whole queue is paused (§6.3): user pressed pause; model_auth / model_not_configured: connection problem,
go to settings; budget: the daily cap is reached; rate_limited: 3 jobs failed with a rate limit in one minute
(resumes by itself at ``resume_at``)."""

PrepJobState = Literal["queued", "running", "done", "failed", "cancelled"]
"""State of a queue row (§6.1). A paused queue does not change rows (the switch is in ``meta``)."""

AnswerCheck = Literal["agree", "differ", "unknown"]
"""Printed answer vs the lesson's final answer (v0.9c, §5.3): agree 一致, differ 不一致, unknown 比不了 (one side does
not parse, or the lesson has no final answer). Absent / null = not compared (no printed answer, no ready lesson, or
compared before v0.9c). Shown to the user only; never in lesson data."""

MarkTarget = Literal["question", "answer", "ignore"]
"""What a ``mark`` edit makes of the selected lines: the question's text lines, its answer lines, or ignored."""

PrepPriority = Annotated[int, Field(ge=0, le=2, description="0 chat / 「现在就听」, 1 opened in the library, 2 batch")]

# ---------------------------------------------------------------- ingest → tutor: page layout


class LayoutLine(Model):
    """One text line of a page, in reading order. ``text`` is exactly the concatenation of ``chars[i].c`` (the
    ``AnchorLine`` rule, so a question material's anchor lines are these lines with new ids and moved boxes).
    Super / subscripts restored from a PDF text layer are written ``x^2``, ``a_n``; a run of two or more scripted
    glyphs is braced: ``x^{10}``, ``a_{n+1}``. The markers ``^ _ { }`` are chars of their own with a zero-width quad
    at the left edge of the next glyph and ``conf`` 1. OCR lines carry what OCR read (it drops scripts, §2.3)."""

    id: str = Field(description='"p<n>.L<k>": page n from 0, k from 1 in reading order')
    text: str = Field(description="exactly the concatenation of chars[i].c")
    quad: Quad = Field(description="line box in the original page image (not deskewed), page-normalised")
    chars: list[AnchorChar]
    conf: float = Field(description="0..1; 1 for the text layer")
    column: int | None = Field(description="index into PageLayout.columns; null = a full-width line (通栏)")
    kind: LineKind

    @model_validator(mode="after")
    def _text_matches_chars(self) -> "LayoutLine":
        if "".join(ch.c for ch in self.chars) != self.text:
            raise ValueError(f"{self.id}: text must equal the concatenation of chars")
        return self


class LayoutFigure(Model):
    """A figure (large ink blob without text, ``layout.find_figures``) of a page."""

    id: str = Field(description='"p<n>.fig<k>", k from 1, top to bottom within a column')
    rect: Rect
    column: int | None = Field(description="index into PageLayout.columns; null = spans the columns")


class PageLayout(Model):
    """``POST /papers/{pid}/pages/{n}/layout`` of ingest, also ``data/papers/<pid>/layout/<n>.json``. Header lines
    with a student's name are not here at all (only counted in ``redacted``) and are painted white on the page
    image."""

    page: int = Field(description="page number in the paper, from 0")
    w: int = Field(description="pixel width of the page image pages/<n>.webp")
    h: int = Field(description="pixel height of the page image")
    source: TextSource
    skew: float = Field(description="degrees the text is rotated (counter-clockwise positive); coordinates stay those "
                                    "of the original image, only the reading-order analysis was deskewed")
    columns: list[Rect] = Field(description="the columns left to right; one entry for a single-column page")
    lines: list[LayoutLine] = Field(description="reading order: full-width lines above the columns, each column "
                                                "top to bottom, full-width lines below")
    figures: list[LayoutFigure]
    redacted: int = Field(0, description="header lines removed and painted white (name, class, number …)")
    confidence: float = Field(description="0..1, how well the text was read: mean char confidence, 1 for a text "
                                          "layer. Not the split confidence (PageSplitInfo.confidence)")


class RasterRequest(Model):
    """Body of ingest ``POST /papers/{pid}/files/{k}/pages``: rasterise ``data/papers/<pid>/in/<k>`` (written by the
    tutor) into ``pages/<n>.webp``."""

    start: int = Field(0, ge=0, description="paper page number given to the first page of this file (the pages of "
                                            "the earlier files of a photo group come first)")
    max_pages: int = Field(PAPER_MAX_PAGES, ge=1, le=PAPER_MAX_PAGES)
    redact: bool = Field(True, description="paint the header name lines of the paper's first page white before its "
                                           "image is first written (§3.3 step 4); the layout step does it again")


class RasterPage(Model):
    n: int = Field(description="paper page number, from 0")
    file_page: int = Field(description="page number within the source file, from 0")
    w: int
    h: int
    text_layer: bool = Field(description="the page has a usable PDF text layer (§3.3 step 1)")
    reason: str | None = Field(None, description="set when this page could not be rasterised (reason code); the "
                                                 "other pages go on")


class RasterResult(Model):
    """Answer of ``POST /papers/{pid}/files/{k}/pages``."""

    pages: list[RasterPage]


class LayoutRequest(Model):
    """Body of ingest ``POST /papers/{pid}/pages/{n}/layout``."""

    redact: bool = Field(True, description="drop the header name lines and paint them white (§3.3 step 4)")


class SplitRequest(Model):
    """Body of ingest ``POST /papers/{pid}/split``: split the pages whose ``layout/<n>.json`` exist."""

    pages: list[int] = Field(description="paper page numbers in order; failed pages left out (their place stays empty)")
    rev: int = Field(1, ge=1, description="revision number written into the plan")


class CropResult(Model):
    """Answer of ingest ``POST /papers/{pid}/crop`` (body: one ``SplitQuestion``): the question material."""

    material_id: str = Field(description='"m…": from the stitched image, so cropping the same question again '
                                         "gives the same id")
    text: str = Field(description="Material.text of the question material; equals SplitQuestion.text")
    fig_hash: str | None = Field(None, exclude_if=_unset, description="dHash (16 hex digits) of the question's largest "
                                                                      "figure, null when it has none; tutor stores it "
                                                                      "in questions.fig_hash for same-question tests")


class ProbeQuestion(Model):
    """One question found in a probed picture: its material (cropped, in the materials store, no paper)."""

    label: str
    text: str = Field(description="the question's text as read (answers excluded); the picker shows it when there is no picture")
    material_id: str | None = Field(None, description='"m…" of the question\'s crop; null when it could not be cropped')
    thumb: str | None = Field(None, exclude_if=_unset, description="URL of the crop's picture; filled by tutor")
    confidence: float = Field(description="0..1")


class ProbeResult(Model):
    """Answer of ingest ``POST /probe`` and tutor ``POST /api/library/probe``: how a picture splits, without a paper
    being stored (the page images and layout live in a temporary directory that is gone when the call returns; only the
    question crops are kept, as chat uploads are)."""

    questions: list[ProbeQuestion]
    pages: int = Field(ge=0, description="pages read")
    confidence: float | None = Field(None, description="the lowest page confidence of the split; null: nothing was read")


# ---------------------------------------------------------------- split plan


class SplitRegion(Model):
    """One piece of a question on one page (a question that runs over a column or page has several, in order)."""

    page: int
    rect: Rect
    lines: list[str] = Field(description="line ids in reading order")


class PageRect(Model):
    page: int
    rect: Rect


class SplitPart(Model):
    """A sub-question 「(1)」: a character range of ``SplitQuestion.text``."""

    label: str = Field(description='as printed without brackets: "1", "2", "ⅰ", "①"')
    c0: int = Field(description="start offset in the question text (code points)")
    c1: int = Field(description="end offset, exclusive")


class SplitOption(Model):
    label: str = Field(description='"A" … "D" (half-width, upper case)')
    text: str = Field(description="the option's text without its label")


class SplitAnswer(Model):
    """The printed answer of a question. Never part of the question text or material."""

    text: str
    source: AnswerSource
    lines: list[str] = Field(description="line ids it was read from (answer_lines of the question for inline answers, "
                                         "answer-zone lines for key_section)")


class SplitSection(Model):
    """A 大题 heading: 「一、选择题：本题共 8 小题，每小题 5 分」."""

    ord: int = Field(description="from 0, in paper order")
    label: str = Field(description="the heading text as printed (up to the colon)")
    qtype: QType | None = Field(None, description="from the heading name; null = not named")
    score_each: float | None = Field(None, description="「每小题 m 分」")
    line: str | None = Field(None, description="line id of the heading; null for pasted text")


class SplitQuestion(Model):
    """One question of a split, also the body of ingest ``POST /papers/{pid}/crop``. Pasted text (no pages) has
    ``regions``, ``figures``, ``masks``, ``answer_lines`` empty and is never cropped (``text_material``)."""

    key: str = Field(description='unique within one revision; the rule splitter writes "q1", "q2", … in paper order')
    label: str = Field(description='the printed number, "17"')
    section: int | None = Field(None, description="SplitSection.ord it belongs to; null = before any section")
    qtype: QType
    score: float | None = Field(None, description="「（12 分）」 or the section's score_each")
    text: str = Field(description='the question lines\' texts joined with "\\n"; answers excluded; this becomes '
                                  "Material.text of the question material and questions.text")
    regions: list[SplitRegion]
    figures: list[str] = Field(default_factory=list, description="figure ids, in order")
    parts: list[SplitPart] = Field(default_factory=list)
    options: list[SplitOption] = Field(default_factory=list)
    answer_lines: list[str] = Field(default_factory=list, description="line ids inside the regions that hold the "
                                                                      "question's 【答案】【解析】: painted white in the "
                                                                      "crop, never in text")
    masks: list[PageRect] = Field(default_factory=list, description="areas painted white in the crop (review "
                                                                    "redactions, v0.9c)")
    answer: SplitAnswer | None = None
    confidence: float = Field(description="0..1")
    flags: list[SplitFlag] = Field(default_factory=list)


class PageSplitInfo(Model):
    n: int
    confidence: float = Field(description="0..1, §3.4 step 7; below REVIEW_BELOW the page is 「待校对」")
    flags: list[SplitFlag] = Field(default_factory=list)


class SplitPlan(Model):
    """Answer of ingest ``POST /papers/{pid}/split``; ``data/papers/<pid>/split.json``; ``split_revisions.plan_json``;
    ``GET /api/library/papers/{pid}/split`` (v0.9c)."""

    paper_id: str
    rev: int = Field(ge=1)
    author: SplitAuthor
    pages: list[PageSplitInfo]
    sections: list[SplitSection]
    questions: list[SplitQuestion] = Field(description="paper order")
    ignored: list[str] = Field(default_factory=list, description="line ids deliberately in no question (noise, title, "
                                                                 "section headings are implicit and not listed)")
    answer_zone: list[SplitRegion] = Field(default_factory=list, description="the 「参考答案」 zone, possibly over "
                                                                             "several columns / pages; painted grey "
                                                                             "in review")
    base_rev: int | None = Field(None, ge=1, exclude_if=_unset, description="v0.9c: the revision this one was made "
                                                                            "from (review edits, model pass); undo "
                                                                            "goes back to it. Absent for the first "
                                                                            "rule split")


# ---------------------------------------------------------------- imports (tutor REST)


class ImportOptions(Model):
    redact_names: bool = Field(True, description="drop and paint white the header name lines (§8)")
    photos: Literal["one", "each"] = Field("one", description="photos without a group: one paper for all of them "
                                                              "(pages in upload order) or one paper each")
    auto_prep: bool = Field(False, description="queue every question for prep after import (v0.9b; ignored before)")


class ImportCreate(Model):
    """``POST /api/library/imports``."""

    options: ImportOptions = Field(default_factory=ImportOptions)


class ImportText(Model):
    """``POST /api/library/imports/{bid}/text``: a pasted whole paper."""

    text: str = Field(min_length=1, max_length=200_000)
    title: str | None = Field(None, max_length=100)


class ImportItem(Model):
    """One uploaded file or pasted text of a batch. Answer of ``POST …/files`` and ``…/text``. The file name is
    shown here only; it is never logged or indexed."""

    batch_id: str
    ord: int = Field(description="from 0, upload order; within a photo group it is the page order")
    kind: Literal["pdf", "photo", "text"]
    name: str = Field(description="file name as uploaded (display only); the title for pasted text")
    bytes: int
    group: str | None = Field(None, description="photo group: items with the same group become one paper")
    file_sha: str = Field(description="sha256 hex of the file (of the UTF-8 text for pasted text)")
    paper_id: str | None = None
    state: ImportItemState
    pages_done: int = 0
    pages_total: int = 0
    questions: int = Field(0, description="questions split out so far")
    reason: str | None = Field(None, description="failed / partial: reason code")
    duplicate_of: str | None = Field(None, description="duplicate: the paper id already holding this file")


class ImportBatch(Model):
    """``POST /api/library/imports``, ``GET …/{bid}``, ``…/start``, ``…/cancel``."""

    id: str = Field(description='"ib" + 12 hex')
    status: ImportStatus
    options: ImportOptions
    items: list[ImportItem]
    created_at: float = Field(description="seconds since the epoch")
    updated_at: float


class ImportProgress(Model):
    """Data of the SSE event ``import``: after each page, each split, a failure."""

    batch_id: str
    ord: int
    paper_id: str | None = None
    state: ImportItemState
    step: ImportStep | None = None
    pages_done: int
    pages_total: int
    questions: int
    reason: str | None = None


# ---------------------------------------------------------------- papers


class PaperMeta(Model):
    """Editable metadata of a paper (§4.3). v0.9a fills ``subject`` / ``year`` / ``exam`` only where the title says
    so plainly; WP9-F's rules fill the rest."""

    subject: Subject | None = None
    year: int | None = Field(None, description="exam year, 2025")
    region: str | None = Field(None, description='province / city or 「全国」: "北京"')
    exam: str | None = Field(None, description='paper name in the exam system (卷别): "新课标Ⅰ卷", "全国甲卷"')
    grade: str | None = Field(None, description='"高三"')


class PrepCounts(Model):
    """Questions of a paper by badge; ``queued`` includes paused ones."""

    none: int = 0
    queued: int = 0
    running: int = 0
    ready: int = 0
    failed: int = 0


class PaperSummary(Model):
    """One paper of ``GET /api/library/papers`` (ordered by ``updated_at`` desc)."""

    id: str = Field(description='"pp" + 12 hex')
    title: str = Field(description="from the title line, else the file name without extension, else 「未命名试卷」")
    title_set: bool = Field(False, description="the user renamed it (kept over later guesses)")
    source: PaperSource
    meta: PaperMeta
    status: PaperStatus
    page_count: int
    pages_done: int = Field(description="pages read so far (for 「导入中 5/12 页」)")
    review_pages: int = Field(0, description="pages below REVIEW_BELOW (「待校对 n 页」)")
    question_count: int
    counts: PrepCounts
    split_rev: int = Field(0, description="current split revision; 0 = not split yet")
    created_at: float
    updated_at: float


class PaperList(Model):
    """``GET /api/library/papers?cursor&limit&subject&year&exam&status&source``."""

    items: list[PaperSummary]
    next_cursor: str | None = Field(None, description="opaque; null = last page")


class SectionInfo(Model):
    ord: int
    label: str
    qtype: QType | None = None
    score_each: float | None = None


class PageInfo(Model):
    """One page of a paper. Image: ``/api/library/papers/{pid}/pages/{n}`` (image/webp)."""

    n: int
    w: int
    h: int
    status: Literal["pending", "done", "failed"]
    reason: str | None = None
    text_source: TextSource | None = None
    confidence: float | None = Field(None, description="split confidence of the page; null before the split")


class PaperPatch(Model):
    """``PATCH /api/library/papers/{pid}``: absent = unchanged, null = clear (title cannot be cleared)."""

    title: str | None = Field(None, min_length=1, max_length=100)
    subject: Subject | None = None
    year: int | None = Field(None, ge=1950, le=2100)
    region: str | None = Field(None, max_length=40)
    exam: str | None = Field(None, max_length=40)
    grade: str | None = Field(None, max_length=20)


class PaperChanged(Model):
    """Data of the SSE event ``paper``: metadata, split revision, status or badge counts changed."""

    id: str
    rev: int = Field(description="split revision")
    status: PaperStatus
    counts: PrepCounts


# ---------------------------------------------------------------- questions


class QuestionOption(Model):
    label: str
    text: str


class QuestionPart(Model):
    label: str
    c0: int
    c1: int


class QuestionAnswer(Model):
    """A question's answer (``QuestionDetail?answer=1``): the printed one, or (v1.4, source gen) a generated
    question's key, only once this learner answered it."""

    text: str
    source: Literal["key_section", "inline", "gen"] = Field(description="AnswerSource of a printed answer; v1.4 gen = "
                                                                        "a generated question's key")
    explanation: str | None = Field(None, exclude_if=_unset, description="v1.4, gen only: the worked explanation")


class TopicTag(Model):
    """A topic on a question (v0.9b). ``name`` is the leaf's Chinese name; a free tag harvested from a card whose
    method name matched no leaf has ``id`` = ``free:<name>``."""

    id: str = Field(description='topic id, "math.solid.dihedral"')
    name: str
    source: TagSource


class SimilarQuestion(Model):
    """Another question that is the same (shares the lesson) or near (variant), v0.9b (§4.6)."""

    id: int
    paper_id: str
    paper_title: str
    label: str = Field(description='printed number, "17"')
    kind: Literal["same", "near"]
    score: float = Field(description="text similarity 0..1 (same: 1)")
    diff: list[str] = Field(default_factory=list, description='up to 3 differences, 「『Aa』→『aa』」 (near only)')
    prep: QuestionPrep
    excerpt: str = Field(description="start of its text, at most 80 characters")


class QuestionSummary(Model):
    """A question row (paper view, ``PaperDetail.questions``, ``QuestionPage.items``)."""

    id: int = Field(description="library id; never reused after a delete")
    paper_id: str
    ord: int = Field(description="from 0, paper order")
    label: str = Field(description='printed number, "17"')
    section_ord: int | None = None
    qtype: QType
    score: float | None = None
    excerpt: str = Field(description="the start of the question text, at most 120 characters")
    options: list[QuestionOption] = Field(default_factory=list, description="choice questions: shown in the row")
    has_figure: bool = False
    answer_known: bool = Field(False, description="a printed answer exists (its text needs QuestionDetail ?answer=1)")
    material_id: str | None = Field(None, description="question material; null for pasted text (text-only)")
    thumb: str | None = Field(None, description="URL of the question material image, "
                                                "/api/materials/{material_id}/pages/0.png; null without a material")
    lesson_id: str | None = None
    prep: QuestionPrep
    prep_reason: str | None = Field(None, description="failed: LessonState.reason")
    # v0.9b (WP9-E0). All optional: v0.9a payloads stay valid, and a v0.9a server leaves them null.
    paper_name: str | None = Field(None, exclude_if=_unset, description="title of the paper, for search results that mix papers (a "
                                                    "paper view leaves it null; QuestionDetail has paper_title)")
    hl: list[tuple[int, int]] | None = Field(None, exclude_if=_unset, description="search only: [start, end) character ranges of the "
                                                               "query pieces inside ``excerpt`` (code points of the "
                                                               "original text; the page wraps them in <mark>); "
                                                               "null without ``find``")
    similar: int | None = Field(None, exclude_if=_unset, ge=0, description="number of near questions (kind near) in the library; "
                                                         "null = not computed")
    topics: list[TopicTag] | None = Field(None, exclude_if=_unset, description="topic tags, strongest first; null = not loaded")
    difficulty: int | None = Field(None, exclude_if=_unset, ge=1, le=3, description="the user's value, else the estimate; 1 易 2 中 3 难")
    difficulty_set: bool | None = Field(None, exclude_if=_unset, description="true: the user set ``difficulty``; false: it is an "
                                                          "estimate (the page writes 「估计」)")
    # v0.9c (WP9-I0)
    answer_check: AnswerCheck | None = Field(None, exclude_if=_unset, description="v0.9c: printed answer vs the lesson's "
                                                                                  "answer; null / absent = not compared")
    # v1.4 (WP14-0, docs/V14-ARCH.md §4.5)
    generated: bool | None = Field(None, exclude_if=_unset, description="v1.4: written by the question pipeline (its "
                                                                        "paper's source is gen); absent = not "
                                                                        "generated")
    key_status: KeyStatus | None = Field(None, exclude_if=_unset, description="v1.4, generated only: the key's check "
                                                                              "(never the key itself)")


class QuestionDetail(QuestionSummary):
    """``GET /api/library/questions/{id}?answer=1``."""

    paper_title: str
    text: str = Field(description="the whole question text (no answers)")
    parts: list[QuestionPart] = Field(default_factory=list)
    session_id: str | None = Field(None, description="the chat session opened for it, if any")
    answer: QuestionAnswer | None = Field(None, description="only with ?answer=1; else always null")
    same: list[SimilarQuestion] | None = Field(None, exclude_if=_unset, description="v0.9b: questions that share its lesson (kind "
                                                                 "same); null = not computed")
    near: list[SimilarQuestion] | None = Field(None, exclude_if=_unset, description="v0.9b: similar questions (kind near), best score "
                                                                 "first, at most 20; null = not computed")


class QuestionPage(Model):
    """``GET /api/library/questions`` (query: ``QuestionQuery``). v0.9a filters by paper and prep only; v0.9b adds
    ``find`` and the other filters."""

    items: list[QuestionSummary]
    next_cursor: str | None = None
    total: int | None = Field(None, description="matching questions; null when not counted")
    mode: SearchMode | None = Field(None, exclude_if=_unset, description="v0.9b: how the page was produced; null in v0.9a payloads")
    capped: bool | None = Field(None, exclude_if=_unset, description="v0.9b: ranked results stop at the 1000th row; true when more "
                                                  "exist (the page says 「请加筛选条件」)")
    pieces: list[str] | None = Field(None, exclude_if=_unset, description="v0.9b: the query pieces as searched (normalised), for the "
                                                       "「已搜：…」 chips; null without ``find``")


class QuestionOpen(Model):
    """``POST /api/library/questions/{id}/open``: the question's chat session (made on first open, titled
    「卷名 · 第 17 题」, first message = the question material). v0.9a never starts prep here."""

    session_id: str
    lesson_id: str | None = None


class QuestionLink(Model):
    """``POST /api/library/questions/{id}/link`` (v0.9a; kept for compatibility later): attach the lesson the page
    started with ``POST /api/lessons``. Answers ``QuestionState``."""

    lesson_id: str = Field(min_length=1, max_length=64)


class QuestionState(Model):
    """Data of the SSE event ``question``; answer of ``…/link``."""

    id: int
    prep: QuestionPrep
    lesson_id: str | None = None
    reason: str | None = None
    answer_check: AnswerCheck | None = Field(None, exclude_if=_unset, description="v0.9c: the row's current value "
                                                                                  "(an event is a snapshot, not a "
                                                                                  "patch); absent = not compared")


class PaperDetail(Model):
    """``GET /api/library/papers/{pid}``."""

    paper: PaperSummary
    sections: list[SectionInfo]
    pages: list[PageInfo]
    questions: list[QuestionSummary] = Field(description="paper order")


# ---------------------------------------------------------------- v0.9b: search, topics, editing (WP9-E0)


class QuestionQuery(Model):
    """Query string of ``GET /api/library/questions`` (§4.5, §9.1). Every field optional; filters combine with AND.
    ``find`` is split on whitespace into pieces; pieces are AND-ed phrases. Years are inclusive."""

    find: str | None = Field(None, max_length=200, description="the search text")
    subject: Subject | None = None
    year_from: int | None = Field(None, ge=1950, le=2100)
    year_to: int | None = Field(None, ge=1950, le=2100)
    exam: str | None = Field(None, max_length=40, description="exact 卷别")
    qtype: QType | None = None
    topic: str | None = Field(None, max_length=80, description="topic id; a prefix matches the whole subtree "
                                                               '("math.solid" includes "math.solid.dihedral")')
    prep: QuestionPrep | None = None
    has_figure: bool | None = None
    answer_known: bool | None = None
    paper: str | None = Field(None, description="paper id")
    generated: bool | None = Field(None, description="v1.4: true = only generated questions, false = none of them")
    sort: QuestionSort = "relevance"
    cursor: str | None = Field(None, description="opaque, from the previous page's next_cursor")
    limit: int = Field(50, ge=1, le=100)


class QuestionPatch(Model):
    """``PATCH /api/library/questions/{id}`` → ``QuestionDetail``. Absent field = unchanged (use
    ``model_fields_set``); ``difficulty: null`` clears the user's value (back to the estimate)."""

    qtype: QType | None = None
    tags_add: list[str] | None = Field(None, max_length=20, description="topic ids; stored as source user, weight 1")
    tags_remove: list[str] | None = Field(None, max_length=20, description="topic ids; stored as source user, "
                                                                           "weight 0 (reindex never re-adds)")
    difficulty: int | None = Field(None, ge=1, le=3)

    @model_validator(mode="after")
    def _qtype_not_null(self) -> QuestionPatch:
        if "qtype" in self.model_fields_set and self.qtype is None:
            raise ValueError("qtype cannot be cleared")
        return self


class TopicNode(Model):
    """One node of the topic tree, ``GET /api/library/topics?subject`` → ``TopicNode[]`` (the roots). Ids are
    stable (``math.func.mono``); the tree is the hand-written JSON under ``library/topics/``."""

    id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    children: list[TopicNode] = Field(default_factory=list)
    kinds: list[TopicKind] = Field(default_factory=list, description="template figure kinds of this leaf")
    count: int | None = Field(None, ge=0, description="questions under this node (with its subtree) that have the "
                                                      "tag and are not user-removed; null = not counted")


TopicNode.model_rebuild()


# ---------------------------------------------------------------- v0.9b: batch prep queue (§6, WP9-E0)


class Cost(Model):
    """An amount in yuan or in weighted tokens (see ``CostUnit``). Costs of different units are never added."""

    amount: float = Field(ge=0)
    unit: CostUnit


class PrepRequest(Model):
    """``POST /api/library/prep/estimate`` and ``POST /api/library/prep``: what to prepare. Exactly one of
    ``question_ids`` (at most 2000) and ``paper_id``."""

    question_ids: list[int] | None = Field(None, min_length=1, max_length=2000)
    paper_id: str | None = None
    only_missing: bool = Field(True, description="skip questions whose lesson is ready")
    force: bool = Field(False, description="redo even when a lesson exists (the lesson's own force)")
    cap: Cost | None = Field(None, description="``POST /prep`` only: the batch cap the user confirmed in the dialog "
                                               "(the estimate's ``cap``); absent = the server uses 1.5 × its own "
                                               "estimate")

    @model_validator(mode="after")
    def _one_target(self) -> PrepRequest:
        if (self.question_ids is None) == (self.paper_id is None):
            raise ValueError("give exactly one of question_ids and paper_id")
        return self


class PrepEstimate(Model):
    """Answer of ``POST /api/library/prep/estimate`` (§6.4, §6.5). ``selected = reused + skipped + to_prep`` (a
    question counted once, in the first matching bucket)."""

    selected: int = Field(ge=0, description="questions in the request")
    skipped: int = Field(ge=0, description="already ready (only_missing), already queued / running, or without "
                                           "material")
    reused: int = Field(ge=0, description="same question as one that is ready or already in the queue: attached, "
                                          "not queued (「其中 n 道与已备好的题相同，直接复用」)")
    to_prep: int = Field(ge=0, description="lessons that would be queued (distinct materials)")
    per_lesson: Cost = Field(description="median of the last 20 finished jobs; with no history 0.3 yuan or 100000 "
                                         "wtok")
    history: int = Field(ge=0, le=20, description="how many finished jobs the median is from; 0 = the default")
    total: Cost = Field(description="per_lesson × to_prep")
    cap: Cost = Field(description="1.5 × total: the batch cap if the user confirms")
    today: Cost = Field(description="spent today")
    daily_cap: Cost
    over_daily: bool = Field(description="today + total would pass daily_cap: the queue would pause")
    priced: bool = Field(description="unit is cny (the writing model has a price); false = wtok")


class PrepQueued(Model):
    """Answer of ``POST /api/library/prep``."""

    batch_id: str | None = Field(None, description='"pb" + 12 hex; null when nothing was queued')
    queued: int = Field(ge=0, description="new queue rows")
    reused: int = Field(ge=0)
    skipped: int = Field(ge=0)
    cap: Cost | None = Field(None, description="the batch cap in force; null when nothing was queued")


class QueueJob(Model):
    """A queue row as the queue bar shows it."""

    id: int
    question_id: int | None = None
    lesson_id: str | None = None
    state: PrepJobState
    priority: int = Field(ge=0, le=2)
    batch_id: str | None = None
    attempts: int = 0
    next_at: float | None = Field(None, description="queued after a failure: earliest start (seconds since epoch)")
    reason: str | None = Field(None, description="failed / cancelled: LessonState.reason, or 「budget」")
    label: str | None = Field(None, description='「卷名 · 第 17 题」')


class QueueBatch(Model):
    """One ``POST /prep`` batch."""

    id: str
    total: int
    done: int = 0
    failed: int = 0
    cancelled: int = 0
    cap: Cost | None = None
    spent: Cost | None = None
    created_at: float


class QueueState(Model):
    """``GET /api/library/queue``, ``PATCH``, ``POST …/queue/cancel`` and the data of the SSE event ``queue``
    (at most once a second)."""

    paused: bool = False
    pause_reason: QueuePauseReason | None = None
    resume_at: float | None = Field(None, description="rate_limited: when the queue resumes by itself")
    concurrency: int = Field(2, ge=1, le=4, description="batch jobs at once (priority 2)")
    running: int = Field(0, ge=0, description="all running jobs (any priority)")
    queued: int = Field(0, ge=0)
    done_today: int = Field(0, ge=0)
    failed_today: int = Field(0, ge=0)
    today: Cost
    daily_cap: Cost
    priced: bool = Field(description="unit is cny; false = wtok")
    jobs: list[QueueJob] = Field(default_factory=list, description="running first, then the next queued ones; at "
                                                                   "most 30")
    batches: list[QueueBatch] = Field(default_factory=list, description="batches with unfinished jobs, newest "
                                                                        "first; at most 10")


class QueuePatch(Model):
    """``PATCH /api/library/queue``: absent = unchanged."""

    paused: bool | None = Field(None, description="true: pause (reason user); false: resume (clears any reason)")
    concurrency: int | None = Field(None, ge=1, le=4)
    daily_cap: float | None = Field(None, gt=0, description="in the unit ``QueueState.daily_cap`` reports "
                                                            "(yuan or weighted tokens)")


class QueueCancel(Model):
    """``POST /api/library/queue/cancel``: exactly one of the three."""

    question_ids: list[int] | None = Field(None, min_length=1, max_length=2000)
    paper_id: str | None = None
    batch_id: str | None = None

    @model_validator(mode="after")
    def _one_target(self) -> QueueCancel:
        if sum(x is not None for x in (self.question_ids, self.paper_id, self.batch_id)) != 1:
            raise ValueError("give exactly one of question_ids, paper_id and batch_id")
        return self


# ---------------------------------------------------------------- v0.9c: review edits of a split (§3.7, WP9-I0)

LineId = Annotated[str, Field(pattern=r"^p[0-9]+\.L[0-9]+$", description='a layout line id, "p<n>.L<k>"')]
QuestionKey = Annotated[str, Field(min_length=1, max_length=40, description="SplitQuestion.key: of the base revision, "
                                                                            "or made by an earlier edit of the same "
                                                                            "request")]


def _check_rect(r: tuple[float, float, float, float]) -> None:
    x0, y0, x1, y1 = r
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("rect must be [x0,y0,x1,y1] with 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1")


class SplitMerge(Model):
    """Join ``question`` and ``next`` (the question right after it in paper order) into one, for a question cut in
    two where it runs over a column or page. The result keeps ``question``'s key, label, section and type; regions,
    lines, figures, parts, options and answer lines of ``next`` follow its own; ``next``'s key is gone."""

    op: Literal["merge"]
    question: QuestionKey
    next: QuestionKey

    @model_validator(mode="after")
    def _two(self) -> SplitMerge:
        if self.question == self.next:
            raise ValueError("merge needs two different questions")
        return self


class SplitSplit(Model):
    """Cut ``question`` in two before the line ``before`` (a question line of it, not its first): that line and the
    rest become a new question right after it with a new key (never a key of the base revision). ``label`` null:
    the number printed at the start of ``before`` if any, else the next free number."""

    op: Literal["split"]
    question: QuestionKey
    before: LineId
    label: str | None = Field(None, min_length=1, max_length=20)


class SplitRecrop(Model):
    """Set one region of ``question`` to ``rect`` (a box edge or corner dragged), or add a region (``region``
    null; a question continued on a page the splitter missed). Lines whose box centre falls inside the new rect move
    to the question (from another question or from ``ignored``); lines of the question no longer inside any of its
    regions go to ``ignored``. Figures follow the same rule by their centre."""

    op: Literal["recrop"]
    question: QuestionKey
    region: int | None = Field(None, ge=0, description="index into the question's regions; null = add a region")
    page: int = Field(ge=0, description="the page of the rect; equals the region's page when ``region`` is given")
    rect: Rect

    @model_validator(mode="after")
    def _rect(self) -> SplitRecrop:
        _check_rect(self.rect)
        return self


class SplitMark(Model):
    """Make ``lines`` question lines of ``question`` (``to = question``), answer lines of ``question`` (``answer``:
    painted white in the crop, never in its text; its ``SplitAnswer`` becomes ``inline`` with these lines) or ignored
    (``ignore``: in no question; ``question`` must be null). A line leaves whatever it belonged to before."""

    op: Literal["mark"]
    lines: list[LineId] = Field(min_length=1, max_length=500)
    to: MarkTarget
    question: QuestionKey | None = None

    @model_validator(mode="after")
    def _target(self) -> SplitMark:
        if (self.to == "ignore") != (self.question is None):
            raise ValueError("mark to question / answer needs a question; mark to ignore takes none")
        return self


class SplitRedact(Model):
    """Paint ``rect`` of ``page`` white: added to ``masks`` of every question with a region on that page that
    overlaps it. Lines at least half inside the rect leave every question's text and go to ``ignored`` (a name or a
    student's working must not reach the question text or the search index)."""

    op: Literal["redact"]
    page: int = Field(ge=0)
    rect: Rect

    @model_validator(mode="after")
    def _rect(self) -> SplitRedact:
        _check_rect(self.rect)
        return self


class SplitRelabel(Model):
    """Change a question's printed number, section or type. Absent = unchanged (``model_fields_set``; the JSON
    holds only the fields given); ``section: null`` = before any section; ``label`` and ``qtype`` cannot be
    cleared."""

    op: Literal["relabel"]
    question: QuestionKey
    label: str | None = Field(None, min_length=1, max_length=20)
    section: int | None = Field(None, ge=0, description="SplitSection.ord")
    qtype: QType | None = None

    @model_validator(mode="after")
    def _something(self) -> SplitRelabel:
        given = self.model_fields_set - {"op", "question"}
        if not given:
            raise ValueError("relabel needs at least one of label, section, qtype")
        for f in ("label", "qtype"):
            if f in given and getattr(self, f) is None:
                raise ValueError(f"{f} cannot be cleared")
        return self

    @model_serializer(mode="wrap")
    def _only_given(self, handler):  # noqa: ANN001, ANN202
        """Write only the fields that were given, so ``section: null`` (clear) and an absent field (unchanged) stay
        apart and the JSON validates again."""
        out = handler(self)
        return {k: v for k, v in out.items() if k in ("op", "question") or k in self.model_fields_set}


class SplitConfirm(Model):
    """The user checked these pages: their split confidence becomes 1.0 and their review flags are cleared (not
    ``failed``), so a page that was right all along leaves 「待校对」 without a pretend edit. Pages an edit touched are
    NOT confirmed by that alone; the review page sends ``confirm`` for the pages it saves."""

    op: Literal["confirm"]
    pages: list[int] = Field(min_length=1, max_length=PAPER_MAX_PAGES)


SplitEdit = Annotated[Union[SplitMerge, SplitSplit, SplitRecrop, SplitMark, SplitRedact, SplitRelabel, SplitConfirm],
                      Field(discriminator="op")]
"""One review operation (§3.7). Edits of one request apply in order, each to the result of the one before;
question keys name questions of the base revision or ones made by an earlier edit of the same request."""


class SplitEditRequest(Model):
    """``PUT /api/library/papers/{pid}/split`` → ``SplitPlan``. ``base_rev`` must be the paper's current
    ``split_rev``, else 409 (``detail.reason = "split_rev_changed"``) and nothing is written. The whole request is
    one new revision (author user, ``base_rev`` recorded); an edit that does not apply (unknown key or line, merge
    of questions that are not neighbours, …) is 422 with ``detail.reason = "bad_edit"`` and its index, nothing
    written."""

    base_rev: int = Field(ge=1)
    edits: list[SplitEdit] = Field(min_length=1, max_length=SPLIT_EDITS_MAX)


class SplitEditApply(Model):
    """Body of ingest ``POST /papers/{pid}/edit``: apply ``edits`` to ``plan`` (the base revision). Answers the new
    ``SplitPlan`` with ``rev = plan.rev + 1`` unless ``rev`` is given, ``author = user``, ``base_rev = plan.rev``.
    Keys of questions the edits did not touch are kept, so the tutor recrops only the questions that changed."""

    plan: SplitPlan
    edits: list[SplitEdit] = Field(min_length=1, max_length=SPLIT_EDITS_MAX)
    rev: int | None = Field(None, ge=1, description="revision number for the result (the tutor's next free number); "
                                                    "null = plan.rev + 1")


class SplitUndo(Model):
    """``POST /api/library/papers/{pid}/split/undo`` → ``SplitPlan``: go back to the current revision's ``base_rev``
    (409 when ``base_rev`` is not the current revision; 422 ``nothing_to_undo`` when it has none or that revision was
    pruned)."""

    base_rev: int = Field(ge=1, description="the paper's current split_rev as the page has it")


class SplitAssist(Model):
    """``POST /api/library/papers/{pid}/split/assist`` → ``SplitPlan``: run the model pass (§3.6) on these pages."""

    pages: list[int] = Field(min_length=1, max_length=PAPER_MAX_PAGES)
