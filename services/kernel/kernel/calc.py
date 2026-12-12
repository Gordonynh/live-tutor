"""calc kernel: ``CalcScene`` -> ``KernelResult`` (solve first, docs/V05-ARCH.md §2.3.1).

``engine.Kernel`` routes every scene whose ``kind`` is ``calc`` here. The model formalises the
problem (unknowns with their domains, functions, constants, what is asked) in the whitelist syntax
of ``func_expr`` (dialect ``CALC``); this module computes every ``ask`` exactly with SymPy and turns
it into a fact a script can name. Nothing is drawn: the figure is ``CalcFig{kind: "calc"}``.

Statements, in source order (``line``):

    var x real | int | pos | nonneg [<cond>]   an unknown and its domain (``var n int > 0``)
    func a(n) = 2 + 3*(n - 1)                  a function of one variable
    let a1 = 2                                 a named constant
    ask <name> = <op>(…)                       a fact (operators below)
    prove <name> = holds(<relation>)           a three-valued relation
    check <ask> == <expr>                      the answer the problem states

v0.8 (WP8-H): units. ``let v0 = 20 m/s``, ``var t pos > 0 s`` and ``check h == 15 m`` carry a unit
(``ConstDecl.unit`` / ``VarDecl.unit`` / ``CheckDecl.unit``, normal form of ``calc_units``). A block with a unit
anywhere is computed in coherent SI (72 km/h is 20 internally; the condition of ``var`` is in its own unit)
and runs the dimension pass ``calc_units.Dims`` beside the exact values: a sum, relation, function argument or
exponent that mixes dimensions is a ``KernelError`` 「量纲不一致 …」 on its line (a bare number added to a
quantity too: write it as a ``let`` with a unit). Every ask with a dimension gets ``Fact.unit``: the unit of
its ``check``, else the first unit the block writes with that dimension, else the coherent SI unit; a
solution set is in its unknown's own unit. ``exact`` / ``latex`` / ``spoken`` / ``float`` are the magnitude
in that unit. A block without units is computed exactly as before.

Operators of ``ask`` (the outermost call only) and the fact kind they give:

    value(<expr>)            exact value: scalar (no unknowns), expr (with unknowns), truth (a relation)
    value(f, <expr>)         the function f at a point                         scalar / expr
    solve(<rel>, x)          solution set of one unknown over its domain        set (finite) / interval
    solve(all(eq…, eq…), x, y)  a system of equations                           set (of tuples)
    roots(<expr>, x)         real zeros = solve(eq(<expr>, 0), x)               set
    factored / expand / simplify(<expr>)                                         expr / scalar
    sum / prod(<expr>, k, lo, hi)   k is a bound name; hi may be n or inf       scalar / expr
    limit(<expr>, x, a)      a may be inf / -inf; the limit may be ±∞            scalar / expr
    deriv(f) | deriv(<expr>, x [, order])                                        expr / scalar
    integral(<expr>, x) | integral(<expr>, x, a, b)                              expr / scalar
    interval(f)              the domain of f (where it is real)                  interval
    interval(<rel>, x)       like solve, but the answer must be intervals        interval

Contract (as for every kernel module): bad input raises ``KernelError`` with the 1-based line;
nothing goes through ``eval`` / ``sympify`` / ``parse_expr`` on script text; each statement runs
under ``guard.call_with_timeout`` (prep 2 s, live 1 s: ``op_timeout_s``) and a timeout is a
``KernelTimeout`` 「这一步内核算不出来，请拆小」; what has no closed form is an error, never an
approximation (docs/V05-ARCH.md §11.2 Q3).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

import sympy as sp
from sympy.logic.boolalg import BooleanAtom

from contracts import CalcFig, CalcScene, Call, CheckResult, Fact, KernelResult, Proof

from . import calc_read as cr
from . import calc_units as cu
from . import func_read as fr
from . import reader_zh as rd
from .errors import KernelError, KernelTimeout
from .func_expr import CALC, parse
from .guard import call_with_timeout

IDENT = re.compile(r"[A-Za-z_]\w*")
INF = {"inf": sp.oo, "+inf": sp.oo, "oo": sp.oo, "-inf": -sp.oo, "-oo": -sp.oo}
RELS = {"eq": sp.Eq, "lt": sp.Lt, "le": sp.Le, "gt": sp.Gt, "ge": sp.Ge}
JOINS = {"any": sp.Or, "all": sp.And}
TOP = ("value", "solve", "roots", "factored", "expand", "simplify", "sum", "prod", "limit", "deriv", "integral",
       "interval")
STATUS = {True: "proved", False: "refuted", None: "unknown"}
DOMAINS = {"real": sp.S.Reals, "int": sp.S.Integers, "pos": sp.Interval.open(0, sp.oo),
           "nonneg": sp.Interval(0, sp.oo)}
_BOUND = re.compile(r"^\s*(>=|<=|>|<)\s*(.+?)\s*$")
MAX_INT_SOLUTIONS = 200  # an integer unknown on a bounded interval: listed one by one up to this many
_SLOW = "这一步内核算不出来，请拆小"


@dataclass
class Unknown:
    sym: sp.Symbol
    domain: sp.Set  # the set the unknown ranges over (Integers ∩ cond for int)
    kind: str  # real | int | pos | nonneg
    domain_real: sp.Set  # the real interval(s) of the domain, before the integers are taken (= domain unless int)


@dataclass
class Value:
    """One computed ask: the fact kind and the exact value (an Expr, a Set, a bool, or a list of tuples
    for a system), plus the unknown(s) a solution set is about."""

    kind: str
    v: object
    of: tuple[str, ...] = ()
    dim: object = None  # v0.8: calc_units.Dim (a tuple of Dims for a system); None in a block without units
    unit: cu.Unit | None = None  # v0.8: the unit the fact shows the value in (Fact.unit)


@dataclass
class Solved:
    """One evaluated calc scene: exact values of every name. ``values`` is what ``same_answer`` and the
    vet layer (WP5-C) compare against; ``funcs`` are ``sp.Lambda``; ``unknowns`` carry the domains."""

    scene: CalcScene
    unknowns: dict[str, Unknown] = field(default_factory=dict)
    funcs: dict[str, sp.Lambda] = field(default_factory=dict)
    consts: dict[str, sp.Expr] = field(default_factory=dict)
    values: dict[str, Value] = field(default_factory=dict)
    rels: dict[str, object] = field(default_factory=dict)  # prove name -> the relation (SymPy)
    verdicts: dict[str, bool | None] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    ud: cu.Dims | None = None  # v0.8: the dimension pass, only for a block with a unit somewhere
    written: list = field(default_factory=list)  # v0.8: the units the block writes, in line order

    # ------------------------------------------------------------ expressions

    def names(self) -> set[str]:
        return set(self.unknowns) | set(self.funcs) | set(self.consts) | set(self.values) | set(self.verdicts)

    def expr(self, text: str, local: dict[str, sp.Expr] | None = None, rels: bool = False):
        """One argument string -> SymPy. ``local`` binds bound names (the k of a sum); ``rels`` lets the
        relations eq lt le gt ge any all through (built unevaluated, so 1 < 2 stays a relation)."""
        local = local or {}

        def resolve(name: str):
            if name in local:
                return local[name]
            if name in self.unknowns:
                return self.unknowns[name].sym
            if name in self.consts:
                return self.consts[name]
            if name in self.values:
                val = self.values[name]
                if val.kind in ("scalar", "expr"):
                    return val.v
                raise KernelError(f"「{name}」是{_KIND_ZH[val.kind]}，不能放进算式里")
            if name in self.funcs:
                raise KernelError(f"「{name}」是函数，要写成 {name}(…) 调用")
            return None

        def call(name: str, args: list):
            if name in self.funcs:
                f = self.funcs[name]
                if len(args) != 1:
                    raise KernelError(f"函数 {name} 只有一个自变量")
                return f(args[0])
            if rels and name in RELS:
                if len(args) != 2:
                    raise KernelError(f"{name}(…) 要两个参数")
                return RELS[name](args[0], args[1], evaluate=False)
            if rels and name in JOINS:
                if len(args) < 2:
                    raise KernelError(f"{name}(…) 至少要两个关系")
                if not all(isinstance(a, (sp.Rel, sp.And, sp.Or)) for a in args):
                    raise KernelError(f"{name}(…) 的参数都要是关系（eq lt le gt ge）")
                return JOINS[name](*args, evaluate=False)
            return None

        return parse(text, resolve, dialect=CALC, call=call)

    def scalar(self, text: str, local: dict[str, sp.Expr] | None = None) -> sp.Expr:
        out = self.expr(text, local)
        if not isinstance(out, sp.Expr):
            raise KernelError(f"「{text}」不是一个数或式子")
        return out

    def relation(self, text: str, local: dict[str, sp.Expr] | None = None):
        out = self.expr(text, local, rels=True)
        if not isinstance(out, (sp.Rel, sp.And, sp.Or, BooleanAtom)):
            raise KernelError(f"「{text}」不是关系，要写成 eq / lt / le / gt / ge(…)，或用 any / all 组合")
        return out

    def bound(self, name: str, integer: bool) -> sp.Symbol:
        """The symbol of a bound name (the k of ``sum(a(k), k, 1, 10)``, the x of ``deriv(…, x)``)."""
        if not IDENT.fullmatch(name):
            raise KernelError(f"「{name}」不是变量名")
        if name in self.unknowns:
            return self.unknowns[name].sym
        if name in self.names():
            raise KernelError(f"「{name}」已经是这个 calc 块里的名字，不能再当求和 / 求导的变量")
        return sp.Symbol(name, integer=True) if integer else sp.Symbol(name, real=True)

    def unknown(self, name: str) -> Unknown:
        if name in self.unknowns:
            return self.unknowns[name]
        if not IDENT.fullmatch(name) or name in self.names():
            raise KernelError(f"「{name}」不是未知量：先写 var {name} real（或 int / pos / nonneg）")
        return Unknown(sp.Symbol(name, real=True), sp.S.Reals, "real", sp.S.Reals)

    def end(self, text: str, local: dict | None = None) -> sp.Expr:
        t = text.strip().replace(" ", "")
        return INF[t] if t in INF else self.scalar(text, local)

    # ------------------------------------------------------------ operators

    def ask(self, c: Call) -> Value:
        fn, a = c.fn, c.args
        if fn not in TOP:
            raise KernelError(f"ask 的最外层算子只能是 {' '.join(TOP)} 之一，而不是 {fn}(…)")
        if not all(isinstance(x, str) for x in a):
            raise KernelError(f"{fn}(…) 的参数写法不对")
        arity = {"value": (1, 2), "solve": (2, 9), "roots": (2, 2), "factored": (1, 1), "expand": (1, 1),
                 "simplify": (1, 1), "sum": (4, 4), "prod": (4, 4), "limit": (3, 3), "deriv": (1, 3),
                 "integral": (2, 4), "interval": (1, 2)}[fn]
        if not arity[0] <= len(a) <= arity[1] or (fn == "integral" and len(a) == 3):
            raise KernelError(f"{fn}(…) 的参数个数不对（{_USAGE[fn]}）")
        if fn == "value":
            if len(a) == 2:
                name = a[0].strip()
                if name not in self.funcs:
                    raise KernelError(f"value(f, x) 的第一个参数是 func 定义的函数名，「{name}」不是")
                return _of_expr(self.funcs[name](self.scalar(a[1])))
            out = self.expr(a[0], rels=True)
            if isinstance(out, sp.Expr):
                return _of_expr(out)
            return Value("truth", self.decide(out))
        if fn in ("solve", "roots", "interval"):
            if fn == "interval" and len(a) == 1:
                name = a[0].strip()
                if name not in self.funcs:
                    raise KernelError(f"interval(f) 的参数是 func 定义的函数名，「{name}」不是")
                return self.domain_of(name)
            if fn == "roots":
                e = self.scalar(a[0])
                rel = sp.Eq(e, 0, evaluate=False)
            else:
                rel = self.relation(a[0])
            xs = [self.unknown(x.strip()) for x in a[1:]]
            if len(set(u.sym for u in xs)) != len(xs):
                raise KernelError("同一个未知量写了两次")
            if len(xs) > 1:
                if fn != "solve":
                    raise KernelError(f"{fn}(…) 只解一个未知量")
                return self.system(rel, xs)
            got = self.solve1(rel, xs[0])
            if fn == "interval" and got.kind != "interval":
                raise KernelError("interval(…) 的结果不是区间（是有限个解），请改用 solve")
            return got
        if fn in ("factored", "expand", "simplify"):
            out = self.expr(a[0], rels=fn == "simplify")
            if not isinstance(out, sp.Expr):
                return Value("truth", self.decide(out))
            return _of_expr({"factored": sp.factor, "expand": sp.expand, "simplify": sp.simplify}[fn](out),
                            canon=False)
        if fn in ("sum", "prod"):
            k = self.bound(a[1].strip(), integer=True)
            local = {a[1].strip(): k}
            body = self.scalar(a[0], local)
            lo, hi = self.end(a[2], local), self.end(a[3], local)
            if lo == -sp.oo or (lo.is_finite and lo.free_symbols == set() and lo.is_integer is False):
                raise KernelError(f"{fn}(…) 的下限要是整数")
            op = sp.summation if fn == "sum" else sp.product
            out = op(body, (k, lo, hi))
            if out.has(sp.Sum, sp.Product):
                raise KernelError(f"{fn}(…) 求不出闭式")
            if out.has(sp.oo, sp.zoo, sp.nan) or out.has(sp.Piecewise):
                raise KernelError(f"{fn}(…) 不收敛或要分情况讨论，内核不给结果")
            return _of_expr(out)
        if fn == "limit":
            x = self.bound(a[1].strip(), integer=False)
            local = {a[1].strip(): x}
            body = self.scalar(a[0], local)
            at = self.end(a[2], local)
            out = sp.limit(body, x, at)
            if out.has(sp.Limit) or out.has(sp.AccumBounds) or out.has(sp.zoo, sp.nan):
                raise KernelError("极限不存在或求不出闭式")
            if out in (sp.oo, -sp.oo):
                return Value("scalar", out)
            return _of_expr(out)
        if fn == "deriv":
            if len(a) == 1:
                name = a[0].strip()
                if name not in self.funcs:
                    raise KernelError(f"deriv(f) 的参数是 func 定义的函数名，「{name}」不是；式子要写 deriv(<式子>, x)")
                f = self.funcs[name]
                return _of_expr(sp.diff(f.expr, f.variables[0]))
            x = self.bound(a[1].strip(), integer=False)
            body = self.scalar(a[0], {a[1].strip(): x})
            order = 1
            if len(a) == 3:
                o = self.scalar(a[2])
                if not (o.is_Integer and 1 <= int(o) <= 6):
                    raise KernelError("求导的阶数写 1 到 6 的整数")
                order = int(o)
            return _of_expr(sp.diff(body, x, order))
        # integral
        x = self.bound(a[1].strip(), integer=False)
        local = {a[1].strip(): x}
        body = self.scalar(a[0], local)
        if len(a) == 2:
            out = sp.integrate(body, x)
        else:
            out = sp.integrate(body, (x, self.end(a[2], local), self.end(a[3], local)))
        if out.has(sp.Integral) or out.has(sp.oo, sp.zoo, sp.nan) or out.has(sp.Piecewise):
            raise KernelError("积分求不出闭式（或发散、要分情况讨论）")
        return _of_expr(out)

    def decide(self, rel) -> bool:
        """Truth of a relation: between constants, or for every value of one unknown (恒成立).
        Undecidable is an error (no guess)."""
        got = _holds(self, rel)
        if got is None:
            raise KernelError("判不出这个关系的真假")
        return got

    def solve1(self, rel, u: Unknown) -> Value:
        """Solution set of one unknown over its domain: a finite set or a union of intervals."""
        extra = (rel.free_symbols if hasattr(rel, "free_symbols") else set()) - {u.sym}
        if extra:
            raise KernelError(f"关系里除了 {u.sym} 还有别的未知量（{', '.join(sorted(map(str, extra)))}），"
                              "含参数的解集内核不给")
        if u.kind == "int":
            real = _solve_real(rel, u.sym, u.domain_real)
            return Value("set", _integers_in(real), (str(u.sym),))
        s = _solve_real(rel, u.sym, u.domain)
        kind = "set" if isinstance(s, sp.FiniteSet) or s is sp.S.EmptySet else "interval"
        return Value(kind, s, (str(u.sym),))

    def system(self, rel, xs: list[Unknown]) -> Value:
        eqs = list(rel.args) if isinstance(rel, sp.And) else [rel]
        if not all(isinstance(e, sp.Equality) for e in eqs):
            raise KernelError("方程组的每一条都要是 eq(…)，用 all(…) 连起来")
        syms = [u.sym for u in xs]
        sols = sp.solve([e.lhs - e.rhs for e in eqs], syms, dict=True)
        out = []
        for sol in sols:
            if set(sol) != set(syms):
                raise KernelError("方程组有无穷多组解，内核不给")
            vals = tuple(sol[s] for s in syms)
            if any(v.free_symbols or v.has(sp.CRootOf) for v in vals):
                raise KernelError("方程组的解没有闭式")
            if any(v.is_real is False or v.has(sp.I) for v in vals):
                continue
            if all(_in_domain(v, u) for v, u in zip(vals, xs)):
                out.append(tuple(_canon(v) for v in vals))
        out.sort(key=lambda t: tuple(fr.number_float(v) for v in t))
        return Value("set", out, tuple(str(s) for s in syms))

    def domain_of(self, name: str) -> Value:
        f = self.funcs[name]
        x = f.variables[0]
        if isinstance(x, sp.Symbol) and x.is_integer:
            raise KernelError(f"函数 {name} 的自变量是整数，没有区间形式的定义域")
        from sympy.calculus.util import continuous_domain

        try:
            dom = continuous_domain(f.expr, x, sp.S.Reals)
        except (NotImplementedError, ValueError, TypeError):
            raise KernelError(f"求不出 {name} 的定义域") from None
        dom = _normalise(dom)
        return Value("interval", dom, (str(x),))


_KIND_ZH = {"set": "解集", "interval": "区间", "truth": "真假判断", "scalar": "数", "expr": "式子"}
_USAGE = {
    "value": "value(<式子>) 或 value(f, <x>)", "solve": "solve(<关系>, x) 或 solve(all(eq…, eq…), x, y)",
    "roots": "roots(<式子>, x)", "factored": "factored(<式子>)", "expand": "expand(<式子>)",
    "simplify": "simplify(<式子>)", "sum": "sum(<式子>, k, <下限>, <上限>)", "prod": "prod(<式子>, k, <下限>, <上限>)",
    "limit": "limit(<式子>, x, <趋向的值>)", "deriv": "deriv(f) 或 deriv(<式子>, x[, 阶数])",
    "integral": "integral(<式子>, x) 或 integral(<式子>, x, <下限>, <上限>)", "interval": "interval(f) 或 interval(<关系>, x)",
}


# ---------------------------------------------------------------- exact helpers


def _canon(v: sp.Expr) -> sp.Expr:
    from .geom import canon

    return canon(v)


_ELEMENTARY = (sp.exp, sp.log, sp.sin, sp.cos, sp.tan, sp.asin, sp.acos, sp.atan, sp.Abs, sp.floor, sp.ceiling,
               sp.binomial, sp.factorial, sp.FallingFactorial)


def _of_expr(v: sp.Expr, canon: bool = True) -> Value:
    if not isinstance(v, sp.Expr):
        raise KernelError(f"结果不是一个数或式子：{v}")
    odd = sorted({type(f).__name__ for f in v.atoms(sp.Function) if not isinstance(f, _ELEMENTARY)})
    if odd:
        raise KernelError(f"结果用到了中学不讲的函数（{', '.join(odd)}），没有闭式")
    if v.has(sp.zoo, sp.nan, sp.I) or v.has(sp.oo):
        raise KernelError("结果没有定义（除以零、虚数或无穷）")
    if v.free_symbols:
        return Value("expr", sp.simplify(v) if canon and v.count_ops() < 60 else v)
    if v.is_real is False:
        raise KernelError(f"结果不是实数：{v}")
    return Value("scalar", _canon(v) if canon else v)


def _polarity(d: sp.Expr) -> int | None:
    if d.is_positive:
        return 1
    if d.is_negative:
        return -1
    if d.is_zero:
        return 0
    if d.free_symbols:
        return None
    try:
        if d.equals(0):
            return 0
    except Exception:  # noqa: BLE001 - SymPy may raise anything while deciding
        pass
    v = sp.N(d, 50)
    if not v.is_real or abs(v) < sp.Float("1e-40"):
        return None
    return 1 if v > 0 else -1


def _truth(rel) -> bool | None:
    """Three-valued truth of a relation (or 或 / 且 of relations) between constants."""
    if rel is sp.true or rel is True:
        return True
    if rel is sp.false or rel is False:
        return False
    if isinstance(rel, (sp.And, sp.Or)):
        each = [_truth(a) for a in rel.args]
        if isinstance(rel, sp.And):
            return False if False in each else None if None in each else True
        return True if True in each else None if None in each else False
    if not isinstance(rel, sp.Rel) or rel.free_symbols:
        return None
    p = _polarity(sp.simplify(rel.lhs - rel.rhs))
    if p is None:
        return None
    name = cr.rel_name(rel)
    return {"eq": p == 0, "lt": p < 0, "le": p <= 0, "gt": p > 0, "ge": p >= 0}[name]


def _normalise(s: sp.Set) -> sp.Set:
    """A solution set as a finite set, an interval or a union of intervals / points; anything else
    (ConditionSet, ImageSet, …) has no form the board can show."""
    if isinstance(s, sp.Complement) and isinstance(s.args[1], sp.FiniteSet):
        base, holes = s.args
        if isinstance(base, (sp.Interval, sp.Union)):
            for h in sorted(holes, key=fr.number_float):
                base = sp.Union(*(_cut(p, h) for p in cr.components(base)))
            s = base
    if s is sp.S.Reals:
        return sp.Interval(-sp.oo, sp.oo)
    if s is sp.S.EmptySet:
        return s
    if isinstance(s, sp.FiniteSet):
        vals = list(s)
        if any(v.free_symbols or v.has(sp.CRootOf) or v.has(sp.I) for v in vals):
            raise KernelError("解没有闭式（或不是实数）")
        return sp.FiniteSet(*(_canon(v) for v in vals))
    if isinstance(s, sp.Interval):
        return s
    if isinstance(s, sp.Union) and all(isinstance(p, (sp.Interval, sp.FiniteSet)) for p in s.args):
        for p in s.args:
            if isinstance(p, sp.FiniteSet):
                _normalise(p)
        return s
    raise KernelError("解集没有可以写在板上的形式（可能有无穷多个孤立解，或解不出闭式）")


def _cut(p: sp.Set, h: sp.Expr) -> sp.Set:
    if isinstance(p, sp.Interval) and p.contains(h) is sp.true:
        return sp.Union(sp.Interval(p.start, h, p.left_open, True), sp.Interval(h, p.end, True, p.right_open))
    if isinstance(p, sp.FiniteSet):
        return p - sp.FiniteSet(h)
    return p


def _solve_real(rel, x: sp.Symbol, domain: sp.Set) -> sp.Set:
    if isinstance(rel, sp.Or):
        return _normalise(sp.Union(*(_solve_real(a, x, domain) for a in rel.args)))
    if isinstance(rel, sp.And):
        out = domain
        for a in rel.args:
            out = sp.Intersection(out, _solve_real(a, x, domain))
        return _normalise(out)
    if rel is sp.true:
        return _normalise(domain)
    if rel is sp.false:
        return sp.S.EmptySet
    if isinstance(rel, sp.Rel) and not rel.has(x):
        return _normalise(domain) if _truth(rel) else sp.S.EmptySet
    try:
        s = sp.solveset(rel, x, domain)
    except (NotImplementedError, ValueError, TypeError):
        raise KernelError("解不出这个关系（没有闭式解法）") from None
    return _normalise(s)


def _integers_in(s: sp.Set) -> sp.FiniteSet:
    out: list[sp.Expr] = []
    for p in cr.components(s):
        if isinstance(p, sp.FiniteSet):
            v = next(iter(p))
            if v.is_integer:
                out.append(v)
            continue
        if not (p.start.is_finite and p.end.is_finite):
            raise KernelError("整数解有无穷多个，内核不列")
        lo, hi = sp.ceiling(p.start), sp.floor(p.end)
        if hi - lo > MAX_INT_SOLUTIONS:
            raise KernelError(f"整数解超过 {MAX_INT_SOLUTIONS} 个，内核不列")
        out += [sp.Integer(k) for k in range(int(lo), int(hi) + 1) if p.contains(k) is sp.true]
    return sp.FiniteSet(*out)


def _in_domain(v: sp.Expr, u: Unknown) -> bool:
    got = (u.domain_real if u.kind == "int" else u.domain).contains(v)
    if u.kind == "int" and v.is_integer is not True:
        return False
    return got is sp.true


# ---------------------------------------------------------------- statements


def _run(fn: Callable, seconds: float | None, label: str, line: int | None):
    """One statement under the time limit; every error leaves with the statement's line."""
    try:
        return call_with_timeout(fn, seconds, label)
    except KernelTimeout as e:
        raise KernelTimeout(f"{e.label}: {_SLOW}", e.seconds, line) from None
    except KernelError as e:
        if e.line is None and line is not None:
            raise KernelError(e.msg, line) from None
        raise
    except RecursionError:
        raise KernelError(f"{label}: 式子嵌套太深", line) from None
    except (NotImplementedError, ValueError, TypeError, ZeroDivisionError, AttributeError) as e:
        raise KernelError(f"{label}: 内核没有精确的算法（{str(e).strip()[:80] or type(e).__name__}）", line) from None


