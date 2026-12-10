"""QaBrain: pick the qa branch for a student's question (§9.2). Deterministic, no model.

``apps/web/src/qaMatch.ts`` is a line-by-line mirror of the matcher; both are held to
``fixtures/qa_vectors.json`` (branch, score and rule of every vector), so change them together and
re-run ``scripts/py python fixtures/tools/build_qa_vectors.py``. ``fixtures/qa_heldout.json`` is a
question set nobody tuned on; ``fixtures/tools/qa_heldout_report.py`` prints the rates on it.

Reading a phrase
----------------
A question, a trigger phrase and a clause of an answer are each read into

* **names**: the things they point at, compared exactly.

  - A run of point names (``BD``, ``A1M``, ``B-PC-D``, ``bcc1b1``) is one name, kept as the sorted
    set of its points, so ``BD`` = ``DB`` and ``PAC`` = ``APC``.
  - A part reference (第一问 / 第(2)问 / 第二小题) is the name ``#1`` / ``#2``. A bare ``(2)``
    right after a letter is not one: ``f(2)`` is the name ``F(2)``, the value of f at 2
    (``f(负二)`` = ``f(-2)`` = ``F(-2)``); ``f(x)`` is the name ``F(X)`` and ``f'(x)`` reads 导数.
  - With the lesson's lexicon (below), a substance or an element is a name whichever way it is
    written: ``KMnO4`` = 高锰酸钾, ``HCl`` = 盐酸 = 氯化氢, ``Mn`` = 锰. A formula is matched as a
    whole token, so ``ClH`` is not ``HCl``; a substance the lesson does not have (二氧化锰,
    ``MnO2``) is a name too, one no branch knows; 稀盐酸 is not the lesson's ``HCl(浓)``.
    The molecules of a mol3d figure are named the same way (``NH3`` = 氨气 = 氨, ``CO2`` =
    二氧化碳; 二氧化硫 is a molecule the lesson does not have), and there a hybridisation is a
    name: ``sp3`` = ``sp³`` = s p 三, apart from ``sp2`` and ``sp``.
  - In a lesson with a pedigree chart (docs/V03-ARCH.md §7) a person is a name, however it is
    written: ``Ⅱ-2`` = ``II-2`` = ``II2`` = 二代二号 (and 三号 alone, when only one person of the
    chart has that number); a person the chart does not have (``Ⅲ-2``) is a name no branch
    knows. A genotype is a name read with its case, before anything is upper-cased: ``Aa`` =
    大 A 小 a, apart from ``AA`` and ``aa``; ``XAXa``, ``XaY``; a lone 大 A / 小 a is the allele.
  - There a kinship word after a person is looked up on the chart (FIX3 §3): ``Ⅱ-2 的父母`` is the
    names ``I1`` and ``I2``, ``Ⅱ-2 的妻子`` is ``II3``, ``Ⅰ-1 的父母`` (nobody on the chart) is a
    name no branch knows, and so is ``Ⅱ-2 的妻子的父母``. Said alone, 父母 / 父亲 / 母亲 / 妻子 / 丈夫 is
    that person when the chart has exactly one; otherwise, and always for 孩子 / 儿子 / 女儿, the
    word stays in the text in one wording (爸爸妈妈 → 父母) and is kept as a **role** of the phrase.

* **grams**: the character bigrams of what is left, taken inside each stretch between two names
  (so a lone 角 / 点 / 和 next to a name leaves nothing). Symbols and a few wordings are folded
  first (``⊥`` → 垂直, 垂直于 → 垂直, 为啥 → 为什么 …), digits are read out (``16`` → 十六,
  ``120`` → 一百二十, ``-1`` → 负一, ``+7`` → 正七, ``x²`` → x的平方; digits inside a name stay;
  in a pedigree lesson ``2/3`` → 三分之二)
  and fillers are dropped; "I did not follow" in any wording is a filler too: it says nothing
  about *what* was not followed.

* **intents**: the kind of question, from its question words: why, how, def (什么意思 / 什么叫),
  num (多少 / 几), what, yn, lost (没听懂 / 再讲一遍). **topics**: the bigrams once the question
  words are taken out and the phrase is also cut at 是 / 这 / 那 / 就 / 也 / 都 / 里 and at
  出来 / 来的; a character left standing alone (配, 算) is a topic too. **nums**: the numerals
  it says (十六, 一百二十).

The lexicon
-----------
``lexicon(lesson)`` is built once per lesson, from the lesson alone, when the brain is made:

* the entities of its figures: point names, function names, for a chem figure its substances
  (formula, the kernel's name, the name of the solution) and their elements, for a mol3d figure
  its molecules and their elements, for a pedigree chart its people;
* per branch a notion set: the names, topics, numerals and intents of its trigger phrases and,
  kept apart, the names, topics and numerals of what its answer says, clause by clause;
* a weight per topic, ``ln((N + 1) / df) / ln(N + 1)`` with df the number of the N branches that
  have it: a bigram every branch has (什么, 电子) weighs next to nothing, one that a single
  branch has weighs 1.

Scoring
-------
**1. Trigger phrases** (text similarity). Score of a (question, trigger) pair, with J the Jaccard
index of the two gram sets (1 when neither side has grams but both have names):

* neither side names anything: J, or ``0.6 + 0.4·size(trigger)/size(question)`` when the
  trigger has grams and all of them are in the question (a keyword trigger such as 平面角);
  size = names + grams;
* only the question names something: the keyword rule again, otherwise ``0.8·J``; but ``0.45·J``
  when it names something the lesson does not have (a point that is not in the figure, a
  substance that is not in the equation, a garbled formula) or a substance this branch never
  mentions;
* only the trigger names something: ``0.45·J``; a question that names nothing never reaches
  a trigger about one particular line or angle;
* both do: ``0.4·shared/(shared + 3·extra + missing) + 0.6·J`` (extra: names only the question
  has, counted three times; missing: names only the trigger has), or the keyword rule when the names
  are the same and the trigger's grams are all in the question (a trigger that is nothing but a
  word of the lexicon, 稀盐酸, is such a keyword). When each side has a name the other lacks (BD
  against BE, 第二问 against 第一问, f(0) against f(2), 氯气 against 高锰酸钾) the result is
  multiplied by 0.3, which keeps it under the threshold;
* × 0.3 when both have a topic of two characters and share no topic of two characters: they
  only share question words (为什么锰得五个电子 against 为什么锰配二) or a lone character that says
  nothing by itself (比 in 水的沸点为什么比氨气高 against 水的键角为什么比氨气小, FIX3 §2);
* × 0.3 when the question says a role the trigger does not and the trigger is about a person
  the question does not name (孩子是 AA 的概率 against Ⅱ-2 是 AA 的概率): two subjects;
* × 0.3 for a branch that never says a numeral the question says (配五 against 零价).

The best trigger over all branches wins (the first one on a tie); a score ≥ 0.57 selects its
branch (``via = "trigger"``).

**2. A part by name.** A question that names one part of the problem and nothing else
(第二问答案是多少) goes to the branch that has that part as a bare trigger, at 0.6 (``"part"``).

**3. Notions**, when neither got there. The question's names, topics and numerals are held
against each branch's notion set:

* every name of the question must be known to the branch (triggers or answer) and every numeral
  must be said somewhere in it, otherwise the branch is out: a question about ``KCl`` never goes
  to a branch that does not mention it, 正二价 never to a branch that only says 正七价;
* in a pedigree lesson every role and every person of the question must be in the branch's
  *triggers*: a question about the child or about ``Ⅱ-1`` is about that one, and a branch that
  never asks about them does not answer it, whatever its answer mentions in passing;
* when the question has topics of two characters, one of them must be known to the branch
  (triggers or answer): a lone 比 is not enough (水为什么比氨气稳定);
* score = covered weight / total weight. A name weighs 1.5, a topic its lexicon weight, a topic
  no branch has 1. Covered by the triggers counts in full (the names only when one trigger has
  them together; a lone character only next to something else the question says); covered only
  by the answer counts 0.8 for a question of fact that names something (num / what / yn: the
  answer states facts) and 0.3 otherwise (only the triggers say what a branch explains);
* at least half of the topic weight must be covered, and something must be covered firmly: the
  names by one trigger, a two-character topic by a trigger, or, for a question of fact, names
  and half of the topic weight by one clause of the answer (氧是负二价吗: 氧是负二价);
* a why / how / def question about names no trigger has together gets no branch; a def question
  needs a trigger that asks the same about one of its topics, or a bare keyword it contains;
* a question with names and no topics needs a trigger about exactly those names, with at most
  lone-character topics, that asks a compatible kind of thing (多少 goes with 多少 or 怎么,
  没听懂 with any); a name alone is not a question.

The best branch is selected (``"notion"``) when its score is ≥ 0.57 and it leads the next one by
0.1, counting 0.15 of the stage-1 score (the secondary signal); a tie is not guessed.

Anything else is the ``_fallback`` branch; the reported score is then the best trigger score.
Branches whose id starts with ``_`` are never matched.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from contracts import Lesson, Utt
from kernel.chem_names import ELEMENT_ZH, SOLUTION_ZH, SPECIES_ZH
from kernel.mol_data import MOL_ZH

THRESHOLD = 0.57
FALLBACK = "_fallback"

# stage 2 (notions)
NAME_WEIGHT = 1.5  # a name against a topic of weight 1
UNKNOWN_WEIGHT = 1.0  # a topic no branch has
ANSWER_FACT = 0.8  # covered only by the answer, question of fact
ANSWER_EXPLAIN = 0.3  # covered only by the answer, why / how
TOPIC_MIN = 0.5  # share of the topic weight that must be covered
MARGIN = 0.1  # lead over the next branch
TEXT_SHARE = 0.15  # how much of the stage-1 score counts when branches are ranked
NO_CONTENT = 0.3  # stage 1: question and trigger both have topics and share none
NUM_MISS = 0.3  # stage 1: the branch never says a numeral the question says
PART_SCORE = 0.6  # a question that only names a part, sent to that part's branch

# ---- reading a phrase (keep in step with apps/web/src/qaMatch.ts) ----

# applied in order to the NFKC, upper-cased phrase
FOLDS: tuple[tuple[str, str], ...] = (
    ("⊥", "垂直"), ("⟂", "垂直"), ("∥", "平行"), ("//", "平行"), ("∠", "角"), ("△", "三角形"), ("√", "根号"),
    ("°", "度"), ("=", "等于"),
    ("SIN", "正弦"), ("COS", "余弦"), ("TAN", "正切"), ("MOL", "摩尔"),
    ("互相垂直", "垂直"), ("相互垂直", "垂直"), ("垂直于", "垂直"), ("平行于", "平行"),
    ("一样长", "相等"), ("一样大", "相等"),
    ("为什么会", "为什么"), ("为啥", "为什么"), ("为何", "为什么"), ("凭什么", "为什么"), ("怎么会", "为什么"),
    ("怎么样", "怎么"), ("怎样", "怎么"), ("如何", "怎么"), ("咋", "怎么"), ("是怎么", "怎么"),
    # longer wordings first: each is replaced in turn
    ("没有听懂", "不懂"), ("没太听懂", "不懂"), ("没听明白", "不懂"), ("听不太懂", "不懂"), ("不太明白", "不懂"),
    ("没太明白", "不懂"), ("没听懂", "不懂"), ("听不懂", "不懂"), ("没看懂", "不懂"), ("看不懂", "不懂"),
    ("不太懂", "不懂"), ("没太懂", "不懂"), ("不明白", "不懂"), ("不理解", "不懂"), ("没明白", "不懂"),
    ("没搞懂", "不懂"), ("搞不懂", "不懂"), ("没弄懂", "不懂"), ("弄不懂", "不懂"), ("没懂", "不懂"),
    ("没有跟上", "不懂"), ("没跟上", "不懂"), ("跟不上", "不懂"), ("没听清楚", "不懂"), ("没听清", "不懂"),
    ("听不清", "不懂"), ("没反应过来", "不懂"),
    ("再说一遍", "再讲一遍"), ("再讲一次", "再讲一遍"), ("再说一次", "再讲一遍"), ("再讲一下", "再讲一遍"),
    ("再说一下", "再讲一遍"), ("重新讲", "再讲"), ("重讲", "再讲"),
    ("等于多少", "多少"), ("是多少", "多少"), ("等于几", "多少"), ("有多长", "多少"), ("多长", "多少"), ("多大", "多少"),
    ("两", "二"),
)
FILLERS: tuple[str, ...] = (
    "不懂", "老师", "请问", "我想问", "想问", "那个", "这个", "一下", "就是", "到底", "究竟",
    "啊", "呢", "吗", "呀", "吧", "嘛", "哦", "嗯", "呃", "的", "了", "我",
)
# question words, looked for in this order after FOLDS; each occurrence is taken out before the next
INTENTS: tuple[tuple[str, str], ...] = (
    ("不懂", "lost"), ("再讲一遍", "lost"), ("再讲", "lost"),
    ("为什么", "why"), ("怎么就", "why"), ("原因", "why"),
    ("是不是", "yn"), ("能不能", "yn"), ("可不可以", "yn"), ("行不行", "yn"), ("对不对", "yn"), ("要不要", "yn"),
    ("是否", "yn"), ("吗", "yn"),
    ("什么意思", "def"), ("什么叫", "def"),
    ("怎么", "how"), ("多少", "num"), ("几", "num"),
    ("什么", "what"), ("哪个", "what"), ("哪些", "what"), ("哪种", "what"), ("哪", "what"), ("谁", "what"),
)
EXPLAIN = frozenset({"why", "how", "def"})  # asks for an explanation, not for a fact
# which trigger intents answer a question that has names and no topics
ANSWERS: dict[str, frozenset[str]] = {
    "why": frozenset({"why"}), "how": frozenset({"how"}), "num": frozenset({"num", "how"}),
    "def": frozenset({"def", "what"}), "what": frozenset({"what"}), "yn": frozenset({"yn"}),
    "lost": frozenset({"why", "how", "def", "num", "what", "yn", "lost"}),
}
CUTS = "是这那就也都里"  # topics do not run across these
STOPS: tuple[str, ...] = ("出来", "来的")  # nor across these: they say a result came out, not which
_CUT = "|"
_NUMERALS = "零一二三四五六七八九十百千"
_ZH = "零一二三四五六七八九"
_CN_PART = {"一": "1", "二": "2", "三": "3"}
_PART_RE = re.compile(r"第\(?([一二三123])\)?(?:个)?(?:小)?(?:问题|问|题)|(?<![A-Z0-9])\(([123])\)(?:小)?(?:问题|问|题)?")
_FUNC_RE = re.compile(r"(?<![A-Z0-9])([A-Z])('?)\(\s*(?:([-+]?)\s*([0-9]+)|(负?)([零一二三四五六七八九十]+)|(X))\s*\)")
_POLARITY_RE = re.compile(r"(?<![A-Z0-9)])([-+])(?=[0-9])")
_DIGITS_RE = re.compile(r"(?<![A-Z0-9#])([0-9]+)(?:\.([0-9]+))?")
_FRACTION_RE = re.compile(r"(?<![A-Z0-9#./])([0-9]+)/([0-9]+)(?![0-9./])")  # 2/3 → 三分之二
# v0.3 (docs/V03-ARCH.md §7). People of a pedigree chart: Ⅱ-2 (NFKC: II-2), II2, 二代二号, 三号
_ROMANS = ("I", "II", "III", "IV", "V")
_PERSON_RE = re.compile(r"(?<![A-Za-z0-9])(III|II|IV|I|V)[-‐–— ]?([1-9][0-9]?)(?![0-9A-Za-z])")
_PERSON_ZH_RE = re.compile(r"第?([一二三四五1-5])代的?第?([一二三四五六七八九1-9])号")
_NUMBER_ZH_RE = re.compile(r"(?<![0-9一二三四五六七八九十])([一二三四五六七八九1-9])号")
# kinship words of a pedigree lesson (FIX3 §3), longest first: each is read as the role after the colon.
# 男孩子 is not 孩子, 祖父母 is not 父母.
_ROLE_WORDS: tuple[tuple[str, str], ...] = (
    ("爸爸和妈妈", "父母"), ("父亲和母亲", "父母"), ("爸爸妈妈", "父母"), ("父亲母亲", "父母"), ("父母亲", "父母"),
    ("爸妈", "父母"), ("双亲", "父母"), ("父母", "父母"),
    ("爸爸", "父亲"), ("父亲", "父亲"), ("妈妈", "母亲"), ("母亲", "母亲"),
    ("妻子", "妻子"), ("老婆", "妻子"), ("丈夫", "丈夫"), ("老公", "丈夫"), ("配偶", "配偶"),
    ("孩子", "孩子"), ("小孩", "孩子"), ("子女", "孩子"), ("儿子", "儿子"), ("女儿", "女儿"),
)
_ROLE_OF = dict(_ROLE_WORDS)
_ROLE_ALT = "(?<![祖岳男女])(?:" + "|".join(w for w, _ in _ROLE_WORDS) + ")"
_ROLE_RE = re.compile(_ROLE_ALT)
_KIN_RE = re.compile("([\ue000-\uf8ff])\\s*的?\\s*(" + _ROLE_ALT + ")")  # Ⅱ-2 的父母: a person's slot, then a role
_KIN_UNIQUE = ("父母", "父亲", "母亲", "妻子", "丈夫")  # said alone, these are someone when the chart has only one
# genotypes, read before the phrase is upper-cased: X 大 A X 小 a, XAXa, XaY, 大 A 小 a, Aa; a lone 大 A is the allele
_GENO_X_ZH_RE = re.compile(r"X\s*([大小])\s*([A-Za-z])\s*(?:X\s*([大小])\s*([A-Za-z])|Y)")
_GENO_X_RE = re.compile(r"(?<![A-Za-z])X([A-HJ-UWZa-hj-uwz])(?:X([A-HJ-UWZa-hj-uwz])|Y)(?![A-Za-z])")
_GENO_ZH_RE = re.compile(r"([大小])\s*([A-Za-z])(?:\s*([大小])\s*([A-Za-z]))?(?![A-Za-z])")
_GENO_RE = re.compile(r"(?<![A-Za-z])([A-HJ-UWZa-hj-uwz])([A-HJ-UWZa-hj-uwz])(?![A-Za-z0-9])")
# hybridisations of a mol3d lesson: sp3, sp³, s p 三, sp3d2
_HYBRID_RE = re.compile(r"(?<![A-Za-z])[Ss]\s*[Pp](?:\s*([23²³二三])(?:\s*[Dd](?:\s*([2²二]))?)?)?(?![A-Za-z])")
_HYBRID_N = {"2": "2", "²": "2", "二": "2", "3": "3", "³": "3", "三": "3"}
_ZH_DIGIT = {**{c: i for i, c in enumerate("零一二三四五六七八九")}, **{str(i): i for i in range(10)}}
_TOKEN_RE = re.compile(r"(?<![A-Z])[A-Z][A-Z0-9]*")  # a formula, possibly after its coefficient
_SLOT0 = 0xE000  # private use: the n-th name found before the letters are read
_NAME_RE = re.compile(r"([A-Z][0-9]*(?:[ \-_]*[A-Z][0-9]*)*)|#([123])|([-])")
_POINT_RE = re.compile(r"[A-Z][0-9]*")
_NUM_RE = re.compile("[" + _NUMERALS + "]+")
_CLAUSE_RE = re.compile(r"[，。；：？！,;:?!]")
_STRENGTHS = ("浓", "稀")


def _is_text(ch: str) -> bool:
    return "一" <= ch <= "鿿" or "0" <= ch <= "9"


def zh_number(digits: str) -> str:
    """A run of digits as it is said: 16 → 十六, 120 → 一百二十, 105 → 一百零五; five digits and
    more, or a leading zero, digit by digit."""
    if len(digits) > 4 or (len(digits) > 1 and digits[0] == "0"):
        return "".join(_ZH[int(c)] for c in digits)
    n = int(digits)
    if n == 0:
        return _ZH[0]
    out, gap = "", False
    for unit, name in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d = n // unit % 10
        if d == 0:
            gap = bool(out)
            continue
        out += (_ZH[0] if gap else "") + _ZH[d] + name
        gap = False
    return out[1:] if out.startswith("一十") else out


def _zh_value(s: str) -> str:
    """零 … 九十九 as digits (the argument of f(负二)); anything else is kept as it is."""
    if "十" in s:
        tens, _, ones = s.partition("十")
        if len(tens) <= 1 and len(ones) <= 1 and "十" not in ones and all(c in _ZH[1:] for c in tens + ones):
            return str((_ZH.index(tens) if tens else 1) * 10 + (_ZH.index(ones) if ones else 0))
        return s
    return str(_ZH.index(s)) if len(s) == 1 else s


def _key(formula: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", formula.upper())


# every substance the kernel can name, for telling "not in this lesson" from "not a substance"
_ALL_FORMULAS: dict[str, str] = {_key(f): "?" + _key(f) for f in SPECIES_ZH if "^" not in f}  # ions: by name only
_ALL_NAMES: dict[str, str] = {**{zh: "?" + _key(f) for f, zh in SOLUTION_ZH.items()},
                              **{zh: "?" + _key(f) for f, zh in SPECIES_ZH.items()}}


@dataclass(frozen=True)
class Reading:
    names: frozenset[str]
    grams: frozenset[str]
    intents: frozenset[str] = frozenset()
    topics: frozenset[str] = frozenset()
    nums: frozenset[str] = frozenset()
    words: frozenset[str] = frozenset()  # the names that are words of the lexicon (a substance, an element)
    roles: frozenset[str] = frozenset()  # kinship words said alone in a pedigree lesson: 父母, 孩子 (not names)
    people: frozenset[str] = frozenset()  # the names that are people of the pedigree chart

    @property
    def worded(self) -> bool:
        """It names something, and only words of the lexicon: no point run, no part, no f(2)."""
        return bool(self.names) and self.words == self.names

    @property
    def wordy(self) -> bool:
        """It has a topic of two characters (a lone 算 / 做 / 求 says too little to compare)."""
        return any(len(g) == 2 for g in self.topics)

    @property
    def size(self) -> int:
        return len(self.names) + len(self.grams)


@dataclass(frozen=True)
class Entities:
    """What a lesson's figures let a phrase name (the entity half of the lexicon)."""

    formulas: dict[str, str] = field(default_factory=dict)  # upper-cased token -> name
    words: dict[str, str] = field(default_factory=dict)  # Chinese name -> name
    words_re: re.Pattern[str] | None = None
    loose: frozenset[str] = frozenset()  # names that say nothing by themselves (the variable x)
    own: frozenset[str] | None = None  # points, functions, substances and elements of the figures (None: unknown)
    people: frozenset[str] | None = None  # ids of the people of a pedigree chart (None: no chart in this lesson)
    numbers: dict[str, str] = field(default_factory=dict)  # "3" -> "II3" when one person has that number
    hybrids: bool = False  # a mol3d lesson: sp3 / sp2 / sp are names
    sexes: dict[str, str] = field(default_factory=dict)  # person -> male / female / unknown (pedigree)
    unions: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (a, b, kids) of every couple of the chart

    def kin(self, pid: str, role: str) -> list[str]:
        """The people of the chart who are ``role`` (父母, 妻子, 孩子 …) to ``pid``; [] when the
        chart has none."""
        sex = self.sexes.get
        if role in ("父母", "父亲", "母亲"):
            found = [p for a, b, kids in self.unions if pid in kids for p in (a, b)]
            want = {"父亲": "male", "母亲": "female"}.get(role)
            return sorted(p for p in found if want is None or sex(p) == want)
        mates = [b if a == pid else a for a, b, _ in self.unions if pid in (a, b)]
        if role in ("妻子", "丈夫", "配偶"):
            want = {"妻子": "female", "丈夫": "male"}.get(role)
            return sorted(p for p in mates if want is None or sex(p) == want)
        kids = [k for a, b, ks in self.unions if pid in (a, b) for k in ks]
        want = {"儿子": "male", "女儿": "female"}.get(role)
        return sorted(k for k in kids if want is None or sex(k) == want)

    def only(self, role: str) -> list[str]:
        """Who a role said alone is: the one couple with children (父母), the one father, mother,
        wife or husband of the chart. [] when the chart has several or the role is a child's: 孩子 /
        儿子 / 女儿 alone are never read as someone (生一个女儿 is nobody on the chart)."""
        if role not in _KIN_UNIQUE:
            return []
        if role in ("父母", "父亲", "母亲"):
            couples = [(a, b) for a, b, kids in self.unions if kids]
        else:
            couples = [(a, b) for a, b, _ in self.unions]
        if role == "父母":
            return sorted(couples[0]) if len(couples) == 1 else []
        want = "male" if role in ("父亲", "丈夫") else "female"
        found = sorted({p for pair in couples for p in pair if self.sexes.get(p) == want})
        return found if len(found) == 1 else []

    def has(self, name: str) -> bool:
        """Is this name something the lesson's figures have?"""
        if self.own is None or name[0] == "#" or name in self.loose or name in self.own:
            return True
        if name[:2] in ("g:", "h:"):  # a genotype, an allele, a hybridisation: something the subject has
            return True
        if name[0] == "?":
            return False
        if "(" in name:  # f(2)
            return name[0] in self.own
        return all(p in self.own for p in _POINT_RE.findall(name))


