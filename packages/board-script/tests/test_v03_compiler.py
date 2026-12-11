"""v0.3 compiler (docs/V03-ARCH.md §2): what ``test_v03_golden.py`` does not cover — the model-layer
syntax of ``pedigree`` / ``mol3d`` beyond p05 / p06, "defined before used" inside a fig block, the
two entity tables, which verbs a kind has, the bake bounds and a script with both kinds.

The kernel is the stub of ``conftest.py`` (it replays a golden result whatever the scene says), so
all but the last section exercise the compiler only."""

from __future__ import annotations

import importlib

import pytest

from boardscript import FIG_KINDS, ScriptError, bake, bake_utt, compile, compile_detailed, lint, parse
from boardscript.bake import BOUNDS, SHAPE_MS, SLOW_ENT
from boardscript.compiler import genotypes
from boardscript.parser import KIND_HEADS, MOL_SIG, PED_SIG, REQUIRED
from contracts import KernelResult, MolScene, PedScene, Utt

TAIL = "stanza b1 t\n> 讲稿\nqa _fallback\n> 兜底\n"


def model(body: str):
    """The one scene of a script whose fig block is ``body``."""
    return parse("lesson x t\n" + body + TAIL).scenes[0]


def syntax_lines(body: str) -> list[int]:
    with pytest.raises(ScriptError) as e:
        parse("lesson x t\n" + body + TAIL)
    assert all(d.rule is None for d in e.value.diags)
    return e.value.lines


def found(src: str, stub, index) -> list[tuple[int, int | None]]:
    return [(d.line, d.rule) for d in lint(src, stub, index) if d.severity == "error"]


def test_the_two_kinds_are_switched_on():
    assert {"pedigree", "mol3d"} <= FIG_KINDS
    assert KIND_HEADS["pedigree"] == ("gene", "ind", "mate", "mode", "let", "ask", "prove", "check")
    assert KIND_HEADS["mol3d"] == ("mol", "ask", "prove", "check")
    assert (REQUIRED["pedigree"], REQUIRED["mol3d"]) == ("ind", "mol")


# ---------------------------------------------------------------- model layer: pedigree

PED = ("fig G pedigree\n"
       "  gene B b                                   # 行尾注释\n"
       "  ind I1   male    affected carrier=yes\n"
       "  ind I2   female  normal   geno=XBXb carrier=no\n"
       "  ind II1  unknown unknown  carrier=no geno=XbY of=I2,I1\n"
       "  ind II2  female  normal\n"
       "  mate II1 II2\n"
       "  mode XR\n"
       "  let t = cross(XBY, XBXb)\n"
       "  ask g = geno(II1)\n"
       "  ask p = prob(II1, affected, male, XbY)\n"
       "  ask c = cond(II1, carrier, female, normal)\n"
       "  ask s = share(t, XbY, affected)\n"
       "  ask v = val((p + c)*2/3)\n"
       "  prove same = eq(v, s^2)\n"
       "  prove gone = excluded(Y)\n"
       "  prove sure = genotype(I2, XBXb)\n"
       "  prove dom = dominant()\n"
       "  check v == 1/2 + sqrt(4)\n")


def test_pedigree_statements():
    sc = model(PED)
    assert isinstance(sc, PedScene) and sc.alleles == ("B", "b")
    assert [i.model_dump() for i in sc.inds] == [
        {"id": "I1", "sex": "male", "pheno": "affected", "parents": None, "geno": None, "carrier": True, "line": 4},
        {"id": "I2", "sex": "female", "pheno": "normal", "parents": None, "geno": "XBXb", "carrier": False, "line": 5},
        {"id": "II1", "sex": "unknown", "pheno": "unknown", "parents": ("I2", "I1"), "geno": "XbY", "carrier": False, "line": 6},
        {"id": "II2", "sex": "female", "pheno": "normal", "parents": None, "geno": None, "carrier": None, "line": 7}]
    assert [m.model_dump() for m in sc.mates] == [{"a": "II1", "b": "II2", "line": 8}]
    assert sc.mode.model_dump() == {"mode": "XR", "line": 9}
    assert [(d.name, d.expr.fn, d.expr.args, d.line) for d in sc.lets] == [("t", "cross", ["XBY", "XBXb"], 10)]
    assert [(d.name, d.expr.fn, d.expr.args) for d in sc.asks] == [
        ("g", "geno", ["II1"]), ("p", "prob", ["II1", "affected", "male", "XbY"]),
        ("c", "cond", ["II1", "carrier", "female", "normal"]), ("s", "share", ["t", "XbY", "affected"]), ("v", "val", ["(p+c)*2/3"])]
    assert [(d.name, d.expr.fn, d.expr.args) for d in sc.proves] == [
        ("same", "eq", ["v", "s**2"]), ("gone", "excluded", ["Y"]), ("sure", "genotype", ["I2", "XBXb"]), ("dom", "dominant", [])]
    assert sc.checks[0].model_dump() == {"name": "v", "expr": "1/2+sqrt(4)", "line": 20}


def test_pedigree_defaults():
    sc = model("fig G pedigree\n  ind V12 male normal\n")
    assert sc.alleles == ("A", "a") and sc.mode is None and sc.mates == [] and sc.lets == []
    assert sc.inds[0].id == "V12"


@pytest.mark.parametrize("line, why", [
    ("  gene a A", "the dominant letter comes first"),
    ("  gene A b", "the recessive letter is the lower case of the dominant one"),
    ("  gene X x", "X and Y name the chromosomes"),
    ("  gene A", "two letters"),
    ("  gene AB ab", "one letter each"),
    ("  ind I0 male normal", "numbers start at 1"),
    ("  ind VI1 male normal", "generations I to V"),
    ("  ind i1 male normal", "upper-case numerals"),
    ("  ind I-1 male normal", "no separator in the id"),
    ("  ind I100 male normal", "at most two digits"),
    ("  ind I2", "sex and phenotype are missing"),
    ("  ind I2 normal male", "sex first"),
    ("  ind I2 male normal of=I1", "two parents"),
    ("  ind I2 male normal of=I1,I1,I1", "two parents"),
    ("  ind I2 male normal of=I1, I1", "no blank after the comma"),
    ("  ind I2 male normal of=father,mother", "parents are ids"),
    ("  ind I2 male normal of=I1,I1 of=I1,I1", "an option is written once"),
    ("  ind I2 male normal geno=A", "not shaped like a genotype"),
    ("  ind I2 male normal geno=", "empty value"),
    ("  ind I2 male normal geno", "key=value"),
    ("  ind I2 male normal carrier=maybe", "yes or no"),
    ("  ind I2 male normal Aa", "a bare word"),
    ("  mate I1", "two people"),
    ("  mate I1 I1 I1", "two people"),
    ("  mate I1 wife", "ids"),
    ("  mode", "one of the five"),
    ("  mode AR XR", "one mode"),
    ("  mode ar", "upper case"),
    ("  let t = cross(Aa)", "two genotypes"),
    ("  let t = cross(Aa, Aa, Aa)", "two genotypes"),
    ("  let t = cross(Aa, 1/2)", "not a genotype"),
    ("  let t = geno(I1)", "only cross builds a table"),
    ("  let t = Aa", "a call"),
    ("  let t = cross(Aa, Aa; x=1)", "no named arguments"),
    ("  ask g = geno()", "one individual"),
    ("  ask g = geno(I1, I1)", "one individual"),
    ("  ask p = prob(I1)", "at least one event"),
    ("  ask c = cond(I1, affected)", "an event and at least one condition"),
    ("  ask s = share(t)", "a table and an event"),
    ("  ask v = val()", "one expression"),
    ("  ask G1 = geno(I1)", "names start in lower case"),
    ("  ask g = volume(I1)", "a solid3d measure"),
    ("  ask g = recessive()", "a predicate is not a measure"),
    ("  ask g = geno(mid(I1))", "arguments are leaves"),
    ("  prove m = geno(I1)", "a measure is not a predicate"),
    ("  prove m = recessive(I1)", "takes nothing"),
    ("  prove m = mode()", "one mode"),
    ("  prove m = genotype(I1)", "an individual and a genotype"),
    ("  prove m = eq(1)", "two sides"),
    ("  check 1 == 2", "the name of an ask"),
    ("  solid cube A=1", "a solid3d statement"),
    ("  seg AB", "a solid3d statement"),
    ("  span [0, 1]", "a plot2d statement"),
    ("  mol CH4", "a mol3d statement"),
])
def test_pedigree_syntax_errors(line, why):
    assert syntax_lines("fig G pedigree\n  ind I1 male normal\n" + line + "\n") == [4], why


