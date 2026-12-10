"""Acceptance of builder ``kernel-bio`` (docs/handoff/V03-DESIGN.md §4.1): ``kernel.bio`` on the
p05 scene against fixtures/golden/p05.kernel.json, and on a handful of other pedigrees whose
answers were worked out by hand and by the reference enumeration in
fixtures/tools/build_golden_v03.py.
Add your own tests in ``test_bio_*.py``."""

from __future__ import annotations

import time

import pytest

from contracts import Call, KernelResult, PedScene
from kernel import Kernel, KernelError, bio


def squash(d: dict) -> dict:
    return {k: {**v, "expr": v["expr"].replace(" ", "")} for k, v in d.items()}


def ped(text: str, asks: str = "", proves: str = "") -> dict:
    """A scene from ``ind`` / ``mate`` / ``mode`` / ``let`` lines (line numbers from 2, the ``fig``
    line being 1) and ``name=fn(args)`` asks / proves separated by ``;``."""
    scene = {"name": "G", "kind": "pedigree", "alleles": ["A", "a"], "inds": [], "mates": [], "mode": None,
             "lets": [], "asks": [], "proves": [], "checks": []}
    no = 1
    for raw in text.strip().splitlines():
        no += 1
        head, *rest = raw.split()
        if head == "ind":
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
            name, call = item.split("=")
            scene[key].append({"name": name.strip(), "expr": _call(call.strip()), "line": no})
    return scene


def _call(s: str) -> dict:
    fn, args = s.rstrip(")").split("(")
    return {"fn": fn, "args": [a.strip() for a in args.split(",") if a.strip()], "kw": {}}


def test_matches_golden(golden):
    """Facts, proofs, checks and the chart are normative; only the x positions of the layout are
    the kernel's own choice (docs/V03-ARCH.md §6), within the properties checked below."""
    want = golden("p05.kernel.json")
    got = Kernel().evaluate(PedScene.model_validate(golden("p05.scene.json")))
    out = KernelResult.model_validate(got.model_dump(mode="json")).model_dump(mode="json")
    assert set(out) == set(want)
    for key in ("name", "pts_exact", "params", "checks", "warnings"):
        assert out[key] == want[key], key
    assert squash(out["facts"]) == squash(want["facts"])
    assert squash(out["proofs"]) == squash(want["proofs"])
    strip = lambda fig: {**fig, "inds": [{k: v for k, v in i.items() if k != "x"} for i in fig["inds"]]}  # noqa: E731
    assert strip(out["fig"]) == strip(want["fig"])
    check_layout(out["fig"])


def check_layout(fig: dict) -> None:
    x = {i["id"]: i["x"] for i in fig["inds"]}
    gen = {i["id"]: i["gen"] for i in fig["inds"]}
    assert min(x.values()) == 0  # the chart starts at 0
    rows: dict[int, list[dict]] = {}
    for i in fig["inds"]:
        rows.setdefault(i["gen"], []).append(i)
    for row in rows.values():  # numbered left to right, at least one unit apart
        assert [i["num"] for i in row] == sorted(i["num"] for i in row)
        assert all(b["x"] - a["x"] >= 1 - 1e-9 for a, b in zip(row, row[1:]))
    for u in fig["unions"]:
        assert x[u["a"]] < x[u["b"]]
        assert not [i for i in fig["inds"] if i["gen"] == gen[u["a"]] and x[u["a"]] < i["x"] < x[u["b"]]]  # nobody between a couple
        if u["kids"]:  # the couple stands over its children
            mid = (x[u["a"]] + x[u["b"]]) / 2
            assert min(x[k] for k in u["kids"]) - 0.5 - 1e-9 <= mid <= max(x[k] for k in u["kids"]) + 0.5 + 1e-9
            assert [x[k] for k in u["kids"]] == sorted(x[k] for k in u["kids"])


P05 = """
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal geno=Aa
ind III1 unknown unknown of=II2,II3
"""
X_RECESSIVE = """
ind I1 male normal carrier=no
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
ind II3 male normal
ind III1 unknown unknown of=II3,II2
"""
DOMINANT = """
ind I1 male affected
ind I2 female affected
ind II1 female normal of=I1,I2
ind II2 male affected of=I1,I2
"""
TWO_FAMILIES = """
ind I1 male normal
ind I2 female normal
ind I3 male affected
ind I4 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal of=I3,I4
ind III1 unknown unknown of=II2,II3
"""


def exact(result: KernelResult, *names: str) -> list[str]:
    return [result.facts[n].exact for n in names]