_NO_ENTITIES = Entities()


def read(phrase: str, ents: Entities = _NO_ENTITIES) -> Reading:
    slots: list[str] = []
    words: set[str] = set()  # the slots that are words of the lexicon
    roles: set[str] = set()  # the kinship words said alone (pedigree lessons)

    def slot(name: str, word: bool = False) -> str:
        slots.append(name)
        if word:
            words.add(name)
        return chr(_SLOT0 + len(slots) - 1)

    s = phrase
    if ents.hybrids:  # before ³ is read out
        s = _HYBRID_RE.sub(lambda m: slot("h:sp" + (_HYBRID_N[m.group(1)] if m.group(1) else "")
                                          + ("d" + (_HYBRID_N[m.group(2)] if m.group(2) else "") if "d" in m.group(0).lower() else ""), True), s)
    s = s.replace("²", "的平方").replace("³", "的立方")
    s = unicodedata.normalize("NFKC", s)
    if ents.people is not None:  # before the case is lost
        s = _people(s, ents, slot)
        s = _roles(s, ents, slot, slots, roles)
        s = _genotypes(s, slot)
    s = s.upper().replace("−", "-").replace("′", "'").replace("’", "'")

    def func(m: re.Match[str]) -> str:
        if m.group(7):
            return "导数" if m.group(2) else slot(m.group(1) + "(X)")
        arg = m.group(3).replace("+", "") + m.group(4) if m.group(4) else ("-" if m.group(5) else "") + _zh_value(m.group(6))
        return slot(f"{m.group(1)}{m.group(2)}({arg})")

    s = _FUNC_RE.sub(func, s)
    s = _PART_RE.sub(lambda m: "#" + (_CN_PART.get(m.group(1), m.group(1)) if m.group(1) else m.group(2)), s)
    if ents.formulas:
        s = _TOKEN_RE.sub(lambda m: slot(ents.formulas[m.group(0)], True) if m.group(0) in ents.formulas else m.group(0), s)
    if ents.words_re:
        s = ents.words_re.sub(lambda m: slot(ents.words[m.group(0)], True), s)
    s = _POLARITY_RE.sub(lambda m: "负" if m.group(1) == "-" else "正", s)
    if ents.people is not None:  # the probabilities of a pedigree lesson: 2/3 is said 三分之二
        s = _FRACTION_RE.sub(lambda m: zh_number(m.group(2)) + "分之" + zh_number(m.group(1)), s)
    s = _DIGITS_RE.sub(lambda m: zh_number(m.group(1)) + ("点" + "".join(_ZH[int(c)] for c in m.group(2)) if m.group(2) else ""), s)
    for old, new in FOLDS:
        s = s.replace(old, new)
    intents: set[str] = set()
    bare = s  # the phrase without its question words
    for word, kind in INTENTS:
        if word in bare:
            intents.add(kind)
            bare = bare.replace(word, _CUT)
    for word in FILLERS:
        s = s.replace(word, "")
        bare = bare.replace(word, "")
    for word in STOPS:
        bare = bare.replace(word, _CUT)
    for ch in CUTS:
        bare = bare.replace(ch, _CUT)

    def scan(text: str, names: set[str], grams: set[str], lone: bool) -> None:
        def stretch(part: str) -> None:
            for piece in part.split(_CUT):
                seg = "".join(ch for ch in piece if _is_text(ch))
                if lone and len(seg) == 1:
                    grams.add(seg)  # a topic may be one character standing alone: 配, 算
                for i in range(len(seg) - 1):
                    grams.add(seg[i : i + 2])

        pos = 0
        for m in _NAME_RE.finditer(text):
            stretch(text[pos : m.start()])
            pos = m.end()
            if m.group(1):
                names.add("".join(sorted(set(_POINT_RE.findall(m.group(1))))))
            elif m.group(2):
                names.add("#" + m.group(2))
            else:
                names.add(slots[ord(m.group(3)) - _SLOT0])
        stretch(text[pos:])

    names: set[str] = set()
    grams: set[str] = set()
    topics: set[str] = set()
    scan(s, names, grams, False)
    scan(bare, set(), topics, True)
    nums = frozenset(_NUM_RE.findall(_NAME_RE.sub(_CUT, bare)))
    return Reading(frozenset(names), frozenset(grams), frozenset(intents), frozenset(topics), nums, frozenset(words & names),
                   frozenset(roles), frozenset(names & ents.people) if ents.people else frozenset())


