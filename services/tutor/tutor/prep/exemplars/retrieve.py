"""Retrieving exemplar lessons (docs/V12-ARCH.md §3.3, §3.4, §4 exclusions, §7; WP12-4).

Deterministic scoring, no vectors:

| term | score |
|---|---|
| same figure kind (the problem's ``kind`` in the lesson's ``kinds``) | +4 |
| shared topic leaves: Σ min(w, w′) | ×3 |
| a shared chapter | +1 |
| shared method words (at most 3) | ×2 |
| same question type (``other`` is no type) | +1 |
| text similarity s (< 0.85) | +2·s |
| pinned by the teacher | +2 |
| quality (``ExemplarRow.quality``) | ≤ +0.75 |

A candidate is kept when its score is at least ``THRESHOLD`` **and** it shares a topic leaf, a chapter or a method
word with the problem (twelve general-tier problems all have kind calc: the kind alone selects nothing). Order:
score descending, ``uses`` ascending (a lesson used less goes first), ``lesson_id`` ascending. Every term is rounded to
``DIGITS`` decimals; nothing depends on the clock, randomness or the machine.

Never candidates (§4): the lesson being prepared (``exclude``), the same problem (``problem_key`` equal) and a
near-duplicate (``text_similarity`` ≥ ``NEAR_MIN`` = ``library.dedup.NEAR_MIN``; §14 decision 4).

Two stages (§3.4):

* ``first_stage`` (after analyze, before fig): the problem's features, tiers compatible with its kind (a template
  kind: exact lessons only; calc / line1d: general only; unknown: both), the best ``SHORTLIST`` as an
  ``ExemplarPlan``. ``fig_pick`` takes its first, ``outline_picks`` its first two.
* ``second_stage`` (fig passed, tier known): the shortlist's lessons of the lesson's tier whose ``kinds`` meet the
  fig's, re-scored with the fig's real kind plus ``W_OPS`` × the Jaccard index of the ``ops`` signatures; none left:
  the same over the whole source. ``stanza_pick`` takes the first that cuts to a usable block.

A pick is only made from a script whose sha256 is still the indexed one (a lesson prepared again since it was checked
is not an exemplar until it is checked again). Logs carry ids and numbers only.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ..prompts import HERE, prompt
from . import cut as cuts
from .cut import CUT, PROMPT, STEPS, Cut
from .features import GENERAL_KINDS, RETRIEVER, TEMPLATE_KINDS, Features, ops_signature, parse_script
from .source import ExemplarRow, ExemplarSource, script_sha

log = logging.getLogger("tutor.prep.exemplars")

W_KIND = 4.0
W_TOPIC = 3.0
W_CHAPTER = 1.0
W_METHOD = 2.0
MAX_METHODS = 3
W_QTYPE = 1.0
W_TEXT = 2.0
W_PIN = 2.0
W_OPS = 4.0
THRESHOLD = 4.0
NEAR_MIN = 0.85  # library.dedup.NEAR_MIN (not imported: prep does not import the library package)
SHORTLIST = 4
OUTLINE_LESSONS = 2
DIGITS = 4
NO_QTYPE = "other"

# (query, candidate) -> score. The default is ``score_of(…).score``; a vector scorer can come later (§3.5). The
# threshold's overlap condition and the exclusions do not depend on the scorer.
ExemplarScorer = Callable[[Features, ExemplarRow], float]


def _r(x: float) -> float:
    return round(float(x), DIGITS)


# ---------------------------------------------------------------- scoring


@dataclass(frozen=True)
class Scored:
    """A candidate with its score, the score's terms (name → points) and its text similarity to the problem."""

    row: ExemplarRow
    score: float
    terms: tuple[tuple[str, float], ...]
    sim: float

    @property
    def lesson_id(self) -> str:
        return self.row.lesson_id


def similarity(query: Features, row: ExemplarRow) -> float:
    from tutor.modelport.replay import text_similarity

    return text_similarity(query.text, row.problem)


def topic_overlap(query: Features, row: ExemplarRow) -> float:
    mine = dict(query.topics)
    return sum(min(w, mine[t]) for t, w in row.topics if t in mine)


def shared_methods(query: Features, row: ExemplarRow) -> int:
    return len(set(query.methods) & set(row.methods))


