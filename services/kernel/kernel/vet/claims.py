"""Judging one claim (docs/V05-ARCH.md table 2.4.4), tried in this order, the first conclusion wins:

1. No free symbol after binding (``3\\times4=12``, ``a_{10}=29`` with ``func a``): exact arithmetic
   (``simplify(L - R) == 0``; inequalities by which side is larger) → ``ok``, or ``bad`` with both values.
   ``\\approx``: the exact side rounded to the digits the decimal side shows.
2. An identity (``x^2-4x+3=(x-1)(x-3)``): symbolic ``simplify`` (150 ms), else the seeded numeric test
   (``sample.py``) → ``ok``. Unbound placeholders may take part (an identity in free values holds for the
   bound one too). Identities pass the chain context through.
3. A relation that says the same as a rewrite of a basis or previous expression but is not an identity
   (``x^2-4x+3=(x-1)(x-3)^2`` against ``x^2-4x+3=0``) → ``bad`` with a point where the sides differ.
4. A relation in one unknown: its solution set T over the unknown's domain (``solveset``, 300 ms);
   T = the whole domain → ``ok``; T equal to a basis set → ``ok`` (the chain is anchored there); otherwise
   the chain rules of ``chain.py`` (step with ``prev``) or the head rules (no ``prev``: compare with the
   one calc set for this unknown → superset ``needs_check`` / lost ``bad``; no basis → ``premise``).
5. Anything with an unbound placeholder, an unreadable formula → ``open`` (``unbound`` / ``parse``); a timeout is
   ``open`` / ``timeout`` and never ``bad`` (``__init__.run``).

v0.8 (WP8-H, ``units.py``): before all of this, a relation with units is checked for dimension. Written
dimensions that disagree (``h = v_0``, ``20\\,\\text{m} + 5\\,\\text{s}``) → ``bad`` 「量纲不一致 …」; a pure number
or an unknown's dimension mixed with a written one (``v_0 t - 5t^2``), a unit word that cannot be checked
(元, 个), letters after a number that a basis without units (or a bound name) leaves ambiguous → ``open`` /
``unit``. A consistent relation reaches the steps above with every side as its SI magnitude (so
``72\\,\\text{km/h} = 20\\,\\text{m/s}`` is plain arithmetic); ``\\approx`` rounds in the unit the decimal side is
written in.

A basis answer from a calc block whose ``dual`` reading differed (``Fact.vet = open``) gives at most
``open`` / ``model``.

``set`` claims (a literal line1d span) compare with the fact ``ref``: equal → ``ok``, different → ``bad``.
``func`` claims (a plot2d body) compare with the calc function ``ref``: identical → ``ok``, else ``open`` /
``plot``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sympy as sp

from ..guard import call_with_timeout
from . import chain, sample
from .binds import Env, parse_calc
from .chain import BROKEN, Ctx
from .latex_in import Group, Piece, VetOpen, decimal_places, read_set
from .units import show as unit_show

SIMPLIFY_S = 0.15
GIVEN_S = 0.6  # follows_from_given: every sample of every given of the unknown
_ZH = {"eq": "等于", "ne": "不等于", "lt": "小于", "le": "小于等于", "gt": "大于", "ge": "大于等于"}
PASS = "pass"  # Out.ctx marker: hand the previous step's context on unchanged


@dataclass
class Out:
    state: str
    why: str | None = None
    counter: str | None = None
    sides: list = field(default_factory=list)
    ctx: object = PASS  # Ctx, or PASS


def opened(why: str, ctx=BROKEN) -> Out:
    return Out("open", why=why, ctx=ctx)


# ---------------------------------------------------------------- small helpers


def pieces(node) -> list[Piece]:
    if isinstance(node, Piece):
        return [node]
    return [p for k in node.kids for p in pieces(k)]


def atoms(p: Piece) -> list[tuple]:
    return [(op, p.sides[k], p.sides[k + 1]) for k, op in enumerate(p.ops)]


def _frees(v) -> set:
    return set(v.free_symbols) if isinstance(v, sp.Basic) else set()


def is_placeholder(s: sp.Symbol) -> bool:
    return "__" in s.name


def _simplify_zero(d) -> bool | None:
    if d == 0:
        return True
    try:
        if sp.expand(d) == 0:
            return True
        return call_with_timeout(lambda: sp.simplify(d) == 0, SIMPLIFY_S, "vet simplify") or None
    except Exception:  # noqa: BLE001 - timeout or SymPy failure: undecided
        return None


def const_zero(d) -> bool:
    """Exact zero test of a constant (no free symbols): symbolic, then 50-digit numeric."""
    if _simplify_zero(d):
        return True
    v = sp.N(d, 50)
    if not v.is_number:
        raise VetOpen("parse", "not a number")
    return bool(abs(v) < sp.Float("1e-40"))


def const_truth(op: str, lv, rv) -> bool:
    if op == "in":
        got = rv.contains(lv)
        if got not in (sp.true, sp.false):
            raise VetOpen("parse", "membership undecided")
        return got is sp.true
    if lv.has(sp.zoo, sp.nan) or rv.has(sp.zoo, sp.nan):
        raise VetOpen("parse", "undefined value")
    if lv.has(sp.I) or rv.has(sp.I):
        if op not in ("eq", "ne"):
            raise VetOpen("parse", "inequality between complex numbers")
    if op in ("eq", "ne"):
        z = const_zero(lv - rv)
        return z if op == "eq" else not z
    d = lv - rv
    if const_zero(d):
        return op in ("le", "ge")
    s = sp.N(d, 50)
    return {"lt": s < 0, "le": s < 0, "gt": s > 0, "ge": s > 0}[op] is sp.true


def _decimals(s) -> int | None:
    num = getattr(s, "num", None)
    return decimal_places(num if num is not None else s.text)


def _scale(s):
    """The SI factor of the unit a side's number is written in (1 without units)."""
    u = getattr(s, "unit", None)
    return u.scale if u is not None else sp.Integer(1)


