"""Classic school pedigree problems for ``kernel.bio`` (builder kernel-bio, docs/handoff/V03-kernel-bio.md).

Every chart below is a textbook pattern. The expected modes, genotypes and probabilities were
worked out by hand with the school rules (无中生有为隐性, 女病父正非伴性, 交叉遗传, ⅓AA ⅔Aa …) and are
written next to the chart; the test then checks them three ways:

1. the kernel gives exactly the hand value;
2. an independent brute-force enumeration in this file (its own genetics, plain strings and
   ``Fraction``, no kernel code) gives the same value for every probability, with the school
   convention: what the whole chart makes certain counts, the odds come from a person's ancestors
   and their own phenotype only (``school``; ``brute`` conditions on the whole chart);
3. the set of modes the chart allows, read off the kernel's ``excluded()`` proofs, is the hand set.
"""

from __future__ import annotations

import re
from fractions import Fraction
from itertools import product

import pytest

from kernel import Kernel, KernelError

MODES = ("AD", "AR", "XD", "XR", "Y")
ROMAN = ["I", "II", "III", "IV", "V"]


# ---------------------------------------------------------------- scene builder


def _call(s: str) -> dict:
    fn, args = s.strip().rstrip(")").split("(")
    return {"fn": fn, "args": [a.strip() for a in args.split(",") if a.strip()], "kw": {}}


def ped(text: str, asks: list[str] = (), proves: list[str] = ()) -> dict:
    """A scene from ``ind`` / ``mate`` / ``mode`` lines (line numbers from 2) plus asks ``q0, q1 …``
    and proves ``r0, r1 …``."""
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
    for key, prefix, items in (("asks", "q", asks), ("proves", "r", proves)):
        for n, item in enumerate(items):
            no += 1
            scene[key].append({"name": f"{prefix}{n}", "expr": _call(item), "line": no})
    return scene


# ---------------------------------------------------------------- independent brute force


def _states(mode: str, sex: str) -> list[tuple[str, str]]:
    table = {"A": {"male": ["AA", "Aa", "aa"], "female": ["AA", "Aa", "aa"]},
             "X": {"male": ["XAY", "XaY"], "female": ["XAXA", "XAXa", "XaXa"]},
             "Y": {"male": ["Y+", "Y-"], "female": ["XX"]}}[mode[0]]
    return [(s, g) for s in (("male", "female") if sex == "unknown" else (sex,)) for g in table[s]]


def _gametes(mode: str, g: str) -> list[str]:
    if mode[0] == "A":
        return list(g)
    if mode[0] == "X":
        return [g[1], "Y"] if g.endswith("Y") else [g[1], g[3]]
    return ["x", g] if g.startswith("Y") else ["x", "x"]


def _child(mode: str, father: str, mother: str) -> dict[tuple[str, str], Fraction]:
    out: dict[tuple[str, str], Fraction] = {}
    for pa, pb in product(_gametes(mode, father), _gametes(mode, mother)):
        if mode[0] == "A":
            kids = [(sex, "".join(sorted((pa, pb))), Fraction(1, 8)) for sex in ("male", "female")]  # "A" sorts before "a"
        elif mode[0] == "X":
            kids = [("male", f"X{pb}Y", Fraction(1, 4))] if pa == "Y" else [("female", "X" + "X".join(sorted((pa, pb))), Fraction(1, 4))]
        else:
            kids = [("male", pa, Fraction(1, 4))] if pa.startswith("Y") else [("female", "XX", Fraction(1, 4))]
        for sex, g, p in kids:
            out[(sex, g)] = out.get((sex, g), Fraction(0)) + p
    assert sum(out.values()) == 1
    return out


def _sick(mode: str, g: str) -> bool:
    return {"AD": "A" in g, "AR": g == "aa", "XD": "A" in g, "XR": g in ("XaY", "XaXa"), "Y": g == "Y+"}[mode]


def _holds_allele(mode: str, g: str) -> bool:
    return {"AD": "A" in g, "AR": "a" in g, "XD": "A" in g, "XR": "a" in g, "Y": g == "Y+"}[mode]


def _test(mode: str, word: str):
    if word in ("affected", "normal"):
        return lambda s: _sick(mode, s[1]) == (word == "affected")
    if word in ("male", "female"):
        return lambda s: s[0] == word
    if word == "carrier":
        return lambda s: _holds_allele(mode, s[1]) and not _sick(mode, s[1])
    return lambda s: s[1] == word