def overlaps(query: Features, row: ExemplarRow) -> bool:
    """The threshold's second half: a shared topic leaf, chapter or method word."""
    return (bool(set(query.topic_ids) & {t for t, _ in row.topics}) or bool(set(query.chapters) & set(row.chapters))
            or shared_methods(query, row) > 0)


def terms_of(query: Features, row: ExemplarRow, sim: float | None = None) -> dict[str, float]:
    """The §3.3 terms, each rounded (a term that does not apply is 0)."""
    s = similarity(query, row) if sim is None else sim
    return {
        "kind": W_KIND if query.kind is not None and query.kind in row.kinds else 0.0,
        "topics": _r(W_TOPIC * topic_overlap(query, row)),
        "chapter": W_CHAPTER if set(query.chapters) & set(row.chapters) else 0.0,
        "methods": W_METHOD * min(MAX_METHODS, shared_methods(query, row)),
        "qtype": W_QTYPE if query.qtype == row.qtype and query.qtype != NO_QTYPE else 0.0,
        "text": _r(W_TEXT * s) if s < NEAR_MIN else 0.0,
        "pin": W_PIN if row.pinned else 0.0,
        "quality": _r(row.quality),
    }


def score_of(query: Features, row: ExemplarRow, sim: float | None = None,
             scorer: ExemplarScorer | None = None) -> Scored:
    s = similarity(query, row) if sim is None else sim
    terms = terms_of(query, row, s)
    total = scorer(query, row) if scorer is not None else sum(terms.values())
    return Scored(row=row, score=_r(total), terms=tuple(terms.items()), sim=s)


def default_scorer(query: Features, row: ExemplarRow) -> float:
    """``ExemplarScorer`` of the §3.3 table."""
    return score_of(query, row).score


def passes(query: Features, scored: Scored) -> bool:
    return scored.score >= THRESHOLD and overlaps(query, scored.row)


def rank(scored: Iterable[Scored]) -> list[Scored]:
    """Score descending, then ``uses`` ascending, then ``lesson_id``."""
    return sorted(scored, key=lambda s: (-s.score, s.row.uses, s.row.lesson_id))


def excluded(query: Features, row: ExemplarRow, sim: float, *, pkey: str, exclude: str | None) -> str | None:
    """Why ``row`` may never be this problem's exemplar: ``self``, ``same`` (problem_key) or ``near``; else None."""
    if exclude is not None and row.lesson_id == exclude:
        return "self"
    if pkey and row.pkey == pkey:
        return "same"
    if sim >= NEAR_MIN:
        return "near"
    return None


def tier_for(kind: str | None) -> str | None:
    """The tier an exemplar must have for a problem of ``kind``: template kind → exact, calc / line1d → general,
    unknown → None (both)."""
    if kind in TEMPLATE_KINDS:
        return "exact"
    if kind in GENERAL_KINDS:
        return "general"
    return None


def index_digest(rows: Iterable[ExemplarRow]) -> str:
    """16 hex digits over the (lesson id, script sha) of the rows looked at (meta.json ``exemplars.index``)."""
    text = "\n".join(sorted(f"{r.lesson_id}:{r.script_sha}" for r in rows))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _query_key(query: Features, pkey: str | None) -> str:
    if pkey is not None:
        return pkey
    from tutor.modelport.replay import problem_key

    return problem_key(query.text)


def _scored(query: Features, rows: Iterable[ExemplarRow], *, pkey: str, exclude: str | None,
            scorer: ExemplarScorer | None) -> list[Scored]:
    """Rows not excluded and above the threshold, scored (not yet ranked)."""
    out = []
    for row in rows:
        sim = similarity(query, row)
        if excluded(query, row, sim, pkey=pkey, exclude=exclude):
            continue
        s = score_of(query, row, sim, scorer)
        if passes(query, s):
            out.append(s)
    return out


# ---------------------------------------------------------------- the two stages


@dataclass(frozen=True)
class ExemplarPlan:
    """One lesson's first-stage retrieval. ``state``: ``empty`` (no eligible lesson of a compatible tier), ``none``
    (none passed the threshold) or ``found``; ``candidates``: the best ``SHORTLIST``; ``passed``: how many passed;
    ``index``: digest of the rows looked at. ``query`` / ``pkey`` / ``exclude`` are kept for the second stage."""

    query: Features
    pkey: str
    exclude: str | None
    state: str
    candidates: tuple[Scored, ...]
    passed: int
    index: str