def approx_truth(ls, rs) -> bool | None:
    """``\\approx``: round the exact side to the decimal side's digits (in the unit it is written in). None =
    nothing to compare."""
    dl, dr = _decimals(ls), _decimals(rs)
    if dr is not None:
        exact, approx, d, side = ls.expr, rs.expr, dr, rs
    elif dl is not None:
        exact, approx, d, side = rs.expr, ls.expr, dl, ls
    else:
        return None
    if _frees(exact) or _frees(approx):
        return None
    tol = sp.Rational(1, 2) * sp.Rational(1, 10**d) * (1 + sp.Rational(1, 10**9)) * _scale(side)
    return bool(abs(sp.N(exact - approx, 40)) <= tol)


def _show(v) -> str:
    return chain.show_value(v)


def _atom_counter(op, lv, rv, nth: int | None, lu=None, ru=None) -> str:
    """``lu`` / ``ru``: the units the two sides are shown in (v0.8; the values are SI magnitudes)."""
    head = f"第 {nth} 个关系：" if nth else ""
    (lv, lt), (rv, rt) = unit_show(lv, lu), unit_show(rv, ru)
    if op == "eq":
        return f"{head}左边等于 {_show(lv)}{lt}，右边等于 {_show(rv)}{rt}"
    if op == "in":
        return f"{head}{_show(lv)}{lt} 不在这个集合里"
    return f"{head}左边等于 {_show(lv)}{lt}，右边等于 {_show(rv)}{rt}，左边应{_ZH[op]}右边"


def _domains(env: Env):
    def dom(s):
        if is_placeholder(s):
            return "real", sp.S.Reals
        if s.is_integer:
            return "int", sp.S.Integers
        return env.domain(s)
    return dom


def _identity(lhs, rhs, env: Env) -> bool | None:
    z = _simplify_zero(lhs - rhs)
    if z:
        return True
    return sample.identity(lhs, rhs, _domains(env))


def node_truth(node, sym, dom):
    if isinstance(node, Piece):
        out = dom
        for op, ls, rs in atoms(node):
            if op == "approx":
                return None
            t = chain.atom_truth(op, ls.expr, rs.expr, sym, dom)
            if t is None:
                return None
            out = sp.Intersection(out, t)
        return chain.nice(out)
    sets = [node_truth(k, sym, dom) for k in node.kids]
    if any(s is None for s in sets):
        return None
    return chain.nice(sp.Union(*sets) if node.join in ("any", "pm") else sp.Intersection(*sets))


