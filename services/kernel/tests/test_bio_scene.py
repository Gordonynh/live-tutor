"""``kernel.bio`` beyond the acceptance file: every statement and option of a pedigree block, the
readings, refusals with their line, the chart layout, and speed on large charts
(docs/V03-ARCH.md §2.1, §4.1; builder kernel-bio). The classic problems with hand-worked answers
are in test_bio_cases.py."""

from __future__ import annotations

import re
import time

import pytest

from contracts import Call, KernelResult, PedScene
from kernel import Kernel, KernelError, bio
from kernel.errors import KernelTimeout


def _call(s: str) -> dict:
    fn, _, rest = s.strip().partition("(")
    inner = rest[:-1]
    return {"fn": fn, "args": [inner.strip()] if fn == "val" else [a.strip() for a in inner.split(",") if a.strip()], "kw": {}}


def ped(text: str, asks: str = "", proves: str = "", checks: str = "") -> dict:
    """A scene from the lines of a pedigree block (line numbers from 2, the ``fig`` line being 1),
    then ``name=fn(args)`` asks and proves and ``name==expr`` checks, each list separated by ``;``."""
    scene = {"name": "G", "kind": "pedigree", "alleles": ["A", "a"], "inds": [], "mates": [], "mode": None,
             "lets": [], "asks": [], "proves": [], "checks": []}
    no = 1
    for raw in text.strip().splitlines():
        no += 1
        head, *rest = raw.split()
        if head == "gene":
            scene["alleles"] = rest
        elif head == "ind":
            kv = dict(o.split("=", 1) for o in rest[3:])
            scene["inds"].append({"id": rest[0], "sex": rest[1], "pheno": rest[2], "parents": kv["of"].split(",") if "of" in kv else None,
                                  "geno": kv.get("geno"), "carrier": {"yes": True, "no": False, None: None}[kv.get("carrier")], "line": no})
        elif head == "mate":
            scene["mates"].append({"a": rest[0], "b": rest[1], "line": no})
        elif head == "mode":
            scene["mode"] = {"mode": rest[0], "line": no}
        elif head == "let":
            name, call = "".join(rest).split("=")
            scene["lets"].append({"name": name, "expr": _call(call), "line": no})
    for key, items in (("asks", asks), ("proves", proves)):
        for item in filter(None, (s.strip() for s in items.split(";"))):
            no += 1
            name, call = item.split("=", 1)
            scene[key].append({"name": name.strip(), "expr": _call(call), "line": no})
    for item in filter(None, (s.strip() for s in checks.split(";"))):
        no += 1
        name, expr = item.split("==")
        scene["checks"].append({"name": name.strip(), "expr": expr.strip(), "line": no})
    return scene


def solve(text: str, asks: str = "", proves: str = "", checks: str = "") -> KernelResult:
    return Kernel().evaluate(ped(text, asks, proves, checks))


def exact(r: KernelResult, *names: str) -> list[str]:
    return [r.facts[n].exact for n in names]


def line_of(text: str, asks: str = "", proves: str = "", checks: str = "") -> tuple[int | None, str]:
    with pytest.raises(KernelError) as e:
        solve(text, asks, proves, checks)
    return e.value.line, e.value.msg


P05 = """
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal geno=Aa
ind III1 unknown unknown of=II2,II3
"""
X_FAMILY = """
ind I1 male normal
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
mode XR
"""


# ---------------------------------------------------------------- statements and options


def test_gene_letters():
    """``gene B b``: genotypes are written, read and parsed with the letters of the problem."""
    r = solve("gene B b\n" + P05.strip().replace("geno=Aa", "geno=Bb") + "\nlet t = cross(Bb, Bb)",
              "g=geno(I1); d=geno(II2); s=share(t, bb); p=prob(III1, affected)", "c=genotype(II1, bb)")
    assert exact(r, "g", "d", "s", "p") == ["Bb", "BB:1/3,Bb:2/3", "1/4", "1/6"]
    assert (r.facts["g"].latex, r.facts["g"].spoken) == ("Bb", "大 B 小 b")
    assert r.facts["d"].spoken == "三分之一的可能是大 B 大 B，三分之二的可能是大 B 小 b"
    assert (r.proofs["c"].status, r.proofs["c"].spoken) == ("proved", "二代一号的基因型一定是小 b 小 b")
    assert [["".join(run.s for run in cell) for cell in row.cells] for row in r.fig.tables["t"].rows] == \
        [["配子", "B", "b"], ["B", "BB", "Bb"], ["b", "Bb", "bb"]]
    assert line_of("gene B b\n" + P05.strip(), "p=prob(III1, affected)")[0] == 7  # geno=Aa: not the letters of this gene

    x = solve("gene B b\n" + X_FAMILY.strip(), "g=geno(I2); d=geno(II2); m=geno(II1)")
    assert exact(x, "g", "d", "m") == ["XBXb", "XBXB:1/2,XBXb:1/2", "XbY"]
    assert (x.facts["g"].latex, x.facts["g"].spoken) == ("X^{B}X^{b}", "X 大 B X 小 b")
    assert x.facts["d"].latex == "\\tfrac{1}{2}X^{B}X^{B},\\ \\tfrac{1}{2}X^{B}X^{b}"
    assert x.facts["d"].spoken == "二分之一的可能是 X 大 B X 大 B，二分之一的可能是 X 大 B X 小 b"


@pytest.mark.parametrize("letters", [["a", "A"], ["A", "b"], ["X", "x"], ["Y", "y"], ["AB", "ab"], ["A", "A"]])
def test_bad_gene_letters(letters):
    scene = ped(P05)
    scene["alleles"] = letters
    with pytest.raises(KernelError, match="gene"):
        Kernel().evaluate(scene)