def _people(s: str, ents: Entities, slot: Callable[..., str]) -> str:
    """The people of a pedigree chart, however they are written, as slots: ``II2`` for someone on
    the chart, ``?III2`` for someone who is not."""
    people = ents.people or frozenset()

    def person(gen: int, num: str) -> str:
        pid = _ROMANS[gen - 1] + num
        return slot(pid if pid in people else "?" + pid, True)

    s = _PERSON_RE.sub(lambda m: person(_ROMANS.index(m.group(1)) + 1, m.group(2)), s)
    s = _PERSON_ZH_RE.sub(lambda m: person(_ZH_DIGIT[m.group(1)], str(_ZH_DIGIT[m.group(2)])), s)
    # 三号 alone: the one person of the chart with that number, if there is exactly one
    return _NUMBER_ZH_RE.sub(lambda m: slot(ents.numbers[str(_ZH_DIGIT[m.group(1)])], True)
                             if str(_ZH_DIGIT[m.group(1)]) in ents.numbers else m.group(0), s)


def _roles(s: str, ents: Entities, slot: Callable[..., str], slots: list[str], roles: set[str]) -> str:
    """Kinship words of a pedigree lesson (FIX3 §3).

    After a person (``Ⅱ-2 的父母``, ``Ⅱ-2 的妻子的父母``) a role is looked up on the chart and read as
    those people, or as a name no branch knows (``?I1.父母``) when the chart has none. Said alone
    it is the one such person when the chart has exactly one; otherwise the word stays in the
    text in its usual wording (爸爸妈妈 → 父母) and is noted in ``roles``: 孩子是 AA 的概率 is asked
    about the child, and a branch that never asks about the child does not answer it."""
    people = ents.people or frozenset()

    def of(m: re.Match[str]) -> str | None:
        who = slots[ord(m.group(1)) - _SLOT0]
        role = _ROLE_OF[m.group(2)]
        if who[:1] == "?":  # kin of someone the chart does not have, or of kin it does not have
            return slot(f"{who}.{role}", True)
        if who not in people:
            return None  # not a person's slot (a hybridisation)
        found = ents.kin(who, role)
        return "".join(slot(p, True) for p in found) if found else slot(f"?{who}.{role}", True)

    pos = 0
    while m := _KIN_RE.search(s, pos):  # a chain is read from the left: (Ⅱ-2 的妻子) 的父母
        kin = of(m)
        if kin is None:
            pos = m.end(1)
            continue
        s = s[: m.start()] + kin + s[m.end() :]
        pos = m.start()

    def alone(m: re.Match[str]) -> str:
        role = _ROLE_OF[m.group(0)]
        found = ents.only(role)
        if found:
            return "".join(slot(p, True) for p in found)
        roles.add(role)
        return role

    return _ROLE_RE.sub(alone, s)


