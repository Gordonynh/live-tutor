"""Chinese reader: exact SymPy values and relations -> what the tutor says and writes.

    spoken(-1/2)          -> 负二分之一
    spoken(2*sqrt(6)/3)   -> 三分之二倍根号六
    spoken(sqrt(6)/3)     -> 三分之根号六
    spoken(2*pi/3)        -> 三分之二派
    degree_form(2*pi/3)   -> 120 / 120^\\circ / 一百二十度
    relation_reading(perp(BD, plane(P,A,C))) -> ("BD 垂直于平面 PAC", "$BD\\perp$ 平面 $PAC$")

Conventions (docs/handoff/WP0.md §6): fractions are read denominator first; an integer coefficient
in front of a root takes 倍; Latin letters and Chinese are separated by one space.
"""

from __future__ import annotations

import re

import sympy as sp

from contracts import Call

DIGITS = "零一二三四五六七八九"
POINT = re.compile(r"[A-Z]\d*'*")  # 2026-12: a moved copy of a vertex in an unfolded net carries primes (D', A1'')
_FUNC_ZH = {"asin": "反正弦", "acos": "反余弦", "atan": "反正切", "sin": "正弦", "cos": "余弦", "tan": "正切"}


class ReaderError(ValueError):
    """The value has no reading rule; callers fall back to a decimal approximation."""


# ---------------------------------------------------------------- numbers


def _section(n: int) -> str:
    """0 < n < 10000."""
    out, zero = "", False
    for u, name in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d, n = divmod(n, u)
        if d:
            out += ("零" if zero and out else "") + DIGITS[d] + name
            zero = False
        elif out:
            zero = True
    return out


def zh_int(n: int) -> str:
    n = int(n)
    if n < 0:
        return "负" + zh_int(-n)
    if n == 0:
        return DIGITS[0]
    if n >= 10**16:
        raise ReaderError(f"integer too large to read: {n}")
    secs = []
    while n:
        n, r = divmod(n, 10000)
        secs.append(r)
    out, gap = "", False
    for i in range(len(secs) - 1, -1, -1):
        r = secs[i]
        if r == 0:
            gap = bool(out)
            continue
        if out and (gap or r < 1000):
            out += "零"
        out += _section(r) + ("", "万", "亿", "万亿")[i]
        gap = False
    return out[1:] if out.startswith("一十") else out


def zh_decimal(text: str) -> str:
    """``"54.7"`` -> 五十四点七."""
    neg = text.startswith("-")
    whole, _, frac = text.lstrip("-").partition(".")
    out = zh_int(int(whole or 0)) + ("点" + "".join(DIGITS[int(c)] for c in frac) if frac else "")
    return ("负" if neg else "") + out


# ---------------------------------------------------------------- expressions


def _negative(e: sp.Expr) -> bool:
    return e.could_extract_minus_sign()  # names-ok: SymPy API member


def _atomic(e: sp.Expr) -> bool:
    return e.is_Integer or e.is_Symbol or e is sp.pi


def _is_root(e: sp.Expr) -> bool:
    return e.is_Pow and e.exp.is_Rational and e.exp.p == 1 and e.exp.q in (2, 3)


def _factor_rank(e: sp.Expr) -> int:
    if _is_root(e):
        return 0 if _atomic(e.base) else 3  # 二倍根号六, but 二 h 根号下…
    if e is sp.pi:
        return 1
    if e.is_Symbol or (e.is_Pow and e.base.is_Symbol):
        return 2
    return 4