def test_carrier_statements():
    """``carrier=no``: no disease allele at all. ``carrier=yes``: has it (a normal person is then
    heterozygous; in a dominant mode nobody normal can have it)."""
    base = P05.replace(" geno=Aa", "")
    no = solve(base.replace("ind II3 female normal", "ind II3 female normal carrier=no"), "g=geno(II3); p=prob(III1, affected); c=prob(III1, carrier)")
    assert exact(no, "g", "p", "c") == ["AA", "0", "1/3"]
    yes = solve(base.replace("ind II3 female normal", "ind II3 female normal carrier=yes"), "g=geno(II3); p=prob(III1, affected)")
    assert exact(yes, "g", "p") == ["Aa", "1/6"]
    # an affected person with carrier=yes is no news; with carrier=no the chart fits nothing
    same = solve(base.replace("female affected", "female affected carrier=yes"), "g=geno(II1)", "c=mode(AR)")
    assert exact(same, "g") == ["aa"] and same.proofs["c"].status == "proved"
    # a normal man who carries the allele: recessive, and not on the X chromosome
    r = solve("ind I1 male normal carrier=yes", "g=geno(I1)", "a=recessive(); b=autosomal(); c=mode(AR)")
    assert exact(r, "g") == ["Aa"] and [r.proofs[k].status for k in "abc"] == ["proved"] * 3


def test_mate_without_children():
    family = P05.replace(" geno=Aa", "").replace("ind III1 unknown unknown of=II2,II3\n", "")
    for mate in ("mate II2 II3", "mate II3 II2"):
        r = solve(family + mate, "p=prob(II2, carrier)")
        assert [(u.a, u.b, u.kids) for u in r.fig.unions] == [("I1", "I2", ["II1", "II2"]), ("II2", "II3", [])]
        assert exact(r, "p") == ["2/3"]  # a wife without children says nothing about him
        check_layout(r.fig.model_dump(mode="json"))
    both = solve(P05 + "mate II2 II3")  # a couple that also has children is listed once
    assert [(u.a, u.b, u.kids) for u in both.fig.unions] == [("I1", "I2", ["II1", "II2"]), ("II2", "II3", ["III1"])]


@pytest.mark.parametrize("mate, line", [
    ("mate II2 II9", 7),  # nobody of that name
    ("mate II2 II2", 7),  # one person
    ("mate I1 II3", 7),  # two generations
    ("mate II1 II3", 7),  # two women
    ("mate II2 II4", 8),  # II3 stands between them
])
def test_bad_mate(mate, line):
    family = P05.replace(" geno=Aa", "").replace("ind III1 unknown unknown of=II2,II3\n", "")
    extra = "ind II4 female normal\n" if "II4" in mate else ""
    assert line_of(family + extra + mate)[0] == line


def test_a_founder_of_unknown_sex():
    """Somebody the chart draws as a diamond without parents: no prior for the sex either."""
    r = solve(P05 + "ind II4 unknown affected", "g=geno(II4); p=prob(III1, affected)", "c=mode(AR)")
    assert exact(r, "g", "p") == ["aa", "1/6"] and r.proofs["c"].status == "proved"
    assert r.fig.inds[5].model_dump() == {"id": "II4", "gen": 2, "num": 4, "sex": "unknown", "pheno": "affected", "x": 3.0,
                                         "tex": "\\mathrm{II}\\text{-}4"}
    line, msg = line_of(P05 + "ind II4 unknown affected", "p=prob(II4, male)")
    assert line == 9 and "II4" in msg
    # on the X chromosome the genotype goes with the sex, so it is open too
    assert line_of(X_FAMILY.replace("mode XR", "ind II3 unknown affected\nmode XR"), "g=geno(II3)")[0] == 8
    assert line_of(P05.replace("ind I1 male normal", "ind I1 unknown normal"))[0] == 4  # a parent must be a man or a woman


def test_a_child_of_unknown_sex_is_a_boy_or_a_girl_with_equal_chance():
    r = solve(X_FAMILY + "ind II3 unknown unknown of=I1,I2",
              "m=prob(II3, male); a=prob(II3, affected); b=prob(II3, affected, male); c=cond(II3, affected, male); "
              "d=cond(II3, male, affected); g=geno(II3); k=prob(II3, carrier)")
    assert exact(r, "m", "a", "b", "c", "d", "k") == ["1/2", "1/4", "1/4", "1/2", "1", "1/4"]
    assert r.facts["g"].exact == "XAY:1/4,XaY:1/4,XAXA:1/4,XAXa:1/4"  # men first, then women
    assert r.facts["g"].latex == "\\tfrac{1}{4}X^{A}Y,\\ \\tfrac{1}{4}X^{a}Y,\\ \\tfrac{1}{4}X^{A}X^{A},\\ \\tfrac{1}{4}X^{A}X^{a}"


def test_a_condition_of_probability_zero_is_an_error():
    line, msg = line_of(X_FAMILY + "ind II3 unknown unknown of=I1,I2", "p=cond(II3, male, affected, female)")
    assert line == 8 and "probability zero" in msg  # no daughter of a normal father is affected
    assert line_of(P05, "p=cond(III1, affected, aa, normal)")[0] == 8


