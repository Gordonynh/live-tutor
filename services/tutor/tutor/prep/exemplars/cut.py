"""Cutting an exemplar lesson into a prompt block, and rendering the block (docs/V12-ARCH.md §5, §6.2; WP12-4).

Three cuts, all deterministic, all counted in ``len(str)`` characters:

* ``cut_stanza`` (stanza / qa shared prefix, ≤ ``STANZA_BUDGET``): the problem (≤ 200 characters, then 「…」), the
  header and fig blocks, then the stanzas in order, whole, skipping a stanza with a 未核验 block or a prompt marker,
  until the next one does not fit; then at most ``MAX_QA`` non-reserved qa branches that still fit. Fewer than
  ``MIN_STANZAS`` stanzas: not used (None). The stanza count is exactly ``eligible.kept_stanzas`` (the index's
  ``too_long`` check), so a lesson the index keeps is never cut to less than two stanzas.
* ``cut_fig`` (fig request, ≤ ``FIG_BUDGET``): the problem, the header and whole fig blocks (``prompts.example`` with
  ``figs_only``, rewritten here; the private ``_cut_figs`` is not called).
* ``cut_outline`` (scheme request, ≤ ``OUTLINE_BUDGET`` for the whole block): the problem and one line per stanza,
  ``stanza b2 思路：<brief>`` (with the scheme's role when a ``scheme.json`` is given).

The budget counts the problem plus the excerpt (``Cut.chars``), not the fixed wrapping of the block. Comment lines are
gone (``features.parse_script``); anchors, tags and names stay as written. A cut never holds a ``prompts.MARKERS``
value (the scripted mock models classify requests by them), and ``render`` checks the whole block again.

``CUT`` names this way of cutting; it is part of the lesson cache key of a lesson that used exemplars (§7.1). Change
anything here that changes a block's text (the lead sentences included) and bump it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..prompts import MARKERS, prompt
from .eligible import MIN_STANZAS, STANZA_BUDGET, cut_problem
from .features import _FIG, _tidy, parse_script

CUT = "c1"
PROMPT = "exemplar"
FIG_BUDGET = 1200
OUTLINE_BUDGET = 600
MAX_QA = 2
MIN_OUTLINE = 2  # outline lines a lesson must give to be shown
SEP = "\n\n"  # between the parts of an excerpt; counted as 2 characters per part, like eligible.kept_stanzas
STEPS = ("fig", "outline", "stanza")  # the order of picks in the cache key (§7.1)
BUDGETS = {"fig": FIG_BUDGET, "outline": OUTLINE_BUDGET, "stanza": STANZA_BUDGET}
# The block's first sentence, chosen by step (§6.2). Part of the request text: changing one changes CUT.
LEAD = {"stanza": "下面是同类题的模型层和讲稿。", "fig": "下面是同类题的模型层。", "outline": "下面是同类题的分段。"}

_BRIEF = re.compile(r"^brief\s+(.*)$")


@dataclass(frozen=True)
class Cut:
    """One exemplar lesson cut for one step: ``problem`` (cut to ``PROBLEM_CHARS``) and ``script`` (the excerpt).
    ``stanzas`` / ``qas``: the ids kept (stanza cut only)."""

    step: str
    problem: str
    script: str
    stanzas: tuple[str, ...] = ()
    qas: tuple[str, ...] = ()

    @property
    def chars(self) -> int:
        return len(self.problem) + len(self.script)


def has_marker(text: str) -> bool:
    """True when ``text`` holds a fixed phrase of some prompt (``prompts.MARKERS``)."""
    return any(m in (text or "") for m in MARKERS.values())


def cut_stanza(script: str, problem: str, vet: Mapping[str, bool] | None = None,
               budget: int = STANZA_BUDGET) -> Cut | None:
    """The stanza block's cut (§5). ``vet``: stanza id → True when clean (``ExemplarSource.vet``); a stanza marked
    False is skipped. None when fewer than ``MIN_STANZAS`` stanzas fit, or the problem / header holds a marker."""
    p = cut_problem(problem)
    parsed = parse_script(script)
    if has_marker(p) or has_marker(parsed.front):
        return None
    vet = vet or {}
    used = len(p) + len(parsed.front)
    stanzas = []
    for sec in parsed.sections:  # the same walk as eligible.kept_stanzas
        if sec.kind != "stanza" or vet.get(sec.id) is False or has_marker(sec.text):
            continue
        if used + len(SEP) + len(sec.text) > budget:
            break
        used += len(SEP) + len(sec.text)
        stanzas.append(sec)
    if len(stanzas) < MIN_STANZAS:
        return None
    qas = []
    for sec in parsed.sections:
        if len(qas) >= MAX_QA:
            break
        if sec.kind != "qa" or sec.id.startswith("_") or has_marker(sec.text):
            continue  # _fallback / _filler are reserved
        if used + len(SEP) + len(sec.text) > budget:
            continue
        used += len(SEP) + len(sec.text)
        qas.append(sec)
    parts = [t for t in (parsed.front, *(s.text for s in stanzas), *(q.text for q in qas)) if t]
    return Cut("stanza", p, SEP.join(parts), tuple(s.id for s in stanzas), tuple(q.id for q in qas))


def front_parts(front: str) -> tuple[str, list[str]]:
    """The header lines (``lesson``, ``use``, ``tier``, ``aim``…) and each fig block of a script's front part."""
    head: list[str] = []
    figs: list[list[str]] = []
    current = head
    for ln in front.splitlines():
        if _FIG.match(ln):
            figs.append([ln])
            current = figs[-1]
        elif ln.strip() and not ln[:1].isspace():  # a header line ends a fig block
            head.append(ln)
            current = head
        else:
            current.append(ln)
    return _tidy(head), [_tidy(f) for f in figs]