def _declare(st: Solved, d, unit: cu.Unit | None = None) -> None:
    if unit is not None and d.domain == "int" and unit.scale != 1:
        raise KernelError(f"整数未知量 {d.name} 的单位要用国际单位（如 s、m），而不是 {unit.form}", d.line)
    sym_kw = {"real": {"real": True}, "int": {"integer": True}, "pos": {"positive": True},
              "nonneg": {"nonnegative": True, "real": True}}[d.domain]
    domain = DOMAINS[d.domain]
    real = sp.S.Reals if d.domain == "int" else domain
    cond = (d.cond or "").strip()
    if cond:
        m = _BOUND.match(cond)
        if not m:
            raise KernelError(f"看不懂 {d.name} 的条件「{cond}」（写成 > 0、<= 10 这样）", d.line)
        op, text = m.groups()
        v = st.scalar(text)
        if v.free_symbols or v.is_real is not True:
            raise KernelError(f"{d.name} 的条件里要写常数，而不是「{text}」", d.line)
        if unit is not None:
            v = v * unit.scale  # the condition is written in the unknown's own unit
        piece = {">": sp.Interval.open(v, sp.oo), ">=": sp.Interval(v, sp.oo),
                 "<": sp.Interval.open(-sp.oo, v), "<=": sp.Interval(-sp.oo, v)}[op]
        real = sp.Intersection(real, piece)
        if real is sp.S.EmptySet:
            raise KernelError(f"{d.name} 的取值范围是空的", d.line)
        if op in (">", ">=") and v >= 0 and (op == ">" or v > 0):
            sym_kw["positive"] = True
        elif op in (">", ">=") and v >= 0:
            sym_kw["nonnegative"] = True
        if op in ("<", "<=") and v <= 0 and (op == "<" or v < 0):
            sym_kw["negative"] = True
    sym = sp.Symbol(d.name, **sym_kw)
    st.unknowns[d.name] = Unknown(sym, sp.Intersection(sp.S.Integers, real) if d.domain == "int" else real,
                                  d.domain, real)