def test_val_and_check():
    r = solve(P05 + "let t = cross(Aa, Aa)", "p2=prob(II2, Aa); s3=share(t, aa); v=val(p2*s3); w=val(1 - v); pk=prob(III1, affected); "
                                             "z=val((p2 + 1/3) * 2)",
              "e=eq(v, pk); f=eq(w, pk); h=eq(p2*s3, 1/6)", "v == 1/6; w == 3/4; pk == 2/3 * 1/4")
    assert exact(r, "v", "w", "z") == ["1/6", "5/6", "2"]
    assert (r.facts["w"].latex, r.facts["w"].spoken, r.facts["w"].float, r.facts["w"].kind) == ("\\dfrac{5}{6}", "六分之五", 0.833333333, "scalar")
    assert (r.facts["z"].latex, r.facts["z"].spoken, r.facts["z"].float) == ("2", "二", 2.0)
    assert r.facts["v"].expr.replace(" ", "") == "val(p2*s3)"
    assert [r.proofs[k].status for k in "efh"] == ["proved", "refuted", "proved"]
    assert (r.proofs["e"].spoken, r.proofs["e"].board) == ("六分之一等于六分之一", "$\\dfrac{1}{6}=\\dfrac{1}{6}$")
    assert r.proofs["f"].spoken == "六分之五等于六分之一"  # a refuted claim is still read as claimed
    assert {k: (c.expected, c.got, c.ok) for k, c in r.checks.items()} == \
        {"v": ("1/6", "1/6", True), "w": ("3/4", "5/6", False), "pk": ("1/6", "1/6", True)}
    assert r.warnings == ["check w: script claims 3/4, kernel computed 5/6; kernel value kept"]


def test_statements_run_in_source_order():
    """A cross table or an ask can only be used below the line that defines it."""
    scene = ped(P05 + "let t = cross(Aa, Aa)", "s=share(t, aa); v=val(s*2)")
    assert exact(Kernel().evaluate(scene), "s", "v") == ["1/4", "1/2"]
    late = ped(P05 + "let t = cross(Aa, Aa)", "s=share(t, aa)")
    late["lets"][0]["line"], late["asks"][0]["line"] = 9, 8  # the ask now stands above the let
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(late)
    assert e.value.line == 8
    assert line_of(P05, "v=val(s*2); s=prob(III1, affected)")[0] == 8  # s is defined a line later
    # the first statement that needs the mode is the one reported, whatever its kind
    open_chart = "ind I1 male normal\nind I2 female normal\nind II1 male affected of=I1,I2"
    assert line_of(open_chart + "\nlet t = cross(Aa, Aa)", "p=prob(II1, aa)")[0] == 5
    assert line_of(open_chart, proves="a=recessive(); b=genotype(I1, Aa)")[0] == 6
    line, msg = line_of(open_chart, "p=prob(II1, male)")
    assert line == 5 and "AR, XR" in msg  # the modes the chart allows are listed


def test_names():
    assert line_of(P05, "p=prob(III1, affected); p=prob(III1, normal)")[0] == 9  # an ask twice
    assert line_of(P05 + "let t = cross(Aa, Aa)", "t=prob(III1, affected)")[0] == 9  # a table and an ask
    assert line_of(P05, proves="a=recessive(); a=autosomal()")[0] == 9
    for bad in ("Pk", "1p", "pi", "sqrt", "male"):
        assert line_of(P05, f"{bad}=prob(III1, affected)")[0] == 8, bad
    r = solve(P05, "c=prob(III1, affected)", "c=mode(AR)")  # facts and proofs are two name spaces
    assert r.facts["c"].exact == "1/6" and r.proofs["c"].status == "proved"


# ---------------------------------------------------------------- refusals with their line


@pytest.mark.parametrize("text, asks, proves, checks, line", [
    (P05.replace("ind I1 ", "ind VI1 "), "", "", "", 2),  # no sixth generation
    (P05.replace("ind I2 ", "ind I0 "), "", "", "", 3),  # numbers start at 1
    (P05.replace("ind II3 female normal geno=Aa", "ind I3 female normal geno=Aa").replace("of=II2,II3", "of=I1,I3"), "", "", "", 7),  # two wives is fine, but II2's child…
    (P05.replace("ind II2 male normal of=I1,I2", "ind I3 male normal of=I1,I2"), "", "", "", 5),  # a child in the generation of its parents
    (P05.replace("of=II2,II3", "of=I1,II3"), "", "", "", 7),  # parents of two generations
    (P05.replace("of=II2,II3", "of=II2,II2"), "", "", "", 7),  # one parent twice
    ("ind I1 male normal\nind I2 female normal\nind I3 female normal\nind II1 male normal of=I1,I3", "", "", "", 5),  # I2 stands between the parents
    (P05.replace("ind II1 female affected of=I1,I2", "ind II1 female affected of=I1,I2 geno=Aa") + "mode AR", "", "", "", 4),  # affected, yet Aa
    (X_FAMILY.replace("ind I1 male normal", "ind I1 male normal geno=XAXa"), "", "", "", 2),  # a man with two X
    (X_FAMILY.replace("ind I2 female normal", "ind I2 female normal geno=XAXA"), "", "", "", 3),  # then her son could not be affected
    ("ind I1 male normal geno=AA\nind I2 female normal geno=AA\nind II1 male normal of=I1,I2 geno=Aa\nmode AR", "", "", "", 4),  # AA × AA has no Aa child
    ("ind I1 male affected geno=XaY\nmode Y", "", "", "", 2),  # no genotype notation for Y-linked inheritance
    (P05, "p=height(III1)", "", "", 8),  # not a measure
    (P05, "", "a=perp(I1, I2)", "", 8),  # not a relation
    (P05, "g=geno(I1, I2)", "", "", 8),
    (P05, "g=geno()", "", "", 8),
    (P05, "p=prob(III1)", "", "", 8),
    (P05, "p=cond(III1, affected)", "", "", 8),
    (P05, "", "a=recessive(I1)", "", 8),
    (P05, "", "a=excluded(ZZ)", "", 8),
    (P05, "", "a=mode()", "", 8),
    (P05, "", "a=genotype(I1)", "", 8),
    (P05, "", "a=genotype(I1, XAY)", "", 8),  # not a genotype of this mode
    (P05, "", "a=genotype(I9, Aa)", "", 8),
    (P05, "", "a=eq(pk, 1/6)", "", 8),  # pk is not defined
    (P05 + "let t = cross(Aa)", "", "", "", 8),
    (P05 + "let t = pair(Aa, Aa)", "", "", "", 8),
    (P05 + "let t = cross(Aa, Aa)", "s=share(t, male)", "", "", 9),  # an autosomal table has no sexes
    (P05 + "let t = cross(Aa, Aa)", "s=share(t, tall)", "", "", 9),
    (X_FAMILY + "let t = cross(XAXa, XAY)", "", "", "", 7),  # the father comes first
    (P05, "g=geno(I1)", "", "g == 1/2", 9),  # a genotype is not a number
    (P05, "p=prob(III1, affected)", "", "q == 1/6", 9),  # no such ask
    (P05, "p=prob(III1, affected)", "", "p == 1/(1-1)", 9),
    (P05, "v=val(__import__('os').getcwd())", "", "", 8),  # text is parsed by a whitelist grammar, never evaluated
    (P05, "v=val(pk.__class__)", "", "", 8),
])
def test_bad_input_carries_the_line(text, asks, proves, checks, line):
    got, msg = line_of(text, asks, proves, checks)
    assert got == line, msg