def brute(scene: dict, mode: str, who: str, events: list[str], givens: list[str] = (), use_geno: bool = True) -> set[Fraction]:
    """P(events | givens, chart) about ``who`` under every founder combination the chart allows:
    all genotype assignments are enumerated. An empty set means the chart does not fit the mode."""
    inds = sorted(scene["inds"], key=lambda d: ROMAN.index(re.match(r"[IV]+", d["id"]).group()))
    sex = {d["id"]: d["sex"] for d in inds}

    def cands(d: dict) -> list[tuple[str, str]]:
        out = []
        for s in _states(mode, d["sex"]):
            if d["pheno"] != "unknown" and _sick(mode, s[1]) != (d["pheno"] == "affected"):
                continue
            if d["carrier"] is not None and _holds_allele(mode, s[1]) != d["carrier"]:
                continue
            if use_geno and d["geno"] is not None and d["geno"] != s[1]:
                continue
            out.append(s)
        return out

    founders = [d for d in inds if not d["parents"]]
    others = [d for d in inds if d["parents"]]
    ev = [_test(mode, w) for w in events]
    gv = [_test(mode, w) for w in givens]
    values: set[Fraction] = set()
    for combo in product(*(cands(d) for d in founders)):
        base = {d["id"]: s for d, s in zip(founders, combo)}
        total = num = den = Fraction(0)
        for rest in product(*(cands(d) for d in others)):
            a = {**base, **{d["id"]: s for d, s in zip(others, rest)}}
            w = Fraction(1)
            for d in others:
                pa, pb = sorted(d["parents"], key=lambda p: sex[p] != "male")  # father first
                w *= _child(mode, a[pa][1], a[pb][1]).get(a[d["id"]], 0)
                if not w:
                    break
            if not w:
                continue
            total += w
            if all(t(a[who]) for t in gv):
                den += w
                num += w if all(t(a[who]) for t in ev) else 0
        if total:
            assert den, "the condition has probability zero"
            values.add(num / den)
    return values


def school(scene: dict, mode: str, who: str, events: list[str], givens: list[str] = ()) -> set[Fraction]:
    """The same probability by the school convention: every person keeps only the states some
    assignment of the whole chart gives them; then only ``who`` and their ancestors are enumerated,
    one value per combination of the founders among them."""
    inds = sorted(scene["inds"], key=lambda d: ROMAN.index(re.match(r"[IV]+", d["id"]).group()))
    by, sex = {d["id"]: d for d in inds}, {d["id"]: d["sex"] for d in inds}
    possible = {d["id"]: {s for s in _states(mode, d["sex"]) if brute(scene, mode, d["id"], [s[1]]) - {0}} for d in inds}
    line, todo = {who}, [who]
    while todo:
        for q in by[todo.pop()]["parents"] or ():
            if q not in line:
                line.add(q)
                todo.append(q)
    founders = [i for i in by if i in line and not by[i]["parents"]]
    others = [i for i in by if i in line and by[i]["parents"]]
    ev = [_test(mode, w) for w in events]
    gv = [_test(mode, w) for w in givens]
    values: set[Fraction] = set()
    for combo in product(*(sorted(possible[i]) for i in founders)):
        base = dict(zip(founders, combo))
        num = den = Fraction(0)
        for rest in product(*(sorted(possible[i]) for i in others)):
            a = {**base, **dict(zip(others, rest))}
            w = Fraction(1)
            for i in others:
                pa, pb = sorted(by[i]["parents"], key=lambda q: sex[q] != "male")
                w *= _child(mode, a[pa][1], a[pb][1]).get(a[i], 0)
            if w and all(t(a[who]) for t in gv):
                den += w
                num += w if all(t(a[who]) for t in ev) else 0
        if den:
            values.add(num / den)
    return values


# ---------------------------------------------------------------- the cases