def node_holds(node, sym, val) -> bool | None:
    try:
        if isinstance(node, Piece):
            for op, ls, rs in atoms(node):
                lv = ls.expr.subs(sym, val)
                rv = rs.expr if isinstance(rs.expr, sp.Set) else rs.expr.subs(sym, val)
                if _frees(lv) or _frees(rv):
                    return None
                if not const_truth(op, lv, rv):
                    return False
            return True
        got = [node_holds(k, sym, val) for k in node.kids]
        if node.join in ("any", "pm"):
            return True if any(g is True for g in got) else (None if None in got else False)
        return False if any(g is False for g in got) else (None if None in got else True)
    except VetOpen:
        return None


# ---------------------------------------------------------------- rel claims


def collect_sides(node) -> list[str]:
    """The exact value of every constant side, in the unit it is written / shown in (v0.8)."""
    out = []
    for p in pieces(node):
        for s in p.sides:
            if isinstance(s.expr, sp.Expr) and not s.expr.free_symbols and not s.expr.has(sp.zoo, sp.nan):
                out.append(_show(unit_show(s.expr, getattr(s, "unit", None))[0]))
    return out


def unit_verdict(node, sides: list) -> Out | None:
    """v0.8: the dimension check of ``units.reconcile`` (bad first, then open / unit)."""
    states = [p.unit_state for p in pieces(node) if getattr(p, "unit_state", None)]
    bad = next((st for st in states if st[0] == "bad"), None)
    if bad is not None:
        return Out("bad", counter=bad[1], sides=sides, ctx=BROKEN)
    if states:
        return Out("open", why="unit", sides=sides, ctx=BROKEN)
    return None


def judge_rel(node, env: Env, prev: Ctx | None, has_prev: bool, chained: bool) -> Out:
    """One derivation segment (``latex_in.Piece`` / ``Group``) against the basis and the step before; a segment left
    ``open`` / ``premise`` (or ``unbound`` for want of any basis) that holds at every solution of a given of the problem
    text in its one unknown is ``ok`` (``follows_from_given``); its chain context is kept as it was."""
    out = _judge_rel(node, env, prev, has_prev, chained)
    if out.state == "open" and out.why in ("premise", "unbound") and env.givens and follows_from_given(node, env):
        return Out("ok", sides=out.sides, ctx=out.ctx)
    return out


def follows_from_given(node, env: Env) -> bool:
    """2026-12-13 (g10, 弦化切: every line of 「由 tanα=2 得 sinα=2cosα，代入原式……」 was ``premise``). A relation in one
    unknown that holds at every listed solution of a relation of the problem text in that unknown (``Env.givens``: a
    finite solution set, or five periods of ``tan α = 2``) states nothing the given does not: it is true. Never for a
    conclusion (``x = c``, ``x ∈ S``: the problem's own wording is no proof of what it asks), as for a head anchored on
    the problem text; never on a timeout (then the line stays open)."""
    ps = pieces(node)
    every = [(op, ls.expr, rs.expr) for p in ps for op, ls, rs in atoms(p)]
    if not every or any(op == "approx" for op, _, _ in every):
        return False
    frees = set().union(*(_frees(a) | _frees(b) for _, a, b in every))
    if len(frees) != 1:
        return False
    sym = next(iter(frees))
    if is_placeholder(sym) or sym not in env.givens:
        return False
    if _conclusion([a for a in every if _frees(a[1]) | _frees(a[2])], sym):
        return False

    def holds() -> bool:
        return any(all(node_holds(node, sym, v) is True for v in samples) for samples in env.givens[sym])

    try:
        return bool(call_with_timeout(holds, GIVEN_S, "vet given"))
    except Exception:  # noqa: BLE001 - timeout or SymPy failure: undecided, the line stays open
        return False


