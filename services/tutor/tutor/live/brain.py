"""QaBrain: pick the qa branch for a student's question (§9.2). Deterministic, no model.

``apps/web/src/qaMatch.ts`` is a line-by-line mirror of the matcher; both are held to
``fixtures/qa_vectors.json`` (branch and score of every vector), so change them together and
re-run ``scripts/py python fixtures/tools/build_qa_vectors.py``.

A question and a trigger phrase are each read into

* **names**: the things they point at. A run of point names (``BD``, ``A1M``, ``B-PC-D``,
  ``bcc1b1``) is one name, kept as the sorted set of its points, so ``BD`` = ``DB`` and
  ``PAC`` = ``APC``. A part reference (第一问 / 第(2)问 / 第二小题) is a name too.
* **grams**: the character bigrams of what is left, taken inside each stretch between two names
  (so a lone 角 / 点 / 和 next to a name leaves nothing). Symbols and a few wordings are folded
  first (``⊥`` → 垂直, 垂直于 → 垂直, 为啥 → 为什么 …) and fillers are dropped; "I did not
  follow" in any wording is a filler too: it says nothing about *what* was not followed.

Score of a (question, trigger) pair, with J the Jaccard index of the two gram sets (1 when
neither side has grams but both have names):

* neither side names anything: J, or ``0.6 + 0.4·size(trigger)/size(question)`` when the
  trigger has grams and all of them are in the question (a keyword trigger such as 平面角);
  size = names + grams;
* only the question names something: the keyword rule again, otherwise ``0.8·J``;
* only the trigger names something: ``0.45·J``; a question that names nothing never reaches
  a trigger about one particular line or angle;
* both do: ``0.4·shared/(shared + 3·extra + missing) + 0.6·J`` (extra: names only the question
  has, counted three times; missing: names only the trigger has), or the keyword rule when the names
  are the same and the trigger's grams are all in the question. When each side has a name the
  other lacks (BD against BE, AM⊥BB1 against AM⊥BC, 第二问 against 第一问) the result is
  multiplied by 0.3, which keeps it under the threshold.

The best trigger over all branches wins (the first one on a tie); a score ≥ 0.57 selects its
branch, anything lower the ``_fallback`` branch. Branches whose id starts with ``_`` are never
matched by triggers.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import AsyncIterator, Callable

from contracts import Lesson, Utt

THRESHOLD = 0.57
FALLBACK = "_fallback"

# ---- reading a phrase (keep in step with apps/web/src/qaMatch.ts) ----

# applied in order to the NFKC, upper-cased phrase
FOLDS: tuple[tuple[str, str], ...] = (
    ("⊥", "垂直"), ("⟂", "垂直"), ("∥", "平行"), ("//", "平行"), ("∠", "角"), ("△", "三角形"), ("√", "根号"),
    ("°", "度"), ("=", "等于"),
    ("SIN", "正弦"), ("COS", "余弦"), ("TAN", "正切"),
    ("互相垂直", "垂直"), ("相互垂直", "垂直"), ("垂直于", "垂直"), ("平行于", "平行"),
    ("为什么会", "为什么"), ("为啥", "为什么"), ("为何", "为什么"), ("凭什么", "为什么"), ("怎么会", "为什么"),
    ("怎么样", "怎么"), ("怎样", "怎么"), ("如何", "怎么"), ("咋", "怎么"), ("是怎么", "怎么"),
    # longer wordings first: each is replaced in turn
    ("没有听懂", "不懂"), ("没太听懂", "不懂"), ("没听明白", "不懂"), ("听不太懂", "不懂"), ("不太明白", "不懂"),
    ("没太明白", "不懂"), ("没听懂", "不懂"), ("听不懂", "不懂"), ("没看懂", "不懂"), ("看不懂", "不懂"),
    ("不太懂", "不懂"), ("没太懂", "不懂"), ("不明白", "不懂"), ("不理解", "不懂"), ("没明白", "不懂"),
    ("没搞懂", "不懂"), ("搞不懂", "不懂"), ("没弄懂", "不懂"), ("弄不懂", "不懂"), ("没懂", "不懂"),
    ("再说一遍", "再讲一遍"), ("再讲一次", "再讲一遍"), ("再说一次", "再讲一遍"),
    ("等于多少", "多少"), ("是多少", "多少"), ("等于几", "多少"), ("有多长", "多少"), ("多长", "多少"), ("多大", "多少"),
)
FILLERS: tuple[str, ...] = (
    "不懂", "老师", "请问", "我想问", "想问", "那个", "这个", "一下", "就是", "到底", "究竟",
    "啊", "呢", "吗", "呀", "吧", "嘛", "哦", "嗯", "呃", "的", "了", "我",
)
_CN_PART = {"一": "1", "二": "2", "三": "3"}
_PART_RE = re.compile(r"第\(?([一二三123])\)?(?:个)?(?:小)?(?:问题|问|题)|\(([123])\)(?:小)?(?:问题|问|题)?")
_NAME_RE = re.compile(r"([A-Z][0-9]*(?:[ \-_]*[A-Z][0-9]*)*)|#([123])")
_POINT_RE = re.compile(r"[A-Z][0-9]*")


def _is_text(ch: str) -> bool:
    return "一" <= ch <= "鿿" or "0" <= ch <= "9"


@dataclass(frozen=True)
class Reading:
    names: frozenset[str]
    grams: frozenset[str]

    @property
    def size(self) -> int:
        return len(self.names) + len(self.grams)


def read(phrase: str) -> Reading:
    s = unicodedata.normalize("NFKC", phrase).upper()
    s = _PART_RE.sub(lambda m: "#" + (_CN_PART.get(m.group(1), m.group(1)) if m.group(1) else m.group(2)), s)
    for old, new in FOLDS:
        s = s.replace(old, new)
    for word in FILLERS:
        s = s.replace(word, "")
    names: set[str] = set()
    grams: set[str] = set()

    def stretch(text: str) -> None:
        seg = "".join(ch for ch in text if _is_text(ch))
        for i in range(len(seg) - 1):
            grams.add(seg[i : i + 2])

    pos = 0
    for m in _NAME_RE.finditer(s):
        stretch(s[pos : m.start()])
        pos = m.end()
        if m.group(1):
            names.add("".join(sorted(set(_POINT_RE.findall(m.group(1))))))
        else:
            names.add("#" + m.group(2))
    stretch(s[pos:])
    return Reading(frozenset(names), frozenset(grams))


def normalize(s: str) -> str:
    """NFKC, lower case, letters and digits only (what the session layer compares for echo)."""
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(c for c in s if c.isalnum())


def _score(q: Reading, t: Reading) -> float:
    if not q.size or not t.size:
        return 0.0
    common = len(q.grams & t.grams)
    union = len(q.grams) + len(t.grams) - common
    j = common / union if union else (1.0 if q.names and t.names else 0.0)
    inside = bool(t.grams) and common == len(t.grams)  # every trigger gram is in the question
    keyword = 0.6 + 0.4 * t.size / q.size
    if not t.names:
        if inside:
            return keyword
        return 0.8 * j if q.names else j
    if not q.names:
        return 0.45 * j
    shared = len(q.names & t.names)
    extra, missing = len(q.names) - shared, len(t.names) - shared
    s = 0.4 * shared / (shared + 3 * extra + missing) + 0.6 * j
    if not extra and not missing and inside:
        s = max(s, keyword)
    if extra and missing:
        s *= 0.3
    return s


def score(question: str, trigger: str) -> float:
    return _score(read(question), read(trigger))


@dataclass(frozen=True)
class QaMatch:
    qa: str  # id of the branch to play
    score: float  # best trigger score, 0..1
    hit: bool  # False: nothing reached the threshold, ``qa`` is the fallback


def match_qa(lesson: Lesson, text: str, threshold: float = THRESHOLD) -> QaMatch:
    q = read(text)
    best_id, best = FALLBACK, 0.0
    for qa in lesson.qas:
        if qa.id.startswith("_") or not qa.utts:
            continue
        s = max((_score(q, read(t)) for t in qa.triggers), default=0.0)
        if s > best:
            best_id, best = qa.id, s
    if best >= threshold:
        return QaMatch(best_id, best, True)
    return QaMatch(FALLBACK, best, False)


class QaBrain:
    """The brain of one voice session (``tutor.voice.Brain``): answers from the lesson's qa branches."""

    name = "replay"

    def __init__(self, lesson: Lesson, threshold: float = THRESHOLD):
        self.lesson = lesson  # the session layer reads it for echo detection and turn.end
        self.threshold = threshold

    def match(self, text: str, ctx: object = None) -> str:
        """Id of the branch that will be played (``_fallback`` when nothing matches) → ``ruling.qa``."""
        return match_qa(self.lesson, text, self.threshold).qa

    async def answer(self, text: str, ctx: object = None) -> AsyncIterator[Utt]:
        """The baked sentences of the matched branch. ``Utt.audio`` stays relative to the lesson
        base URL (``/api/lessons/<id>/``)."""
        qa_id = self.match(text, ctx)
        for qa in self.lesson.qas:
            if qa.id == qa_id:
                for utt in qa.utts:
                    yield utt


def brain_factory(lessons: Callable[[str], Lesson | None]) -> Callable[[str], QaBrain]:
    """For ``tutor.voice.create_router``: ``lesson_id -> QaBrain``; LookupError when the lesson
    is unknown or not ready."""

    def make(lesson_id: str) -> QaBrain:
        lesson = lessons(lesson_id)
        if lesson is None:
            raise LookupError(lesson_id)
        return QaBrain(lesson)

    return make