def _genotypes(s: str, slot: Callable[..., str]) -> str:
    """Genotypes and alleles as slots, with their case: ``g:Aa``, ``g:XAXa``, ``g:XaY``, ``g:a``."""

    def letter(size: str, ch: str) -> str:
        return ch.upper() if size == "大" else ch.lower()

    def pair(a: str, b: str) -> str:
        return "".join(sorted((a, b)))  # the dominant (upper-case) allele first

    def x_zh(m: re.Match[str]) -> str:
        a = letter(m.group(1), m.group(2))
        if not m.group(3):
            return slot(f"g:X{a}Y", True)
        b = letter(m.group(3), m.group(4))
        return slot("g:X" + "X".join(pair(a, b)), True) if a.lower() == b.lower() else m.group(0)

    def x(m: re.Match[str]) -> str:
        if not m.group(2):
            return slot(f"g:X{m.group(1)}Y", True)
        return slot("g:X" + "X".join(pair(m.group(1), m.group(2))), True) if m.group(1).lower() == m.group(2).lower() else m.group(0)

    def zh(m: re.Match[str]) -> str:
        a = letter(m.group(1), m.group(2))
        if not m.group(3):
            return slot("g:" + a, True)
        b = letter(m.group(3), m.group(4))
        return slot("g:" + pair(a, b), True) if a.lower() == b.lower() else slot("g:" + a, True) + slot("g:" + b, True)

    s = _GENO_X_ZH_RE.sub(x_zh, s)
    s = _GENO_X_RE.sub(x, s)
    s = _GENO_ZH_RE.sub(zh, s)
    return _GENO_RE.sub(lambda m: slot("g:" + pair(m.group(1), m.group(2)), True) if m.group(1).lower() == m.group(2).lower() else m.group(0), s)