def _judge_rel(node, env: Env, prev: Ctx | None, has_prev: bool, chained: bool) -> Out:
    sides = collect_sides(node)
    ps = pieces(node)
    by_units = unit_verdict(node, sides)
    if by_units is not None:
        return by_units
    if all(not p.ops for p in ps):
        return Out("ok", sides=sides)  # a bare expression asserts nothing
    every = [(op, ls, rs) for p in ps for op, ls, rs in atoms(p)]
    constant = all(not _frees(ls.expr) and not _frees(rs.expr) for _, ls, rs in every)

    def piece_const(p: Piece):
        for n, (op, ls, rs) in enumerate(atoms(p), 1):
            if op == "approx":
                ok = approx_truth(ls, rs)
                if ok is None:
                    raise VetOpen("unbound", "nothing to compare the approximation with")
            else:
                ok = const_truth(op, ls.expr, rs.expr)
            if not ok and op == "approx":
                exact, side = (ls.expr, rs) if _decimals(rs) is not None else (rs.expr, ls)
                value, unit = unit_show(exact, getattr(side, "unit", None))
                return False, f"精确值约为 {_show(sp.N(value, 6))}{unit}，写的是 {side.text}"
            if not ok:
                return False, _atom_counter(op, ls.expr, rs.expr, n if len(p.ops) > 1 else None,
                                            getattr(ls, "unit", None), getattr(rs, "unit", None))
        return True, None

    if constant:
        def combine(nd):
            if isinstance(nd, Piece):
                return piece_const(nd)
            got = [combine(k) for k in nd.kids]
            if nd.join == "any":
                return (True, None) if any(g[0] for g in got) else got[0]
            bad = [g for g in got if not g[0]]
            return bad[0] if bad else (True, None)

        ok, counter = combine(node)
        return Out("ok", sides=sides) if ok else Out("bad", counter=counter, sides=sides, ctx=BROKEN)

    # -- free symbols: identities first
    content: list[tuple] = []
    for p in ps:
        for n, (op, ls, rs) in enumerate(atoms(p), 1):
            if op == "approx":
                return Out("open", why="unbound", sides=sides, ctx=BROKEN)
            if op == "in":
                content.append((op, ls.expr, rs.expr))
                continue
            if not _frees(ls.expr) and not _frees(rs.expr):
                if isinstance(node, Piece) and not const_truth(op, ls.expr, rs.expr):
                    return Out("bad", counter=_atom_counter(op, ls.expr, rs.expr, n if len(p.ops) > 1 else None,
                                                            getattr(ls, "unit", None), getattr(rs, "unit", None)),
                               sides=sides, ctx=BROKEN)
                continue
            if op == "eq" and _identity(ls.expr, rs.expr, env):
                continue
            content.append((op, ls.expr, rs.expr))
    if not content:
        return Out("ok", sides=sides)
    frees = set().union(*(_frees(a[1]) | _frees(a[2]) for a in content))
    if any(is_placeholder(s) for s in frees):
        return Out("open", why="unbound", sides=sides, ctx=BROKEN)
    syms = tuple(sorted(frees, key=str))
    rels = tuple(content) if isinstance(node, Piece) else ()

    if len(syms) != 1:
        return _multi(node, syms, rels, env, prev, has_prev, chained, sides)
    sym = syms[0]
    dom = env.domain(sym)[1]
    truth = chain.solve_guarded(lambda: node_truth(node, sym, dom))
    if truth is not None and chain.compare(truth, dom)[0] == "equal":
        return Out("ok", sides=sides)  # true for every value of the unknown
    refs = env.refs_for(sym)
    here = dict(syms=syms, truth=truth, node=node, rels=rels)
    usable_prev = prev if (has_prev and prev is not None and not prev.broken and prev.syms == syms) else None

    # 0. a step that does not follow from the step before is bad, whatever basis set it happens to equal
    #    (a wrong step must not be re-anchored on another ask's solution or a relation of the problem text)
    if usable_prev is not None:
        stepped = _step(usable_prev, truth, sym, here, sides)
        if stepped.state == "bad":
            return stepped

    # 1. the step says the same as a basis relation → anchored. A relation of the problem text anchors only
    #    the head of a chain, and never a conclusion (``x = c``, ``x ∈ S``, ``x`` against constants): the
    #    problem may print wrong choice options or premises, so equality with it proves nothing
    conclusion = _conclusion(content, sym)
    for r in refs:
        if r.src == "problem" and (has_prev or conclusion):
            continue
        if chain.compare(truth, r.truth)[0] == "equal":
            if r.model:
                return Out("open", why="model", sides=sides, ctx=Ctx(anchor=r.truth, anchored=False, **here))
            return Out("ok", sides=sides, ctx=Ctx(anchor=r.truth, anchored=True, **here))

    # the calc / prove relations of the same sort (equations vs inequalities) are the ones a head is judged by
    sort = "eq" if all(a[0] == "eq" for a in content) else "ineq"
    calc = [r for r in refs if r.src in ("calc", "prove") and _sort(r) == sort]

    # 2. a rewrite of a basis / previous expression that is not an identity
    if len(rels) == 1 and rels[0][0] == "eq" and _frees(rels[0][1]) and _frees(rels[0][2]):
        lhs, rhs = rels[0][1], rels[0][2]
        targets = []
        if usable_prev is not None:
            targets += [x for a in usable_prev.rels if a[0] != "in" for x in (a[1], a[2])]
        elif not has_prev and len(calc) == 1 and not calc[0].model:
            targets += [x for a in calc[0].rels if a[0] != "in" for x in (a[1], a[2])]
        targets += [t for t in env.exprs if t.free_symbols and t.free_symbols <= set(syms)]
        targets = [t for t in targets if _frees(t)]
        if any(_simplify_zero(side - t) for side in (lhs, rhs) for t in targets):
            ce = sample.counterexample(lhs, rhs, _domains(env))
            if ce is not None:
                pt, lv, rv = ce
                at = "，".join(f"{s}={_show(v)}" for s, v in sorted(pt.items(), key=lambda kv: str(kv[0])))
                return Out("bad", counter=f"这不是恒等变形：{at} 时左边等于 {_show(lv)}，右边等于 {_show(rv)}",
                           sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))

    # 3. a step of a chain
    if has_prev and prev is not None:
        if usable_prev is None:
            return Out("open", why="premise", sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))
        return stepped

    # 4. head of a chain, or a line on its own
    if len(calc) == 1:
        r = calc[0]
        kind, lost = chain.compare(truth, r.truth)
        if kind == "superset" and (r.model or not conclusion):
            why = "model" if r.model else "needs_check"
            return Out("open", why=why, sides=sides, ctx=Ctx(anchor=r.truth, anchored=not r.model, **here))
        if kind in ("lost", "differ", "superset"):
            if r.model:
                return Out("open", why="model", sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))
            if kind == "lost" and isinstance(lost, sp.FiniteSet):
                msg = "丢掉了解 " + "、".join(f"{sym}={_show(x)}" for x in lost)
            else:
                msg = f"这里的解是 {chain.show_set(sym, truth)}，演算的解是 {chain.show_set(sym, r.truth)}"
            return Out("bad", counter=msg, sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))
    why = "premise" if (chained or calc or str(sym) in env.declared) else "unbound"
    return Out("open", why=why, sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))