def _read(e: sp.Expr) -> str:
    if e.is_Integer:
        return zh_int(int(e))
    if e.is_Rational:
        return ("负" if e < 0 else "") + f"{zh_int(e.q)}分之{zh_int(abs(e.p))}"
    if e.is_Float:
        return zh_decimal(f"{float(e):.4f}".rstrip("0").rstrip("."))
    if e is sp.pi:
        return "派"
    if e.is_Symbol:
        return e.name
    if e.is_Add:
        num, den = sp.fraction(sp.together(e))
        if den != 1:  # one common denominator: 二分之一加根号五
            return f"{_read(den)}分之{_read(num)}"
        terms = e.as_ordered_terms()
        if _negative(terms[0]):  # lead with a positive term: 根号五减一
            pos = next((t for t in terms if not _negative(t)), None)
            if pos is not None:
                terms.remove(pos)
                terms.insert(0, pos)
        out = _read(terms[0])
        for t in terms[1:]:
            out += "减" + _read(-t) if _negative(t) else "加" + _read(t)
        return out
    if e.is_Mul and _negative(e):
        return "负" + _read(-e)
    num, den = sp.fraction(e)
    if den != 1:
        return f"{_read(den)}分之{_read(num)}"
    if e.is_Mul:
        coeff, rest = e.as_coeff_Mul()
        factors = sorted(sp.Mul.make_args(rest), key=lambda f: (_factor_rank(f), str(f)))
        out = ""
        if coeff != 1:
            out = _read(coeff) + ("倍" if _is_root(factors[0]) else "乘" if factors[0].is_Add else "")
        for f in factors:
            part = f"括号{_read(f)}括号完" if f.is_Add else _read(f)
            # two letters in a row would be read as one word: "a h", not "ah"
            out += (" " if out[-1:].isascii() and out[-1:].isalnum() and part[:1].isascii() else "") + part
        return out
    if e.is_Pow:
        base, exp = e.as_base_exp()
        if _is_root(e):
            name = "根号" if exp.q == 2 else "三次根号"
            return name + (_read(base) if _atomic(base) and not (base.is_Integer and base < 0) else "下" + _read(base))
        b = _read(base) if _atomic(base) else f"括号{_read(base)}括号完"
        if exp == 2:
            return b + "的平方"
        if exp == 3:
            return b + "的立方"
        return b + f"的{_read(exp)}次方"
    name = getattr(e.func, "__name__", "")
    if name in _FUNC_ZH and len(e.args) == 1:
        return _FUNC_ZH[name] + _read(e.args[0])
    if name == "Abs":
        return _read(e.args[0]) + "的绝对值"
    raise ReaderError(f"no reading for {e}")


_CJK = r"一-鿿"
_GAP = re.compile(rf"(?<=[{_CJK}])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[{_CJK}])")


def space_latin(s: str) -> str:
    """One space between Chinese and Latin letters/digits (根号三 a)."""
    return _GAP.sub(" ", s)


def spoken(e) -> str:
    """Chinese reading of an exact value. Raises ``ReaderError`` when no rule applies."""
    return space_latin(_read(sp.sympify(e)))


def latex(e) -> str:
    """Board form: SymPy LaTeX with display fractions, no CJK."""
    e = sp.sympify(e)
    if e.is_Add:
        e = sp.together(e)
    return sp.latex(e, inv_trig_style="full").replace(r"\frac", r"\dfrac")


def approx_spoken(x: float, places: int = 2) -> str:
    return "约" + zh_decimal(f"{x:.{places}f}".rstrip("0").rstrip("."))


def degree_form(rad: sp.Expr, deg_float: float) -> dict:
    """Degree form of an angle given in radians: exact / latex / spoken / float.

    ``deg_float`` is the numeric value in degrees (at the parameter instance, if any).
    Whole or short-decimal degrees are exact (``120^\\circ``, 一百二十度); other constants are
    rounded to one decimal (``\\approx 54.7^\\circ``, 约五十四点七度); an angle that depends on a
    parameter keeps its radian reading and LaTeX (only ``exact`` and ``float`` are in degrees).
    """
    d = rad * 180 / sp.pi
    val = round(deg_float, 9)
    if d.is_Integer:
        return {"exact": str(d), "latex": f"{d}^\\circ", "spoken": f"{zh_int(int(d))}度", "float": float(d)}
    if d.is_Rational and (d * 100).is_Integer:
        txt = f"{float(d):.2f}".rstrip("0").rstrip(".")
        return {"exact": str(d), "latex": f"{txt}^\\circ", "spoken": f"{zh_decimal(txt)}度", "float": float(d)}
    if d.free_symbols:  # depends on a parameter: no degree numeral exists, keep the angle itself
        try:
            say = spoken(rad)
        except ReaderError:
            say = approx_spoken(val, 1) + "度"
        return {"exact": str(d), "latex": latex(rad), "spoken": say, "float": val}
    txt = f"{val:.1f}"
    return {"exact": str(d), "latex": f"\\approx {txt}^\\circ", "spoken": f"约{zh_decimal(txt)}度", "float": val}