# name: (chart, modes the chart alone allows, {ask: hand value}, {prove: status})
CASES: dict[str, tuple[str, set[str], dict[str, str], dict[str, str]]] = {
    # 1. 无中生有 + 女病父正 → 常隐。患者的正常同胞是携带者的概率 ⅔。
    "ar_sibling_of_patient": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
""", {"AR"}, {"prob(II2, carrier)": "2/3", "prob(II2, AA)": "1/3", "geno(I1)": "Aa", "geno(I2)": "Aa", "geno(II1)": "aa",
              "geno(II2)": "AA:1/3,Aa:2/3"},
        {"recessive()": "proved", "autosomal()": "proved", "mode(AR)": "proved", "dominant()": "refuted", "xlinked()": "refuted"}),
    # 2. 双亲都是 Aa，再生一个孩子：患病 ¼，患病男孩 ⅛，正常孩子是携带者 ⅔。
    "ar_next_child": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 unknown unknown of=I1,I2
""", {"AR"}, {"prob(II2, affected)": "1/4", "prob(II2, affected, male)": "1/8", "cond(II2, Aa, normal)": "2/3",
              "prob(II2, carrier)": "1/2", "geno(II2)": "AA:1/4,Aa:1/2,aa:1/4", "prob(II2, female)": "1/2"}, {}),
    # 3. 两个家庭各有患者，两个正常同胞婚配：⅔ × ⅔ × ¼ = 1/9；正常孩子中携带者占 ½。
    "ar_two_siblings_marry": ("""
ind I1 male normal
ind I2 female normal
ind I3 male normal
ind I4 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal of=I3,I4
ind II4 male affected of=I3,I4
ind III1 unknown unknown of=II2,II3
""", {"AR"}, {"prob(III1, affected)": "1/9", "prob(III1, affected, male)": "1/18", "cond(III1, affected, male)": "1/9",
              "prob(III1, AA)": "4/9", "prob(III1, Aa)": "4/9", "cond(III1, Aa, normal)": "1/2", "prob(III1, normal)": "8/9"}, {}),
    # 4. 患者的正常同胞与患者婚配：⅔ × ½ = ⅓。
    "ar_sibling_marries_patient": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female affected
ind III1 unknown unknown of=II2,II3
""", {"AR"}, {"prob(III1, affected)": "1/3", "prob(III1, Aa)": "2/3", "prob(III1, AA)": "0", "geno(III1)": "Aa:2/3,aa:1/3",
              "geno(II3)": "aa"}, {}),
    # 5. (⅓AA ⅔Aa) × Aa 的正常孩子：AA 2/5、Aa 3/5；他与患者婚配，孩子患病 3/5 × ½ = 3/10。
    "ar_normal_child_of_carrier_cross": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal geno=Aa
ind III1 male normal of=II2,II3
ind III2 female affected
ind IV1 unknown unknown of=III1,III2
""", {"AR"}, {"geno(III1)": "AA:2/5,Aa:3/5", "prob(IV1, affected)": "3/10", "prob(IV1, affected, female)": "3/20"}, {}),
    # 6. 配偶不携带致病基因：Ⅲ-1 是 Aa 的概率 ⅔ × ½ = ⅓；他与患者婚配，孩子患病 ⅓ × ½ = ⅙。
    "ar_four_generations": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal carrier=no
ind III1 male normal of=II2,II3
ind III2 female affected
ind IV1 unknown unknown of=III1,III2
""", {"AR"}, {"geno(II3)": "AA", "geno(III1)": "AA:2/3,Aa:1/3", "prob(IV1, affected)": "1/6", "cond(IV1, affected, female)": "1/6",
              "prob(IV1, affected, female)": "1/12", "geno(II2)": "AA:1/3,Aa:2/3"}, {}),
    # 7. 配偶是纯合子：孩子不会患病，是携带者的概率 ⅓。
    "ar_spouse_without_the_allele": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal carrier=no
ind III1 unknown unknown of=II2,II3
""", {"AR"}, {"prob(III1, affected)": "0", "prob(III1, carrier)": "1/3", "geno(III1)": "AA:2/3,Aa:1/3"}, {}),
    # 8. 配偶携带致病基因（等于说她是 Aa）：⅔ × ¼ = ⅙。
    "ar_spouse_carries_the_allele": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal carrier=yes
ind III1 unknown unknown of=II2,II3
""", {"AR"}, {"geno(II3)": "Aa", "prob(III1, affected)": "1/6", "prob(III1, affected, male)": "1/12"}, {}),
    # 9. 无中生有，患者是儿子：常隐、伴 X 隐都行；「父亲携带致病基因」排除伴 X 隐。
    "ar_because_the_father_carries": ("""