def first_stage(source: ExemplarSource, query: Features, *, pkey: str | None = None, exclude: str | None = None,
                scorer: ExemplarScorer | None = None, limit: int = SHORTLIST) -> ExemplarPlan:
    """§3.4 first stage. ``pkey``: the problem's ``problem_key`` (default: of ``query.text``); ``exclude``: the id of
    the lesson being prepared."""
    key = _query_key(query, pkey)
    rows = source.candidates(tier_for(query.kind))
    found = rank(_scored(query, rows, pkey=key, exclude=exclude, scorer=scorer))
    state = "empty" if not rows else ("found" if found else "none")
    plan = ExemplarPlan(query=query, pkey=key, exclude=exclude, state=state, candidates=tuple(found[:limit]),
                        passed=len(found), index=index_digest(rows))
    log.info("exemplars: first stage %s, %d rows, %d passed%s", state, len(rows), len(found),
             f", best {found[0].lesson_id} {found[0].score}" if found else "")
    return plan


def jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    x, y = set(a), set(b)
    return len(x & y) / len(x | y) if x | y else 0.0


def second_stage(source: ExemplarSource, plan: ExemplarPlan, *, tier: str, fig_src: str,
                 scorer: ExemplarScorer | None = None) -> list[Scored]:
    """§3.4 second stage, once fig passed and the lesson's ``tier`` is known (also after a fallback to the general
    tier, or an ``!unsupported`` lesson): ``fig_src`` is the model layer the lesson will use. Ranked, possibly empty."""
    written = [k for _, k in parse_script(fig_src).figs]  # the fig blocks' kinds, in order
    kinds = set(written)
    ops = ops_signature(fig_src)
    kind = plan.query.kind if plan.query.kind in kinds else (written[0] if written else None)
    query = replace(plan.query, kind=kind)

    def rescore(rows: Iterable[ExemplarRow]) -> list[Scored]:
        out = []
        for s in _scored(query, (r for r in rows if r.tier == tier and kinds & set(r.kinds)), pkey=plan.pkey,
                         exclude=plan.exclude, scorer=scorer):
            bonus = _r(W_OPS * jaccard(ops, s.row.ops))
            out.append(replace(s, score=_r(s.score + bonus), terms=(*s.terms, ("ops", bonus))))
        return rank(out)

    got = rescore(s.row for s in plan.candidates)
    again = not got
    if again:
        got = rescore(source.candidates(tier))
    log.info("exemplars: second stage %s%s, %d left", tier, " (searched again)" if again else "", len(got))
    return got


# ---------------------------------------------------------------- picks


@dataclass(frozen=True)
class ExemplarPick:
    """One exemplar used for one step: the lesson, its script's sha (first 16 hex digits), score, the lesson's own
    exemplar depth and the cut shown."""

    step: str
    lesson_id: str
    sha: str
    score: float
    depth: int
    cut: Cut

    @property
    def chars(self) -> int:
        return self.cut.chars

    def record(self) -> dict[str, Any]:
        """meta.json ``exemplars.picks[step][…]`` (§7.4): ids and numbers only."""
        return {"id": self.lesson_id, "sha": self.sha, "score": self.score, "chars": self.chars}


def choose(source: ExemplarSource, ranked: Sequence[Scored], step: str, n: int = 1) -> list[ExemplarPick]:
    """The first ``n`` of ``ranked`` that cut to a usable block of ``step``; for the outline block the lessons share
    its budget. Skipped: a lesson the source no longer has, one whose script changed since it was indexed, one the
    cut refuses (fewer than two stanzas…)."""
    out: list[ExemplarPick] = []
    left = cuts.BUDGETS[step]
    for s in ranked:
        if len(out) >= n:
            break
        try:
            script = source.script(s.lesson_id)
            vet = source.vet(s.lesson_id) if step == "stanza" else None
        except KeyError:
            continue
        sha = script_sha(script)
        if s.row.script_sha and sha != s.row.script_sha:
            log.info("exemplars: %s changed since it was indexed, skipped", s.lesson_id)
            continue
        c = cuts.cut(step, script, s.row.problem, vet=vet, budget=left)
        if c is None:
            continue
        out.append(ExemplarPick(step=step, lesson_id=s.lesson_id, sha=sha, score=s.score, depth=s.row.depth, cut=c))
        left -= c.chars
    return out