def test_the_chart_alone_fixes_the_mode_of_p05():
    """No ``mode`` statement: 无中生有 gives recessive, the affected daughter of a normal father
    rules out the X chromosome, and the answer is the same 1/6."""
    r = Kernel().evaluate(ped(P05, "pk=prob(III1, affected); d=geno(II2); g=geno(I1)",
                              "a=recessive(); b=autosomal(); c=mode(AR); d1=excluded(XR); d2=excluded(AD); d3=excluded(XD); d4=excluded(Y); e=mode(XR); f=dominant()"))
    assert exact(r, "pk", "d", "g") == ["1/6", "AA:1/3,Aa:2/3", "Aa"]
    assert [r.proofs[k].status for k in "abc"] == ["proved"] * 3
    assert [r.proofs[k].status for k in ("d1", "d2", "d3", "d4")] == ["proved"] * 4
    assert [r.proofs[k].status for k in "ef"] == ["refuted"] * 2
    assert r.proofs["e"].spoken == "这种病是伴 X 染色体隐性遗传病"


def test_x_linked_recessive_from_a_father_who_does_not_carry_the_allele():
    """Normal parents, affected son: recessive. The father carries no disease allele, so the son's
    allele came from the mother alone: X-linked. The daughter is a carrier with probability 1/2."""
    r = Kernel().evaluate(ped(X_RECESSIVE, "pk=prob(III1, affected); pb=prob(III1, affected, male); pg=prob(III1, affected, female); "
                                           "c=prob(II2, carrier); pm=cond(III1, affected, male); g1=geno(I2); g2=geno(II1); d=geno(II2)",
                              "a=recessive(); b=xlinked(); c=mode(XR); d=autosomal(); e=genotype(I2, XAXa)"))
    assert exact(r, "pk", "pb", "pg", "c", "pm") == ["1/8", "1/8", "0", "1/2", "1/4"]  # 患病男孩 1/8，男孩患病 1/4
    assert exact(r, "g1", "g2", "d") == ["XAXa", "XaY", "XAXA:1/2,XAXa:1/2"]
    assert (r.facts["g1"].latex, r.facts["g1"].spoken) == ("X^{A}X^{a}", "X 大 A X 小 a")
    assert (r.facts["g2"].latex, r.facts["g2"].spoken) == ("X^{a}Y", "X 小 a Y")
    assert [r.proofs[k].status for k in "abcde"] == ["proved", "proved", "proved", "refuted", "proved"]


def test_dominant_from_affected_parents_with_a_normal_daughter():
    """有中生无为显性; an affected father with a normal daughter is not X-linked dominant."""
    r = Kernel().evaluate(ped(DOMINANT, "p1=prob(II2, AA); p2=prob(II2, Aa); g=geno(II1)", "a=dominant(); b=autosomal(); c=mode(AD); d=recessive()"))
    assert exact(r, "p1", "p2", "g") == ["1/3", "2/3", "aa"]
    assert [r.proofs[k].status for k in "abcd"] == ["proved", "proved", "proved", "refuted"]
    assert r.proofs["a"].spoken == "一代一号和一代二号都患病，却生出了正常的二代一号，有中生无，是显性遗传"
    assert r.proofs["b"].spoken == "显性遗传看男患者：一代一号患病，他的女儿二代一号却正常，所以致病基因不在 X 染色体上，在常染色体上"


def test_a_founder_left_open_does_not_matter_when_the_answer_does_not_depend_on_it():
    """I4 may be AA or Aa; her daughter II3 is Aa either way, so the risk is still 2/3 × 1/4.
    Asking for I4's own genotype is an error: the problem does not determine it."""
    r = Kernel().evaluate(ped(TWO_FAMILIES, "pk=prob(III1, affected); g=geno(II3); d=geno(II2)", "c=mode(AR); e=genotype(II3, Aa)"))
    assert exact(r, "pk", "g", "d") == ["1/6", "Aa", "AA:1/3,Aa:2/3"]
    assert [r.proofs[k].status for k in "ce"] == ["proved", "proved"]
    assert [(u.a, u.b, u.kids) for u in r.fig.unions] == [("I1", "I2", ["II1", "II2"]), ("I3", "I4", ["II3"]), ("II2", "II3", ["III1"])]
    check_layout(r.fig.model_dump(mode="json"))
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(ped(TWO_FAMILIES, "g=geno(I4)"))
    assert e.value.line == 10


