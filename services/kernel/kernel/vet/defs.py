r"""Names the board defines (2026-12-13, g09: 「$P_1=\left(\frac{1}{2}\right)^3\left(\frac{1}{2}\right)^2$」「$N=C_5^3$」「$P=N\times
P_1$」 were all open / unbound or premise: the board names its intermediate quantities, the calc block has other names
for them or none).

A **definition** is a claim ``X = e_1 = … = e_k`` (on a line of its own or as the next line of a default chain: the
compiler links consecutive eq lines) whose left side is a name nothing else binds
— a subscripted name (``P_1``, ``S_{10}`` with no calc function or ask behind it) or a single capital letter (``N``)
that is no calc name, no unknown of the basis and no unknown of a relation of the problem — and whose right sides are
constants that agree. Every definition of the same name in one call must give the same value, else the name defines
nothing. Lower-case letters are never defined (``x = 2`` is a solution, not a name).

With the definitions the claims that use the names are judged again (``X`` now means its value, so ``P = N\times P_1``
with the probability ask ``P`` is plain arithmetic). A claim that was not ok and now is takes the new verdict only when
every name it uses is **confirmed**:

* a definition of the name computes its value (``N = A_4^4\times A_2^2 = 48``, not just ``N = 48``) and that value is the
  value of a calc ask (a fact the kernel computed, not a ``dual`` disagreement), or
* an ok claim of the new pass uses the name together with something the basis binds (a calc name, an ask, ``P``):
  there the name's value met an independent reading of the problem.

Segments (2026-12-13, g11): a segment named by two points (``AB``, ``binds.Env.points``) that nothing binds is a name too
(``AB=\sqrt{5^2-3^2}=4`` defines AB and BA), and the lengths a diagram writes beside its segments (``Env.seg_labels``) are
definitions that compute nothing. Besides a bound name, an unknown the problem or a calc block pins (a given such as
「sinα=3/5，α为锐角」, a solved unknown) is the basis a line can meet. A definition never confirms the name it defines
(「AB=AC+BC=7」 with AC, BC given says only what the model meant by AB).

An unconfirmed name changes nothing (a definition that never meets the basis says only what the model meant by it),
and the new pass only turns ``open`` into ``ok``: it never makes a claim ``bad``, never clears a ``bad`` of the first pass
and never takes an ``ok`` away.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field, fields

import sympy as sp

from contracts import Claim, VetVerdict

from .binds import Env
from .claims import const_zero, pieces
from .latex_in import Piece, VetOpen, read


@dataclass
class DefEnv(Env):
    """``Env`` plus the defined names; records what a reading asks for (``hits``: defined names, ``basis``: a name the
    basis binds)."""

    defs: dict = field(default_factory=dict)  # key -> value
    hits: set = field(default_factory=set)
    basis: bool = False

    @classmethod
    def over(cls, env: Env, found: dict) -> "DefEnv":
        new = cls(**{f.name: getattr(env, f.name) for f in fields(Env)})
        new.defs = dict(found)
        new.table = {**env.table, **found}
        tag = "|".join(f"{k}={sp.srepr(v)}" for k, v in sorted(found.items()))
        new.fp = env.fp + ":" + hashlib.sha256(tag.encode("utf-8")).hexdigest()[:16]
        return new

    def explicit(self, key: str):
        if key in self.defs:
            self.hits.add(key)
        elif key in self.table:
            self.basis = True
        return super().explicit(key)

    def letter(self, name: str) -> sp.Expr:
        v = super().letter(name)
        if name not in self.defs and name not in ("e", "i") and not (isinstance(v, sp.Symbol) and v.name == name):
            self.basis = True
        return v

    def named(self, name: str) -> sp.Expr:
        v = super().named(name)
        if name not in self.defs and not (isinstance(v, sp.Symbol) and v.name == f"{name}__"):
            self.basis = True
        return v

    def subscripted(self, base: str, sub: str, arg) -> sp.Expr:
        v = super().subscripted(base, sub, arg)
        if f"{base}_{sub}" not in self.defs and not (isinstance(v, sp.Symbol) and "__" in v.name):
            self.basis = True
        return v

    def func(self, name: str):
        got = super().func(name)
        if got is not None:
            self.basis = True
        return got


def _fresh_key(head, env: Env) -> str | None:
    """The binding key of a left side that names nothing yet, or None."""
    if not isinstance(head, sp.Symbol):
        return None
    name = head.name
    if "__" in name:
        base, _, sub = name.partition("__")
        if not sub and len(base) == 2 and set(base) <= env.points:  # a segment named by its points (``AB__``)
            return None if base in env.table else base
        if not base or not sub or not sub.isalnum() or "__" in sub:
            return None
        key = f"{base}_{sub}"
        return None if key in env.table else key
    if len(name) != 1 or not ("A" <= name <= "Z"):
        return None
    if name in env.table or name in env.names or name in env.declared or env.funcs.get(name) is not None:
        return None
    if any(r.sym == head for r in env.refs) or head in env.givens or head in env.domains:
        return None
    return name


_LITERAL = re.compile(r"-?(?:\d+(?:\.\d+)?|\\[dt]?frac\{\d+\}\{\d+\})")


def _computed(sides: list) -> bool:
    """Does a definition compute its value (a right side that is more than one number literal)?"""
    return len(sides) > 2 or not _LITERAL.fullmatch(re.sub(r"\s+", "", getattr(sides[1], "text", "") or ""))


def definitions(claim_list: list[Claim], env: Env, defining: dict | None = None) -> tuple[dict, set]:
    """(key -> value of every name the claims define consistently, the keys of those with a definition that computes
    its value) (module docstring). ``defining`` (if given) collects claim id -> the key that claim defines."""
    found: dict[str, list] = {}
    computed: set[str] = set()
    broken: set[str] = set()
    for c in claim_list:
        if c.kind != "rel" or len(c.parts) != 1:
            continue
        try:
            segs = read(c.parts[0], env)
        except (VetOpen, RecursionError, ValueError, TypeError):
            continue
        if len(segs) != 1 or not isinstance(segs[0], Piece):
            continue
        p = segs[0]
        if not p.ops or any(op != "eq" for op in p.ops) or getattr(p, "unit_state", None):
            continue
        key = _fresh_key(p.sides[0].expr, env)
        if key is None:
            continue
        rest = [s.expr for s in p.sides[1:]]
        if any(not isinstance(v, sp.Expr) or v.free_symbols or v.has(sp.zoo, sp.nan, sp.I) for v in rest):
            broken.add(key)  # 「N = 2k」: not a value; the name stays what it was
            continue
        try:
            agree = all(const_zero(v - rest[0]) for v in rest[1:])
        except (VetOpen, TypeError, ValueError):
            agree = False
        if not agree:
            broken.add(key)
            continue
        found.setdefault(key, []).append(rest[0])
        if defining is not None:
            defining[c.id] = key
        if _computed(p.sides):
            computed.add(key)
    for key in list(found):  # AB = 4 says BA = 4 too
        if len(key) == 2 and set(key) <= env.points and key[::-1] not in env.table:
            found.setdefault(key[::-1], []).extend(found[key])
            if key in computed:
                computed.add(key[::-1])
            if key in broken:
                broken.add(key[::-1])
    for key, value in env.seg_labels.items():  # the lengths a diagram writes (``binds._diagram_lengths``)
        if key not in env.table:
            found.setdefault(key, []).append(value)
    out = {}
    for key, values in found.items():
        if key in broken:
            continue
        try:
            if all(const_zero(v - values[0]) for v in values[1:]):
                out[key] = values[0]
        except (VetOpen, TypeError, ValueError):
            continue
    return out, computed & set(out)


def _uses(c: Claim, env: DefEnv) -> tuple[set, bool]:
    r"""(the defined names a claim uses, does it also use something the basis pins: a bound name, or an unknown the
    problem or a calc block solves — ``\cos\alpha=\frac{AB}{AC}`` with 「已知sinα=3/5，且α为锐角」)."""
    env.hits, env.basis = set(), False
    pinned = set(env.givens) | {r.sym for r in env.refs}
    frees: set = set()
    try:
        for part in [*c.parts, *c.when]:
            for seg in read(part, env):
                for p in pieces(seg):
                    for side in p.sides:
                        frees |= getattr(side.expr, "free_symbols", set())
    except Exception:  # noqa: BLE001 - an unreadable claim uses nothing
        return set(), False
    return set(env.hits), env.basis or bool(frees & pinned)


def _a_calc_value(value, env: Env) -> bool:
    for got, model in env.facts.values():
        if model or not isinstance(got, sp.Expr) or got.free_symbols:
            continue
        try:
            if const_zero(got - value):
                return True
        except (VetOpen, TypeError, ValueError):
            continue
    return False


def apply(claim_list: list[Claim], out: list[VetVerdict], env: Env,
          judge: Callable[[Env], list[VetVerdict]]) -> None:
    """Upgrade the verdicts in ``out`` that the board's own definitions decide (module docstring). ``judge`` judges the
    whole call again against another environment."""
    defining: dict = {}
    found, computed = definitions(claim_list, env, defining)
    if not found:
        return
    denv = DefEnv.over(env, found)
    uses = [_uses(c, denv) for c in claim_list]
    if not any(names for names, _ in uses):
        return
    again = judge(denv)
    confirmed = {k for k, v in found.items() if k in computed and _a_calc_value(v, env)}
    for c, (names, basis), v in zip(claim_list, uses, again):
        if v.state == "ok" and basis:  # a definition never confirms the name it defines (「AB=AC+BC=7」 with AC, BC given)
            key = defining.get(c.id)
            confirmed |= names - {key, key[::-1] if key and len(key) == 2 else None}
    for i, ((names, _), v) in enumerate(zip(uses, again)):
        if names and v.state == "ok" and out[i].state == "open" and names <= confirmed:
            out[i] = v