def test_pedigree_needs_an_individual_and_states_things_once():
    assert syntax_lines("fig G pedigree\n  mode AR\n") == [2]  # reported on the fig line
    assert syntax_lines("fig G pedigree\n  ind I1 male\n") == [3]  # the bad ind line only, not "no ind line" too
    assert syntax_lines("fig G pedigree\n  gene B b\n  ind I1 male normal\n  gene B b\n") == [5]
    assert syntax_lines("ind I1 male normal\n") == [2]  # outside a fig block
    assert syntax_lines("fig G pedigre\n  ind I1 male normal\n  mode ZZ\n") == [2]  # a lost block is not reported line by line


# ---------------------------------------------------------------- model layer: mol3d


def test_mol3d_statements():
    sc = model("fig M mol3d\n"
               "  mol NH4^+        # 铵根\n"
               "  mol SO4^2-\n"
               "  mol BF3\n"
               "  ask t = angle(BF3)\n"
               "  ask tm = angle(BF3, measured)\n"
               "  ask i = ideal(SO4_2m)\n"
               "  ask h = hybrid(NH4_p)\n"
               "  prove s = shape(NH4_p, tetra)\n"
               "  prove v = model(SO4_2m, tetra)\n"
               "  prove o = lt(t, i)\n"
               "  prove q = eq(t, i)\n"
               "  prove n = nonpolar(BF3)\n"
               "  check t == 120\n")
    assert isinstance(sc, MolScene)
    assert [m.model_dump() for m in sc.mols] == [
        {"formula": "NH4^+", "line": 3}, {"formula": "SO4^2-", "line": 4}, {"formula": "BF3", "line": 5}]
    assert [(d.name, d.expr.fn, d.expr.args) for d in sc.asks] == [
        ("t", "angle", ["BF3"]), ("tm", "angle", ["BF3", "measured"]), ("i", "ideal", ["SO4_2m"]), ("h", "hybrid", ["NH4_p"])]
    assert [(d.name, d.expr.fn, d.expr.args) for d in sc.proves] == [
        ("s", "shape", ["NH4_p", "tetra"]), ("v", "model", ["SO4_2m", "tetra"]), ("o", "lt", ["t", "i"]),
        ("q", "eq", ["t", "i"]), ("n", "nonpolar", ["BF3"])]
    assert sc.checks[0].model_dump() == {"name": "t", "expr": "120", "line": 15}


@pytest.mark.parametrize("line, why", [
    ("  mol", "a formula"),
    ("  mol nh3", "element symbols start in upper case"),
    ("  mol NH3(aq)", "no annotation"),
    ("  mol NH3 ^", "no gas mark"),
    ("  mol 2NH3", "no coefficient"),
    ("  mol NH4+", "a charge is written ^+"),
    ("  mol NH3 H2O", "one molecule per line"),
    ("  mol (NH3", "brackets pair up"),
    ("  mol CH4", "CH4 is there already"),
    ("  ask a = angle()", "a molecule"),
    ("  ask a = angle(CH4, measured, twice)", "one keyword at most"),
    ("  ask a = sigma(CH4, NH3)", "one molecule"),
    ("  ask a = val(1)", "val is not a mol3d measure"),
    ("  ask a = ox(C, CH4)", "a chem measure"),
    ("  ask a = shape(CH4, tetra)", "a predicate is not a measure"),
    ("  prove s = shape(CH4)", "a molecule and a shape"),
    ("  prove s = polar()", "a molecule"),
    ("  prove o = lt(a)", "two asks"),
    ("  prove o = pairs(CH4)", "a measure is not a predicate"),
    ("  let t = cross(Aa, Aa)", "a pedigree statement"),
    ("  gene A a", "a pedigree statement"),
    ("  mode AR", "a pedigree statement"),
    ("  func f(x) = x", "a plot2d statement"),
])
def test_mol3d_syntax_errors(line, why):
    assert syntax_lines("fig M mol3d\n  mol CH4\n" + line + "\n") == [4], why


def test_mol3d_needs_a_molecule():
    assert syntax_lines("fig M mol3d\n  ask a = sigma(CH4)\n") == [2]
    assert syntax_lines("fig M mol3d\n  mol NH4^+\n  mol NH4^+\n") == [4]  # the same id twice
    assert syntax_lines("fig M mol3d\n  mol ch4\n") == [3]


def test_every_operator_has_a_signature():
    from boardscript.parser import MOL_MEASURES, MOL_PREDICATES, PED_MEASURES, PED_PREDICATES

    assert set(PED_SIG) == PED_MEASURES | PED_PREDICATES | {"cross"}
    assert set(MOL_SIG) == MOL_MEASURES | MOL_PREDICATES


# ---------------------------------------------------------------- rule 1 inside the fig block