def _fresh(st: Solved, name: str, line: int) -> None:
    if not IDENT.fullmatch(name):
        raise KernelError(f"「{name}」不是合法的名字", line)
    if name in st.names():
        raise KernelError(f"名字「{name}」在这个 calc 块里已经用过", line)


def _solve(scene: CalcScene, seconds: float | None) -> tuple[Solved, KernelResult]:
    t0 = time.perf_counter()
    st = Solved(scene)
    units: dict[tuple[str, str], cu.Unit] = {}
    if _has_units(scene):
        st.ud = cu.Dims(st)
        for kind, d in sorted([("var", d) for d in scene.vars] + [("let", d) for d in scene.lets]
                              + [("check", d) for d in scene.checks], key=lambda x: x[1].line):
            if d.unit:
                u = _run(lambda d=d: cu.parse_unit(d.unit), seconds, f"{kind} {d.name}", d.line)
                units[(kind, d.name)] = u
                st.written.append(u)
    facts: dict[str, Fact] = {}
    proofs: dict[str, Proof] = {}
    steps = [("var", d) for d in scene.vars] + [("func", d) for d in scene.funcs] + \
        [("let", d) for d in scene.lets] + [("ask", d) for d in scene.asks] + [("prove", d) for d in scene.proves]
    for what, d in sorted(steps, key=lambda s: s[1].line):  # source order; the sort is stable
        label = f"{what} {d.name}"
        run = lambda fn, label=label, line=d.line: _run(fn, seconds, label, line)  # noqa: E731
        _fresh(st, d.name, d.line)
        if what == "var":
            unit = units.get(("var", d.name))
            run(lambda d=d, unit=unit: _declare(st, d, unit))
            if st.ud is not None:
                st.ud.declare(d.name, unit)
        elif what == "func":
            if not isinstance(d.expr, str):
                raise KernelError(f"calc 的 func 要写成 {d.name}({d.var}) = <式子>", d.line)

            def define(d=d):
                if d.var in st.unknowns:
                    v = st.unknowns[d.var].sym
                else:
                    if d.var in st.names():
                        raise KernelError(f"自变量「{d.var}」已经是别的名字")
                    v = sp.Symbol(d.var, real=True)
                body = st.scalar(d.expr, {d.var: v})
                if body.free_symbols - {v}:
                    extra = ", ".join(sorted(map(str, body.free_symbols - {v})))
                    raise KernelError(f"函数 {d.name} 的式子里除了 {d.var} 还有别的未知量（{extra}）")
                return sp.Lambda(v, body)

            st.funcs[d.name] = run(define)
            if st.ud is not None:
                run(lambda d=d: st.ud.func(d.name, d.var, d.expr))
        elif what == "let":
            unit = units.get(("let", d.name))
            value = run(lambda d=d: _let_value(st, d.expr))
            st.consts[d.name] = value * unit.scale if unit is not None else value
            if st.ud is not None:
                st.ud.declare(d.name, unit)
        elif what == "ask":
            val = run(lambda d=d: st.ask(d.expr))
            if st.ud is not None:
                val.dim = run(lambda d=d: st.ud.ask(d.expr))
                if val.kind in ("scalar", "expr"):
                    st.ud.dims[d.name] = val.dim
                val.unit = run(lambda d=d, val=val: _shown_unit(st, d.name, val, units.get(("check", d.name))))
            st.values[d.name] = val
            facts[d.name] = run(lambda d=d, val=val: _fact(st, d.name, rd.show_term(d.expr), _shown(st, val), d.expr))
            if val.unit is not None and val.kind != "truth":
                facts[d.name].unit = val.unit.form
        else:
            if d.expr.fn != "holds" or len(d.expr.args) != 1 or not isinstance(d.expr.args[0], str):
                raise KernelError("calc 的 prove 要写成 holds(<关系>)", d.line)
            rel = run(lambda d=d: st.relation(d.expr.args[0]))
            if st.ud is not None:
                run(lambda d=d: st.ud.check_rel(d.expr.args[0]))
            st.rels[d.name] = rel
            verdict = run(lambda rel=rel: _holds(st, rel))
            st.verdicts[d.name] = verdict
            say, board = run(lambda rel=rel: cr.relation_reading(rel, always=bool(_free(rel))))
            proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), status=STATUS[verdict], spoken=say,
                                   board=board)

    checks: dict[str, CheckResult] = {}
    for d in scene.checks:
        if d.name not in st.values:
            raise KernelError(f"check {d.name}: 没有叫 {d.name} 的 ask", d.line)
        val = st.values[d.name]
        if val.kind not in ("scalar", "expr"):
            raise KernelError(f"check {d.name}: 只能核对数或式子，{d.name} 是{_KIND_ZH[val.kind]}", d.line)
        want = _run(lambda d=d: st.scalar(d.expr), seconds, f"check {d.name}", d.line)
        scale, got = sp.Integer(1), val.v
        if st.ud is not None:
            scale = _check_scale(d, val, units.get(("check", d.name)))
            got = val.v / scale
        same = _run(lambda val=val, want=want, scale=scale: _equal(val.v, want * scale), seconds, f"check {d.name}",
                    d.line)
        if same is None:
            st.warnings.append(f"check {d.name}: equality with {want} could not be decided")
        elif same is False:
            st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
        checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=same is not False)

    result = KernelResult(name=scene.name, fig=CalcFig(kind="calc"), pts_exact={}, params={}, facts=facts,
                          proofs=proofs, checks=checks, warnings=list(st.warnings),
                          elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))
    return st, result


