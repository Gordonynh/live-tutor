"""Chinese reader of the chem kernel: oxidation states, counts, species, equations, electron
labels -> what the tutor says (``spoken``) and writes (``latex``). Formats: docs/V02-ARCH.md §4.2.

    ox_form(7)                  -> +7 / 正七价            ox_form(Rational(8, 3)) -> +\\dfrac{8}{3} / 正三分之八价
    species_name(parse("HCl"), "浓") -> ("浓盐酸", True)
    electrons_tex(2, 5)         -> 2\\times 5e^-          electrons_tex(10, 1)    -> 10\\times e^-
    electrons_tex(3, Rational(8, 3)) -> 8e^-            (a fractional count per atom: the total)

Numbers are read by ``reader_zh`` (v0.1); only the chemistry-specific wording lives here.
"""

from __future__ import annotations

import sympy as sp

from . import reader_zh as rd
from .chem_formula import Formula
from .chem_names import ELEMENT_ZH, SOLUTION_ZH, SPECIES_ZH, STRENGTH_TAGS

GAS, PPT = " ^", " v"  # mhchem: up and down arrows after a term


def ox_tex(v) -> str:
    """``+7``, ``-1``, ``0``, ``+\\dfrac{8}{3}``: a positive state always shows its plus."""
    v = sp.Rational(v)
    body = rd.latex(abs(v))
    return body if v == 0 else ("+" if v > 0 else "-") + body


def ox_form(v) -> dict:
    v = sp.Rational(v)
    spoken = "零价" if v == 0 else ("正" if v > 0 else "负") + rd.spoken(abs(v)) + "价"
    return {"exact": str(v), "latex": ox_tex(v), "spoken": spoken, "float": float(v)}


def count_form(n) -> dict:
    n = int(n)
    return {"exact": str(n), "latex": str(n), "spoken": rd.zh_int(n), "float": float(n)}


def scalar_form(v: sp.Expr) -> tuple[dict, bool]:
    """(form, exact reading?) of a number that is not a count, in the v0.1 forms."""
    flt = round(float(sp.N(v, 20)), 9)
    try:
        say, exact = rd.spoken(v), True
    except rd.ReaderError:
        say, exact = rd.approx_spoken(flt), False
    return {"exact": str(v), "latex": rd.latex(v), "spoken": say, "float": flt}, exact


def number_form(v: sp.Expr) -> tuple[str, dict, bool]:
    """(fact kind, form, exact reading?): a non-negative whole number is a count."""
    if v.is_Integer and v >= 0:
        return "count", count_form(v), True
    form, exact = scalar_form(v)
    return "scalar", form, exact


def element_name(el: str) -> str:
    return ELEMENT_ZH[el]


def species_name(f: Formula, tag: str | None = None) -> tuple[str, bool]:
    """(Chinese name, found in the dictionary?). A 浓 / 稀 / aq tag on an acid or base names the
    solution; an unlisted formula is read as its own text."""
    if tag in STRENGTH_TAGS and f.ce in SOLUTION_ZH:
        return tag + SOLUTION_ZH[f.ce], True
    if tag == "aq" and f.ce in SOLUTION_ZH:
        return SOLUTION_ZH[f.ce], True
    if f.ce in SPECIES_ZH:
        return SPECIES_ZH[f.ce], True
    if len(f.sites) == 1 and f.sites[0].n == 1 and f.charge == 0:
        return ELEMENT_ZH[f.sites[0].el], True
    return f.text, False


def ce(source: str) -> str:
    return "\\ce{" + source + "}"


def _listing(names: list[str]) -> str:
    return names[0] if len(names) == 1 else "、".join(names[:-1]) + "和" + names[-1]


def _counted(coef: int, name: str) -> str:
    return ("" if coef == 1 else ("两" if coef == 2 else rd.zh_int(coef)) + "个") + name


def equation_form(sides: tuple[list[tuple[int, Formula, str | None, str]], list[tuple[int, Formula, str | None, str]]]) -> dict:
    """The balanced equation. ``sides`` = (left, right), each a list of
    (coefficient, formula, state, Chinese name). A coefficient of 1 is neither written nor read."""
    def plain(k: int, f: Formula) -> str:
        return ("" if k == 1 else str(k)) + f.text

    def tex(k: int, f: Formula, state: str | None) -> str:
        return ("" if k == 1 else str(k)) + f.ce + {"gas": GAS, "ppt": PPT, None: ""}[state]

    left, right = sides
    return {
        "exact": " + ".join(plain(k, f) for k, f, _, _ in left) + " = " + " + ".join(plain(k, f) for k, f, _, _ in right),
        "latex": ce(" + ".join(tex(k, f, s) for k, f, s, _ in left) + " = " + " + ".join(tex(k, f, s) for k, f, s, _ in right)),
        "spoken": f"{_listing([_counted(k, n) for k, _, _, n in left])}反应，生成{_listing([_counted(k, n) for k, _, _, n in right])}",
        "float": None,
    }


def electrons_tex(n, per) -> str:
    """Bridge label ``n\\times ke^-``: n atoms, k electrons each; a factor of 1 is left out. When
    k is not a whole number (an averaged state: each Fe of Fe3O4 "gives" 8/3) the label is the
    total instead, ``8e^-``: nobody writes a fraction of an electron on a bridge."""
    n, per = sp.Rational(n), sp.Rational(per)
    if not per.is_Integer:
        return f"{rd.latex(n * per)}e^-"
    return (f"{rd.latex(n)}\\times " if n != 1 else "") + (f"{rd.latex(per)}e^-" if per != 1 else "e^-")


def change_reading(el: str, reduced: bool) -> tuple[str, str]:
    way, what = ("降低", "被还原") if reduced else ("升高", "被氧化")
    return f"{element_name(el)}元素化合价{way}，{what}", f"${ce(el)}$ 化合价{way}，{what}"


def agent_reading(f: Formula, name: str, oxidant: bool) -> tuple[str, str]:
    role = "氧化剂" if oxidant else "还原剂"
    return f"{name}是{role}", f"${ce(f.ce)}$ 是{role}"


CONSERVED = ("得失电子总数相等", "得失电子总数相等")
BALANCED = ("方程式两边各元素的原子个数相等", "两边各元素的原子个数相等")