@pytest.mark.parametrize("old, new", [
    ("  ind II2  male    normal    of=I1,I2", "  ind II2  male    normal    of=I1,II3"),  # declared two lines further down
    ("  ind II2  male    normal    of=I1,I2", "  ind II2  male    normal    of=II2,I2"),  # nobody is their own parent
    ("  ind II2  male    normal    of=I1,I2", "  ind II1  male    normal    of=I1,I2"),  # II1 twice
    ("  ind II3  female  normal    geno=Aa", "  ind II3  female  normal    geno=Bb"),  # the letters are A a
    ("  ind II3  female  normal    geno=Aa", "  ind II3  female  normal    geno=aA"),  # dominant letter first
    ("  mode AR", "  mate II2 II4"),  # nobody of that name
    ("  let t = cross(Aa, Aa)", "  let t = cross(Aa, XaXA)"),
    ("  ask g1   = geno(I1)", "  ask g1   = geno(III2)"),
    ("  ask p1   = prob(II2, AA)", "  ask p1   = prob(II2, sick)"),  # not an event
    ("  ask p1   = prob(II2, AA)", "  ask p1   = prob(II2, BB)"),  # not a genotype of this chart
    ("  ask pcn  = cond(III1, Aa, normal)", "  ask pcn  = cond(III1, Aa, healthy)"),  # a condition is an event too
    ("  ask s1   = share(t, AA)", "  ask s1   = share(g1, AA)"),  # an ask is not a cross table
    ("  ask s1   = share(t, AA)", "  ask s1   = share(t, tall)"),
    ("  ask half = prob(III1, male)", "  ask half = val(pk + nope)"),  # an unknown name in a scalar
    ("  ask half = prob(III1, male)", "  ask half = val(pk + I1)"),  # an individual is not a number
    ("  ask half = prob(III1, male)", "  ask half = val(pmb)"),  # pmb is asked three lines further down
    ("  ask half = prob(III1, male)", "  ask pk = prob(III1, male)"),  # pk twice
    ("  prove m3 = mode(AR)", "  prove m3 = mode(XY)"),
    ("  prove x1 = excluded(XR)", "  prove x1 = excluded(sexlinked)"),
    ("  prove c1 = genotype(I1, Aa)", "  prove c1 = genotype(I7, Aa)"),
    ("  prove c1 = genotype(I1, Aa)", "  prove c1 = genotype(I1, A)"),
    ("  prove c1 = genotype(I1, Aa)", "  prove c1 = eq(pk, nope)"),
    ("  prove c1 = genotype(I1, Aa)", "  prove t = genotype(I1, Aa)"),  # the name of the table
    ("  check pk == 1/6", "  check m1 == 1/6"),  # a proof, not an ask
    ("  check pk == 1/6", "  check pk == 1/x"),
])
def test_pedigree_defined_before_used(old, new, source, kernel, anchors, mutate):
    src, line = mutate(source("p05"), old, new)
    stub = kernel("p05")
    assert (line, 1) in found(src, stub, anchors("p05"))
    assert stub.scenes == []  # a broken fig block is not sent to the kernel


def test_pedigree_statements_count_from_their_line(source, kernel, anchors):
    """Moving the table below its first use, or an ask above its individual, is rule 1 on the user."""
    lines = source("p05").splitlines()
    t = next(i for i, ln in enumerate(lines) if ln.startswith("  let t ="))
    moved = lines[:t] + lines[t + 1:]
    at = next(i for i, ln in enumerate(moved) if ln.startswith("  prove m1"))
    src = "\n".join(moved[:at] + [lines[t]] + moved[at:]) + "\n"
    users = {no for no, ln in enumerate(src.splitlines(), 1) if "share(t," in ln}
    assert {line for line, rule in found(src, kernel("p05"), anchors("p05")) if rule == 1} == users and len(users) == 4

    src = source("p05").replace("fig G pedigree\n", "fig G pedigree\n  ask early = geno(I1)\n")
    assert (8, 1) in found(src, kernel("p05"), anchors("p05"))


def test_gene_names_the_letters_of_the_whole_block(source, kernel, anchors):
    """``gene`` carries no line: wherever it stands, genotypes are written with its letters."""
    src = source("p05").replace("  mode AR\n", "  mode AR\n  gene B b\n")
    lines = {line for line, rule in found(src, kernel("p05"), anchors("p05")) if rule == 1}
    wrong = {no for no, ln in enumerate(src.splitlines(), 1)
             if ln.startswith("  ") and any(g in ln for g in ("Aa", "AA", "aa")) and not ln.lstrip().startswith("#")}
    assert lines == wrong and len(wrong) >= 10
    assert genotypes(("B", "b")) == {"BB", "Bb", "bb", "XBXB", "XBXb", "XbXb", "XBY", "XbY"}


@pytest.mark.parametrize("old, new", [
    ("  ask x4 = sigma(CO2)", "  ask x4 = sigma(SO2)"),  # not a molecule of the figure
    ("  ask x4 = sigma(CO2)", "  ask x4 = sigma(C)"),  # an element is not a molecule
    ("  ask t3m = angle(H2O, measured)", "  ask t3m = angle(H2O, guessed)"),
    ("  ask t3m = angle(H2O, measured)", "  ask t3m = angle(H2O, 104.5)"),
    ("  ask t3m = angle(H2O, measured)", "  ask t3 = angle(H2O, measured)"),  # t3 twice
    ("  prove s1 = shape(CH4, tetra)", "  prove s1 = shape(CH4, tetrahedral)"),  # ids of the table only
    ("  prove s1 = shape(CH4, tetra)", "  prove s1 = shape(CH5, tetra)"),
    ("  prove v2 = model(NH3, tetra)", "  prove v2 = model(NH3, round)"),
    ("  prove v2 = model(NH3, tetra)", "  prove v2 = model(NH3, pyramid)"),  # a shape, but not an arrangement of electron pairs
    ("  prove o1 = lt(t2, t1)", "  prove o1 = eq(t2, t1 - 2)"),  # the molecule kernel compares two asks, not expressions
    ("  prove o1 = lt(t2, t1)", "  prove o1 = lt(t2, t9)"),
    ("  prove o1 = lt(t2, t1)", "  prove o1 = lt(t2, s1)"),  # a proof is not an ask
    ("  prove o1 = lt(t2, t1)", "  prove o1 = lt(t2, 109)"),  # nor is a number: lt compares two asks
    ("  prove o1 = lt(t2, t1)", "  prove o1 = eq(t2, CH4)"),  # a molecule is not a number
    ("  prove np1 = nonpolar(CO2)", "  prove np1 = nonpolar(co2)"),
    ("  prove po1 = polar(H2O)", "  prove s1 = polar(H2O)"),  # s1 twice
    ("  check t2 == 107", "  check s2 == 107"),
    ("  check t2 == 107", "  check t2 == t9"),
])
def test_mol3d_defined_before_used(old, new, source, kernel, anchors, mutate):
    src, line = mutate(source("p06"), old, new)
    stub = kernel("p06")
    assert (line, 1) in found(src, stub, anchors("p06"))
    assert stub.scenes == []


def test_a_molecule_counts_from_its_mol_line(source, kernel, anchors):
    src = source("p06").replace("  mol CO2\n", "").replace("  ask x4 = sigma(CO2)\n", "  ask x4 = sigma(CO2)\n  mol CO2\n")
    assert [(line, rule) for line, rule in found(src, kernel("p06"), anchors("p06")) if rule == 1] == [(14, 1)]


# ---------------------------------------------------------------- rules 2 and 6


