"""Exact genotype inference on a pedigree under one inheritance mode (docs/V03-ARCH.md §4.1).

Evidence is what the chart shows about each person: sex, phenotype, a ``carrier`` statement and,
when asked for, a stated genotype. People without parents on the chart are founders. The problem
gives no prior for them, so none is assumed: every combination of founder genotypes the evidence
allows is a hypothesis, a probability is computed under each one, and it is an answer only when
all hypotheses agree.

Which evidence a probability uses follows the school convention (高中生物): what the whole chart
makes *certain* counts (a normal parent of an affected child is Aa, wherever that child stands),
but the odds of a person's states are worked out from their ancestors down to them and their own
phenotype only. Brothers, sisters, children or a spouse shown on the chart do not reweight the
answer: a normal child of two Aa parents is Aa with probability 2/3 even when the chart also
shows that this person already has a normal child, and their next child's risk is computed from
that 2/3. A problem that means otherwise states the genotype (``geno=``) or ``carrier=``.

How it is computed: the candidates of everybody are first cut down by constraint propagation over
the father-mother-child triples; then the people of one connected family are summed out one by
one (variable elimination on integer weights, eighths per birth), keeping the person asked about
and the founders that still have more than one candidate; for a probability only the person and
their ancestors take part, with the candidates the propagation over the whole chart left them. The table that is left holds, for every
hypothesis, the weight of each state of that person; ratios of its entries are the exact
probabilities. People with a single candidate are constants and cut a family into independent
parts, so cost grows with the number of open founders linked to the person asked about, not with
the number of people.
"""

from __future__ import annotations

from fractions import Fraction
from math import prod
from typing import Callable

from .bio_chart import Chart
from .bio_genetics import Geno, Law, State
from .errors import KernelError

MAX_HYPOTHESES = 20000

Factor = tuple[tuple[str, ...], dict[tuple, int]]
Test = Callable[[State], bool]