def _has_units(scene: CalcScene) -> bool:
    return any(getattr(d, "unit", None) for d in [*scene.vars, *scene.lets, *scene.checks])


def _check_scale(d, val: Value, unit: cu.Unit | None) -> sp.Expr:
    """The SI factor of a check's unit, after its dimension is matched with the ask's."""
    have = val.dim if val.dim is not None else cu.ZERO  # check only takes scalar / expr asks: one Dim
    if unit is None:
        if have != cu.ZERO:
            raise KernelError(f"check {d.name}: {d.name} 是{cu.describe(have)}，check 的值后面要写单位", d.line)
        return sp.Integer(1)
    if unit.dim != have:
        raise KernelError(f"check {d.name}: 单位 {unit.form} 是{cu.describe(unit.dim, unit.form)}，"
                          f"和 {d.name}（{cu.describe(have)}）的量纲不一致", d.line)
    return unit.scale


def _shown_unit(st: Solved, name: str, val: Value, check: cu.Unit | None) -> cu.Unit | None:
    """The unit an ask is shown in (Fact.unit). A solution set: its unknown's own unit; a system: the common
    unit of its unknowns, or none (each component then stays in its unknown's unit)."""
    if val.kind == "truth" or val.dim is None:
        return None
    if val.kind in ("set", "interval") and val.of:
        own = [st.ud.units.get(x) for x in val.of]
        if len(own) == 1:
            return own[0]
        forms = {u.form if u else None for u in own}
        if len(forms) == 1:
            return own[0]
        st.warnings.append(f"ask {name}: the unknowns have different units, the fact shows each in its own unit")
        return None
    return cu.display_unit(val.dim, [check, *st.written])