def normalize(s: str) -> str:
    """NFKC, lower case, letters and digits only (what the session layer compares for echo)."""
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(c for c in s if c.isalnum())


# ---- stage 1: the question against one trigger phrase ----


def _score(q: Reading, t: Reading, foreign: bool = False) -> float:
    """``foreign``: the question names something the lesson does not have (a point that is not in
    the figure, a substance that is not in the equation, a garbled formula)."""
    if not q.size or not t.size:
        return 0.0
    if q.roles - t.roles and t.people - q.people:
        # asked about the child, the trigger is about Ⅱ-2: two subjects (孩子是 AA 的概率 against Ⅱ-2 是 AA 的概率)
        return NO_CONTENT * _similar(q, t, foreign)
    if q.wordy and t.wordy and not any(len(g) == 2 for g in q.topics & t.topics):
        # they share question words at most (为什么 … 是 …), or a lone character that says nothing by
        # itself: 比 in 水的沸点为什么比氨气高 against 水的键角为什么比氨气小 (FIX3 §2)
        return NO_CONTENT * _similar(q, t, foreign)
    return _similar(q, t, foreign)


def _similar(q: Reading, t: Reading, foreign: bool) -> float:
    common = len(q.grams & t.grams)
    union = len(q.grams) + len(t.grams) - common
    j = common / union if union else (1.0 if q.names and t.names else 0.0)
    # every trigger gram is in the question; a trigger that is only a word of the lexicon (稀盐酸) counts
    inside = common == len(t.grams) and (bool(t.grams) or t.worded)
    keyword = 0.6 + 0.4 * t.size / q.size
    if not t.names:
        if foreign:
            return 0.45 * j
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
    """Stage-1 score of one trigger phrase against the question, read without a lexicon."""
    return _score(read(question), read(trigger))