def test_rule2_covers_mol_lines_and_not_the_chart(source, kernel, anchors, mutate):
    src, line = mutate(source("p06"), "  mol CO2", "  mol CO2\n  mol PCl5\n  mol SO4^2-\n  mol XeF6")
    hits = [(ln, rule) for ln, rule in found(src, kernel("p06"), anchors("p06")) if rule == 2]
    assert hits == [(line + 1, 2), (line + 3, 2)]  # 5 and 6; the 4 and the charge 2 are in the problem text

    # a pedigree writes no numbers of its own: the digits of an individual are its name
    src = source("p05").replace("  mode AR\n", "  mode AR\n  ind IV12 male normal\n  ind IV13 female normal\n  mate IV12 IV13\n")
    assert found(src, kernel("p05"), anchors("p05")) == []


def test_rule2_without_any_text_falls_back_to_the_mol_lines(kernel):
    src = ("lesson x t\nfig M mol3d\n  mol CH4\n  mol H2O\n  ask n1 = pairs(CH4)\n"
           "stanza b1 t\n> 价层电子对数是{=M.n1}，@1记下来。\n@1 jot derive := 共 $4$ 对，不是 $2$ 对，也不是 $3$ 对\n"
           "qa _fallback\n> 兜底\n")
    assert [(d.line, d.rule) for d in lint(src, kernel("p06")) if d.severity == "error"] == [(8, 2)]  # only the 3


@pytest.mark.parametrize("pid, old, extra, clean", [
    ("p05", "  ask pk   = prob(III1, affected)", "  ask aa = prob(II1, aa)", False),  # the event aa is not the ask aa
    ("p05", "  ask pk   = prob(III1, affected)", "  ask male = prob(III1, male)", False),  # nor is the event male
    ("p05", "  ask pk   = prob(III1, affected)", "  ask twice = val(2*pk)", False),
    ("p05", "  ask pk   = prob(III1, affected)", "  ask twice = val(2*pk)\n  prove e = eq(twice, s3)", True),  # used by a proof
    ("p05", "  ask pk   = prob(III1, affected)", "  ask twice = val(2*pk)\n  ask more = val(twice + pk)\n  check more == 1/2", True),
    ("p06", "  ask t4 = angle(CO2)", "  ask i4 = ideal(CO2)", False),
    ("p06", "  ask t4 = angle(CO2)", "  ask i4 = ideal(CO2)\n  prove same = eq(i4, t4)", True),
    ("p06", "  ask t4 = angle(CO2)", "  ask i4 = ideal(CO2)\n  ask i1 = ideal(CH4)\n  prove less = lt(i1, i4)", True),
    ("p06", "  ask t4 = angle(CO2)", "  ask i4 = ideal(CO2)\n  check i4 == 180", True),
])
def test_rule6_follows_the_typed_arguments(pid, old, extra, clean, source, kernel, anchors):
    src = source(pid).replace(old + "\n", old + "\n" + extra + "\n")
    line = src[: src.index(extra)].count("\n") + 1
    got = found(src, kernel(pid), anchors(pid))
    assert got == ([] if clean else [(line, 6)])


def test_individuals_species_and_elements_are_not_asks(source, kernel, anchors):
    """The automatic facts need no ``ask`` and are not subject to rule 6."""
    src = ("lesson x t\nuse D1\nfig M mol3d\n  mol CH4\n  mol NH3\n  mol H2O\n  mol CO2\n"
           "stanza b1 t\n> {=M.NH3}里的{=M.N}，@1写下来。\n@1 jot derive := ${=M.NH3}$ 与 ${=M.N}$\nqa _fallback\n> 兜底\n")
    out = compile_detailed(src, kernel("p06"), anchors("p06"))
    utt = out.lesson.stanzas[0].utts[0]
    assert out.diags == [] and utt.say == "氨里的氮，写下来。"
    assert [r.model_dump() for r in utt.ops[0].runs] == [
        {"t": "math", "s": "\\ce{NH3}"}, {"t": "text", "s": " 与 "}, {"t": "math", "s": "\\ce{N}"}]

    src = ("lesson x t\nuse D1\nfig G pedigree\n  ind I1 male normal\n"
           "stanza b1 t\n> 看{=G.III1}。\nqa _fallback\n> 兜底\n")
    out = compile_detailed(src, kernel("p05"), anchors("p05"))
    assert out.diags == [] and out.lesson.stanzas[0].utts[0].say == "看三代一号。"


# ---------------------------------------------------------------- presentation layer: entities


def ents_of(src: str, old: str, new: str, stub, index, uid: str) -> list[list[str]]:
    assert src.count(old) == 1, old
    lesson = compile(src.replace(old, new), stub, index)
    utt = next(u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts if u.id == uid)
    return [op.ents for op in utt.ops if op.k in ("fig.show", "fig.pulse", "fig.meas")]


def test_pedigree_entities(source, kernel, anchors):
    new = "@0 show G.chart G.legend G.gen(1) G.gen(03) G.I1 G.III1 G.pair(I1,I2) G.kids(II2,II3) G.ring(III1)\n@0 pulse G.gen(2) G.ring(II2)"
    got = ents_of(source("p05"), "@0 show G.gen(1)", new, kernel("p05"), anchors("p05"), "b2.u1")
    assert got == [["chart", "legend", "gen(1)", "gen(3)", "I1", "III1", "pair(I1,I2)", "kids(II2,II3)", "ring(III1)"],
                   ["gen(2)", "ring(II2)"], ["legend"]]


def test_a_couple_is_written_in_the_order_of_the_chart(source, kernel, anchors):
    """``pair(乙,甲)`` and ``pair(甲,乙)`` are the same line; the lesson names it as ``fig.unions`` does."""
    new = "@0 show G.pair(I2,I1) G.kids(II3,II2)\n@0 pulse G.kids(I2,I1)"
    got = ents_of(source("p05"), "@0 show G.gen(1)", new, kernel("p05"), anchors("p05"), "b2.u1")
    assert got[:2] == [["pair(I1,I2)", "kids(II2,II3)"], ["kids(I1,I2)"]]


@pytest.mark.parametrize("ent", [
    "G.gen(0)", "G.gen(4)", "G.gen(I)", "G.gen(1,2)", "G.gen",  # three generations, counted from 1
    "G.IV1", "G.I3", "G.I1(I2)",  # nobody of that name
    "G.pair(I1,II1)", "G.pair(I1)", "G.pair(I1,I2,II1)", "G.pair(I1,I9)", "G.pair",  # not a couple of the chart
    "G.kids(I1,II3)", "G.kids(II1,II2)", "G.kids",
    "G.ring(IV1)", "G.ring(I1,I2)", "G.ring", "G.ring(1)",
    "G.chart(1)", "G.legend(I1)", "G.q.L1",
    "G.g1", "G.m1", "G.t",  # a fact, a proof, a table: none of them is drawn with show
    "G.body", "G.AB", "G.face(A,B,C)", "G.axes", "G.eqn", "G.mol(CH4)",  # entities of other kinds
])
def test_pedigree_non_entities(ent, source, kernel, anchors, mutate):
    src, line = mutate(source("p05"), "@0 show G.gen(1)", f"@0 show {ent}")
    assert found(src, kernel("p05"), anchors("p05")) == [(line, 1)]