def _scale_set(s, k):
    if k == 1:
        return s
    if isinstance(s, sp.FiniteSet):
        return sp.FiniteSet(*(_canon(v / k) for v in s))
    if isinstance(s, sp.Interval):
        return sp.Interval(s.start / k, s.end / k, s.left_open, s.right_open)
    if isinstance(s, sp.Union):
        return sp.Union(*(_scale_set(p, k) for p in s.args))
    return s


def _shown(st: Solved, val: Value) -> Value:
    """The value in the units it is shown in (``val`` itself in a block without units). Internally every
    quantity is in coherent SI and every unknown is its SI magnitude."""
    if st.ud is None or val.kind == "truth":
        return val
    k = val.unit.scale if val.unit is not None else sp.Integer(1)
    if val.kind == "scalar":
        return Value("scalar", val.v if val.v in (sp.oo, -sp.oo) else _canon(val.v / k), val.of)
    if val.kind == "expr":
        subs = {u.sym: u.sym * st.ud.units[n].scale for n, u in st.unknowns.items()
                if n in st.ud.units and st.ud.units[n].scale != 1}
        v = val.v.subs(subs, simultaneous=True) if subs else val.v
        return _of_expr(v / k) if (subs or k != 1) else val
    if val.kind == "set" and len(val.of) > 1:
        ks = [st.ud.units[x].scale if x in st.ud.units else 1 for x in val.of]
        return Value("set", [tuple(_canon(c / q) for c, q in zip(t, ks)) for t in val.v], val.of)  # type: ignore[union-attr]
    return Value(val.kind, _scale_set(val.v, k), val.of)


