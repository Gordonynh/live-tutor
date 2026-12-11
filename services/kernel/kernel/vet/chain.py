"""Derivation chains and solution sets (docs/V05-ARCH.md §2.4.4, revisions 2 and 3).

A chain is the run of ``eq`` lines the compiler links with ``Claim.prev``. A step is judged against
the chain's *anchor*: the solution set the chain is supposed to keep. The anchor comes from the
basis (a calc ``solve`` set, a ``prove`` relation, a relation of the problem text) when the head — or a
later step — matches it; then the chain is *anchored* and an equivalent step is ``ok``. A head that
matches nothing is ``open`` / ``premise`` and only fixes a relative anchor (its own set): the steps
after it are at best ``open`` / ``premise`` until one of them matches the basis again (premise
anchoring: a copied-wrong head never yields a green tick).

Comparing a step's solution set T with the anchor A:

* T = A → equivalent;
* T ⊋ A → extra roots (squaring, multiplying by an expression): ``open`` / ``needs_check``; the anchor
  stays, so a later step that drops the extra roots is equivalent again;
* A ⊄ T → a root was lost: ``bad`` ("丢掉了解 x=3").

When a set cannot be computed in closed form the step falls back to substitution (a known root of
the step before must satisfy this step, a known root of this step should satisfy the one before) and
is at best ``open`` / ``needs_check``. Identities and pure arithmetic hold on their own and pass the
chain's context through unchanged; a ``bad`` step does not spread (the next step is compared with it
as an unanchored head).
"""

from __future__ import annotations

from dataclasses import dataclass

import sympy as sp

from ..guard import call_with_timeout

SOLVE_S = 0.3
_REL = {"eq": sp.Eq, "ne": sp.Ne, "lt": sp.Lt, "le": sp.Le, "gt": sp.Gt, "ge": sp.Ge}


@dataclass(frozen=True)
class Ctx:
    """What a chain step hands to the next one."""

    syms: tuple = ()
    truth: object = None  # this step's solution set (None = not computed)
    anchor: object = None  # the set the chain should keep
    anchored: bool = False  # the anchor comes from the basis (and every step since was equivalent)
    node: object = None  # this step's relation (latex_in Piece / Group), for substitution and the rewrite rule
    rels: tuple = ()  # its atomic relations when it is a single plain relation
    broken: bool = False  # the step could not be read: nothing after it can lean on it


BROKEN = Ctx(broken=True)


def atom_truth(op: str, lhs, rhs, sym: sp.Symbol, dom):
    """Solution set of one relation over ``dom`` (None when SymPy has no closed form)."""
    if op == "in":
        if lhs != sym or not isinstance(rhs, sp.Set):
            return None
        return sp.Intersection(rhs, dom)
    if op not in _REL:
        return None
    if op == "eq":
        s = sp.solveset(lhs - rhs, sym, sp.S.Reals)
    elif op == "ne":
        s = sp.Complement(sp.S.Reals, sp.solveset(lhs - rhs, sym, sp.S.Reals))
    else:
        s = sp.solveset(_REL[op](lhs, rhs), sym, sp.S.Reals)
    return nice(sp.Intersection(s, dom))


def nice(s):
    """Keep a set only in forms we can compare: finite sets of real numbers, intervals, their unions,
    the empty set, the reals, (finite) ranges of integers. Anything else (ConditionSet, ImageSet…) → None."""
    if s is None or not isinstance(s, sp.Set):
        return None
    if isinstance(s, sp.Range):
        if s.is_finite_set and s.size is not sp.oo and len(s) <= 500:
            return sp.FiniteSet(*list(s))
        return s
    if s in (sp.S.EmptySet, sp.S.Reals, sp.S.Integers, sp.S.Naturals, sp.S.Naturals0):
        return s
    if isinstance(s, sp.FiniteSet):
        return s if all(x.is_number and x.is_real is not False and not x.has(sp.I) for x in s) else None
    if isinstance(s, sp.Interval):
        return s if s.start.is_number and s.end.is_number else None
    if isinstance(s, sp.Union):
        return s if all(nice(a) is not None for a in s.args) else None
    return None