ind I1 male normal carrier=yes
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
""", {"AR"}, {"prob(II2, carrier)": "2/3", "geno(I1)": "Aa"}, {"recessive()": "proved", "autosomal()": "proved", "excluded(XR)": "proved"}),
    # 10. 表兄妹婚配（近亲结婚）：两人各有 ⅓ 的可能是 Aa，孩子患病 ⅓ × ⅓ × ¼ = 1/36。
    "ar_cousins": ("""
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
""", {"AR"}, {"prob(III1, Aa)": "1/3", "prob(III2, Aa)": "1/3", "prob(IV1, affected)": "1/36", "prob(IV1, affected, male)": "1/72"}, {}),
    # 11. 父亲患病、再婚：两任妻子各生一个孩子。患病儿子的母亲一定是 Aa；正常女儿一定是 Aa。
    "ar_two_marriages": ("""
ind I1 female normal
ind I2 male affected
ind I3 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I2,I3
mode AR
""", {"AD", "AR", "XR", "Y"}, {"geno(I1)": "Aa", "geno(II2)": "Aa", "prob(II2, carrier)": "1"}, {"mode(AR)": "proved", "excluded(XD)": "proved"}),
    # 12. 红绿色盲：无中生有，弟弟患病，姐姐是携带者的概率 ½；她与患病男性婚配，孩子患病 ½ × ½ = ¼。
    "xr_sister_of_patient": ("""
ind I1 male normal
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
ind II3 male affected
ind III1 unknown unknown of=II3,II2
mode XR
""", {"AR", "XR"}, {"geno(I1)": "XAY", "geno(I2)": "XAXa", "geno(II2)": "XAXA:1/2,XAXa:1/2", "prob(III1, affected)": "1/4",
                    "prob(III1, affected, female)": "1/8", "cond(III1, affected, female)": "1/4", "prob(III1, affected, male)": "1/8",
                    "cond(III1, affected, male)": "1/4", "prob(III1, carrier)": "3/8"},
        {"recessive()": "proved", "autosomal()": "unknown", "xlinked()": "unknown", "mode(XR)": "proved", "mode(AR)": "refuted"}),
    # 13. 母病子必病：母亲患病，儿子一定患病，女儿一定是携带者。
    "xr_affected_mother": ("""
ind I1 male normal
ind I2 female affected
ind II1 male unknown of=I1,I2
ind II2 female unknown of=I1,I2
mode XR
""", {"AD", "AR", "XD", "XR"}, {"prob(II1, affected)": "1", "prob(II2, affected)": "0", "prob(II2, carrier)": "1",
                                "geno(II1)": "XaY", "geno(II2)": "XAXa"}, {}),
    # 14. 交叉遗传：父亲患病，正常的女儿一定是携带者；她与正常男性婚配，儿子患病 ½，孩子患病 ¼。
    "xr_affected_father": ("""
ind I1 male affected
ind I2 female normal
ind II1 female normal of=I1,I2
ind II2 male normal
ind III1 unknown unknown of=II2,II1
mode XR
""", {"AD", "AR", "XR", "Y"}, {"geno(II1)": "XAXa", "prob(III1, affected)": "1/4", "cond(III1, affected, male)": "1/2",
                               "cond(III1, affected, female)": "0", "prob(III1, carrier)": "1/4"}, {}),
    # 15. 父亲不携带致病基因 → 伴 X 隐。两代传递：Ⅱ-2 携带 ½，她的女儿 Ⅲ-1 携带 ¼，Ⅳ-1 患病 ¼ × ¼ = 1/16，男孩患病 ⅛。
    "xr_two_steps": ("""
