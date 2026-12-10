"""Chinese readings of a pedigree: individuals, genotypes, probabilities and the textbook reasoning
steps (docs/V03-ARCH.md §4.1, the two tables of forms). Every string here is normative; the p05
values are in fixtures/golden/p05.kernel.json.

Fact forms never hold CJK in ``latex``; the sentences are proofs with a ``spoken`` and a ``board``
reading. One space separates Latin letters from Chinese in what is spoken.
"""

from __future__ import annotations

from fractions import Fraction

import sympy as sp

from . import reader_zh as rd
from .bio_chart import IND_ID, ROMAN, Chart
from .bio_genetics import MODE_ZH, Geno, Law

GENERIC = {
    "recessive": ("按显性遗传代入，和系谱图矛盾，所以是隐性遗传", "显性遗传与系谱图矛盾，是隐性遗传"),
    "dominant": ("按隐性遗传代入，和系谱图矛盾，所以是显性遗传", "隐性遗传与系谱图矛盾，是显性遗传"),
    "autosomal": ("把伴性遗传的几种方式逐一代入，都和系谱图矛盾，所以致病基因在常染色体上", "伴性遗传与系谱图矛盾，致病基因在常染色体上"),
    "xlinked": ("按常染色体遗传代入，和题目的条件矛盾，所以致病基因在 X 染色体上", "常染色体遗传与题目条件矛盾，致病基因在 X 染色体上"),
}


# ---------------------------------------------------------------- forms of facts


def ind_tex(iid: str) -> str:
    m = IND_ID.fullmatch(iid)
    return f"\\mathrm{{{m.group(1)}}}\\text{{-}}{m.group(2)}"


def ind_spoken(iid: str) -> str:
    m = IND_ID.fullmatch(iid)
    return f"{rd.zh_int(ROMAN.index(m.group(1)) + 1)}代{rd.zh_int(int(m.group(2)))}号"


def gen_tex(g: int) -> str:
    return f"\\mathrm{{{ROMAN[g - 1]}}}"


def ind_form(iid: str) -> dict:
    return {"exact": iid, "latex": ind_tex(iid), "spoken": ind_spoken(iid), "float": None}


def rational(v: Fraction) -> sp.Rational:
    return sp.Rational(v.numerator, v.denominator)


def scalar_form(e: sp.Expr) -> tuple[dict, bool]:
    """(exact / latex / spoken / float of one number in the v0.1 forms, whether the reading is exact)."""
    try:
        say, sure = rd.spoken(e), True
    except rd.ReaderError:
        say, sure = rd.approx_spoken(float(e)), False
    return {"exact": str(e), "latex": rd.latex(e), "spoken": say, "float": round(float(e), 9)}, sure


def geno_form(law: Law, dist: list[tuple[Geno, Fraction]]) -> dict:
    """One certain genotype, or the distribution over the possible ones (dominant first)."""
    if len(dist) == 1:
        g = dist[0][0]
        return {"exact": law.literal(g), "latex": law.tex(g), "spoken": law.spoken(g), "float": None}
    return {"exact": ",".join(f"{law.literal(g)}:{p}" for g, p in dist),
            "latex": ",\\ ".join(f"\\tfrac{{{p.numerator}}}{{{p.denominator}}}{law.tex(g)}" for g, p in dist),
            "spoken": rd.space_latin("，".join(f"{rd.spoken(rational(p))}的可能是{law.spoken(g)}" for g, p in dist)),
            "float": None}


# ---------------------------------------------------------------- evidence on the chart


def _trio(chart: Chart, parents: str, child: str) -> tuple[str, str, str] | None:
    """The first child (chart order) of phenotype ``child`` whose parents both show ``parents``:
    (left parent, right parent, child)."""
    for i, p in chart.people.items():
        if not p.founder and p.pheno == child and chart.people[p.father].pheno == parents == chart.people[p.mother].pheno:
            a, b = sorted((p.father, p.mother), key=chart.order.index)
            return a, b, i
    return None


def _kin(chart: Chart, sex: str) -> tuple[str, str, str] | None:
    """A patient of that sex with a normal parent of the other sex; failing that, one with a
    normal child of the other sex: (patient, relative, what the relative is to the patient)."""
    patients = [p for p in chart.people.values() if p.sex == sex and p.pheno == "affected"]
    for p in patients:
        other = p.father if sex == "female" else p.mother
        if other is not None and chart.people[other].pheno == "normal":
            return p.id, other, "父亲" if sex == "female" else "母亲"
    want = "male" if sex == "female" else "female"
    for p in patients:
        for k in chart.kids[p.id]:
            if chart.people[k].sex == want and chart.people[k].pheno == "normal":
                return p.id, k, "儿子" if sex == "female" else "女儿"
    return None


# ---------------------------------------------------------------- readings of proofs


def _tx(iid: str) -> str:
    return f"${ind_tex(iid)}$"


def step_reading(chart: Chart, fits: list[str], fn: str) -> tuple[str, str]:
    """(spoken, board) of ``recessive()`` / ``dominant()`` / ``autosomal()`` / ``xlinked()``: the
    textbook rule with the first family of the chart that shows it, else the generic wording."""
    say, tx = ind_spoken, _tx
    if fn == "recessive":
        t = _trio(chart, "normal", "affected")
        if t:
            a, b, k = t
            return (f"{say(a)}和{say(b)}都正常，却生出了患病的{say(k)}，无中生有，是隐性遗传",
                    f"{tx(a)}、{tx(b)} 正常，{tx(k)} 患病，无中生有为隐性")
    elif fn == "dominant":
        t = _trio(chart, "affected", "normal")
        if t:
            a, b, k = t
            return (f"{say(a)}和{say(b)}都患病，却生出了正常的{say(k)}，有中生无，是显性遗传",
                    f"{tx(a)}、{tx(b)} 患病，{tx(k)} 正常，有中生无为显性")
    elif fn == "autosomal" and fits:
        got = set(fits)
        rec = True if got <= {"AR", "XR"} else False if got <= {"AD", "XD"} else None
        w = None if rec is None else _kin(chart, "female" if rec else "male")
        if w:
            i, rel, word = w
            who, pron, kind = ("女患者", "她", "隐性") if rec else ("男患者", "他", "显性")
            return (f"{kind}遗传看{who}：{say(i)}患病，{pron}的{word}{say(rel)}却正常，所以致病基因不在 X 染色体上，在常染色体上",
                    f"{who} {tx(i)} 的{word} {tx(rel)} 正常，不是伴 X {kind}，致病基因在常染色体上")
    return GENERIC[fn]


def excluded_reading(mode: str) -> tuple[str, str]:
    return f"这种病不可能是{MODE_ZH[mode]}", f"不是{MODE_ZH[mode]}"


def mode_reading(mode: str) -> tuple[str, str]:
    return f"这种病是{MODE_ZH[mode]}病", MODE_ZH[mode]


def genotype_reading(law: Law, iid: str, g: Geno) -> tuple[str, str]:
    return rd.space_latin(f"{ind_spoken(iid)}的基因型一定是{law.spoken(g)}"), f"{_tx(iid)} 的基因型是 ${law.tex(g)}$"


def eq_reading(a: sp.Expr, b: sp.Expr) -> tuple[str, str]:
    fa, fb = scalar_form(a)[0], scalar_form(b)[0]
    return rd.space_latin(f"{fa['spoken']}等于{fb['spoken']}"), f"${fa['latex']}={fb['latex']}$"
