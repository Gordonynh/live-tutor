"""chem kernel: ``ChemScene`` -> ``KernelResult`` (docs/V02-ARCH.md §2.2, §4.2).

Pipeline: species (``chem_formula``: formula parser and the oxidation-state rule table) ->
coefficients (null space of the composition matrix: one row per element, one for charge) ->
electron bookkeeping (which element is reduced, which is oxidised, how many electrons move) ->
``ask`` measures -> ``prove`` relations -> ``check`` -> figure (terms, parts, three bridges).
Readings come from ``chem_reader`` and the name dictionary ``chem_names``.

``engine.Kernel`` routes every scene whose ``kind`` is ``chem`` to ``evaluate`` / ``holds``.

    evaluate(scene)                       -> KernelResult
    holds(scene, Call(fn="oxidant", args=["KMnO4"]))   -> True / False / None
    oxidation_tex("Fe3O4")                -> {"Fe": "+\\dfrac{8}{3}", "O": "-2"}
    balance("Cu + HNO3 -> Cu(NO3)2 + NO ^ + H2O")       -> [3, 8, 3, 2, 4]
    electrons("Cl2 + NaOH -> NaCl + NaClO + H2O")        -> 1
    is_balanced("2H2 + O2 = 2H2O")        -> True

Contract: bad input raises ``KernelError`` with the 1-based source ``line`` (the ``rxn`` line for
anything wrong with the reaction itself); arithmetic is exact (SymPy integers and rationals);
script text is never evaluated (formulas are cut by a regular expression, scalar expressions go
through the whitelist grammar of ``exprs``); every statement runs under ``op_timeout_s``.

What is and is not solved:

* Balancing needs a one-dimensional null space. None (cannot be balanced) is a ``KernelError``.
  More than one (KMnO4 + H2S + H2SO4, KMnO4 + H2O2 + H2SO4: atoms and charge leave two
  balancings) is settled by electron bookkeeping: states of an element found on both sides keep
  their atoms, the others pair up without crossing (``_state_rows``); the assumption is recorded
  as a warning. If that does not leave exactly one positive balancing (two reduction products in
  a free ratio) it is a ``KernelError``.
* A bridge is drawn only when each of its ends is one definite term. When the atoms that change
  are spread over several reactants or products (NH3 + O2: oxygen ends up in NO and in H2O) the
  bridge is left out of the figure with a warning, and so is the single-line bridge when one of
  its ends is such a reactant.
* Electron bookkeeping covers reactions in which exactly one element is reduced and exactly one
  is oxidised, each going from one oxidation state to one other. Disproportionation,
  comproportionation and several elements changing at once are a ``KernelError`` ("not
  supported"). A reaction in which nothing changes (acid + base) is solved without bridges.
* ``electrons`` (module function, not reachable from a script) counts the electrons of any
  balanced redox reaction by matching the atoms of each element in order of oxidation state.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

import sympy as sp

from contracts import Call, CheckResult, ChemBridge, ChemFig, ChemPart, ChemScene, ChemTerm, Fact, KernelResult, Proof, Run, SpeciesDecl

from . import chem_reader as cr
from . import reader_zh as rd
from .chem_formula import Formula, oxidation, parse, states
from .errors import KernelError, KernelTimeout
from .exprs import CONSTS, FUNCS, parse_scalar
from .guard import call_with_timeout

MEASURES = ("ox", "gain", "loss", "lcm", "coef", "transfer", "atoms", "val", "equation")
RELATIONS = ("reduced", "oxidized", "oxidant", "reductant", "conserved", "balanced", "eq")
SIDES = {"left": "l", "right": "r"}
ASK_NAME = re.compile(r"[a-z]\w*")
_CACHE_SIZE = 16


@dataclass
class Term:
    """One species of the reaction."""

    decl: SpeciesDecl
    f: Formula
    side: str  # "l" | "r"
    ox: tuple[sp.Rational, ...]  # per site of ``f``
    name: str  # Chinese name (the formula itself when the dictionary has none)
    coef: int = 0

    def count(self, el: str, state: sp.Rational | None = None) -> int:
        """Atoms of ``el`` in one formula unit (only those in oxidation state ``state`` if given)."""
        return sum(s.n for s, v in zip(self.f.sites, self.ox) if s.el == el and (state is None or v == state))

    def first_part(self, el: str, state: sp.Rational) -> int:
        return next(s.part for s, v in zip(self.f.sites, self.ox) if s.el == el and v == state)


@dataclass
class Change:
    """One element going from oxidation state ``old`` (reactants) to ``new`` (products)."""

    el: str
    old: sp.Rational
    new: sp.Rational
    n: int  # atoms that change, in the balanced equation
    src: list[int]  # reactants that hold the element in the old state (term indices)
    dst: list[int]  # products that hold it in the new state
    src_at: int = -1  # the reactant / product the bridge is drawn at, and whether the atoms that
    dst_at: int = -1  # change can only be that term's (see ``_pick``)
    src_sure: bool = True
    dst_sure: bool = True

    @property
    def gain(self) -> bool:
        return self.new < self.old

    @property
    def per(self) -> sp.Rational:
        return abs(self.new - self.old)

    @property
    def total(self) -> sp.Rational:
        return self.n * self.per


@dataclass
class Reaction:
    """One solved scene. ``values`` holds every numeric ask (exact)."""

    terms: list[Term]
    elements: list[str]
    by_id: dict[str, Term] = field(default_factory=dict)
    changes: dict[str, Change] = field(default_factory=dict)
    red: Change | None = None  # the element that gains electrons
    oxi: Change | None = None  # the element that loses them
    values: dict[str, sp.Expr] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def electrons(self) -> sp.Rational:
        if self.red is None:
            raise KernelError("no element changes its oxidation state: no electrons are transferred")
        return self.red.total

    def scalar(self, text: str) -> sp.Expr:
        return parse_scalar(text, lambda name: self.values.get(name))

    def term(self, name: str, src: str) -> Term:
        t = self.by_id.get(name) or next((t for t in self.terms if t.f.text == name), None)
        if t is None:
            raise KernelError(f"{src}: there is no species {name} in the reaction")
        return t

    def element(self, el: str, src: str) -> str:
        if el not in self.elements:
            raise KernelError(f"{src}: element {el} does not occur in the reaction")
        return el

    def atoms(self, el: str, side: str) -> int:
        return sum(t.coef * t.count(el) for t in self.terms if t.side == side)

    def is_balanced(self) -> bool:
        """Recount from the coefficients: every element and the charge, both sides."""
        charge = sum(t.coef * t.f.charge * (1 if t.side == "l" else -1) for t in self.terms)
        return charge == 0 and all(self.atoms(el, "l") == self.atoms(el, "r") for el in self.elements) and \
            all(t.coef > 0 for t in self.terms)


# ---------------------------------------------------------------- the reaction


def _terms(lhs: list[SpeciesDecl], rhs: list[SpeciesDecl], warnings: list[str]) -> list[Term]:
    if not lhs or not rhs:
        raise KernelError("a reaction needs at least one species on each side")
    terms: list[Term] = []
    for side, decls in (("l", lhs), ("r", rhs)):
        for d in decls:
            f = parse(d.formula)
            if any(t.f.id == f.id for t in terms):
                raise KernelError(f"species {d.formula} appears twice in the reaction")
            name, known = cr.species_name(f, d.tag)
            if not known:
                warnings.append(f"species {d.formula}: no Chinese name in the dictionary, it is read as the formula")
            terms.append(Term(decl=d, f=f, side=side, ox=oxidation(f), name=name))
    return terms


def _whole(vec: sp.Matrix) -> list[int]:
    """A null-space vector scaled to the smallest whole numbers, the first one positive."""
    vec = vec * sp.ilcm(*[sp.Rational(v).q for v in vec])
    vec = vec / sp.igcd(*[int(v) for v in vec])
    if next(v for v in vec if v != 0) < 0:
        vec = -vec
    return [int(v) for v in vec]


def _state_rows(terms: list[Term], elements: list[str]) -> tuple[list[list[int]], list[str]]:
    """Extra rows for an equation that atoms and charge leave open: the electron bookkeeping of
    school chemistry, written as conservation rows (and what each row assumes, for the warning).

    Per element, the atoms are sorted by oxidation state on each side:

    * a state found on both sides is a spectator and keeps its atoms (the sulfate of H2SO4 next
      to the sulfide that is oxidised; the oxide oxygen next to the peroxide that turns into O2);
    * the states found on one side only pair up in order, lowest with lowest: states of one
      element move towards each other and never cross (H2S + H2SO4: -2 -> 0 and +6 -> +4).
      With unequal numbers of them there is nothing to pair and no row is added.

    Each pair that carries its atoms across is one "electrons lost = electrons gained" account."""
    rows: list[list[int]] = []
    assumed: list[str] = []
    for el in elements:
        left = sorted({v for t in terms if t.side == "l" for s, v in zip(t.f.sites, t.ox) if s.el == el})
        right = sorted({v for t in terms if t.side == "r" for s, v in zip(t.f.sites, t.ox) if s.el == el})
        if len(set(left) | set(right)) < 2:
            continue  # one state only: the element row already says it

        def row(a: sp.Rational, b: sp.Rational) -> list[int]:
            return [t.count(el, a) if t.side == "l" else -t.count(el, b) for t in terms]

        both = [v for v in left if v in right]
        only_l, only_r = [v for v in left if v not in right], [v for v in right if v not in left]
        for v in both:
            rows.append(row(v, v))
            assumed.append(f"{el} in state {cr.ox_tex(v)} does not change")
        if len(only_l) == len(only_r) and len(only_l) > 1:
            for a, b in zip(only_l, only_r):
                rows.append(row(a, b))
                assumed.append(f"{el} goes from {cr.ox_tex(a)} to {cr.ox_tex(b)}")
    return rows, assumed


def _balance(terms: list[Term], elements: list[str]) -> tuple[list[int], str | None]:
    """Smallest positive whole coefficients: the null space of the composition matrix (one row
    per element, one for the charge). When that leaves more than one balancing, the electron
    bookkeeping rows of ``_state_rows`` are added; the second value then says what was assumed."""
    rows = [[(1 if t.side == "l" else -1) * t.count(el) for t in terms] for el in elements]
    rows.append([(1 if t.side == "l" else -1) * t.f.charge for t in terms])
    null = sp.Matrix(rows).nullspace()
    if not null:
        raise KernelError("the equation cannot be balanced: no set of coefficients conserves every element and the charge")
    basis = None
    if len(null) > 1:
        extra, assumed = _state_rows(terms, elements)
        picked = sp.Matrix(rows + extra).nullspace() if extra else []
        coefs = _whole(picked[0]) if len(picked) == 1 else []
        if not coefs or any(k <= 0 for k in coefs):
            raise KernelError(f"the equation has {len(null)} independent balancings, so its coefficients are not determined "
                              "by conservation of atoms and charge alone, and electron bookkeeping (states on both sides "
                              "stay, the others pair up without crossing) does not single one out")
        basis = (f"atoms and charge alone allow {len(null)} independent balancings; the coefficients are the ones in which "
                + ", ".join(dict.fromkeys(assumed)))
        return coefs, basis
    coefs = _whole(null[0])
    if any(k <= 0 for k in coefs):
        raise KernelError("the equation cannot be balanced with positive coefficients "
                          f"(conservation gives {', '.join(str(k) for k in coefs)}): a species is on the wrong side or takes no part")
    return coefs, basis


def _changes(terms: list[Term], elements: list[str]) -> dict[str, Change]:
    """Per element: how many atoms leave which oxidation state and arrive in which. Raises for
    anything but one departure state and one arrival state per element."""
    out: dict[str, Change] = {}
    for el in elements:
        delta: dict[sp.Rational, int] = {}
        for t in terms:
            for s, v in zip(t.f.sites, t.ox):
                if s.el == el:
                    delta[v] = delta.get(v, 0) + (-1 if t.side == "l" else 1) * t.coef * s.n
        old = [v for v, d in delta.items() if d < 0]
        new = [v for v, d in delta.items() if d > 0]
        if not old and not new:
            continue
        if len(old) != 1 or len(new) != 1:
            if len(new) > 1 and len(old) == 1 and min(new) < old[0] < max(new):
                kind = f"disproportionation of {el} (one oxidation state goes to a higher and a lower one)"
            elif len(old) > 1 and len(new) == 1 and min(old) < new[0] < max(old):
                kind = f"comproportionation of {el} (two oxidation states meet in one)"
            else:
                kind = f"more than one change of oxidation state of {el}"
            raise KernelError(f"{kind} is not supported: electron bookkeeping needs one reduced and one oxidised "
                              "element, each with a single change")
        v, w = old[0], new[0]
        ch = Change(el=el, old=v, new=w, n=delta[w],
                    src=[i for i, t in enumerate(terms) if t.side == "l" and t.count(el, v)],
                    dst=[i for i, t in enumerate(terms) if t.side == "r" and t.count(el, w)])
        ch.src_at, ch.src_sure = _pick(terms, ch.src, el, v, ch.n)
        ch.dst_at, ch.dst_sure = _pick(terms, ch.dst, el, w, ch.n)
        out[el] = ch
    return out


def _pick(terms: list[Term], idx: list[int], el: str, state: sp.Rational, n: int) -> tuple[int, bool]:
    """Which of the terms ``idx`` (all hold ``el`` in ``state``) the ``n`` changing atoms belong to:
    (term, sure?). One candidate is sure. With several, some hold atoms that only pass through
    (the sulfate of H2SO4 next to the water made from H2O2); if exactly one candidate holds exactly
    ``n`` atoms it is taken, otherwise no single term is right: (first candidate, False), and the
    bridge that would end there is not drawn."""
    if len(idx) == 1:
        return idx[0], True
    held = [terms[i].coef * terms[i].count(el, state) for i in idx]
    exact = [i for i, k in zip(idx, held) if k == n]
    if sum(held) != n and len(exact) == 1:
        return exact[0], True
    return idx[0], False


def _matched_electrons(terms: list[Term], elements: list[str]) -> sp.Rational:
    """Electrons transferred in a balanced reaction of any type. For each element the atoms of the
    two sides are paired in order of oxidation state (the pairing with the least total change, the
    textbook rule that states of one element move towards each other and never cross); the
    electrons lost are the sum of the rises."""
    lost = sp.Integer(0)
    for el in elements:
        sides: dict[str, list[list]] = {"l": [], "r": []}
        for t in terms:
            for s, v in zip(t.f.sites, t.ox):
                if s.el == el:
                    sides[t.side].append([v, t.coef * s.n])
        left, right = (sorted(sides[k], key=lambda p: p[0]) for k in ("l", "r"))
        i = j = 0
        while i < len(left) and j < len(right):
            k = min(left[i][1], right[j][1])
            if right[j][0] > left[i][0]:
                lost += k * (right[j][0] - left[i][0])
            left[i][1] -= k
            right[j][1] -= k
            i += left[i][1] == 0
            j += right[j][1] == 0
    return lost


def _reaction(lhs: list[SpeciesDecl], rhs: list[SpeciesDecl], bookkeeping: bool = True) -> Reaction:
    warnings: list[str] = []
    terms = _terms(lhs, rhs, warnings)
    elements = list(dict.fromkeys(s.el for t in terms for s in t.f.sites))
    rx = Reaction(terms=terms, elements=elements, by_id={t.f.id: t for t in terms}, warnings=warnings)
    coefs, basis = _balance(terms, elements)
    for t, k in zip(terms, coefs):
        t.coef = k
    if basis:
        warnings.append(basis)
    if not rx.is_balanced():
        raise RuntimeError("chem kernel: the coefficients from the null space do not balance the equation")
    if not bookkeeping:
        return rx
    rx.changes = _changes(terms, elements)
    gains = [c for c in rx.changes.values() if c.gain]
    losses = [c for c in rx.changes.values() if not c.gain]
    if not rx.changes:
        return rx  # not a redox reaction: balanced, no bridges
    if len(gains) != 1 or len(losses) != 1:
        many = gains if len(gains) > 1 else losses
        what = "reduced" if len(gains) > 1 else "oxidised"
        raise KernelError(f"more than one element is {what} ({', '.join(c.el for c in many)}): not supported, electron "
                          "bookkeeping needs one reduced and one oxidised element, each with a single change")
    rx.red, rx.oxi = gains[0], losses[0]
    if rx.red.total != rx.oxi.total or rx.red.total != _matched_electrons(terms, elements):
        raise RuntimeError(f"chem kernel: electrons gained ({rx.red.total}) and lost ({rx.oxi.total}) differ")
    for c in (rx.red, rx.oxi):
        for where, idx, sure, state in (("reactants", c.src, c.src_sure, c.old), ("products", c.dst, c.dst_sure, c.new)):
            if not sure:
                names = ", ".join(terms[i].f.text for i in idx)
                warnings.append(f"bridge({c.el}): not drawn, the {c.el} atoms that change are spread over several {where} "
                                f"in oxidation state {cr.ox_tex(state)} ({names}) and a bridge has one end on each side")
    if not (rx.red.src_sure and rx.oxi.src_sure):
        c = rx.oxi if not rx.oxi.src_sure else rx.red
        warnings.append(f"wire: not drawn, the {c.el} atoms that change are spread over several reactants "
                        f"({', '.join(terms[i].f.text for i in c.src)})")
    return rx


# ---------------------------------------------------------------- measures and relations


def _leaves(c: Call, lo: int, hi: int | None = None) -> list[str]:
    hi = lo if hi is None else hi
    if not lo <= len(c.args) <= hi or not all(isinstance(a, str) for a in c.args) or c.kw:
        raise KernelError(f"wrong arguments: {rd.show_term(c)}")
    return list(c.args)


def _measure(rx: Reaction, c: Call) -> tuple[str, sp.Expr | None, dict]:
    """(fact kind, exact value or None, form) of one ``ask``."""
    fn, src = c.fn, rd.show_term(c)
    if fn == "ox":
        el, name = _leaves(c, 2)
        t = rx.term(name, src)
        found = states(t.f, el)
        if not found:
            raise KernelError(f"{src}: {t.f.text} contains no {el}")
        if len(found) > 1:
            raise KernelError(f"{src}: {el} has more than one oxidation state in {t.f.text} ({', '.join(str(v) for v in found)})")
        return "oxstate", found[0], cr.ox_form(found[0])
    if fn in ("gain", "loss"):
        a = _leaves(c, 1, 2)
        el = rx.element(a[0], src)
        ch = rx.changes.get(el)
        if ch is None or ch.gain != (fn == "gain"):
            raise KernelError(f"{src}: {el} is not {'reduced' if fn == 'gain' else 'oxidised'} in this reaction")
        v = ch.per
        if len(a) == 2:
            t = rx.term(a[1], src)
            k = t.count(el, ch.old if t.side == "l" else ch.new)
            if not k:
                raise KernelError(f"{src}: {el} does not change its oxidation state in {t.f.text}")
            v = ch.per * k
    elif fn == "lcm":
        a = _leaves(c, 2, 8)
        nums = [rx.scalar(x) for x in a]
        for x, n in zip(a, nums):
            if not (n.is_Integer and n > 0):
                raise KernelError(f"{src}: lcm needs positive whole numbers, {x} is {n}")
        v = sp.ilcm(*nums)
    elif fn == "coef":
        v = sp.Integer(rx.term(_leaves(c, 1)[0], src).coef)
    elif fn == "transfer":
        _leaves(c, 0)
        v = rx.electrons
    elif fn == "atoms":
        el, where = _leaves(c, 2)
        rx.element(el, src)
        if where in SIDES:
            v = sp.Integer(rx.atoms(el, SIDES[where]))
        else:
            t = rx.term(where, src)
            if not t.count(el):
                raise KernelError(f"{src}: {t.f.text} contains no {el}")
            v = sp.Integer(t.coef * t.count(el))
    elif fn == "val":
        v = rx.scalar(_leaves(c, 1)[0])
    elif fn == "equation":
        _leaves(c, 0)
        sides = tuple([(t.coef, t.f, t.decl.state, t.name) for t in rx.terms if t.side == s] for s in ("l", "r"))
        return "equation", None, cr.equation_form(sides)
    else:
        raise KernelError(f"unknown measure {fn}() in a chem figure")
    v = sp.nsimplify(v)
    kind, form, exact = cr.number_form(v)
    if not exact:
        rx.warnings.append(f"{src}: no exact reading for {v}, spoken form is approximate")
    return kind, v, form


def _relation(rx: Reaction, c: Call) -> bool | None:
    fn, src = c.fn, rd.show_term(c)
    if fn in ("reduced", "oxidized"):
        ch = rx.changes.get(rx.element(_leaves(c, 1)[0], src))
        return ch is not None and ch.gain == (fn == "reduced")
    if fn in ("oxidant", "reductant"):
        t = rx.term(_leaves(c, 1)[0], src)
        ch = rx.red if fn == "oxidant" else rx.oxi
        if ch is None or rx.terms.index(t) not in ch.src:
            return False
        return rx.terms.index(t) == ch.src_at if ch.src_sure else None  # None: cannot tell which reactant acts
    if fn == "conserved":
        _leaves(c, 0)
        return True if rx.red is None else bool(rx.red.total == rx.oxi.total)
    if fn == "balanced":
        _leaves(c, 0)
        return rx.is_balanced()
    if fn == "eq":
        a, b = (rx.scalar(x) for x in _leaves(c, 2))
        return bool(sp.simplify(a - b) == 0)
    raise KernelError(f"unknown relation {fn}() in a chem figure")


def _reading(rx: Reaction, c: Call) -> tuple[str, str]:
    """(spoken, board) of a relation that ``_relation`` accepted."""
    fn = c.fn
    if fn in ("reduced", "oxidized"):
        return cr.change_reading(c.args[0], fn == "reduced")
    if fn in ("oxidant", "reductant"):
        t = rx.term(c.args[0], rd.show_term(c))
        return cr.agent_reading(t.f, t.name, fn == "oxidant")
    if fn == "conserved":
        return cr.CONSERVED
    if fn == "balanced":
        return cr.BALANCED
    forms = [cr.number_form(sp.nsimplify(rx.scalar(x)))[1] for x in c.args]
    return rd.space_latin(f"{forms[0]['spoken']}等于{forms[1]['spoken']}"), f"${forms[0]['latex']}={forms[1]['latex']}$"


# ---------------------------------------------------------------- figure


def _figure(rx: Reaction, arrow: str) -> ChemFig:
    terms = []
    for t in rx.terms:
        ox_at = {s.part: cr.ox_tex(v) for s, v in zip(t.f.sites, t.ox)}
        terms.append(ChemTerm(id=t.f.id, side=t.side, coef=t.coef, tag=t.decl.tag, state=t.decl.state,
                              parts=[ChemPart(s=s, el=el, ox=ox_at.get(i)) for i, (s, el) in enumerate(t.f.parts)]))
    bridges: list[ChemBridge] = []
    if rx.red is not None and rx.oxi is not None:
        def at(c: Change, i: int, state: sp.Rational) -> tuple[int, int]:
            return i, rx.terms[i].first_part(c.el, state)

        # A bridge has exactly one end on each side. When the atoms that change sit in several
        # terms (the oxygen of NH3 + O2 ends up in NO and in H2O) no single end is right, so the
        # bridge is left out; `show R.bridge(O)` is then a compile error instead of a wrong drawing.
        red, oxi = rx.red, rx.oxi
        if red.src_sure and red.dst_sure:
            bridges.append(ChemBridge(
                id=f"bridge({red.el})", style="double", src=at(red, red.src_at, red.old), dst=at(red, red.dst_at, red.new),
                above=True, label=[Run(t="text", s="得到 "), Run(t="math", s=cr.electrons_tex(red.n, red.per))]))
        if oxi.src_sure and oxi.dst_sure:
            bridges.append(ChemBridge(
                id=f"bridge({oxi.el})", style="double", src=at(oxi, oxi.src_at, oxi.old), dst=at(oxi, oxi.dst_at, oxi.new),
                above=False, label=[Run(t="text", s="失去 "), Run(t="math", s=cr.electrons_tex(oxi.n, oxi.per))]))
        if oxi.src_sure and red.src_sure:
            bridges.append(ChemBridge(
                id="wire", style="single", src=at(oxi, oxi.src_at, oxi.old), dst=at(red, red.src_at, red.old),
                above=True, label=[Run(t="math", s=f"{rd.latex(rx.electrons)}e^-")]))
    return ChemFig(kind="chem", terms=terms, arrow=arrow, bridges=bridges)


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


_cache: dict[str, tuple[Reaction, KernelResult]] = {}


def _solve(scene: ChemScene, op_timeout_s: float | None) -> tuple[Reaction, KernelResult]:
    key = scene.model_dump_json()
    hit = _cache.get(key)
    if hit:
        return hit
    t0 = time.perf_counter()
    run = lambda label, line, fn: _guarded(label, line, fn, op_timeout_s)  # noqa: E731
    rxn = scene.rxn
    rx: Reaction = run("rxn", rxn.line, lambda: _reaction(rxn.lhs, rxn.rhs))
    taken = set(rx.by_id) | set(rx.elements) | set(SIDES)

    def fresh(name: str, line: int) -> None:
        if not ASK_NAME.fullmatch(name) or name in CONSTS or name in FUNCS or name in SIDES:
            raise KernelError(f"bad name '{name}' (a lower-case letter, then letters, digits or _)", line)
        if name in taken:
            raise KernelError(f"name {name} is defined twice", line)
        taken.add(name)

    facts: dict[str, Fact] = {}
    for d in scene.asks:
        fresh(d.name, d.line)
        kind, v, form = run(f"ask {d.name}", d.line, lambda d=d: _measure(rx, d.expr))
        if v is not None:
            rx.values[d.name] = v
        facts[d.name] = Fact(name=d.name, kind=kind, expr=rd.show_term(d.expr), deg=None, **form)
    for t in rx.terms:  # every species and every element can be named in a slot
        facts[t.f.id] = Fact(name=t.f.id, kind="species", expr=t.f.text, exact=t.f.text, latex=cr.ce(t.f.ce),
                             spoken=t.name, float=None, deg=None)
    for el in rx.elements:  # a species that is a bare atom (Fe, Cu) keeps its species fact
        facts.setdefault(el, Fact(name=el, kind="element", expr=el, exact=el, latex=cr.ce(el),
                                  spoken=cr.element_name(el), float=None, deg=None))

    proofs: dict[str, Proof] = {}
    for d in scene.proves:
        fresh(d.name, d.line)
        if d.expr.fn not in RELATIONS:
            raise KernelError(f"unknown relation {d.expr.fn}() in a chem figure", d.line)
        verdict = run(f"prove {d.name}", d.line, lambda d=d: _relation(rx, d.expr))
        say, board = run(f"prove {d.name}", d.line, lambda d=d: _reading(rx, d.expr))
        proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), spoken=say, board=board,
                               status={True: "proved", False: "refuted", None: "unknown"}[verdict])

    checks: dict[str, CheckResult] = {}
    for d in scene.checks:
        if d.name not in rx.values:
            raise KernelError(f"check {d.name}: there is no numeric ask named {d.name}", d.line)
        got = rx.values[d.name]
        want = run(f"check {d.name}", d.line, lambda d=d: sp.nsimplify(rx.scalar(d.expr)))
        same = bool(sp.simplify(got - want) == 0)
        if not same:
            rx.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
        checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same)

    result = KernelResult(name=scene.name, fig=run("figure", rxn.line, lambda: _figure(rx, rxn.arrow)),
                          pts_exact={}, params={}, facts=facts, proofs=proofs, checks=checks,
                          warnings=list(rx.warnings), elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))
    if len(_cache) >= _CACHE_SIZE:
        _cache.pop(next(iter(_cache)), None)
    _cache[key] = (rx, result)
    return rx, result


def evaluate(scene: ChemScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> chem`` block: parse the skeleton, assign oxidation states, balance,
    then asks, proves, checks in source order and the figure (terms, parts, bridges)."""
    scene = scene if isinstance(scene, ChemScene) else ChemScene.model_validate(scene)
    return _solve(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: ChemScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Three-valued test of a chem relation (``reduced``, ``oxidized``, ``oxidant``,
    ``reductant``, ``conserved``, ``balanced``, ``eq``) in the solved scene. ``None`` (unknown)
    only for ``oxidant`` / ``reductant`` when several reactants hold the element in the state
    that changes, so the kernel cannot tell which of them acts."""
    scene = scene if isinstance(scene, ChemScene) else ChemScene.model_validate(scene)
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    rx = _solve(scene, op_timeout_s)[0]
    return _guarded(f"holds {rd.show_term(rel)}", None, lambda: _relation(rx, rel), op_timeout_s)


# ---------------------------------------------------------------- helpers on plain text

_ARROW = re.compile(r"\s(->|<=>|=)\s")
_SPECIES = re.compile(r"^(\d+)?\s*(\S+?)(?:\(([一-鿿]+|aq|s|l|g)\))?(?:\s+([\^v]))?$")


def read_equation(text: str) -> tuple[list[tuple[int, SpeciesDecl]], list[tuple[int, SpeciesDecl]], str]:
    """``2KMnO4 + 16HCl(浓) = 2KCl + 5Cl2 ^ + …`` -> (left, right, arrow), each side a list of
    (coefficient, species); a missing coefficient is 1. The spelling is that of the ``rxn`` line
    (V02-ARCH §2.2): blanks around the arrow and around the ``+`` between species."""
    m = _ARROW.search(text)
    if not m:
        raise KernelError(f"cannot read equation '{text}': it needs ->, = or <=> with blanks around it")
    sides = []
    for side in (text[: m.start()], text[m.end():]):
        out = []
        for tok in re.split(r"\s\+\s", side.strip()):
            sm = _SPECIES.match(tok.strip())
            if not sm:
                raise KernelError(f"cannot read species '{tok.strip()}' in equation '{text}'")
            state = {"^": "gas", "v": "ppt", None: None}[sm.group(4)]
            out.append((int(sm.group(1) or 1), SpeciesDecl(formula=sm.group(2), tag=sm.group(3), state=state)))
        sides.append(out)
    return sides[0], sides[1], m.group(1)


def oxidation_tex(formula: str) -> dict[str, str]:
    """Element -> LaTeX of its oxidation state in ``formula`` (``+7``, ``-1``, ``0``,
    ``+\\dfrac{8}{3}``). An element with two states in one formula lists both: NH4NO3 gives
    ``{"N": "-3,\\ +5", …}``."""
    f = parse(formula)
    return {el: ",\\ ".join(cr.ox_tex(v) for v in states(f, el)) for el in f.atoms}


def balance(text: str) -> list[int]:
    """Coefficients of an unbalanced skeleton (``lhs -> rhs``), in the order written. Works for
    any reaction type; raises ``KernelError`` when the null space is not one-dimensional."""
    left, right, _ = read_equation(text)
    rx = _reaction([d for _, d in left], [d for _, d in right], bookkeeping=False)
    return [t.coef for t in rx.terms]


def electrons(text: str) -> sp.Rational:
    """Electrons transferred when the reaction ``text`` runs once with its smallest whole
    coefficients (0 if nothing changes its oxidation state). Any reaction type."""
    left, right, _ = read_equation(text)
    rx = _reaction([d for _, d in left], [d for _, d in right], bookkeeping=False)
    return _matched_electrons(rx.terms, rx.elements)


def is_balanced(text: str) -> bool:
    """Does an equation written *with* its coefficients conserve every element and the charge?
    (``2H2 + O2 = 2H2O`` -> True; the coefficients need not be the smallest ones.)"""
    left, right, _ = read_equation(text)
    count: dict[str, int] = {}
    charge = 0
    for side, items in ((1, left), (-1, right)):
        for k, d in items:
            f = parse(d.formula)
            charge += side * k * f.charge
            for el, n in f.atoms.items():
                count[el] = count.get(el, 0) + side * k * n
    return charge == 0 and not any(count.values())