ind I1 male normal carrier=no
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
ind II3 male normal
ind III1 female normal of=II3,II2
ind III2 male normal
ind IV1 unknown unknown of=III2,III1
""", {"XR"}, {"prob(II2, carrier)": "1/2", "prob(III1, carrier)": "1/4", "geno(III1)": "XAXA:3/4,XAXa:1/4",
              "prob(IV1, affected)": "1/16", "cond(IV1, affected, male)": "1/8", "prob(IV1, affected, female)": "0"},
        {"recessive()": "proved", "xlinked()": "proved", "mode(XR)": "proved", "autosomal()": "refuted"}),
    # 16. 已有一个正常儿子：照课本的算法，Ⅱ-2 是携带者仍是 ½（已生的孩子不改变它），下一个孩子患病
    #     ½ × ¼ = ⅛，是男孩时患病 ½ × ½ = ¼。用上全图的后验会是 ⅓、1/12、⅙（见 test_the_school_convention）。
    "xr_a_normal_son_keeps_the_risk": ("""
ind I1 male normal
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
ind II3 male normal
ind III1 male normal of=II3,II2
ind III2 unknown unknown of=II3,II2
mode XR
""", {"AR", "XR"}, {"prob(II2, carrier)": "1/2", "prob(III2, affected)": "1/8", "cond(III2, affected, male)": "1/4"}, {}),
    # 17. 外公患病，母亲不携带者不可能：外公 → 女儿（携带者）→ 外孙患病 ½。
    "xr_grandfather_to_grandson": ("""
ind I1 male affected
ind I2 female normal carrier=no
ind II1 female normal of=I1,I2
ind II2 male normal
ind III1 male unknown of=II2,II1
mode XR
""", {"AD", "AR", "XR", "Y"}, {"geno(I2)": "XAXA", "geno(II1)": "XAXa", "prob(III1, affected)": "1/2", "geno(III1)": "XAY:1/2,XaY:1/2"}, {}),
    # 18. 女病父必病：患病女儿 XaXa 与正常男性婚配，儿子全部患病，女儿全部正常（携带者）。
    "xr_affected_daughter": ("""
ind I1 male affected
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal
ind III1 unknown unknown of=II2,II1
mode XR
""", {"AD", "AR", "XD", "XR"}, {"geno(I2)": "XAXa", "geno(II1)": "XaXa", "cond(III1, affected, male)": "1",
                                "cond(III1, affected, female)": "0", "prob(III1, affected)": "1/2", "prob(III1, carrier)": "1/2"}, {}),
    # 19. 抗维生素 D 佝偻病：父亲患病、母亲正常，女儿全患病，儿子全正常。
    "xd_affected_father": ("""
ind I1 male affected
ind I2 female normal
ind II1 unknown unknown of=I1,I2
mode XD
""", {"AD", "AR", "XD", "XR", "Y"}, {"geno(I1)": "XAY", "geno(I2)": "XaXa", "prob(II1, affected)": "1/2", "cond(II1, affected, female)": "1",
                                     "cond(II1, affected, male)": "0", "prob(II1, affected, female)": "1/2"}, {}),
    # 20. 伴 X 显：父亲正常的女患者是杂合子，她的孩子不论男女患病 ½。
    "xd_heterozygous_mother": ("""
ind I1 male normal
ind I2 female affected
ind II1 female affected of=I1,I2
ind II2 male normal
ind III1 unknown unknown of=II2,II1
mode XD
""", {"AD", "AR", "XD"}, {"geno(II1)": "XAXa", "prob(III1, affected)": "1/2", "cond(III1, affected, male)": "1/2",
                          "cond(III1, affected, female)": "1/2"}, {"excluded(XR)": "proved", "excluded(Y)": "proved", "dominant()": "unknown"}),
    # 21. 有中生无 + 男病女正 → 常显。患者 ⅓AA、⅔Aa，与正常人婚配，孩子患病 ⅓ + ⅔ × ½ = ⅔。
    "ad_affected_parents_normal_daughter": ("""
ind I1 male affected
ind I2 female affected
ind II1 female normal of=I1,I2
ind II2 male affected of=I1,I2
ind II3 female normal
ind III1 unknown unknown of=II2,II3
""", {"AD"}, {"geno(I1)": "Aa", "geno(II2)": "AA:1/3,Aa:2/3", "geno(II3)": "aa", "prob(III1, affected)": "2/3", "prob(III1, normal)": "1/3",
              "geno(III1)": "Aa:2/3,aa:1/3"},
        {"dominant()": "proved", "autosomal()": "proved", "mode(AD)": "proved", "recessive()": "refuted"}),
    # 22. 常显：母亲正常的患者是 Aa，与正常人婚配，孩子患病 ½。
    "ad_heterozygous_patient": ("""