def test_no_ind_at_all():
    with pytest.raises(KernelError, match="at least one"):
        Kernel().evaluate(ped("mode AR"))


def test_a_chart_that_fits_no_mode():
    """An affected person said to carry no disease allele: every mode is excluded. Reasoning
    steps are still judged (and a warning says why they all fail); numbers are refused."""
    text = "ind I1 male affected carrier=no"
    r = solve(text, proves="a=excluded(AR); b=excluded(Y); c=recessive(); d=autosomal(); e=mode(AD)")
    assert [r.proofs[k].status for k in "abcde"] == ["proved", "proved", "refuted", "refuted", "refuted"]
    assert len(r.warnings) == 1 and "none of the five" in r.warnings[0]
    line, msg = line_of(text, "p=prob(I1, affected)")
    assert line == 3 and "none of the five" in msg
    line, msg = line_of(text + "\nmode AR")
    assert line == 3 and "contradicts the chart" in msg


def test_y_linked_has_no_genotypes():
    """docs/V03-ARCH.md §4.1: ``geno()``, ``genotype()`` and ``cross()`` are errors under Y-linked
    inheritance; probabilities of being affected are computed."""
    text = "ind I1 male affected\nind I2 female normal\nind II1 male unknown of=I1,I2\nind II2 female unknown of=I1,I2\nmode Y"
    r = solve(text, "a=prob(II1, affected); b=prob(II2, affected); c=prob(II1, carrier)", "m=mode(Y); x=excluded(Y)")
    assert exact(r, "a", "b", "c") == ["1", "0", "0"]
    assert [r.proofs[k].status for k in "mx"] == ["proved", "refuted"]
    assert r.proofs["m"].spoken == "这种病是伴 Y 染色体遗传病" and r.proofs["x"].board == "不是伴 Y 染色体遗传"
    assert line_of(text, "g=geno(I1)")[0] == 7
    assert line_of(text, proves="g=genotype(I1, XAY)")[0] == 7
    assert line_of(text + "\nlet t = cross(Aa, Aa)")[0] == 7
    assert line_of(text.replace("ind I2 female normal", "ind I2 female affected"))[0] == 6  # a woman cannot have it


def test_cross_tables_on_the_x_chromosome():
    r = solve(X_FAMILY + "let t = cross(XaY, XAXa)\nlet u = cross(XAY, XaXa)\nlet w = cross(XaY, XAXA)",
              "a=share(t, affected); b=share(t, male); c=share(t, affected, male); d=share(t, carrier); e=share(t, XaXa); "
              "f=share(u, affected); g=share(u, carrier); h=share(w, normal); i=share(w, carrier)")
    assert exact(r, "a", "b", "c", "d", "e", "f", "g", "h", "i") == ["1/2", "1/2", "1/4", "1/4", "1/4", "1/2", "1/2", "1", "1/2"]
    cells = lambda name: [["".join(run.s for run in cell) for cell in row.cells] for row in r.fig.tables[name].rows]  # noqa: E731
    assert cells("t") == [["配子", "X^{A}", "X^{a}"], ["X^{a}", "X^{A}X^{a}", "X^{a}X^{a}"], ["Y", "X^{A}Y", "X^{a}Y"]]
    assert cells("u") == [["配子", "X^{a}"], ["X^{A}", "X^{A}X^{a}"], ["Y", "X^{a}Y"]]
    assert cells("w") == [["配子", "X^{A}"], ["X^{a}", "X^{A}X^{a}"], ["Y", "X^{A}Y"]]
    assert list(r.fig.tables) == ["t", "u", "w"]
    for table in r.fig.tables.values():
        assert all(run.t == "math" for row in table.rows for cell in row.cells[1:] for run in cell)
        assert [run.t for run in table.rows[0].cells[0]] == ["text"]


def test_a_dominant_cross():
    r = solve("ind I1 male affected\nind I2 female affected\nind II1 female normal of=I1,I2\nlet t = cross(Aa, Aa)\nlet u = cross(AA, aa)",
              "a=share(t, affected); b=share(t, carrier); c=share(u, Aa); d=share(u, affected)")
    assert exact(r, "a", "b", "c", "d") == ["3/4", "0", "1", "1"]  # nobody carries a dominant allele unnoticed
    assert [[c[0].s for c in row.cells] for row in r.fig.tables["u"].rows] == [["配子", "a"], ["A", "Aa"]]


# ---------------------------------------------------------------- readings