def test_a_couple_without_children_has_no_descent_line(source, kernel, anchors):
    def childless(data: dict) -> None:
        for k, sex in ((4, "male"), (5, "female")):
            data["fig"]["inds"].insert(k + 1, {"id": f"II{k}", "gen": 2, "num": k, "sex": sex, "pheno": "normal",
                                               "x": float(k - 1), "tex": f"\\mathrm{{II}}\\text{{-}}{k}"})
        data["fig"]["unions"].append({"a": "II4", "b": "II5", "kids": []})

    src = source("p05").replace("@0 show G.gen(1)", "@0 show G.pair(II5,II4) G.II5")
    lesson = compile(src, kernel("p05", childless), anchors("p05"))
    assert lesson.stanzas[1].utts[0].ops[0].ents == ["pair(II4,II5)", "II5"]
    src = source("p05").replace("@0 show G.gen(1)", "@0 show G.kids(II4,II5)")
    assert found(src, kernel("p05", childless), anchors("p05")) == [(src[: src.index("@0 show G.kids(II4")].count("\n") + 1, 1)]


def test_mol3d_entities(source, kernel, anchors):
    new = ("@1 show M.mol(CH4) M.mol(CO2) M.lp(NH3) M.lp(H2O) M.ang(CO2) M.cage(H2O) M.cage(CO2) M.shape(NH3)\n"
           "@1 pulse M.ang(NH3) M.shape(CO2) M.lp(H2O)")
    got = ents_of(source("p06"), "@1 show M.mol(CH4)\n> 孤电子对数", new + "\n> 孤电子对数", kernel("p06"), anchors("p06"), "b2.u2")
    assert got == [["mol(CH4)", "mol(CO2)", "lp(NH3)", "lp(H2O)", "ang(CO2)", "cage(H2O)", "cage(CO2)", "shape(NH3)"],
                   ["ang(NH3)", "shape(CO2)", "lp(H2O)"]]


@pytest.mark.parametrize("ent", [
    "M.mol(SO2)", "M.ang(NH4_p)", "M.cage(C)", "M.shape(H)", "M.mol(1)",  # not a molecule of the figure
    "M.lp(CH4)", "M.lp(CO2)",  # no lone pairs on the central atom
    "M.mol", "M.mol(CH4,NH3)", "M.ang(H,C,H)",  # one molecule id in the brackets
    "M.CH4", "M.C", "M.H2O",  # a molecule is shown as mol(…), an element is not drawn at all
    "M.x1", "M.s1",  # a fact, a proof
    "M.bond(CH4)", "M.atom(C)", "M.chart", "M.eqn", "M.coef(CH4)", "M.face(A,B,C)", "M.body", "M.q.L1",
])
def test_mol3d_non_entities(ent, source, kernel, anchors):
    src = source("p06").replace("@1 show M.mol(CH4)\n> 孤电子对数", f"@1 show {ent}\n> 孤电子对数")
    line = src[: src.index(f"@1 show {ent}\n")].count("\n") + 1
    assert found(src, kernel("p06"), anchors("p06")) == [(line, 1)]


def test_entities_follow_the_kernel_figure(source, kernel, anchors):
    """The compiler looks entities up in what the kernel returned, not in the script."""
    def shorter(data: dict) -> None:
        data["fig"]["gens"].pop()

    src = source("p05").replace("@0 show G.gen(1)", "@0 show G.gen(3)")
    assert (src[: src.index("@0 show G.gen(3)")].count("\n") + 1, 1) in found(src, kernel("p05", shorter), anchors("p05"))

    def no_lobes(data: dict) -> None:
        next(m for m in data["fig"]["mols"] if m["id"] == "NH3")["lobes"] = []

    errs = found(source("p06"), kernel("p06", no_lobes), anchors("p06"))
    assert errs and all(rule == 1 for _, rule in errs)
    lines = source("p06").splitlines()
    assert all("M.lp(NH3)" in lines[line - 1] for line, _ in errs)


# ---------------------------------------------------------------- presentation layer: verbs


def test_meas_goes_under_individuals(source, kernel, anchors, mutate):
    lesson = compile(source("p05"), kernel("p05"), anchors("p05"))
    op = next(op for u in lesson.stanzas[2].utts for op in u.ops if op.k == "fig.meas" and op.ents == ["II3"])
    assert op.tex == "Aa"
    # FIX3 §5: the value must be a fact about that very individual, from a slot
    for bad in ("@1 meas G.II3 G.I1 = {=G.g23}",  # Ⅱ-3's genotype is not a tag for Ⅰ-1
                "@1 meas G.II3 = {=G.g21}",  # aa (Ⅱ-1's) under Ⅱ-3
                "@1 meas G.II3 = {=G.sn}",  # a share of the cross table is nobody's
                "@1 meas G.II3 = {=G.pk}",  # the child's probability
                "@1 meas G.II3 = {=G.II3}",  # a name is not a value
                "@1 meas G.II3 = Aa"):  # by hand
        src, line = mutate(source("p05"), "@1 meas G.II3 = {=G.g23}", bad)
        assert found(src, kernel("p05"), anchors("p05")) == [(line, 1)], bad
    src, line = mutate(source("p05"), "@1 meas G.III1 = {=G.pk}", "@1 meas G.III1 = {=G.pcn}")  # cond(III1, …) is hers too
    assert found(src, kernel("p05"), anchors("p05")) == []
    for ent in ("G.chart", "G.legend", "G.gen(2)", "G.ring(II3)", "G.kids(II2,II3)"):  # drawn, but no place for a tag
        src, line = mutate(source("p05"), "@1 meas G.II3 = {=G.g23}", f"@1 meas {ent} = {{=G.g23}}")
        assert found(src, kernel("p05"), anchors("p05")) == [(line, None)], ent
    src, line = mutate(source("p05"), "@1 meas G.II3 = {=G.g23}", "@1 meas G.II9 = {=G.g23}")
    assert found(src, kernel("p05"), anchors("p05")) == [(line, 1)]  # nobody of that name: rule 1, said once


def test_meas_goes_beside_angle_arcs(source, kernel, anchors):
    old = "@2 meas M.ang(NH3) = {=M.t2}"
    for ent in ("M.mol(NH3)", "M.lp(NH3)", "M.cage(NH3)", "M.shape(NH3)"):
        src = source("p06").replace(old, f"@2 meas {ent} = {{=M.t2}}")
        line = src[: src.index(f"@2 meas {ent}")].count("\n") + 1
        assert found(src, kernel("p06"), anchors("p06")) == [(line, None)], ent
    src = source("p06").replace(old, "@2 meas M.ang(SO2) = {=M.t2}")
    assert found(src, kernel("p06"), anchors("p06")) == [(src[: src.index("@2 meas M.ang(SO2)")].count("\n") + 1, 1)]
    # FIX3 §5: beside an arc only the bond angle of that molecule, from a slot
    line = source("p06")[: source("p06").index(old)].count("\n") + 1
    for bad, rules in (("@2 meas M.ang(NH3) = 107^\\circ", [1]),  # by hand, even a value the problem states
                       ("@2 meas M.ang(NH3) = 106^\\circ", [1, 2]),  # and one it does not
                       ("@2 meas M.ang(NH3) = {=M.t3}", [1]),  # water's 105° on ammonia
                       ("@2 meas M.ang(NH3) = {=M.x1}", [1]),  # a count on an arc
                       ("@2 meas M.ang(NH3) = {=M.NH3}", [1])):
        src = source("p06").replace(old, bad)
        assert sorted(found(src, kernel("p06"), anchors("p06"))) == [(line, r) for r in rules], bad
    src = source("p06").replace("@2 meas M.ang(H2O) = {=M.t3}", "@2 meas M.ang(H2O) = {=M.t3m}")  # angle(H2O, measured)
    assert found(src, kernel("p06"), anchors("p06")) == []


