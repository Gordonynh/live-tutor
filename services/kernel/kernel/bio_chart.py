"""The people of a pedigree scene: who is whose child, the couples, and where each symbol stands
(docs/V03-ARCH.md §2.1 and the chart part of §4.1). No genetics here.

The horizontal positions are the kernel's own choice within the properties §4.1 lists; they are
verified before they leave this module, so a chart that cannot be drawn is an error, not a wrong
picture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from contracts import PedScene

from .errors import KernelError

ROMAN = ("I", "II", "III", "IV", "V")
IND_ID = re.compile(r"(I|II|III|IV|V)([1-9][0-9]?)")
HALF = Fraction(1, 2)


@dataclass
class Person:
    id: str
    gen: int
    num: int
    sex: str
    pheno: str
    father: str | None
    mother: str | None
    geno: str | None
    carrier: bool | None
    line: int

    @property
    def founder(self) -> bool:
        return self.father is None


@dataclass
class Union:
    """A couple, ``a`` standing left of ``b``, with the children the chart lists."""

    a: str
    b: str
    kids: list[str]
    line: int  # the statement that first made them a couple


class Chart:
    def __init__(self, scene: PedScene):
        if not scene.inds:
            raise KernelError("a pedigree needs at least one `ind`")
        people: dict[str, Person] = {}
        for d in scene.inds:
            m = IND_ID.fullmatch(d.id)
            if not m:
                raise KernelError(f"bad individual id '{d.id}' (generation numeral I to V, then the number: II3)", d.line)
            if d.id in people:
                raise KernelError(f"individual {d.id} is declared twice", d.line)
            people[d.id] = Person(d.id, ROMAN.index(m.group(1)) + 1, int(m.group(2)), d.sex, d.pheno, None, None,
                                  d.geno, d.carrier, d.line)
        self.order = sorted(people, key=lambda i: (people[i].gen, people[i].num))
        self.people = {i: people[i] for i in self.order}
        self.rows: dict[int, list[str]] = {}
        for i in self.order:
            self.rows.setdefault(self.people[i].gen, []).append(i)
        self.last = max(self.rows)

        pairs: dict[frozenset, Union] = {}
        for d in sorted(scene.inds, key=lambda d: d.line):
            if d.parents is None:
                continue
            for p in d.parents:
                if p not in people:
                    raise KernelError(f"{d.id}: parent {p} is not on the chart", d.line)
            a, b = (people[p] for p in d.parents)
            if a.id == b.id or sorted((a.sex, b.sex)) != ["female", "male"]:
                raise KernelError(f"{d.id}: the parents must be a man and a woman, got {a.id} ({a.sex}) and {b.id} ({b.sex})", d.line)
            me = people[d.id]
            if a.gen >= me.gen or b.gen >= me.gen:
                raise KernelError(f"{d.id}: parents must be of an earlier generation than their child", d.line)
            me.father, me.mother = (a.id, b.id) if a.sex == "male" else (b.id, a.id)
            self._couple(pairs, a, b, d.line).kids.append(d.id)
        for d in sorted(scene.mates, key=lambda d: d.line):
            for p in (d.a, d.b):
                if p not in people:
                    raise KernelError(f"mate: {p} is not on the chart", d.line)
            a, b = people[d.a], people[d.b]
            if a.id == b.id or (a.sex == b.sex and a.sex != "unknown"):
                raise KernelError(f"mate: a couple is a man and a woman, got {a.id} ({a.sex}) and {b.id} ({b.sex})", d.line)
            self._couple(pairs, a, b, d.line)
        pos = self.order.index
        self.unions = sorted(pairs.values(), key=lambda u: (pos(u.a), pos(u.b)))
        for u in self.unions:
            u.kids.sort(key=pos)
        self.kids: dict[str, list[str]] = {i: [] for i in self.order}
        for i in self.order:
            p = self.people[i]
            if not p.founder:
                self.kids[p.father].append(i)
                self.kids[p.mother].append(i)
        self._groups: dict[str, list[str]] | None = None

    def _couple(self, pairs: dict[frozenset, Union], a: Person, b: Person, line: int) -> Union:
        """Couples are drawn as neighbours of one row: nothing else can satisfy §4.1."""
        key = frozenset((a.id, b.id))
        if key not in pairs:
            if a.gen != b.gen:
                raise KernelError(f"{a.id} and {b.id} are a couple of two generations: such a chart is not supported", line)
            if abs(self.rows[a.gen].index(a.id) - self.rows[b.gen].index(b.id)) != 1:
                raise KernelError(f"{a.id} and {b.id} are a couple but do not stand next to each other: "
                                  "number a couple with neighbouring numbers", line)
            left, right = sorted((a, b), key=lambda p: p.num)
            pairs[key] = Union(left.id, right.id, [], line)
        return pairs[key]

    # ---- kinship

    def component(self, who: str) -> list[str]:
        """Everybody connected to ``who`` through parent-child links, in chart order."""
        if self._groups is None:
            root = {i: i for i in self.order}

            def find(i: str) -> str:
                while root[i] != i:
                    root[i] = root[root[i]]
                    i = root[i]
                return i

            for i in self.order:
                p = self.people[i]
                if not p.founder:
                    root[find(p.father)] = find(i)
                    root[find(p.mother)] = find(i)
            groups: dict[str, list[str]] = {}
            for i in self.order:
                groups.setdefault(find(i), []).append(i)
            self._groups = {i: members for members in groups.values() for i in members}
        return self._groups[who]

    def lineage(self, who: str) -> list[str]:
        """``who`` and all of their ancestors on the chart, in chart order."""
        seen, todo = {who}, [who]
        while todo:
            p = self.people[todo.pop()]
            for q in (p.father, p.mother) if not p.founder else ():
                if q not in seen:
                    seen.add(q)
                    todo.append(q)
        return [i for i in self.order if i in seen]

    def components(self) -> list[list[str]]:
        seen: dict[int, list[str]] = {}
        for i in self.order:
            seen.setdefault(id(self.component(i)), self.component(i))
        return list(seen.values())

    # ---- layout

    def layout(self) -> dict[str, Fraction]:
        """x of every symbol, in units of one symbol spacing, the leftmost at 0.

        A first pass puts every couple over the middle of its children (bottom row first) and then
        moves children right under parents that could not move left. A second pass repairs what
        the first left broken by pushing symbols right only, until the hard rules hold: neighbours
        of a row at least 1 apart in numbering order, the middle of a couple within half a unit of
        the span of its children. Pushing right only makes the repair monotone: it ends at the
        tightest valid chart to the right of the first pass, or it never ends, which means the
        numbering makes lines cross."""
        people, rows = self.people, self.rows
        x: dict[str, Fraction] = {}
        for n, i in enumerate(rows[self.last]):
            x[i] = Fraction(n)
        for g in range(self.last - 1, 0, -1):
            row = rows.get(g, [])
            want: dict[str, Fraction] = {}
            for u in self.unions:
                if people[u.a].gen == g and u.kids:
                    mid = (min(x[k] for k in u.kids) + max(x[k] for k in u.kids)) / 2
                    want.setdefault(u.a, mid - HALF)
                    want.setdefault(u.b, mid + HALF)
            first = next((n for n, i in enumerate(row) if i in want), None)
            if first is None:
                for n, i in enumerate(row):
                    x[i] = Fraction(n)
                continue
            prev: Fraction | None = None
            for i in row[first:]:
                x[i] = want[i] if prev is None else max(want.get(i, prev + 1), prev + 1)
                prev = x[i]
            for n, i in enumerate(reversed(row[:first]), 1):  # people left of the first couple with children
                x[i] = x[row[first]] - n
        for g in range(2, self.last + 1):
            row = rows.get(g, [])
            for u in self.unions:
                here = [k for k in u.kids if people[k].gen == g]
                if not here:
                    continue
                shift = (x[u.a] + x[u.b]) / 2 - (x[here[0]] + x[here[-1]]) / 2
                if shift > 0:
                    for i in row[row.index(here[0]):]:
                        x[i] += shift
        self._repair(x)
        low = min(x.values())
        x = {i: x[i] - low for i in self.order}
        self._verify(x)
        return x

    def _repair(self, x: dict[str, Fraction]) -> None:
        """Push right until the rules hold. A child is moved to the next quarter, not to the exact
        bound: with exact halves a man with two wives makes the pushes shrink for ever (his move
        drags the child of the first marriage half as far, which drags him again), on a grid the
        same chase ends after a few steps."""
        limit = max(x.values()) + 4 * len(x) + 4
        moved, sweeps = True, 0
        while moved:
            moved, sweeps = False, sweeps + 1
            if sweeps > 200 * len(x) + 200:
                raise KernelError("the chart could not be laid out: check the numbering of couples and children")
            for row in self.rows.values():
                for a, b in zip(row, row[1:]):
                    if x[b] < x[a] + 1:
                        x[b], moved = x[a] + 1, True
            for u in self.unions:
                if not u.kids:
                    continue
                first = min(u.kids, key=lambda k: x[k])
                last = max(u.kids, key=lambda k: x[k])
                mid = (x[u.a] + x[u.b]) / 2
                if mid < x[first] - HALF:  # the couple stands too far left of its children
                    x[u.a], moved = max(x[u.a], x[first] - 1), True
                    x[u.b] = max(x[u.b], x[u.a] + 1)
                elif mid > x[last] + HALF:  # the children stand too far left of the couple
                    x[last], moved = Fraction(ceil((mid - HALF) * 4), 4), True  # on a grid: see below
                if x[u.a] > limit or x[last] > limit:
                    raise KernelError(f"the chart cannot be drawn without crossing lines: the children of {u.a} and {u.b} "
                                      "are numbered across another family", self.people[u.kids[0]].line)

    def _verify(self, x: dict[str, Fraction]) -> None:
        """The properties of docs/V03-ARCH.md §4.1; a failure here is a bug of ``layout``."""
        ok = min(x.values()) == 0
        for row in self.rows.values():
            ok = ok and all(x[b] - x[a] >= 1 for a, b in zip(row, row[1:]))
        for u in self.unions:
            ok = ok and x[u.a] < x[u.b]
            ok = ok and not any(x[u.a] < x[i] < x[u.b] for i in self.rows[self.people[u.a].gen])
            if u.kids:
                mid = (x[u.a] + x[u.b]) / 2
                ok = ok and min(x[k] for k in u.kids) - HALF <= mid <= max(x[k] for k in u.kids) + HALF
        if not ok:
            raise KernelError("internal error: the pedigree layout broke its own rules")
