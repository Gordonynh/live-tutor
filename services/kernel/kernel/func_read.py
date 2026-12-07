"""Readings of the plot2d kernel: expressions in x, intervals and finite sets of x values
(docs/V02-ARCH.md §4.1, the table of fact forms). Numbers are read by ``reader_zh``; this module
adds what a function lesson needs on top of it and changes nothing there.

    expr_spoken(x**3 - 3*x + 1)             -> x 的立方减三 x 加一
    interval_tex(Interval.open(-oo, -1))    -> (-\\infty,-1)
    intervals_form([(-oo,-1), (1,oo)])      -> 负无穷到负一，和一到正无穷
    points_form([-1, 2])                    -> 负一或二
"""

from __future__ import annotations

import sympy as sp

from . import reader_zh as rd

_E = sp.Symbol("e", positive=True)


def _plain(e: sp.Expr) -> sp.Expr:
    """``exp`` / ``E`` / ``ln`` rewritten into nodes ``reader_zh`` has a rule for: e^u becomes a
    power of the letter e (e 的 x 次方, e 分之一), ln u a named quantity (自然对数 x)."""

    def ln(arg: sp.Expr) -> sp.Symbol:
        inner = rd.spoken(_plain(arg)).replace(" ", "")
        return sp.Symbol("自然对数" + (f"括号{inner}括号完" if arg.is_Add else inner), real=True)

    e = sp.sympify(e)
    if e.has(sp.log):
        e = e.replace(sp.log, ln)
    if e.has(sp.exp):
        e = e.replace(sp.exp, lambda arg: _E**arg)
    return e.subs(sp.E, _E)


def _term_spoken(t: sp.Expr) -> str:
    """One summand. A factor with e^… or ln … is set off by 乘 (x 乘 e 的 x 次方), which
    ``reader_zh`` alone would run together with its neighbours."""
    if t.is_Mul and t.has(sp.exp, sp.log):
        special = [f for f in sp.Mul.make_args(t) if f.has(sp.exp, sp.log)]
        rest = t / sp.Mul(*special)
        tail = rd.spoken(_plain(sp.Mul(*special)))
        if rest == 1:
            return tail
        return "负" + tail if rest == -1 else rd.spoken(_plain(rest)) + "乘" + tail
    return rd.spoken(_plain(t))


def expr_spoken(e: sp.Expr) -> str:
    """Reading of an expression (a function body or a number). Raises ``rd.ReaderError``.
    A sum in x is read term by term, as it is written on the board (三分之 x 的立方减二分之 x 的平方);
    constants keep the reading of ``reader_zh`` (二分之一加根号五)."""
    e = sp.sympify(e)
    if not (e.is_Add and e.free_symbols):
        return rd.space_latin(_term_spoken(e).replace(" ", ""))
    terms = e.as_ordered_terms()
    minus = [t.as_coeff_Mul()[0].is_negative is True for t in terms]
    if minus[0] and not all(minus):  # lead with a positive term: 一减 x 的平方
        k = minus.index(False)
        terms.insert(0, terms.pop(k))
        minus.insert(0, minus.pop(k))
    out = _term_spoken(terms[0])
    for t, neg in zip(terms[1:], minus[1:]):
        out += "减" + _term_spoken(-t) if neg else "加" + _term_spoken(t)
    return rd.space_latin(out.replace(" ", ""))


def expr_latex(e: sp.Expr) -> str:
    """Board form of a function body: SymPy LaTeX, ``\\ln`` for the natural logarithm, display
    fractions like every other formula on the board."""
    return sp.latex(e, ln_notation=True).replace(r"\frac", r"\dfrac")


def number_float(v: sp.Expr) -> float:
    return round(float(sp.N(v, 20)), 9) + 0.0


def number_spoken(v: sp.Expr) -> tuple[str, bool]:
    """(reading, exact?) of a real constant; without a reading rule it is read as a decimal."""
    try:
        return expr_spoken(v), True
    except rd.ReaderError:
        return rd.approx_spoken(number_float(v)), False


def end_forms(v: sp.Expr) -> tuple[str, str]:
    """(latex, spoken) of one end of an interval."""
    if v == -sp.oo:
        return r"-\infty", "负无穷"
    if v == sp.oo:
        return r"+\infty", "正无穷"
    return rd.latex(v), number_spoken(v)[0]


def interval_tex(iv: sp.Interval) -> str:
    a, b = end_forms(iv.start)[0], end_forms(iv.end)[0]
    return ("(" if iv.left_open else "[") + a + "," + b + (")" if iv.right_open else "]")


def interval_spoken(iv: sp.Interval) -> str:
    """负无穷到负一 (open or closed is not read)."""
    return f"{end_forms(iv.start)[1]}到{end_forms(iv.end)[1]}"


def intervals_spoken(ivs: list[sp.Interval]) -> str:
    return "，和".join(interval_spoken(iv) for iv in ivs)


def intervals_tex(ivs: list[sp.Interval]) -> str:
    return r",\ ".join(interval_tex(iv) for iv in ivs)


def intervals_form(ivs: list[sp.Interval]) -> dict:
    """One interval, or several listed one by one (monotonic intervals are never united with ∪)."""
    whole = sp.Union(*ivs) if len(ivs) > 1 else ivs[0]
    return {"exact": str(whole), "latex": intervals_tex(ivs), "spoken": rd.space_latin(intervals_spoken(ivs)), "float": None}


def points_form(vals: list[sp.Expr]) -> dict:
    """A finite set of x values: 负一或二; three or more 负一、零或二."""
    said = [number_spoken(v)[0] for v in vals]
    spoken = said[0] if len(said) == 1 else "、".join(said[:-1]) + "或" + said[-1]
    return {"exact": str(sp.FiniteSet(*vals)), "latex": r",\ ".join(rd.latex(v) for v in vals),
            "spoken": rd.space_latin(spoken), "float": None}


def fn_names(base: str, order: int) -> tuple[str, str]:
    """(board, spoken) name of the ``order``-th derivative of the function ``base``."""
    if order == 0:
        return f"{base}(x)", f"{base}(x)"
    if order == 1:
        return f"{base}'(x)", f"{base}(x) 的导数"
    if order == 2:
        return f"{base}''(x)", f"{base}(x) 的二阶导数"
    return f"{base}^{{({order})}}(x)", f"{base}(x) 的{rd.zh_int(order)}阶导数"
