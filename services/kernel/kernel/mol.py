"""Molecule kernel (figure kind ``mol3d``, v0.3): ``MolScene`` -> ``KernelResult`` with a
``MolFig``. Specification: docs/V03-ARCH.md §2.2 (statements, measures, predicates) and §4.2
(electron-pair counting, shape templates with exact coordinates, bond angles and their sources,
readings). ``engine.Kernel`` routes every scene whose ``kind`` is ``mol3d`` here.

    evaluate(scene)                                    -> KernelResult
    holds(scene, Call(fn="shape", args=["NH3", "pyramid"]))  -> True / False
    count_pairs("SO4^2-")                              -> Molecule(a=8, x=4, b=2, lone=0, pairs=4, ...)

Pipeline: ``mol`` lines (``chem_formula.parse``, then the counting rule of the textbook: lone
pairs = (a - x*b) / 2) -> template geometry by (pairs, lone pairs) from ``mol_data`` -> ``ask``
measures -> ``prove`` relations -> ``check`` -> figure. Statements are evaluated in source order
(by ``line``), so a statement cannot use a molecule or an ask of a later line.

Contract: bad input raises ``KernelError`` with the 1-based source ``line``; counts are integers,
coordinates and ideal angles exact SymPy values (floats only in the figure, six decimals); script
text is never evaluated (formulas are cut by the regular expressions of ``chem_formula``, the
right side of a ``check`` goes through the whitelist grammar of ``exprs``); every statement runs
under ``op_timeout_s``.

What is and is not solved:

* Only AXn: exactly two elements, one of them with a single atom (the centre, never hydrogen), n >= 2 atoms of the other around it, taken from ``mol_data.TERMINAL`` and allowed
  for that centre by ``mol_data.CENTRE_LIGANDS``; at most four pairs on a centre of the second
  period and at most four hydrogens (NF5, OF6, PH5, OS2 are refused: FIX3 §6). HCN, HCHO, C2H4, C2H2,
  O3, HCl, radicals (NO2) and formulas listed in ``mol_data.NOT_MOLECULES`` (SiO2) are a
  ``KernelError`` ("not supported") on their ``mol`` line.
* Shapes come from the eight templates of ``mol_data.TEMPLATES``; five or six pairs with lone
  pairs (XeF4, SF4, ClF3) are not supported.
* A bond angle is derived only for a molecule without lone pairs (the ideal angle). With lone
  pairs it is read from the reviewed table ``mol_data.BOND_ANGLES`` and carries its ``source``;
  a molecule the table does not have gets no number at all.
* Polarity is decided from the geometry alone: the bonds of an AXn molecule are all alike, so the
  molecule is non-polar exactly when the bond directions add up to zero. It is not defined for
  ions.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

import sympy as sp

from contracts import Call, Camera, CheckResult, Fact, KernelResult, Mol, MolAngle, MolAtom, MolBond, MolCage, MolFig, MolLobe, MolScene, Proof

from . import mol_data as md
from . import reader_zh as rd
from .chem_formula import Formula, parse
from .chem_names import ELEMENT_ZH, SPECIES_ZH
from .errors import KernelError, KernelTimeout
from .exprs import CONSTS, FUNCS, parse_scalar
from .guard import call_with_timeout

COUNTS = {"sigma": "x", "valence": "a", "need": "b", "lone": "lone", "pairs": "pairs"}
MEASURES = (*COUNTS, "hybrid", "angle", "ideal")
RELATIONS = ("shape", "model", "polar", "nonpolar", "lt", "eq")
WHICH = ("measured",)  # second argument of angle()
ASK_NAME = re.compile(r"[a-z]\w*")
_CACHE_SIZE = 16


# ---------------------------------------------------------------- counting electron pairs


@dataclass(frozen=True)
class Molecule:
    """One AXn molecule or ion, counted by the rule of the textbook."""

    f: Formula
    centre: str
    ligand: str
    x: int  # sigma bond pairs: atoms round the centre
    a: int  # valence electrons of the centre, corrected by the charge
    b: int  # electrons one outer atom still takes
    lone: int  # lone pairs of the centre: (a - x*b) / 2
    name: str  # Chinese name (the formula itself when no dictionary has it)
    named: bool

    @property
    def pairs(self) -> int:
        return self.x + self.lone

    @property
    def key(self) -> tuple[int, int]:
        return self.pairs, self.lone

    @property
    def ion(self) -> bool:
        return self.f.charge != 0

    @property
    def order(self) -> int:
        """Bond order drawn: b for a neutral molecule (at most 3); resonance of ions is not drawn."""
        return 1 if self.ion else min(self.b, 3)

    @property
    def subject(self) -> str:
        """What a sentence about it starts with: 氨分子, 铵根离子."""
        return self.name if self.ion else self.name + "分子"


def count_pairs(formula: str) -> Molecule:
    """Read one formula as AXn and count its electron pairs. ``KernelError`` (without a line; the
    caller knows it) for anything that is not such a molecule."""
    f = parse(formula)
    unsupported = f"{f.text} is not supported: v0.3 solves AXn only (one central atom, n >= 2 identical atoms around it)"
    if any(el is None and not src.startswith("^") for src, el in f.parts) or len(f.parts) - bool(f.charge) != len(f.atoms):
        raise KernelError(unsupported)  # brackets, hydrate dots, an element written twice (HCHO)
    if f.ce in md.NOT_MOLECULES:
        raise KernelError(f"{f.text} is not supported: {md.NOT_MOLECULES[f.ce]}")
    if len(f.atoms) != 2:
        raise KernelError(unsupported)
    single = [el for el, n in f.atoms.items() if n == 1]
    if len(single) != 1:
        raise KernelError(unsupported)
    (centre,) = single
    ((ligand, x),) = [(el, n) for el, n in f.atoms.items() if el != centre]
    for el in (centre, ligand):
        if el not in md.VALENCE:
            raise KernelError(f"{f.text} is not supported: no valence electron count for {el}")
    if ligand not in md.TERMINAL or ligand not in md.CENTRE_LIGANDS.get(centre, ()):
        raise KernelError(f"{f.text} is not supported: {ligand} around one {centre} is not an AXn molecule of the syllabus")
    if ligand == "H" and x > md.MAX_HYDROGENS:
        raise KernelError(f"{f.text} is not supported: no molecule has {x} hydrogen atoms around one {centre}")
    a = md.VALENCE[centre] - f.charge  # a cation has lost electrons, an anion has gained them
    b = 1 if ligand == "H" else 8 - md.VALENCE[ligand]
    twice = a - x * b
    if twice < 0 or twice % 2:
        raise KernelError(f"{f.text} is not supported: ({a} - {x}*{b}) / 2 is not a whole number of lone pairs")
    lone = twice // 2
    if centre in md.SECOND_PERIOD and x + lone > md.MAX_PAIRS_SECOND_PERIOD:
        raise KernelError(f"{f.text} is not supported: {centre} is in the second period and holds at most "
                          f"{md.MAX_PAIRS_SECOND_PERIOD} electron pairs, this would need {x + lone}")
    if (x + lone, lone) not in md.TEMPLATES:
        raise KernelError(f"{f.text} is not supported: no shape template for {x + lone} electron pairs with {lone} lone pairs")
    name = md.STRUCTURE_ZH.get(f.ce) or SPECIES_ZH.get(f.ce) or md.MOL_ZH.get(f.ce)
    return Molecule(f=f, centre=centre, ligand=ligand, x=x, a=a, b=b, lone=lone, name=name or f.text, named=name is not None)


# ---------------------------------------------------------------- geometry


@dataclass(frozen=True)
class Geometry:
    """One template, solved once: floats for the figure, the exact facts the kernel needs."""

    vecs: tuple[tuple[float, float, float], ...]  # bonds first, then lone pairs
    edges: tuple[tuple[int, int], ...]
    balanced: bool  # the bond directions add up to zero


@lru_cache(maxsize=None)
def geometry(pairs: int, lone: int) -> Geometry:
    dirs = [sp.Matrix(v) for v in md.TEMPLATES[(pairs, lone)]]
    n = len(dirs)
    if pairs == 2:
        edges = ((0, 1),)
    elif pairs == 5:
        edges = md.BIPYRAMID_EDGES
    else:  # every two vertices at the smallest angle, i.e. with the largest cosine
        cos = {(i, j): sp.nsimplify(sp.simplify(dirs[i].dot(dirs[j]))) for i in range(n) for j in range(i + 1, n)}
        near = max(cos.values())
        edges = tuple(sorted(k for k, c in cos.items() if c == near))
    total = sum(dirs[: pairs - lone], sp.zeros(3, 1))
    vecs = tuple(tuple(round(float(t), 6) + 0.0 for t in v) for v in dirs)  # + 0.0 turns -0.0 into 0.0
    return Geometry(vecs=vecs, edges=edges, balanced=all(sp.simplify(t) == 0 for t in total))


def _ball(el: str) -> float:
    return md.BALL_H if el == "H" else md.BALL_SECOND if el in md.SECOND_PERIOD else md.BALL_LOWER


def _mol_fig(m: Molecule) -> Mol:
    g = geometry(*m.key)
    bonds, lobes = g.vecs[: m.x], g.vecs[m.x:]
    return Mol(
        id=m.f.id, tex=_ce(m.f.ce),
        atoms=[MolAtom(el=m.centre, pos=(0.0, 0.0, 0.0), r=_ball(m.centre)), *(MolAtom(el=m.ligand, pos=v, r=_ball(m.ligand)) for v in bonds)],
        bonds=[MolBond(a=0, b=i, order=m.order) for i in range(1, m.x + 1)],
        lobes=[MolLobe(at=0, dir=v) for v in lobes],
        angle=MolAngle(a=1, v=0, b=2),
        cage=MolCage(pts=list(g.vecs), edges=list(g.edges)),
        shape=md.SHAPE_ZH[md.SHAPE_OF[m.key]],
    )


# ---------------------------------------------------------------- readings


def _ce(source: str) -> str:
    return "\\ce{" + source + "}"


def _board(text: str) -> str:
    """Board line: one blank between Chinese and Latin text outside ``$...$``."""
    return "$".join(rd.space_latin(part) if i % 2 == 0 else part for i, part in enumerate(text.split("$")))


def count_form(n: int) -> dict:
    return {"exact": str(n), "latex": str(n), "spoken": rd.zh_int(n), "float": float(n)}


def hybrid_form(h: str) -> dict:
    """``sp3d2`` -> ``sp^{3}d^{2}`` / 「s p 三 d 二」."""
    m = re.fullmatch(r"sp(\d?)(d?)(\d?)", h)
    p, d, q = m.groups()
    tex = "sp" + (f"^{{{p}}}" if p else "") + d + (f"^{{{q}}}" if q else "")
    words = ["s", "p", *([rd.zh_int(int(p))] if p else []), *([d] if d else []), *([rd.zh_int(int(q))] if q else [])]
    return {"exact": h, "latex": tex, "spoken": " ".join(words), "float": None}


def angle_form(deg: sp.Expr) -> dict:
    """A bond angle in degrees. Whole and half degrees are written as they are (``107^\\circ``,
    ``104.5^\\circ``); anything else is rounded to the minute and written in degrees and minutes,
    the way textbooks print the tetrahedral angle (``109^\\circ28'``)."""
    if deg.is_Integer:
        tex, say = f"{deg}^\\circ", f"{rd.zh_int(int(deg))}度"
    elif deg.is_Rational and deg.q == 2:
        whole = deg.p // 2
        tex, say = f"{whole}.5^\\circ", f"{rd.zh_int(whole)}点五度"
    else:
        d, m = divmod(int(sp.floor(sp.N(deg * 60, 30) + sp.Rational(1, 2))), 60)
        tex, say = f"{d}^\\circ{m}'", f"{rd.zh_int(d)}度{rd.zh_int(m)}分"
    return {"exact": str(deg), "latex": tex, "spoken": say, "float": round(float(sp.N(deg, 20)), 9)}


# ---------------------------------------------------------------- measures and relations


@dataclass
class State:
    """One scene while it is solved. ``values`` holds every numeric ask (exact), ``forms`` its
    kind and readings, for ``lt`` / ``eq``."""

    mols: dict[str, Molecule] = field(default_factory=dict)
    values: dict[str, sp.Expr] = field(default_factory=dict)
    forms: dict[str, tuple[str, dict]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def mol(self, name: str, src: str) -> Molecule:
        m = self.mols.get(name) or next((m for m in self.mols.values() if m.f.text == name), None)
        if m is None:
            raise KernelError(f"{src}: there is no molecule {name} in the figure (so far)")
        return m


def _leaves(c: Call, lo: int, hi: int | None = None) -> list[str]:
    hi = lo if hi is None else hi
    if not lo <= len(c.args) <= hi or not all(isinstance(a, str) for a in c.args) or c.kw:
        raise KernelError(f"wrong arguments: {rd.show_term(c)}")
    return list(c.args)


def _ideal(m: Molecule, src: str) -> sp.Expr:
    v = md.IDEAL_ANGLE.get(m.pairs)
    if v is None:
        raise KernelError(f"{src}: {m.pairs} electron pairs have two different angles (90 and 120 degrees), there is no single ideal angle")
    return v


def _measure(st: State, c: Call) -> tuple[str, sp.Expr | None, dict, str | None]:
    """(fact kind, exact value or None, form, source) of one ``ask``."""
    fn, src = c.fn, rd.show_term(c)
    if fn in COUNTS:
        n = getattr(st.mol(_leaves(c, 1)[0], src), COUNTS[fn])
        return "count", sp.Integer(n), count_form(n), None
    if fn == "hybrid":
        return "hybrid", None, hybrid_form(md.HYBRID[st.mol(_leaves(c, 1)[0], src).pairs]), None
    if fn == "ideal":
        v = _ideal(st.mol(_leaves(c, 1)[0], src), src)
        return "bondangle", v, angle_form(v), None
    if fn == "angle":
        a = _leaves(c, 1, 2)
        m = st.mol(a[0], src)
        if len(a) == 2 and a[1] not in WHICH:
            raise KernelError(f"{src}: the second argument of angle() can only be {' or '.join(WHICH)}")
        if len(a) == 1 and m.lone == 0:
            v = _ideal(m, src)
            return "bondangle", v, angle_form(v), None
        which = a[1] if len(a) == 2 else "textbook"
        row = md.BOND_ANGLES.get(m.f.ce, {}).get(which)
        if row is None:
            hint = "; the ideal angle of its electron pairs is ideal()" if m.pairs in md.IDEAL_ANGLE else ""
            raise KernelError(f"{src}: there is no reviewed {which} bond angle for {m.f.text}, and none is estimated{hint}")
        v = sp.Rational(row[0])
        return "bondangle", v, angle_form(v), row[1]
    raise KernelError(f"unknown measure {fn}() in a mol3d figure")


def _operands(st: State, c: Call) -> tuple[list[sp.Expr], list[dict]]:
    """The two numeric asks ``lt`` / ``eq`` compare; both must be numbers of the same kind."""
    names = _leaves(c, 2)
    src = rd.show_term(c)
    for n in names:
        if n not in st.values:
            raise KernelError(f"{src}: there is no numeric ask named {n} (so far)")
    kinds = {st.forms[n][0] for n in names}
    if len(kinds) > 1:
        raise KernelError(f"{src}: cannot compare a {st.forms[names[0]][0]} with a {st.forms[names[1]][0]}")
    return [st.values[n] for n in names], [st.forms[n][1] for n in names]


def _claimed(c: Call, src: str) -> tuple[str, str]:
    """(molecule name, shape id) of a ``shape`` / ``model`` claim; the id must be one of the table."""
    name, sid = _leaves(c, 2)
    table = md.SHAPE_ZH if c.fn == "shape" else md.MODEL_ZH
    if sid not in table:
        what = "a shape" if c.fn == "shape" else "a VSEPR model (an arrangement of electron pairs)"
        raise KernelError(f"{src}: {sid} is not {what}; use one of {', '.join(table)}")
    return name, sid


def _relation(st: State, c: Call) -> bool:
    fn, src = c.fn, rd.show_term(c)
    if fn in ("shape", "model"):
        name, sid = _claimed(c, src)
        m = st.mol(name, src)
        return sid == (md.SHAPE_OF[m.key] if fn == "shape" else md.MODEL_OF[m.pairs])
    if fn in ("polar", "nonpolar"):
        m = st.mol(_leaves(c, 1)[0], src)
        if m.ion:
            raise KernelError(f"{src}: {m.f.text} is an ion; polar and non-polar are said of molecules")
        return geometry(*m.key).balanced == (fn == "nonpolar")
    if fn in ("lt", "eq"):
        (p, q), _ = _operands(st, c)
        return bool(sp.simplify(p - q) == 0) if fn == "eq" else bool(p < q)
    raise KernelError(f"unknown relation {fn}() in a mol3d figure")


def _reading(st: State, c: Call) -> tuple[str, str]:
    """(spoken, board) of a relation that ``_relation`` accepted: the claim as it was made."""
    fn, src = c.fn, rd.show_term(c)
    if fn in ("lt", "eq"):
        _, (p, q) = _operands(st, c)
        word, op = ("小于", "<") if fn == "lt" else ("等于", "=")
        return rd.space_latin(f"{p['spoken']}{word}{q['spoken']}"), f"${p['latex']}{op}{q['latex']}$"
    m = st.mol(c.args[0], src)
    tex = f"${_ce(m.f.ce)}$"
    if fn == "shape":
        zh = md.SHAPE_ZH[c.args[1]]
        return rd.space_latin(f"{m.subject}是{zh}"), _board(f"{tex} {'' if m.ion else '分子'}是{zh}")
    if fn == "model":
        zh = md.MODEL_ZH[c.args[1]]
        return rd.space_latin(f"{m.subject}的 VSEPR 模型是{zh}"), _board(f"{tex} 的 VSEPR 模型是{zh}")
    word = "极性分子" if fn == "polar" else "非极性分子"
    return rd.space_latin(f"{m.subject}是{word}"), _board(f"{tex} 是{word}")


# ---------------------------------------------------------------- scene


def _guarded(label: str, line: int | None, fn: Callable, seconds: float | None):
    """Run one statement under the time limit; errors without a line get the statement's."""
    try:
        return call_with_timeout(fn, seconds, label)
    except KernelTimeout as e:
        raise KernelTimeout(e.label, e.seconds, line) from None
    except KernelError as e:
        if e.line is None and line is not None:
            raise KernelError(e.msg, line) from None
        raise
    except RecursionError:
        raise KernelError(f"{label}: expression too deep", line) from None


_cache: dict[str, tuple[State, KernelResult]] = {}


def _solve(scene: MolScene, op_timeout_s: float | None) -> tuple[State, KernelResult]:
    key = scene.model_dump_json()
    hit = _cache.get(key)
    if hit:
        return hit
    t0 = time.perf_counter()
    run = lambda label, line, fn: _guarded(label, line, fn, op_timeout_s)  # noqa: E731
    if not scene.mols:
        raise KernelError("a mol3d figure needs at least one mol line")
    st = State()
    seen: dict[tuple, str] = {}  # composition and charge -> formula as first written
    taken: set[str] = set(WHICH)
    ask_facts: dict[str, Fact] = {}
    proofs: dict[str, Proof] = {}
    checks: dict[str, CheckResult] = {}

    def fresh(name: str, line: int) -> None:
        if not ASK_NAME.fullmatch(name) or name in CONSTS or name in FUNCS or name in WHICH:
            raise KernelError(f"bad name '{name}' (a lower-case letter, then letters, digits or _)", line)
        if name in taken:
            raise KernelError(f"name {name} is defined twice", line)
        taken.add(name)

    # statements in source order; on one line (hand-built scenes) the model layer's own order
    order = [*((d.line, 0, i, "mol", d) for i, d in enumerate(scene.mols)), *((d.line, 1, i, "ask", d) for i, d in enumerate(scene.asks)),
             *((d.line, 2, i, "prove", d) for i, d in enumerate(scene.proves)), *((d.line, 3, i, "check", d) for i, d in enumerate(scene.checks))]
    for line, _, _, head, d in sorted(order, key=lambda t: t[:3]):
        if head == "mol":
            m: Molecule = run(f"mol {d.formula}", line, lambda d=d: count_pairs(d.formula))
            same = (frozenset(m.f.atoms.items()), m.f.charge)
            if same in seen or m.f.id in st.mols:
                raise KernelError(f"molecule {m.f.text} is in the figure twice (as {seen.get(same, m.f.text)})", line)
            seen[same] = m.f.text
            st.mols[m.f.id] = m
            if not m.named:
                st.warnings.append(f"mol {m.f.text}: no Chinese name in the dictionary, it is read as its formula")
        elif head == "ask":
            fresh(d.name, line)
            kind, v, form, source = run(f"ask {d.name}", line, lambda d=d: _measure(st, d.expr))
            if v is not None:
                st.values[d.name] = v
                st.forms[d.name] = (kind, form)
            ask_facts[d.name] = Fact(name=d.name, kind=kind, expr=rd.show_term(d.expr), deg=None, source=source, **form)
        elif head == "prove":
            fresh(d.name, line)
            if d.expr.fn not in RELATIONS:
                raise KernelError(f"unknown relation {d.expr.fn}() in a mol3d figure", line)
            verdict = run(f"prove {d.name}", line, lambda d=d: _relation(st, d.expr))
            say, board = run(f"prove {d.name}", line, lambda d=d: _reading(st, d.expr))
            proofs[d.name] = Proof(name=d.name, expr=rd.show_term(d.expr), spoken=say, board=board, status="proved" if verdict else "refuted")
        else:
            if d.name not in st.values:
                raise KernelError(f"check {d.name}: there is no numeric ask named {d.name} (so far)", line)
            got = st.values[d.name]
            want = run(f"check {d.name}", line, lambda d=d: sp.nsimplify(parse_scalar(d.expr, lambda n: st.values.get(n))))
            ok = bool(sp.simplify(got - want) == 0)
            if not ok:
                st.warnings.append(f"check {d.name}: script claims {want}, kernel computed {got}; kernel value kept")
            checks[d.name] = CheckResult(name=d.name, expected=str(want), got=str(got), ok=ok)

    facts = dict(ask_facts)
    for m in st.mols.values():  # every molecule and every element can be named in a slot
        facts[m.f.id] = Fact(name=m.f.id, kind="species", expr=m.f.text, exact=m.f.text, latex=_ce(m.f.ce), spoken=m.name, float=None, deg=None)
    for el in dict.fromkeys(el for m in st.mols.values() for el in (m.centre, m.ligand)):
        facts.setdefault(el, Fact(name=el, kind="element", expr=el, exact=el, latex=_ce(el), spoken=ELEMENT_ZH[el], float=None, deg=None))

    fig = run("figure", scene.mols[0].line, lambda: MolFig(
        kind="mol3d", camera=Camera(yaw=md.CAMERA_YAW, pitch=md.CAMERA_PITCH), mols=[_mol_fig(m) for m in st.mols.values()]))
    result = KernelResult(name=scene.name, fig=fig, pts_exact={}, params={}, facts=facts, proofs=proofs, checks=checks,
                          warnings=list(st.warnings), elapsed_ms=round((time.perf_counter() - t0) * 1000, 3))
    if len(_cache) >= _CACHE_SIZE:
        _cache.pop(next(iter(_cache)), None)
    _cache[key] = (st, result)
    return st, result


def evaluate(scene: MolScene, op_timeout_s: float | None = 2.0) -> KernelResult:
    """Solve one ``fig <name> mol3d`` block: count the electron pairs of every ``mol``, then asks,
    proves and checks in source order, and the figure (atoms, bonds, lobes, arc, cage, shape name)."""
    scene = scene if isinstance(scene, MolScene) else MolScene.model_validate(scene)
    return _solve(scene, op_timeout_s)[1].model_copy(deep=True)


def holds(scene: MolScene, rel: Call, op_timeout_s: float | None = 2.0) -> bool | None:
    """Test one predicate (``shape``, ``model``, ``polar``, ``nonpolar``, ``lt``, ``eq``) in the
    solved scene. Every mol3d predicate is decidable, so the answer is never ``None``; a predicate
    that makes no sense (an unknown molecule, a word that is not a shape) is a ``KernelError``."""
    scene = scene if isinstance(scene, MolScene) else MolScene.model_validate(scene)
    rel = rel if isinstance(rel, Call) else Call.model_validate(rel)
    st = _solve(scene, op_timeout_s)[0]
    if rel.fn not in RELATIONS:
        raise KernelError(f"unknown relation {rel.fn}() in a mol3d figure")
    return _guarded(f"holds {rd.show_term(rel)}", None, lambda: _relation(st, rel), op_timeout_s)