def test_individuals_are_facts():
    r = solve("ind IV12 male normal\nind V3 female affected")
    assert {k: (f.kind, f.exact, f.latex, f.spoken, f.float, f.expr) for k, f in r.facts.items()} == {
        "IV12": ("individual", "IV12", "\\mathrm{IV}\\text{-}12", "四代十二号", None, "IV12"),
        "V3": ("individual", "V3", "\\mathrm{V}\\text{-}3", "五代三号", None, "V3")}
    assert r.fig.gens == ["\\mathrm{I}", "\\mathrm{II}", "\\mathrm{III}", "\\mathrm{IV}", "\\mathrm{V}"]
    assert [(i.id, i.gen, i.num, i.x) for i in r.fig.inds] == [("IV12", 4, 12, 0.0), ("V3", 5, 3, 0.0)]


def test_the_evidence_is_the_first_family_in_chart_order():
    """Two families show 无中生有; the reading names the one whose child comes first on the chart.
    The parents are named left to right, whichever of them is the father."""
    r = solve("""
ind I1 female normal
ind I2 male normal
ind I3 male normal
ind I4 female normal
ind II1 male normal of=I1,I2
ind II2 female affected of=I1,I2
ind II3 male affected of=I3,I4
""", proves="a=recessive(); b=autosomal()")
    assert r.proofs["a"].spoken == "一代一号和一代二号都正常，却生出了患病的二代二号，无中生有，是隐性遗传"
    assert r.proofs["a"].board == "$\\mathrm{I}\\text{-}1$、$\\mathrm{I}\\text{-}2$ 正常，$\\mathrm{II}\\text{-}2$ 患病，无中生有为隐性"
    assert r.proofs["b"].spoken == "隐性遗传看女患者：二代二号患病，她的父亲一代二号却正常，所以致病基因不在 X 染色体上，在常染色体上"
    assert r.proofs["b"].board == "女患者 $\\mathrm{II}\\text{-}2$ 的父亲 $\\mathrm{I}\\text{-}2$ 正常，不是伴 X 隐性，致病基因在常染色体上"


def test_autosomal_from_a_normal_son_of_an_affected_mother():
    """No affected woman has a parent on the chart, so the second rule is used: 母病子必病 fails."""
    r = solve("""
ind I1 male normal
ind I2 female affected
ind II1 male normal of=I1,I2
ind II2 female normal
ind III1 male affected of=II1,II2
""", "g=geno(II1); h=geno(II2)", "a=recessive(); b=autosomal(); c=mode(AR)")
    assert [r.proofs[k].status for k in "abc"] == ["proved"] * 3 and exact(r, "g", "h") == ["Aa", "Aa"]
    assert r.proofs["a"].spoken == "二代一号和二代二号都正常，却生出了患病的三代一号，无中生有，是隐性遗传"
    assert r.proofs["b"].spoken == "隐性遗传看女患者：一代二号患病，她的儿子二代一号却正常，所以致病基因不在 X 染色体上，在常染色体上"
    assert r.proofs["b"].board == "女患者 $\\mathrm{I}\\text{-}2$ 的儿子 $\\mathrm{II}\\text{-}1$ 正常，不是伴 X 隐性，致病基因在常染色体上"


def test_autosomal_dominant_from_a_normal_mother_of_an_affected_son():
    r = solve("""
ind I1 male affected
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female affected
ind III1 male normal of=II1,II2
""", "g=geno(II1); h=geno(II2); k=geno(III1)", "a=dominant(); b=autosomal(); c=mode(AD)")
    assert [r.proofs[k].status for k in "abc"] == ["proved"] * 3 and exact(r, "g", "h", "k") == ["Aa", "Aa", "aa"]
    assert r.proofs["a"].spoken == "二代一号和二代二号都患病，却生出了正常的三代一号，有中生无，是显性遗传"
    assert r.proofs["a"].board == "$\\mathrm{II}\\text{-}1$、$\\mathrm{II}\\text{-}2$ 患病，$\\mathrm{III}\\text{-}1$ 正常，有中生无为显性"
    assert r.proofs["b"].spoken == "显性遗传看男患者：二代一号患病，他的母亲一代二号却正常，所以致病基因不在 X 染色体上，在常染色体上"
    assert r.proofs["b"].board == "男患者 $\\mathrm{II}\\text{-}1$ 的母亲 $\\mathrm{I}\\text{-}2$ 正常，不是伴 X 显性，致病基因在常染色体上"


def test_generic_readings_when_no_family_shows_the_rule():
    """The conclusion comes from a ``carrier`` statement, not from a family: no 口诀 to quote."""
    r = solve("ind I1 male normal carrier=yes", proves="a=recessive(); b=autosomal(); c=dominant(); d=xlinked()")
    assert [r.proofs[k].status for k in "abcd"] == ["proved", "proved", "refuted", "refuted"]
    assert (r.proofs["a"].spoken, r.proofs["a"].board) == ("按显性遗传代入，和系谱图矛盾，所以是隐性遗传", "显性遗传与系谱图矛盾，是隐性遗传")
    assert r.proofs["b"].spoken == "把伴性遗传的几种方式逐一代入，都和系谱图矛盾，所以致病基因在常染色体上"
    assert r.proofs["c"].spoken == "按隐性遗传代入，和系谱图矛盾，所以是显性遗传"  # refuted, read as claimed
    assert (r.proofs["d"].spoken, r.proofs["d"].board) == ("按常染色体遗传代入，和题目的条件矛盾，所以致病基因在 X 染色体上",
                                                           "常染色体遗传与题目条件矛盾，致病基因在 X 染色体上")


def test_autosomal_without_a_known_dominance_does_not_quote_a_dominance_rule():
    """The chart rules out both X-linked modes but not which allele is dominant: the reading must
    not start with 显性遗传看男患者 (it would assert what is not proved)."""
    r = solve("""
ind I1 male affected
ind I2 female normal
ind I3 male normal
ind I4 female affected
ind II1 male affected of=I1,I2
ind II2 female affected of=I3,I4
""", proves="a=autosomal(); b=dominant(); c=recessive()")
    assert [r.proofs[k].status for k in "abc"] == ["proved", "unknown", "unknown"]
    assert r.proofs["a"].spoken == "把伴性遗传的几种方式逐一代入，都和系谱图矛盾，所以致病基因在常染色体上"