def _conclusion(content: list, sym) -> bool:
    """A conclusion line: every relation is ``x = c``, ``x ∈ S`` or ``x`` against a constant (``-1<x<4``)."""
    for op, lhs, rhs in content:
        if op == "in":
            if lhs != sym:
                return False
            continue
        if not ((lhs == sym and not _frees(rhs)) or (rhs == sym and not _frees(lhs))):
            return False
    return True


def _sort(r) -> str:
    if r.rels:
        return "eq" if all(a[0] == "eq" for a in r.rels) else "ineq"
    return "eq" if isinstance(r.truth, sp.FiniteSet) else "ineq"


def _step(prev: Ctx, truth, sym, here: dict, sides: list) -> Out:
    anchor = prev.anchor
    kind, lost = chain.compare(truth, anchor)
    if kind is None and chain.same_relation(prev.rels, here["rels"]):
        kind = "equal"
    if kind == "equal":
        state = "ok" if prev.anchored else "open"
        return Out(state, why=None if prev.anchored else "premise", sides=sides,
                   ctx=Ctx(anchor=anchor, anchored=prev.anchored, **here))
    if kind == "superset":
        return Out("open", why="needs_check" if prev.anchored else "premise", sides=sides,
                   ctx=Ctx(anchor=anchor, anchored=prev.anchored, **here))
    if kind in ("lost", "differ"):
        if kind == "lost" and isinstance(lost, sp.FiniteSet):
            msg = "和上一步不等价，丢掉了解 " + "、".join(f"{sym}={_show(x)}" for x in lost)
        else:
            msg = f"和上一步不等价：解从 {chain.show_set(sym, anchor)} 变成了 {chain.show_set(sym, truth)}"
        return Out("bad", counter=msg, sides=sides, ctx=Ctx(anchor=truth, anchored=False, **here))
    # no closed form on one side: substitution (at best needs_check)
    known_prev = prev.truth if isinstance(prev.truth, sp.FiniteSet) else None
    if known_prev is not None:
        for x in known_prev:
            if node_holds(here["node"], sym, x) is False:
                return Out("bad", counter=f"和上一步不等价，丢掉了解 {sym}={_show(x)}", sides=sides,
                           ctx=Ctx(anchor=truth, anchored=False, **here))
    why = "needs_check" if prev.anchored else "premise"
    return Out("open", why=why, sides=sides, ctx=Ctx(anchor=anchor, anchored=prev.anchored, **here))


