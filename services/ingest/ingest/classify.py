"""Line classes of a paper page (V09-ARCH §3.3 step 7) and the small parsers the splitter needs.

All rules are regular expressions on the line text after superscript digits are written ``^n`` and NFKC is applied
(so 「１７．」 reads "17."). Geometry enters in one place: a question number only counts when the line starts at the
left edge of its column (within 1.5 line heights), so a ``x=1.`` that wraps to a line start inside the text does not.
"""

from __future__ import annotations

import re
import unicodedata

from contracts.library import LineKind, QType

_SUPER = str.maketrans({"⁰": "^0", "¹": "^1", "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "⁶": "^6", "⁷": "^7",
                        "⁸": "^8", "⁹": "^9", "⁺": "^+", "⁻": "^-", "ⁿ": "^n"})
_SUB = str.maketrans({"₀": "_0", "₁": "_1", "₂": "_2", "₃": "_3", "₄": "_4", "₅": "_5", "₆": "_6", "₇": "_7",
                      "₈": "_8", "₉": "_9", "ₙ": "_n", "ₘ": "_m"})


def norm(text: str) -> str:
    """Scripts as ^n / _n, then NFKC, whitespace removed. Only for matching; stored text is never normalised."""
    return "".join(unicodedata.normalize("NFKC", text.translate(_SUPER).translate(_SUB)).split())


# ---------------------------------------------------------------- patterns (on norm(text))

_CN_NUM = "一二三四五六七八九十"
_SECTION = re.compile(rf"^([{_CN_NUM}]{{1,3}})[、.]")
_SECTION_NAMES = (
    ("非选择", "answer"), ("不定项选择", "multi"), ("多项选择", "multi"), ("多选", "multi"), ("单项选择", "choice"),
    ("单选", "choice"),
    ("选择", "choice"), ("填空", "blank"), ("判断", "judge"), ("解答", "answer"),
    ("计算", "answer"), ("证明", "answer"), ("实验", "answer"), ("作图", "answer"), ("应用", "answer"),
    ("综合", "answer"), ("探究", "answer"), ("简答", "answer"), ("推断", "answer"), ("阅读", "other"),
)
_PART_OF_PAPER = re.compile(r"^第[ⅠⅡⅢⅣIVX一二三四]+(卷|部分)")
_SCORE_EACH = re.compile(r"每(?:小)?题(\d+(?:\.\d+)?)分")
_QSTART = re.compile(r"^(?:(\d{1,3})[.、](?!\d)|例(\d{1,2})|第(\d{1,3})题)")
_QSCORE = re.compile(r"^[^(]{0,8}\((\d+(?:\.\d+)?)分\)")
_PART = re.compile(r"^\((\d{1,2}|[ⅰⅱⅲⅳⅴ]|i{1,3}|iv|v)\)|^([①②③④⑤⑥⑦⑧⑨⑩])")
_OPTION_AT_START = re.compile(r"^[A-D][.、]")
_ANSWER_HEAD = re.compile(r"^【?(参考)?答案(及|与|和)?(解析|评分标准|评分细则|详解)?】?$"
                          r"|^【?(参考答案|答案解析|答案详解)")
_ANSWER_HEAD_ANY = re.compile(r"(参考答案|答案(及|与|和)(解析|评分)|评分(标准|细则))")
_ANSWER_INLINE = re.compile(r"^(【(答案|解析|详解|分析|点睛|点评|解答|答)】|(答案|解析|详解|点睛|点评)[:：]|答案[A-D])")
_CAPTION = re.compile(r"^图\d{1,2}")
_NOISE = re.compile(r"^(第\d+页(,?共\d+页)?|共\d+页,?第\d+页|-\d+-|—\d+—|\d{1,3}|第\d+页/共\d+页|\d+/\d+)$")
_TITLE_WORDS = re.compile(r"试卷|试题|考试|测试|测验|练习|模拟|卷")
_NAME_FIELD = re.compile(r"(姓名|班级|学号|考号|准考证号|座位号|学校|考场)[:：_＿]"
                         r"|^(姓名|班级|学号|考号|准考证号|座位号)$")
