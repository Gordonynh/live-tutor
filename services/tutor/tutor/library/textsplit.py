"""Pasted whole-paper text → a ``SplitPlan`` (docs/V09-ARCH.md §3.2, §3.3 step 7, §3.4; WP9-B).

The same line classes and question-number sequence as ingest's splitter, without pages or coordinates: a pasted paper
has no regions, figures, masks or answer line ids, and its questions are never cropped (the prep makes a
``text_material`` of the question text). Deterministic: the same text always gives the same plan.

Line classes (regexes on a copy of the line whose full-width ASCII is folded to half-width; circled digits, Roman
numerals and super / subscripts are left alone so they stay recognisable):

* section 「一、选择题：本题共 8 小题，每小题 5 分」 (the name must say what kind of section it is);
* qstart 「17.」「3、」「例2」「第5题」 (not 「1.5」);
* part 「(1)」「（ⅱ）」「①」;
* option 「A.」…「D.」 at the start of a line, after a space or a closing bracket, several per line (「A.1 B.-1」
  too: an option's text may start with a digit);
* answer_head 「参考答案」「答案与解析」 on a line of its own: everything after it is the answer zone;
* answer_inline 「【答案】」「解析：」: from that line to the next question the lines are the question's answer;
* title: the first line before any question or section that names a paper (试卷 / 试题 / 考试 / 测试 / 卷).

Answers never enter a question's text. Lines before the first question other than the title (instructions, the
header with a student's name) are dropped. Nothing here logs anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from contracts.library import (QType, SplitAnswer, SplitOption, SplitPart, SplitPlan, SplitQuestion, SplitSection)

_FOLD = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_FOLD[0x3000] = 0x20  # ideographic space


def fold(s: str) -> str:
    """Full-width ASCII to half-width, one character for one (offsets stay valid)."""
    return s.translate(_FOLD)


_NUMERAL = "一二三四五六七八九十"
SECTION = re.compile(rf"^\s*([{_NUMERAL}]{{1,3}})\s*[、.]\s*(.*)$")
SECTION_KINDS: tuple[tuple[str, QType | None], ...] = (
    ("非选择", "answer"), ("单项选择", "choice"), ("单选", "choice"), ("多项选择", "multi"), ("不定项选择", "multi"),
    ("多选", "multi"), ("选择", "choice"), ("填空", "blank"), ("判断", "judge"), ("解答", "answer"),
    ("计算", "answer"), ("实验", "answer"), ("简答", "answer"), ("综合", "answer"), ("论述", "answer"),
    ("阅读", None), ("作文", None), ("写作", None), ("完形", None),
)
SCORE_EACH = re.compile(r"每(?:小)?题\s*(\d+(?:\.\d+)?)\s*分")
QSTART = re.compile(r"^\s*(?:(\d{1,3})\s*[.、](?!\d)|例\s*(\d{1,2})|第\s*(\d{1,3})\s*题)")
QSCORE = re.compile(r"\(\s*(\d+(?:\.\d+)?)\s*分\s*\)")
PART = re.compile(r"^\s*(?:\(\s*(\d{1,2}|[ⅰⅱⅲⅳⅴ]|iv|v|i{1,3})\s*\)|([①②③④⑤⑥⑦⑧⑨⑩]))")
OPTION = re.compile(r"(?:^|(?<=[\s)]))([A-D])\s*[.、]")  # 「A.1 B.-1」: an option may start with a digit
ANSWER_HEAD = re.compile(r"^\s*[【\[]?\s*(?:参考)?答案(?:及|与)?(?:解析|评分标准|详解)?\s*[】\]]?\s*[:]?\s*$"
                         r"|^\s*[【\[]?\s*(?:参考答案|答案解析)")
ANSWER_INLINE = re.compile(r"^\s*(?:【\s*(?:答案|解析|详解|分析|点睛|点评)\s*】|(?:答案|解析|详解|分析|点睛|点评)\s*:)")
TITLE = re.compile(r"试卷|试题|考试|测试|卷")
NAME_LINE = re.compile(r"姓名|班级|学号|考号|准考证号|座位号|学校")
BLANK = re.compile(r"_{2,}|\(\s*\)")
ZONE_NUMBER = re.compile(r"(?<![\d.\w])(\d{1,3})\s*[.、](?!\d)")


@dataclass
class _Q:
    number: int
    section: int | None
    lines: list[str] = field(default_factory=list)
    answer: list[str] = field(default_factory=list)
    in_answer: bool = False
    flags: list[str] = field(default_factory=list)


def classify(line: str) -> str:
    """One of section, qstart, part, answer_head, answer_inline, text (options are found inside questions)."""
    f = fold(line)
    if ANSWER_HEAD.match(f):
        return "answer_head"
    m = SECTION.match(f)
    if m and _section_kind(m.group(2)) is not False:
        return "section"
    if ANSWER_INLINE.match(f):
        return "answer_inline"
    if QSTART.match(f):
        return "qstart"
    if PART.match(f):
        return "part"
    return "text"


def _section_kind(name: str) -> QType | None | bool:
    """The question type a section name says; None = a section of no single type; False = not a section name."""
    head = name[:14]
    for word, qtype in SECTION_KINDS:
        if word in head:
            return qtype
    return False


def _number(line: str) -> int:
    m = QSTART.match(fold(line))
    assert m is not None
    return int(next(g for g in m.groups() if g is not None))


def _parts(text: str) -> list[SplitPart]:
    starts: list[tuple[int, str]] = []
    pos = 0
    for line in text.split("\n"):
        m = PART.match(fold(line))
        if m:
            starts.append((pos + (len(line) - len(line.lstrip())), m.group(1) or m.group(2)))
        pos += len(line) + 1
    out = []
    for i, (c0, label) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        c1 = len(text[:end].rstrip("\n "))
        out.append(SplitPart(label=label, c0=c0, c1=max(c1, c0)))
    return out


def _option_run(text: str) -> list[tuple[str, int, int]]:
    """The option markers A, B, C … of a question text: (label, marker start, option text start); [] for none."""
    found: list[tuple[str, int, int]] = []  # label, marker start, text start
    pos = 0
    for line in text.split("\n"):
        for m in OPTION.finditer(fold(line)):
            found.append((m.group(1), pos + m.start(1), pos + m.end()))
        pos += len(line) + 1
    # the run A, B, C … from the first A
    run: list[tuple[str, int, int]] = []
    for label, s, e in found:
        if label == "A" and not run:
            run.append((label, s, e))
        elif run and ord(label) == ord(run[-1][0]) + 1:
            run.append((label, s, e))
    return run if len(run) >= 2 else []


def _offsets(text: str) -> list[tuple[int, str]]:
    out, pos = [], 0
    for line in text.split("\n"):
        out.append((pos, line))
        pos += len(line) + 1
    return out


def options_start(text: str) -> int | None:
    """Where the options of a choice question begin in its text (None without options): the excerpt of a question
    is its stem, the options are shown on their own."""
    run = _option_run(text)
    return run[0][1] if run else None


def excerpt(text: str, limit: int, *, has_options: bool = False) -> str:
    """The first ``limit`` characters of a question's text, without its options when it has some."""
    if has_options:  # the options are known (ingest's split): an 「A.」 marker is enough when the run is not clean
        cut = options_start(text)
        if cut is None:
            cut = next((pos + m.start(1) for pos, line in _offsets(text) for m in OPTION.finditer(fold(line))
                        if m.group(1) == "A"), None)
        if cut is not None:
            stem = text[:cut].rstrip()
            if stem:
                text = stem
    return text[:limit]