@pytest.mark.parametrize("pid, old, action", [
    ("p05", "@0 show G.ring(II2)", "@0 view G spin=20"),  # a chart is flat
    ("p05", "@0 show G.ring(II2)", "@0 view G yaw=10 pitch=5"),
    ("p05", "@0 show G.ring(II2)", "@0 mark G.rt(I1,I2,II1)"),
    ("p05", "@0 show G.ring(II2)", "@0 mark G.eq(AB,CD)"),
    ("p06", "@1 view M spin=25 pitch=30", "@1 mark M.rt(H,C,H)"),
    ("p06", "@1 view M spin=25 pitch=30", "@1 mark M.ang(H,O,H)"),  # an arc is shown with show M.ang(H2O)
    ("p06", "@1 view M spin=25 pitch=30", "@1 grid M.t"),
    ("p06", "@1 view M spin=25 pitch=30", "@1 grid M.trend row=x col=1"),
    ("p06", "@1 view M spin=25 pitch=30", "@1 view M"),  # no option
    ("p06", "@1 view M spin=25 pitch=30", "@1 view M focus=q1"),  # an option of materials
    ("p06", "@1 view M spin=25 pitch=30", "@1 view M spin=fast"),
])
def test_verbs_a_kind_does_not_have(pid, old, action, source, kernel, anchors, mutate):
    src, line = mutate(source(pid), old, action)
    assert found(src, kernel(pid), anchors(pid)) == [(line, None)]


def test_view_turns_a_molecule_figure_but_not_in_a_qa_branch(source, kernel, anchors):
    src = source("p06").replace("@1 view M spin=25 pitch=30", "@1 view M yaw=-30 spin=15")
    lesson = bake(compile(src, kernel("p06"), anchors("p06")))
    op = next(op for sec in lesson.stanzas for u in sec.utts for op in u.ops if op.k == "fig.view")
    assert (op.fig, op.yaw, op.pitch, op.spin) == ("M", -30, None, 15) and 800 <= op.dur <= 2000

    lines = source("p06").splitlines()
    qa = next(i for i, ln in enumerate(lines) if ln.startswith("qa q1 "))
    at = next(i for i in range(qa, len(lines)) if lines[i].startswith("@0 "))
    lines.insert(at, "@0 view M spin=20")
    assert found("\n".join(lines) + "\n", kernel("p06"), anchors("p06")) == [(at + 1, None)]


def test_grid_on_a_cross_table(source, kernel, anchors, mutate):
    def cells(opts: str):
        src, _ = mutate(source("p05"), "@1 grid G.t row=g", f"@1 grid G.t{opts}")
        lesson = compile(src, kernel("p05"), anchors("p05"))
        return next(u for u in lesson.stanzas[3].utts if u.id == "b4.u1").ops[1].cells

    assert cells("") == [(r, c) for r in range(3) for c in range(3)]
    assert cells(" row=g") == [(0, 0), (0, 1), (0, 2)]
    assert cells(" row=r2 col=2") == [(2, 0), (2, 2)]
    assert cells(" col=1") == [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]
    assert cells(" col=1 to=2") == cells("")
    for opts, rule in ((" row=r3", 1), (" row=A", 1), (" col=3", 1), (" col=0", 1), (" to=2", 1), (" cell=1", None)):
        src, line = mutate(source("p05"), "@1 grid G.t row=g", f"@1 grid G.t{opts}")
        assert found(src, kernel("p05"), anchors("p05")) == [(line, rule)], opts
    for ref in ("G", "G.t(1)", "G.trend", "G.II2"):
        src, line = mutate(source("p05"), "@1 grid G.t row=g", f"@1 grid {ref}")
        assert found(src, kernel("p05"), anchors("p05")) == [(line, 1)], ref


def test_slots_of_the_new_fact_kinds(source, kernel, anchors, mutate):
    for pid, old, new, rule in (
        ("p05", "> {=G.II3}的基因型题目直接给了，@1是{=G.g23}。", "> {=G.II3}的基因型题目直接给了，@1是{=G.g23:deg}。", 1),  # a genotype has no degrees
        ("p05", "> {=G.II3}的基因型题目直接给了，@1是{=G.g23}。", "> {=G.II3:deg}的基因型题目直接给了，@1是{=G.g23}。", 1),
        ("p05", "> {=G.II3}的基因型题目直接给了，@1是{=G.g23}。", "> {=G.II3}的基因型题目直接给了，@1是{=G.m1}。", 1),  # m1 is a proof
        ("p05", "> {=G.II3}的基因型题目直接给了，@1是{=G.g23}。", "> {=G.II3}的基因型题目直接给了，@1是{?G.g23}。", 1),  # g23 is a fact
        ("p05", "@1 jot derive := $P={=G.p2}\\times{=G.s3}$", "@1 jot derive := $P={?G.m1}\\times{=G.s3}$", None),  # a sentence inside math
        ("p06", "@2 meas M.ang(NH3) = {=M.t2}", "@2 meas M.ang(NH3) = {?M.s2}", None),
        ("p06", "@2 meas M.ang(NH3) = {=M.t2}", "@2 meas M.ang(NH3) = {=M.h1:deg}", 1),  # nor has a hybridisation
    ):
        src, line = mutate(source(pid), old, new)
        assert (line, rule) in found(src, kernel(pid), anchors(pid)), new


def test_a_distribution_reads_as_a_sentence_and_writes_as_math(source, kernel, anchors):
    lesson = compile(source("p05"), kernel("p05"), anchors("p05"))
    utts = {u.id: u for sec in [*lesson.stanzas, *lesson.qas] for u in sec.utts}
    assert utts["b3.u1"].say == "用大 A 表示正常基因，小 a 表示致病基因。二代一号患病，基因型是小 a 小 a。"
    assert utts["b3.u1"].ops[0].tex == "aa"
    assert utts["b5.u3"].say == "两件事要同时发生，概率相乘：三分之二乘四分之一，等于六分之一。"
    assert [r.model_dump() for r in utts["b5.u3"].ops[0].runs] == [{"t": "math", "s": "P=\\dfrac{2}{3}\\times\\dfrac{1}{4}"}]
    assert [r.model_dump() for r in utts["b5.u3"].ops[1].runs] == [{"t": "math", "s": "=\\dfrac{1}{6}"}]  # one run, not two
    assert not any(ch.isdigit() for u in utts.values() for ch in u.say)