def test_an_ambiguous_chart_proves_nothing_and_refuses_to_compute():
    """Normal parents with an affected son fit AR and XR alike."""
    lines = "ind I1 male normal\nind I2 female normal\nind II1 male affected of=I1,I2"
    r = Kernel().evaluate(ped(lines, proves="a=recessive(); b=autosomal(); c=mode(AR); d=mode(XR); e=excluded(AD); f=excluded(Y)"))
    assert [r.proofs[k].status for k in "abcdef"] == ["proved", "unknown", "unknown", "unknown", "proved", "proved"]
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(ped(lines, "p=prob(II1, aa)"))
    assert e.value.line == 5  # the first statement that needs the mode
    stated = Kernel().evaluate(ped(lines + "\nmode XR", "g=geno(I2)", "d=mode(XR); c=mode(AR)"))  # the problem says which
    assert stated.facts["g"].exact == "XAXa" and [stated.proofs[k].status for k in "dc"] == ["proved", "refuted"]


def test_cross_tables():
    r = Kernel().evaluate(ped(P05 + "let t = cross(Aa, Aa)\nlet u = cross(Aa, aa)\nlet w = cross(AA, Aa)",
                              "s1=share(t, AA); s2=share(t, Aa); s3=share(t, aa); s4=share(t, normal); s5=share(t, carrier); "
                              "u1=share(u, aa); u2=share(u, affected); w1=share(w, AA)"))
    assert exact(r, "s1", "s2", "s3", "s4", "s5", "u1", "u2", "w1") == ["1/4", "1/2", "1/4", "3/4", "1/2", "1/2", "1/2", "1/2"]
    cells = lambda name: [["".join(run.s for run in cell) for cell in row.cells] for row in r.fig.tables[name].rows]  # noqa: E731
    assert cells("t") == [["配子", "A", "a"], ["A", "AA", "Aa"], ["a", "Aa", "aa"]]
    assert cells("u") == [["配子", "a"], ["A", "Aa"], ["a", "aa"]]  # the father's gametes are the rows
    assert cells("w") == [["配子", "A", "a"], ["A", "AA", "Aa"]]
    assert [row.key for row in r.fig.tables["t"].rows] == ["g", "r1", "r2"]
    xr = Kernel().evaluate(ped(X_RECESSIVE + "let t = cross(XAY, XAXa)", "s=share(t, affected); b=share(t, XaY)"))
    assert exact(xr, "s", "b") == ["1/4", "1/4"]
    rows = [["".join(run.s for run in cell) for cell in row.cells] for row in xr.fig.tables["t"].rows]
    assert rows == [["配子", "X^{A}", "X^{a}"], ["X^{A}", "X^{A}X^{A}", "X^{A}X^{a}"], ["Y", "X^{A}Y", "X^{a}Y"]]


@pytest.mark.parametrize("text, asks, line", [
    (P05.replace("of=II2,II3", "of=II2,II9"), "", 7),  # a parent that is not on the chart
    (P05.replace("ind II3 female normal geno=Aa", "ind II3 male normal geno=Aa"), "", 7),  # two fathers
    (P05 + "mode AD", "", 8),  # the stated mode contradicts the chart
    (P05.replace("geno=Aa", "geno=XAXa"), "p=prob(III1, affected)", 6),  # not a genotype of this mode
    (P05, "p=prob(III1, tall)", 8),  # not an event
    (P05, "p=prob(IV1, affected)", 8),  # nobody of that name
    (P05, "p=share(t, aa)", 8),  # no such cross table
    (P05 + "let t = cross(Aa, Bb)", "", 8),  # not a genotype
    (P05.replace("ind I2 female normal", "ind I2 female normal\nind I2 female normal"), "", 4),  # declared twice
    (P05.replace("ind II3 female normal geno=Aa", "ind II3 female normal"), "p=prob(III1, affected)", 8),  # depends on a founder
])
def test_bad_input_carries_the_line(text, asks, line):
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(ped(text, asks))
    assert e.value.line == line, str(e.value)


def test_holds(golden):
    scene = PedScene.model_validate(golden("p05.scene.json"))
    k = Kernel()
    yes = ["recessive()", "autosomal()", "mode(AR)", "excluded(XR)", "excluded(Y)", "genotype(I1, Aa)", "genotype(II1, aa)", "genotype(II3, Aa)"]
    no = ["dominant()", "xlinked()", "mode(XR)", "excluded(AR)", "genotype(II1, Aa)", "genotype(I1, AA)"]
    for s in yes:
        assert k.holds(scene, Call.model_validate(_call(s))) is True, s
    for s in no:
        assert k.holds(scene, Call.model_validate(_call(s))) is False, s
    assert k.holds(scene, Call.model_validate(_call("genotype(II2, Aa)"))) is None  # 2/3: neither certain nor impossible


def test_fast_enough(golden):
    scene = PedScene.model_validate(golden("p05.scene.json"))
    k = Kernel(cache_size=0)
    t0 = time.perf_counter()
    k.evaluate(scene)
    assert time.perf_counter() - t0 < 1.0
