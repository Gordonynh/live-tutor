"""Seeded sample points for the numeric identity test (docs/V05-ARCH.md §2.4.4, TEACH §20.2.4 item 1).

Twenty points inside each symbol's domain, from a fixed seed (``SEED``), so the verdict is the same on
every run and every machine:

* real: uniform on [-7.3, 7.3];  int > 0: 1..20;  int: -20..20;  pos: (0.1, 9);  nonneg: [0, 9];
* a narrower domain (``var n int > 2``) filters the draws;
* FIX5 #9: before the draws, a fixed set of spread points far outside that window (±10.4 … ±1000.3, a
  log-spaced ladder, ints up to 999), so ``|x-10| = 10-x`` or ``\\lfloor n/21 \\rfloor = 0`` is not taken for
  an identity because it holds on [-7.3, 7.3] / 1..20;
* a point where a denominator is near zero (|den| < 1e-6) or a side is not a finite real number
  (``sqrt`` of a negative, ``ln`` of 0) is replaced by a fresh draw.

Values are evaluated with mpmath at 30 digits (``evalf(30, subs=…)``, never ``lambdify``, which
generates code); two sides agree when ``|L − R| ≤ 1e-9 · max(1, |L|, |R|)``.
"""

from __future__ import annotations

import random

import sympy as sp

SEED = 20261211
POINTS = 20
TRIES = 400
DIGITS = 30
_TOL = sp.Float("1e-9", DIGITS)
_DEN = sp.Float("1e-6", DIGITS)


_SPREAD = {
    "real": ("10.37", "-10.73", "23.9", "-31.4", "57.3", "-100.7", "131.1", "-263.9", "523.9", "-1000.3", "0.0137",
             "-0.371"),
    "int": ("23", "-29", "57", "-101", "250", "-511", "999", "-1000"),
    "int+": ("21", "23", "57", "101", "250", "511", "999"),
    "pos": ("10.37", "23.9", "57.3", "131.1", "523.9", "1000.3", "0.0137"),
    "nonneg": ("0", "10.37", "23.9", "131.1", "1000.3", "0.0137"),
}


def _spread(kind: str, dom) -> list[sp.Rational]:
    """The fixed far points of a domain (FIX5 #9), the ones the domain contains."""
    if kind == "int":
        key = "int+" if dom.is_subset(sp.Interval(1, sp.oo)) else "int"
    else:
        key = kind if kind in _SPREAD else "real"
    out = []
    for txt in _SPREAD[key]:
        v = sp.Rational(txt)
        try:
            if dom.contains(v) is sp.false:
                continue
        except (TypeError, ValueError):
            pass
        out.append(v)
    return out


def _draw(rng: random.Random, kind: str, dom) -> sp.Rational:
    for _ in range(50):
        if kind == "int":
            lo = 1 if dom.is_subset(sp.Interval(1, sp.oo)) else -20
            v = sp.Integer(rng.randint(lo, 20))
        elif kind == "pos":
            v = sp.Rational(round(rng.uniform(0.1, 9) * 10**6), 10**6)
        elif kind == "nonneg":
            v = sp.Rational(round(rng.uniform(0, 9) * 10**6), 10**6)
        else:
            v = sp.Rational(round(rng.uniform(-7.3, 7.3) * 10**6), 10**6)
        try:
            if dom.contains(v) is sp.true:
                return v
        except (TypeError, ValueError):
            return v
    return v


def _value(expr, pt):
    v = expr.evalf(DIGITS, subs=pt)
    if not v.is_number or v.has(sp.zoo, sp.nan, sp.oo, -sp.oo):
        return None
    re_, im_ = v.as_real_imag()
    if abs(im_) > sp.Float("1e-20"):
        return None
    return re_


def _denominators(*exprs):
    out = []
    for e in exprs:
        try:
            _, den = sp.fraction(sp.together(e))
        except (TypeError, ValueError):
            continue
        if den.free_symbols:
            out.append(den)
    return out


def points(syms, domains, n: int = POINTS, dens=()):
    """Up to ``n`` valid points (dicts) for the symbols, in a fixed order."""
    rng = random.Random(SEED)
    syms = sorted(syms, key=str)
    got = []

    def valid(pt) -> bool:
        for d in dens:
            v = _value(d, pt)
            if v is None or abs(v) < _DEN:
                return False
        return True

    far = {s: _spread(*domains(s)) for s in syms}
    for k in range(max((len(v) for v in far.values()), default=0)):
        pt = {s: far[s][(k + i) % len(far[s])] for i, s in enumerate(syms) if far[s]}
        if len(pt) == len(syms) and valid(pt):
            got.append(pt)
    n += len(got)
    for _ in range(TRIES):
        if len(got) >= n:
            break
        pt = {s: _draw(rng, *domains(s)) for s in syms}
        ok = True
        for d in dens:
            v = _value(d, pt)
            if v is None or abs(v) < _DEN:
                ok = False
                break
        if ok:
            got.append(pt)
    return got


def agree(lv, rv) -> bool:
    return abs(lv - rv) <= _TOL * max(sp.Integer(1), abs(lv), abs(rv))


def identity(lhs, rhs, domains) -> bool | None:
    """True: equal at every sample point; False: clearly different somewhere; None: too few valid points
    or a side cannot be evaluated numerically (an unevaluated sum, say)."""
    syms = (lhs.free_symbols | rhs.free_symbols)
    if not syms:
        return None
    if lhs.has(sp.Sum, sp.Product, sp.Limit, sp.Integral, sp.Derivative) or rhs.has(
            sp.Sum, sp.Product, sp.Limit, sp.Integral, sp.Derivative):
        return None
    pts = points(syms, domains, dens=_denominators(lhs, rhs))
    valid = 0
    for pt in pts:
        lv, rv = _value(lhs, pt), _value(rhs, pt)
        if lv is None and rv is None:
            continue
        if lv is None or rv is None:
            continue  # outside one side's natural domain: not evidence either way
        if not agree(lv, rv):
            return False
        valid += 1
    return True if valid >= POINTS // 2 else None


def counterexample(lhs, rhs, domains):
    """A small, readable point where the two sides differ: integers 0, 1, -1, 2, -2 … first, then the
    seeded points. Returns (point dict, left value, right value) or None."""
    syms = sorted(lhs.free_symbols | rhs.free_symbols, key=str)
    if not syms:
        return None
    cands = []
    for k in (0, 1, -1, 2, -2, 3, -3, 4, 5):
        cands.append({s: sp.Integer(k) for s in syms})
    cands += points(syms, domains, dens=_denominators(lhs, rhs))
    for pt in cands:
        try:
            if any(domains(s)[1].contains(v) is sp.false for s, v in pt.items()):
                continue
        except (TypeError, ValueError):
            pass
        lv, rv = _value(lhs, pt), _value(rhs, pt)
        if lv is None or rv is None or agree(lv, rv):
            continue
        exact_l = lhs.subs(pt) if all(v.is_Integer for v in pt.values()) else lv
        exact_r = rhs.subs(pt) if all(v.is_Integer for v in pt.values()) else rv
        return pt, _short(exact_l), _short(exact_r)
    return None


def _short(v):
    if isinstance(v, sp.Float):
        return sp.Float(v, 6)
    return v