def test_a_refuted_shape_cannot_be_spoken(source, kernel, anchors):
    def refute(data: dict) -> None:
        data["proofs"]["s3"]["status"] = "refuted"
        data["proofs"]["o1"]["status"] = "unknown"

    src = source("p06")
    want = {(no, 3) for no, ln in enumerate(src.splitlines(), 1) if "{?M.s3}" in ln or "{?M.o1}" in ln}
    assert set(found(src, kernel("p06", refute), anchors("p06"))) == want and len(want) >= 2


def test_failed_check_is_an_error_or_a_warning(source, kernel, anchors):
    def off(data: dict) -> None:
        data["checks"]["t3"] = {"name": "t3", "expected": "104", "got": "105", "ok": False}

    src = source("p06")
    line = next(no for no, ln in enumerate(src.splitlines(), 1) if ln.startswith("  check t3"))
    assert found(src, kernel("p06", off), anchors("p06")) == [(line, 6)]
    lesson = compile(src, kernel("p06", off), anchors("p06"), strict_checks=False)
    assert any("check t3" in w for w in lesson.warnings)


# ---------------------------------------------------------------- several figures, kernel errors


class KindKernel:
    """Replays one golden kernel result per figure kind."""

    def __init__(self, results: dict[str, KernelResult]):
        self.results, self.scenes = results, []

    def evaluate(self, scene):
        self.scenes.append(scene)
        return self.results[scene.kind].model_copy(update={"name": scene.name})

    def holds(self, scene, rel):  # pragma: no cover - the new kinds have no relation marks
        raise AssertionError("holds must not be called")


def test_one_lesson_both_kinds(golden):
    src = ("lesson mix 两种图\n"
           "fig G pedigree\n  ind I1 male normal\n  ind I2 female normal\n  ind II1 female affected of=I1,I2\n"
           "  ind II2 male normal of=I1,I2\n  mode AR\n  let t = cross(Aa, Aa)\n  ask d22 = geno(II2)\n"
           "fig M mol3d\n  mol NH3\n  ask t2 = angle(NH3)\n  prove s2 = shape(NH3, pyramid)\n"
           "stanza b1 一起看\n"
           "> @1先画系谱图，{=G.II2}是{=G.d22}。@2再看{=M.NH3}，{?M.s2}，键角是{=M.t2}。\n"
           "@1 show G.chart\n@1 meas G.II2 = {=G.d22}\n@1 grid G.t row=r1\n"
           "@2 show M.mol(NH3) M.lp(NH3) M.ang(NH3)\n@2 meas M.ang(NH3) = {=M.t2}\n@2 view M spin=30\n"
           "qa _fallback\n> 兜底\n")
    stub = KindKernel({kind: KernelResult.model_validate(golden(f"{pid}.kernel.json"))
                       for pid, kind in (("p05", "pedigree"), ("p06", "mol3d"))})
    out = compile_detailed(src, stub)  # no problem text: the mol line gives the whitelist, nothing is written by hand
    assert out.diags == [] and [type(sc).__name__ for sc in stub.scenes] == ["PedScene", "MolScene"]
    lesson = bake(out.lesson)
    assert (lesson.figs["G"].kind, lesson.figs["M"].kind) == ("pedigree", "mol3d")
    utt = lesson.stanzas[0].utts[0]
    assert utt.say == ("先画系谱图，二代二号是三分之一的可能是大 A 大 A，三分之二的可能是大 A 小 a。"
                       "再看氨，氨分子是三角锥形，键角是一百零七度。")
    assert [(op.k, op.fig) for op in utt.ops] == [
        ("fig.show", "G"), ("fig.meas", "G"), ("fig.grid", "G"), ("fig.show", "M"), ("fig.meas", "M"), ("fig.view", "M")]
    assert utt.ops[0].dur > SHAPE_MS and utt.ops[3].dur >= SHAPE_MS  # chart and mol(…) are drawn stroke by stroke (v0.6 costs)
    assert utt.ops[4].tex == "107^\\circ"
    for bad, rule in (("G.mol(NH3)", 1), ("M.chart", 1), ("M.II2", 1), ("G.chart M.mol(NH3)", None)):  # each figure has its own entities
        errs = lint(src.replace("@1 show G.chart", f"@1 show {bad}"), stub)
        assert [(d.line, d.rule) for d in errs] == [(16, rule)], bad


def test_kernel_answering_with_another_kind(source, kernel, anchors):
    assert found(source("p05"), kernel("p06"), anchors("p05")) == [(7, None)]  # on the fig line, no cascade
    assert found(source("p06"), kernel("p05"), anchors("p06")) == [(7, None)]


def test_kernel_errors_keep_their_line(source, anchors):
    class Refusing:
        def evaluate(self, scene):
            err = ValueError("the chart fits AR and XR; state the mode")
            err.line = scene.asks[0].line
            raise err

        def holds(self, scene, rel):  # pragma: no cover
            return None

    src = source("p05")
    line = next(no for no, ln in enumerate(src.splitlines(), 1) if ln.startswith("  ask g1"))
    diags = [d for d in lint(src, Refusing(), anchors("p05")) if d.severity == "error"]
    assert [(d.line, d.rule) for d in diags] == [(line, None)] and "AR and XR" in diags[0].msg


# ---------------------------------------------------------------- bake


@pytest.mark.parametrize("ent, slow", [
    ("chart", True), ("gen(1)", True), ("gen(3)", True), ("mol(CH4)", True), ("mol(NH4_p)", True), ("cage(H2O)", True),
    ("legend", False), ("I1", False), ("III1", False), ("ring(II2)", False), ("pair(I1,I2)", False), ("kids(I1,I2)", False),
    ("ang(CH4)", False), ("lp(NH3)", False), ("shape(CO2)", False),
    # v0.1 / v0.2 are as they were
    ("f", True), ("g1", True), ("arc(f,1)", True), ("eqn", True), ("bridge(Mn)", True), ("wire", True),
    ("A", False), ("A1", False), ("AB", False), ("face(A,B,C)", False), ("ang(A,B,C)", False), ("body", False), ("axes", False),
    ("coefs", False), ("KMnO4", False), ("zone(f,1)", False),
])
def test_which_entities_are_drawn_stroke_by_stroke(ent, slow):
    assert bool(SLOW_ENT.fullmatch(ent)) is slow


def utt(ops: list[dict], say: str = "这一句话足够长，长到每个动作都能用满它的时间上限，后面还有很多很多很多很多字。") -> Utt:
    base = {"at": 0, "t": 0, "dur": 0}
    return Utt.model_validate({"id": "b1.u1", "say": say, "audio": None, "dur": 0, "timing": "interp", "times": [],
                               "ops": [{"id": f"b1.u1.{i}", **base, **op} for i, op in enumerate(ops, 1)]})


