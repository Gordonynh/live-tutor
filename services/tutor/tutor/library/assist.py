"""Model-assisted split and tagging (docs/V09-ARCH.md §3.6, §4.4, §6.4; WP9-J).

**Split** (``split@v1``, request role ``split`` → provider role ``vision``): a second pass over pages whose deterministic
split confidence is below ``REVIEW_BELOW``. One request per page: the page image (``pages/<n>.webp`` as is, when it is
small enough) and the line table ``<行号> (x0,y0,x1,y1) <类> <文字>`` of ``layout/<n>.json``. The model may only cite
the line and figure ids it was given and never writes question text. Its answer is checked (``validate``): every id
exists on that page, a line belongs to at most one question (question line, answer line or ignored), a figure to at
most one, every question has a line, the questions follow the reading order, labels are short numbers, a ``continues``
question (the end of the previous page's last question) only comes first and never on the paper's first page, section
headings stay out of questions. An answer that fails, or covers fewer content lines than the deterministic split,
is dropped: the page keeps its split, stays 「待校对」 and gets the ``assist_rejected`` flag (written into the current
revision's plan, no new revision). The pages that pass are merged (``merge``) into a new revision through the store:
``author = model``, ``base_rev`` = the revision the pass started from, rev = ``MAX(rev) + 1``, page confidence
``ASSIST_CONFIDENCE``; then one ``split_edits`` row (``'[]'``), then the revisions beyond ``SPLIT_KEEP`` are pruned
(never the current one).

Entry points: ``run_assist(store, hub, paper_id, pages)`` (the route ``POST …/split/assist``, WP9-I) and
``auto_assist`` / ``assist_hook`` (the import runner, right after the first rule split and before the questions are
cropped). ``model_available(hub)`` says whether the button can be on. At most ``MAX_PAGES`` pages per call and per
import batch; each request is estimated first and refused when today's spend (every scope) plus the estimate passes the
daily cap; the cost is booked to ``spend`` scope ``split`` (ref = paper id).

**Resuming** (V09-FIX2): the automatic pass keeps a marker ``meta('assist_auto:<paper id>')``: ``started`` while it
runs, then its outcome (``adopted`` / ``rejected`` / a refusal reason / ``error``). A paper whose marker is still
``started`` lost its pass to a dying process: the import runner runs it again before cropping when the batch resumes
(also when the process died between the rule split and the pass), and ``resume_pending`` runs it once more for a paper
that is out of ``importing`` (its new revision is then adopted like the button's: changed questions re-cropped). A
finished marker is never run again automatically; the button still can.

**Tagging** (``tag@v1``, request role ``tag`` → ``task``, off by default): ``run_tag(store, hub, question_ids)`` asks
for up to 3 leaf ids of the question's subject tree for questions that have no topic at all; an answer with an id not
in the list (or more than 3) is dropped whole. Tags are written with ``source = model``; topics the teacher removed are
never written. At most ``MAX_TAG`` questions per call; spend scope ``tag`` (ref = paper id). Triggers (V09-FIX2):
``POST /api/library/tag`` (questions or a paper), and ``auto_tag`` after an import stores a paper's questions when the
switch ``meta('model_tag') = 'auto'`` is on (``PATCH /api/library/tag``; off by default, §12.3 Q5), at most
``MAX_TAG`` questions per import batch.

Logs carry paper ids, page numbers, counts and reason codes only, never line or question text.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from contracts.library import (ASSIST_CONFIDENCE, REVIEW_BELOW, SPLIT_KEEP, Cost, PageLayout, PageSplitInfo,
                               SplitAnswer, SplitOption, SplitPart, SplitPlan, SplitQuestion, SplitRegion)

from ..modelport import Image, ModelRequest, Msg
from .spend import Spend, cost_of

log = logging.getLogger("tutor.library")

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
SPLIT_PROMPT, TAG_PROMPT = "split", "tag"
SPLIT_MARKER = "这一步只切题"  # split@v1 (the scripted mock keys on it)
TAG_MARKER = "这一步只打考点标签"  # tag@v1
MAX_PAGES = 30  # pages per call and per import batch (§6.4)
MAX_TAG = 200  # questions per tagging call (§6.4)
MAX_TOPICS = 3
SPLIT_OUT_TOKENS = 1500
TAG_OUT_TOKENS = 200
IMAGE_TOKENS = 1600  # estimate of a page image
IMAGE_MAX_BYTES = 4 * 1024 * 1024  # a bigger page image is not sent (the line table alone)
TIMEOUT_S = 120.0
MODEL_TAG_WEIGHT = 0.8
EST_CHARS_PER_TOKEN = 1.5
BATCH_KEY = "assist_pages:"  # meta: pages sent for an import batch
AUTO_KEY = "assist_auto:"  # meta: the automatic pass of a paper: "started", then its outcome
STARTED = "started"
TAG_SWITCH = "model_tag"  # meta: "auto" = model tagging after each import (off by default)
TAG_BATCH_KEY = "tag_questions:"  # meta: questions sent for tagging in an import batch

SKIP_KINDS = frozenset({"noise", "title", "section", "answer_head"})  # never content (coverage, unassigned → ignored)
_LABEL = re.compile(r"^(?:[0-9A-Za-z]{1,4}|[一二三四五六七八九十]{1,3}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ])$")
_SCORE = re.compile(r"[（(]\s*(\d{1,3}(?:\.\d)?)\s*分\s*[)）]")
_PART = re.compile(r"^[（(]\s*(\d{1,2}|[ⅰⅱⅲⅳⅴ]|i{1,3}|iv|v)\s*[)）]|^([①②③④⑤⑥⑦⑧⑨⑩])")
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}
_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
_BLANK = re.compile(r"_{3,}|＿+|\(\)|（）|\(\s+\)|（\s+）")
_OPT_FULL = {"Ａ": "A", "Ｂ": "B", "Ｃ": "C", "Ｄ": "D"}
_OPT_BEFORE = set(")）]】　 \t")


# ====================================================================== errors


class AssistRefused(Exception):
    """The pass did not run. ``reason``: no_model, no_split (unknown paper, pasted text, not split yet), no_pages
    (none of the pages can be sent: not read, no layout), budget (today's cap reached before the first page),
    split_rev_changed (the split changed while the model was answering), or a provider error code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AssistUnavailable(AssistRefused):
    """No model can serve the request role (``vision`` for the split, ``task`` for tagging): the button is grey."""

    def __init__(self, reason: str = "no_model") -> None:
        super().__init__(reason)


class AssistConflict(AssistRefused):
    """``papers.split_rev`` changed during the pass (a review edit landed): nothing was written (route: 409)."""

    def __init__(self) -> None:
        super().__init__("split_rev_changed")


class Invalid(ValueError):
    """A model answer that fails the checks; ``code`` is safe to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ====================================================================== prompts and model


@cache
def prompt(name: str, version: int | None = None):
    """``split@v1`` / ``tag@v1`` from ``library/prompts/`` (the ``prep.prompts`` file format and checks)."""
    from ..prep.prompts import _parse

    found = {}
    for p in PROMPTS_DIR.glob(f"{name}.v*.md"):
        m = re.match(r"^([a-z]+)\.v(\d+)\.md$", p.name)
        if m and m.group(1) == name:
            found[int(m.group(2))] = p
    if not found:
        raise FileNotFoundError(f"no prompt file {name}.v*.md in {PROMPTS_DIR}")
    v = version if version is not None else max(found)
    p = _parse(found[v])
    if p.name != name or p.version != v:
        raise ValueError(f"{found[v].name}: header says {p.id}")
    return p


def _port(hub: Any, data_dir: Path | None):
    from ..modelport.provider import ProviderModel

    return ProviderModel(hub, cache_dir=(data_dir / "cache" / "model") if data_dir else None)


def model_available(hub: Any, role: str = "split") -> bool:
    """A model serves the request role: ``split`` needs a ``vision`` model (no fallback); ``tag`` a ``task`` one
    (falling back to the lesson writer like every ``task`` request)."""
    if hub is None:
        return False
    return _port(hub, None).resolve(role) is not None


def _price(hub: Any, role: str):
    r = _port(hub, None).resolve(role)
    fn = getattr(hub, "model_price", None)
    if r is None or not callable(fn):
        return None
    try:
        return fn(r.connection.id, r.binding.model)
    except Exception:  # noqa: BLE001 - no price is a valid answer
        return None


def _tokens(chars: int) -> int:
    return int(round(chars / EST_CHARS_PER_TOKEN))


async def _call(port: Any, req: ModelRequest, price) -> tuple[str, Cost]:
    """One request with its cost: the provider's usage, nothing for a cache hit, else estimated from the text."""
    from ..modelport.provider import USAGE

    totals: dict[str, int] = {}
    token = USAGE.set(totals)
    try:
        text = await port.complete(req)
    finally:
        USAGE.reset(token)
    if totals.get("answer_cache_hits") and not totals.get("calls"):
        usage: dict[str, int] = {}
    elif any(totals.get(k) for k in ("input_tokens", "output_tokens")):
        usage = totals
    else:  # a provider that reports nothing (tests, some gateways)
        usage = {"input_tokens": _estimate_in(req), "output_tokens": _tokens(len(text))}
    return text, cost_of(usage, price)


def _estimate_in(req: ModelRequest) -> int:
    chars = len(req.system) + sum(len(m.content) for m in req.messages)
    return _tokens(chars) + IMAGE_TOKENS * sum(len(m.images) for m in req.messages)


def _estimate(req: ModelRequest, price) -> Cost:
    return cost_of({"input_tokens": _estimate_in(req), "output_tokens": req.max_tokens}, price)


def _over_cap(spend: Spend, est: Cost) -> bool:
    cap = spend.daily_cap()
    if cap.unit != est.unit:
        return False
    return spend.day_total(est.unit) + est.amount > cap.amount


def _book(spend: Spend, scope: str, ref: str, cost: Cost) -> None:
    try:
        spend.add(scope, ref, cost)
    except Exception as e:  # noqa: BLE001 - accounting must not lose an answer
        log.warning("library %s spend not booked (%s)", scope, type(e).__name__)


def _json_object(text: str) -> Any:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise Invalid("not_json")
    try:
        return json.loads(t[a:b + 1])
    except ValueError:
        raise Invalid("not_json") from None


# ====================================================================== the page message


def _esc(text: str) -> str:
    return " ".join(text.replace("<", "&lt;").replace(">", "&gt;").split())


def _rect(quad) -> tuple[float, float, float, float]:
    xs, ys = quad[0::2], quad[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def _fmt(r) -> str:
    return ",".join(f"{v:.3f}" for v in r)


def zone_lines(plan: SplitPlan) -> set[str]:
    return {ln for r in plan.answer_zone for ln in r.lines}


def section_lines(plan: SplitPlan) -> set[str]:
    return {s.line for s in plan.sections if s.line}


def sendable(layout: PageLayout, plan: SplitPlan) -> list:
    """The lines of a page the model sees: every line but the 「参考答案」 zone (fixed, never a question's)."""
    zone = zone_lines(plan)
    return [ln for ln in layout.lines if ln.id not in zone]


def page_message(layout: PageLayout, plan: SplitPlan, *, image: bool) -> str:
    rows = [f'<page n="{layout.page}" columns="{len(layout.columns)}" image="{"yes" if image else "no"}">', "<sections>"]
    rows += [f"{s.ord} {_esc(s.label)}" + (f" ({s.line})" if s.line else "") for s in plan.sections]
    rows += ["</sections>", "<lines>"]
    rows += [f"{ln.id} ({_fmt(_rect(ln.quad))}) {ln.kind} {_esc(ln.text)}" for ln in sendable(layout, plan)]
    rows += ["</lines>", "<figures>"]
    rows += [f"{f.id} ({_fmt(f.rect)})" for f in layout.figures]
    rows += ["</figures>", "</page>"]
    return "\n".join(rows)


# ====================================================================== checking an answer


@dataclass
class ModelQ:
    label: str
    section: int | None
    continues: bool
    lines: list[str]
    figures: list[str]
    answers: list[str]


@dataclass
class PageAnswer:
    n: int
    questions: list[ModelQ]
    ignored: list[str]


def _str_list(v: Any) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise Invalid("bad_shape")
    return list(v)


def validate(raw: Any, layout: PageLayout, plan: SplitPlan, *, first_page: bool) -> PageAnswer:
    """The checks of §3.6 on one page's answer (``raw`` is the parsed JSON); ``Invalid(code)`` when one fails."""
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        raise Invalid("bad_shape")
    lines = sendable(layout, plan)
    pos = {ln.id: i for i, ln in enumerate(lines)}
    heads = section_lines(plan)
    figs = {f.id for f in layout.figures}
    sections = {s.ord for s in plan.sections}
    seen: set[str] = set()
    seen_figs: set[str] = set()
    out: list[ModelQ] = []
    last = -1
    for i, q in enumerate(raw["questions"]):
        if not isinstance(q, dict):
            raise Invalid("bad_shape")
        label = q.get("label", "")
        section = q.get("section")
        cont = q.get("continues", False)
        if not isinstance(label, str) or not isinstance(cont, bool):
            raise Invalid("bad_shape")
        if section is not None and (isinstance(section, bool) or not isinstance(section, int)):
            raise Invalid("bad_shape")
        qlines, qfigs, answers = _str_list(q.get("lines")), _str_list(q.get("figures")), _str_list(q.get("answers"))
        label = label.strip().rstrip("．.、")
        if cont and (i > 0 or first_page):
            raise Invalid("bad_continues")
        if not cont and not _LABEL.match(label):
            raise Invalid("bad_label")
        if cont and label and not _LABEL.match(label):
            raise Invalid("bad_label")
        if section is not None and section not in sections:
            raise Invalid("bad_section")
        if not qlines:
            raise Invalid("empty_question")
        for lid in qlines + answers:
            if lid not in pos:
                raise Invalid("unknown_line")
            if lid in seen:
                raise Invalid("line_twice")
            if lid in heads:
                raise Invalid("fixed_line")
            seen.add(lid)
        for fid in qfigs:
            if fid not in figs:
                raise Invalid("unknown_figure")
            if fid in seen_figs:
                raise Invalid("figure_twice")
            seen_figs.add(fid)
        first = min(pos[lid] for lid in qlines)
        if first <= last:
            raise Invalid("order")
        last = first
        out.append(ModelQ(label=label, section=section, continues=cont,
                          lines=sorted(qlines, key=pos.__getitem__), figures=qfigs,
                          answers=sorted(answers, key=pos.__getitem__)))
    ignored = _str_list(raw.get("ignored"))
    for lid in ignored:
        if lid not in pos:
            raise Invalid("unknown_line")
        if lid in seen:
            raise Invalid("line_twice")
        seen.add(lid)
    return PageAnswer(n=layout.page, questions=out, ignored=ignored)


def content_lines(layout: PageLayout, plan: SplitPlan) -> list[str]:
    heads = section_lines(plan)
    return [ln.id for ln in sendable(layout, plan) if ln.kind not in SKIP_KINDS and ln.id not in heads]


def coverage_rule(layout: PageLayout, plan: SplitPlan) -> float:
    """Share of the page's content lines that the current split puts in a question (text or answer)."""
    content = content_lines(layout, plan)
    if not content:
        return 1.0
    owned = {ln for q in plan.questions for r in q.regions for ln in r.lines} | {
        ln for q in plan.questions for ln in q.answer_lines}
    return sum(1 for ln in content if ln in owned) / len(content)


def coverage_model(layout: PageLayout, plan: SplitPlan, ans: PageAnswer) -> float:
    content = content_lines(layout, plan)
    if not content:
        return 1.0
    owned = {ln for q in ans.questions for ln in q.lines + q.answers}
    return sum(1 for ln in content if ln in owned) / len(content)


# ====================================================================== merging


def _page_of(item_id: str) -> int:
    m = re.match(r"^p(\d+)\.", item_id)
    return int(m.group(1)) if m else -1


def _parts(texts: list[str]) -> list[SplitPart]:
    offs, o = [], 0
    for t in texts:
        offs.append(o)
        o += len(t) + 1
    total = o - 1 if texts else 0
    starts: list[tuple[str, int]] = []
    for k, t in enumerate(texts[1:], 1):
        raw = "".join(t.split())
        m = _PART.match(raw)
        if not m:
            continue
        lab = m.group(2) or m.group(1)
        lab = _ROMAN.get(lab, lab)
        idx = _CIRCLED.index(lab) + 1 if lab in _CIRCLED else int(lab) if lab.isdecimal() else (
            "ⅰⅱⅲⅳⅴ".index(lab) + 1 if lab in "ⅰⅱⅲⅳⅴ" else 0)
        if idx == len(starts) + 1:
            starts.append((lab, offs[k]))
    return [SplitPart(label=lab, c0=c0, c1=starts[k + 1][1] - 1 if k + 1 < len(starts) else total)
            for k, (lab, c0) in enumerate(starts)]


def _options(texts: list[str]) -> list[SplitOption]:
    found: list[tuple[str, int, int]] = []  # label, line, start of its text
    want = "A"
    for k, t in enumerate(texts):
        if found and _PART.match("".join(t.split())):
            break
        for i, c in enumerate(t):
            if want > "D":
                break
            c = _OPT_FULL.get(c, c)
            if c != want or i + 1 >= len(t) or t[i + 1] not in ".．、":
                continue
            if i == 0 or (want != "A" and (t[i - 1] in _OPT_BEFORE or ord(t[i - 1]) > 0x2E80)):
                found.append((want, k, i + 2))
                want = chr(ord(want) + 1)
    if len(found) < 2:
        return []
    out = []
    for n, (lab, k, c0) in enumerate(found):
        nxt = found[n + 1] if n + 1 < len(found) else None
        if nxt is not None and nxt[1] == k:
            text = texts[k][c0:nxt[2] - 2]
        else:
            end = nxt[1] if nxt else len(texts)
            text = texts[k][c0:] + "".join(texts[j] for j in range(k + 1, end))
            if nxt is not None:
                text += texts[nxt[1]][:max(nxt[2] - 2, 0)]
        out.append(SplitOption(label=lab, text=text.strip()))
    return out


def _qtype(section_qtype, options, text, parts) -> str:
    if section_qtype is not None:
        return section_qtype
    if len(options) >= 2:
        return "choice"
    if _BLANK.search("".join(text.split())) and not parts:
        return "blank"
    return "answer"


@dataclass
class _Piece:
    """Lines that end up in one question: a model question (``mq``) or what is left of a base question outside the
    assisted pages (``base``)."""

    lines: list[str]
    answers: list[str]
    figures: list[str]
    mq: ModelQ | None = None
    base: SplitQuestion | None = None
    regions: list[SplitRegion] = field(default_factory=list)  # base regions kept (pages outside the pass)


def merge(base: SplitPlan, layouts: dict[int, PageLayout], answers: dict[int, PageAnswer], rev: int) -> SplitPlan:
    """The plan with the pages of ``answers`` re-split as the model said (§3.6); everything else stays."""
    P = set(answers)
    text_of: dict[str, str] = {}
    rect_of: dict[str, tuple[float, float, float, float]] = {}
    col_of: dict[str, int | None] = {}
    pos: dict[str, tuple[int, int]] = {}
    fig_rect: dict[str, tuple[float, float, float, float]] = {}
    fig_col: dict[str, int | None] = {}
    for n in sorted(layouts):
        lay = layouts[n]
        for i, ln in enumerate(lay.lines):
            text_of[ln.id], rect_of[ln.id], col_of[ln.id], pos[ln.id] = ln.text, _rect(ln.quad), ln.column, (n, i)
        for f in lay.figures:
            fig_rect[f.id], fig_col[f.id] = tuple(f.rect), f.column
    # lines of the base plan on pages without a layout keep their region order
    for q in base.questions:
        for r in q.regions:
            for k, ln in enumerate(r.lines):
                pos.setdefault(ln, (r.page, 10 ** 6 + k))

    def key_pos(lid: str) -> tuple[int, int]:
        return pos.get(lid, (_page_of(lid), 10 ** 7))

    pieces: list[_Piece] = []
    base_q_lines: dict[str, list[str]] = {}
    outside_of: dict[str, _Piece] = {}
    for q in base.questions:
        ans = set(q.answer_lines)
        qlines = [ln for r in q.regions for ln in r.lines if ln not in ans]
        base_q_lines[q.key] = qlines
        out_lines = [ln for ln in qlines if _page_of(ln) not in P]
        if out_lines:
            pc = _Piece(lines=out_lines, answers=[ln for ln in q.answer_lines if _page_of(ln) not in P],
                        figures=[f for f in q.figures if _page_of(f) not in P], base=q,
                        regions=[r for r in q.regions if r.page not in P])
            pieces.append(pc)
            outside_of[q.key] = pc
    owner: dict[str, int] = {}  # line → piece index (question lines only)
    for i, pc in enumerate(pieces):
        for ln in pc.lines:
            owner[ln] = i
    model_start = len(pieces)
    for n in sorted(P):
        for mq in answers[n].questions:
            pieces.append(_Piece(lines=list(mq.lines), answers=list(mq.answers), figures=list(mq.figures), mq=mq))
            for ln in mq.lines:
                owner[ln] = len(pieces) - 1

    parent = list(range(len(pieces)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    ordered = sorted(owner, key=key_pos)
    for i in range(model_start, len(pieces)):
        pc = pieces[i]
        if pc.mq is None or not pc.mq.continues:
            continue
        first = key_pos(pc.lines[0])
        before = [ln for ln in ordered if key_pos(ln) < first]
        if before:
            union(owner[before[-1]], i)
    # a base question cut by the pass that goes on after it: its remainder joins the model question that took its
    # last line on the assisted pages
    for q in base.questions:
        rest = outside_of.get(q.key)
        inside = [ln for ln in base_q_lines[q.key] if _page_of(ln) in P]
        if rest is None or not inside:
            continue
        last_in = max(inside, key=key_pos)
        if key_pos(rest.lines[0]) > key_pos(last_in) and last_in in owner and pieces[owner[last_in]].mq is not None:
            union(owner[last_in], owner[rest.lines[0]])

    groups: dict[int, list[int]] = {}
    for i in range(len(pieces)):
        groups.setdefault(find(i), []).append(i)
    group_list = sorted(groups.values(), key=lambda g: min(key_pos(ln) for i in g for ln in pieces[i].lines))

    by_key = {q.key: q for q in base.questions}
    first_line_key = {qlines[0]: k for k, qlines in base_q_lines.items() if qlines}
    sec_by_ord = {s.ord: s for s in base.sections}
    sec_pos = sorted(((key_pos(s.line), s.ord) for s in base.sections if s.line and s.line in pos), key=lambda t: t[0])
    used: set[str] = set()
    taken_lines: set[str] = set()
    questions: list[SplitQuestion] = []
    fresh = 0
    for g in group_list:
        ps = sorted((pieces[i] for i in g), key=lambda pc: key_pos(pc.lines[0]))
        qlines = sorted({ln for pc in ps for ln in pc.lines}, key=key_pos)
        alines = sorted({ln for pc in ps for ln in pc.answers}, key=key_pos)
        figs = sorted({f for pc in ps for f in pc.figures}, key=lambda f: (_page_of(f), f))
        taken_lines.update(qlines, alines)
        # unchanged: exactly one base question's lines, answers and figures
        if len(ps) == 1 and ps[0].base is not None and not any(_page_of(ln) in P for ln in base_q_lines[ps[0].base.key]):
            questions.append(ps[0].base)
            used.add(ps[0].base.key)
            continue
        same = next((q for q in base.questions if base_q_lines[q.key] == qlines and sorted(q.answer_lines, key=key_pos)
                     == alines and sorted(q.figures, key=lambda f: (_page_of(f), f)) == figs and q.key not in used), None)
        touched = any(_page_of(ln) in P for ln in qlines + alines)
        if same is not None:
            questions.append(same.model_copy(update={"confidence": max(same.confidence, ASSIST_CONFIDENCE)})
                             if touched else same)
            used.add(same.key)
            continue
        head = ps[0]
        match = next((pc.base for pc in ps if pc.base is not None), None) or (
            by_key.get(first_line_key.get(qlines[0], "")) if first_line_key.get(qlines[0]) else None)
        if match is not None and match.key in used:
            match = None
        if match is not None:
            key = match.key
        else:
            while True:
                fresh += 1
                key = f"q{rev}m{fresh}"
                if key not in by_key and key not in used:
                    break
        used.add(key)
        if head.base is not None:
            label = head.base.label
        else:
            label = next((pc.mq.label for pc in ps if pc.mq is not None and pc.mq.label), "") or (
                match.label if match is not None else "?")
        section = next((pc.mq.section for pc in ps if pc.mq is not None and pc.mq.section is not None), None)
        if section is None and match is not None:
            section = match.section
        if section is None and sec_pos:
            before = [o for p, o in sec_pos if p < key_pos(qlines[0])]
            section = before[-1] if before else None
        texts = [text_of.get(ln, "") for ln in qlines]
        text = "\n".join(texts)
        parts = _parts(texts)
        options = _options(texts)
        sec = sec_by_ord.get(section) if section is not None else None
        qtype = _qtype(sec.qtype if sec else None, options, text, parts)
        m = _SCORE.search(texts[0]) if texts else None
        score = float(m.group(1)) if m else (sec.score_each if sec else None)
        answer = None
        if alines:
            answer = SplitAnswer(text="\n".join(text_of.get(ln, "") for ln in alines), source="inline", lines=alines)
        elif match is not None and match.answer is not None and match.answer.source == "key_section" \
                and match.label == label:
            answer = match.answer
        regions = _regions(ps, P, qlines + alines, figs, key_pos, rect_of, col_of, fig_rect, fig_col)
        flags = ["cross_page"] if len({r.page for r in regions}) > 1 else []
        questions.append(SplitQuestion(
            key=key, label=label, section=section, qtype=qtype, score=score, text=text, regions=regions, figures=figs,
            parts=parts, options=options, answer_lines=alines, masks=[mk for pc in ps if pc.base is not None
                                                                      for mk in pc.base.masks],
            answer=answer, confidence=ASSIST_CONFIDENCE if touched else min(
                (pc.base.confidence for pc in ps if pc.base is not None), default=ASSIST_CONFIDENCE),
            flags=flags))
    ignored = [ln for ln in base.ignored if _page_of(ln) not in P]
    for n in sorted(P):
        model_ignored = set(answers[n].ignored)
        heads = section_lines(base)
        for ln in sendable(layouts[n], base):
            if ln.id in taken_lines or ln.id in heads:
                continue
            if ln.id in model_ignored or ln.kind not in SKIP_KINDS:
                ignored.append(ln.id)
    ignored = sorted(dict.fromkeys(ignored), key=key_pos)
    pages = [PageSplitInfo(n=p.n, confidence=ASSIST_CONFIDENCE, flags=[f for f in p.flags if f == "failed"])
             if p.n in P else p for p in base.pages]
    return SplitPlan(paper_id=base.paper_id, rev=rev, author="model", pages=pages, sections=base.sections,
                     questions=questions, ignored=ignored, answer_zone=base.answer_zone, base_rev=base.rev)


def _union_rect(rects: Iterable[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    rs = list(rects)
    return (min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs))


def _regions(ps: list[_Piece], P: set[int], lines: list[str], figs: list[str], key_pos, rect_of, col_of, fig_rect,
             fig_col) -> list[SplitRegion]:
    """Regions of a merged question: the base regions kept outside the pass, plus, on the assisted pages, one region
    per run of lines in the same page and column (figures join the run of their page and column)."""
    kept = [r for pc in ps for r in pc.regions]
    runs: list[tuple[int, int | None, list[str]]] = []
    for ln in sorted((ln for ln in lines if _page_of(ln) in P), key=key_pos):
        page, col = _page_of(ln), col_of.get(ln)
        if runs and runs[-1][0] == page and runs[-1][1] == col:
            runs[-1][2].append(ln)
        else:
            runs.append((page, col, [ln]))
    new: list[tuple[int, int | None, list[str], list[tuple[float, float, float, float]]]] = [
        (page, col, ids, [rect_of[i] for i in ids if i in rect_of]) for page, col, ids in runs]
    for f in figs:
        page = _page_of(f)
        if page not in P or f not in fig_rect:
            continue
        hit = next((r for r in new if r[0] == page and (r[1] == fig_col.get(f) or fig_col.get(f) is None
                                                         or r[1] is None)), None)
        if hit is not None:
            hit[3].append(fig_rect[f])
        else:
            new.append((page, fig_col.get(f), [], [fig_rect[f]]))
    out = list(kept)
    for page, _col, ids, rects in new:
        if rects:
            out.append(SplitRegion(page=page, rect=_union_rect(rects), lines=ids))

    def order(r: SplitRegion):
        return (r.page, min((key_pos(ln) for ln in r.lines), default=(r.page, int(r.rect[1] * 10 ** 6))))

    return sorted(out, key=order)


# ====================================================================== store


def _data_dir(store: Any) -> Path:
    return Path(store.db.path).resolve().parent


def load_layout(papers_dir: Path, pid: str, n: int) -> PageLayout | None:
    path = papers_dir / pid / "layout" / f"{n}.json"
    try:
        return PageLayout.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def page_image(papers_dir: Path, pid: str, n: int) -> Image | None:
    """The page image as stored (WebP; the tutor has no image library to re-encode it, and both protocols take WebP).
    ``model_construct``: ``Image.mime`` lists PNG and JPEG only (the chat photos)."""
    path = papers_dir / pid / "pages" / f"{n}.webp"
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not data or len(data) > IMAGE_MAX_BYTES:
        return None
    return Image.model_construct(mime="image/webp", data_b64=base64.b64encode(data).decode("ascii"))


def _next_rev(store: Any, pid: str) -> int:
    with store.db.connect() as conn:
        row = conn.execute("SELECT COALESCE(MAX(rev), 0) AS m FROM split_revisions WHERE paper_id = ?", (pid,)).fetchone()
    return int(row["m"]) + 1


def _save(store: Any, plan: SplitPlan) -> None:
    """The new revision through the store, then its ``split_edits`` row, then prune to ``SPLIT_KEEP``."""
    store.save_split(plan)
    with store.db.connect() as conn:
        conn.execute("INSERT INTO split_edits (paper_id, rev, base_rev, edits_json, created_at) VALUES (?, ?, ?, '[]', ?)",
                     (plan.paper_id, plan.rev, plan.base_rev, time.time()))
        conn.execute("DELETE FROM split_revisions WHERE paper_id = ? AND rev NOT IN (SELECT rev FROM split_revisions "
                     "WHERE paper_id = ? ORDER BY rev DESC LIMIT ?) AND rev != (SELECT split_rev FROM papers WHERE id = ?)",
                     (plan.paper_id, plan.paper_id, SPLIT_KEEP, plan.paper_id))


def _flag_rejected(store: Any, plan: SplitPlan, pages: set[int]) -> SplitPlan:
    """``assist_rejected`` on the current revision's pages (in place: flags only, no new revision)."""
    new = plan.model_copy(update={"pages": [
        p.model_copy(update={"flags": [*p.flags, "assist_rejected"]}) if p.n in pages and "assist_rejected" not in p.flags
        else p for p in plan.pages]})
    with store.db.connect() as conn:
        conn.execute("UPDATE split_revisions SET plan_json = ? WHERE paper_id = ? AND rev = ?",
                     (new.model_dump_json(), plan.paper_id, plan.rev))
    return new


def batch_used(store: Any, batch_id: str) -> int:
    try:
        return int(store.db.meta_get(BATCH_KEY + batch_id) or 0)
    except ValueError:
        return 0


# ====================================================================== the split pass


@dataclass
class _Outcome:
    adopted: dict[int, PageAnswer] = field(default_factory=dict)
    rejected: dict[int, str] = field(default_factory=dict)
    sent: int = 0
    stopped: str | None = None  # budget / a provider error code


async def run_assist(store: Any, hub: Any, paper_id: str, pages: list[int], *, batch_id: str | None = None,
                     papers_dir: Path | None = None, spend: Spend | None = None) -> SplitPlan:
    """Run the model pass (§3.6) on ``pages`` of a paper and return the current plan afterwards: a new revision
    (``author = model``) when at least one page passed, else the current one (rejected pages flagged
    ``assist_rejected``). At most ``MAX_PAGES`` pages (the first ones); pages that are not read or have no layout are
    skipped. ``AssistUnavailable`` without a ``vision`` model (nothing is called), ``AssistRefused`` for the other
    reasons (see there), ``AssistConflict`` when the split changed meanwhile. The caller re-crops / re-stores the
    questions of a new revision (as after a review edit) and recomputes the paper status."""
    if not model_available(hub, "split"):
        raise AssistUnavailable()
    plan = store.split(paper_id)
    paper = store.paper_row(paper_id)
    if plan is None or paper is None or paper.get("source") != "upload":
        raise AssistRefused("no_split")
    data_dir = _data_dir(store)
    papers_dir = Path(papers_dir) if papers_dir is not None else data_dir / "papers"
    done = {p["n"] for p in store.pages(paper_id) if p["status"] == "done"}
    known = {p.n for p in plan.pages if "failed" not in p.flags}
    layouts: dict[int, PageLayout] = {}
    for n in sorted(done):
        lay = load_layout(papers_dir, paper_id, n)
        if lay is not None and lay.page == n:
            layouts[n] = lay
    wanted = [n for n in dict.fromkeys(int(x) for x in pages) if n in layouts and n in known][:MAX_PAGES]
    if not wanted:
        raise AssistRefused("no_pages")
    price = _price(hub, "split")
    spend = spend or Spend(store.db, current_price=lambda: price)
    port = _port(hub, data_dir)
    p = prompt(SPLIT_PROMPT)
    system = p.render()
    first_page = min((pp.n for pp in plan.pages), default=0)
    res = _Outcome()
    for n in wanted:
        img = page_image(papers_dir, paper_id, n)
        msg = page_message(layouts[n], plan, image=img is not None)
        req = ModelRequest(role="split", system=system, messages=[Msg(role="user", content=msg,
                                                                      images=[img] if img else [])],
                           max_tokens=SPLIT_OUT_TOKENS, prompt=p.id, step="split", unit=f"p{n}", timeout_s=TIMEOUT_S)
        if _over_cap(spend, _estimate(req, price)):
            res.stopped = "budget"
            break
        try:
            text, cost = await _call(port, req, price)
        except Exception as e:  # noqa: BLE001 - provider errors stop the pass; what passed so far is kept
            code = getattr(e, "code", None)
            res.stopped = code if isinstance(code, str) else type(e).__name__
            log.info("paper %s page %d: model split pass stopped (%s)", paper_id, n, res.stopped)
            break
        res.sent += 1
        _book(spend, "split", paper_id, cost)
        try:
            ans = validate(_json_object(text), layouts[n], plan, first_page=n == first_page)
            if coverage_model(layouts[n], plan, ans) + 1e-9 < coverage_rule(layouts[n], plan):
                raise Invalid("coverage")
            res.adopted[n] = ans
            log.info("paper %s page %d: model split adopted (%d question(s))", paper_id, n, len(ans.questions))
        except Invalid as e:
            res.rejected[n] = e.code
            log.info("paper %s page %d: model split rejected (%s)", paper_id, n, e.code)
    if batch_id is not None and res.sent:
        store.db.meta_set(BATCH_KEY + batch_id, str(batch_used(store, batch_id) + res.sent))
    if not res.adopted and not res.rejected:
        raise AssistRefused(res.stopped or "no_pages")
    current = store.paper_row(paper_id)
    if current is None or current["split_rev"] != plan.rev:
        raise AssistConflict()
    if not res.adopted:
        return _flag_rejected(store, plan, set(res.rejected))
    new = merge(plan, layouts, res.adopted, _next_rev(store, paper_id))
    if res.rejected:
        new = new.model_copy(update={"pages": [
            pg.model_copy(update={"flags": [*pg.flags, "assist_rejected"]}) if pg.n in res.rejected else pg
            for pg in new.pages]})
    _save(store, new)
    log.info("paper %s: model split revision %d (%d page(s) adopted, %d rejected)", paper_id, new.rev,
             len(res.adopted), len(res.rejected))
    return new


def low_pages(plan: SplitPlan) -> list[int]:
    """Pages the automatic pass would take: below ``REVIEW_BELOW``, not failed, not already rejected once."""
    return [p.n for p in plan.pages
            if p.confidence < REVIEW_BELOW and "failed" not in p.flags and "assist_rejected" not in p.flags]


def auto_state(store: Any, paper_id: str) -> str | None:
    """The marker of the paper's automatic pass: None (never started), ``started`` (running, or the process died in
    it) or the outcome."""
    return store.db.meta_get(AUTO_KEY + paper_id)


async def auto_assist(store: Any, hub: Any, batch_id: str, paper_id: str, **kw: Any) -> SplitPlan | None:
    """The automatic pass of an import (§3.6): the paper's low-confidence pages when a ``vision`` model is
    configured, within the batch's ``MAX_PAGES``. None when nothing ran (no model, no such page, cap, refusal).

    Runs at most once per paper: the marker (``auto_state``) is ``started`` before the first request and the outcome
    after it; a finished marker skips the paper, ``started`` (a pass cut short by a dying process) runs it again.
    Pages the cut-short pass already sent are asked again (the answer cache answers them for nothing)."""
    if not model_available(hub, "split"):
        return None
    state = auto_state(store, paper_id)
    if state not in (None, STARTED):
        return None
    plan = store.split(paper_id)
    room = MAX_PAGES - batch_used(store, batch_id)
    low = low_pages(plan) if plan is not None and plan.author == "rule" else []
    if not low or room <= 0:
        if state == STARTED:  # nothing left to resume (edited meanwhile, no low page, the batch's pages spent)
            store.db.meta_set(AUTO_KEY + paper_id, "not_rule" if plan is None or plan.author != "rule"
                              else ("cap" if low else "no_pages"))
        return None
    if state == STARTED:
        log.info("paper %s: resuming the automatic model split pass", paper_id)
    store.db.meta_set(AUTO_KEY + paper_id, STARTED)
    # a shutdown (CancelledError) or a dying process leaves "started": the next process resumes
    try:
        new = await run_assist(store, hub, paper_id, low[:room], batch_id=batch_id, **kw)
    except AssistRefused as e:
        store.db.meta_set(AUTO_KEY + paper_id, e.reason[:40])
        log.info("paper %s: automatic model split not run (%s)", paper_id, e.reason)
        return None
    except Exception:
        store.db.meta_set(AUTO_KEY + paper_id, "error")
        raise
    store.db.meta_set(AUTO_KEY + paper_id, "adopted" if new.rev != plan.rev else "rejected")
    return new


def _batch_of(store: Any, paper_id: str) -> str:
    with store.db.connect() as conn:
        r = conn.execute("SELECT batch_id FROM import_items WHERE paper_id = ? ORDER BY batch_id LIMIT 1",
                         (paper_id,)).fetchone()
    return r[0] if r is not None else ""


def pending(store: Any) -> list[str]:
    """Papers whose automatic pass is marked ``started`` (cut short)."""
    with store.db.connect() as conn:
        rows = conn.execute("SELECT key FROM meta WHERE key GLOB ? AND value = ? ORDER BY key",
                            (AUTO_KEY + "*", STARTED)).fetchall()
    return [r[0][len(AUTO_KEY):] for r in rows]


async def resume_pending(store: Any, hub: Any,
                         adopt: Callable[[str, SplitPlan | None, SplitPlan], Awaitable[Any]] | None = None
                         ) -> list[str]:
    """Run the cut-short automatic passes of papers that are no longer ``importing`` (the import runner resumes the
    others itself, before cropping), once each, within their batch's page cap and the daily cap; ``adopt(pid, before,
    plan)`` (``Review.adopted``) brings the stored questions in line with a new revision. Without a ``vision`` model
    nothing happens and the markers stay. Returns the papers it ran."""
    if not model_available(hub, "split"):
        return []
    ran = []
    for pid in pending(store):
        row = store.paper_row(pid)
        if row is None:
            store.db.meta_set(AUTO_KEY + pid, "gone")
            continue
        if row["status"] == "importing":
            continue
        before = store.split(pid)
        plan = await auto_assist(store, hub, _batch_of(store, pid), pid)
        ran.append(pid)
        if plan is not None and before is not None and plan.rev != before.rev and adopt is not None:
            try:
                await adopt(pid, before, plan)
            except Exception as e:  # noqa: BLE001 - the revision stays current; the review page shows it
                log.warning("paper %s: adopting the resumed model split failed (%s)", pid, type(e).__name__)
    return ran


class AutoHooks:
    """``ImportRunner.assist`` (set by the app):

    - ``await hook(batch_id, paper_id)``: the automatic pass after the first rule split (or when a batch resumes a
      paper with no stored question yet);
    - ``await hook.resume()``: when the runner idles, ``resume_pending`` (with ``review.adopted`` to re-crop);
    - ``await hook.tag(batch_id, paper_id)``: after a paper's questions are stored, ``auto_tag``."""

    def __init__(self, store: Any, hub: Any, review: Any = None) -> None:
        self.store, self.hub, self.review = store, hub, review

    async def __call__(self, batch_id: str, paper_id: str) -> Any:
        return await auto_assist(self.store, self.hub, batch_id, paper_id)

    async def resume(self) -> list[str]:
        return await resume_pending(self.store, self.hub, getattr(self.review, "adopted", None))

    async def tag(self, batch_id: str, paper_id: str) -> Any:
        return await auto_tag(self.store, self.hub, batch_id, paper_id)


def assist_hook(store: Any, hub: Any, review: Any = None) -> AutoHooks:
    """``ImportRunner.assist``: see ``AutoHooks``."""
    return AutoHooks(store, hub, review)


# ====================================================================== tagging


@dataclass
class TagResult:
    asked: int = 0  # requests sent
    tagged: list[int] = field(default_factory=list)  # question ids that got model tags
    rejected: dict[int, str] = field(default_factory=dict)  # question id → reason code
    skipped: int = 0  # not eligible (has topics, no subject tree, no text)
    stopped: str | None = None  # budget / provider error code


def topic_message(leaves: list[Any], text: str) -> str:
    rows = ["<topics>"]
    for lf in leaves:
        alias = f"（{'、'.join(lf.aliases)}）" if lf.aliases else ""
        rows.append(f"{lf.id} {_esc(lf.name)}{_esc(alias)}")
    rows += ["</topics>", "<question>", text.replace("<", "&lt;").replace(">", "&gt;"), "</question>"]
    return "\n".join(rows)


def parse_topics(text: str, allowed: set[str]) -> list[str]:
    raw = _json_object(text)
    if not isinstance(raw, dict):
        raise Invalid("bad_shape")
    ids = _str_list(raw.get("topics"))
    if len(ids) > MAX_TOPICS:
        raise Invalid("too_many")
    if any(t not in allowed for t in ids):
        raise Invalid("unknown_topic")
    return list(dict.fromkeys(ids))


async def run_tag(store: Any, hub: Any, question_ids: list[int], *, limit: int = MAX_TAG,
                  spend: Spend | None = None) -> TagResult:
    """``tag@v1`` (§4.4) for the questions without any topic (at most ``limit``). ``AssistUnavailable`` without a
    ``task`` model."""
    from . import indexing
    from . import tags as tags_mod

    if not model_available(hub, "tag"):
        raise AssistUnavailable()
    price = _price(hub, "tag")
    spend = spend or Spend(store.db, current_price=lambda: price)
    port = _port(hub, _data_dir(store))
    p = prompt(TAG_PROMPT)
    system = p.render()
    trees = tags_mod.trees()
    res = TagResult()
    ids = list(dict.fromkeys(int(i) for i in question_ids))
    with store.db.connect() as conn:
        rows = {r["id"]: r for r in tags_mod._question_inputs(conn, ids)}
        papers = {r["id"]: r["paper_id"] for r in conn.execute(
            f"SELECT id, paper_id FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
        active = {r[0] for r in conn.execute(
            f"SELECT DISTINCT question_id FROM tags WHERE weight > 0 AND question_id IN ({','.join('?' * len(ids))})",
            ids)} if ids else set()
    for qid in ids:
        row = rows.get(qid)
        subject = tags_mod.subject_of_row(row) if row is not None else None
        tree = trees.get(subject or "")
        if row is None or tree is None or qid in active or not (row["text"] or "").strip():
            res.skipped += 1
            continue
        if res.asked >= limit:
            res.skipped += 1
            continue
        leaves = list(tree.leaves.values())
        text = (row["text"] or "") + ("\n" + row["opts"] if row["opts"] else "")
        req = ModelRequest(role="tag", system=system, messages=[Msg(role="user", content=topic_message(leaves, text))],
                           max_tokens=TAG_OUT_TOKENS, prompt=p.id, step="tag", timeout_s=TIMEOUT_S)
        if _over_cap(spend, _estimate(req, price)):
            res.stopped = "budget"
            break
        try:
            answer, cost = await _call(port, req, price)
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            res.stopped = code if isinstance(code, str) else type(e).__name__
            break
        res.asked += 1
        _book(spend, "tag", papers.get(qid, ""), cost)
        try:
            topics = parse_topics(answer, set(tree.leaves))
        except Invalid as e:
            res.rejected[qid] = e.code
            log.info("question %d: model tags rejected (%s)", qid, e.code)
            continue
        with store.db.connect() as conn:
            removed = tags_mod.removed_ids(conn, qid)
            wrote = 0
            for tid in topics:
                if tid in removed:
                    continue
                conn.execute("INSERT OR REPLACE INTO tags (question_id, topic_id, source, weight) "
                             "VALUES (?, ?, 'model', ?)", (qid, tid, MODEL_TAG_WEIGHT))
                wrote += 1
            if wrote:
                indexing.refresh_fts(conn, [qid])
        if wrote:
            res.tagged.append(qid)
        log.info("question %d: %d model tag(s)", qid, wrote)
    return res


def tag_auto(store: Any) -> bool:
    """The switch of automatic model tagging after imports (off by default)."""
    return store.db.meta_get(TAG_SWITCH) == "auto"


def set_tag_auto(store: Any, on: bool) -> None:
    store.db.meta_set(TAG_SWITCH, "auto" if on else "off")


def untagged(store: Any, paper_id: str) -> list[int]:
    """The paper's questions without any topic in effect, in paper order."""
    with store.db.connect() as conn:
        return [r[0] for r in conn.execute(
            "SELECT q.id FROM questions q WHERE q.paper_id = ? AND NOT EXISTS (SELECT 1 FROM tags t WHERE "
            "t.question_id = q.id AND t.weight > 0) ORDER BY q.ord", (paper_id,))]


async def auto_tag(store: Any, hub: Any, batch_id: str, paper_id: str, **kw: Any) -> TagResult | None:
    """Model tagging after an import stored a paper's questions (§4.4): only with the switch on and a ``task`` model,
    only the questions without any topic, at most ``MAX_TAG`` questions per import batch (``meta('tag_questions:<批
    id>')``), each request under the daily cap. None when nothing was asked."""
    if not tag_auto(store) or not model_available(hub, "tag"):
        return None
    try:
        used = int(store.db.meta_get(TAG_BATCH_KEY + batch_id) or 0)
    except ValueError:
        used = 0
    ids = untagged(store, paper_id)
    if not ids or used >= MAX_TAG:
        return None
    try:
        res = await run_tag(store, hub, ids, limit=MAX_TAG - used, **kw)
    except AssistRefused as e:
        log.info("paper %s: automatic model tagging not run (%s)", paper_id, e.reason)
        return None
    if res.asked:
        store.db.meta_set(TAG_BATCH_KEY + batch_id, str(used + res.asked))
    log.info("paper %s: automatic model tagging asked %d, tagged %d, rejected %d%s", paper_id, res.asked,
             len(res.tagged), len(res.rejected), f" (stopped: {res.stopped})" if res.stopped else "")
    return res


__all__ = ["ASSIST_CONFIDENCE", "AssistConflict", "AssistRefused", "AssistUnavailable", "AutoHooks", "Invalid",
           "MAX_PAGES", "MAX_TAG", "PageAnswer", "TagResult", "assist_hook", "auto_assist", "auto_state", "auto_tag",
           "coverage_model", "coverage_rule", "low_pages", "merge", "model_available", "page_message", "parse_topics",
           "pending", "prompt", "resume_pending", "run_assist", "run_tag", "set_tag_auto", "tag_auto", "topic_message",
           "untagged", "validate"]