def _let_value(st: Solved, text: str) -> sp.Expr:
    v = st.scalar(text)
    if v.has(sp.zoo, sp.nan, sp.I):
        raise KernelError(f"「{text}」没有定义")
    return v


def _free(rel) -> set:
    return getattr(rel, "free_symbols", set())


def _holds(st: Solved, rel) -> bool | None:
    """Three-valued. Without unknowns: the truth of the relation. With one unknown: does it hold for
    every value of the unknown's domain (恒成立)? Compared as solution set == domain."""
    free = _free(rel)
    if not free:
        return _truth(rel)
    if len(free) > 1:
        return None
    sym = next(iter(free))
    u = next((u for u in st.unknowns.values() if u.sym == sym), None)
    if u is None:
        return None
    try:
        if u.kind == "int":
            if not (u.domain_real.inf.is_finite and u.domain_real.sup.is_finite):
                return None
            got = _integers_in(_solve_real(rel, sym, u.domain_real))
            want = _integers_in(_normalise(u.domain_real))
        else:
            got, want = _solve_real(rel, sym, u.domain), _normalise(u.domain)
    except KernelError:
        return None
    return _set_equal(got, want)


def _equal(a: sp.Expr, b: sp.Expr) -> bool | None:
    """Three-valued a == b (scalars or expressions)."""
    if a == b:
        return True
    d = sp.simplify(a - b)
    if d == 0:
        return True
    if not d.free_symbols:
        p = _polarity(d)
        return None if p is None else p == 0
    for k, pt in enumerate(_probes(d.free_symbols)):
        try:
            v = sp.N(d.subs(pt), 30)
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if v.is_real and abs(v) > sp.Float("1e-12") * max(1, abs(sp.N(a.subs(pt), 30))):
            return False
    return None


