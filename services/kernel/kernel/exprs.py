"""Whitelist grammar for scalar expressions (``2*pi/3``, ``sqrt(6)/3``, ``a/2``, ``BE^2 + DE^2``).

Model output is untrusted, so nothing here goes through ``eval`` / ``sympify`` / ``parse_expr``:
Lark parses the text and a transformer builds the SymPy tree from a fixed set of nodes.

Allowed: decimal and integer literals, ``+ - * /``, ``^`` or ``**`` (small constant exponents
only), parentheses, ``pi`` / ``π``, ``√x``, a trailing ``°`` (degrees to radians), the functions in
``FUNCS``, and names resolved by the caller (params, earlier ``ask`` names, segment names as
lengths).
"""

from __future__ import annotations

from typing import Callable

import sympy as sp
from lark import Lark, Transformer, v_args
from lark.exceptions import LarkError, VisitError

from .errors import KernelError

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
?power: postfix "^" factor   -> pow
    | postfix "**" factor    -> pow
    | postfix
?postfix: atom "°"      -> deg
    | atom
?atom: NUMBER           -> number
    | NAME "(" sum ("," sum)* ")" -> call
    | NAME              -> name
    | "√" atom          -> root
    | "(" sum ")"
NAME: /[A-Za-zπ_][A-Za-z0-9_]*/
NUMBER: /\d+(\.\d+)?/
%import common.WS
%ignore WS
"""

FUNCS: dict[str, Callable[..., sp.Expr]] = {
    "sqrt": sp.sqrt,
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "arcsin": sp.asin,
    "arccos": sp.acos,
    "arctan": sp.atan,
    "abs": sp.Abs,
}
CONSTS = {"pi": sp.pi, "π": sp.pi}
MAX_LEN = 200
MAX_DIGITS = 12
MAX_EXPONENT = 12

_parser = Lark(GRAMMAR, parser="lalr", maybe_placeholders=False)

Resolver = Callable[[str], "sp.Expr | None"]


@v_args(inline=True)
class _Build(Transformer):
    def __init__(self, resolve: Resolver | None):
        super().__init__()
        self._resolve = resolve

    def number(self, tok):
        s = str(tok)
        if len(s) > MAX_DIGITS:
            raise KernelError(f"number literal too long: {s}")
        return sp.Rational(s)

    def name(self, tok):
        s = str(tok)
        if s in CONSTS:
            return CONSTS[s]
        v = self._resolve(s) if self._resolve else None
        if v is None:
            raise KernelError(f"unknown name '{s}' in expression")
        return v

    def call(self, tok, *args):
        fn = FUNCS.get(str(tok))
        if fn is None:
            raise KernelError(f"function '{tok}' is not allowed in expressions")
        if len(args) != 1:
            raise KernelError(f"{tok}() takes one argument")
        return fn(args[0])

    def root(self, x):
        return sp.sqrt(x)

    def deg(self, x):
        return x * sp.pi / 180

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
        if not (b.is_Rational and abs(b) <= MAX_EXPONENT and b.q <= MAX_EXPONENT):
            raise KernelError(f"exponent must be a small constant, got {b}")
        if a == 0 and b < 0:
            raise KernelError("division by zero")
        return a**b


def parse_scalar(text: str, resolve: Resolver | None = None, line: int | None = None) -> sp.Expr:
    """Parse a scalar expression into SymPy. ``resolve(name)`` supplies non-constant names
    (return ``None`` for unknown). Raises ``KernelError`` on anything outside the whitelist."""
    text = text.strip()
    if not text:
        raise KernelError("empty expression", line)
    if len(text) > MAX_LEN:
        raise KernelError("expression too long", line)
    try:
        out = _Build(resolve).transform(_parser.parse(text))
    except VisitError as e:
        if isinstance(e.orig_exc, KernelError):
            raise KernelError(e.orig_exc.msg, line) from None
        raise KernelError(f"cannot evaluate expression '{text}': {e.orig_exc}", line) from None
    except LarkError as e:
        raise KernelError(f"cannot parse expression '{text}': {str(e).splitlines()[0]}", line) from None
    if out.has(sp.zoo, sp.nan, sp.oo, sp.I):
        raise KernelError(f"expression '{text}' is undefined or not real", line)
    return out