class Inference:
    def __init__(self, chart: Chart, law: Law, genos: dict[str, Geno] | None = None):
        self.chart, self.law = chart, law
        genos = genos or {}
        self.dom: dict[str, list[State]] = {
            i: [s for s in law.states(p.sex) if self._fits(p, s, genos.get(i))] for i, p in chart.people.items()}
        self.ok = self._propagate() and all(self._eliminate(members, [])[1] for members in chart.components())
        self._tables: dict[str, tuple[list[str], dict[tuple, dict[State, int]]]] = {}

    def _fits(self, p, s: State, g: Geno | None) -> bool:
        if p.pheno != "unknown" and self.law.affected(s) != (p.pheno == "affected"):
            return False
        if p.carrier is not None and (self.law.copies(s[1]) >= 1) != p.carrier:
            return False
        return g is None or s[1] == g

    def _propagate(self) -> bool:
        """Drop every candidate that no father-mother-child triple supports, until nothing changes."""
        dom, law = self.dom, self.law
        triples = [(p.father, p.mother, i) for i, p in self.chart.people.items() if not p.founder]
        changed = True
        while changed:
            changed = False
            for f, m, k in triples:
                kids = set(dom[k])
                okf, okm, okk = set(), set(), set()
                for sf in dom[f]:
                    for sm in dom[m]:
                        hit = [sk for sk in law.child(sf, sm) if sk in kids]
                        if hit:
                            okf.add(sf)
                            okm.add(sm)
                            okk.update(hit)
                for who, ok in ((f, okf), (m, okm), (k, okk)):
                    if len(ok) < len(dom[who]):
                        dom[who] = [s for s in dom[who] if s in ok]
                        changed = True
                if not okk:
                    return False
        return all(dom.values())

    # ---- variable elimination

    def _factors(self, members: list[str]) -> list[Factor]:
        """One factor per person: a founder's candidates (weight 1 each, no prior), or the
        transmission weights of a child given its parents, cut down to the candidates."""
        dom, law, people = self.dom, self.law, self.chart.people
        out: list[Factor] = []
        for i in members:
            p = people[i]
            if p.founder:
                out.append(((i,), {(s,): 1 for s in dom[i]}))
                continue
            kids = set(dom[i])
            out.append(((p.father, p.mother, i), {(sf, sm, sk): w for sf in dom[p.father] for sm in dom[p.mother]
                                                  for sk, w in law.child(sf, sm).items() if sk in kids}))
        return out

    def _sum_out(self, factors: list[Factor], todo: list[str]) -> Factor:
        """Sum the people of ``todo`` out, cheapest first; the product of what is left (entries of
        weight zero are absent)."""
        dom, todo = self.dom, list(todo)
        while todo:
            def cost(v: str) -> int:
                return prod(len(dom[u]) for u in {u for vs, _ in factors if v in vs for u in vs})

            v = min(todo, key=cost)
            todo.remove(v)
            hit = [f for f in factors if v in f[0]]
            factors = [f for f in factors if v not in f[0]]
            joined = hit[0]
            for f in hit[1:]:
                joined = _join(joined, f)
            factors.append(_drop(joined, v))
        out = factors[0]
        for f in factors[1:]:
            out = _join(out, f)
        return out

    def _eliminate(self, members: list[str], keep: list[str]) -> Factor:
        return self._sum_out(self._factors(members), [i for i in members if i not in keep])

    def table(self, who: str) -> tuple[list[str], dict[tuple, dict[State, int]]]:
        """``(open founders, rows)``: for every hypothesis the evidence allows (a tuple of states,
        one per open founder), the weight of each state of ``who`` (states of weight zero left
        out). Never empty on a consistent chart.

        Only ``who`` and their ancestors take part (the school convention, see the module
        docstring); what the rest of the chart makes certain is already in everybody's candidates.
        Somebody with a single candidate is a constant, and constants cut the family apart: only
        the people still linked to ``who`` through undecided relatives take part, and only the
        open founders among them are hypotheses."""
        if who not in self._tables:
            dom, people = self.dom, self.chart.people
            if len(dom[who]) == 1:
                self._tables[who] = ([], {(): {dom[who][0]: 1}})
                return self._tables[who]
            factors = self._factors(self.chart.lineage(who))
            reach, grown = {who}, True
            while grown:
                grown = False
                for vs, _ in factors:
                    live = [v for v in vs if len(dom[v]) > 1]
                    if any(v in reach for v in live) and not all(v in reach for v in live):
                        reach.update(live)
                        grown = True
            factors = [f for f in factors if any(v in reach for v in f[0])]
            free = [i for i in self.chart.order if i in reach and people[i].founder]
            if prod(len(dom[i]) for i in free) > MAX_HYPOTHESES:
                raise KernelError(f"too many founders are left open by the problem ({', '.join(free)}): state their genotypes")
            keep = free + [who] * (who not in free)
            scope, table = self._sum_out(factors, sorted({v for vs, _ in factors for v in vs} - set(keep), key=self.chart.order.index))
            at, cols = scope.index(who), [scope.index(i) for i in free]
            rows: dict[tuple, dict[State, int]] = {}
            for key, w in table.items():
                row = rows.setdefault(tuple(key[c] for c in cols), {})
                row[key[at]] = row.get(key[at], 0) + w
            self._tables[who] = (free, rows)
        return self._tables[who]

    def _each(self, who: str, event: Test, given: Test | None) -> dict[tuple, Fraction]:
        """P(event | given, evidence) about ``who`` under each hypothesis."""
        out: dict[tuple, Fraction] = {}
        for key, row in self.table(who)[1].items():
            den = sum(w for s, w in row.items() if given is None or given(s))
            if den == 0:
                raise KernelError("the condition has probability zero")
            out[key] = Fraction(sum(w for s, w in row.items() if (given is None or given(s)) and event(s)), den)
        return out

    def values(self, who: str, event: Test, given: Test | None = None) -> list[Fraction]:
        """The different values of P(event | given, evidence) over the hypotheses, ascending."""
        return sorted(set(self._each(who, event, given).values()))

    def value(self, who: str, event: Test, given: Test | None = None) -> Fraction:
        """The probability, or an error when it depends on a founder the problem does not fix."""
        each = self._each(who, event, given)
        vals = sorted(set(each.values()))
        if len(vals) != 1:
            free = self.table(who)[0]
            blame = [f for n, f in enumerate(free) if _matters(each, n)] or free
            raise KernelError("the answer depends on a genotype the problem does not give "
                              f"(of {', '.join(blame)}): it could be {', '.join(str(v) for v in vals)}")
        return vals[0]


def _matters(each: dict[tuple, Fraction], n: int) -> bool:
    """Whether the value changes with the n-th open founder while the others stay as they are."""
    seen: dict[tuple, Fraction] = {}
    for key, v in each.items():
        rest = key[:n] + key[n + 1:]
        if seen.setdefault(rest, v) != v:
            return True
    return False


def _join(a: Factor, b: Factor) -> Factor:
    av, at = a
    bv, bt = b
    shared = [v for v in bv if v in av]
    ai, bi = [av.index(v) for v in shared], [bv.index(v) for v in shared]
    extra = [n for n, v in enumerate(bv) if v not in av]
    index: dict[tuple, list[tuple[tuple, int]]] = {}
    for key, w in bt.items():
        index.setdefault(tuple(key[n] for n in bi), []).append((tuple(key[n] for n in extra), w))
    out: dict[tuple, int] = {}
    for key, w in at.items():
        for tail, w2 in index.get(tuple(key[n] for n in ai), ()):
            out[key + tail] = w * w2
    return av + tuple(bv[n] for n in extra), out


def _drop(f: Factor, var: str) -> Factor:
    vs, table = f
    n = vs.index(var)
    out: dict[tuple, int] = {}
    for key, w in table.items():
        k = key[:n] + key[n + 1:]
        out[k] = out.get(k, 0) + w
    return vs[:n] + vs[n + 1:], out