# ---- the lexicon of a lesson ----


def _entities(figs: dict[str, dict]) -> Entities:
    formulas: dict[str, str] = {}
    words: dict[str, str] = {}
    loose: set[str] = set()
    own: set[str] = set()
    chem = False
    hybrids = False
    people: set[str] | None = None
    sexes: dict[str, str] = {}
    unions: list[tuple[str, str, tuple[str, ...]]] = []
    for fig in figs.values():
        own |= {p.upper() for p in fig.get("pts") or {}}
        if fig.get("kind") == "plot2d":
            loose |= {"X", "Y"}
            own |= {f.upper() for f in fig.get("curves") or {}}
        if fig.get("kind") == "pedigree":
            people = (people or set()) | {ind["id"] for ind in fig.get("inds", [])}
            sexes.update({ind["id"]: ind.get("sex", "unknown") for ind in fig.get("inds", [])})
            unions += [(u["a"], u["b"], tuple(u.get("kids") or ())) for u in fig.get("unions") or []]
        if fig.get("kind") == "mol3d":
            # the molecules of a structure lesson are named like the substances of an equation: by
            # formula and by the kernel's name (氨气, and 氨 for 氨分子); so are their elements
            chem = hybrids = True
            for mol in fig.get("mols", []):
                tex = mol.get("tex", "")
                formula = tex[4:-1] if tex.startswith("\\ce{") and tex.endswith("}") else mol["id"]
                name = _key(formula)
                if "^" not in formula:  # ions: by name only
                    formulas[name] = name
                zh = SPECIES_ZH.get(formula) or MOL_ZH.get(formula)
                if zh:
                    words[zh] = name
                    if len(zh) == 2 and zh[1] == "气" and zh[0] not in ELEMENT_ZH.values():
                        words.setdefault(zh[0], name)
                for atom in mol.get("atoms", []):
                    el = atom["el"]
                    formulas.setdefault(el.upper(), el.upper())
                    if el in ELEMENT_ZH:
                        words.setdefault(ELEMENT_ZH[el], el.upper())
                own |= set(_POINT_RE.findall(_key(mol.get("shape", ""))))  # the V of V 形
        if fig.get("kind") != "chem":
            continue
        chem = True
        for term in fig.get("terms", []):
            formula, tag = term["id"], term.get("tag")
            name = _key(formula)
            formulas[name] = name
            if formula in SPECIES_ZH:
                words[SPECIES_ZH[formula]] = name
            if formula in SOLUTION_ZH:
                words[SOLUTION_ZH[formula]] = name
                for strength in _STRENGTHS:  # 浓盐酸 is the lesson's HCl(浓), read 浓 + 盐酸; 稀盐酸 is something else
                    if strength != tag:
                        words[strength + SOLUTION_ZH[formula]] = strength + name
            for part in term.get("parts", []):
                el = part["el"]
                formulas.setdefault(el.upper(), el.upper())
                if el in ELEMENT_ZH:
                    words.setdefault(ELEMENT_ZH[el], el.upper())
    numbers: dict[str, str] = {}
    if people is not None:
        own |= people
        by_num: dict[str, list[str]] = {}
        for pid in sorted(people):
            by_num.setdefault(pid.lstrip("IVX"), []).append(pid)
        numbers = {num: ids[0] for num, ids in by_num.items() if len(ids) == 1}
    frozen = None if people is None else frozenset(people)
    if not chem:
        return Entities(loose=frozenset(loose), own=frozenset(own), people=frozen, numbers=numbers,
                        sexes=sexes, unions=tuple(unions))
    own |= set(formulas.values()) | set(words.values())
    formulas = {**_ALL_FORMULAS, **formulas}
    words = {**_ALL_NAMES, **words}
    # longest first; an element's name is not the element inside 氧化 / 氯气 / 盐酸 / 氨水
    alts = [re.escape(w) + ("(?![化气酸水])" if len(w) == 1 and w != "水" else "") for w in sorted(words, key=lambda w: (-len(w), w))]
    return Entities(formulas, words, re.compile("|".join(alts)), frozenset(loose), frozenset(own), frozen, numbers, hybrids,
                    sexes, tuple(unions))


