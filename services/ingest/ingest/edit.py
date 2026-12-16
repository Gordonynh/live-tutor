"""Review edits of a split (V09-ARCH §3.7, §9.4; contracts ``SplitEdit`` / ``SplitEditApply``; handoff
docs/handoff/V09-I0.md and V09-I.md): ``apply_edits(plan, edits, layouts, rev)`` → the new ``SplitPlan``.

Edits apply in order, each to the result of the one before. A question's lines are the lines of its regions
(question lines and answer lines alike, ``answer_lines`` marks the latter); everything else follows from that:

* ``merge``: the next question's regions, figures, masks and answer lines follow the first's (a region that continues
  the last one on the same page and column is joined to it); the next question's key is gone.
* ``split``: the lines from ``before`` on (in reading order) and the regions after it make a new question right after,
  with a new key ``<key>s<n>``; a region holding both halves is cut in two, each the box of its own lines; figures go
  to the half whose regions hold their centre.
* ``recrop``: the region gets the rect as given; lines (and figures) of that page whose centre is inside it move to
  the question from another question or from ``ignored`` (an answer line stays an answer line, so no answer reaches a
  question text); the question's lines on that page that no region of it holds any more go to ``ignored``.
* ``mark``: the lines leave whatever held them (a question, ``ignored``, the answer zone) and become question lines /
  answer lines of the question (put in the region of that page holding their centre, else the last region of that
  page and column grows to hold them, else a new region) or go to ``ignored``. A question with answer lines has an
  ``inline`` answer made of all its answer lines.
* ``redact``: a mask on every question with a region on that page that overlaps it; lines at least half inside leave
  their question for ``ignored``.
* ``relabel`` / ``confirm``: the question's label, section or type; the pages' confidence 1.0 and review flags
  cleared (``failed`` kept).

Questions the edits did not touch come out byte-identical (only their confidence follows a ``confirm``), so the tutor
recrops only what changed. Text, parts and options of a touched question are rebuilt from its question lines with the
splitter's own functions. An edit that does not apply raises ``EditError`` with its index; messages carry indices,
keys and line ids only, never text. Nothing here logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts.library import (PageLayout, PageRect, SplitAnswer, SplitConfirm, SplitEdit, SplitMark, SplitMerge,
                               SplitPlan, SplitQuestion, SplitRecrop, SplitRedact, SplitRegion, SplitRelabel,
                               SplitSplit)

from . import classify
from .split import _options, _parts, _qtype, _stream, _union

Rect = tuple[float, float, float, float]
HALF = 0.5  # share of a line's box inside a redaction that takes it out of the question text


class EditError(ValueError):
    """Edit ``index`` (from 0) does not apply to the plan; ``detail`` names keys / line ids only."""

    def __init__(self, index: int, detail: str) -> None:
        super().__init__(f"edit {index}: {detail}")
        self.index, self.detail = index, detail


@dataclass
class _Info:
    page: int
    rect: Rect
    column: int | None
    order: int

    @property
    def centre(self) -> tuple[float, float]:
        return (self.rect[0] + self.rect[2]) / 2, (self.rect[1] + self.rect[3]) / 2


@dataclass
class _Reg:
    page: int
    rect: Rect
    lines: list[str]


@dataclass
class _Q:
    key: str
    label: str
    section: int | None
    qtype: str
    score: float | None
    regions: list[_Reg]
    figures: list[str]
    answer_lines: list[str]
    masks: list[PageRect]
    answer: SplitAnswer | None
    confidence: float
    flags: list[str]
    orig: SplitQuestion | None
    dirty: bool = False  # lines, regions, figures, masks or answer lines changed: text and the rest are rebuilt
    meta: bool = False  # label, section or type changed
    lost: set = field(default_factory=set)  # regions (by id) that lost lines in the current edit

    def owned(self) -> list[str]:
        return [i for r in self.regions for i in r.lines]


def _rect_of(quad) -> Rect:
    xs, ys = quad[0::2], quad[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(pt: tuple[float, float], r: Rect) -> bool:
    return r[0] <= pt[0] <= r[2] and r[1] <= pt[1] <= r[3]


def _overlap(a: Rect, b: Rect) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _area(r: Rect) -> float:
    return max(r[2] - r[0], 0.0) * max(r[3] - r[1], 0.0)


class _Doc:
    """The plan being edited, with the geometry of its pages."""

    def __init__(self, plan: SplitPlan, layouts: list[PageLayout]) -> None:
        self.plan = plan
        self.layouts = {lay.page: lay for lay in layouts}
        self.pages = {p.n for p in plan.pages}
        self.info: dict[str, _Info] = {}
        self.figs: dict[str, _Info] = {}
        k = 0
        for lay in sorted(layouts, key=lambda lay: lay.page):
            for ln in lay.lines:
                self.info[ln.id] = _Info(lay.page, _rect_of(ln.quad), ln.column, k)
                k += 1
            for f in lay.figures:
                self.figs[f.id] = _Info(lay.page, tuple(f.rect), f.column, k)
        self.text = {ln.id: ln.text for lay in layouts for ln in lay.lines}
        self.lines = {ln.id: ln for ln in _stream(sorted(layouts, key=lambda lay: lay.page))}
        self.base_keys = {q.key for q in plan.questions}
        self.qs: list[_Q] = [
            _Q(q.key, q.label, q.section, q.qtype, q.score, [_Reg(r.page, tuple(r.rect), list(r.lines)) for r in q.regions],
               list(q.figures), list(q.answer_lines), list(q.masks), q.answer, q.confidence, list(q.flags), q)
            for q in plan.questions]
        self.ignored: list[str] = list(plan.ignored)
        self.zone: list[_Reg] = [_Reg(r.page, tuple(r.rect), list(r.lines)) for r in plan.answer_zone]
        self.zone_dirty = False
        self.page_info = {p.n: p.model_copy(deep=True) for p in plan.pages}
        self.sections = {s.ord for s in plan.sections}
        self.made = 0

    # ---------------------------------------------------------------- lookups

    def index(self, i: int, key: str) -> int:
        for k, q in enumerate(self.qs):
            if q.key == key:
                return k
        raise EditError(i, f"no question {key}")

    def line(self, i: int, lid: str) -> _Info:
        info = self.info.get(lid)
        if info is None or info.page not in self.pages:
            raise EditError(i, f"no line {lid}")
        return info

    def page(self, i: int, n: int) -> PageLayout:
        if n not in self.pages or n not in self.layouts:
            raise EditError(i, f"no page {n}")
        return self.layouts[n]

    def new_key(self, base: str) -> str:
        taken = self.base_keys | {q.key for q in self.qs}
        if len(base) > 34:
            base = "q"
        n = 1
        while f"{base}s{n}" in taken:
            n += 1
        return f"{base}s{n}"

    def sort_lines(self, ids: list[str]) -> list[str]:
        return sorted(dict.fromkeys(ids), key=lambda i: self.info[i].order if i in self.info else 1 << 30)

    def fig_centre_in(self, q: _Q, reg: _Reg) -> bool:
        return any(f in self.figs and self.figs[f].page == reg.page and _inside(self.figs[f].centre, reg.rect)
                   for f in q.figures)

    # ---------------------------------------------------------------- moving lines

    def take(self, lid: str) -> tuple[bool, bool]:
        """Remove ``lid`` from wherever it is; ``(was in a question, was an answer line)``."""
        held = answer = False
        for q in self.qs:
            for reg in q.regions:
                if lid in reg.lines:
                    reg.lines.remove(lid)
                    q.lost.add(id(reg))
                    q.dirty = held = True
            if lid in q.answer_lines:
                q.answer_lines.remove(lid)
                answer = True
        if lid in self.ignored:
            self.ignored.remove(lid)
        for reg in self.zone:
            if lid in reg.lines:
                reg.lines.remove(lid)
                self.zone_dirty = True
        self.zone = [r for r in self.zone if r.lines]
        return held, answer

    def put(self, q: _Q, lid: str, answer: bool) -> None:
        info = self.info[lid]
        target = next((r for r in q.regions if r.page == info.page and _inside(info.centre, r.rect)), None)
        if target is None:
            same = [r for r in q.regions if r.page == info.page and r.lines
                    and any(self.info[x].column == info.column for x in r.lines if x in self.info)]
            if same:
                target = same[-1]
                target.rect = _union([target.rect, info.rect])
        if target is None:
            target = _Reg(info.page, _union([info.rect]), [])
            self.insert_region(q, target, info.order)
        target.lines = self.sort_lines(target.lines + [lid])
        if answer:
            q.answer_lines = self.sort_lines(q.answer_lines + [lid])
        q.dirty = True

    def insert_region(self, q: _Q, reg: _Reg, order: int | None = None) -> None:
        """Put ``reg`` among ``q``'s regions in reading order (by page, then by its first line)."""
        def key(r: _Reg) -> tuple[int, int]:
            first = min((self.info[i].order for i in r.lines if i in self.info), default=None)
            return r.page, first if first is not None else (1 << 30)

        mine = (reg.page, order if order is not None else (1 << 30))
        at = len(q.regions)
        for k, r in enumerate(q.regions):
            if key(r) > mine:
                at = k
                break
        q.regions.insert(at, reg)

    def drop_emptied(self) -> None:
        """Regions that lost their last line in this edit and hold no figure of their question go."""
        for q in self.qs:
            if q.lost:
                q.regions = [r for r in q.regions if r.lines or id(r) not in q.lost or self.fig_centre_in(q, r)]
                q.lost = set()

    def check_nonempty(self, i: int) -> None:
        for q in self.qs:
            if q.dirty and not [x for x in q.owned() if x not in q.answer_lines] and not q.figures:
                raise EditError(i, f"question {q.key} would have no question lines")

    # ---------------------------------------------------------------- the edits

    def merge(self, i: int, e: SplitMerge) -> None:
        a, b = self.index(i, e.question), self.index(i, e.next)
        if b != a + 1:
            raise EditError(i, f"{e.next} is not the question right after {e.question}")
        qa, qb = self.qs[a], self.qs[b]
        regs = list(qb.regions)
        if qa.regions and regs and qa.regions[-1].lines and regs[0].lines and qa.regions[-1].page == regs[0].page:
            last, first = qa.regions[-1], regs[0]
            cols = {self.info[x].column for x in last.lines + first.lines if x in self.info}
            if len(cols) <= 1:
                last.rect = _union([last.rect, first.rect])
                last.lines = self.sort_lines(last.lines + first.lines)
                regs = regs[1:]
        qa.regions += regs
        qa.figures += [f for f in qb.figures if f not in qa.figures]
        qa.answer_lines = self.sort_lines(qa.answer_lines + qb.answer_lines)
        qa.masks += [m for m in qb.masks if m not in qa.masks]
        if qa.answer is None:
            qa.answer = qb.answer
        elif qb.answer is not None and qa.answer.source == "key_section" and qb.answer.source == "key_section":
            qa.answer = SplitAnswer(text=qa.answer.text + "\n" + qb.answer.text, source="key_section",
                                    lines=list(dict.fromkeys(qa.answer.lines + qb.answer.lines)))
        qa.flags = sorted(set(qa.flags) | set(qb.flags))
        qa.dirty = True
        del self.qs[b]

    def split(self, i: int, e: SplitSplit) -> None:
        a = self.index(i, e.question)
        q = self.qs[a]
        if e.before not in self.info:
            raise EditError(i, f"no line {e.before}")
        owned = self.sort_lines(q.owned())
        if e.before not in owned or e.before in q.answer_lines:
            raise EditError(i, f"{e.before} is not a question line of {q.key}")
        cut = self.info[e.before].order
        first_q = [x for x in owned if x not in q.answer_lines]
        if first_q[0] == e.before:
            raise EditError(i, f"{e.before} is the first line of {q.key}")
        rb = next(k for k, r in enumerate(q.regions) if e.before in r.lines)
        before_top = self.info[e.before].rect[1]
        ra: list[_Reg] = []
        rbs: list[_Reg] = []
        for k, r in enumerate(q.regions):
            if k < rb:
                ra.append(r)
            elif k > rb:
                rbs.append(r)
            else:
                la = [x for x in r.lines if self.info[x].order < cut]
                lb = [x for x in r.lines if self.info[x].order >= cut]
                if la:
                    ra.append(_Reg(r.page, _union(self.info[x].rect for x in la), la))
                rbs.append(_Reg(r.page, _union(self.info[x].rect for x in lb), lb))
        fa: list[str] = []
        fb: list[str] = []
        rb_page = q.regions[rb].page
        for f in q.figures:
            fi = self.figs.get(f)
            if fi is None:
                fa.append(f)
                continue
            in_a = any(r.page == fi.page and _inside(fi.centre, r.rect) for r in ra)
            in_b = any(r.page == fi.page and _inside(fi.centre, r.rect) for r in rbs)
            if in_b and not in_a:
                fb.append(f)
            elif in_a:
                fa.append(f)
            elif fi.page == rb_page and _inside(fi.centre, q.regions[rb].rect):
                # the figure was in the region that was cut: it goes with the half it sits in, and that half grows
                half = rbs[0] if fi.centre[1] >= before_top else (ra[-1] if ra and ra[-1].page == rb_page else rbs[0])
                half.rect = _union([half.rect, fi.rect])
                (fb if half is rbs[0] else fa).append(f)
            elif fi.page > rb_page:
                fb.append(f)
            else:
                fa.append(f)
        lines_b = {x for r in rbs for x in r.lines}
        label = e.label
        if label is None:
            num = classify.qstart_number(self.text.get(e.before, ""))
            label = str(num) if num is not None else self.next_label(q.label)
        sec = q.section
        new = _Q(self.new_key(q.key), label, sec, q.qtype, None, rbs, fb, [x for x in q.answer_lines if x in lines_b],
                 [m for m in q.masks if any(r.page == m.page and _overlap(r.rect, m.rect) for r in rbs)],
                 None, q.confidence, [f for f in q.flags if f != "cross_page"], None, dirty=True)
        q.regions, q.figures = ra, fa
        q.answer_lines = [x for x in q.answer_lines if x not in lines_b]
        q.masks = [m for m in q.masks if any(r.page == m.page and _overlap(r.rect, m.rect) for r in ra)]
        q.dirty = True
        b_lines = [self.lines[x] for x in self.sort_lines([x for x in new.owned() if x not in new.answer_lines])
                   if x in self.lines]
        text = "\n".join(ln.text for ln in b_lines)
        sec_obj = next((s for s in self.plan.sections if s.ord == sec), None)
        new.qtype = _qtype(sec_obj.qtype if sec_obj else None, _options(b_lines), text, _parts(b_lines))
        new.score = classify.question_score(b_lines[0].text) if b_lines else None
        if new.score is None and sec_obj is not None:
            new.score = sec_obj.score_each
        self.qs.insert(a + 1, new)

    def next_label(self, label: str) -> str:
        used = {q.label for q in self.qs}
        n = int(label) + 1 if label.isdigit() else max((int(q.label) for q in self.qs if q.label.isdigit()),
                                                       default=0) + 1
        while str(n) in used:
            n += 1
        return str(n)

    def recrop(self, i: int, e: SplitRecrop) -> None:
        q = self.qs[self.index(i, e.question)]
        self.page(i, e.page)
        if e.region is not None:
            if e.region >= len(q.regions):
                raise EditError(i, f"{q.key} has no region {e.region}")
            reg = q.regions[e.region]
            if reg.page != e.page:
                raise EditError(i, f"region {e.region} of {q.key} is not on page {e.page}")
            reg.rect = tuple(e.rect)
        else:
            reg = _Reg(e.page, tuple(e.rect), [])
            top = [inf.order for lid, inf in self.info.items() if inf.page == e.page and _inside(inf.centre, reg.rect)]
            self.insert_region(q, reg, min(top) if top else None)
        q.dirty = True
        mine = set(q.owned())
        lay = self.layouts[e.page]
        for ln in lay.lines:
            info = self.info[ln.id]
            if ln.id in mine or not _inside(info.centre, reg.rect):
                continue
            in_other = any(ln.id in o.owned() for o in self.qs if o is not q)
            if not in_other and ln.id not in self.ignored:
                continue  # headings, running heads, the answer zone stay where they are
            _, was_answer = self.take(ln.id)
            reg.lines.append(ln.id)
            if was_answer:
                q.answer_lines.append(ln.id)
        # every line of the question on this page goes to the first of its regions there that holds its centre
        page_regs = [r for r in q.regions if r.page == e.page]
        held = [x for r in page_regs for x in r.lines]
        for r in page_regs:
            r.lines = []
        for lid in self.sort_lines(held):
            target = next((r for r in page_regs if _inside(self.info[lid].centre, r.rect)), None)
            if target is None:
                if lid in q.answer_lines:
                    q.answer_lines.remove(lid)
                self.ignored.append(lid)
            else:
                target.lines.append(lid)
        q.regions = [r for r in q.regions if r is reg or r.page != e.page or r.lines or self.fig_centre_in(q, r)]
        q.answer_lines = self.sort_lines(q.answer_lines)
        for f in lay.figures:
            fi = self.figs[f.id]
            inside = any(_inside(fi.centre, r.rect) for r in page_regs)
            if inside and f.id not in q.figures:
                for o in self.qs:
                    if f.id in o.figures:
                        o.figures.remove(f.id)
                        o.dirty = True
                if f.id in self.ignored:
                    self.ignored.remove(f.id)
                q.figures.append(f.id)
            elif not inside and f.id in q.figures:
                q.figures.remove(f.id)
                self.ignored.append(f.id)
        q.figures = sorted(dict.fromkeys(q.figures), key=lambda f: self.figs[f].order if f in self.figs else 1 << 30)
        q.lost.discard(id(reg))

    def mark(self, i: int, e: SplitMark) -> None:
        q = self.qs[self.index(i, e.question)] if e.question is not None else None
        for lid in e.lines:
            self.line(i, lid)
        for lid in dict.fromkeys(e.lines):
            self.take(lid)
            if q is None:
                self.ignored.append(lid)
            else:
                self.put(q, lid, e.to == "answer")

    def redact(self, i: int, e: SplitRedact) -> None:
        lay = self.page(i, e.page)
        rect = tuple(e.rect)
        mask = PageRect(page=e.page, rect=rect)
        for q in self.qs:
            if any(r.page == e.page and _overlap(r.rect, rect) > 0 for r in q.regions) and mask not in q.masks:
                q.masks.append(mask)
                q.dirty = True
        for ln in lay.lines:
            info = self.info[ln.id]
            area = _area(info.rect)
            if area <= 0 or _overlap(info.rect, rect) < HALF * area:
                continue
            if any(ln.id in q.owned() for q in self.qs):
                self.take(ln.id)
                self.ignored.append(ln.id)

    def relabel(self, i: int, e: SplitRelabel) -> None:
        q = self.qs[self.index(i, e.question)]
        given = e.model_fields_set - {"op", "question"}
        if "section" in given and e.section is not None and e.section not in self.sections:
            raise EditError(i, f"no section {e.section}")
        if "label" in given:
            q.label = e.label  # type: ignore[assignment]
        if "section" in given:
            q.section = e.section
        if "qtype" in given:
            q.qtype = e.qtype  # type: ignore[assignment]
        q.meta = True

    def confirm(self, i: int, e: SplitConfirm) -> None:
        for n in e.pages:
            if n not in self.page_info:
                raise EditError(i, f"no page {n}")
        for n in e.pages:
            p = self.page_info[n]
            p.confidence = 1.0
            p.flags = [f for f in p.flags if f == "failed"]

    # ---------------------------------------------------------------- result

    def question(self, q: _Q) -> SplitQuestion:
        pages = {r.page for r in q.regions}
        conf = min((self.page_info[p].confidence for p in pages if p in self.page_info), default=q.confidence)
        if q.orig is not None and not q.dirty:
            update: dict = {}
            if q.meta:
                update.update(label=q.label, section=q.section, qtype=q.qtype)
            if conf != q.orig.confidence:
                update["confidence"] = conf
            return q.orig.model_copy(update=update) if update else q.orig
        regions = [SplitRegion(page=r.page, rect=r.rect, lines=self.sort_lines(r.lines)) for r in q.regions]
        answer_set = set(q.answer_lines)
        qlines = [self.lines[x] for x in self.sort_lines([x for r in q.regions for x in r.lines if x not in answer_set])
                  if x in self.lines]
        text = "\n".join(ln.text for ln in qlines)
        answer_lines = self.sort_lines(q.answer_lines)
        if answer_lines:
            answer = SplitAnswer(text="\n".join(self.text.get(x, "") for x in answer_lines), source="inline",
                                 lines=answer_lines)
        else:
            answer = q.answer if q.answer is not None and q.answer.source == "key_section" else None
        flags = set(q.flags) - {"cross_page"}
        if len(regions) > 1 and len({(ln.page, ln.col) for ln in qlines}) > 1:
            flags.add("cross_page")
        return SplitQuestion(key=q.key, label=q.label, section=q.section, qtype=q.qtype, score=q.score, text=text,
                             regions=regions, figures=list(q.figures), parts=_parts(qlines), options=_options(qlines),
                             answer_lines=answer_lines, masks=list(q.masks), answer=answer, confidence=conf,
                             flags=sorted(flags))


