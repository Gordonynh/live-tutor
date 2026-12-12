"""Pedigree kernel (figure kind ``pedigree``, v0.3): ``PedScene`` -> ``KernelResult`` with a
``PedFig``. Specification: docs/V03-ARCH.md §2.1 (statements, measures, predicates) and §4.1
(mode inference, exact genotype posteriors, readings, chart layout).

    bio_chart.py      the people, the couples, where each symbol stands
    bio_genetics.py   the five modes: genotypes, phenotypes, transmission, notation
    bio_infer.py      exact posteriors without a prior for the founders
    bio_reader.py     Chinese readings of facts and of the textbook reasoning steps

What happens to a scene:

1. The chart is read and checked (ids, parents, couples).
2. Each of the five modes is tried against the phenotypes and ``carrier`` statements; the ones
   that fit are the set C. Stated genotypes take no part in this (their notation gives the mode
   away). ``mode S`` must be in C; without it C must have one member before anything is computed.
3. ``let`` / ``ask`` / ``prove`` are evaluated in source order, then the ``check`` lines.

Beyond the letter of §4.1 (see docs/handoff/V03-kernel-bio.md): a couple must be two neighbours
of one row, since the chart could not be drawn otherwise; ``genotype()`` about a founder the
problem leaves open is ``unknown`` instead of an error; ``autosomal()`` quotes a 口诀 only when
the chart also decides dominance; a chart that fits no mode adds a warning. A probability follows
the school convention: the whole chart decides what is certain, but the odds come from the person's
ancestors and their own phenotype only (siblings, a spouse and children already born do not
reweight them; bio_infer.py).

Contract (called by ``kernel.engine.Kernel``): bad input raises ``KernelError(msg, line)``;
probabilities are exact (integers and ``fractions.Fraction``), never floats; nothing from the
script is passed to ``eval`` / ``sympify``; each statement runs under ``guard.call_with_timeout``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable

import sympy as sp

from contracts import Call, CheckResult, Fact, FigTable, KernelResult, PedFig, PedInd, PedScene, PedUnion, Proof, Run, TableRow

from . import bio_reader as br
from . import reader_zh as rd
from .bio_chart import Chart
from .bio_genetics import EVENTS, MODE_EN, MODES, SEXES, Geno, Law, State
from .bio_infer import Inference
from .errors import KernelError, KernelTimeout
from .exprs import CONSTS, FUNCS, parse_scalar
from .guard import call_with_timeout

ASK_NAME = re.compile(r"[a-z][A-Za-z0-9_]*")
ALLELE = re.compile(r"[A-WZ]")  # X and Y are the chromosomes
NEEDS_MODE = {"geno", "prob", "cond", "share", "genotype"}
STEPS = {"recessive": {"AR", "XR"}, "dominant": {"AD", "XD"}, "autosomal": {"AD", "AR"}, "xlinked": {"XD", "XR"}}
RELATIONS = {*STEPS, "excluded", "mode", "genotype", "eq"}
_CACHE_SIZE = 16


@dataclass
class Solved:
    """One solved scene; ``values`` holds every numeric ask (exact)."""

    chart: Chart
    fits: list[str]  # C: the modes the chart allows
    stated: str | None
    law: Law | None  # the mode everything is computed under; None while C does not decide it
    inf: Inference | None
    crosses: dict[str, list[tuple[str | None, Geno]]] = field(default_factory=dict)
    tables: dict[str, FigTable] = field(default_factory=dict)
    values: dict[str, sp.Expr] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def need(self) -> tuple[Law, Inference]:
        if self.law is None or self.inf is None:
            fits = ", ".join(self.fits) if self.fits else "none of the five modes"
            raise KernelError(f"the inheritance mode is not determined by the chart (it fits {fits}): state it with `mode`")
        return self.law, self.inf

    def person(self, who: str) -> str:
        if who not in self.chart.people:
            raise KernelError(f"there is no individual {who} on the chart")
        return who

    def scalar(self, text: str) -> sp.Expr:
        return parse_scalar(text, lambda name: self.values.get(name))


# ---------------------------------------------------------------- measures


def _leaves(c: Call, lo: int, hi: int | None = None) -> list[str]:
    hi = lo if hi is None else hi
    if not lo <= len(c.args) <= hi or not all(isinstance(a, str) for a in c.args) or c.kw:
        raise KernelError(f"wrong arguments: {rd.show_term(c)}")
    return list(c.args)


def _event(law: Law, word: str) -> Callable[[State], bool]:
    """One event word, or a genotype of this mode, as a test on a state."""
    if word in ("affected", "normal"):
        return lambda s: law.affected(s) == (word == "affected")
    if word in SEXES:
        return lambda s: s[0] == word
    if word == "carrier":
        return law.carrier
    g = law.parse(word)
    if g is None:
        raise KernelError(f"{word} is neither an event ({', '.join(EVENTS)}) nor a genotype of {MODE_EN[law.mode]} inheritance")
    return lambda s: s[1] == g


def _all(tests: list[Callable[[State], bool]]) -> Callable[[State], bool]:
    return lambda s: all(t(s) for t in tests)


def _genotype(law: Law, text: str) -> Geno:
    if not law.written:
        raise KernelError("genotypes are not written for Y-linked inheritance")
    g = law.parse(text)
    if g is None:
        raise KernelError(f"{text} is not a genotype of {MODE_EN[law.mode]} inheritance")
    return g


def _distribution(st: Solved, who: str) -> list[tuple[Geno, Fraction]]:
    law, inf = st.need()
    if not law.written:
        raise KernelError("genotypes are not written for Y-linked inheritance: ask prob(…, affected) instead")
    got = [(g, inf.value(who, lambda s, g=g: s[1] == g)) for g in law.genotypes(st.chart.people[who].sex)]
    return [(g, p) for g, p in got if p > 0]


def _cross(st: Solved, c: Call) -> tuple[FigTable, list[tuple[str | None, Geno]]]:
    """``cross(father, mother)``: a row for each gamete of the father, a column for each of the
    mother; the cells, all equally likely, are the children."""
    law, _ = st.need()
    if c.fn != "cross":
        raise KernelError(f"let <name> = cross(<father's genotype>, <mother's genotype>), got {rd.show_term(c)}")
    f, m = (_genotype(law, a) for a in _leaves(c, 2))
    if not law.autosomal and (law.sex_of(f), law.sex_of(m)) != ("male", "female"):
        raise KernelError(f"{rd.show_term(c)}: the father's genotype comes first, then the mother's")
    math = lambda s: [Run(t="math", s=s)]  # noqa: E731
    fg, mg = law.gametes(f), law.gametes(m)
    rows = [TableRow(key="g", cells=[[Run(t="text", s="配子")], *[math(law.token_tex(b)) for b in mg]])]
    cells: list[tuple[str | None, Geno]] = []
    for n, a in enumerate(fg, 1):
        kids = [law.join(a, b) for b in mg]
        rows.append(TableRow(key=f"r{n}", cells=[math(law.token_tex(a)), *[math(law.tex(g)) for _, g in kids]]))
        cells += kids
    return FigTable(rows=rows), cells


def _share(st: Solved, c: Call) -> Fraction:
    law, _ = st.need()
    name, *words = _leaves(c, 2, 6)
    cells = st.crosses.get(name)
    if cells is None:
        raise KernelError(f"{rd.show_term(c)}: there is no cross table {name} (let {name} = cross(…) comes first)")
    if law.autosomal and any(w in SEXES for w in words):
        raise KernelError(f"{rd.show_term(c)}: the cross table of an autosomal gene says nothing about the sex of a child")
    test = _all([_event(law, w) for w in words])
    return Fraction(sum(test((sex or "female", g)) for sex, g in cells), len(cells))


def _measure(st: Solved, c: Call) -> tuple[str, sp.Expr | None, dict]:
    """(fact kind, exact value or None, form) of one ``ask``."""
    fn = c.fn
    if fn == "geno":
        law, _ = st.need()
        return "genotype", None, br.geno_form(law, _distribution(st, st.person(_leaves(c, 1)[0])))
    if fn == "prob":
        law, inf = st.need()
        who, *words = _leaves(c, 2, 6)
        v = br.rational(inf.value(st.person(who), _all([_event(law, w) for w in words])))
    elif fn == "cond":
        law, inf = st.need()
        who, what, *givens = _leaves(c, 3, 7)
        v = br.rational(inf.value(st.person(who), _event(law, what), _all([_event(law, w) for w in givens])))
    elif fn == "share":
        v = br.rational(_share(st, c))
    elif fn == "val":
        v = sp.nsimplify(st.scalar(_leaves(c, 1)[0]))
    else:
        raise KernelError(f"unknown measure {fn}() in a pedigree figure")
    form, sure = br.scalar_form(v)
    if not sure:
        st.warnings.append(f"{rd.show_term(c)}: no exact reading for {v}, spoken form is approximate")
    return "scalar", v, form


# ---------------------------------------------------------------- relations


def _mode_arg(c: Call) -> str:
    m = _leaves(c, 1)[0]
    if m not in MODES:
        raise KernelError(f"{rd.show_term(c)}: {m} is not an inheritance mode ({', '.join(MODES)})")
    return m


def _relation(st: Solved, c: Call) -> bool | None:
    fn, fits = c.fn, set(st.fits)
    if fn in STEPS:
        _leaves(c, 0)
        inside = STEPS[fn]
        return True if fits and fits <= inside else False if not fits & inside else None
    if fn == "excluded":
        return _mode_arg(c) not in fits
    if fn == "mode":
        m = _mode_arg(c)
        if st.stated:
            return m == st.stated
        return True if st.fits == [m] else False if m not in fits else None
    if fn == "genotype":
        law, inf = st.need()
        who, text = _leaves(c, 2)
        g = _genotype(law, text)
        vals = inf.values(st.person(who), lambda s: s[1] == g)
        return True if vals == [1] else False if vals == [0] else None  # undecided founders: neither
    if fn == "eq":
        a, b = (st.scalar(x) for x in _leaves(c, 2))
        return bool(sp.simplify(a - b) == 0)
    raise KernelError(f"unknown relation {fn}() in a pedigree figure")


def _reading(st: Solved, c: Call) -> tuple[str, str]:
    """(spoken, board) of a relation that ``_relation`` accepted."""
    fn = c.fn
    if fn in STEPS:
        return br.step_reading(st.chart, st.fits, fn)
    if fn == "excluded":
        return br.excluded_reading(c.args[0])
    if fn == "mode":
        return br.mode_reading(c.args[0])
    if fn == "genotype":
        return br.genotype_reading(st.law, c.args[0], st.law.parse(c.args[1]))
    return br.eq_reading(*(sp.nsimplify(st.scalar(x)) for x in c.args))


# ---------------------------------------------------------------- scene


def _guarded(label: str, line: int | None, fn: Callable, seconds: float | None):
    """Run one statement under the time limit; errors without a line get the statement's."""
    try:
        return call_with_timeout(fn, seconds, label)
    except KernelTimeout as e:
        raise KernelTimeout(e.label, e.seconds, line) from None
    except KernelError as e:
        if e.line is None and line is not None:
            raise KernelError(e.msg, line) from None
        raise
    except RecursionError:
        raise KernelError(f"{label}: expression too deep", line) from None


