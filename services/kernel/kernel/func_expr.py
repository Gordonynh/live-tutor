"""Whitelist grammar of the plot2d kernel: function bodies (``x^3 - 3*x + 1``) and the scalar
expressions of ``span``, ``at``, ``value``, ``val`` and ``check`` (``lo^3``, ``-3*lo``, ``e/2``).

Same approach as ``exprs.py`` (Lark parses, a transformer builds the SymPy tree from a fixed set
of nodes, nothing is ever handed to ``eval`` / ``sympify`` / ``parse_expr``), but with the function
set of docs/V02-ARCH.md §2.1: ``sqrt exp ln sin cos tan abs``, the constants ``pi`` and ``e``, and
the variable ``x`` inside a function body only. There is no implicit multiplication: ``3*x``.

A power takes a small constant exponent (``x^3``, ``x^(1/2)``); a variable exponent is allowed
over a positive constant base (``e^x``, ``2^(x-1)``).

v0.5 (docs/V05-ARCH.md §2.3.1): the same grammar also reads the expressions of a ``calc`` block
through the ``CALC`` dialect: the function set grows by ``asin acos atan floor ceil choose perm
fact gcd lcm`` (``choose`` / ``perm`` / ``gcd`` / ``lcm`` take two arguments), exponents may be
larger, a variable exponent may stand over any non-zero constant base (``(-1)^n``, ``(1/2)^k``),
and the caller may resolve the calls the dialect does not know (the block's own functions, the
relations ``eq lt le gt ge any all``) with ``call``. The plot2d path (no dialect) is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import sympy as sp
from lark import Lark, Transformer, v_args
from lark.exceptions import LarkError, VisitError

from .errors import KernelError

X = sp.Symbol("x", real=True)  # the one variable of every function

GRAMMAR = r"""
?start: sum
?sum: term
    | sum "+" term      -> add
    | sum "-" term      -> sub
?term: factor
    | term "*" factor   -> mul
    | term "/" factor   -> div
?factor: "-" factor     -> neg
    | "+" factor
    | power
?power: atom "^" factor      -> pow
    | atom "**" factor       -> pow
    | atom
?atom: NUMBER           -> number
    | NAME "(" sum ("," sum)* ")"  -> call
    | NAME              -> name
    | "(" sum ")"