_NAME_WORDS = re.compile(r"姓名|班级|学号|考号|准考证号|座位号|考场")
_NOTICE = re.compile(r"^(注意事项|考生须知|说明)[:：]?")
_CN_DIGIT = {c: i + 1 for i, c in enumerate("一二三四五六七八九")}
_ROMAN = {"ⅰ": "ⅰ", "ⅱ": "ⅱ", "ⅲ": "ⅲ", "ⅳ": "ⅳ", "ⅴ": "ⅴ", "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}
_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"


def section_heading(text: str) -> tuple[str, QType | None, float | None] | None:
    """(label, qtype, score_each) of a 大题 heading 「一、选择题：本题共 8 小题，每小题 5 分」, else None."""
    t = norm(text)
    m = _SECTION.match(t)
    if not m:
        return None
    head = t[m.end():m.end() + 14]
    qtype: QType | None = None
    for name, kind in _SECTION_NAMES:
        if name in head:
            qtype = kind  # type: ignore[assignment]
            break
    if qtype is None and not re.search(r"本(大)?题共|小题|每(小)?题", t):
        return None
    raw = text.strip()
    label = re.split(r"[:：(（]", raw, maxsplit=1)[0].strip() or raw
    each = _SCORE_EACH.search(t)
    return label, qtype, float(each.group(1)) if each else None


def score_each(text: str) -> float | None:
    m = _SCORE_EACH.search(norm(text))
    return float(m.group(1)) if m else None


def qstart_number(text: str) -> int | None:
    """The question number a line starts with: 「17.」「3、」「例2」「第5题」."""
    m = _QSTART.match(norm(text)[:8])
    if not m:
        return None
    return int(next(g for g in m.groups() if g))


def question_score(text: str) -> float | None:
    m = _QSCORE.match(norm(text)[:16])
    return float(m.group(1)) if m else None


def part_label(text: str) -> str | None:
    """「(1)」→ "1", 「①」→ "①", 「(ii)」→ "2"."""
    raw = "".join(text.split())
    if raw[:1] in _CIRCLED:
        return raw[0]
    m = _PART.match(norm(text))
    if not m:
        return None
    if m.group(2):
        return m.group(2)
    g = m.group(1)
    return g if g.isdigit() else _ROMAN.get(g, g)


def part_index(label: str) -> int:
    """1-based position of a part label in its sequence, for checking the order."""
    if label in _CIRCLED:
        return _CIRCLED.index(label) + 1
    if label.isdecimal():
        return int(label)
    return "ⅰⅱⅲⅳⅴ".index(label) + 1 if label in "ⅰⅱⅲⅳⅴ" else 0


def protected_from_figure(text: str) -> bool:
    """A short line that is an option 「B.2」, a question number or a part, never a figure's vertex label."""
    t = norm(text)
    return bool(re.match(r"^[A-D][.、].", t) or _QSTART.match(t) or _PART.match(t))


def is_answer_head(text: str) -> bool:
    t = norm(text)
    return bool(_ANSWER_HEAD.match(t)) or (len(t) <= 40 and _ANSWER_HEAD_ANY.search(t) is not None)


def is_answer_inline(text: str) -> bool:
    return _ANSWER_INLINE.match(norm(text)) is not None


def is_notice(text: str) -> bool:
    return _NOTICE.match(norm(text)) is not None


def is_name_line(text: str) -> bool:
    """A header field for the student's name, class or number (§3.3 step 4)."""
    t = norm(text)
    if _QSTART.match(t):  # 「1.答卷前，考生务必将自己的姓名、准考证号…」 is an instruction, not the field
        return False
    return _NAME_FIELD.search(t) is not None or len(_NAME_WORDS.findall(t)) >= 2


def is_noise_text(text: str) -> bool:
    return _NOISE.match(norm(text)) is not None or _PART_OF_PAPER.match(norm(text)) is not None


def classify(text: str, *, at_left: bool, page: int, tall: bool, top: float, bottom: float) -> LineKind:
    """Class of one line. ``at_left``: the line starts at its column's left edge; ``tall``: its height is ≥ 1.2 ×
    the median; ``top`` / ``bottom``: its vertical position as page fractions."""
    t = norm(text)
    if (top < 0.07 or bottom > 0.93) and _NOISE.match(t):
        return "noise"
    if _PART_OF_PAPER.match(t) and len(t) <= 40:
        return "noise"
    if is_answer_head(text):
        return "answer_head"
    if is_answer_inline(text):
        return "answer_inline"
    if section_heading(text) is not None:
        return "section"
    if page == 0 and tall and _TITLE_WORDS.search(t) and qstart_number(text) is None:
        return "title"
    if at_left and qstart_number(text) is not None:
        return "qstart"
    if part_label(text) is not None:
        return "part"
    if _OPTION_AT_START.match(t):
        return "option"
    if _CAPTION.match(t) and len(t) <= 12:
        return "caption"
    return "text"


# ---------------------------------------------------------------- blanks, options


_BLANK = re.compile(r"_{3,}|＿+|\(\)|（）|\(\s+\)")


def has_blank(text: str) -> bool:
    """A fill-in gap: 「＿＿」 or an empty bracket. Our own subscript marker is a single "_", never three."""
    t = "".join(text.split())
    return _BLANK.search(t) is not None or "（）" in t or "()" in t


_OPT_LABEL = "ABCD"
_OPT_FULL = {"Ａ": "A", "Ｂ": "B", "Ｃ": "C", "Ｄ": "D"}
_OPT_DOT = ".．、"
_OPT_BEFORE = set(")）]】") | set("　 \t")


def option_starts(text: str, gaps: list[bool], expect: str) -> list[tuple[int, str]]:
    """Positions of option labels in one line, continuing the sequence at ``expect`` ("A" … "D").

    A label is a letter followed by 「.」「．」「、」. The first one (A) must start the line; a later one may follow a
    closing bracket, a CJK character or a visible gap (``gaps[i]``: char i starts after a gap of ≥ 0.3 line heights —
    the text layer and OCR both drop the spaces between options). Only the next letter in sequence is looked for, so
    a 「集合A.」 inside a stem cannot start a run."""
    out: list[tuple[int, str]] = []
    want = expect
    for i, c in enumerate(text):
        if want not in _OPT_LABEL:
            break
        c = _OPT_FULL.get(c, c)
        if c != want or i + 1 >= len(text) or text[i + 1] not in _OPT_DOT:
            continue
        if i == 0:
            ok = True
        elif want == "A":
            ok = False
        else:
            prev = text[i - 1]
            ok = prev in _OPT_BEFORE or gaps[i] or unicodedata.east_asian_width(prev) in "WF"
        if ok:
            out.append((i, want))
            want = chr(ord(want) + 1)
    return out