def _multi(node, syms, rels, env, prev, has_prev, chained, sides) -> Out:
    here = dict(syms=syms, truth=None, node=node, rels=rels)
    if has_prev and prev is not None and not prev.broken and prev.syms == syms:
        if chain.same_relation(prev.rels, rels):
            return Out("ok" if prev.anchored else "open", why=None if prev.anchored else "premise", sides=sides,
                       ctx=Ctx(anchor=prev.anchor, anchored=prev.anchored, **here))
        return Out("open", why="needs_check" if prev.anchored else "premise", sides=sides,
                   ctx=Ctx(anchored=prev.anchored, **here))
    declared = all(str(s) in env.declared for s in syms)
    return Out("open", why="premise" if (chained or has_prev or declared) else "unbound", sides=sides,
               ctx=Ctx(anchored=False, **here))


# ---------------------------------------------------------------- set and func claims


def judge_set(tex: str, ref: str | None, env: Env) -> Out:
    if not ref or ref not in env.facts:
        return opened("unbound")
    want, model = env.facts[ref]
    if not isinstance(want, sp.Set):
        return opened("unbound")
    got = read_set(tex, env)
    kind, _ = chain.compare(chain.nice(got), chain.nice(want))
    if kind is None:
        return opened("parse")
    if model:
        return opened("model")
    if kind == "equal":
        return Out("ok")
    x = sp.Symbol("x")
    return Out("bad", counter=f"这里画的是 {chain.show_set(x, got)}，演算的结果是 {chain.show_set(x, want)}", ctx=BROKEN)


def judge_func(text: str, ref: str | None, env: Env) -> Out:
    if not ref or ref not in env.plot_funcs:
        return opened("plot")
    var, body = env.plot_funcs[ref]
    x = sp.Symbol("x", real=True)
    try:
        got = parse_calc(text, lambda name: x if name == "x" else None)
    except ValueError:
        return opened("parse")
    if not isinstance(got, sp.Expr):
        return opened("parse")
    want = body.subs(var, x)
    if _identity(got, want, env):
        return Out("ok")
    return opened("plot")


# ---------------------------------------------------------------- relations stated under a condition


WHEN_FINITE = 12  # a condition with at most this many values is checked value by value
_WITNESSES = [sp.Integer(0), sp.Integer(1), sp.Integer(-1), sp.Integer(2), sp.Integer(-2), sp.Rational(1, 2),
              sp.Rational(-1, 2), sp.Integer(3), sp.Integer(-3), sp.Integer(5), sp.Integer(10)]