def _options(text: str) -> list[SplitOption]:
    run = _option_run(text)
    out = []
    for i, (label, _s, e) in enumerate(run):
        stop = run[i + 1][1] if i + 1 < len(run) else len(text)
        line_end = text.find("\n", e)
        if line_end != -1:
            stop = min(stop, line_end)
        out.append(SplitOption(label=label, text=text[e:stop].strip()))
    return out


def _qtype(section: SplitSection | None, text: str, options: list[SplitOption], parts: list[SplitPart]) -> QType:
    if section is not None and section.qtype is not None:
        return section.qtype
    if len(options) >= 2:
        return "choice"
    if BLANK.search(fold(text)) and not parts:
        return "blank"
    return "answer"


def _zone_answers(lines: list[str], labels: list[str]) -> dict[int, str]:
    """The answer zone cut by question number: question index → answer text. A number is taken when it is the label
    of the next question still without an answer, or of one of the three after it (so 「2n-1.」 inside an answer is
    not read as question 1, and a numbering that restarts in each section follows the questions)."""
    text = "\n".join(lines)
    folded = fold(text)
    hits: list[tuple[int, int, int]] = []  # question index, match start, text start
    nxt = 0
    for m in ZONE_NUMBER.finditer(folded):
        label = str(int(m.group(1)))
        for i in range(nxt, min(nxt + 4, len(labels))):
            if labels[i] == label:
                hits.append((i, m.start(), m.end()))
                nxt = i + 1
                break
    out: dict[int, str] = {}
    for j, (i, _s, e) in enumerate(hits):
        stop = hits[j + 1][1] if j + 1 < len(hits) else len(text)
        body = text[e:stop].strip()
        if body:
            out[i] = body
    return out