ind I1 male affected
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal
ind III1 unknown unknown of=II1,II2
mode AD
""", {"AD", "AR", "XR", "Y"}, {"geno(II1)": "Aa", "geno(I2)": "aa", "prob(III1, affected)": "1/2", "prob(III1, affected, male)": "1/4"}, {}),
    # 23. 常显：两个杂合患者婚配，孩子患病 ¾，患病孩子是纯合子的概率 ⅓。只看图：男病女（母）正、女病父正，两种伴 X 都排除。
    "ad_two_heterozygous_patients": ("""
ind I1 male affected
ind I2 female normal
ind I3 male normal
ind I4 female affected
ind II1 male affected of=I1,I2
ind II2 female affected of=I3,I4
ind III1 unknown unknown of=II1,II2
mode AD
""", {"AD", "AR"}, {"geno(II1)": "Aa", "geno(II2)": "Aa", "prob(III1, affected)": "3/4", "cond(III1, AA, affected)": "1/3",
                    "cond(III1, Aa, affected)": "2/3", "prob(III1, normal)": "1/4"},
        {"autosomal()": "proved", "dominant()": "unknown", "recessive()": "unknown", "mode(AD)": "proved"}),
    # 24. 伴 Y：父传子、子传孙，女性不患病。男孩一定患病，女孩一定正常。
    "y_father_to_son": ("""
ind I1 male affected
ind I2 female normal
ind II1 female normal of=I1,I2
ind II2 male affected of=I1,I2
ind II3 female normal
ind III1 unknown unknown of=II2,II3
mode Y
""", {"AD", "AR", "XR", "Y"}, {"prob(III1, affected)": "1/2", "prob(III1, affected, male)": "1/2", "cond(III1, affected, male)": "1",
                               "cond(III1, affected, female)": "0", "prob(III1, carrier)": "0"}, {"excluded(XD)": "proved", "mode(Y)": "proved"}),
    # 25. 母病子正 → 不是伴 X 隐；女性患病 → 不是伴 Y。其余三种都行，只看图定不下来。
    "chart_affected_mother_normal_son": ("""
ind I1 male normal
ind I2 female affected
ind II1 male normal of=I1,I2
ind II2 female affected of=I1,I2
""", {"AD", "AR", "XD"}, {}, {"excluded(XR)": "proved", "excluded(Y)": "proved", "autosomal()": "unknown", "recessive()": "unknown",
                              "dominant()": "unknown", "mode(AD)": "unknown"}),
    # 26. 有中生无，正常的是儿子：显性，但常显和伴 X 显分不开。
    "chart_dominant_with_a_normal_son": ("""
ind I1 male affected
ind I2 female affected
ind II1 male normal of=I1,I2
""", {"AD", "XD"}, {}, {"dominant()": "proved", "autosomal()": "unknown", "xlinked()": "unknown", "excluded(AR)": "proved"}),
    # 27. 无中生有，患者是儿子：隐性，但常隐和伴 X 隐分不开。
    "chart_recessive_with_an_affected_son": ("""
ind I1 male normal
ind I2 female normal
ind II1 male affected of=I1,I2
ind II2 female normal of=I1,I2
""", {"AR", "XR"}, {}, {"recessive()": "proved", "autosomal()": "unknown", "xlinked()": "unknown", "mode(XR)": "unknown", "excluded(AD)": "proved"}),
    # 28. 另一家的母亲基因型定不下来，但她正常的女儿（父亲患病）一定是 Aa：⅔ × ¼ = ⅙。
    "ar_open_founder_that_does_not_matter": ("""
ind I1 male normal
ind I2 female normal
ind I3 male affected
ind I4 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal of=I3,I4
ind III1 unknown unknown of=II2,II3
""", {"AR"}, {"geno(II3)": "Aa", "prob(III1, affected)": "1/6", "cond(III1, Aa, normal)": "3/5"}, {}),
    # 29. 已有一个正常孩子（母亲是患者）：照课本的算法，Ⅱ-2 是 Aa 仍是 ⅔，下一个孩子患病 ⅔ × ½ = ⅓。
    #     用上全图的后验会是 (⅔·½)/(⅓+⅔·½) = ½ 和 ¼（见 test_the_school_convention）。
    "ar_a_normal_child_keeps_the_risk": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female affected
ind III1 male normal of=II2,II3
ind III2 unknown unknown of=II2,II3
""", {"AR"}, {"geno(II2)": "AA:1/3,Aa:2/3", "prob(III2, affected)": "1/3", "geno(III1)": "Aa"}, {}),
    # 30. 配偶是携带者，已有两个正常孩子：Ⅱ-2 仍是 ⅔ Aa；Ⅲ-1 是携带者看双亲（⅗），不看正常的妹妹；
    #     下一个孩子患病 ⅔ × ¼ = ⅙。用上全图会是 9/17、10/17、9/68。
    "ar_normal_children_with_a_carrier_spouse": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female normal carrier=yes