def stanza_pick(source: ExemplarSource, plan: ExemplarPlan, *, tier: str, fig_src: str,
                scorer: ExemplarScorer | None = None) -> ExemplarPick | None:
    """The stanza / qa block's exemplar (§3.4 second stage, first usable)."""
    got = choose(source, second_stage(source, plan, tier=tier, fig_src=fig_src, scorer=scorer), "stanza")
    return got[0] if got else None


def fig_pick(source: ExemplarSource, plan: ExemplarPlan) -> ExemplarPick | None:
    """The fig block's exemplar (``LT_PREP_EXEMPLARS=all``): the shortlist's first usable."""
    got = choose(source, plan.candidates, "fig")
    return got[0] if got else None


def outline_picks(source: ExemplarSource, plan: ExemplarPlan) -> list[ExemplarPick]:
    """The outline block's exemplars (``all``): the shortlist's first two usable, sharing the 600 characters."""
    return choose(source, plan.candidates, "outline", OUTLINE_LESSONS)


def block(picks: Sequence[ExemplarPick]) -> str:
    """The rendered ``<exemplars>`` block of the picks of one step ("" for none)."""
    return cuts.render([p.cut for p in picks])


# ---------------------------------------------------------------- what the lesson records


def prompt_id() -> str:
    return prompt(PROMPT).id


def prompt_digest() -> str:
    """sha256[:16] of the newest ``exemplar.v*.md`` (as ``pipeline.prompt_digests`` reads a prompt file)."""
    p = prompt(PROMPT)
    return hashlib.sha256((HERE / f"{p.name}.v{p.version}.md").read_bytes()).hexdigest()[:16]


def _ordered(picks: Iterable[ExemplarPick]) -> list[ExemplarPick]:
    """By step (fig, outline, stanza), then in the order given (the rank)."""
    picks = list(picks)
    return sorted(picks, key=lambda p: (STEPS.index(p.step), picks.index(p)))


def key_basis(picks: Iterable[ExemplarPick]) -> dict[str, Any] | None:
    """``basis["exemplars"]`` of the lesson cache key (§7.1); None without picks (the key stays v1.1's)."""
    got = _ordered(picks)
    if not got:
        return None
    return {"prompt": prompt_id(), "digest": prompt_digest(), "cut": CUT,
            "picks": [[p.step, p.lesson_id, p.sha] for p in got]}


def record(plan: ExemplarPlan | None, picks: Iterable[ExemplarPick], *, mode: str) -> dict[str, Any]:
    """meta.json ``exemplars`` (§7.4): state ``used`` / ``none`` / ``empty``, ids and numbers only. ``depth`` is this
    lesson's own depth: 1 + the deepest exemplar it used (0 without one)."""
    got = _ordered(picks)
    state = "used" if got else ("empty" if plan is None or plan.state == "empty" else "none")
    return {"state": state, "mode": mode, "retriever": RETRIEVER, "cut": CUT, "prompt": prompt_id(),
            "index": plan.index if plan else index_digest(()), "candidates": plan.passed if plan else 0,
            "depth": 1 + max(p.depth for p in got) if got else 0,
            "picks": {step: [p.record() for p in got if p.step == step] for step in STEPS}}


__all__ = ["DIGITS", "MAX_METHODS", "NEAR_MIN", "OUTLINE_LESSONS", "SHORTLIST", "THRESHOLD", "W_CHAPTER", "W_KIND",
           "W_METHOD", "W_OPS", "W_PIN", "W_QTYPE", "W_TEXT", "W_TOPIC", "ExemplarPick", "ExemplarPlan",
           "ExemplarScorer", "Scored", "block", "choose", "default_scorer", "excluded", "fig_pick", "first_stage",
           "index_digest", "jaccard", "key_basis", "outline_picks", "overlaps", "passes", "prompt_digest", "prompt_id",
           "rank", "record", "score_of", "second_stage", "similarity", "stanza_pick", "tier_for", "terms_of"]