def split_text(text: str, paper_id: str, rev: int = 1, *, redact_names: bool = True) -> tuple[SplitPlan, str | None]:
    """The split of a pasted paper and its title line (None when there is none)."""
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    sections: list[SplitSection] = []
    questions: list[_Q] = []
    preamble: list[str] = []
    zone: list[str] = []
    title: str | None = None
    current: _Q | None = None
    expected: int | None = None
    after_section = False
    in_zone = False

    for line in lines:
        if in_zone:
            zone.append(line)
            continue
        kind = classify(line)
        if kind == "answer_head":
            in_zone, current = True, None
            continue
        if kind == "section":
            m = SECTION.match(fold(line))
            assert m is not None
            name = line.split("：", 1)[0].split(":", 1)[0].strip()
            qtype = _section_kind(m.group(2))
            score = SCORE_EACH.search(fold(line))
            sections.append(SplitSection(ord=len(sections), label=name[:60], qtype=qtype or None,
                                         score_each=float(score.group(1)) if score else None, line=None))
            current, after_section = None, True
            continue
        if kind == "qstart":
            n = _number(line)
            gap = expected is not None and expected < n <= expected + 3
            if expected is None or n == expected or gap or after_section:
                current = _Q(number=n, section=sections[-1].ord if sections else None)
                if gap and not after_section:
                    current.flags.append("gap")
                current.lines.append(line)
                questions.append(current)
                expected, after_section = n + 1, False
                continue
        if current is None:
            if title is None and not sections and not questions and TITLE.search(line) and len(line) <= 60 \
                    and not NAME_LINE.search(line):
                title = line
            else:
                preamble.append(line)
            continue
        if kind == "answer_inline":
            current.in_answer = True
        (current.answer if current.in_answer else current.lines).append(line)

    keyed = _zone_answers(zone, [str(q.number) for q in questions]) if zone else {}

    if not questions:  # no numbered question: the whole body is one question
        body = [ln for ln in preamble if not (redact_names and NAME_LINE.search(ln))]
        if body:
            q = _Q(number=1, section=sections[-1].ord if sections else None, lines=body)
            questions.append(q)

    out: list[SplitQuestion] = []
    by_ord = {s.ord: s for s in sections}
    numbered = bool(lines) and any(classify(ln) == "qstart" for ln in lines)
    for i, q in enumerate(questions):
        qtext = "\n".join(q.lines)
        parts, options = _parts(qtext), _options(qtext)
        section = by_ord.get(q.section) if q.section is not None else None
        score_m = QSCORE.search(fold(q.lines[0])) if q.lines else None
        score = float(score_m.group(1)) if score_m else (section.score_each if section else None)
        answer = None
        if q.answer:
            answer = SplitAnswer(text="\n".join(q.answer), source="inline", lines=[])
        elif i in keyed:
            answer = SplitAnswer(text=keyed[i], source="key_section", lines=[])
        confidence = 1.0 if numbered else 0.5
        if "gap" in q.flags:
            confidence = 0.7
        out.append(SplitQuestion(key=f"q{i + 1}", label=str(q.number), section=q.section,
                                 qtype=_qtype(section, qtext, options, parts), score=score, text=qtext, regions=[],
                                 figures=[], parts=parts, options=options, answer_lines=[], masks=[], answer=answer,
                                 confidence=confidence, flags=list(q.flags)))
    plan = SplitPlan(paper_id=paper_id, rev=rev, author="rule", pages=[], sections=sections, questions=out,
                     ignored=[], answer_zone=[])
    return plan, title
