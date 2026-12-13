r"""Symbol bindings of the vet layer (docs/V05-ARCH.md §2.4.3 item 5): ``VetBasis`` → ``Env``.

What is bound, and how the LaTeX on the board reaches it (the parser asks ``Env`` while it reads,
by placeholder, never by guessing names after parsing):

* calc ``var x real`` → the unknown ``x`` with its domain (``var n int > 0`` → the integers ≥ 1);
* calc ``let a1 = 2`` → ``a_1``, ``a_{1}`` and ``a1`` mean 2;
* calc ``func a(n) = …`` → ``a_n`` / ``a_{n}`` / ``a(n)`` are the function, ``a_{10}`` is ``a(10)``,
  ``a'(x)`` its derivative;
* calc ``ask`` names → their facts (``ask s10 = …`` binds ``s10``, ``s_{10}`` and ``S_{10}``);
* a fact with ``Fact.bind`` (``F.be`` with bind ``BE``, ``W.a10`` with bind ``a_{10}``) binds that name;
* ``VetBasis.binds`` adds names the compiler knows (LaTeX name → fact key or calc name); it wins;
* 2026-12-13: a bare ``P`` is the calc ask ``p`` when that is a probability and nothing else is called ``P`` / ``p``
  (``_bind_probability``; ``P(A)`` stays a placeholder).

Names that are not bound stay free symbols: single letters are unknowns (domain: real unless a calc
``var`` says otherwise); subscripted names and unknown function calls become unbound placeholders
(``S__n``, ``f__(x)``), which can still take part in an identity but make any other claim ``open`` /
``unbound``.

The calc expression syntax (``2+3*(n-1)``, ``eq(x**2-4*x+3,0)``) and the SymPy ``str()`` of a fact
(``2*sqrt(6)/3``, ``Interval.open(-1, 4)``, ``{1, 3}``) are read with one Lark whitelist grammar (``CALC``)
and a transformer that builds SymPy nodes from a fixed table; nothing is ever ``eval``-ed.

``Env.refs`` are the basis relations a claim can be anchored on (§2.4.4): every calc ``solve`` /
``roots`` / ``interval`` ask (its relation and solution set; ``Fact.vet = open`` marks a ``dual``
disagreement), every ``prove holds(…)`` over one unknown, and every relation written in the problem text
(``$x^2-4x+3=0$``; these only anchor the head of a chain that is not a conclusion, they never make a
claim ``bad``; relations inside choice options and conditional clauses 若 / 当 … 时 are skipped). The solutions
of a given equation (``Env.givens``) are narrowed by what else the problem says about its unknown (2026-12-13): a
range of the bare unknown (``0<α<\frac{\pi}{2}``, ``α∈(\frac{\pi}{2},π)``) and the kind of an angle in words (「α为锐角」,
钝角, 第 k 象限角).

v0.8 (WP8-H): units. A calc ``let`` with a unit and a fact with ``Fact.unit`` are quantities (SI magnitude ×
``calc_units.MARK`` markers), so a side that names them is dimensional; a calc unknown with a unit stays its
magnitude in its own unit (``Env.unit_syms`` keeps the unit for ``units.DimView``). Function bodies and the
basis relations are read with the unknowns' units and kept as SI magnitudes (``exprs``, ``plot_funcs``, the
``rels`` of a ``Ref``); a solution set is in its unknown's own unit, as the calc fact shows it.
``Env.ref_units`` is the first unit the basis writes for each dimension (a bare side is read in it).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import sympy as sp
from lark import Lark, Transformer, v_args
from lark.exceptions import LarkError, VisitError

from contracts import CalcScene, VetBasis

from .. import calc_units as cu
from ..errors import KernelError
from ..guard import call_with_timeout
from . import chain
from .latex_in import Group, NoNames, Piece, VetOpen, read
from .units import apply_fn

CALC = r"""
?start: expr
?expr: sum
?sum: product
    | sum "+" product   -> add
    | sum "-" product   -> sub
?product: unary
    | product "*" unary -> mul
    | product "/" unary -> div
?unary: "-" unary       -> neg
    | "+" unary
    | power
?power: atom
    | atom "**" unary   -> pow
    | atom "^" unary    -> pow
?atom: NUMBER           -> number
    | NAME "(" [args] ")"   -> call
    | NAME              -> name
    | "(" expr ")"
    | "(" expr "," [args] ")" -> tuple
    | "{" [args] "}"    -> fset