def _probes(syms: set) -> list[dict]:
    """A few fixed sample points for refuting an identity (integers for integer symbols)."""
    order = sorted(syms, key=str)
    pts = []
    for i, base in enumerate((sp.Rational(7, 3), sp.Integer(3), sp.Rational(11, 5), sp.Integer(5), sp.Rational(13, 4))):
        pt = {}
        for j, s in enumerate(order):
            v = base + j
            pt[s] = sp.Integer(i + 2 + j) if s.is_integer else v
        pts.append(pt)
    return pts


def _set_equal(a, b) -> bool | None:
    pa, pb = cr.components(a), cr.components(b)
    if len(pa) != len(pb):  # different shapes may still be one set ([1,2] ∪ [2,3] and [1,3])
        return sp.Complement(a, b) is sp.S.EmptySet and sp.Complement(b, a) is sp.S.EmptySet
    for x, y in zip(pa, pb):
        if type(x) is not type(y):
            return False
        if isinstance(x, sp.FiniteSet):
            s = _equal(next(iter(x)), next(iter(y)))
            if s is not True:
                return s
            continue
        if (x.left_open, x.right_open) != (y.left_open, y.right_open):
            return False
        for e1, e2 in ((x.start, y.start), (x.end, y.end)):
            if e1.is_infinite or e2.is_infinite:
                if e1 != e2:
                    return False
                continue
            s = _equal(e1, e2)
            if s is not True:
                return s
    return True


# ---------------------------------------------------------------- facts


def _bind(c: Call) -> str | None:
    """The LaTeX name the board usually writes an ask under, when it is clear: value(a, 10) -> a_{10}."""
    if c.fn == "value" and len(c.args) == 2 and isinstance(c.args[1], str) and re.fullmatch(r"\d{1,4}", c.args[1].strip()):
        f = c.args[0].strip()
        if re.fullmatch(r"[A-Za-z]", f):
            return f"{f}_{{{c.args[1].strip()}}}"
    return None


def _fact(st: Solved, name: str, src: str, val: Value, c: Call) -> Fact:
    kind, v = val.kind, val.v
    if kind == "scalar":
        if v in (sp.oo, -sp.oo):
            tex, say = cr.infinite_forms(v)
            form = {"exact": str(v), "latex": tex, "spoken": say, "float": None}
        else:
            say, exact = cr.number_spoken(v)
            if not exact:
                st.warnings.append(f"ask {name}: no exact reading for {v}, spoken form is approximate")
            form = {"exact": str(v), "latex": rd.latex(v), "spoken": say, "float": fr.number_float(v)}
    elif kind == "expr":
        try:
            form = {"exact": str(v), "latex": cr.expr_latex(v), "spoken": cr.expr_spoken(v), "float": None}
        except rd.ReaderError:
            raise KernelError(f"ask {name}: 结果 {v} 没有中文读法，请换一种写法（比如先化简）") from None
    elif kind == "truth":
        form = cr.truth_form(bool(v))
    elif kind == "set" and len(val.of) > 1:
        form = cr.tuples_form(list(val.of), v)  # type: ignore[arg-type]
    else:
        ends = [p for part in cr.components(v) for p in ((part.start, part.end) if isinstance(part, sp.Interval)
                                                         else tuple(part)) if p.is_finite]
        if not all(cr.number_spoken(e)[1] for e in ends):
            st.warnings.append(f"ask {name}: no exact reading for some of {ends}, spoken form is approximate")
        form = cr.solution_form(val.of[0] if val.of else "x", v)
    out = Fact(name=name, kind=kind, expr=src, deg=None, **form)
    bind = _bind(c)
    if bind is not None:
        out.bind = bind
    return out