def test_slow_entities_get_more_time():
    long = bake_utt(utt([{"k": "fig.show", "fig": "G", "ents": ["I1", "chart"]}, {"k": "fig.show", "fig": "G", "ents": ["legend", "II2"]},
                         {"k": "fig.show", "fig": "M", "ents": ["mol(CH4)", "lp(NH3)"]}, {"k": "fig.pulse", "fig": "M", "ents": ["mol(CH4)"]},
                         {"k": "fig.meas", "fig": "M", "ents": ["ang(CH4)"], "tex": "109^\\circ28'"}]))
    # v0.6 (§5.2): pen shows cost by stroke length (the chart is longer than a symbol), one pen at a time; the pulse
    # and the measure (no pen) keep their BOUNDS
    assert [op.dur for op in long.ops] == [576, 800, 400, BOUNDS["fig.pulse"][1], BOUNDS["fig.meas"][1]]
    assert [op.t for op in long.ops] == [0, 576 + 80, 576 + 80 + 800 + 80, 0, 0]
    short = bake_utt(utt([{"k": "fig.show", "fig": "G", "ents": ["gen(2)"]}, {"k": "fig.show", "fig": "M", "ents": ["cage(CH4)"]},
                          {"k": "fig.show", "fig": "M", "ents": ["shape(CH4)"]}], say="嗯"))
    assert [op.dur for op in short.ops] == [400, 400, 400]  # the shape floor


# ---------------------------------------------------------------- with the real kernels


def real_kernel(module: str):
    """The real kernel (``module`` names the kernel module the caller exercises)."""
    import kernel

    importlib.import_module(f"kernel.{module}")
    return kernel.Kernel()


@pytest.mark.parametrize("pid, module", [("p05", "bio"), ("p06", "mol")])
def test_real_kernels_accept_the_fixture_scripts(pid, module, source, anchors):
    assert lint(source(pid), real_kernel(module), anchors(pid)) == []


@pytest.mark.parametrize("old, new, down", [
    ("  mol CO2", "  mol CO2\n  mol HCN", 1),  # not AXn: two kinds of atoms around the centre
    ("  mol CO2", "  mol CO2\n  mol NO2", 1),  # an odd number of electrons
    ("  ask t4 = angle(CO2)", "  ask t4 = angle(NH3, measured)", 0),  # no measured value in the reviewed table
    ("  ask t2 = angle(NH3)", "  ask t2 = ideal(NH3)\n  ask t5 = angle(NH3, measured)", 1),
])
def test_what_the_compiler_leaves_to_the_molecule_kernel(old, new, down, source, anchors, mutate):
    """Chemistry passes rule 1 and comes back as a diagnostic on the statement's own line."""
    real = real_kernel("mol")
    src, line = mutate(source("p06"), old, new)
    errs = [(d.line, d.rule) for d in lint(src, real, anchors("p06")) if d.severity == "error"]
    assert errs == [(line + down, None)], errs


def test_ion_ids_reach_the_molecule_kernel():
    """The ids the compiler derives from ``mol`` lines are the ids the kernel answers with."""
    real = real_kernel("mol")
    src = ("lesson ion 离子的空间结构\nfig M mol3d\n  mol NH4^+\n  mol SO4^2-\n  mol H3O^+\n"
           "  ask n = pairs(NH4_p)\n  ask h = hybrid(SO4_2m)\n  ask e = lone(H3O_p)\n  prove s = shape(NH4_p, tetra)\n"
           "  prove p = shape(H3O_p, pyramid)\n"
           "stanza b1 看离子\n> @1{=M.NH4_p}的价层电子对数是{=M.n}，{?M.s}。@2{=M.SO4_2m}是{=M.h} 杂化，{=M.H3O_p}有{=M.e}对孤电子对，{?M.p}。\n"
           "@1 show M.mol(NH4_p) M.cage(NH4_p) M.shape(NH4_p)\n@2 show M.mol(SO4_2m) M.mol(H3O_p) M.lp(H3O_p) M.ang(H3O_p)\n"
           "qa _fallback\n> 兜底\n")
    out = compile_detailed(src, real)
    assert out.diags == []
    assert [m.id for m in out.lesson.figs["M"].mols] == ["NH4_p", "SO4_2m", "H3O_p"]
    utt = out.lesson.stanzas[0].utts[0]
    assert utt.say.startswith("铵根离子的价层电子对数是四，铵根离子是正四面体形。")
    assert [op.ents for op in utt.ops] == [["mol(NH4_p)", "cage(NH4_p)", "shape(NH4_p)"],
                                           ["mol(SO4_2m)", "mol(H3O_p)", "lp(H3O_p)", "ang(H3O_p)"]]
    errs = lint(src.replace("M.lp(H3O_p)", "M.lp(SO4_2m)"), real)  # sulfate has no lone pair on sulfur
    assert [(d.line, d.rule) for d in errs] == [(14, 1)]


@pytest.mark.parametrize("old, new, at", [
    ("  mode AR", "  mode XR", "  mode XR"),  # an affected daughter of a normal father: the chart rules XR out
    ("  ind II3  female  normal    geno=Aa", "  ind II3  female  normal    geno=XAXa", "  ind II3"),  # not a genotype under AR
    ("  ind II3  female  normal    geno=Aa", "  ind II3  female  normal", "  ask g23"),  # her genotype is no longer determined
])
def test_what_the_compiler_leaves_to_the_pedigree_kernel(old, new, at, source, anchors, mutate):
    """Genetics passes rule 1 and comes back on the line the kernel names (docs/V03-ARCH.md §4.1)."""
    real = real_kernel("bio")
    src, _ = mutate(source("p05"), old, new)
    line = next(no for no, ln in enumerate(src.splitlines(), 1) if ln.startswith(at))
    errs = [(d.line, d.rule) for d in lint(src, real, anchors("p05")) if d.severity == "error"]
    assert errs and errs[0] == (line, None), errs


def test_another_chart_through_the_pedigree_kernel():
    """A chart that is not the fixture: X-linked recessive, letters B b, a childless couple."""
    real = real_kernel("bio")
    src = ("lesson xr 伴性遗传\nfig G pedigree\n  gene B b\n"
           "  ind I1  male   normal\n  ind I2  female normal\n"
           "  ind II1 male   affected of=I1,I2\n  ind II2 female normal   of=I1,I2\n  ind II3 male   normal\n"
           "  mate II2 II3\n  mode XR\n"
           "  ask gm = geno(I2)\n  ask pc = prob(II2, carrier)\n  prove c = genotype(I2, XBXb)\n"
           "stanza b1 看图\n> @1{=G.II1}患病，他的母亲{=G.I2}@2是{=G.gm}，{?G.c}。{=G.II2}是携带者的概率是{=G.pc}。\n"
           "@1 show G.chart G.pair(II3,II2)\n@2 meas G.I2 = {=G.gm}\n"
           "qa _fallback\n> 兜底\n")
    out = compile_detailed(src, real)
    assert out.diags == []
    utt = out.lesson.stanzas[0].utts[0]
    assert "二分之一" in utt.say and utt.ops[1].tex == "X^{B}X^{b}"
    assert utt.ops[0].ents == ["chart", "pair(II2,II3)"]
    errs = lint(src.replace("G.pair(II3,II2)", "G.kids(II3,II2)"), real)  # the couple has no children on the chart
    assert [(d.line, d.rule) for d in errs] == [(16, 1)]