# ---------------------------------------------------------------- names and relations


def split_points(name: str) -> list[str]:
    return POINT.findall(name)


def tex_name(name: str) -> str:
    """``BB1`` -> ``BB_1``, ``A12`` -> ``A_{12}``, ``D'`` -> ``D'`` (TeX draws the prime), ``A1'`` -> ``A_1'``."""
    out = ""
    for p in split_points(name):
        primes = len(p) - len(p.rstrip("'"))
        sub = p[1:len(p) - primes]
        out += p[0] + (f"_{sub}" if len(sub) == 1 else f"_{{{sub}}}" if sub else "") + "'" * primes
    return out


def show_term(t) -> str:
    """Source form of a term, in the spelling the golden fixtures use."""
    if isinstance(t, str):
        return t
    kw = "; " + ", ".join(f"{k}={v}" for k, v in t.kw.items()) if t.kw else ""
    sep = "," if t.fn in ("plane", "len", "face", "ang") else ", "
    return f"{t.fn}({sep.join(show_term(a) for a in t.args)}{kw})"


def operand(t) -> tuple[str, str, str]:
    """(spoken, board prefix outside math, tex) of one side of a relation."""
    if isinstance(t, Call) and t.fn in ("plane", "face"):
        name = "".join(a for a in t.args if isinstance(a, str))
        return f"平面 {name}", "平面 ", tex_name(name)
    if isinstance(t, Call) and t.fn == "ang":
        name = "".join(a for a in t.args if isinstance(a, str))
        return f"角 {name}", "", r"\angle " + tex_name(name)
    if isinstance(t, Call) and t.fn == "len":
        name = "".join(a for a in t.args if isinstance(a, str))
        return name, "", tex_name(name)
    if isinstance(t, Call):
        s = show_term(t)
        return s, "", r"\text{" + s.replace("_", r"\_") + "}"
    if POINT.fullmatch(t) or "".join(split_points(t)) == t:
        return t, "", tex_name(t)
    return t, "", t  # scalar expression or ask name: the engine substitutes proper readings


_REL = {"perp": ("垂直于", r"\perp"), "parallel": ("平行于", r"\parallel"), "eq": ("等于", "=")}
_COUNT = "零一二三四五六七八九十"
_TOGETHER = {"coplanar": "共面", "collinear": "共线"}


def relation_reading(rel: Call, operands: list[tuple[str, str, str]] | None = None) -> tuple[str, str]:
    """(spoken, board) of a relation. ``operands`` overrides the per-argument readings (the engine
    passes value readings for scalar sides of ``eq``)."""
    ops = operands or [operand(a) for a in rel.args]
    if rel.fn in ("coplanar", "collinear"):
        names = [n for a in rel.args for n in (split_points(a) if isinstance(a, str) else [show_term(a)])]
        tail = (_COUNT[len(names)] if len(names) < len(_COUNT) else str(len(names))) + "点" + _TOGETHER[rel.fn]
        board = "，".join(f"${tex_name(x)}$" if POINT.fullmatch(x) else x for x in names)
        return space_latin("、".join(names) + tail), f"{board} {tail}"
    if rel.fn not in _REL or len(ops) != 2:
        raise ReaderError(f"no reading for relation {show_term(rel)}")
    word, sym = _REL[rel.fn]
    (sa, pa, ta), (sb, pb, tb) = ops
    say = space_latin(f"{sa}{word}{sb}")
    if pb:  # "$BD\perp$ 平面 $PAC$"
        board = f"{pa}${ta}{sym}$ {pb}${tb}$"
    else:
        board = f"{pa}${ta}{sym} {tb}$" if sym.startswith("\\") else f"{pa}${ta}{sym}{tb}$"
    return say, board