def test_every_mode_has_its_name():
    r = solve(P05, proves="; ".join(f"m{n}=mode({m}); x{n}=excluded({m})" for n, m in enumerate(("AD", "AR", "XD", "XR", "Y"))))
    assert [r.proofs[f"m{n}"].board for n in range(5)] == ["常染色体显性遗传", "常染色体隐性遗传", "伴 X 染色体显性遗传",
                                                        "伴 X 染色体隐性遗传", "伴 Y 染色体遗传"]
    assert [r.proofs[f"m{n}"].spoken for n in range(5)] == [f"这种病是{r.proofs[f'm{n}'].board}病" for n in range(5)]
    assert [r.proofs[f"x{n}"].spoken for n in range(5)] == [f"这种病不可能是{r.proofs[f'm{n}'].board}" for n in range(5)]
    assert [r.proofs[f"x{n}"].status for n in range(5)] == ["proved", "refuted", "proved", "proved", "proved"]


def test_no_cjk_in_latex_and_no_floats_in_exact():
    r = solve(P05 + "let t = cross(Aa, Aa)", "g=geno(I1); d=geno(II2); p=prob(III1, affected); s=share(t, aa); c=cond(III1, Aa, normal)")
    for f in r.facts.values():
        assert not re.search(r"[一-鿿]", f.latex), f.name
        assert "." not in f.exact and "e-" not in f.exact, f.name
    assert all(f.float is None for f in r.facts.values() if f.kind in ("individual", "genotype"))
    assert KernelResult.model_validate(r.model_dump(mode="json")) == r
    assert all("source" not in f for f in r.model_dump(mode="json")["facts"].values())  # nothing here is looked up


# ---------------------------------------------------------------- holds, cache, time limit


def test_holds_on_dicts_and_models():
    scene = ped(P05, "pk=prob(III1, affected)")
    k = Kernel()
    assert k.holds(scene, {"fn": "recessive", "args": [], "kw": {}}) is True
    assert bio.holds(PedScene.model_validate(scene), Call(fn="eq", args=["pk", "1/6"])) is True
    assert bio.holds(scene, Call(fn="eq", args=["pk", "1/3"])) is False
    assert bio.holds(scene, Call(fn="genotype", args=["III1", "aa"])) is None
    with pytest.raises(KernelError, match="unknown relation"):
        bio.holds(scene, Call(fn="perp", args=["I1", "I2"]))
    open_chart = ped("ind I1 male normal\nind I2 female normal\nind II1 male affected of=I1,I2")
    assert [bio.holds(open_chart, Call(fn=f, args=[])) for f in ("recessive", "autosomal", "dominant")] == [True, None, False]
    with pytest.raises(KernelError, match="not determined"):
        bio.holds(open_chart, Call(fn="genotype", args=["I1", "Aa"]))


def test_results_are_copies():
    scene = ped(P05, "pk=prob(III1, affected)")
    a = bio.evaluate(scene)
    a.facts["pk"].exact = "broken"
    a.fig.inds[0].x = 99.0
    b = bio.evaluate(scene)
    assert b.facts["pk"].exact == "1/6" and b.fig.inds[0].x == 0.0


def test_each_statement_has_a_time_limit(monkeypatch):
    """A statement that overruns is cut off and reported with its line, like every other error."""
    scene = ped(P05 + "ind II4 male normal", "g=geno(I1); pk=prob(III1, affected)")  # not in the cache of the other tests
    real = bio._measure

    def slow(st, c):
        if c.fn == "prob":
            time.sleep(0.5)
        return real(st, c)

    monkeypatch.setattr(bio, "_measure", slow)
    with pytest.raises(KernelTimeout) as e:
        bio.evaluate(scene, op_timeout_s=0.05)
    assert e.value.line == 10 and isinstance(e.value, KernelError)
    monkeypatch.setattr(bio, "_measure", real)
    assert bio.evaluate(scene, op_timeout_s=None).facts["pk"].exact == "1/6"  # nothing half-done was cached


# ---------------------------------------------------------------- layout


def check_layout(fig: dict) -> None:
    """The properties of docs/V03-ARCH.md §4.1 (the same ones the acceptance file checks)."""
    x = {i["id"]: i["x"] for i in fig["inds"]}
    gen = {i["id"]: i["gen"] for i in fig["inds"]}
    assert min(x.values()) == 0
    rows: dict[int, list[dict]] = {}
    for i in fig["inds"]:
        rows.setdefault(i["gen"], []).append(i)
    for row in rows.values():
        assert [i["num"] for i in row] == sorted(i["num"] for i in row)
        assert all(b["x"] - a["x"] >= 1 - 1e-9 for a, b in zip(row, row[1:]))
    for u in fig["unions"]:
        assert x[u["a"]] < x[u["b"]]
        assert not [i for i in fig["inds"] if i["gen"] == gen[u["a"]] and x[u["a"]] < i["x"] < x[u["b"]]]
        if u["kids"]:
            mid = (x[u["a"]] + x[u["b"]]) / 2
            assert min(x[k] for k in u["kids"]) - 0.5 - 1e-9 <= mid <= max(x[k] for k in u["kids"]) + 0.5 + 1e-9
            assert [x[k] for k in u["kids"]] == sorted(x[k] for k in u["kids"])


def xs(r: KernelResult) -> dict[str, float]:
    return {i.id: i.x for i in r.fig.inds}


def test_layout_of_p05_is_the_one_of_the_sample():
    assert xs(solve(P05)) == {"I1": 0.0, "I2": 1.0, "II1": 0.0, "II2": 1.0, "II3": 2.0, "III1": 1.5}