def _stated_genotypes(chart: Chart, law: Law) -> Inference:
    """The inference with every ``geno=`` of the chart as evidence; a genotype that cannot be
    written in this mode, or that contradicts the chart, is an error on its ``ind`` line."""
    genos: dict[str, Geno] = {}
    inf = Inference(chart, law)
    for p in sorted(chart.people.values(), key=lambda p: p.line):
        if p.geno is None:
            continue
        if not law.written:
            raise KernelError(f"{p.id}: genotypes are not written for Y-linked inheritance", p.line)
        g = law.parse(p.geno)
        if g is None:
            raise KernelError(f"{p.id}: {p.geno} is not a genotype of {MODE_EN[law.mode]} inheritance", p.line)
        if p.sex in SEXES and law.sex_of(g) not in (None, p.sex):
            raise KernelError(f"{p.id}: {p.geno} is not the genotype of a {'man' if p.sex == 'male' else 'woman'}", p.line)
        genos[p.id] = g
        inf = Inference(chart, law, genos)
        if not inf.ok:
            raise KernelError(f"{p.id}: the stated genotype {p.geno} contradicts the chart", p.line)
    return inf


def _figure(st: Solved) -> PedFig:
    chart = st.chart
    x = chart.layout()
    return PedFig(
        kind="pedigree",
        inds=[PedInd(id=i, gen=p.gen, num=p.num, sex=p.sex, pheno=p.pheno, x=float(x[i]), tex=br.ind_tex(i))
              for i, p in chart.people.items()],
        unions=[PedUnion(a=u.a, b=u.b, kids=sorted(u.kids, key=lambda k: x[k])) for u in chart.unions],
        gens=[br.gen_tex(g) for g in range(1, chart.last + 1)],
        tables=dict(st.tables),
    )