NAME: /[A-Za-z_][A-Za-z0-9_]*/
NUMBER: /\d+(\.\d+)?/
%import common.WS
%ignore WS
"""

FUNCS: dict[str, Callable[[sp.Expr], sp.Expr]] = {
    "sqrt": sp.sqrt, "exp": sp.exp, "ln": sp.log, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "abs": sp.Abs,
}
CONSTS: dict[str, sp.Expr] = {"pi": sp.pi, "e": sp.E}
RESERVED = frozenset({"x", "lo", "hi", "span", *CONSTS, *FUNCS})
MAX_LEN = 200
MAX_DIGITS = 12
MAX_EXPONENT = 12

_parser = Lark(GRAMMAR, parser="lalr", maybe_placeholders=False)

Resolver = Callable[[str], "sp.Expr | None"]
Caller = Callable[[str, list], "sp.Basic | None"]


def _perm(n, k):
    return sp.ff(n, k)  # n (n-1) … (n-k+1)


def _int_only(name: str, fn: Callable) -> Callable:
    def run(*args):
        if any(a.free_symbols or a.is_integer is not True for a in args):
            raise KernelError(f"{name}(…) 只接受整数")
        return fn(*args)

    return run


@dataclass(frozen=True)
class Dialect:
    """What one expression language allows beyond the shared grammar."""

    funcs: dict[str, tuple[Callable[..., sp.Expr], int]] = field(default_factory=dict)  # name -> (fn, arity)
    max_len: int = MAX_LEN
    max_exponent: int = MAX_EXPONENT
    free_base: bool = False  # a variable exponent over any non-zero constant base


PLOT = Dialect({name: (fn, 1) for name, fn in FUNCS.items()})
CALC_FUNCS: dict[str, tuple[Callable[..., sp.Expr], int]] = {
    **PLOT.funcs,
    "asin": (sp.asin, 1), "acos": (sp.acos, 1), "atan": (sp.atan, 1),
    "floor": (sp.floor, 1), "ceil": (sp.ceiling, 1),
    "choose": (sp.binomial, 2), "perm": (_perm, 2), "fact": (sp.factorial, 1),
    "gcd": (_int_only("gcd", sp.gcd), 2), "lcm": (_int_only("lcm", sp.lcm), 2),
}
CALC = Dialect(CALC_FUNCS, max_len=400, max_exponent=100, free_base=True)


@v_args(inline=True)
class _Build(Transformer):
    def __init__(self, resolve: Resolver, dialect: Dialect = PLOT, call: Caller | None = None):
        super().__init__()
        self._resolve = resolve
        self._dialect = dialect
        self._call = call

    def number(self, tok):
        s = str(tok)
        if len(s) > MAX_DIGITS:
            raise KernelError(f"number literal too long: {s}")
        return sp.Rational(s)

    def name(self, tok):
        s = str(tok)
        if s in CONSTS:
            return CONSTS[s]
        v = self._resolve(s)
        if v is None:
            raise KernelError(f"unknown name '{s}' in expression")
        return v

    def call(self, tok, *args):
        name = str(tok)
        known = self._dialect.funcs.get(name)
        if known is not None:
            fn, arity = known
            if len(args) != arity:
                raise KernelError(f"function '{name}' takes {arity} argument{'s' * (arity != 1)}, got {len(args)}")
            return fn(*args)
        if self._call is not None:
            out = self._call(name, list(args))
            if out is not None:
                return out
        raise KernelError(f"function '{tok}' is not allowed in expressions")

    def add(self, a, b):
        return a + b

    def sub(self, a, b):
        return a - b

    def mul(self, a, b):
        return a * b

    def div(self, a, b):
        if b == 0:
            raise KernelError("division by zero")
        return a / b

    def neg(self, a):
        return -a

    def pow(self, a, b):
        if b.is_Rational:
            if abs(b.p) > self._dialect.max_exponent or b.q > MAX_EXPONENT:
                raise KernelError(f"exponent too large: {b}")
            if a == 0 and b < 0:
                raise KernelError("division by zero")
            return a**b
        if self._dialect.free_base and not a.free_symbols and a.is_zero is False and a.is_real:
            return a**b
        if a.free_symbols or a.is_positive is not True:
            raise KernelError("a variable exponent needs a positive constant base (e^x, 2^x); otherwise the "
                              "exponent must be a small constant")
        return a**b


def parse(text: str, resolve: Resolver, line: int | None = None, *, dialect: Dialect = PLOT,
          call: Caller | None = None) -> sp.Expr:
    """Text -> SymPy over the whitelist. ``resolve(name)`` supplies every name that is not a
    constant (return None for unknown). ``dialect`` widens the language (``CALC``); ``call(name,
    args)`` builds the calls the dialect does not know (return None to refuse). Raises
    ``KernelError`` on anything else."""
    text = text.strip()
    if not text:
        raise KernelError("empty expression", line)
    if len(text) > dialect.max_len:
        raise KernelError("expression too long", line)
    try:
        out = _Build(resolve, dialect, call).transform(_parser.parse(text))
    except VisitError as e:
        if isinstance(e.orig_exc, KernelError):
            raise KernelError(e.orig_exc.msg, line) from None
        raise KernelError(f"cannot evaluate expression '{text}': {e.orig_exc}", line) from None
    except LarkError as e:
        raise KernelError(f"cannot parse expression '{text}': {str(e).splitlines()[0]}", line) from None
    if out.has(sp.zoo, sp.nan, sp.oo, sp.I):
        raise KernelError(f"expression '{text}' is undefined or not real", line)
    return out


def parse_body(text: str, line: int | None = None) -> sp.Expr:
    """A function body in ``x``, expanded."""
    return sp.expand(parse(text, lambda name: X if name == "x" else None, line))


def parse_number(text: str, names: dict[str, sp.Expr], line: int | None = None) -> sp.Expr:
    """A scalar expression over the given names (``lo``, ``hi``, earlier scalar asks): a real constant."""
    out = parse(text, names.get, line)
    if out.free_symbols or out.is_real is False:
        raise KernelError(f"expression '{text.strip()}' is not a real number", line)
    return out
