"""Readings of the calc kernel (docs/V05-ARCH.md §2.3.1): the Chinese and LaTeX forms of the five
calc fact kinds. Numbers are read by ``reader_zh`` and expressions by ``func_read``; this module adds
what those two do not have and changes nothing there.

    expr_spoken(binomial(n, 2))                     -> C n 二
    solution_spoken(x, Union((-oo, -1), (4, oo)))   -> x 小于负一或 x 大于四
    solution_spoken(x, Interval.open(-1, 4))        -> x 大于负一且小于四
    solution_spoken(x, {1, 3})                      -> x 等于一或三
    solution_tex(Union(...))                        -> (-\\infty,-1)\\cup(4,+\\infty)

The forms of one fact are returned as a dict ``{exact, latex, spoken, float}`` (``contracts.FactForm``).
"""

from __future__ import annotations

import sympy as sp

from . import func_read as fr
from . import reader_zh as rd

REL_ZH = {"eq": "等于", "lt": "小于", "le": "小于等于", "gt": "大于", "ge": "大于等于"}
REL_TEX = {"eq": "=", "lt": "<", "le": r"\le", "gt": ">", "ge": r"\ge"}
_REL_OF = {sp.Equality: "eq", sp.StrictLessThan: "lt", sp.LessThan: "le", sp.StrictGreaterThan: "gt",
           sp.GreaterThan: "ge"}
TRUE_TEX, FALSE_TEX = r"\text{true}", r"\text{false}"


class CalcReadError(rd.ReaderError):
    """No reading rule for a calc value."""


# ---------------------------------------------------------------- expressions


def _named(e: sp.Expr) -> sp.Expr:
    """Function nodes ``reader_zh`` / ``func_read`` have no rule for, turned into named quantities
    (the trick ``func_read`` uses for ln): 组合数, 排列数, 阶乘, 取整."""

    def inner(arg: sp.Expr) -> str:
        said = expr_spoken(arg).replace(" ", "")
        return f"括号{said}括号完" if arg.is_Add else said

    def sym(text: str) -> sp.Symbol:
        return sp.Symbol(text, real=True)

    rules = (
        (sp.binomial, lambda n, k: sym(f"C{inner(n)}{inner(k)}")),
        (sp.FallingFactorial, lambda n, k: sym(f"A{inner(n)}{inner(k)}")),
        (sp.factorial, lambda n: sym(f"{inner(n)}的阶乘")),
        (sp.floor, lambda u: sym(f"{inner(u)}向下取整")),
        (sp.ceiling, lambda u: sym(f"{inner(u)}向上取整")),
    )
    for node, make in rules:
        if e.has(node):
            e = e.replace(node, make)
    return e


def expr_spoken(e) -> str:
    """Reading of an expression or a number. Raises ``rd.ReaderError``."""
    e = sp.sympify(e)
    return fr.expr_spoken(_named(e))


def expr_latex(e) -> str:
    """Board form: SymPy LaTeX, ``\\ln``, display fractions, ``\\binom`` for 组合数."""
    return sp.latex(e, ln_notation=True, inv_trig_style="full").replace(r"\frac", r"\dfrac")


def number_spoken(v: sp.Expr) -> tuple[str, bool]:
    """(reading, exact?) of a real constant; without a rule it is read as a decimal."""
    try:
        return expr_spoken(v), True
    except rd.ReaderError:
        return rd.approx_spoken(fr.number_float(v)), False


def infinite_forms(v: sp.Expr) -> tuple[str, str]:
    """(latex, spoken) of ±∞ (a limit)."""
    return (r"+\infty", "正无穷") if v == sp.oo else (r"-\infty", "负无穷")


# ---------------------------------------------------------------- solution sets


def components(s: sp.Set) -> list[sp.Set]:
    """The pieces of a solution set, left to right: intervals and single points."""
    if s is sp.S.EmptySet:
        return []
    if isinstance(s, sp.Interval):
        return [s]
    if isinstance(s, sp.FiniteSet):
        return [sp.FiniteSet(v) for v in sorted(s, key=fr.number_float)]
    if isinstance(s, sp.Union):
        parts = [p for a in s.args for p in components(a)]
        return sorted(parts, key=lambda p: fr.number_float(p.inf) if p.inf.is_finite else (-1e300 if p.inf == -sp.oo else 1e300))
    raise CalcReadError(f"no reading for the set {s}")


def _end(v: sp.Expr) -> tuple[str, str]:
    return fr.end_forms(v)