# ---------------------------------------------------------------- public API

_cache: dict[str, tuple[Solved, KernelResult]] = {}
_CACHE_SIZE = 32


def solved(scene: CalcScene | dict, op_timeout_s: float | None = 2.0) -> Solved:
    """Exact state of a solved calc scene (SymPy values, functions, domains), for the vet layer and tests."""
    return _solved(scene, op_timeout_s)[0]


def _solved(scene: CalcScene | dict, seconds: float | None) -> tuple[Solved, KernelResult]:
    scene = scene if isinstance(scene, CalcScene) else CalcScene.model_validate(scene)
    key = f"{seconds}|{scene.model_dump_json()}"
    hit = _cache.get(key)
    if hit is None:
        hit = _solve(scene, seconds)
        while len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)), None)
        _cache[key] = hit
    return hit


def evaluate(scene: CalcScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> calc`` block: vars, funcs, lets, asks, proves in source order, then checks."""
    return _solved(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: CalcScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Three-valued test of a relation (eq lt le gt ge, any / all of them) over the block's names;
    with an unknown in it: does it hold on the unknown's whole domain."""
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    st = _solved(scene, op_timeout_s)[0]
    text = rd.show_term(rel)
    r = _run(lambda: st.relation(text), op_timeout_s, f"holds {text}", None)
    if st.ud is not None:
        _run(lambda: st.ud.check_rel(text), op_timeout_s, f"holds {text}", None)
    return _run(lambda: _holds(st, r), op_timeout_s, f"holds {text}", None)


def same_answer(scene_a: CalcScene | dict, name_a: str, scene_b: CalcScene | dict, name_b: str = "goal",
                op_timeout_s: float | None = 2.0) -> bool | None:
    """``dual@v1`` (docs/V05-ARCH.md §2.3.1, revision 1): is the ask ``name_a`` of one calc block the same
    answer as the ask ``name_b`` of an independently written one? The comparison of ``check``: scalars and
    expressions by ``simplify(a - b) == 0`` (with sample points to refute), sets and intervals by set
    equality. A one-element set equals the scalar it holds. Expressions in two blocks are compared after
    their unknowns are matched by name (or, when each has a single one, with each other).

    True = same, False = shown different, None = could not be decided (the caller treats it as differ).
    Raises ``KernelError`` when a block does not solve or the name is not an ask of it."""
    sa, sb = _solved(scene_a, op_timeout_s)[0], _solved(scene_b, op_timeout_s)[0]
    for st, n in ((sa, name_a), (sb, name_b)):
        if n not in st.values:
            raise KernelError(f"calc {st.scene.name}: 没有叫 {n} 的 ask")
    a, b = sa.values[name_a], sb.values[name_b]
    return _run(lambda: _same_quantities(sa, a, sb, b), op_timeout_s, "same_answer", None)


def _same_quantities(sa: Solved, a: Value, sb: Solved, b: Value) -> bool | None:
    """v0.8: values with units are compared in SI; a block that wrote no unit is read in the other block's
    shown unit (or in SI); two different dimensions are different answers."""
    da = cu.ZERO if a.dim is None else a.dim
    db = cu.ZERO if b.dim is None else b.dim
    if a.kind == "truth" or b.kind == "truth" or da == db:
        return _same_values(a, b)
    if da != cu.ZERO and db != cu.ZERO:
        return False
    (sq, q), p = ((sa, a), b) if da != cu.ZERO else ((sb, b), a)
    first = _same_values(p, q)
    if first is True:
        return True
    second = _same_values(p, _shown(sq, q))
    if second is True:
        return True
    return None if None in (first, second) else False


def _as_set(val: Value):
    if val.kind == "scalar":
        return sp.FiniteSet(val.v)
    if val.kind in ("set", "interval") and len(val.of) <= 1:
        return val.v
    return None


def _same_values(a: Value, b: Value) -> bool | None:
    if a.kind == "truth" or b.kind == "truth":
        return a.kind == b.kind and bool(a.v) == bool(b.v)
    if a.kind == "set" and len(a.of) > 1 or b.kind == "set" and len(b.of) > 1:
        if not (a.kind == b.kind == "set" and len(a.of) == len(b.of) and len(a.v) == len(b.v)):  # type: ignore[arg-type]
            return False
        each = [_equal(x, y) for ta, tb in zip(a.v, b.v) for x, y in zip(ta, tb)]  # type: ignore[arg-type]
        return False if False in each else None if None in each else True
    if a.kind == "expr" or b.kind == "expr":
        if a.kind != b.kind:
            return False
        ea, eb = a.v, b.v
        fa, fb = {s.name: s for s in ea.free_symbols}, {s.name: s for s in eb.free_symbols}
        if set(fa) == set(fb):
            eb = eb.subs({fb[n]: fa[n] for n in fb})
        elif len(fa) == 1 and len(fb) == 1:
            eb = eb.subs(next(iter(fb.values())), next(iter(fa.values())))
        else:
            return False
        return _equal(ea, eb)
    if a.kind == b.kind == "scalar":
        if a.v in (sp.oo, -sp.oo) or b.v in (sp.oo, -sp.oo):
            return a.v == b.v
        return _equal(a.v, b.v)
    sa, sb = _as_set(a), _as_set(b)
    if sa is None or sb is None:
        return False
    return _set_equal(sa, sb)