def cut_fig(script: str, problem: str, budget: int = FIG_BUDGET) -> Cut | None:
    """The fig block's cut (§5): problem, header, then whole fig blocks in order while they fit. None when not even
    the first fig block fits, or a marker would be shown."""
    p = cut_problem(problem)
    head, figs = front_parts(parse_script(script).front)
    if has_marker(p) or has_marker(head):
        return None
    used = len(p) + len(head)
    kept = []
    for fig in figs:
        if has_marker(fig) or used + len(SEP) + len(fig) > budget:
            break
        used += len(SEP) + len(fig)
        kept.append(fig)
    if not kept:
        return None
    return Cut("fig", p, SEP.join(t for t in (head, *kept) if t))


def scheme_roles(scheme: Any) -> dict[str, str]:
    """Part id → kind (read / idea / solve / verify / recap) of a ``LessonScheme`` (model or dict); {} for None."""
    dump = getattr(scheme, "model_dump", None)
    data = dump(mode="json") if callable(dump) else scheme
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for part in data.get("parts") or []:
            if isinstance(part, dict) and part.get("id") and part.get("kind"):
                out[str(part["id"])] = str(part["kind"])
    return out


def outline_lines(script: str, scheme: Any = None) -> list[str]:
    """One line per stanza: ``stanza b2 思路：<brief>`` (``stanza b2 思路 [idea]：…`` with the scheme's role)."""
    roles = scheme_roles(scheme)
    out = []
    for sec in parse_script(script).sections:
        if sec.kind != "stanza":
            continue
        line = f"stanza {sec.id} {sec.title}".rstrip()
        if sec.id in roles:
            line += f" [{roles[sec.id]}]"
        brief = next((m.group(1).strip() for ln in sec.text.splitlines()[1:] if (m := _BRIEF.match(ln.strip()))), "")
        out.append(f"{line}：{brief}" if brief else line)
    return out


def cut_outline(script: str, problem: str, scheme: Any = None, budget: int = OUTLINE_BUDGET) -> Cut | None:
    """The outline block's cut (§5): problem and the stanza lines in order while they fit (one newline each). None
    when fewer than ``MIN_OUTLINE`` lines fit, or a marker would be shown."""
    p = cut_problem(problem)
    if has_marker(p):
        return None
    used = len(p)
    kept = []
    for line in outline_lines(script, scheme):
        if has_marker(line):
            continue
        if used + 1 + len(line) > budget:
            break
        used += 1 + len(line)
        kept.append(line)
    if len(kept) < MIN_OUTLINE:
        return None
    return Cut("outline", p, "\n".join(kept))


def cut(step: str, script: str, problem: str, *, vet: Mapping[str, bool] | None = None, scheme: Any = None,
        budget: int | None = None) -> Cut | None:
    """The cut of ``step`` (``fig`` / ``outline`` / ``stanza``) with its budget (default ``BUDGETS[step]``)."""
    if step not in BUDGETS:
        raise ValueError(f"unknown exemplar step {step!r}")
    b = BUDGETS[step] if budget is None else budget
    if step == "stanza":
        return cut_stanza(script, problem, vet, b)
    if step == "fig":
        return cut_fig(script, problem, b)
    return cut_outline(script, problem, scheme, b)


def render(cuts: Sequence[Cut]) -> str:
    """The ``<exemplars>…</exemplars>`` block (``exemplar.v1.md``) for the cuts of one step, without a trailing
    newline; "" for none. The caller puts it where §6.3 says (the stanza / qa shared prefix: block + ``"\\n\\n"``)."""
    if not cuts:
        return ""
    steps = {c.step for c in cuts}
    if len(steps) != 1:
        raise ValueError(f"one block per step, got {sorted(steps)}")
    entries = [f'<exemplar n="{i}">\n<exemplar_problem>\n{c.problem}\n</exemplar_problem>\n'
               f"<exemplar_script>\n{c.script}\n</exemplar_script>\n</exemplar>" for i, c in enumerate(cuts, 1)]
    text = prompt(PROMPT).render(lessons=LEAD[cuts[0].step] + SEP + SEP.join(entries)).rstrip("\n")
    if has_marker(text):  # never expected: every cut is marker-free
        raise ValueError("an exemplar block holds a prompt marker")
    return text


__all__ = ["BUDGETS", "CUT", "FIG_BUDGET", "LEAD", "MAX_QA", "MIN_OUTLINE", "OUTLINE_BUDGET", "PROMPT", "STEPS", "Cut",
           "cut", "cut_fig", "cut_outline", "cut_stanza", "front_parts", "has_marker", "outline_lines", "render",
           "scheme_roles"]