def _piece_spoken(var: str, p: sp.Set) -> str:
    """x 大于负一且小于四 / x 小于等于二 / x 等于三 / 全体实数."""
    if isinstance(p, sp.FiniteSet):
        return f"{var}等于{number_spoken(next(iter(p)))[0]}"
    lo, hi = p.start, p.end
    if lo == -sp.oo and hi == sp.oo:
        return f"{var}取全体实数"
    left = None if lo == -sp.oo else ("大于" if p.left_open else "大于等于") + _end(lo)[1]
    right = None if hi == sp.oo else ("小于" if p.right_open else "小于等于") + _end(hi)[1]
    if left and right:
        return f"{var}{left}且{right}"
    return var + (left or right)


def solution_spoken(var: str, s: sp.Set) -> str:
    """Reading of the solution set of one unknown. A finite set is read 「x 等于一或三」 (three or more:
    「x 等于一、二或三」); an empty set 「无解」."""
    parts = components(s)
    if not parts:
        return "无解"
    if all(isinstance(p, sp.FiniteSet) for p in parts):
        said = [number_spoken(next(iter(p)))[0] for p in parts]
        joined = said[0] if len(said) == 1 else "、".join(said[:-1]) + "或" + said[-1]
        return rd.space_latin(f"{var}等于{joined}")
    return rd.space_latin("或".join(_piece_spoken(var, p) for p in parts))


def solution_tex(s: sp.Set) -> str:
    """``\\{1,3\\}``, ``(-1,4)``, ``(-\\infty,-1)\\cup(4,+\\infty)``, ``\\varnothing``."""
    parts = components(s)
    if not parts:
        return r"\varnothing"
    if all(isinstance(p, sp.FiniteSet) for p in parts):
        return r"\{" + ",".join(rd.latex(next(iter(p))) for p in parts) + r"\}"
    out = []
    for p in parts:
        out.append(r"\{" + rd.latex(next(iter(p))) + r"\}" if isinstance(p, sp.FiniteSet) else fr.interval_tex(p))
    return r"\cup ".join(out)


def solution_form(var: str, s: sp.Set) -> dict:
    return {"exact": str(s), "latex": solution_tex(s), "spoken": solution_spoken(var, s), "float": None}


def tuples_form(names: list[str], sols: list[tuple]) -> dict:
    """Solutions of a system: 「x 等于二，y 等于一」, several joined with 或."""
    if not sols:
        return {"exact": "EmptySet", "latex": r"\varnothing", "spoken": "无解", "float": None}
    said = ["，".join(f"{n}等于{number_spoken(v)[0]}" for n, v in zip(names, sol)) for sol in sols]
    tex = r"\{" + ",".join("(" + ",".join(rd.latex(v) for v in sol) + ")" for sol in sols) + r"\}"
    exact = str(sp.FiniteSet(*(sp.Tuple(*sol) for sol in sols)))
    return {"exact": exact, "latex": tex, "spoken": rd.space_latin("或".join(said)), "float": None}


# ---------------------------------------------------------------- relations


def rel_name(r) -> str:
    for cls, name in _REL_OF.items():
        if isinstance(r, cls):
            return name
    raise CalcReadError(f"not a relation: {r}")


def side_forms(v: sp.Expr) -> tuple[str, str]:
    """(spoken, latex) of one side of a relation."""
    return expr_spoken(v), rd.latex(v) if not v.free_symbols else expr_latex(v)


def relation_reading(r, always: bool = False) -> tuple[str, str]:
    """(spoken, board) of a relation (``any`` / ``all`` of relations: 或 / 且). ``always``: the relation
    has unknowns and is claimed for every value of the domain (恒成立)."""
    if isinstance(r, (sp.Or, sp.And)):
        word = "或" if isinstance(r, sp.Or) else "且"
        parts = [relation_reading(a) for a in r.args]
        said = word.join(p[0] for p in parts)
        board = f" {word} ".join(p[1] for p in parts)
    else:
        name = rel_name(r)
        (sl, tl), (sr, tr) = side_forms(r.lhs), side_forms(r.rhs)
        said = f"{sl}{REL_ZH[name]}{sr}"
        board = f"${tl}{REL_TEX[name]}{tr}$"
    if always:
        said += "恒成立"
        board += " 恒成立"
    return rd.space_latin(said.replace(" ", "")), board


def truth_form(v: bool) -> dict:
    return {"exact": str(bool(v)), "latex": TRUE_TEX if v else FALSE_TEX, "spoken": "成立" if v else "不成立",
            "float": None}