def apply_edits(plan: SplitPlan, edits: list[SplitEdit], layouts: list[PageLayout], rev: int | None = None
                ) -> SplitPlan:
    """The plan after ``edits`` (see the module docstring). ``layouts``: the pages of the plan (``layout/<n>.json``).
    Raises ``EditError`` for the first edit that does not apply."""
    doc = _Doc(plan, layouts)
    for i, e in enumerate(edits):
        getattr(doc, e.op)(i, e)
        doc.drop_emptied()
        doc.check_nonempty(i)
    keys = [q.key for q in doc.qs]
    if len(set(keys)) != len(keys):  # cannot happen through the edits; a broken base plan
        raise EditError(len(edits) - 1, "duplicate question keys")
    ignored = list(dict.fromkeys(doc.ignored))
    zone = plan.answer_zone if not doc.zone_dirty else [
        SplitRegion(page=r.page, rect=r.rect, lines=doc.sort_lines(r.lines)) for r in doc.zone]
    return SplitPlan(paper_id=plan.paper_id, rev=rev if rev is not None else plan.rev + 1, author="user",
                     pages=[doc.page_info[p.n] for p in plan.pages], sections=plan.sections,
                     questions=[doc.question(q) for q in doc.qs], ignored=ignored, answer_zone=zone,
                     base_rev=plan.rev)


def edit_paper(ps, pid: str, body) -> SplitPlan:
    """``POST /papers/{pid}/edit`` (``SplitEditApply``): load the layouts of the plan's pages and apply the edits.
    ``split.json`` is left as the rule split wrote it: the tutor keeps the revisions (``library.db``), and undo moves
    between them without asking ingest."""
    from .paper import PaperError, load_layout

    try:
        ps.dir(pid)
    except KeyError:
        raise PaperError(404, "paper_not_found") from None
    if body.plan.paper_id != pid:
        raise PaperError(422, "paper_mismatch")
    layouts = [load_layout(ps, pid, p.n) for p in body.plan.pages if ps.layout(pid, p.n).is_file()]
    return apply_edits(body.plan, body.edits, layouts, body.rev)