@dataclass
class Branch:
    id: str
    triggers: list[Reading]
    names: set[str]  # of the triggers
    topics: set[str]
    said_names: set[str]  # of the answer
    said_topics: set[str]
    nums: set[str]  # triggers and answer
    part: str | None  # "#1" when a trigger is that part and nothing else
    clauses: list[Reading] = field(default_factory=list)  # the answer, clause by clause
    known: set[str] = field(default_factory=set)  # names | said_names
    roles: set[str] = field(default_factory=set)  # the kinship words its triggers say (pedigree lessons)


@dataclass
class Lexicon:
    entities: Entities
    branches: list[Branch]
    weights: dict[str, float]

    @classmethod
    def of(cls, lesson: Lesson) -> "Lexicon":
        ents = _entities({name: fig.model_dump() for name, fig in lesson.figs.items()})
        branches: list[Branch] = []
        for qa in lesson.qas:
            if qa.id.startswith("_") or not qa.utts:
                continue
            b = Branch(qa.id, [read(t, ents) for t in qa.triggers], set(), set(), set(), set(), set(), None)
            for t in b.triggers:
                b.names |= t.names
                b.topics |= t.topics
                b.nums |= t.nums
                b.roles |= t.roles
                if len(t.names) == 1 and not t.grams and next(iter(t.names)).startswith("#"):
                    b.part = next(iter(t.names))
            for utt in qa.utts:
                for clause in _CLAUSE_RE.split(utt.say):
                    said = read(clause, ents)
                    if said.names or said.topics:
                        b.clauses.append(said)
                    b.said_names |= said.names
                    b.said_topics |= said.topics
                    b.nums |= said.nums
            b.known = b.names | b.said_names
            branches.append(b)
        n = len(branches)
        df: dict[str, int] = {}
        for b in branches:
            for g in b.topics | b.said_topics:
                df[g] = df.get(g, 0) + 1
        weights = {g: math.log((n + 1) / k) / math.log(n + 1) for g, k in df.items()}
        return cls(ents, branches, weights)

    def read(self, phrase: str) -> Reading:
        return read(phrase, self.entities)

    # ---- stage 2: the question against a branch's notion set ----

    def notion(self, q: Reading, b: Branch) -> float:
        loose = self.entities.loose
        names = q.names - loose
        if not names and not q.topics:
            return 0.0
        if not names <= b.known or not q.nums <= b.nums:
            return 0.0
        # a question about a role (孩子, 父母) or a person of the chart is about that one: a branch whose
        # triggers never ask about them does not answer it, whatever its answer mentions in passing
        if not q.roles <= b.roles or not q.people <= b.names:
            return 0.0
        if not q.topics:
            if not q.intents:
                return 0.0  # a name alone is not a question
            wanted = frozenset().union(*(ANSWERS[i] for i in q.intents))
            for t in b.triggers:  # a trigger that asks the same kind of thing about just these names
                if names == t.names - loose and wanted & t.intents and all(len(g) == 1 for g in t.topics):
                    return 1.0
            return 0.0
        explain = bool(q.intents & EXPLAIN)
        said = ANSWER_EXPLAIN if explain or not names else ANSWER_FACT
        about = [t for t in b.triggers if names <= t.names]  # the triggers about these names together
        credit = 1.0
        if names and not about:
            if explain:
                return 0.0
            credit = said
        pairs = {g for g in q.topics if len(g) == 2}
        weights = [(g, self.weights.get(g, UNKNOWN_WEIGHT)) for g in sorted(q.topics)]
        topic_total = sum(w for _, w in weights)
        total = NAME_WEIGHT * len(names)
        topic_got = 0.0
        strong = bool(names) and credit == 1.0
        for g, w in weights:
            if g not in b.topics:
                topic_got += w * said if g in b.said_topics else 0.0
            elif len(g) == 2:
                topic_got += w
                strong = True
            elif any(g in t.topics and (names or pairs & t.topics) for t in about):
                topic_got += w  # a lone character counts in full only next to something else the question says
            else:
                topic_got += w * said
        if not strong and names and not explain:
            # a question of fact: one clause of the answer that has the names and most of the topics states it
            for c in b.clauses:
                if names <= c.names and sum(w for g, w in weights if g in c.topics) >= TOPIC_MIN * topic_total:
                    strong = True
                    break
        if topic_got < TOPIC_MIN * topic_total or not strong:
            return 0.0
        if pairs and not pairs & (b.topics | b.said_topics):
            return 0.0  # only a lone character of the question is known here: 比 of 水为什么比氨气稳定 (FIX3 §2)
        if "def" in q.intents and not self._defines(q, b):
            return 0.0
        return (total * credit + topic_got) / (total + topic_total)

    @staticmethod
    def _defines(q: Reading, b: Branch) -> bool:
        """什么意思 / 什么叫 wants a branch that explains the term itself: one of its triggers asks
        the same about a topic of the question, or is a bare keyword the question contains."""
        for t in b.triggers:
            if "def" in t.intents or "定义" in t.topics:
                if q.topics & t.topics:
                    return True
            elif not t.intents and t.topics and t.topics <= q.topics and t.names <= q.names:
                return True
        return False

    def match(self, text: str, threshold: float = THRESHOLD) -> "QaMatch":
        q = self.read(text)
        foreign = not all(self.entities.has(name) for name in q.names)
        # a keyword trigger does not speak for a substance its branch never mentions (水 against 配十六); a branch
        # that never says a numeral of the question (配五 against 零价) is held to 0.3 of its score
        texts = [max((_score(q, t, foreign or not q.words <= b.known) for t in b.triggers), default=0.0)
                 * (1.0 if q.nums <= b.nums else NUM_MISS) for b in self.branches]
        best_id, best = FALLBACK, 0.0
        for b, s in zip(self.branches, texts):
            if s > best:
                best_id, best = b.id, s
        if best >= threshold:
            return QaMatch(best_id, best, True, "trigger")
        names = q.names - self.entities.loose
        if len(names) == 1 and len(q.names) == 1 and next(iter(names)).startswith("#") and (q.grams or q.intents):
            for b in self.branches:
                if b.part in names and PART_SCORE >= threshold:
                    return QaMatch(b.id, PART_SCORE, True, "part")
        top, top_rank, top_score, next_rank = None, 0.0, 0.0, 0.0
        for b, s in zip(self.branches, texts):
            c = self.notion(q, b)
            if c <= 0.0:
                continue
            rank = c + TEXT_SHARE * s
            if rank > top_rank:
                top, top_rank, top_score, next_rank = b, rank, c, top_rank
            elif rank > next_rank:
                next_rank = rank
        if top is not None and top_score >= threshold and top_rank - next_rank >= MARGIN:
            return QaMatch(top.id, top_score, True, "notion")
        return QaMatch(FALLBACK, best, False, "")