_cache: dict[str, tuple[Solved, KernelResult]] = {}


def _solve(scene: PedScene, op_timeout_s: float | None) -> tuple[Solved, KernelResult]:
    key = scene.model_dump_json()
    hit = _cache.get(key)
    if hit:
        return hit
    t0 = time.perf_counter()
    run = lambda label, line, fn: _guarded(label, line, fn, op_timeout_s)  # noqa: E731
    dom, rec = scene.alleles
    if not (ALLELE.fullmatch(dom) and rec == dom.lower()):
        raise KernelError(f"gene {dom} {rec}: a capital letter (not X or Y) for the dominant allele, the same letter in lower case for the recessive one")
    chart: Chart = run("chart", None, lambda: Chart(scene))
    fits: list[str] = run("modes", None, lambda: [m for m in MODES if Inference(chart, Law(m, dom, rec)).ok])
    st = Solved(chart=chart, fits=fits, stated=scene.mode.mode if scene.mode else None, law=None, inf=None)
    if scene.mode:
        if scene.mode.mode not in fits:
            raise KernelError(f"the stated mode {scene.mode.mode} contradicts the chart, which fits "
                              f"{', '.join(fits) if fits else 'none of the five modes'}", scene.mode.line)
        st.law = Law(scene.mode.mode, dom, rec)
    elif len(fits) == 1:
        st.law = Law(fits[0], dom, rec)
    elif not fits:
        st.warnings.append("the chart fits none of the five inheritance modes: check the phenotypes and the carrier statements")
    if st.law is not None:
        st.inf = run("genotypes", None, lambda: _stated_genotypes(chart, st.law))

    taken = set(chart.people)

    def fresh(name: str, line: int, names: set[str]) -> None:
        if not ASK_NAME.fullmatch(name) or name in CONSTS or name in FUNCS or name in EVENTS:
            raise KernelError(f"bad name '{name}' (a lower-case letter, then letters, digits or _)", line)
        if name in names:
            raise KernelError(f"name {name} is defined twice", line)
        names.add(name)

    facts: dict[str, Fact] = {i: Fact(name=i, kind="individual", expr=i, deg=None, **br.ind_form(i)) for i in chart.people}
    asked: dict[str, Fact] = {}
    proofs: dict[str, Proof] = {}
    proved: set[str] = set()
    todo = [(d.line, n, kind, d) for n, (kind, ds) in enumerate((("let", scene.lets), ("ask", scene.asks), ("prove", scene.proves)))
            for d in ds]
    for _, _, kind, d in sorted(todo, key=lambda t: t[:2]):  # source order
        src = rd.show_term(d.expr)
        if kind == "let":
            fresh(d.name, d.line, taken)
            st.tables[d.name], st.crosses[d.name] = run(f"let {d.name}", d.line, lambda d=d: _cross(st, d.expr))
        elif kind == "ask":
            fresh(d.name, d.line, taken)
            fact_kind, v, form = run(f"ask {d.name}", d.line, lambda d=d: _measure(st, d.expr))
            if v is not None:
                st.values[d.name] = v
            asked[d.name] = Fact(name=d.name, kind=fact_kind, expr=src, deg=None, **form)
        else:
            fresh(d.name, d.line, proved)
            if d.expr.fn not in RELATIONS:
                raise KernelError(f"unknown relation {d.expr.fn}() in a pedigree figure", d.line)
            verdict = run(f"prove {d.name}", d.line, lambda d=d: _relation(st, d.expr))
            say, board = run(f"prove {d.name}", d.line, lambda d=d: _reading(st, d.expr))
            proofs[d.name] = Proof(name=d.name, expr=src, spoken=say, board=board,
                                   status={True: "proved", False: "refuted", None: "unknown"}[verdict])
    facts.update({d.name: asked[d.name] for d in scene.asks})
    proofs = {d.name: proofs[d.name] for d in scene.proves}

    checks: dict[str, CheckResult] = {}
    for d in scene.checks:
        if d.name not in st.values:
            raise KernelError(f"check {d.name}: there is no numeric ask named {d.name}", d.line)
        got = st.values[d.name]
        want = run(f"check {d.name}", d.line, lambda d=d: sp.nsimplify(st.scalar(d.expr)))
        same = bool(sp.simplify(got - want) == 0)
        if not same:
            st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
        checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same)

    result = KernelResult(name=scene.name, fig=run("figure", None, lambda: _figure(st)), pts_exact={}, params={},
                          facts=facts, proofs=proofs, checks=checks, warnings=list(st.warnings),
                          elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))
    if len(_cache) >= _CACHE_SIZE:
        _cache.pop(next(iter(_cache)), None)
    _cache[key] = (st, result)
    return st, result


def evaluate(scene: PedScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> pedigree`` block: the chart, the modes it allows, then lets, asks and
    proves in source order, the checks, and the figure (symbols, couples, cross tables)."""
    scene = scene if isinstance(scene, PedScene) else PedScene.model_validate(scene)
    return _solve(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: PedScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Three-valued test of a pedigree relation in the solved scene. ``recessive``, ``dominant``,
    ``autosomal``, ``xlinked`` and ``excluded`` are decided by the modes the chart allows;
    ``mode`` by the stated mode, else by the chart; ``genotype`` by the posterior (None when it is
    neither certain nor impossible); ``eq`` compares two scalar expressions over the asks."""
    scene = scene if isinstance(scene, PedScene) else PedScene.model_validate(scene)
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    st = _solve(scene, op_timeout_s)[0]
    if rel.fn not in RELATIONS:
        raise KernelError(f"unknown relation {rel.fn}() in a pedigree figure")
    return _guarded(f"holds {rd.show_term(rel)}", None, lambda: _relation(st, rel), op_timeout_s)