def constant_condition(conds: list) -> bool | None:
    """The truth of conditions that name no unknown once the basis is bound (「若 $a_1=3$」 with ``let a1 = 3``): True / False;
    None when one has a free symbol or cannot be decided."""
    try:
        for node in conds:
            for p in pieces(node):
                if not p.ops or getattr(p, "unit_state", None) or "approx" in p.ops:
                    return None
                for op, ls, rs in atoms(p):
                    if _frees(ls.expr) or _frees(rs.expr):
                        return None
                    if not const_truth(op, ls.expr, rs.expr):
                        return False
        return True
    except VetOpen:
        return None


def condition_set(conds: list, env: Env):
    """(unknown, the set of its values the conditions allow) for conditions that only bound one bare unknown by constants
    (``n\\ge2``, ``x>0``, ``n=1``, ``0<x<1``, ``x\\ne1``), intersected with the unknown's domain; raises ``VetOpen`` for anything
    else (a condition in two unknowns, a placeholder, an equation to solve such as ``x^2=4``: what it allows is no range the
    board states)."""
    atoms_all = []
    for node in conds:
        for p in pieces(node):
            if not p.ops or getattr(p, "unit_state", None) or "approx" in p.ops:
                raise VetOpen("parse", "condition")
            atoms_all += atoms(p)
    syms = set()
    for op, ls, rs in atoms_all:
        if op == "in":
            if not isinstance(ls.expr, sp.Symbol) or not isinstance(rs.expr, sp.Set) or rs.expr.free_symbols:
                raise VetOpen("premise", "condition")
            syms.add(ls.expr)
            continue
        free = [x for x in (ls.expr, rs.expr) if _frees(x)]
        if len(free) != 1 or not isinstance(free[0], sp.Symbol):
            raise VetOpen("premise", "condition")
        syms.add(free[0])
    if len(syms) != 1:
        raise VetOpen("premise", "condition")
    sym = syms.pop()
    if is_placeholder(sym):
        raise VetOpen("unbound", "condition")
    dom = env.domain(sym)[1]
    allowed = dom
    for node in conds:
        t = chain.solve_guarded(lambda node=node: node_truth(node, sym, dom))
        if t is None:
            raise VetOpen("premise", "condition")
        allowed = sp.Intersection(allowed, t)
    allowed = chain.nice(allowed) if not isinstance(allowed, sp.Range) else allowed
    if allowed is None or allowed == sp.S.EmptySet:
        raise VetOpen("premise", "condition")
    return sym, allowed


def _subs_node(node, sym, val):
    from dataclasses import replace

    if isinstance(node, Piece):
        return replace(node, sides=[replace(s, expr=s.expr.subs(sym, val) if isinstance(s.expr, sp.Basic) else s.expr)
                                    for s in node.sides])
    return Group(node.join, [_subs_node(k, sym, val) for k in node.kids])


def _identity_on(node, sym, allowed, env: Env) -> bool:
    """Every relation of ``node`` is an equation whose sides agree for every value of the other unknowns and every value of
    ``sym`` in ``allowed`` (symbolically, else at the seeded points drawn inside ``allowed``)."""
    if not isinstance(node, Piece):
        return False
    base = _domains(env)

    def dom(s):
        if s == sym:
            kind = base(s)[0]
            return kind, allowed
        return base(s)

    for op, ls, rs in atoms(node):
        if op != "eq":
            return False
        if _simplify_zero(ls.expr - rs.expr):
            continue
        if sample.identity(ls.expr, rs.expr, dom) is not True:
            return False
    return True