def _fingerprint(lesson: Lesson) -> tuple:
    return (lesson.id, tuple(sorted(lesson.figs)),
            tuple((qa.id, tuple(qa.triggers), tuple(u.say for u in qa.utts)) for qa in lesson.qas))


_LEXICONS: dict[tuple, Lexicon] = {}


def lexicon(lesson: Lesson) -> Lexicon:
    """The lexicon of a lesson, built on first use and kept (a changed lesson gets a new one)."""
    key = _fingerprint(lesson)
    lex = _LEXICONS.get(key)
    if lex is None:
        if len(_LEXICONS) >= 32:
            _LEXICONS.pop(next(iter(_LEXICONS)))
        lex = _LEXICONS[key] = Lexicon.of(lesson)
    return lex


@dataclass(frozen=True)
class QaMatch:
    qa: str  # id of the branch to play
    score: float  # 0..1: the trigger score, or the notion score when ``via`` says so
    hit: bool  # False: nothing reached the threshold, ``qa`` is the fallback
    via: str = ""  # "trigger" | "notion" | "part" | "" (fallback)


def match_qa(lesson: Lesson, text: str, threshold: float = THRESHOLD) -> QaMatch:
    return lexicon(lesson).match(text, threshold)


class QaBrain:
    """The brain of one voice session (``tutor.voice.Brain``): answers from the lesson's qa branches."""

    name = "replay"

    def __init__(self, lesson: Lesson, threshold: float = THRESHOLD):
        self.lesson = lesson  # the session layer reads it for echo detection and turn.end
        self.threshold = threshold
        self.lexicon = lexicon(lesson)

    def match(self, text: str, ctx: object = None) -> str:
        """Id of the branch that will be played (``_fallback`` when nothing matches) → ``ruling.qa``."""
        return self.lexicon.match(text, self.threshold).qa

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
