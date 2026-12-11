"""Assemble the v0.3 golden fixtures (p05 pedigree, p06 molecular shapes) from
fixtures/scripts/p05.bs and p06.bs: ``fixtures/golden/p0x.scene.json``, ``.kernel.json`` and
``.lesson.json``.

    scripts/py python fixtures/tools/build_golden_v03.py            # write
    scripts/py python fixtures/tools/build_golden_v03.py --check    # exit 1 if a file is stale

Fixture tooling only, like ``build_golden_v02.py`` (whose script reader, timeline and output
format it reuses). It is NOT the kernel (``kernel/bio.py``, ``kernel/mol.py``) nor the compiler:
it is the independent reference those are held to. docs/V03-ARCH.md says which fields of the
output are normative.

The genetics is computed here with ``fractions.Fraction`` by brute force (every genotype
assignment of the pedigree is enumerated) and then checked three ways against the answer printed
in ``fixtures/problems/p05_bio_pedigree.md``: the closed form 2/3 × 1/4, the enumeration, and a
seeded simulation of the family. The electron-pair counts of p06 are computed from the school
formula and the geometry with exact SymPy coordinates, and checked against the answer of
``fixtures/problems/p06_mol_shape.md`` (every bond direction is a unit vector, every pair of them
makes the ideal angle of its shape, the tetrahedral angle is 109°28′ to the minute).
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import re
import sys
import unicodedata
from fractions import Fraction
from itertools import product
from pathlib import Path

import sympy as sp
from pydantic import TypeAdapter

import contracts as c

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("build_golden_v02", HERE / "build_golden_v02.py")
v02 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v02)
base = v02.base

ROOT, GOLDEN, SCRIPTS = base.ROOT, base.GOLDEN, base.SCRIPTS
zh_int, spaced = base.zh_int, v02.spaced

# What the problem files state as the answer; the reference computation must reproduce it.
EXPECT = {
    "p05": {"mode": "AR", "II2": {"AA": Fraction(1, 3), "Aa": Fraction(2, 3)}, "risk": Fraction(1, 6)},
    "p06": {"pairs": [4, 4, 4, 2], "lone": [0, 1, 2, 0], "hybrid": ["sp3", "sp3", "sp3", "sp"],
            "shape": ["正四面体形", "三角锥形", "V 形", "直线形"], "angle": ["109°28′", "107°", "105°", "180°"]},
}
PROBLEMS = {"p05": "d5", "p06": "d6"}


def frac_form(v: Fraction) -> dict:
    """exact / latex / spoken / float of an exact probability (the v0.1 scalar forms)."""
    return base.form(sp.Rational(v.numerator, v.denominator))


def count_form(n: int) -> dict:
    return v02.count_form(n)


# ================================================================ pedigree reference (Fractions)

ROMAN = ["I", "II", "III", "IV", "V"]
IND_ID = re.compile(r"(I|II|III|IV|V)([1-9]\d?)")
MODES = ("AD", "AR", "XD", "XR", "Y")
MODE_ZH = {"AD": "常染色体显性遗传", "AR": "常染色体隐性遗传", "XD": "伴 X 染色体显性遗传", "XR": "伴 X 染色体隐性遗传",
           "Y": "伴 Y 染色体遗传"}
HALF = Fraction(1, 2)


def parse_ped_scene(lines: list[tuple[int, str]]) -> dict:
    scene: dict = {}
    for no, raw in lines:
        s = raw.split(" #")[0].strip()
        head, _, rest = s.partition(" ")
        rest = rest.strip()
        if head == "fig":
            name, kind = rest.split()
            assert kind == "pedigree"
            scene = {"name": name, "kind": kind, "alleles": ["A", "a"], "inds": [], "mates": [], "mode": None,
                     "lets": [], "asks": [], "proves": [], "checks": []}
        elif head == "gene":
            dom, rec = rest.split()
            assert len(dom) == len(rec) == 1 and dom.isupper() and rec == dom.lower(), f"line {no}: gene A a"
            scene["alleles"] = [dom, rec]
        elif head == "ind":
            iid, sex, pheno, *opts = rest.split()
            assert IND_ID.fullmatch(iid), f"line {no}: individual id {iid!r}"
            kv = dict(o.split("=", 1) for o in opts)
            assert set(kv) <= {"of", "geno", "carrier"}, f"line {no}: {opts}"
            scene["inds"].append({"id": iid, "sex": sex, "pheno": pheno, "parents": kv["of"].split(",") if "of" in kv else None,
                                  "geno": kv.get("geno"), "carrier": {"yes": True, "no": False, None: None}[kv.get("carrier")],
                                  "line": no})
        elif head == "mate":
            a, b = rest.split()
            scene["mates"].append({"a": a, "b": b, "line": no})
        elif head == "mode":
            scene["mode"] = {"mode": rest, "line": no}
        elif head in ("let", "ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            scene[head + "s"].append({"name": name, "expr": v02.term(expr), "line": no})
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            scene["checks"].append({"name": name, "expr": v02.norm_scalar(expr), "line": no})
        else:
            raise ValueError(f"line {no}: unknown pedigree statement {s!r}")
    return TypeAdapter(c.AnyScene).validate_python(scene).model_dump(mode="json")


class Genetics:
    """One gene with two alleles under one inheritance mode. A state is ``(sex, genotype)``;
    a genotype is a pair of chromosome tokens, the dominant allele first:

    autosomal  ("A","A") ("A","a") ("a","a")                  for either sex
    X-linked   ("XA","XA") ("XA","Xa") ("Xa","Xa") female;    ("XA","Y") ("Xa","Y") male
    Y-linked   ("X","X") female;                              ("X","Y+") ("X","Y-") male, Y+ carries the trait

    In the dominant modes the disease allele is the dominant letter, in the recessive modes the
    recessive one (school convention)."""

    def __init__(self, mode: str, dom: str = "A", rec: str = "a"):
        self.mode, self.dom, self.rec = mode, dom, rec

    def genotypes(self, sex: str) -> list[tuple[str, str]]:
        D, r = self.dom, self.rec
        if self.mode in ("AD", "AR"):
            return [(D, D), (D, r), (r, r)]
        if self.mode in ("XD", "XR"):
            return [("X" + D, "X" + D), ("X" + D, "X" + r), ("X" + r, "X" + r)] if sex == "female" else [("X" + D, "Y"), ("X" + r, "Y")]
        return [("X", "X")] if sex == "female" else [("X", "Y+"), ("X", "Y-")]

    def states(self, sex: str) -> list[tuple[str, tuple[str, str]]]:
        sexes = ["male", "female"] if sex == "unknown" else [sex]
        return [(s, g) for s in sexes for g in self.genotypes(s)]

    def disease_count(self, g: tuple[str, str]) -> int:
        """How many copies of the disease allele the genotype has."""
        if self.mode == "Y":
            return g.count("Y+")
        letter = self.dom if self.mode in ("AD", "XD") else self.rec
        return sum(tok.lstrip("X") == letter for tok in g if tok != "Y")

    def affected(self, state) -> bool:
        sex, g = state
        n = self.disease_count(g)
        if self.mode in ("AD", "XD", "Y"):
            return n >= 1
        return n == 2 if (self.mode == "AR" or sex == "female") else n == 1  # a male has one X

    def carrier(self, state) -> bool:
        """Carries the disease allele without being affected (携带者)."""
        return self.disease_count(state[1]) >= 1 and not self.affected(state)

    def order(self, g: tuple[str, str]) -> tuple[str, str]:
        key = lambda tok: (tok == "Y" or tok.startswith("Y"), tok.lstrip("X") == self.rec)  # noqa: E731
        return tuple(sorted(g, key=key))  # type: ignore[return-value]

    def offspring(self, father, mother) -> dict:
        """(sex, genotype) -> probability for one child of the two states."""
        out: dict = {}
        for pa, pb in product(father[1], mother[1]):
            if self.mode in ("AD", "AR"):
                kids = [("male", self.order((pa, pb)), Fraction(1, 8)), ("female", self.order((pa, pb)), Fraction(1, 8))]
            else:  # the father's gamete decides the sex
                sex = "male" if pa.startswith("Y") else "female"
                kids = [(sex, self.order((pb, pa)) if sex == "male" else self.order((pa, pb)), Fraction(1, 4))]
            for sex, g, p in kids:
                out[(sex, g)] = out.get((sex, g), 0) + p
        assert sum(out.values()) == 1
        return out

    # ---- notation
    def literal(self, g: tuple[str, str]) -> str:
        return "".join(g)

    def read_literal(self, text: str) -> tuple[str, str] | None:
        """``Aa`` / ``XAXa`` / ``XaY`` as a genotype of this mode, else None."""
        for sex in ("male", "female"):
            for g in self.genotypes(sex):
                if self.mode != "Y" and self.literal(g) == text:
                    return g
        return None

    def tex(self, g: tuple[str, str]) -> str:
        return "".join(tok if not tok.startswith("X") or tok == "X" else f"X^{{{tok[1:]}}}" for tok in g)

    def spoken(self, g: tuple[str, str]) -> str:
        def allele(letter: str) -> str:
            return ("大 " if letter == self.dom else "小 ") + letter
        words = [tok if tok in ("X", "Y") else ("X " + allele(tok[1:]) if tok.startswith("X") else allele(tok)) for tok in g]
        return " ".join(words)


class Pedigree:
    """The individuals of a scene and exact inference on them."""

    def __init__(self, scene: dict):
        self.scene = scene
        self.inds = {d["id"]: dict(d) for d in scene["inds"]}  # copies: the scene itself is written out as it was read
        assert len(self.inds) == len(scene["inds"]), "an individual is declared twice"
        self.dom, self.rec = scene["alleles"]
        for d in self.inds.values():
            m = IND_ID.fullmatch(d["id"])
            d["gen"], d["num"] = ROMAN.index(m.group(1)) + 1, int(m.group(2))
            if d["parents"]:
                pa = [self.inds[p] for p in d["parents"]]
                assert sorted(p["sex"] for p in pa) == ["female", "male"], f"line {d['line']}: parents must be a man and a woman"
                d["father"] = next(p["id"] for p in pa if p["sex"] == "male")
                d["mother"] = next(p["id"] for p in pa if p["sex"] == "female")
        self.order = sorted(self.inds, key=lambda i: (self.inds[i]["gen"], self.inds[i]["num"]))
        for d in self.inds.values():
            if d["parents"]:
                assert all(self.inds[p]["gen"] < d["gen"] for p in d["parents"]), f"line {d['line']}: a child is below its parents"

    # ---- evidence
    def allowed(self, gen: Genetics, iid: str, state, use_geno: bool = True) -> bool:
        d = self.inds[iid]
        if d["sex"] != "unknown" and state[0] != d["sex"]:
            return False
        if d["pheno"] != "unknown" and gen.affected(state) != (d["pheno"] == "affected"):
            return False
        if d["carrier"] is not None and (gen.disease_count(state[1]) >= 1) != d["carrier"]:
            return False
        if use_geno and d["geno"] is not None and gen.read_literal(d["geno"]) != state[1]:
            return False
        return True

    def worlds(self, gen: Genetics, use_geno: bool = True):
        """For every assignment of the founders that the evidence allows: the weighted genotype
        assignments of everybody else, ``[(assignment, probability given the founders)]``."""
        founders = [i for i in self.order if not self.inds[i]["parents"]]
        others = [i for i in self.order if self.inds[i]["parents"]]
        cands = [[s for s in gen.states(self.inds[f]["sex"]) if self.allowed(gen, f, s, use_geno)] for f in founders]
        out = []
        for combo in product(*cands):
            ws = [(dict(zip(founders, combo)), Fraction(1))]
            for o in others:
                d, nxt = self.inds[o], []
                for a, p in ws:
                    for st, q in gen.offspring(a[d["father"]], a[d["mother"]]).items():
                        if d["sex"] != "unknown":
                            if st[0] != d["sex"]:
                                continue
                            q = q / HALF  # given the child's sex
                        if self.allowed(gen, o, st, use_geno):
                            nxt.append(({**a, o: st}, p * q))
                ws = nxt
            if ws:
                out.append(ws)
        return out

    def consistent(self, mode: str, use_geno: bool = False) -> bool:
        return bool(self.worlds(Genetics(mode, self.dom, self.rec), use_geno))

    def chart_modes(self) -> list[str]:
        """Modes the chart allows: phenotypes and carrier statements only. A stated genotype is
        left out here, its notation would beg the question."""
        return [m for m in MODES if self.consistent(m)]

    def posterior(self, gen: Genetics, event, given=lambda a: True) -> Fraction:
        """P(event | given, evidence). The founders the evidence leaves open are hypotheses of
        unknown weight: the value must be the same under each of them, else it is not determined."""
        values = set()
        for ws in self.worlds(gen):
            den = sum(p for a, p in ws if given(a))
            assert den > 0, "the condition has probability zero"
            values.add(sum(p for a, p in ws if given(a) and event(a)) / den)
        assert len(values) == 1, f"the answer depends on a founder's genotype the problem does not give: {sorted(values)}"
        return values.pop()

    def event(self, gen: Genetics, iid: str, word: str):
        """One event word about one individual as a test on an assignment."""
        if word in ("affected", "normal"):
            return lambda a: gen.affected(a[iid]) == (word == "affected")
        if word in ("male", "female"):
            return lambda a: a[iid][0] == word
        if word == "carrier":
            return lambda a: gen.carrier(a[iid])
        g = gen.read_literal(word)
        assert g is not None, f"{word!r} is not an event or a genotype of mode {gen.mode}"
        return lambda a: a[iid][1] == g

    # ---- chart layout (not normative; docs/V03-ARCH.md §4.1 lists the properties that are)
    def couples(self) -> list[tuple[str, str, list[str]]]:
        seen: dict[frozenset, list[str]] = {}
        for i in self.order:
            d = self.inds[i]
            if d["parents"]:
                seen.setdefault(frozenset(d["parents"]), []).append(i)
        for m in self.scene["mates"]:
            seen.setdefault(frozenset((m["a"], m["b"])), [])
        pos = self.order.index
        return [(*sorted(pair, key=pos), kids) for pair, kids in sorted(seen.items(), key=lambda kv: min(pos(x) for x in kv[0]))]

    def layout(self) -> dict[str, Fraction]:
        couples = self.couples()
        rows: dict[int, list[str]] = {}
        for i in self.order:
            rows.setdefault(self.inds[i]["gen"], []).append(i)
        x: dict[str, Fraction] = {}
        last = max(rows)
        for n, i in enumerate(rows[last]):
            x[i] = Fraction(n)
        for g in range(last - 1, 0, -1):  # bottom-up: a couple stands over the middle of its children
            want: dict[str, Fraction] = {}
            for a, b, kids in couples:
                if self.inds[a]["gen"] == g and kids:
                    mid = (min(x[k] for k in kids) + max(x[k] for k in kids)) / 2
                    want.setdefault(a, mid - HALF)
                    want.setdefault(b, mid + HALF)
            prev, waiting = None, []
            for i in rows[g]:
                if i not in want and prev is None:
                    waiting.append(i)
                    continue
                x[i] = max(want.get(i, prev + 1 if prev is not None else Fraction(0)), prev + 1) if prev is not None else want[i]
                prev = x[i]
            first = x[rows[g][len(waiting)]] if len(waiting) < len(rows[g]) else Fraction(len(waiting))
            for n, i in enumerate(reversed(waiting), 1):
                x[i] = first - n
        for g in range(2, last + 1):  # top-down: children move right under their parents, never left
            for a, b, kids in couples:
                here = [k for k in kids if self.inds[k]["gen"] == g]
                if not here:
                    continue
                shift = (x[a] + x[b]) / 2 - (min(x[k] for k in here) + max(x[k] for k in here)) / 2
                if shift > 0:
                    start = min(rows[g].index(k) for k in here)
                    for i in rows[g][start:]:
                        x[i] += shift
        low = min(x.values())
        return {i: x[i] - low for i in self.order}


def ind_tex(iid: str) -> str:
    m = IND_ID.fullmatch(iid)
    return f"\\mathrm{{{m.group(1)}}}\\text{{-}}{m.group(2)}"


def ind_spoken(iid: str) -> str:
    m = IND_ID.fullmatch(iid)
    return f"{zh_int(ROMAN.index(m.group(1)) + 1)}代{zh_int(int(m.group(2)))}号"


def kernel_pedigree(scene: dict) -> dict:
    ped = Pedigree(scene)
    chart = ped.chart_modes()
    stated = scene["mode"]["mode"] if scene["mode"] else None
    if stated:
        assert stated in chart, f"line {scene['mode']['line']}: the stated mode {stated} contradicts the chart ({chart})"
        mode = stated
    else:
        assert len(chart) == 1, f"the inheritance mode is not determined by the chart: {chart}"
        mode = chart[0]
    gen = Genetics(mode, ped.dom, ped.rec)
    assert ped.worlds(gen), "a stated genotype cannot be written in this mode"

    def dist(iid: str) -> list[tuple[tuple[str, str], Fraction]]:
        sexes = ["male", "female"] if ped.inds[iid]["sex"] == "unknown" else [ped.inds[iid]["sex"]]
        cands = dict.fromkeys(g for s in sexes for g in gen.genotypes(s))
        got = [(g, ped.posterior(gen, lambda a, g=g: a[iid][1] == g)) for g in cands]
        return [(g, p) for g, p in got if p > 0]

    def geno_form(iid: str) -> dict:
        d = dist(iid)
        if len(d) == 1:
            g = d[0][0]
            return {"exact": gen.literal(g), "latex": gen.tex(g), "spoken": gen.spoken(g), "float": None}
        small = lambda p: f"\\tfrac{{{p.numerator}}}{{{p.denominator}}}"  # noqa: E731
        return {"exact": ",".join(f"{gen.literal(g)}:{p}" for g, p in d),
                "latex": ",\\ ".join(small(p) + gen.tex(g) for g, p in d),
                "spoken": "，".join(f"{frac_form(p)['spoken']}的可能是{gen.spoken(g)}" for g, p in d), "float": None}

    # ---- cross tables
    tables: dict[str, dict] = {}
    crosses: dict[str, list[tuple[tuple, Fraction]]] = {}
    math = lambda s: [{"t": "math", "s": s}]  # noqa: E731

    def gametes(g: tuple[str, str]) -> list[str]:
        return list(dict.fromkeys(g))

    def gamete_tex(tok: str) -> str:
        return tok if not tok.startswith("X") or tok == "X" else f"X^{{{tok[1:]}}}"

    for d in scene["lets"]:
        e = d["expr"]
        assert e["fn"] == "cross" and len(e["args"]) == 2, f"line {d['line']}: let <name> = cross(<father>, <mother>)"
        f, m = (gen.read_literal(a) for a in e["args"])
        assert f is not None and m is not None, f"line {d['line']}: not genotypes of mode {mode}: {e['args']}"
        fg, mg = gametes(f), gametes(m)
        rows = [{"key": "g", "cells": [[{"t": "text", "s": "配子"}], *[math(gamete_tex(b)) for b in mg]]}]
        cells = []
        for n, a in enumerate(fg, 1):
            kids = [gen.order((b, a)) if a.startswith("Y") else gen.order((a, b)) for b in mg]
            rows.append({"key": f"r{n}", "cells": [math(gamete_tex(a)), *[math(gen.tex(k)) for k in kids]]})
            cells += [(("male" if a.startswith("Y") else "female") if mode not in ("AD", "AR") else None, k) for k in kids]
        tables[d["name"]] = {"rows": rows}
        crosses[d["name"]] = [(cell, Fraction(1, len(cells))) for cell in cells]

    def share(table: str, word: str) -> Fraction:
        cells = crosses[table]
        if word in ("affected", "normal"):
            hit = lambda sex, g: all(gen.affected((s, g)) == (word == "affected") for s in ([sex] if sex else ["male", "female"]))  # noqa: E731
        elif word == "carrier":
            hit = lambda sex, g: gen.carrier((sex or "female", g))  # noqa: E731
        else:
            want = gen.read_literal(word)
            assert want is not None, word
            hit = lambda sex, g: g == want  # noqa: E731
        return sum((p for (sex, g), p in cells if hit(sex, g)), Fraction(0))

    # ---- facts
    facts: dict[str, dict] = {}
    values: dict[str, Fraction] = {}
    for iid in ped.order:
        facts[iid] = {"exact": iid, "latex": ind_tex(iid), "spoken": ind_spoken(iid), "float": None,
                      "name": iid, "kind": "individual", "expr": iid, "deg": None}
    for d in scene["asks"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        if fn == "geno":
            form, kind = geno_form(a[0]), "genotype"
        elif fn == "prob":
            tests = [ped.event(gen, a[0], w) for w in a[1:]]
            v = ped.posterior(gen, lambda s: all(t(s) for t in tests))
            values[d["name"]], form, kind = v, frac_form(v), "scalar"
        elif fn == "cond":
            what, givens = ped.event(gen, a[0], a[1]), [ped.event(gen, a[0], w) for w in a[2:]]
            v = ped.posterior(gen, what, lambda s: all(t(s) for t in givens))
            values[d["name"]], form, kind = v, frac_form(v), "scalar"
        elif fn == "share":
            v = share(a[0], a[1])
            values[d["name"]], form, kind = v, frac_form(v), "scalar"
        elif fn == "val":
            v = Fraction(str(sp.nsimplify(v02.scalar(a[0], {k: sp.Rational(x.numerator, x.denominator) for k, x in values.items()}))))
            values[d["name"]], form, kind = v, frac_form(v), "scalar"
        else:
            raise ValueError(f"line {d['line']}: unknown pedigree measure {fn}")
        assert d["name"] not in facts
        facts[d["name"]] = {**form, "name": d["name"], "kind": kind, "expr": v02.show_term(d["expr"]), "deg": None}

    # ---- proofs: the textbook steps, each with the individuals that show it
    def trio(parents_pheno: str, child_pheno: str):
        for i in ped.order:
            d = ped.inds[i]
            if d["parents"] and d["pheno"] == child_pheno and all(ped.inds[p]["pheno"] == parents_pheno for p in d["parents"]):
                return d["father"], d["mother"], i
        return None

    def kin(patient_sex: str, other: str):
        """A patient of that sex with a normal parent of the other sex, else with a normal child of the
        other sex: (patient, relative, word for the relative)."""
        zh = {("female", "parent"): "父亲", ("female", "child"): "儿子", ("male", "parent"): "母亲", ("male", "child"): "女儿"}
        for i in ped.order:
            d = ped.inds[i]
            if d["sex"] != patient_sex or d["pheno"] != "affected":
                continue
            if other == "parent" and d["parents"]:
                p = d["father" if patient_sex == "female" else "mother"]
                if ped.inds[p]["pheno"] == "normal":
                    return i, p, zh[(patient_sex, other)]
            if other == "child":
                want = "male" if patient_sex == "female" else "female"
                for k in ped.order:
                    kd = ped.inds[k]
                    if kd["parents"] and i in kd["parents"] and kd["sex"] == want and kd["pheno"] == "normal":
                        return i, k, zh[(patient_sex, other)]
        return None

    def verdict(inside: set[str]) -> str:
        """Every mode the chart allows is in ``inside`` → proved; none is → refuted."""
        got = set(chart)
        return "proved" if got and got <= inside else "refuted" if not got & inside else "unknown"

    sp_, tx = ind_spoken, lambda i: f"${ind_tex(i)}$"  # noqa: E731
    proofs: dict[str, dict] = {}
    for d in scene["proves"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        if fn in ("recessive", "dominant"):
            rec = fn == "recessive"
            status = verdict({"AR", "XR"} if rec else {"AD", "XD"})
            t = trio("normal", "affected") if rec else trio("affected", "normal")
            if t:
                f, m, k = t
                spoken = (f"{sp_(f)}和{sp_(m)}都正常，却生出了患病的{sp_(k)}，无中生有，是隐性遗传" if rec else
                          f"{sp_(f)}和{sp_(m)}都患病，却生出了正常的{sp_(k)}，有中生无，是显性遗传")
                board = (f"{tx(f)}、{tx(m)} 正常，{tx(k)} 患病，无中生有为隐性" if rec else
                         f"{tx(f)}、{tx(m)} 患病，{tx(k)} 正常，有中生无为显性")
            else:
                other = "显性" if rec else "隐性"
                spoken = f"按{other}遗传代入，和系谱图矛盾，所以是{'隐性' if rec else '显性'}遗传"
                board = f"{other}遗传与系谱图矛盾，是{'隐性' if rec else '显性'}遗传"
        elif fn == "autosomal":
            status = verdict({"AD", "AR"})
            rec = set(chart) <= {"AR", "XR"}
            w = (kin("female", "parent") or kin("female", "child")) if rec else (kin("male", "parent") or kin("male", "child"))
            if w:
                i, rel, word = w
                who, pron, kind = ("女患者", "她", "隐性") if rec else ("男患者", "他", "显性")
                spoken = f"{kind}遗传看{who}：{sp_(i)}患病，{pron}的{word}{sp_(rel)}却正常，所以致病基因不在 X 染色体上，在常染色体上"
                board = f"{who} {tx(i)} 的{word} {tx(rel)} 正常，不是伴 X {kind}，致病基因在常染色体上"
            else:
                spoken, board = "把伴性遗传的几种方式逐一代入，都和系谱图矛盾，所以致病基因在常染色体上", "伴性遗传与系谱图矛盾，致病基因在常染色体上"
        elif fn == "xlinked":
            status = verdict({"XD", "XR"})
            spoken, board = "按常染色体遗传代入，和题目的条件矛盾，所以致病基因在 X 染色体上", "常染色体遗传与题目条件矛盾，致病基因在 X 染色体上"
        elif fn == "excluded":
            assert a[0] in MODES, a
            status = "refuted" if a[0] in chart else "proved"
            spoken, board = f"这种病不可能是{MODE_ZH[a[0]]}", f"不是{MODE_ZH[a[0]]}"
        elif fn == "mode":
            assert a[0] in MODES, a
            if stated:
                status = "proved" if a[0] == stated else "refuted"
            else:
                status = "proved" if chart == [a[0]] else "refuted" if a[0] not in chart else "unknown"
            spoken, board = f"这种病是{MODE_ZH[a[0]]}病", MODE_ZH[a[0]]
        elif fn == "genotype":
            g = gen.read_literal(a[1])
            assert g is not None, a
            p = ped.posterior(gen, lambda s: s[a[0]][1] == g)
            status = "proved" if p == 1 else "refuted" if p == 0 else "unknown"
            spoken, board = f"{sp_(a[0])}的基因型一定是{gen.spoken(g)}", f"{tx(a[0])} 的基因型是 ${gen.tex(g)}$"
        else:
            raise ValueError(f"line {d['line']}: unknown pedigree relation {fn}")
        proofs[d["name"]] = {"name": d["name"], "expr": v02.show_term(d["expr"]), "status": status,
                             "spoken": spaced(spoken), "board": board}

    checks = {}
    for ch in scene["checks"]:
        want = Fraction(str(sp.nsimplify(v02.scalar(ch["expr"], {k: sp.Rational(x.numerator, x.denominator) for k, x in values.items()}))))
        got = values[ch["name"]]
        checks[ch["name"]] = {"name": ch["name"], "expected": str(want), "got": str(got), "ok": want == got}

    # ---- the figure
    x = ped.layout()
    fig = {
        "kind": "pedigree",
        "inds": [{"id": i, "gen": ped.inds[i]["gen"], "num": ped.inds[i]["num"], "sex": ped.inds[i]["sex"],
                  "pheno": ped.inds[i]["pheno"], "x": float(x[i]), "tex": ind_tex(i)} for i in ped.order],
        "unions": [{"a": a, "b": b, "kids": sorted(kids, key=lambda k: x[k])}
                   for a, b, kids in ((*sorted((a, b), key=lambda i: x[i]), kids) for a, b, kids in ped.couples())],
        "gens": [f"\\mathrm{{{ROMAN[g - 1]}}}" for g in range(1, max(d["gen"] for d in ped.inds.values()) + 1)],
        "tables": tables,
    }
    result = {"name": scene["name"], "fig": fig, "pts_exact": {}, "params": {}, "facts": facts, "proofs": proofs,
              "checks": checks, "warnings": [], "elapsed_ms": 0.0}

    # ---- the answer of fixtures/problems/p05_bio_pedigree.md, re-derived three ways
    want = EXPECT["p05"]
    assert chart == [want["mode"]] == [mode], chart  # the chart alone fixes the mode the problem states
    assert {gen.literal(g): p for g, p in dist("II2")} == want["II2"]
    assert values["pk"] == want["risk"] == Fraction(2, 3) * Fraction(1, 4)  # the closed form of the answer line
    assert values["pk"] + values["pn"] == 1 and values["pboy"] == values["pk"] / 2 and values["half"] == HALF
    assert values["pcn"] == values["pc"] / values["pn"] == Fraction(3, 5)
    assert all(p["status"] == "proved" for p in proofs.values()) and all(ch["ok"] for ch in checks.values())
    assert abs(simulate_p05() - float(want["risk"])) < 0.004
    check_layout(fig)
    return c.KernelResult.model_validate(result).model_dump(mode="json")


def simulate_p05(n: int = 400_000, seed: int = 5) -> float:
    """The family of p05 played out with coin flips: both grandparents are drawn as AA or Aa with
    equal chance (any other positive weights give the same answer), families that do not look like
    the chart are thrown away, and the share of affected grandchildren is returned."""
    rng = random.Random(seed)
    kept = sick = 0
    for _ in range(n):
        f, m = rng.choice(["AA", "Aa"]), rng.choice(["AA", "Aa"])
        d1 = rng.choice(f) + rng.choice(m)  # the daughter II1
        s2 = rng.choice(f) + rng.choice(m)  # the son II2
        if d1 != "aa" or s2 == "aa":
            continue
        kept += 1
        sick += (rng.choice(s2) + rng.choice("Aa")) == "aa"
    return sick / kept


def check_layout(fig: dict) -> None:
    """The properties docs/V03-ARCH.md §4.1 asks of any layout."""
    x = {i["id"]: i["x"] for i in fig["inds"]}
    rows: dict[int, list[dict]] = {}
    for i in fig["inds"]:
        rows.setdefault(i["gen"], []).append(i)
    assert min(x.values()) == 0
    for row in rows.values():
        assert [i["num"] for i in row] == sorted(i["num"] for i in row)
        assert all(b["x"] - a["x"] >= 1 for a, b in zip(row, row[1:]))
    for u in fig["unions"]:
        assert x[u["a"]] < x[u["b"]]
        between = [i for i in fig["inds"] if i["gen"] == next(j["gen"] for j in fig["inds"] if j["id"] == u["a"]) and x[u["a"]] < i["x"] < x[u["b"]]]
        assert not between, f"somebody stands between {u['a']} and {u['b']}"
        if u["kids"]:
            mid = (x[u["a"]] + x[u["b"]]) / 2
            assert min(x[k] for k in u["kids"]) - 0.5 <= mid <= max(x[k] for k in u["kids"]) + 0.5


# ================================================================ mol3d reference (SymPy)

# valence electrons of the main-group elements a school problem puts in the centre or around it
VALENCE = {"H": 1, "Be": 2, "B": 3, "Al": 3, "C": 4, "Si": 4, "N": 5, "P": 5, "As": 5, "O": 6, "S": 6, "Se": 6,
           "F": 7, "Cl": 7, "Br": 7, "I": 7, "Xe": 8}
PERIOD = {"H": 1, "Be": 2, "B": 2, "C": 2, "N": 2, "O": 2, "F": 2}  # everything else: period 3 and below
BALL = {1: 0.22, 2: 0.32, 3: 0.38}
HYBRID = {2: "sp", 3: "sp2", 4: "sp3", 5: "sp3d", 6: "sp3d2"}
MODEL = {2: ("linear", "直线形"), 3: ("trigonal", "平面三角形"), 4: ("tetra", "四面体形"), 5: ("bipyramid", "三角双锥形"),
         6: ("octa", "八面体形")}
SHAPE = {(2, 0): ("linear", "直线形"), (3, 0): ("trigonal", "平面三角形"), (3, 1): ("bent", "V 形"),
         (4, 0): ("tetra", "正四面体形"), (4, 1): ("pyramid", "三角锥形"), (4, 2): ("bent", "V 形"),
         (5, 0): ("bipyramid", "三角双锥形"), (6, 0): ("octa", "正八面体形")}
SPECIES_ZH = {"CH4": "甲烷", "NH3": "氨", "H2O": "水", "CO2": "二氧化碳"}  # the kernel's dictionary has the rest; 氨分子, not 氨气分子 (FIX3 §11)
ELEMENT_ZH = {"H": "氢", "C": "碳", "N": "氮", "O": "氧"}
_S = sp.sqrt
# Unit vectors of the electron pairs, by (pairs, lone pairs): first the bonds, then the lone pairs.
# Viewer at −y, z up. The first two bonds are the ones the angle arc is drawn between.
TEMPLATES: dict[tuple[int, int], list[tuple]] = {
    (2, 0): [(1, 0, 0), (-1, 0, 0)],
    (3, 0): [(0, 0, 1), (_S(3) / 2, 0, -sp.Rational(1, 2)), (-_S(3) / 2, 0, -sp.Rational(1, 2))],
    (3, 1): [(_S(3) / 2, 0, -sp.Rational(1, 2)), (-_S(3) / 2, 0, -sp.Rational(1, 2)), (0, 0, 1)],
    (4, 0): [(0, 0, 1), (_S(6) / 3, _S(2) / 3, -sp.Rational(1, 3)), (-_S(6) / 3, _S(2) / 3, -sp.Rational(1, 3)),
             (0, -2 * _S(2) / 3, -sp.Rational(1, 3))],
    (4, 1): [(_S(6) / 3, _S(2) / 3, -sp.Rational(1, 3)), (0, -2 * _S(2) / 3, -sp.Rational(1, 3)),
             (-_S(6) / 3, _S(2) / 3, -sp.Rational(1, 3)), (0, 0, 1)],
    (4, 2): [(_S(6) / 3, 0, -_S(3) / 3), (-_S(6) / 3, 0, -_S(3) / 3), (0, -_S(6) / 3, _S(3) / 3), (0, _S(6) / 3, _S(3) / 3)],
    (5, 0): [(0, 0, 1), (1, 0, 0), (-sp.Rational(1, 2), _S(3) / 2, 0), (-sp.Rational(1, 2), -_S(3) / 2, 0), (0, 0, -1)],
    (6, 0): [(0, 0, 1), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0), (0, 0, -1)],
}
# Bond angles that the ideal geometry does not give: looked up, never measured off the drawing.
# formula -> {which: (degrees as a rational, where the number comes from)}; "textbook" is the default.
BOND_ANGLES = {
    "NH3": {"textbook": ("107", "人教版《化学 选择性必修2 物质结构与性质》第二章")},
    "H2O": {"textbook": ("105", "人教版《化学 选择性必修2 物质结构与性质》第二章"),
            "measured": ("209/2", "气态水分子的实验测定值")},
}
CAMERA = {"yaw": -20.0, "pitch": 18.0}


def board_text(src: str) -> str:
    """Jot source with one blank between Chinese and Latin text outside ``$…$`` and no doubled blanks."""
    parts = re.sub(r" +", " ", src).split("$")
    return "$".join(spaced(p) if i % 2 == 0 else p for i, p in enumerate(parts))


def ideal_angle(pairs: int) -> sp.Expr:
    """Angle between two neighbouring electron pairs of the ideal arrangement, in degrees."""
    assert pairs in (2, 3, 4, 6), "five pairs have two different angles"
    return {2: sp.Integer(180), 3: sp.Integer(120), 4: 180 * sp.acos(sp.Rational(-1, 3)) / sp.pi, 6: sp.Integer(90)}[pairs]


def angle_form(deg: sp.Expr) -> dict:
    """A bond angle in degrees. Whole and half degrees are written as they are; anything else in
    degrees and minutes, the way textbooks print the tetrahedral angle (109°28′)."""
    deg = sp.nsimplify(deg)
    if deg.is_Rational and deg.q in (1, 2):
        if deg.q == 1:
            tex, spoken = f"{deg}^\\circ", f"{zh_int(int(deg))}度"
        else:
            whole = int(deg)  # 104.5
            tex, spoken = f"{whole}.5^\\circ", f"{zh_int(whole)}点五度"
    else:
        minutes = round(float(deg) * 60)
        d, m = divmod(minutes, 60)
        tex, spoken = f"{d}^\\circ{m}'", f"{zh_int(d)}度{zh_int(m)}分"
    return {"exact": str(deg), "latex": tex, "spoken": spoken, "float": round(float(deg), 9)}


def hybrid_form(h: str) -> dict:
    m = re.fullmatch(r"sp(\d?)(?:d(\d?))?", h)
    tex = "sp" + (f"^{{{m.group(1)}}}" if m.group(1) else "") + ("" if "d" not in h else "d" + (f"^{{{m.group(2)}}}" if m.group(2) else ""))
    spoken = "s p" + (f" {zh_int(int(m.group(1)))}" if m.group(1) else "") + ("" if "d" not in h else " d" + (f" {zh_int(int(m.group(2)))}" if m.group(2) else ""))
    return {"exact": h, "latex": tex, "spoken": spoken, "float": None}


def parse_mol_scene(lines: list[tuple[int, str]]) -> dict:
    scene: dict = {}
    for no, raw in lines:
        s = raw.split(" #")[0].strip()
        head, _, rest = s.partition(" ")
        rest = rest.strip()
        if head == "fig":
            name, kind = rest.split()
            assert kind == "mol3d"
            scene = {"name": name, "kind": kind, "mols": [], "asks": [], "proves": [], "checks": []}
        elif head == "mol":
            scene["mols"].append({"formula": rest, "line": no})
        elif head in ("ask", "prove"):
            name, expr = (x.strip() for x in rest.split("=", 1))
            scene[head + "s"].append({"name": name, "expr": v02.term(expr), "line": no})
        elif head == "check":
            name, expr = (x.strip() for x in rest.split("==", 1))
            scene["checks"].append({"name": name, "expr": v02.norm_scalar(expr), "line": no})
        else:
            raise ValueError(f"line {no}: unknown mol3d statement {s!r}")
    return TypeAdapter(c.AnyScene).validate_python(scene).model_dump(mode="json")


def solve_molecule(formula: str) -> dict:
    """AXn: one central atom, n identical atoms around it (docs/V03-ARCH.md §4.2)."""
    _, atoms, charge = v02.parse_formula(formula)
    assert len(atoms) == 2, f"{formula}: v0.3 handles one central atom with identical atoms around it"
    centre = [el for el, n in atoms.items() if n == 1]
    assert len(centre) == 1, f"{formula}: cannot tell the central atom"
    (centre,) = centre
    (ligand, x), = [(el, n) for el, n in atoms.items() if el != centre]
    assert x >= 2
    a = VALENCE[centre] - charge  # a cation has lost electrons, an anion has gained them
    b = 1 if ligand == "H" else 8 - VALENCE[ligand]
    twice = a - x * b
    assert twice >= 0 and twice % 2 == 0, f"{formula}: {a} - {x}×{b} is not an even number of electrons"
    lone = twice // 2
    pairs = x + lone
    assert (pairs, lone) in TEMPLATES, f"{formula}: no template for {pairs} pairs with {lone} lone pairs"
    dirs = [sp.Matrix(v) for v in TEMPLATES[(pairs, lone)]]
    return {"formula": formula, "id": v02.species_id(formula), "centre": centre, "ligand": ligand, "x": x, "a": a, "b": b,
            "lone": lone, "pairs": pairs, "charge": charge, "bonds": dirs[:x], "lobes": dirs[x:],
            "order": b if charge == 0 and b <= 3 else 1}


def cage_edges(pairs: int, pts: list[sp.Matrix]) -> list[list[int]]:
    """Edges of the polyhedron the pairs point to: for two pairs the one axis, for five the nine
    edges of the bipyramid (template order: axial, three equatorial, axial), otherwise every two
    vertices at the smallest angle. Index pairs in ascending order."""
    if pairs == 2:
        return [[0, 1]]
    if pairs == 5:
        return [[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3], [1, 4], [2, 4], [3, 4]]
    near = min(sp.acos(pts[i].dot(pts[j])) for i in range(len(pts)) for j in range(i))
    return sorted([j, i] for i in range(len(pts)) for j in range(i) if sp.simplify(sp.acos(pts[i].dot(pts[j])) - near) == 0)


def kernel_mol(scene: dict) -> dict:
    mols = [solve_molecule(d["formula"]) for d in scene["mols"]]
    by_id = {m["id"]: m for m in mols}
    assert len(by_id) == len(mols), "a molecule appears twice"

    def name_zh(m: dict) -> str:
        return SPECIES_ZH[m["formula"]] + ("" if m["charge"] else "分子")

    def angle(m: dict, which: str | None) -> tuple[sp.Expr, str | None]:
        if which is None and m["lone"] == 0:
            return ideal_angle(m["pairs"]), None
        row = BOND_ANGLES.get(m["formula"], {}).get(which or "textbook")
        assert row, f"no reviewed bond angle for {m['formula']} ({which or 'textbook'})"
        return sp.Rational(row[0]), row[1]

    facts: dict[str, dict] = {}
    values: dict[str, sp.Expr] = {}
    for d in scene["asks"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        m = by_id[a[0]]
        source = None
        if fn in ("sigma", "valence", "need", "lone", "pairs"):
            v = sp.Integer({"sigma": m["x"], "valence": m["a"], "need": m["b"], "lone": m["lone"], "pairs": m["pairs"]}[fn])
            form, kind = count_form(int(v)), "count"
        elif fn == "hybrid":
            v, form, kind = None, hybrid_form(HYBRID[m["pairs"]]), "hybrid"
        elif fn == "angle":
            v, source = angle(m, a[1] if len(a) > 1 else None)
            form, kind = angle_form(v), "bondangle"
        elif fn == "ideal":
            v = ideal_angle(m["pairs"])
            form, kind = angle_form(v), "bondangle"
        else:
            raise ValueError(f"line {d['line']}: unknown mol3d measure {fn}")
        if v is not None:
            values[d["name"]] = v
        facts[d["name"]] = {**form, "name": d["name"], "kind": kind, "expr": v02.show_term(d["expr"]), "deg": None,
                            **({"source": source} if source else {})}
    elements = list(dict.fromkeys(el for m in mols for el in (m["centre"], m["ligand"])))
    for m in mols:
        facts[m["id"]] = {"exact": m["formula"], "latex": "\\ce{" + m["formula"] + "}", "spoken": SPECIES_ZH[m["formula"]], "float": None,
                          "name": m["id"], "kind": "species", "expr": m["formula"], "deg": None}
    for el in elements:
        assert el not in facts
        facts[el] = {"exact": el, "latex": "\\ce{" + el + "}", "spoken": ELEMENT_ZH[el], "float": None,
                     "name": el, "kind": "element", "expr": el, "deg": None}

    proofs = {}
    for d in scene["proves"]:
        fn, a = d["expr"]["fn"], d["expr"]["args"]
        if fn in ("shape", "model"):
            m = by_id[a[0]]
            sid, zh = SHAPE[(m["pairs"], m["lone"])] if fn == "shape" else MODEL[m["pairs"]]
            names = {s for s, _ in SHAPE.values()} | {s for s, _ in MODEL.values()}
            assert a[1] in names, f"line {d['line']}: unknown shape {a[1]}"
            ok = sid == a[1]
            claimed = next(z for s, z in ([*SHAPE.values()] if fn == "shape" else [*MODEL.values()]) if s == a[1]) if not ok else zh
            if fn == "shape":
                spoken, board = f"{name_zh(m)}是{claimed}", f"$\\ce{{{m['formula']}}}$ {'分子' if not m['charge'] else ''}是{claimed}"
            else:
                spoken, board = f"{name_zh(m)}的 VSEPR 模型是{claimed}", f"$\\ce{{{m['formula']}}}$ 的 VSEPR 模型是{claimed}"
        elif fn in ("polar", "nonpolar"):
            m = by_id[a[0]]
            dipole = sum(m["bonds"], sp.zeros(3, 1))
            balanced = all(sp.simplify(v) == 0 for v in dipole)
            ok = balanced == (fn == "nonpolar")
            word = "极性分子" if fn == "polar" else "非极性分子"
            spoken, board = f"{name_zh(m)}是{word}", f"$\\ce{{{m['formula']}}}$ 是{word}"
        elif fn in ("lt", "eq"):
            x, y = values[a[0]], values[a[1]]
            ok = bool(x < y) if fn == "lt" else bool(sp.simplify(x - y) == 0)
            word, op = ("小于", "<") if fn == "lt" else ("等于", "=")
            spoken, board = f"{facts[a[0]]['spoken']}{word}{facts[a[1]]['spoken']}", f"${facts[a[0]]['latex']}{op}{facts[a[1]]['latex']}$"
        else:
            raise ValueError(f"line {d['line']}: unknown mol3d relation {fn}")
        proofs[d["name"]] = {"name": d["name"], "expr": v02.show_term(d["expr"]), "status": "proved" if ok else "refuted",
                             "spoken": spaced(spoken), "board": board_text(board)}

    checks = {}
    for ch in scene["checks"]:
        want, got = v02.scalar(ch["expr"], values), values[ch["name"]]
        checks[ch["name"]] = {"name": ch["name"], "expected": str(want), "got": str(got), "ok": bool(sp.simplify(want - got) == 0)}

    # ---- the figure
    vec = lambda v: [round(float(t), 6) + 0.0 for t in v]  # noqa: E731
    radius = lambda el: BALL[min(PERIOD.get(el, 3), 3)]  # noqa: E731
    fig_mols = []
    for m in mols:
        pts = [*m["bonds"], *m["lobes"]]
        fig_mols.append({
            "id": m["id"], "tex": "\\ce{" + m["formula"] + "}",
            "atoms": [{"el": m["centre"], "pos": [0.0, 0.0, 0.0], "r": radius(m["centre"])},
                      *[{"el": m["ligand"], "pos": vec(v), "r": radius(m["ligand"])} for v in m["bonds"]]],
            "bonds": [{"a": 0, "b": i, "order": m["order"]} for i in range(1, m["x"] + 1)],
            "lobes": [{"at": 0, "dir": vec(v)} for v in m["lobes"]],
            "angle": {"a": 1, "v": 0, "b": 2},
            "cage": {"pts": [vec(v) for v in pts], "edges": cage_edges(m["pairs"], pts)},
            "shape": SHAPE[(m["pairs"], m["lone"])][1],
        })
    fig = {"kind": "mol3d", "camera": CAMERA, "mols": fig_mols}
    result = {"name": scene["name"], "fig": fig, "pts_exact": {}, "params": {}, "facts": facts, "proofs": proofs,
              "checks": checks, "warnings": [], "elapsed_ms": 0.0}

    # ---- the answer of fixtures/problems/p06_mol_shape.md, and the geometry checked from scratch
    want = EXPECT["p06"]
    assert [m["pairs"] for m in mols] == want["pairs"] and [m["lone"] for m in mols] == want["lone"]
    assert [HYBRID[m["pairs"]] for m in mols] == want["hybrid"]
    assert [SHAPE[(m["pairs"], m["lone"])][1] for m in mols] == want["shape"]
    shown = [angle_form(angle(m, None)[0])["latex"].replace("^\\circ", "°").replace("'", "′") for m in mols]
    assert shown == want["angle"], shown
    assert abs(float(ideal_angle(4)) - (109 + 28 / 60)) < 1 / 120  # 109°28′ to the nearest minute
    ideal_cos = {2: {-1}, 3: {sp.Rational(-1, 2)}, 4: {sp.Rational(-1, 3)}, 5: {0, sp.Rational(-1, 2), -1}, 6: {0, -1}}
    for key, dirs in TEMPLATES.items():
        vs = [sp.Matrix(v) for v in dirs]
        assert len(vs) == key[0] and all(sp.simplify(v.dot(v) - 1) == 0 for v in vs), key
        assert {sp.nsimplify(sp.simplify(vs[i].dot(vs[j]))) for i in range(len(vs)) for j in range(i)} == ideal_cos[key[0]], key
    assert sp.simplify(sp.cos(ideal_angle(4) * sp.pi / 180) + sp.Rational(1, 3)) == 0
    assert all(p["status"] == "proved" for p in proofs.values()) and all(ch["ok"] for ch in checks.values())
    return c.KernelResult.model_validate(result).model_dump(mode="json")


# ================================================================ presentation layer -> Lesson

# entities drawn stroke by stroke (boardscript.bake.SLOW_ENT gets the same additions, docs/V03-ARCH.md §2.5)
SLOW_ENT = re.compile(v02.SLOW_ENT.pattern + r"|chart|gen\(.*\)|mol\(.*\)|cage\(.*\)")
MAT_MARK = re.compile(r'(\S+)(?:\s+~"([^"]+)")?(?:\s+(\w+))?')


class Compiler(v02.Compiler):
    """``build_golden_v02.Compiler`` plus the v0.3 entities, ``meas`` on individuals and angle
    arcs, ``view`` on molecules, marks on a whole material block and quotes over characters that
    NFKC expands (Ⅱ → II)."""

    def ents(self, toks: list[str]) -> tuple[str, list[str]]:
        fig = self.k["fig"]
        if fig["kind"] not in ("pedigree", "mol3d"):
            return super().ents(toks)
        assert {t.split(".", 1)[0] for t in toks} == {self.k["name"]}, toks
        ents = [t.split(".", 1)[1] for t in toks]
        for e in ents:
            m = re.fullmatch(r"(\w+)(?:\(([^)]*)\))?", e)
            assert m, e
            head, args = m.group(1), (m.group(2).split(",") if m.group(2) is not None else None)
            if fig["kind"] == "pedigree":
                ids = {i["id"] for i in fig["inds"]}
                unions = {frozenset((u["a"], u["b"])): u for u in fig["unions"]}
                ok = (args is None and (head in ("chart", "legend") or head in ids)) \
                    or (head == "gen" and len(args) == 1 and args[0].isdigit() and 1 <= int(args[0]) <= len(fig["gens"])) \
                    or (head == "pair" and len(args) == 2 and frozenset(args) in unions) \
                    or (head == "kids" and len(args) == 2 and bool(unions.get(frozenset(args), {}).get("kids"))) \
                    or (head == "ring" and len(args) == 1 and args[0] in ids)
            else:
                mols = {m["id"]: m for m in fig["mols"]}
                ok = args is not None and len(args) == 1 and args[0] in mols and \
                    (head in ("mol", "ang", "cage", "shape") or (head == "lp" and bool(mols[args[0]]["lobes"])))
            assert ok, f"unknown {fig['kind']} entity {e}"
        return self.k["name"], ents

    def quote(self, ref: str, quote: str) -> tuple[list[list[float]], str]:
        """As ``boardscript.quote.find_quote``: one character of the line may fold into several."""
        line = self.lines[ref]
        flat, owner = "", []
        for k, ch in enumerate(line["chars"]):
            piece = base.norm(ch["c"])
            flat += piece
            owner += [k] * len(piece)
        want = base.norm(quote)
        pos = flat.find(want)
        assert pos >= 0, f"quote {quote!r} not in {ref}: {line['text']!r}"
        i, j = owner[pos], owner[pos + len(want) - 1] + 1
        a, b = line["chars"][i]["q"], line["chars"][j - 1]["q"]
        return [[a[0], a[1], b[2], b[3], b[4], b[5], a[6], a[7]]], f"{ref}[{i}:{j}]"

    def action(self, verb: str, rest: str) -> dict:
        kind = self.k["fig"]["kind"]
        body = rest.partition(":=")[0].strip()
        if verb == "mark" and body.startswith(self.alias + "."):
            m = MAT_MARK.fullmatch(body)
            ref = m.group(1).split(".", 1)[1]
            if m.group(2) is None:  # a whole line or block, e.g. the figure of the problem
                target = self.blocks.get(ref) or self.lines[ref]
                page = target["page"] if ref in self.blocks else next(b["page"] for b in self.index["blocks"] if any(ln["id"] == ref for ln in b["lines"]))
                return {"k": "mat.mark", "mat": self.alias, "page": page, "style": m.group(3) or "rule",
                        "quads": [target["quad"]], "src": ref, "coarse": False}
            quads, src = self.quote(ref, m.group(2))
            page = next(b["page"] for b in self.index["blocks"] if any(ln["id"] == ref for ln in b["lines"]))
            return {"k": "mat.mark", "mat": self.alias, "page": page, "style": m.group(3), "quads": quads, "src": src, "coarse": False}
        if verb == "meas" and kind in ("pedigree", "mol3d"):
            lhs, _, val = body.partition("=")
            fig, ents = self.ents(lhs.split())
            want = (lambda e: "(" not in e and e not in ("chart", "legend")) if kind == "pedigree" else (lambda e: e.startswith("ang("))
            assert all(want(e) for e in ents), f"meas on a {kind} figure labels {'individuals' if kind == 'pedigree' else 'angle arcs'}"
            return {"k": "fig.meas", "fig": fig, "ents": ents, "tex": base.SLOT.sub(lambda m: self.slot(m, "tex"), val.strip())}
        if verb == "view" and kind == "mol3d" and body.split()[0] == self.k["name"]:
            target, *opts = body.split()
            kv = dict(o.split("=", 1) for o in opts)
            assert set(kv) <= {"yaw", "pitch", "spin"}, opts
            return {"k": "fig.view", "fig": target, **{k: float(v) for k, v in kv.items()}}
        if verb == "grid":
            assert kind == "pedigree", "only a pedigree has tables in v0.3"
        return super().action(verb, rest)

    def utt(self, uid: str, text: str, actions: list[tuple[int, str, str]]) -> dict:
        say, cues = self.say(text)
        times, dur = base.interp_times(say)
        ops = []
        for n, (cue, verb, rest) in enumerate(actions, 1):
            at = cues[cue]
            ops.append({"id": f"{uid}.{n}", "at": at, "t": base.time_at(times, dur, at), "dur": 0, **self.action(verb, rest)})
        starts = sorted({o["t"] for o in ops} | {dur})
        for o in ops:
            gap = next((t for t in starts if t > o["t"]), dur) - o["t"]
            if o["k"] == "text":
                n = base.glyphs(o["runs"])
                lo, hi = base.TEXT_MS[0] * n, base.TEXT_MS[1] * n
            elif o["k"] == "fig.grid":
                lo, hi = v02.GRID_MS
            elif o["k"] == "fig.show" and any(SLOW_ENT.fullmatch(e) for e in o["ents"]):
                lo, hi = v02.SLOW_SHOW
            else:
                lo, hi = base.DUR[o["k"]]
            o["dur"] = int(min(max(gap, lo), hi))
            if o["k"] in ("text", "math"):
                o["dur"] = min(o["dur"], dur + base.TAIL_MS - o["t"])
        return {"id": uid, "say": say, "audio": None, "dur": dur, "timing": "interp", "times": times, "ops": ops}


def check_used(pid: str, scene: dict) -> None:
    """Rule 6: every ask is used by a slot, by another statement or by a check."""
    src = (SCRIPTS / f"{pid}.bs").read_text(encoding="utf-8")
    model = src.split("\nstanza ")[0]
    for ask in scene["asks"]:
        name = ask["name"]
        slots = len(re.findall(rf"\{{=\w+\.{name}(?::\w+)?\}}", src))
        refs = len(re.findall(rf"[(,\s\-*+/]{name}[),\s\-*+/^]", model)) - 1
        assert slots + refs >= 1 or any(ch["name"] == name for ch in scene["checks"]), f"{pid}: ask {name} is never used"


def build(pid: str) -> dict[str, dict]:
    script = base.read_script(SCRIPTS / f"{pid}.bs")
    kind = script["fig"][0][1].split()[2]
    scene = parse_ped_scene(script["fig"]) if kind == "pedigree" else parse_mol_scene(script["fig"])
    kernel = kernel_pedigree(scene) if kind == "pedigree" else kernel_mol(scene)
    index = json.loads((GOLDEN / f"{PROBLEMS[pid]}.index.json").read_text(encoding="utf-8"))
    text = "\n".join(ln["text"] for b in index["blocks"] for ln in b["lines"])
    v02.check_numbers(SCRIPTS / f"{pid}.bs", text)
    comp = Compiler(kernel, script["use"], index)
    stanzas, qas = [], []
    for sec in script["sections"]:
        prefix = sec["id"] if sec["type"] == "stanza" else f"qa.{sec['id']}"
        utts = [comp.utt(f"{prefix}.u{i}", u["text"], u["actions"]) for i, u in enumerate(sec["utts"], 1)]
        if sec["type"] == "stanza":
            stanzas.append({"id": sec["id"], "title": sec["tail"], "utts": utts})
        else:
            assert sec["id"].startswith("_") or 1 <= len(utts) <= 3, f"qa {sec['id']}: 1–3 sentences"
            qas.append({"id": sec["id"], "triggers": [t.strip() for t in sec["tail"].split("|") if t.strip()], "utts": utts})
    for sec in [*stanzas, *qas]:
        for u in sec["utts"]:
            assert not re.search(r"\d", u["say"]), f"{u['id']}: a digit in the narration: {u['say']}"
    lesson = {"v": c.CONTRACT_VERSION, "id": script["id"], "title": script["title"], "column_w": c.COLUMN_W, "warnings": [],
              "materials": {script["use"]: {"id": index["material"], "kind": "photo", "pages": index["pages"], "text": text}},
              "figs": {kernel["name"]: kernel["fig"]}, "stanzas": stanzas, "qas": qas}
    lesson = base.v06_timing(c.Lesson.model_validate(lesson).model_dump(mode="json"))  # v0.6 bake (§5.2)
    if not os.environ.get("LT_DRAFT"):  # set while drafting a script whose qa branches are not written yet
        check_used(pid, scene)
    return {"scene": scene, "kernel": kernel, "lesson": lesson}


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for pid in PROBLEMS:
        out = build(pid)
        for name, obj in out.items():
            path = GOLDEN / f"{pid}.{name}.json"
            text = v02.dump(obj)
            assert json.loads(text) == obj
            if check:
                if not path.exists() or path.read_text(encoding="utf-8") != text:
                    stale.append(path.name)
                continue
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        if check:
            continue
        lesson, kernel = out["lesson"], out["kernel"]
        n_utt = sum(len(b["utts"]) for b in lesson["stanzas"])
        total = sum(u["dur"] for b in lesson["stanzas"] for u in b["utts"])
        print(f"  {pid}: {len(lesson['stanzas'])} stanzas, {n_utt} utts, {total / 1000:.1f}s silent, {len(lesson['qas'])} qa")
        for name, f in kernel["facts"].items():
            print(f"    {name:8s} {f['kind']:10s} {f['exact']:28s} {f['spoken']:30s} {f['latex']}" + (f"   [{f['source']}]" if f.get("source") else ""))
        for name, p in kernel["proofs"].items():
            print(f"    {name:8s} {p['status']:9s} {p['spoken']}   |   {p['board']}")
    if stale:
        print("stale golden files (run fixtures/tools/build_golden_v03.py):", *stale, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