def judge_when(node, conds: list, env: Env) -> Out:
    r"""2026-12-13 (g03: 「$n\ge2$ 时，$a_n=S_n-S_{n-1}$」, 「$n=1$ 时 $2\times1+1=3=a_1$」 — the condition was judged as a claim of
    its own and stayed ``premise``). A relation stated under conditions on one unknown holds for **every** value they allow:

    * a few values (``n=1``): the relation at each of them, after substitution: constant → exact arithmetic (a false one is
      ``bad``, 「n=1 时：…」); an identity in what is left → ok; anything else open;
    * a range (``n\ge2``, ``x>0``): the relation's solution set in that unknown contains the range, or it is an identity on the
      range (the seeded test draws inside it) → ok. ``bad`` only for a relation in that unknown alone when nothing in the
      basis solves for it (no calc / prove / problem relation, no given), it is no conclusion (「当 x>0 时 x=2」 may be one case
      of a solution: left open) and a plain value of the range breaks it;
    * a relation without that unknown is judged as without the condition, but only exact arithmetic or an identity counts
      (an anchor on a basis set says nothing about the case the condition picks).

    The condition is never anchored on, never a given and never a claim; a conditional claim hands no chain context on
    (``BROKEN``) unless it is ok as plain arithmetic or an identity."""
    sides = collect_sides(node)
    by_units = unit_verdict(node, sides)
    if by_units is not None:
        return by_units
    ps = pieces(node)
    if all(not p.ops for p in ps):
        return Out("ok", sides=sides)
    if any(op == "approx" for p in ps for op in p.ops):
        return Out("open", why="unbound", sides=sides, ctx=BROKEN)
    sym, allowed = condition_set(conds, env)
    every = [(op, ls.expr, rs.expr) for p in ps for op, ls, rs in atoms(p)]
    frees = set().union(*(_frees(a) | _frees(b) for _, a, b in every))
    if any(is_placeholder(s) for s in frees):
        return Out("open", why="unbound", sides=sides, ctx=BROKEN)

    def plain(nd) -> Out:
        """Constant → exact arithmetic; else ok only as an identity; else open (never bad)."""
        out = _judge_rel(nd, env, None, False, False)
        fr = set().union(*(_frees(ls.expr) | _frees(rs.expr) for p in pieces(nd) for _, ls, rs in atoms(p)))
        if not fr:
            return out
        if out.state == "ok" and out.ctx == PASS:  # true for every value (an identity), not an anchor on a basis set
            return Out("ok", sides=sides)
        return Out("open", why="premise", sides=sides, ctx=BROKEN)

    if sym not in frees:
        return plain(node)
    if isinstance(allowed, sp.FiniteSet) and len(allowed) <= WHEN_FINITE:
        worst = None
        for v in allowed:
            got = plain(_subs_node(node, sym, v))
            if got.state == "bad":
                return Out("bad", counter=f"{sym}={chain.show_value(v)} 时：{got.counter}", sides=sides, ctx=BROKEN)
            if got.state != "ok":
                worst = worst or got
        return Out("ok", sides=sides) if worst is None else Out("open", why=worst.why, sides=sides, ctx=BROKEN)
    if frees == {sym}:
        dom = env.domain(sym)[1]
        truth = chain.solve_guarded(lambda: node_truth(node, sym, dom))
        if truth is not None:
            try:
                rest = sp.Complement(allowed, truth)
            except (TypeError, ValueError, NotImplementedError):
                rest = None
            if rest == sp.S.EmptySet:
                return Out("ok", sides=sides)
        if _identity_on(node, sym, allowed, env):
            return Out("ok", sides=sides)
        solved = sym in env.givens or any(  # a relation that holds for every value (S_n = n^2+2n) solves for nothing
            r.truth is None or chain.compare(r.truth, dom)[0] != "equal" for r in env.refs_for(sym))
        if not solved and not _conclusion(every, sym):
            for w in _witnesses(allowed):
                if node_holds(node, sym, w) is False:
                    got = plain(_subs_node(node, sym, w))
                    if got.state == "bad":
                        return Out("bad", counter=f"{sym}={chain.show_value(w)} 时：{got.counter}", sides=sides, ctx=BROKEN)
        return Out("open", why="premise", sides=sides, ctx=BROKEN)
    if _identity_on(node, sym, allowed, env):
        return Out("ok", sides=sides)
    return Out("open", why="premise", sides=sides, ctx=BROKEN)


def _witnesses(allowed) -> list:
    """A few plain values the condition allows: small integers and halves, then the lower end of the range."""
    out = []
    cands = list(_WITNESSES)
    try:
        lo = allowed.inf
        if lo.is_number and lo.is_finite:
            cands += [lo, lo + 1, lo + 2]
    except (AttributeError, TypeError, ValueError, NotImplementedError):
        pass
    for v in cands:
        try:
            if allowed.contains(v) is sp.true and v not in out:
                out.append(v)
        except (TypeError, ValueError):
            continue
    return out[:12]
