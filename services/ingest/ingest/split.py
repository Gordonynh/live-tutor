"""Deterministic split of a whole paper into questions (V09-ARCH §3.4): ``list[PageLayout]`` → ``SplitPlan``.

The pages' lines, each page already in reading order, form one stream. Walking it:

* A 大题 heading opens a section; question numbers are accepted only in sequence: the expected next number, a number
  up to 3 past it (flagged ``gap``), or right after a section heading a 1 (papers that restart per section) or any
  later number (flagged ``gap`` when numbers are skipped). Anything else that looks like a number is body text.
  After the answer zone starts no number is accepted.
* A question runs from its number line to the next accepted number, section heading, answer zone or the end; across
  columns and pages it simply continues (one ``SplitRegion`` per page and column).
* 【答案】【解析】 lines inside a question, and every line after them up to the next question, are its
  ``answer_lines``: never in its text. Everything after a 「参考答案」 heading is the answer zone, cut again by
  question number into per-question answers.
* Figures go to the question whose stretch of the column (its first line down to the next question) they overlap
  most, else to the question just above them in the column, else to the question still running at the top of the
  column.
* Every page gets a confidence: sequence coverage × (1 − unassigned body share) × penalties (gap, a question taller
  than 60% of a multi-column page, an orphan figure, a question number in mid-column).

Nothing here logs or returns text other than inside the plan.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np

from contracts.library import (PageLayout, PageSplitInfo, SplitAnswer, SplitOption, SplitPart,
                               SplitPlan, SplitQuestion, SplitRegion, SplitSection)

from . import classify
from .columns import Box, deskew_box

GAP_MAX = 3
_MENTIONS_FIGURE = re.compile(r"如图|下图|右图|左图|见图|图\s*\d|图中")
SECTION_CONT = 3  # lines after a heading taken as its continuation without counting as unassigned


@dataclass
class _Line:
    page: int
    id: str
    text: str
    kind: str
    col: int | None
    box: Box  # deskewed pixels
    rect: tuple[float, float, float, float]  # original, page-normalised
    quad_chars: list  # AnchorChar list
    pw: int
    ph: int
    source: str = "ocr"


@dataclass
class _Q:
    num: int
    label: str
    section: int | None
    lines: list[_Line] = field(default_factory=list)
    answers: list[_Line] = field(default_factory=list)
    flags: set = field(default_factory=set)
    figures: list[tuple[int, str]] = field(default_factory=list)  # (page, figure id)

    @property
    def text_cache(self) -> str:
        return "".join(ln.text for ln in self.lines)


def _rect_of(quad) -> tuple[float, float, float, float]:
    xs, ys = quad[0::2], quad[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def _union(rects) -> tuple[float, float, float, float]:
    rects = list(rects)
    return (round(min(r[0] for r in rects), 5), round(min(r[1] for r in rects), 5),
            round(max(r[2] for r in rects), 5), round(max(r[3] for r in rects), 5))


def _stream(layouts: list[PageLayout]) -> list[_Line]:
    out = []
    for lay in layouts:
        for ln in lay.lines:
            pts = np.array(ln.quad, dtype=float).reshape(4, 2) * [lay.w, lay.h]
            out.append(_Line(lay.page, ln.id, ln.text, ln.kind, ln.column, deskew_box(pts, lay.skew, lay.w, lay.h),
                             _rect_of(ln.quad), ln.chars, lay.w, lay.h, lay.source))
    return out


def _repeated_noise(stream: list[_Line], pages: int) -> set[str]:
    """Running headers / footers: the same text (digits aside) near the same height at the top or bottom of two or
    more pages."""
    if pages < 2:
        return set()
    seen: dict[str, list[_Line]] = defaultdict(list)
    for ln in stream:
        top = ln.rect[1]
        if ln.kind in ("text", "noise", "title") and (top < 0.08 or ln.rect[3] > 0.92):
            seen[re.sub(r"\d+", "#", classify.norm(ln.text))].append(ln)
    out: set[str] = set()
    for group in seen.values():
        if len({ln.page for ln in group}) < 2:
            continue
        ys = sorted(ln.rect[1] for ln in group)
        if ys[-1] - ys[0] <= 0.03:
            out |= {ln.id for ln in group}
    return out


def _gaps(ln: _Line) -> list[bool]:
    """gaps[i]: char i starts after a visible gap from char i - 1: a dropped space. Text-layer boxes of adjacent
    glyphs touch, so 0.12 line heights is a space there; OCR boxes are looser and need 0.3."""
    lh = max((ln.rect[3] - ln.rect[1]) * ln.ph, 1.0) * (0.4 if ln.source == "pdf_text" else 1.0)
    out = []
    right = None  # right edge of the last glyph with a width (script markers have none)
    for ch in ln.quad_chars:
        x0, x1 = min(ch.q[0::2]), max(ch.q[0::2])
        out.append(right is not None and (x0 - right) * ln.pw >= 0.3 * lh)
        if x1 > x0:
            right = x1
    return out


def _parts(lines: list[_Line]) -> list[SplitPart]:
    offs, o = [], 0
    for ln in lines:
        offs.append(o)
        o += len(ln.text) + 1
    total = o - 1 if lines else 0
    starts: list[tuple[str, int]] = []
    for k, ln in enumerate(lines[1:], 1):
        lab = classify.part_label(ln.text)
        if lab is not None and classify.part_index(lab) == len(starts) + 1:
            starts.append((lab, offs[k]))
    parts = []
    for k, (lab, c0) in enumerate(starts):
        c1 = starts[k + 1][1] - 1 if k + 1 < len(starts) else total
        parts.append(SplitPart(label=lab, c0=c0, c1=c1))
    return parts


def _options(lines: list[_Line]) -> list[SplitOption]:
    found: list[list] = []  # [label, line index, start char of the text, end char or None]
    expect = "A"
    for k, ln in enumerate(lines):
        if found and classify.part_label(ln.text) is not None:
            break
        starts = classify.option_starts(ln.text, _gaps(ln), expect)
        if not starts and expect == "A":
            continue
        for i, lab in starts:
            if found and found[-1][1] == k and found[-1][3] is None:
                found[-1][3] = i
            found.append([lab, k, i + 2, None])
            expect = chr(ord(lab) + 1)
    if len(found) < 2:
        return []
    out = []
    for n, (lab, k, c0, c1) in enumerate(found):
        nxt = found[n + 1] if n + 1 < len(found) else None
        if c1 is not None:
            text = lines[k].text[c0:c1]
        else:
            text = lines[k].text[c0:]
            end = nxt[1] if nxt else len(lines)
            for j in range(k + 1, end):
                text += lines[j].text
            if nxt and nxt[1] > k and nxt[2] - 2 > 0:
                text += lines[nxt[1]].text[:nxt[2] - 2]
        out.append(SplitOption(label=lab, text=text.strip()))
    return out


def _qtype(section_type, options, text, parts):
    if section_type is not None:
        return section_type
    if len(options) >= 2:
        return "choice"
    if classify.has_blank(text) and not parts:
        return "blank"
    return "answer"


def _key_answers(zone: list[_Line], questions: list[_Q]) -> dict[int, SplitAnswer]:
    """The 「参考答案」 zone cut by question number, in paper order: index of question → answer."""
    body = [ln for ln in zone if ln.kind != "answer_head"]
    if not body:
        return {}
    text, owner, gap = "", [], []
    for ln in body:
        if text:
            text += "\n"
            owner.append(None)
            gap.append(True)
        text += ln.text
        owner += [ln.id] * len(ln.text)
        gap += _gaps(ln)
    norm = text.replace("．", ".").replace("：", ":").replace("、", ".")
    hits: list[tuple[int, int, int]] = []  # (question index, label start, answer start)
    cursor = 0
    for qi, q in enumerate(questions):
        # the number starts the line or follows punctuation, an option letter, or — answers run together as
        # 「-16010．4/5」 once spaces are gone — a digit with a visible gap before it
        pat = re.compile(rf"{q.num}\s*[.:]")
        for m in pat.finditer(norm, cursor):
            s0 = m.start()
            prev = norm[s0 - 1] if s0 else "\n"
            if prev.isdigit():
                if not gap[s0]:
                    continue
            elif not (prev in "\n \t，,；;。　)）]】" or prev in "ABCDＡＢＣＤ"):
                continue
            hits.append((qi, s0, m.end()))
            cursor = m.end()
            break
    out: dict[int, SplitAnswer] = {}
    for n, (qi, _, a0) in enumerate(hits):
        a1 = hits[n + 1][1] if n + 1 < len(hits) else len(text)
        seg = text[a0:a1].strip(" \n，,；;。　")
        if not seg:
            continue
        ids = []
        for o in owner[a0:a1]:
            if o is not None and o not in ids:
                ids.append(o)
        out[qi] = SplitAnswer(text=seg, source="key_section", lines=ids)
    return out


def split(layouts: list[PageLayout], paper_id: str, rev: int = 1) -> SplitPlan:
    layouts = sorted(layouts, key=lambda lay: lay.page)
    stream = _stream(layouts)
    noise = _repeated_noise(stream, len(layouts))
    has_section = any(ln.kind == "section" for ln in stream)

    sections: list[SplitSection] = []
    questions: list[_Q] = []
    ignored: list[str] = []
    zone_lines: list[_Line] = []
    page_flags: dict[int, set] = defaultdict(set)
    page_gaps: Counter = Counter()
    page_gap_events: Counter = Counter()
    page_accepted: Counter = Counter()
    page_unassigned: Counter = Counter()
    active_at: dict[str, int | None] = {}  # line id → index of the question running there

    line_of_id = {ln.id: ln for ln in stream}
    zone = "pre"  # pre | sec | q | ans
    expected: int | None = None
    after_section = False
    notice = False
    in_answer = False
    sec_cont = 0
    cur: _Q | None = None

    for ln in stream:
        active_at[ln.id] = len(questions) - 1 if questions else None
        if ln.id in noise or ln.kind in ("noise", "title"):
            continue
        if zone == "ans":
            zone_lines.append(ln)
            continue
        if ln.kind == "answer_head":
            cur, zone = None, "ans"
            zone_lines.append(ln)
            continue
        if notice:
            if ln.kind != "section":
                ignored.append(ln.id)
                continue
            notice = False
        if ln.kind == "section":
            head = classify.section_heading(ln.text)
            if head is not None:
                label, qtype, each = head
                sections.append(SplitSection(ord=len(sections), label=label, qtype=qtype, score_each=each,
                                             line=ln.id))
                cur, zone, after_section, sec_cont = None, "sec", True, 0
                continue
        if zone == "pre" and not questions and has_section and classify.is_notice(ln.text):
            notice = True
            ignored.append(ln.id)
            continue

        num = classify.qstart_number(ln.text) if ln.kind == "qstart" else None
        accept, gap = False, 0
        if num is not None:
            if expected is None or num == expected:
                accept = True
            elif after_section and num == 1:
                accept = True
            elif expected < num <= expected + GAP_MAX or (after_section and num > expected):
                accept, gap = True, num - expected
        elif expected is not None and ln.kind != "qstart" and classify.qstart_number(ln.text) == expected:
            page_flags[ln.page].add("mid_column")
        if accept:
            assert num is not None
            cur = _Q(num, str(num), len(sections) - 1 if sections else None)
            if gap:
                cur.flags.add("gap")
                page_gaps[ln.page] += gap
                page_gap_events[ln.page] += 1
                page_flags[ln.page].add("gap")
            page_accepted[ln.page] += 1
            questions.append(cur)
            cur.lines.append(ln)
            active_at[ln.id] = len(questions) - 1
            zone, expected, after_section, in_answer = "q", num + 1, False, False
            continue

        if zone == "q" and cur is not None:
            if ln.kind == "answer_inline":
                in_answer = True
            (cur.answers if in_answer else cur.lines).append(ln)
            continue
        ignored.append(ln.id)
        if zone == "sec":
            sec_cont += 1
            if sec_cont <= SECTION_CONT and sections and sections[-1].score_each is None and sections[-1].line:
                head = line_of_id[sections[-1].line].text + "".join(
                    line_of_id[i].text for i in ignored[-sec_cont:])
                each = classify.score_each(head)
                if each is not None:  # 「…每小题2」 wrapped onto 「分）」
                    sections[-1].score_each = each
            if sec_cont > SECTION_CONT and questions:
                page_unassigned[ln.page] += 1

    # ---------------------------------------------------------------- figures
    by_page = {lay.page: lay for lay in layouts}
    line_of = {ln.id: ln for ln in stream}
    zone_ids = {ln.id for ln in zone_lines}
    q_of_line: dict[str, int] = {}
    for qi, q in enumerate(questions):
        for ln in q.lines + q.answers:
            q_of_line[ln.id] = qi
    for lay in layouts:
        if not lay.figures:
            continue
        # starts of the stretches in each column: question segments, section headings, the answer zone
        starts: dict[int | None, list[tuple[float, int | None, str]]] = defaultdict(list)
        prev_owner: dict[int | None, object] = {}
        for ln in stream:
            if ln.page != lay.page:
                continue
            owner: object
            if ln.id in q_of_line:
                owner = ("q", q_of_line[ln.id])
            elif ln.id in zone_ids:
                owner = ("ans", None)
            elif ln.kind == "section":
                owner = ("sec", None)
            else:
                continue
            if prev_owner.get(ln.col) != owner:
                starts[ln.col].append((ln.box.y0, owner[1] if owner[0] == "q" else None, owner[0]))
                prev_owner[ln.col] = owner
        for fig in lay.figures:
            fx0, fy0, fx1, fy1 = fig.rect
            fb = deskew_box(np.array([[fx0, fy0], [fx1, fy0], [fx1, fy1], [fx0, fy1]]) * [lay.w, lay.h], lay.skew,
                            lay.w, lay.h)
            cols = [fig.column] if fig.column is not None else list(starts.keys())
            stretches = []
            for c in cols:
                seq = sorted(starts.get(c, []), key=lambda s: s[0])
                for k, (top, qi, kind) in enumerate(seq):
                    end = seq[k + 1][0] if k + 1 < len(seq) else float(lay.h)
                    stretches.append((top, end, qi, kind))
            best, score = None, 0.0
            if fig.column is None:
                # a figure across the columns belongs to what was being read just before it
                before = [ln for ln in stream if ln.page == lay.page and ln.box.y1 <= fb.y0 + 0.25 * (fb.y1 - fb.y0)
                          and (ln.id in q_of_line or ln.id in zone_ids or ln.kind == "section")]
                if before:
                    last = before[-1]
                    best = (q_of_line[last.id], "q") if last.id in q_of_line else (None, "ans" if last.id in zone_ids
                                                                                   else "sec")
            overlaps = [(min(fb.y1, end) - max(fb.y0, top), qi, kind) for top, end, qi, kind in stretches]
            if best is None:
                for ov, qi, kind in overlaps:
                    if ov > score:
                        best, score = (qi, kind), ov
                # close calls go to the question that points at a figure (「如图」「下图」「图2」)
                close = [(qi, kind) for ov, qi, kind in overlaps if kind == "q" and score > 0 and ov >= 0.5 * score]
                pointing = [c for c in close if _MENTIONS_FIGURE.search(questions[c[0]].text_cache)]
                if len(close) > 1 and len(pointing) == 1:
                    best = pointing[0]
            if best is None:
                above = [s for s in stretches if s[0] <= fb.y0]
                if above:
                    top, end, qi, kind = max(above, key=lambda s: s[0])
                    best = (qi, kind)
            if best is None:
                # above everything in its column: the question still running from the previous column / page
                col_lines = [ln for ln in stream
                             if ln.page == lay.page and (fig.column is None or ln.col == fig.column)]
                first = min(col_lines, key=lambda ln: ln.box.y0) if col_lines else None
                qi = active_at.get(first.id) if first is not None else None
                if qi is None and first is not None:
                    qi = q_of_line.get(first.id)
                best = (qi, "q") if qi is not None else (None, "none")
            qi, kind = best
            if kind == "q" and qi is not None:
                questions[qi].figures.append((lay.page, fig.id))
                continue
            ignored.append(fig.id)
            first_q = next((ln for ln in questions[0].lines if ln.page == lay.page), None) if questions else None
            preamble = not questions or (first_q is not None and kind == "none" and fb.y1 <= first_q.box.y0)
            if kind != "ans" and not preamble:
                page_flags[lay.page].add("figure_unassigned")

    # ---------------------------------------------------------------- questions → plan
    keyed = _key_answers(zone_lines, questions)
    out_q: list[SplitQuestion] = []
    tall_pages: set[int] = set()
    q_pages: list[set[int]] = []
    for qi, q in enumerate(questions):
        own = {x.id for x in q.lines} | {x.id for x in q.answers}
        all_lines = [ln for ln in stream if ln.id in own]
        regions: list[SplitRegion] = []
        groups: list[list[_Line]] = []
        for ln in all_lines:
            if groups and groups[-1][-1].page == ln.page and groups[-1][-1].col == ln.col:
                groups[-1].append(ln)
            else:
                groups.append([ln])
        for g in groups:
            regions.append(SplitRegion(page=g[0].page, rect=_union(ln.rect for ln in g), lines=[ln.id for ln in g]))
        fig_ids = []
        for page, fid in q.figures:
            lay = by_page[page]
            fig = next(f for f in lay.figures if f.id == fid)
            fig_ids.append(fid)
            same = [r for r in regions if r.page == page and (fig.column is None or any(
                line_of[i].col == fig.column for i in r.lines))]
            if same:
                r = same[-1]
                r.rect = _union([r.rect, fig.rect])
            else:
                pos = len([r for r in regions if r.page <= page])
                regions.insert(pos, SplitRegion(page=page, rect=fig.rect, lines=[]))
        text = "\n".join(ln.text for ln in q.lines)
        parts = _parts(q.lines)
        options = _options(q.lines)
        sec = sections[q.section] if q.section is not None else None
        qtype = _qtype(sec.qtype if sec else None, options, text, parts)
        score = classify.question_score(q.lines[0].text)
        if score is None and sec is not None:
            score = sec.score_each
        flags: set = set(q.flags)
        if len(regions) > 1 and len({(ln.page, ln.col) for ln in q.lines}) > 1:
            flags.add("cross_page")
        for r in regions:
            lay = by_page[r.page]
            if len(lay.columns) >= 2 and r.rect[3] - r.rect[1] > 0.6:
                flags.add("tall")
                tall_pages.add(r.page)
        answer = None
        if q.answers:
            answer = SplitAnswer(text="\n".join(ln.text for ln in q.answers), source="inline",
                                 lines=[ln.id for ln in q.answers])
        elif qi in keyed:
            answer = keyed[qi]
        q_pages.append({r.page for r in regions})
        out_q.append(SplitQuestion(
            key=f"q{qi + 1}", label=q.label, section=q.section, qtype=qtype, score=score, text=text,
            regions=regions, figures=fig_ids, parts=parts, options=options,
            answer_lines=[ln.id for ln in q.answers], masks=[], answer=answer, confidence=1.0,
            flags=sorted(flags)))
    for p in tall_pages:
        page_flags[p].add("tall")

    # ---------------------------------------------------------------- confidence
    pages_info: list[PageSplitInfo] = []
    conf_of: dict[int, float] = {}
    for lay in layouts:
        p = lay.page
        acc, miss = page_accepted[p], page_gaps[p]
        coverage = acc / (acc + miss) if acc else 1.0
        mine = [ln for ln in stream if ln.page == p]
        body = [ln for ln in mine if ln.id not in noise and ln.kind not in ("noise", "title", "section", "answer_head")
                and ln.id not in zone_ids]
        unassigned = page_unassigned[p]
        conf = coverage * (1 - unassigned / max(len(body), 1))
        flags = page_flags[p]
        conf *= 0.8 ** page_gap_events[p]
        if "tall" in flags:
            conf *= 0.85
        if "figure_unassigned" in flags:
            conf *= 0.8
        if "mid_column" in flags:
            conf *= 0.85
        if unassigned:
            flags.add("unassigned_lines")
        in_q = any(ln.id in q_of_line for ln in mine)
        if body and not in_q and not any(ln.id in zone_ids for ln in mine) and (p != layouts[0].page
                                                                                 or not questions):
            flags.add("no_questions")
            conf = min(conf, 0.5)
        if not mine and not lay.figures:
            conf = 1.0
        conf_of[p] = round(max(0.0, min(conf, 1.0)), 3)
        pages_info.append(PageSplitInfo(n=p, confidence=conf_of[p], flags=sorted(flags)))
    for q, pages in zip(out_q, q_pages):
        q.confidence = min((conf_of.get(p, 1.0) for p in pages), default=1.0)

    zone_regions: list[SplitRegion] = []
    for ln in zone_lines:
        if zone_regions and zone_regions[-1].page == ln.page and line_of[zone_regions[-1].lines[-1]].col == ln.col:
            r = zone_regions[-1]
            r.rect = _union([r.rect, ln.rect])
            r.lines.append(ln.id)
        else:
            zone_regions.append(SplitRegion(page=ln.page, rect=_union([ln.rect]), lines=[ln.id]))

    return SplitPlan(paper_id=paper_id, rev=rev, author="rule", pages=pages_info, sections=sections,
                     questions=out_q, ignored=ignored, answer_zone=zone_regions)