def same_number(a, b) -> bool:
    if a == b:
        return True
    d = a - b
    try:
        if sp.simplify(d) == 0:
            return True
        v = sp.N(d, 40)
        return bool(v.is_number and abs(v) < sp.Float("1e-30"))
    except (TypeError, ValueError):
        return False


def compare(t, a) -> tuple[str | None, object]:
    """(equal | superset | lost | differ | None, the lost part or None). None = cannot tell."""
    if t is None or a is None:
        return None, None
    if isinstance(t, sp.FiniteSet) and isinstance(a, sp.FiniteSet):
        lost = [x for x in a if not any(same_number(x, y) for y in t)]
        extra = [y for y in t if not any(same_number(x, y) for x in a)]
        if lost:
            return ("lost" if not extra else "differ"), sp.FiniteSet(*lost)
        return ("superset" if extra else "equal"), None
    try:
        lost = sp.Complement(a, t)
        extra = sp.Complement(t, a)
    except (TypeError, ValueError, NotImplementedError):
        return None, None
    if isinstance(lost, sp.Complement) or isinstance(extra, sp.Complement):
        return None, None
    if lost != sp.S.EmptySet:
        return ("lost" if extra == sp.S.EmptySet else "differ"), lost
    return ("superset" if extra != sp.S.EmptySet else "equal"), None


def show_value(v) -> str:
    return sp.sstr(v)


def show_set(sym, s) -> str:
    """A solution set in plain words (no LaTeX): 「x=1 或 x=3」, 「x∈(1, 4)」, 「无解」."""
    name = str(sym)
    if s == sp.S.EmptySet:
        return "无解"
    if isinstance(s, sp.FiniteSet):
        return " 或 ".join(f"{name}={show_value(x)}" for x in sorted(s, key=lambda x: float(sp.N(x))))
    if s == sp.S.Reals:
        return f"{name} 取任意实数"

    def iv(i):
        lo = "-∞" if i.start == -sp.oo else show_value(i.start)
        hi = "+∞" if i.end == sp.oo else show_value(i.end)
        return f"{'(' if i.left_open else '['}{lo}, {hi}{')' if i.right_open else ']'}"

    if isinstance(s, sp.Interval):
        return f"{name}∈{iv(s)}"
    if isinstance(s, sp.Union):
        return f"{name}∈" + "∪".join(iv(a) if isinstance(a, sp.Interval) else show_value(a) for a in s.args)
    return f"{name}∈{show_value(s)}"


def solve_guarded(fn, seconds: float = SOLVE_S):
    try:
        return call_with_timeout(fn, seconds, "vet solveset")
    except Exception:  # noqa: BLE001 - no closed form in time: the caller falls back
        return None


def same_relation(rels_a: tuple, rels_b: tuple) -> bool:
    """Sound shortcut for equivalence without solving: one relation each, ``Lb - Rb = c·(La - Ra)`` with a
    non-zero constant c (positive for the same inequality direction, negative for the flipped one)."""
    if len(rels_a) != 1 or len(rels_b) != 1:
        return False
    (oa, la, ra), (ob, lb, rb) = rels_a[0], rels_b[0]
    if oa not in _REL or ob not in _REL:
        return False
    da, db = la - ra, lb - rb
    if da == 0:
        return False
    try:
        c = sp.simplify(db / da)
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    if not c.is_number or c == 0 or c.has(sp.I, sp.zoo, sp.nan):
        return False
    flip = {"lt": "gt", "gt": "lt", "le": "ge", "ge": "le", "eq": "eq", "ne": "ne"}
    if c.is_positive:
        return oa == ob
    return flip[oa] == ob
