from __future__ import annotations

import pytest
import sympy as sp

from kernel import KernelError
from kernel.exprs import parse_scalar

a = sp.Symbol("a", positive=True)
env = {"a": a, "be": 2 * sp.sqrt(6) / 3}.get


@pytest.mark.parametrize("text, want", [
    ("2*pi/3", 2 * sp.pi / 3),
    ("sqrt(6)/3", sp.sqrt(6) / 3),
    ("-1/2", sp.Rational(-1, 2)),
    ("120°", 2 * sp.pi / 3),
    ("π/3", sp.pi / 3),
    ("2*√6/3", 2 * sp.sqrt(6) / 3),
    ("0.5*a", a / 2),
    ("a^2 + 1", a**2 + 1),
    ("2**3", 8),
    ("be^2", sp.Rational(8, 3)),
    ("(1 + sqrt(5))/2", (1 + sp.sqrt(5)) / 2),
    ("acos(-1/2)", 2 * sp.pi / 3),
])
def test_parses(text, want):
    assert sp.simplify(parse_scalar(text, env) - want) == 0


@pytest.mark.parametrize("text", [
    '__import__("os").system("true")', "a.real", "exp(1)", "x + 1", "1/0", "9^9^9", "2 3", "", "a[0]",
    "lambda: 1", "sqrt(-1)", "1" * 20, "sqrt(1, 2)", "2^a",
])
def test_rejects(text):
    with pytest.raises(KernelError) as e:
        parse_scalar(text, env, line=12)
    assert e.value.line == 12 and str(e.value).startswith("line 12: ")