def test_a_couple_stands_over_the_middle_of_its_children():
    r = solve("ind I1 male normal\nind I2 female normal\n" + "\n".join(f"ind II{n} male normal of=I1,I2" for n in range(1, 5)))
    assert xs(r) == {"I1": 1.0, "I2": 2.0, "II1": 0.0, "II2": 1.0, "II3": 2.0, "II4": 3.0}
    one = solve("ind I1 male normal\nind I2 female normal\nind II1 male normal of=I1,I2")
    assert xs(one) == {"I1": 0.0, "I2": 1.0, "II1": 0.5}  # an only child hangs under the middle
    assert xs(solve("ind I1 male normal\nind I2 female normal")) == {"I1": 0.0, "I2": 1.0}


WIDE = """
ind I1 male normal
ind I2 female normal
ind I3 male normal
ind I4 female normal
ind I5 male affected
ind I6 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal of=I3,I4
ind II4 male normal of=I3,I4
ind II5 female normal of=I5,I6
ind II6 male normal of=I5,I6
ind II7 female normal of=I5,I6
ind III1 male normal of=II2,II3
ind III2 female normal of=II2,II3
ind III3 male affected of=II4,II5
ind III4 female normal of=II4,II5
ind III5 male normal
ind IV1 unknown unknown of=III5,III4
"""
TWO_WIVES = """
ind I1 female normal
ind I2 male affected
ind I3 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
ind II3 male normal of=I2,I3
ind II4 female normal of=I2,I3
ind II5 male normal
ind III1 female normal of=II5,II4
mode AR
"""
COUSINS = """
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal carrier=no
ind II4 male normal carrier=no
ind II5 female normal of=I1,I2
ind III1 male normal of=II2,II3
ind III2 female normal of=II4,II5
ind IV1 unknown unknown of=III1,III2
"""
LONE_ROWS = """
ind I1 male normal
ind I2 female normal
ind I3 male normal
ind II1 male normal
ind II2 male affected of=I1,I2
ind II3 female normal
ind II4 female normal
ind III1 female normal
ind III2 male normal of=II2,II3
ind III3 female normal
ind III4 male normal
mate III2 III3
"""


@pytest.mark.parametrize("text", [P05, WIDE, TWO_WIVES, COUSINS, LONE_ROWS], ids=["p05", "wide", "two_wives", "cousins", "lone_rows"])
def test_layout_properties(text):
    r = solve(text)
    fig = r.fig.model_dump(mode="json")
    check_layout(fig)
    assert [i["id"] for i in fig["inds"]] == sorted((i["id"] for i in fig["inds"]), key=lambda s: next(
        (g, int(s[len(n):])) for g, n in ((5, "V"), (4, "IV"), (3, "III"), (2, "II"), (1, "I")) if s.startswith(n) and s[len(n):].isdigit()))
    assert all(float(i["x"] * 4).is_integer() for i in fig["inds"])  # quarters at the finest: exact in binary
    assert solve(text).fig == r.fig  # the same chart every time


def test_layout_of_three_founding_families():
    """The wide chart: three couples in row I, two marriages between their children, and a
    fourth generation. Hand check of the answer on the way: III4 is Aa with probability 2/3
    (her brother III3 is affected), her husband is not determined, so IV1 is refused."""
    r = solve(WIDE, "c=prob(III4, carrier); g=geno(II4); h=geno(II5)", "m=mode(AR)")
    assert exact(r, "c", "g", "h") == ["2/3", "Aa", "Aa"] and r.proofs["m"].status == "proved"
    assert [(u.a, u.b, u.kids) for u in r.fig.unions] == [
        ("I1", "I2", ["II1", "II2"]), ("I3", "I4", ["II3", "II4"]), ("I5", "I6", ["II5", "II6", "II7"]),
        ("II2", "II3", ["III1", "III2"]), ("II4", "II5", ["III3", "III4"]), ("III4", "III5", ["IV1"])]
    line, msg = line_of(WIDE, "p=prob(IV1, affected)")
    assert line == 21 and "III5" in msg and "0, 1/6" in msg


def test_a_man_with_two_wives():
    r = solve(TWO_WIVES, "a=geno(I1); b=geno(II2); c=geno(II4); d=prob(II3, carrier)")
    assert exact(r, "a", "b", "c", "d") == ["Aa", "Aa", "Aa", "1"]  # every normal child of an affected father is Aa
    assert [(u.a, u.b, u.kids) for u in r.fig.unions] == [("I1", "I2", ["II1", "II2"]), ("I2", "I3", ["II3", "II4"]), ("II4", "II5", ["III1"])]
    assert line_of(TWO_WIVES, "g=geno(I3)")[0] == 12  # AA or Aa


def test_a_second_marriage_next_to_a_wide_family_ends():
    """Found by random charts: I7 is married on both sides. Moving him right for the second
    marriage drags the child of the first one half as far, which drags him again; with exact
    halves that chase never ended."""
    r = solve("""
ind I1 female normal
ind I2 male normal
ind I3 male normal
ind I4 female normal
ind I5 female normal
ind I6 male normal
ind I7 female normal
ind I8 male normal
ind II1 male normal
ind II2 female normal of=I1,I2
ind II3 male normal
ind II4 female normal
ind II5 male normal of=I1,I2
ind II6 male normal of=I3,I4
ind II7 male normal
ind II8 male normal of=I6,I7
ind II9 male normal
ind II10 female normal
ind II11 male normal of=I7,I8
ind III1 female normal of=II4,II5
ind III2 female normal of=II4,II5
ind III3 female normal of=II10,II11
ind III4 male normal
ind III5 female normal
ind III6 male normal of=II10,II11
""")
    check_layout(r.fig.model_dump(mode="json"))
    assert ("I6", "I7", ["II8"]) in [(u.a, u.b, u.kids) for u in r.fig.unions]
    assert ("I7", "I8", ["II11"]) in [(u.a, u.b, u.kids) for u in r.fig.unions]