ind III1 male normal of=II2,II3
ind III2 female normal of=II2,II3
ind III3 unknown unknown of=II2,II3
""", {"AR"}, {"prob(II2, carrier)": "2/3", "prob(III1, carrier)": "3/5", "prob(III3, affected)": "1/6",
              "geno(III3)": "AA:1/3,Aa:1/2,aa:1/6"}, {}),
    # 31. 有患病的孩子时仍然用上：正常的 Ⅱ-2 生过患病孩子，一定是 Aa（这是确定的，不是改概率），
    #     下一个孩子患病 ½。
    "ar_an_affected_child_still_decides": ("""
ind I1 male normal
ind I2 female normal
ind II1 female affected of=I1,I2
ind II2 male normal of=I1,I2
ind II3 female affected
ind III1 male affected of=II2,II3
ind III2 unknown unknown of=II2,II3
""", {"AR"}, {"geno(II2)": "Aa", "prob(III2, affected)": "1/2"}, {}),
}


def _solve(name: str):
    text, _, asks, proves = CASES[name]
    scene = ped(text, list(asks), list(proves) + [f"excluded({m})" for m in MODES])
    return scene, Kernel().evaluate(scene)


@pytest.mark.parametrize("name", CASES)
def test_hand_values(name):
    """The kernel gives the hand-derived genotypes, probabilities and verdicts."""
    _, _, asks, proves = CASES[name]
    _, r = _solve(name)
    assert {a: r.facts[f"q{n}"].exact for n, a in enumerate(asks)} == asks
    assert {p: r.proofs[f"r{n}"].status for n, p in enumerate(proves)} == proves
    assert r.warnings == []


@pytest.mark.parametrize("name", CASES)
def test_modes_the_chart_allows(name):
    """C read off ``excluded()``, against the hand set and against the brute-force enumeration
    (which leaves stated genotypes out, as the kernel does)."""
    text, want, asks, proves = CASES[name]
    scene, r = _solve(name)
    got = {m for n, m in enumerate(MODES, len(proves)) if r.proofs[f"r{n}"].status == "refuted"}
    assert got == want
    first = scene["inds"][0]["id"]
    assert {m for m in MODES if brute(scene, m, first, [], use_geno=False)} == want


@pytest.mark.parametrize("name", [n for n in CASES if CASES[n][2]])
def test_against_brute_force(name):
    """Every probability again by enumerating all genotype assignments."""
    text, fits, asks, _ = CASES[name]
    scene = ped(text)
    mode = scene["mode"]["mode"] if scene["mode"] else next(iter(fits))
    checked = 0
    for ask, want in asks.items():
        c = _call(ask)
        if c["fn"] == "prob":
            got = school(scene, mode, c["args"][0], c["args"][1:])
        elif c["fn"] == "cond":
            got = school(scene, mode, c["args"][0], c["args"][1:2], c["args"][2:])
        else:  # geno(): each listed genotype has the listed probability, and they add up to 1
            parts = [p.split(":") for p in want.split(",")] if ":" in want else [[want, "1"]]
            assert sum(Fraction(p) for _, p in parts) == 1
            for g, p in parts:
                assert school(scene, mode, c["args"][0], [g]) == {Fraction(p)}, (ask, g)
            checked += 1
            continue
        assert got == {Fraction(want)}, ask
        checked += 1
    assert checked == len(asks)


@pytest.mark.parametrize("name, who, event, full, kept", [
    ("ar_a_normal_child_keeps_the_risk", "II2", "carrier", "1/2", "2/3"),
    ("ar_a_normal_child_keeps_the_risk", "III2", "affected", "1/4", "1/3"),
    ("xr_a_normal_son_keeps_the_risk", "II2", "carrier", "1/3", "1/2"),
    ("xr_a_normal_son_keeps_the_risk", "III2", "affected", "1/12", "1/8"),
    ("ar_normal_children_with_a_carrier_spouse", "II2", "carrier", "9/17", "2/3"),
    ("ar_normal_children_with_a_carrier_spouse", "III1", "carrier", "10/17", "3/5"),
    ("ar_normal_children_with_a_carrier_spouse", "III3", "affected", "9/68", "1/6"),
])
def test_the_school_convention(name, who, event, full, kept):
    """Where conditioning on the whole chart and the school convention part, the kernel gives the
    school answer (the one in textbooks and 教辅): children, brothers and sisters already born only
    count when they make a genotype certain."""
    scene = ped(CASES[name][0])
    mode = scene["mode"]["mode"] if scene["mode"] else next(iter(CASES[name][1]))
    assert brute(scene, mode, who, [event]) == {Fraction(full)}
    assert school(scene, mode, who, [event]) == {Fraction(kept)}
    r = Kernel().evaluate(ped(CASES[name][0], [f"prob({who}, {event})"]))
    assert r.facts["q0"].exact == kept


def test_there_are_enough_cases():
    assert len(CASES) >= 25
    used = [ped(text)["mode"]["mode"] if ped(text)["mode"] else min(fits) for text, fits, asks, _ in CASES.values() if asks]
    assert set(used) == set(MODES)  # probabilities are computed under each of the five modes


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize("name, ask, line", [
    ("ar_two_marriages", "geno(I3)", 8),  # AA or Aa: nothing on the chart tells
    ("xr_affected_father", "geno(I2)", 8),  # XAXA or XAXa
    ("xd_heterozygous_mother", "geno(I2)", 8),
    ("ad_heterozygous_patient", "geno(I1)", 8),  # AA or Aa: his one child shown is affected either way
    ("ar_open_founder_that_does_not_matter", "geno(I4)", 10),
    ("ar_open_founder_that_does_not_matter", "prob(I4, carrier)", 10),
    ("chart_recessive_with_an_affected_son", "prob(II2, carrier)", 6),  # 2/3 or 1/2: the mode is not fixed
    ("chart_affected_mother_normal_son", "geno(I1)", 6),
    ("y_father_to_son", "geno(II2)", 9),  # no genotype notation for Y-linked inheritance
    ("y_father_to_son", "prob(III1, Aa)", 9),
])
def test_refuses_what_the_problem_does_not_determine(name, ask, line):
    text = CASES[name][0]
    with pytest.raises(KernelError) as e:
        Kernel().evaluate(ped(text, [ask]))
    assert e.value.line == line, str(e.value)


def test_an_open_founder_shows_up_as_two_values_in_the_brute_force():
    """The refusal is not the kernel being timid: the enumeration really gives two answers."""
    scene = ped(CASES["ar_open_founder_that_does_not_matter"][0])
    assert brute(scene, "AR", "I4", ["Aa"]) == {Fraction(0), Fraction(1)}
    assert brute(scene, "AR", "III1", ["affected"]) == {Fraction(1, 6)}
    spouse = ped(CASES["ar_spouse_carries_the_allele"][0].replace(" carrier=yes", ""))
    assert brute(spouse, "AR", "III1", ["affected"]) == {Fraction(0), Fraction(1, 6)}
    with pytest.raises(KernelError, match="depends on a genotype the problem does not give .*II3.*: it could be 0, 1/6"):
        Kernel().evaluate(ped(CASES["ar_spouse_carries_the_allele"][0].replace(" carrier=yes", ""), ["prob(III1, affected)"]))


def test_a_genotype_left_open_is_neither_proved_nor_refuted():
    text = CASES["ar_open_founder_that_does_not_matter"][0]
    r = Kernel().evaluate(ped(text, proves=["genotype(I4, Aa)", "genotype(I4, aa)", "genotype(II3, Aa)", "genotype(II2, Aa)"]))
    assert [r.proofs[f"r{n}"].status for n in range(4)] == ["unknown", "refuted", "proved", "unknown"]
    assert Kernel().holds(ped(text), _call("genotype(I4, Aa)")) is None