args: expr ("," expr)*
NAME: /[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z]+)?/
NUMBER: /\d+(\.\d+)?/
%import common.WS
%ignore WS
"""
_parser = Lark(CALC, parser="lalr", maybe_placeholders=True)
MAX_TEXT = 2000
MAX_DIGITS = 40

_F1 = {"sqrt": sp.sqrt, "exp": sp.exp, "ln": sp.log, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
       "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "abs": sp.Abs, "Abs": sp.Abs, "floor": sp.floor,
       "ceil": sp.ceiling, "ceiling": sp.ceiling, "fact": sp.factorial, "factorial": sp.factorial}
_CONST = {"pi": sp.pi, "e": sp.E, "E": sp.E, "I": sp.I, "oo": sp.oo, "inf": sp.oo, "zoo": sp.zoo, "nan": sp.nan,
          "True": sp.true, "False": sp.false, "EmptySet": sp.S.EmptySet, "Reals": sp.S.Reals,
          "Integers": sp.S.Integers, "Naturals": sp.S.Naturals, "Naturals0": sp.S.Naturals0}
_RELS = ("eq", "lt", "le", "gt", "ge", "ne")


@dataclass(frozen=True)
class CRel:
    """A calc relation ``eq(a, b)``; ``any`` / ``all`` of relations is a ``CJoin``."""

    op: str
    lhs: sp.Expr
    rhs: sp.Expr


@dataclass(frozen=True)
class CJoin:
    join: str
    items: tuple


@v_args(inline=True)
class _Build(Transformer):
    def __init__(self, resolve, call):
        super().__init__()
        self._resolve = resolve
        self._call = call

    def number(self, tok):
        if len(tok) > MAX_DIGITS:
            raise ValueError("number too long")
        return sp.Rational(str(tok))

    def name(self, tok):
        s = str(tok)
        v = self._resolve(s)
        if v is None:
            if s in _CONST:
                return _CONST[s]
            raise ValueError(f"unknown name {s}")
        return v

    def args(self, *xs):
        return list(xs)

    def call(self, tok, args):
        fn, a = str(tok), args or []
        if fn in _F1 and len(a) == 1:
            return _F1[fn](a[0])
        if fn == "log":
            return sp.log(*a)
        if fn in ("choose", "binomial"):
            return sp.binomial(*a)
        if fn == "perm":
            return sp.factorial(a[0]) / sp.factorial(a[0] - a[1])
        if fn == "gcd":
            return sp.gcd(*a)
        if fn == "lcm":
            return sp.lcm(*a)
        if fn in _RELS and len(a) == 2:
            return CRel(fn, a[0], a[1])
        if fn in ("Eq", "Ne") and len(a) == 2:
            return CRel(fn.lower(), a[0], a[1])
        if fn in ("any", "all"):
            return CJoin(fn, tuple(a))
        if fn == "Interval":
            return sp.Interval(*a)
        if fn.startswith("Interval.") and len(a) == 2:
            kind = fn.split(".")[1]
            flags = {"open": (True, True), "Lopen": (True, False), "Ropen": (False, True)}.get(kind)
            if flags is None:
                raise ValueError(fn)
            return sp.Interval(a[0], a[1], *flags)
        if fn == "Union":
            return sp.Union(*a)
        if fn == "Intersection":
            return sp.Intersection(*a)
        if fn == "FiniteSet":
            return sp.FiniteSet(*a)
        if fn == "Range" and 1 <= len(a) <= 3:
            return sp.Range(*a)
        v = self._call(fn, a)
        if v is None:
            raise ValueError(f"function {fn} is not allowed")
        return v

    def fset(self, args):
        return sp.FiniteSet(*(args or []))

    def tuple(self, first, rest):
        return sp.Tuple(first, *(rest or []))

    def add(self, a, b):
        return a + b

    def sub(self, a, b):
        return a - b

    def mul(self, a, b):
        return a * b

    def div(self, a, b):
        if b == 0:
            raise ValueError("division by zero")
        return a / b

    def neg(self, a):
        return -a

    def pow(self, a, b):
        if getattr(b, "is_Integer", False) and getattr(a, "is_number", False) and abs(b) > 1000:
            raise ValueError("exponent too large")
        return a**b


def parse_calc(text: str, resolve=lambda name: None, call=lambda name, args: None):
    """Calc syntax / SymPy ``str()`` → SymPy (or ``CRel`` / ``CJoin``). Raises ``ValueError``."""
    text = (text or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError("empty or too long")
    try:
        return _Build(resolve, call).transform(_parser.parse(text))
    except VisitError as e:
        raise ValueError(str(e.orig_exc)) from None
    except LarkError as e:
        raise ValueError(str(e).splitlines()[0]) from None


def norm_key(name: str) -> str:
    """LaTeX name as the board writes it → binding key: ``a_{10}`` → ``a_10``, ``S_{ n }`` → ``S_n``."""
    s = re.sub(r"\s+", "", name)
    return re.sub(r"_\{([^{}]*)\}", r"_\1", s)


@dataclass
class Ref:
    """A basis relation over one unknown: its atomic relations, its solution set and where it comes from."""

    sym: sp.Symbol
    rels: tuple  # ((op, lhs, rhs), …) of a plain conjunction; empty when it is an any-join
    truth: object  # sp.Set or None
    src: str  # calc | prove | problem
    key: str
    model: bool = False  # the answer of a calc block whose dual reading differed (Fact.vet open)


@dataclass
class Env:
    names: dict = field(default_factory=dict)  # calc name → value (vars → their Symbol)
    funcs: dict = field(default_factory=dict)  # calc func → (var Symbol, body)
    plot_funcs: dict = field(default_factory=dict)  # "W.f" → (var, body), for func claims
    table: dict = field(default_factory=dict)  # explicit LaTeX names (norm_key) → value or ("func", name)
    domains: dict = field(default_factory=dict)  # Symbol → (kind, Set)
    facts: dict = field(default_factory=dict)  # "W.s" → (value, model flag)
    refs: list = field(default_factory=list)
    # 2026-12-13: relations of the problem text with a known list of solutions (a finite set, or a few periods of a
    # periodic one: tan α = 2 → atan 2 + kπ, k = -2…2), which ``Ref`` cannot hold as a set: Symbol → [(samples, key)]
    givens: dict = field(default_factory=dict)
    declared: set = field(default_factory=set)  # names of calc vars
    exprs: list = field(default_factory=list)  # function bodies and expression facts: what a_n / S_n stand for
    fp: str = ""
    multi: frozenset = frozenset()
    units_on: bool = False  # v0.8: the basis writes a unit somewhere
    unit_syms: dict = field(default_factory=dict)  # v0.8: unknown Symbol -> calc_units.Unit of its calc var
    ref_units: dict = field(default_factory=dict)  # v0.8: Dim -> the first calc_units.Unit the basis writes for it
    # 2026-12-13: capital letters the problem or a figure uses as points (``AB`` is then a segment, not A·B), and the
    # lengths a diagram writes beside its segments ("AB" -> value): not bindings, only definitions for ``defs``
    points: frozenset = frozenset()
    seg_labels: dict = field(default_factory=dict)

    # -- what the LaTeX parser asks (latex_in.Names)
    def explicit(self, key: str):
        v = self.table.get(key)
        return None if isinstance(v, tuple) else v

    def func(self, name: str):
        v = self.table.get(name)
        if isinstance(v, tuple):
            return self.funcs.get(v[1])
        return self.funcs.get(name)

    def letter(self, name: str) -> sp.Expr:
        v = self.explicit(name)
        if v is not None:
            return v
        if name in self.names:
            return self.names[name]
        if name == "e":
            return sp.E
        if name == "i":
            return sp.I
        return sp.Symbol(name, real=True)

    def named(self, name: str) -> sp.Expr:
        v = self.explicit(name)
        if v is not None:
            return v
        if name in self.names:
            return self.names[name]
        return sp.Symbol(f"{name}__", real=True)

    def subscripted(self, base: str, sub: str, arg) -> sp.Expr:
        v = self.explicit(f"{base}_{sub}")
        if v is not None:
            return v
        fn = self.func(base)
        if fn is not None:
            var, body = fn
            return body.subs(var, arg())
        if sub.isalnum():
            for b in (base, base.swapcase()):
                if b != base and (self.func(b) is not None):
                    continue
                if b + sub in self.names:
                    return self.names[b + sub]
                key = norm_key(f"{b}_{sub}")
                if b != base and self.explicit(key) is not None:
                    return self.explicit(key)
        return sp.Symbol(f"{base}__{sub}", real=True)

    # -- domains and references
    def domain(self, sym: sp.Symbol):
        return self.domains.get(sym, ("real", sp.S.Reals))

    def refs_for(self, sym: sp.Symbol) -> list:
        return [r for r in self.refs if r.sym == sym]


def fingerprint(basis: VetBasis) -> str:
    return hashlib.sha256(basis.model_dump_json().encode("utf-8")).hexdigest()[:32]


_BASE = {"real": sp.S.Reals, "int": sp.S.Integers, "pos": sp.Interval.open(0, sp.oo), "nonneg": sp.Interval(0, sp.oo)}


def _domain(kind: str, cond: str | None, sym: sp.Symbol):
    base = _BASE.get(kind, sp.S.Reals)
    if cond:
        m = re.fullmatch(r"\s*(>=|<=|!=|>|<|=)\s*(.+)", cond)
        if m:
            try:
                val = parse_calc(m.group(2))
                rel = {">": sp.Gt, "<": sp.Lt, ">=": sp.Ge, "<=": sp.Le}.get(m.group(1))
                if rel is not None and getattr(val, "is_number", False):
                    base = sp.Intersection(base, sp.solveset(rel(sym, val), sym, sp.S.Reals))
                elif m.group(1) == "!=" and getattr(val, "is_number", False):
                    base = sp.Complement(base, sp.FiniteSet(val))
            except (ValueError, TypeError):
                pass
    return kind, base


def _flat_rels(r) -> tuple | None:
    """A CRel / all-CJoin → ((op, lhs, rhs), …); None for any-joins."""
    if isinstance(r, CRel):
        return ((r.op, r.lhs, r.rhs),)
    if isinstance(r, CJoin) and r.join == "all":
        out = []
        for it in r.items:
            sub = _flat_rels(it)
            if sub is None:
                return None
            out.extend(sub)
        return tuple(out)
    return None


def _crel_truth(r, sym, dom):
    if isinstance(r, CRel):
        return chain.atom_truth(r.op, r.lhs, r.rhs, sym, dom)
    if isinstance(r, CJoin):
        sets = [_crel_truth(it, sym, dom) for it in r.items]
        if any(s is None for s in sets):
            return None
        return sp.Union(*sets) if r.join == "any" else sp.Intersection(*sets)
    return None


def _unit(text) -> cu.Unit | None:
    if not text:
        return None
    try:
        return cu.parse_unit(text)
    except KernelError:
        return None


def _mag(v):
    """SI magnitude of a marked value (the value itself when it has no unit, or when it is inconsistent)."""
    if not isinstance(v, sp.Expr) or not cu.has_marks(v):
        return v
    try:
        return cu.split(v).mag
    except cu.DimError:
        return v.subs({m: 1 for m in v.free_symbols & cu.ALL_MARKS})


def _mag_rel(r):
    """A calc relation read with units → the same relation over SI magnitudes; None when its dimensions
    disagree (it then anchors nothing)."""
    if isinstance(r, CRel):
        try:
            a, b = cu.split(r.lhs), cu.split(r.rhs)
            cu.check_same(a.dim, b.dim, a.mag, b.mag)
        except cu.DimError:
            return None
        return CRel(r.op, a.mag, b.mag)
    if isinstance(r, CJoin):
        items = tuple(_mag_rel(it) for it in r.items)
        return None if any(it is None for it in items) else CJoin(r.join, items)
    return r


def _value_of_fact(fact):
    """Fact → SymPy value (Expr, Set or bool) from its ``exact`` string, or None. v0.8: a scalar / expr fact with
    ``unit`` is a quantity; a set keeps the magnitudes (in its unknown's own unit)."""
    try:
        v = parse_calc(fact.exact, lambda name: sp.Symbol(name, real=True) if name not in _CONST else None)
    except (ValueError, TypeError):
        return None
    if fact.kind in ("set", "interval", "points"):
        return v if isinstance(v, sp.Set) else None
    if fact.kind == "truth":
        return v if v in (sp.true, sp.false) else None
    if not isinstance(v, sp.Expr):
        return None
    unit = _unit(getattr(fact, "unit", None))
    return cu.quantity(v, unit) if unit is not None else v


def _scene_env(env: Env, scene: CalcScene, basis: VetBasis) -> None:
    w = scene.name
    local: dict = {}

    def resolve(name):
        if name in local:
            return local[name]
        return None

    def call(name, args):
        fn = env.funcs.get(name) if name in local.get("__funcs__", set()) else None
        if fn is not None and len(args) == 1:
            return apply_fn(env, fn, args[0], 0, dimensional=True)
        return None

    local["__funcs__"] = set()
    for v in scene.vars:
        sym = sp.Symbol(v.name, real=True)
        unit = _unit(getattr(v, "unit", None))
        local[v.name] = cu.quantity(sym, unit, cu.UMARK) if unit is not None else sym  # how calc text reads it
        env.names[v.name] = sym
        env.declared.add(v.name)
        env.domains[sym] = _domain(v.domain, v.cond, sym)
        if unit is not None:
            env.unit_syms[sym] = unit
    stmts = sorted([(f.line, "func", f) for f in scene.funcs] + [(c.line, "let", c) for c in scene.lets]
                   + [(a.line, "ask", a) for a in scene.asks] + [(p.line, "prove", p) for p in scene.proves],
                   key=lambda x: x[0])
    for _, kind, st in stmts:
        try:
            if kind == "func":
                declared = st.var in env.declared and isinstance(env.names.get(st.var), sp.Symbol)
                var = env.names[st.var] if declared else sp.Symbol(st.var, real=True)
                if not isinstance(st.expr, str):
                    continue  # function-valued let (plot2d deriv form): not used in calc
                saved = local.get(st.var)
                unit = env.unit_syms.get(var)
                local[st.var] = cu.quantity(var, unit, cu.UMARK) if unit is not None else var
                body = parse_calc(st.expr, resolve, call)
                if saved is None:
                    local.pop(st.var, None)
                else:
                    local[st.var] = saved
                env.funcs[st.name] = (var, body)
                env.exprs.append(_mag(body))
                env.plot_funcs[f"{w}.{st.name}"] = (var, _mag(body))
                local["__funcs__"].add(st.name)
            elif kind == "let":
                v = parse_calc(st.expr, resolve, call)
                unit = _unit(getattr(st, "unit", None))
                if unit is not None:
                    v = cu.quantity(v, unit)
                local[st.name] = v
                env.names[st.name] = v
            elif kind == "ask":
                fact = basis.facts.get(f"{w}.{st.name}")
                val = _value_of_fact(fact) if fact is not None else None
                model = bool(fact is not None and fact.vet == "open")
                c = st.expr
                if val is None and c.fn == "value":
                    if len(c.args) == 1:
                        val = parse_calc(c.args[0], resolve, call)
                    elif len(c.args) == 2 and c.args[0] in env.funcs:
                        var, body = env.funcs[c.args[0]]
                        val = body.subs(var, parse_calc(c.args[1], resolve, call))
                if isinstance(val, sp.Expr):
                    local[st.name] = val
                    env.names[st.name] = val
                    if getattr(_mag(val), "free_symbols", None):
                        env.exprs.append(_mag(val))
                if val is not None:
                    env.facts[f"{w}.{st.name}"] = (val, model)
                if c.fn in ("solve", "roots", "interval") and len(c.args) == 2 and c.args[1] in env.declared \
                        and isinstance(env.names.get(c.args[1]), sp.Symbol):
                    sym = env.names[c.args[1]]
                    r = parse_calc(c.args[0], resolve, call)
                    if isinstance(r, sp.Expr):
                        r = CRel("eq", r, sp.Integer(0))
                    r = _mag_rel(r)
                    if r is None:
                        continue
                    dom = env.domain(sym)[1]
                    truth = val if isinstance(val, sp.Set) else _guarded(lambda: _crel_truth(r, sym, dom))
                    rels = _flat_rels(r) or ()
                    env.refs.append(Ref(sym, rels, chain.nice(truth), "calc", f"{w}.{st.name}", model))
            elif kind == "prove":
                c = st.expr
                if c.fn != "holds" or len(c.args) != 1:
                    continue
                r = _mag_rel(parse_calc(c.args[0], resolve, call))
                if r is None:
                    continue
                frees = set()
                for a in (_flat_rels(r) or ()):
                    frees |= a[1].free_symbols | a[2].free_symbols
                if len(frees) == 1:
                    sym = frees.pop()
                    dom = env.domain(sym)[1]
                    truth = _guarded(lambda: _crel_truth(r, sym, dom))
                    env.refs.append(Ref(sym, _flat_rels(r) or (), chain.nice(truth), "prove", f"{w}.{st.name}"))
        except (ValueError, TypeError, AttributeError, VetOpen):
            continue  # a statement the vet layer cannot read binds nothing


def _guarded(fn):
    try:
        return call_with_timeout(fn, 0.3, "vet basis")
    except Exception:  # noqa: BLE001 - an unreadable basis relation anchors nothing
        return None


_MATH = re.compile(r"\$([^$]+)\$")
# choice options: from a 「A.」/「(B)」/「C、」 label to the end of the line or sentence
_OPTION = re.compile(r"(?:^|(?<=[\s　（(）)，。；;:：]))[（(]?[A-HＡ-Ｈ][)）]?\s*[.．、:：]")
# a conditional / premise clause: 若 / 当 / 如果 / 假如 / 假设 / 倘若 … up to 时 / 则 / ， / 。
_COND = re.compile(r"(?:若|当|如果|假如|假设|倘若|要是)[^，,。；;！？!?\n]*?(?:时|则|，|,|。|；|;|\n|$)")


def _premise_spans(problem: str) -> list[tuple[int, int]]:
    """Character spans of the problem text whose relations must not anchor anything: choice options
    (a wrong option is printed on purpose) and conditional clauses (「当 $x=4$ 时」, 「若 $x>5$」)."""
    spans = []
    for m in _OPTION.finditer(problem):
        ends = [k for k in (problem.find(c, m.end()) for c in "\n。；;") if k >= 0]
        spans.append((m.start(), min(ends) if ends else len(problem)))
    for m in _COND.finditer(problem):
        spans.append((m.start(), m.end()))
    return spans


# 2026-12-13: a problem typed (or transcribed) without $…$ still states relations: 「已知tanα=2」, 「解不等式x^2-5x+6>0」.
# A run of formula characters with a relation symbol (= < > ≤ ≥ ≠), between Chinese text and punctuation, is read as one
# when every letter run in it is unambiguous: one letter, a function name, or a function name and one letter (sinx); a
# letter run like AB, cm or a1 (a product? a unit? a subscript?) makes the run unreadable and it anchors nothing.
_PLAIN_RUN = re.compile(r"[A-Za-z0-9.α-ωΑ-Ωπ√²³^_+\-−*×·/÷()（）=＝<>＜＞≤≥≠⩽⩾ ]+")
_PLAIN_REL = re.compile(r"[=＝<>＜＞≤≥≠⩽⩾]")
_PLAIN_FUNC = ("arcsin", "arccos", "arctan", "sin", "cos", "tan", "cot", "sec", "csc", "ln", "lg", "log", "exp")
_LETTERS = re.compile(r"[A-Za-z]+")
_NOT_PLAIN_BEFORE = frozenset("∠△▲⊙□弧$\\{[|")
_NOT_PLAIN_AFTER = frozenset("°′″%‰$\\}]|")


def plain_relations(problem: str) -> list[tuple[int, str]]:
    """(offset, LaTeX) of the relations written without ``$`` in the problem text (outside its ``$…$`` spans)."""
    blank = _MATH.sub(lambda m: " " * len(m.group()), problem)
    out: list[tuple[int, str]] = []
    for m in _PLAIN_RUN.finditer(blank):
        run = m.group().strip()
        before, after = blank[m.start() - 1:m.start()], blank[m.end():m.end() + 1]
        if before in _NOT_PLAIN_BEFORE or after in _NOT_PLAIN_AFTER:  # ∠A=60°, AB=2cm: not a plain relation
            continue
        if not _PLAIN_REL.search(run) or not re.search(r"[A-Za-zα-ωΑ-Ωπ]", run):
            continue
        sides = [x.strip() for x in _PLAIN_REL.split(run)]
        if any(not x for x in sides):
            continue
        tex, ok = [], True
        pos = 0
        for lm in _LETTERS.finditer(run):
            word, rest = lm.group(), ""
            nxt = run[lm.end():lm.end() + 1]
            fn = next((f for f in _PLAIN_FUNC if word.startswith(f)), None)
            if len(word) == 1:
                conv = word
            elif fn is not None and len(word) - len(fn) <= 1:
                conv, rest = "\\" + fn + " ", word[len(fn):]
            else:
                ok = False
                break
            if nxt.isdigit() and not (fn is not None and not rest):  # a1, x2: a subscript or a product?
                ok = False
                break
            tex.append(run[pos:lm.start()] + conv + rest)
            pos = lm.end()
        if ok:
            out.append((m.start() + m.group().index(run), "".join(tex) + run[pos:]))
    return out


_PLAIN_LENGTH = re.compile(r"(?<![A-Za-z])([A-Z])([A-Z])\s*[=＝]\s*(\d+(?:\.\d+)?)(?![\d.A-Za-z°%′″\u4e00-\u9fff])")
_TEX_LENGTH = re.compile(r"\s*([A-Z])\s*([A-Z])\s*=\s*([^=<>]+)")


def _problem_lengths(env: Env, problem: str, skip: list) -> None:
    r"""2026-12-13: the problem's own lengths of segments named by its points (「AC=3」, ``$BC=\sqrt{3}$``; not inside a
    conditional clause or a choice option, no unit after the number) bind those names, in both orders. Two different
    values for one segment bind neither."""
    if not env.points:
        return
    got: dict = {}
    blank = _MATH.sub(lambda m: " " * len(m.group()), problem)
    found = [(m.start(), m.group(1), m.group(2), m.group(3)) for m in _PLAIN_LENGTH.finditer(blank)]
    for m in _MATH.finditer(problem):
        for part in re.split(r"[,，;；]|\\quad", m.group(1)):
            t = _TEX_LENGTH.fullmatch(part)
            if t:
                found.append((m.start(), t.group(1), t.group(2), t.group(3)))
    for start, a, b, rhs in found:
        if a == b or not {a, b} <= env.points or any(x <= start < y for x, y in skip):
            continue
        try:
            segs = read(rhs, NO_NAMES)
        except (VetOpen, RecursionError, ValueError, TypeError):
            continue
        if len(segs) != 1 or not isinstance(segs[0], Piece) or segs[0].ops or segs[0].unit_state:
            continue
        v = segs[0].sides[0].expr
        if not isinstance(v, sp.Expr) or v.free_symbols or not v.is_positive:
            continue
        for key in (a + b, b + a):
            got.setdefault(key, set()).add(v)
    for key, vals in got.items():
        if len(vals) == 1 and key not in env.table:
            env.table[key] = next(iter(vals))


def _problem_refs(env: Env, problem: str) -> None:
    problem = problem or ""
    skip = _premise_spans(problem)
    _problem_lengths(env, problem, skip)
    found = [(m.start(), m.group(1)) for m in _MATH.finditer(problem)] + plain_relations(problem)
    ranges: dict = {}  # Symbol -> [sp.Set]: what the problem says about the range of a bare unknown
    for start, tex in found:
        if any(a <= start < b for a, b in skip):
            continue
        try:
            segs = read(tex, env)
        except VetOpen:
            continue
        for seg in segs:
            if not isinstance(seg, Piece) or not seg.ops or "approx" in seg.ops or seg.unit_state:
                continue
            atoms = tuple((op, seg.sides[k].expr, seg.sides[k + 1].expr) for k, op in enumerate(seg.ops))
            bound = _range_of(atoms)
            if bound is not None:
                ranges.setdefault(bound[0], []).append(bound[1])
            if "in" in seg.ops:
                continue
            frees = set().union(*(a[1].free_symbols | a[2].free_symbols for a in atoms))
            if len(frees) != 1 or "__" in str(next(iter(frees))):
                continue
            sym = frees.pop()
            dom = env.domain(sym)[1]

            def solve(atoms=atoms, sym=sym, dom=dom):
                out = dom
                for op, lhs, rhs in atoms:
                    t = chain.atom_truth(op, lhs, rhs, sym, dom)
                    if t is None:
                        return None
                    out = sp.Intersection(out, t)
                return out

            truth = chain.nice(_guarded(solve))
            if truth is not None:
                env.refs.append(Ref(sym, atoms, truth, "problem", "problem"))
            samples = _guarded(lambda atoms=atoms, sym=sym, dom=dom: _samples(atoms, sym, dom))
            if samples:
                env.givens.setdefault(sym, []).append(samples)
    _narrow_givens(env, problem, skip, ranges)


# 2026-12-13 (g11: 「已知sinα=3/5，且α为锐角」 — sin α = 3/5 alone has solutions with cos α = ±4/5, so cos α = 4/5 and
# every line after it stayed open / premise). The kind of an angle said in words: 锐角 / 钝角 / 第一…四象限角.
_ANGLE_WORD = re.compile(r"([α-ωA-Za-z])\s*(?:为|是)\s*(锐角|钝角|第([一二三四])象限(?:的)?角)")
_QUADRANT = {"一": 1, "二": 2, "三": 3, "四": 4}


def _range_of(atoms: tuple):
    r"""(unknown, set) when a relation of the problem only bounds a bare unknown by constants (``0<α<\frac{\pi}{2}``,
    ``x>0``, ``α∈(0,π)``); None for anything else (an equation, ``x^2-5x+6>0``: a relation to solve is no range)."""
    syms = set()
    for op, lhs, rhs in atoms:
        if op == "in":
            if not isinstance(lhs, sp.Symbol) or not isinstance(rhs, sp.Set) or rhs.free_symbols:
                return None
            syms.add(lhs)
            continue
        if op not in ("lt", "le", "gt", "ge"):
            return None
        free = [x for x in (lhs, rhs) if getattr(x, "free_symbols", None)]
        if len(free) != 1 or not isinstance(free[0], sp.Symbol):
            return None
        syms.add(free[0])
    if len(syms) != 1:
        return None
    sym = syms.pop()
    if "__" in sym.name:
        return None
    out = sp.S.Reals
    try:
        for op, lhs, rhs in atoms:
            t = chain.atom_truth(op, lhs, rhs, sym, sp.S.Reals)
            if t is None:
                return None
            out = sp.Intersection(out, t)
    except Exception:  # noqa: BLE001 - an unreadable bound narrows nothing
        return None
    return sym, out


def _in_angle_kind(word: str, quadrant: str | None, v) -> bool:
    """Is the angle ``v`` (radians) of this kind? 锐角 (0, π/2), 钝角 (π/2, π), 第 k 象限角 ((k-1)π/2, kπ/2) mod 2π."""
    x = sp.N(v, 30)
    if word == "锐角":
        return bool(0 < x < sp.pi / 2)
    if word == "钝角":
        return bool(sp.pi / 2 < x < sp.pi)
    k = _QUADRANT[quadrant]
    r = sp.N(sp.Mod(v, 2 * sp.pi), 30)
    return bool((k - 1) * sp.pi / 2 < r < k * sp.pi / 2)


def _narrow_givens(env: Env, problem: str, skip: list, ranges: dict) -> None:
    """The givens of an unknown are all the problem says about it: keep the solutions of each given equation that also
    lie in every range of that unknown (``ranges``) and are of the angle kind the problem names (「α为锐角」). Words or
    relations inside a conditional clause or a choice option (``skip``) narrow nothing; a given left with no solution is
    dropped (the problem contradicts itself, or was misread: it then backs nothing)."""
    kinds: dict = {}
    for m in _ANGLE_WORD.finditer(problem):
        if any(a <= m.start() < b for a, b in skip):
            continue
        try:
            segs = read(m.group(1), env)
        except VetOpen:
            continue
        side = segs[0].sides[0].expr if len(segs) == 1 and isinstance(segs[0], Piece) and not segs[0].ops else None
        if isinstance(side, sp.Symbol):
            kinds.setdefault(side, []).append((m.group(2) if not m.group(3) else "象限", m.group(3)))
    for sym, lists in list(env.givens.items()):
        rs, ks = ranges.get(sym, []), kinds.get(sym, [])
        if not rs and not ks:
            continue

        def keep(v, rs=rs, ks=ks) -> bool:
            try:
                return all(r.contains(v) is sp.true for r in rs) and all(_in_angle_kind(w, q, v) for w, q in ks)
            except Exception:  # noqa: BLE001 - undecided: the solution is not shown to be excluded, keep it
                return True

        narrowed = [[v for v in samples if keep(v)] for samples in lists]
        narrowed = [vs for vs in narrowed if vs]
        if narrowed:
            env.givens[sym] = narrowed
        else:
            del env.givens[sym]


_PERIODS = range(-2, 3)  # the solutions of a periodic relation tried: five periods around 0
_MAX_SAMPLES = 12


def _samples(atoms: tuple, sym: sp.Symbol, dom) -> list | None:
    """Solutions of a plain conjunction of equations that stand for all of them: every element of a finite set, or
    the solutions of a few periods of an ``ImageSet`` family (``n·π + atan 2``) inside the domain; None when the set
    is not of these kinds (an interval, a condition set, an inequality)."""
    if not atoms or any(op != "eq" for op, _, _ in atoms):
        return None
    op, lhs, rhs = atoms[0]
    s = sp.solveset(lhs - rhs, sym, sp.S.Reals)
    parts = list(s.args) if isinstance(s, sp.Union) else [s]
    out: list = []
    for part in parts:
        if isinstance(part, sp.FiniteSet):
            out += list(part)
        elif isinstance(part, sp.ImageSet) and len(part.lamda.variables) == 1 and part.base_sets[0] == sp.S.Integers:
            out += [part.lamda(k) for k in _PERIODS]
        else:
            return None
    vals = []
    for v in out:
        if not (v.is_number and v.is_real) or dom.contains(v) is not sp.true:
            continue
        if all(rel_holds(o, a.subs(sym, v), b.subs(sym, v)) for o, a, b in atoms[1:]):
            vals.append(v)
    return vals[:_MAX_SAMPLES] or None


def rel_holds(op: str, a, b) -> bool:
    """An equation between two constants, exactly (SymPy's ``simplify``) and then to 30 digits."""
    d = a - b
    if d == 0 or sp.simplify(d) == 0:
        return True
    v = sp.N(d, 30)
    return bool(v.is_number and abs(v) < sp.Float("1e-25"))


def _units(env: Env, basis: VetBasis) -> None:
    """v0.8: does the basis write units, and the first unit it writes for each dimension."""
    written = []
    for scene in basis.scenes:
        if isinstance(scene, CalcScene):
            stmts = sorted([*scene.vars, *scene.lets, *scene.checks], key=lambda d: d.line)
            written += [getattr(d, "unit", None) for d in stmts]
    written += [getattr(f, "unit", None) for f in basis.facts.values()]
    for text in written:
        unit = _unit(text)
        if unit is not None:
            env.units_on = True
            env.ref_units.setdefault(unit.dim, unit)


def build(basis: VetBasis) -> Env:
    """The environment of one basis. Pure; the caller caches it by ``fingerprint``."""
    env = Env(fp=fingerprint(basis))
    _units(env, basis)
    for scene in basis.scenes:
        if isinstance(scene, CalcScene):
            _scene_env(env, scene, basis)
    # facts with a board name (template figures, value(a, 10) asks)
    for key, fact in basis.facts.items():
        if key not in env.facts:
            val = _value_of_fact(fact)
            if val is not None:
                env.facts[key] = (val, fact.vet == "open")
        if fact.bind and key in env.facts and isinstance(env.facts[key][0], sp.Expr):
            env.table.setdefault(norm_key(fact.bind), env.facts[key][0])
    # explicit bindings from the compiler win
    for name, target in basis.binds.items():
        k = norm_key(name)
        if target in env.facts and isinstance(env.facts[target][0], sp.Expr):
            env.table[k] = env.facts[target][0]
        elif target in env.funcs:
            env.table[k] = ("func", target)
        elif target in env.names:
            env.table[k] = env.names[target]
        elif "." in target and target.split(".", 1)[1] in env.names:  # "W.d": a let / var of calc block W
            env.table[k] = env.names[target.split(".", 1)[1]]
        elif "." in target and target.split(".", 1)[1] in env.funcs:
            env.table[k] = ("func", target.split(".", 1)[1])
    _bind_probability(env)
    _points(env, basis)
    multi = {k for k in env.table if "_" not in k and len(k) > 1}
    multi |= {k for k in env.names if len(k) > 1 and re.fullmatch(r"[A-Za-z]+\d*|[A-Za-z]\d+", k)}
    env.multi = frozenset(m for m in multi if m.isascii() and m.isalnum())
    _problem_refs(env, basis.problem)
    return env


# 2026-12-13 (g11: 「$AB=\sqrt{5^2-3^2}=4$」「$\cos\alpha=\dfrac{AB}{AC}$」 were read as products of two letters). Capital letters
# the problem names as points: after △ ∠ ⊙ / 三角形 / 四边形 / 线段 / 点 …, or inside $\triangle ABC$, $\angle ABC$.
_POINT_HEAD = re.compile(r"(?:Rt\s*)?(?:△|▲|∠|⊙|\\triangle|\\angle|\\odot|三角形|四边形|五边形|多边形|平行四边形|梯形|矩形|长方形|正方形|"
                         r"菱形|线段|直线|射线|弦|圆|棱锥|棱柱|长方体|正方体|四面体|点)\s*((?:[A-Z]\s*[′']*\s*(?:[、，,和与及\-–]\s*)?)+)")


def _points(env: Env, basis: VetBasis) -> None:
    """``Env.points``: the capital letters the problem text or a figure of the basis uses as points (a diagram's ``pt``, the
    vertices of a plane2d / solid3d figure), minus any letter the basis binds otherwise (a calc name, a function, ``P``).
    ``Env.seg_labels``: the lengths a diagram writes for its segments (``_diagram_lengths``)."""
    found: set[str] = set()
    for m in _POINT_HEAD.finditer(basis.problem or ""):
        found |= set(re.findall(r"[A-Z]", m.group(1)))
    for scene in basis.scenes:
        kind = getattr(scene, "kind", None)
        if kind in ("diagram", "plane2d"):
            found |= {p.name for p in scene.pts if re.fullmatch(r"[A-Z]", p.name)}
        if kind == "plane2d":
            found |= {x.name for x in scene.lets if re.fullmatch(r"[A-Z]", x.name)}
        if kind == "solid3d":
            for seg in scene.segs:
                found |= set(re.findall(r"[A-Z](?![0-9′'])", seg))
    taken = {k for k in env.table if len(k) == 1} | {k for k in env.names if len(k) == 1} | set(env.funcs) | env.declared
    env.points = frozenset(found - taken)
    if not env.points:
        return
    for key in list(env.table):  # a fact bound to AB is BA's length too
        if len(key) == 2 and set(key) <= env.points and key[::-1] not in env.table:
            env.table[key[::-1]] = env.table[key]
    for scene in basis.scenes:
        if getattr(scene, "kind", None) == "diagram":
            for name, value in _diagram_lengths(scene, env.points).items():
                if env.seg_labels.get(name, value) != value:
                    env.seg_labels[name] = None  # two labels disagree: neither is a length
                else:
                    env.seg_labels.setdefault(name, value)
    env.seg_labels = {k: v for k, v in env.seg_labels.items() if v is not None}


_LABEL_NUM = re.compile(r"\$?\s*([^$]+?)\s*\$?")


def _label_value(text: str | None):
    r"""A label that is one positive number (``5``, ``$\sqrt{3}$``, ``$\frac{1}{2}$``) → its value, else None."""
    if not text:
        return None
    m = _LABEL_NUM.fullmatch(text.strip())
    if m is None or re.search(r"[A-Za-z\u4e00-\u9fff]", re.sub(r"\\(?:sqrt|d?frac)", "", m.group(1))):
        return None
    try:
        segs = read(m.group(1), NO_NAMES)
    except (VetOpen, RecursionError, ValueError, TypeError):
        return None
    if len(segs) != 1 or not isinstance(segs[0], Piece) or segs[0].ops:
        return None
    v = segs[0].sides[0].expr
    if not isinstance(v, sp.Expr) or v.free_symbols or not v.is_positive:
        return None
    return v


def _diagram_lengths(scene, points: frozenset) -> dict:
    """The lengths a diagram writes for its segments: a ``line`` / ``arrow`` between two named points with a number as its
    label, or a free ``label`` that is a number and sits by one segment (its anchor nearer that segment's midpoint than
    half the segment's length, and less than half as far as any other segment's). Coordinates are layout numbers, never
    a length (``DiagramScene``); a label is what the lesson says the length is, so it is only a definition (``defs``:
    used once the board meets the basis with it)."""
    at = {p.name: (float(p.at[0]), float(p.at[1])) for p in scene.pts}

    def name_of(pt) -> str | None:
        if isinstance(pt, str):
            return pt if pt in at else None
        hit = [n for n, xy in at.items() if abs(xy[0] - float(pt[0])) < 1e-9 and abs(xy[1] - float(pt[1])) < 1e-9]
        return hit[0] if len(hit) == 1 else None

    segs: dict[str, tuple] = {}
    out: dict = {}
    for item in scene.items:
        names = [name_of(p) for p in item.pts]
        if item.kind in ("line", "arrow") and len(names) == 2 and all(names):
            key = names[0] + names[1]
            if set(key) <= points and names[0] != names[1]:
                segs[key] = (at[names[0]], at[names[1]])
                v = _label_value(item.label)
                if v is not None:
                    out[key] = v
        if item.kind == "poly" and len(names) >= 3 and all(names):
            for a, b in zip(names, names[1:] + names[:1]):
                if a != b and {a, b} <= points:
                    segs.setdefault(a + b, (at[a], at[b]))
    for item in scene.items:
        if item.kind != "label" or len(item.pts) != 1 or isinstance(item.pts[0], str):
            continue
        v = _label_value(item.label)
        if v is None:
            continue
        x, y = float(item.pts[0][0]), float(item.pts[0][1])
        dists = []
        for key, ((x1, y1), (x2, y2)) in segs.items():
            length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
            d = ((x - (x1 + x2) / 2) ** 2 + (y - (y1 + y2) / 2) ** 2) ** 0.5
            dists.append((d, length, key))
        dists.sort()
        if not dists or dists[0][0] > dists[0][1] / 2 or (len(dists) > 1 and dists[0][0] * 2 > dists[1][0]):
            continue
        key = dists[0][2]
        if out.get(key, v) != v:
            out[key] = None
        else:
            out[key] = v
    res = {}
    for key, v in out.items():
        if v is None:
            continue
        for k in (key, key[::-1]):
            if res.get(k, v) != v:
                res[k] = None
            else:
                res[k] = v
    return {k: v for k, v in res.items() if v is not None}


def _bind_probability(env: Env) -> None:
    """2026-12-13 (g07: 「$P=\\dfrac{4}{10}=\\dfrac{2}{5}$」 stayed ``premise``, P being a free unknown). The problem
    card names the probability ``P`` and fig@v4 asks it as ``p`` (a quantity's name in lower case); the board writes
    ``P``. A bare ``P`` (not ``P(A)``, which stays a placeholder: it may be another event's probability) means the calc
    ask ``p`` when that is unambiguous: exactly one calc block asks ``p``, its value is a number in [0, 1], its dual
    reading agreed, and nothing else (a calc name, a function, a compiler binding) is called ``P`` or ``p``."""
    if "P" in env.table or "P" in env.names or env.funcs.get("P") or env.funcs.get("p"):
        return
    keys = [k for k in env.facts if k.split(".", 1)[-1] == "p"]
    if len(keys) != 1:
        return
    val, model = env.facts[keys[0]]
    if model or not isinstance(val, sp.Expr) or val.free_symbols or not val.is_number:
        return
    if env.names.get("p") is not None and env.names["p"] != val:
        return
    if val.is_nonnegative is True and (1 - val).is_nonnegative is True:
        env.table["P"] = val


EMPTY = Env()
NO_NAMES = NoNames()

__all__ = ["CJoin", "CRel", "Env", "Ref", "build", "fingerprint", "norm_key", "parse_calc", "Group"]