def test_numbering_that_makes_lines_cross_is_refused():
    """The children of the left couple are numbered right of those of the right couple."""
    line, msg = line_of("""
ind I1 male normal
ind I2 female normal
ind I3 male normal
ind I4 female normal
ind II1 male normal of=I3,I4
ind II2 male normal of=I1,I2
""")
    assert line in (6, 7) and "crossing" in msg


# ---------------------------------------------------------------- large charts


def big(spouse: str) -> str:
    """25 people in five generations; ``spouse`` is what the chart says about those who married in."""
    return f"""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal{spouse}
ind II4 male normal{spouse}
ind II5 female normal of=I1,I2
ind II6 male normal of=I1,I2
ind II7 female normal
ind III1 male normal of=II2,II3
ind III2 female normal{spouse}
ind III3 female normal of=II2,II3
ind III4 male normal{spouse}
ind III5 male normal of=II4,II5
ind III6 female normal{spouse}
ind III7 female affected of=II6,II7
ind III8 male normal of=II6,II7
ind III9 female normal{spouse}
ind IV1 male normal of=III1,III2
ind IV2 female normal of=III3,III4
ind IV3 male normal of=III3,III4
ind IV4 female normal of=III5,III6
ind IV5 male normal of=III8,III9
ind IV6 female affected
ind V1 unknown unknown of=IV5,IV6
"""


def test_a_large_chart_is_fast_and_right():
    """Hand values with every spouse free of the allele (their children are then normal whatever
    happens, so nothing is learnt from them): II2 2/3; III1 2/3 × 1/2 = 1/3; IV1 1/6. On the
    other side III7 is affected, so II6 and II7 are Aa; III8 2/3; IV5 1/3; V1 (mother aa) 1/6."""
    k = Kernel(cache_size=0)
    t0 = time.perf_counter()
    r = k.evaluate(ped(big(" carrier=no"), "a=prob(II2, carrier); b=prob(III1, carrier); c=prob(IV1, carrier); d=geno(II7); "
                                           "e=prob(III8, carrier); f=prob(IV5, carrier); g=prob(V1, affected); h=prob(V1, affected, female)",
                       "m=mode(AR); x=recessive(); y=autosomal()"))
    assert time.perf_counter() - t0 < 1.0
    assert exact(r, "a", "b", "c", "d", "e", "f", "g", "h") == ["2/3", "1/3", "1/6", "Aa", "2/3", "1/3", "1/6", "1/12"]
    assert [r.proofs[k].status for k in "mxy"] == ["proved"] * 3
    check_layout(r.fig.model_dump(mode="json"))
    assert len(r.fig.inds) == 25 and len(r.fig.gens) == 5


def test_a_large_chart_with_open_spouses_is_refused_quickly_and_names_who_matters():
    t0 = time.perf_counter()
    line, msg = line_of(big(""), "f=prob(IV5, carrier)")
    assert time.perf_counter() - t0 < 1.0
    assert line == 27 and "(of III9)" in msg and "1/3, 3/5" in msg  # 1/3 if his mother is AA, 3/5 if Aa
    # What does not hang on them is still answered. III8 is Aa with probability 2/3 whatever his
    # wife is: by the school convention their normal son does not reweight it.
    r = solve(big(""), "a=prob(II6, carrier); d=geno(II7); e=prob(III8, carrier)")
    assert exact(r, "a", "d", "e") == ["1", "Aa", "2/3"]


def test_branches_behind_a_decided_ancestor_do_not_count():
    """Sixteen children, each with a spouse of unknown genotype and a normal child: 2^16 founder
    combinations in one family. The parents are Aa for certain, which separates the branches, so
    a question about one branch looks at one spouse."""
    rows = ["ind I1 male normal", "ind I2 female normal"]
    for n in range(16):
        rows += [f"ind II{2 * n + 1} male normal of=I1,I2", f"ind II{2 * n + 2} female normal{' carrier=no' if n == 0 else ''}"]
    rows.append("ind II33 female affected of=I1,I2")
    rows += [f"ind III{n + 1} male normal of=II{2 * n + 1},II{2 * n + 2}" for n in range(16)]
    text = "\n".join(rows)
    t0 = time.perf_counter()
    r = Kernel(cache_size=0).evaluate(ped(text, "a=prob(II1, carrier); b=prob(III1, carrier)"))
    assert time.perf_counter() - t0 < 1.0
    assert exact(r, "a", "b") == ["2/3", "1/3"]
    check_layout(r.fig.model_dump(mode="json"))
    line, msg = line_of(text, "c=prob(III2, carrier)")
    assert line == 53 and "(of II4)" in msg
    assert exact(solve(text, "c=prob(II3, carrier)"), "c") == ["2/3"]  # his wife and son do not count


def test_too_many_open_founders_is_an_error_not_a_hang():
    """V1's whole ancestry, nobody affected: sixteen open founders in row I (2^16 combinations)
    behind undecided relatives."""
    rows = [f"ind I{n + 1} {'female' if n % 2 else 'male'} normal" for n in range(16)]
    for g, row in enumerate(("II", "III", "IV"), 1):
        up = ("I", "II", "III")[g - 1]
        rows += [f"ind {row}{n + 1} {'female' if n % 2 else 'male'} normal of={up}{2 * n + 1},{up}{2 * n + 2}" for n in range(16 >> g)]
    rows += ["ind V1 unknown unknown of=IV1,IV2", "mode AR"]
    t0 = time.perf_counter()
    line, msg = line_of("\n".join(rows), "c=prob(V1, carrier)")
    assert time.perf_counter() - t0 < 1.0
    assert line == 34 and "too many founders" in msg
