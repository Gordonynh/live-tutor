"""Chemical formulas for the chem kernel: text -> display parts, atom sites, charge, and the
oxidation state of every site by the rule table of docs/V02-ARCH.md §4.2.

    f = parse("Cu2(OH)2CO3")
    f.atoms            -> {"Cu": 2, "O": 5, "H": 2, "C": 1}
    f.parts            -> [("Cu2","Cu"), ("(",None), ("O","O"), ("H","H"), (")2",None), ("C","C"), ("O3","O")]
    oxidation(f)       -> one exact value per site, in site order (Cu +2, O -2, H +1, C +4, O -2)

Grammar (V02-ARCH §2.2, plus hydrates, which the script grammar does not reach yet):

    formula := segment ( DOT [n] segment )* [ "^" [n] ("+" | "-") ]      DOT is one of  ·  .  *
    segment := ( Element [n] | "(" | ")" [n] | "[" | "]" [n] )+

Nothing here evaluates text: a regular expression cuts tokens and the element symbols are checked
against the table of ``chem_names``.

Oxidation states are per *site* (one element token of the formula), not per element, so that
NH4NO3 can carry -3 and +5; an element whose sites cannot be told apart gets the average
(Fe3O4: +8/3, Na2S2O3: +2). Each hydrate segment is solved on its own.

Every computed state is range-checked (``state_range``): a value no atom of that element can
have (Cr +10 from reading CrO5 as an oxide, S +8 in H2SO5) raises ``KernelError`` instead of being
handed on. The two peroxo compounds of school chemistry are in the tables (``SO5`` group, CrO5).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import sympy as sp

from .chem_names import ELEMENT_ZH
from .errors import KernelError

MAX_LEN = 60
MAX_COUNT = 999

ALKALI = frozenset({"Li", "Na", "K", "Rb", "Cs", "Fr"})
ALKALINE = frozenset({"Be", "Mg", "Ca", "Sr", "Ba", "Ra"})
NONMETALS = frozenset({"H", "He", "C", "N", "O", "F", "Ne", "P", "S", "Cl", "Ar", "As", "Se", "Br", "Kr",
                       "Te", "I", "Xe", "At", "Rn"})  # boron and silicon are left out: hydrogen is the more
#                                                       electronegative partner there (NaBH4, SiH4: H is -1)
ANION_FORMERS = (("Cl", -1), ("Br", -1), ("I", -1), ("S", -2))  # rule 3, the most electronegative first

# The periodic table, one period per line, for the range check on computed oxidation states.
_PERIODS = (
    "H He",
    "Li Be B C N O F Ne",
    "Na Mg Al Si P S Cl Ar",
    "K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr",
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe",
    "Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn",
    "Fr Ra Ac Th Pa U",
)
# Elements whose range is not the one their group gives: (lowest, highest) oxidation state.
_RANGE_OF = {
    "H": (-1, 1), "O": (-2, 2), "F": (-1, 0), "He": (0, 0), "Ne": (0, 0), "Ar": (0, 0), "Kr": (0, 2),
    "Cu": (0, 3), "Ag": (0, 3), "Ac": (0, 3), "Th": (0, 4), "Pa": (0, 5), "U": (0, 6),
}
_D_BLOCK_TOP = {9: 6, 10: 6, 11: 5, 12: 2}  # past group 8 the group number is no longer reached


def _group_of(el: str) -> int:
    """Group 1-18 of an element; 0 for the lanthanides and the actinides."""
    for row in _PERIODS:
        names = row.split()
        if el in names:
            i, n = names.index(el), len(names)
            if n == 2:
                return (1, 18)[i]
            if n == 8:
                return i + 1 if i < 2 else i + 11
            if n == 18:
                return i + 1
            if n == 32:
                return i + 1 if i < 2 else 0 if i < 17 else i - 13
            return i + 1 if i < 3 else 0
    raise KernelError(f"'{el}' is not an element")


@lru_cache(maxsize=128)
def state_range(el: str) -> tuple[int, int]:
    """(lowest, highest) oxidation state an element can have. The highest is the group maximum
    (the number of valence electrons: Cl +7, S +6, Mn +7; capped past group 8), the lowest is
    ``group - 18`` in the p block (Cl -1, S -2, N -3, C -4) and 0 for metals of the s, d and f
    blocks. Anything outside is not chemistry but a formula the rule table misreads, typically a
    peroxo group counted as oxide (CrO5 would give Cr +10)."""
    if el in _RANGE_OF:
        return _RANGE_OF[el]
    g = _group_of(el)
    if g == 0:
        return 0, 4
    if g >= 13:
        return g - 18, g - 10
    return 0, _D_BLOCK_TOP.get(g, g)


_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)|([(\[])|([)\]])(\d*)|([·.*])(\d*)")
_CHARGE = re.compile(r"\^(\d*)([+-])$")
_CLOSER = {"(": ")", "[": "]"}


@dataclass(frozen=True)
class Site:
    """One element token of a formula. ``n`` counts its atoms in one formula unit (the subscript
    times every enclosing group and hydrate multiplier); ``seg`` is its hydrate segment."""

    part: int
    el: str
    n: int
    seg: int


@dataclass(frozen=True)
class Formula:
    text: str  # as written
    id: str  # slot-safe name: brackets dropped, charge as _np / _nm, hydrate dot as _
    ce: str  # mhchem source of the whole formula (hydrate dot normalised to *)
    parts: tuple[tuple[str, str | None], ...]  # (mhchem source of the piece, element or None)
    sites: tuple[Site, ...]
    runs: tuple[tuple[tuple[int, str, int], ...], ...]  # neighbouring element tokens: (site, element, subscript)
    charge: int
    atoms: dict[str, int] = field(compare=False, hash=False)


def _count(digits: str, what: str, text: str) -> int:
    if not digits:
        return 1
    if digits.startswith("0") or int(digits) > MAX_COUNT:
        raise KernelError(f"cannot read formula '{text}': bad {what} {digits}")
    return int(digits)


@lru_cache(maxsize=1024)
def parse(text: str) -> Formula:
    """Read one formula. Raises ``KernelError`` (without a line; the caller knows it)."""
    bad = KernelError(f"cannot read formula '{text}'")
    if not text or len(text) > MAX_LEN or text != text.strip():
        raise bad
    body, charge, tail = text, 0, None
    m = _CHARGE.search(text)
    if m:
        body, tail = text[: m.start()], m.group(1) + m.group(2)
        charge = _count(m.group(1), "charge", text) * (1 if m.group(2) == "+" else -1)
    if "^" in body or not body:
        raise bad

    parts: list[tuple[str, str | None]] = []
    sites: list[list] = []  # [part, element, n, segment], n still to be multiplied by closing groups
    runs: list[list[tuple[int, str, int]]] = []
    open_groups: list[tuple[str, int]] = []  # (bracket, first site inside)
    run: list[tuple[int, str, int]] = []
    seg, seg_start, seg_mult, pos = 0, 0, 1, 0

    def close_run() -> None:
        nonlocal run
        if run:
            runs.append(run)
        run = []

    def close_segment() -> None:
        if open_groups or len(sites) == seg_start:
            raise bad
        for s in sites[seg_start:]:
            s[2] *= seg_mult

    for m in _TOKEN.finditer(body):
        if m.start() != pos:
            raise bad
        pos = m.end()
        el, sub, opener, closer, mult, dot, water = m.groups()
        if el:
            if el not in ELEMENT_ZH:
                raise KernelError(f"cannot read formula '{text}': '{el}' is not an element")
            k = _count(sub, "subscript", text)
            run.append((len(sites), el, k))
            sites.append([len(parts), el, k, seg])
            parts.append((el + sub, el))
        elif opener:
            close_run()
            open_groups.append((opener, len(sites)))
            parts.append((opener, None))
        elif closer:
            if not open_groups or _CLOSER[open_groups[-1][0]] != closer or open_groups[-1][1] == len(sites):
                raise bad
            close_run()
            _, first = open_groups.pop()
            k = _count(mult, "subscript", text)
            for s in sites[first:]:
                s[2] *= k
            parts.append((closer + mult, None))
        else:  # hydrate dot: the multiplier applies to everything up to the next dot
            close_run()
            close_segment()
            seg, seg_start, seg_mult = seg + 1, len(sites), _count(water, "multiplier", text)
            parts.append(("*" + water, None))
    if pos != len(body):
        raise bad
    close_run()
    close_segment()
    if tail:
        parts.append(("^" + tail, None))

    atoms: dict[str, int] = {}
    for _, el, n, _ in sites:
        atoms[el] = atoms.get(el, 0) + n
    fid = re.sub(r"[()\[\]]", "", re.sub(r"[·.*]", "_", body))
    if tail:
        fid += "_" + tail.replace("+", "p").replace("-", "m")
    ce = re.sub(r"[·.]", "*", body) + ("^" + tail if tail else "")
    return Formula(text=text, id=fid, ce=ce, parts=tuple(parts), sites=tuple(Site(*s) for s in sites),
                   runs=tuple(tuple(r) for r in runs), charge=charge, atoms=atoms)


# ---------------------------------------------------------------- rule table

# Atom groups whose inner states are known (rule 4). Without explicit values the group is solved
# by rules 1-3 and 5 as an ion of the given charge. ``early`` groups are applied before the fixed
# values because the fixed value of oxygen is wrong inside them (the peroxo bridge of S2O8).
_GROUPS: tuple[tuple[str, int, dict[str, sp.Rational] | None, bool], ...] = (
    ("S2O8", -2, {"S": sp.Integer(6), "O": sp.Rational(-7, 4)}, True),
    ("SO5", -2, {"S": sp.Integer(6), "O": sp.Rational(-8, 5)}, True),  # peroxomonosulfate: H2SO5, KHSO5
    ("CH3COO", -1, None, False), ("H2PO4", -1, None, False), ("HPO4", -2, None, False), ("PO4", -3, None, False),
    ("HSO4", -1, None, False), ("HSO3", -1, None, False), ("SO4", -2, None, False), ("SO3", -2, None, False),
    ("S2O3", -2, None, False), ("HCO3", -1, None, False), ("CO3", -2, None, False), ("C2O4", -2, None, False),
    ("NO3", -1, None, False), ("NO2", -1, None, False), ("NH4", 1, None, False), ("NH3", 0, None, False),
    ("NH2", -1, None, False), ("ClO4", -1, None, False), ("ClO3", -1, None, False), ("ClO2", -1, None, False),
    ("ClO", -1, None, False), ("BrO3", -1, None, False), ("IO3", -1, None, False), ("MnO4", -1, None, False),
    ("Cr2O7", -2, None, False), ("CrO4", -2, None, False), ("CrO2", -1, None, False), ("SiO3", -2, None, False),
    ("SCN", -1, {"S": sp.Integer(-2), "C": sp.Integer(4), "N": sp.Integer(-3)}, False),
    ("CN", -1, {"C": sp.Integer(2), "N": sp.Integer(-3)}, False),
)

# Whole compounds the rules get wrong or cannot decide, keyed by composition (so FeCr2O4 and
# Fe(CrO2)2 are one entry). Values follow the school convention.
_WHOLE: dict[tuple[frozenset, int], dict[str, sp.Rational]] = {
    (frozenset({("Fe", 1), ("S", 2)}), 0): {"Fe": sp.Integer(2), "S": sp.Integer(-1)},  # pyrite
    (frozenset({("Cu", 1), ("Fe", 1), ("S", 2)}), 0): {"Cu": sp.Integer(2), "Fe": sp.Integer(2), "S": sp.Integer(-2)},
    (frozenset({("Fe", 1), ("Cr", 2), ("O", 4)}), 0): {"Fe": sp.Integer(2), "Cr": sp.Integer(3), "O": sp.Integer(-2)},
    (frozenset({("Si", 3), ("N", 4)}), 0): {"Si": sp.Integer(4), "N": sp.Integer(-3)},
    (frozenset({("Si", 1), ("C", 1)}), 0): {"Si": sp.Integer(4), "C": sp.Integer(-4)},
    # trichlorosilane: hydrogen is -1 on silicon even with chlorine in the molecule
    (frozenset({("Si", 1), ("H", 1), ("Cl", 3)}), 0): {"Si": sp.Integer(4), "H": sp.Integer(-1), "Cl": sp.Integer(-1)},
    # chromium peroxide CrO(O2)2: Cr stays +6; four peroxo oxygens (-1) and one oxo (-2) share one
    # formula token, so oxygen shows their average, like the peroxo bridge of S2O8
    (frozenset({("Cr", 1), ("O", 5)}), 0): {"Cr": sp.Integer(6), "O": sp.Rational(-6, 5)},
}


@lru_cache(maxsize=1)
def _group_table() -> tuple[tuple[tuple[tuple[str, int], ...], tuple[sp.Rational, ...], bool], ...]:
    """(token pattern, value per token, early) for every group, longest pattern first."""
    out = []
    for text, charge, values, early in _GROUPS:
        f = parse(text + (f"^{abs(charge)}{'+' if charge > 0 else '-'}" if charge else ""))
        vals = [values[s.el] for s in f.sites] if values else _solve(f, list(range(len(f.sites))), charge, groups=False)
        out.append((tuple((s.el, s.n) for s in f.sites), tuple(vals), early))
    return tuple(sorted(out, key=lambda g: -len(g[0])))


def _find_groups(f: Formula, inside: set[int], early: bool) -> list[tuple[list[int], tuple[sp.Rational, ...]]]:
    """Known atom groups among the element runs of ``f``: (sites, values), no site used twice."""
    hits, used = [], set()
    for pattern, values, is_early in _group_table():
        if is_early != early:
            continue
        k = len(pattern)
        for run in f.runs:
            for i in range(len(run) - k + 1):
                window = run[i:i + k]
                idx = [w[0] for w in window]
                if tuple((w[1], w[2]) for w in window) == pattern and inside.issuperset(idx) and used.isdisjoint(idx):
                    hits.append((idx, values))
                    used.update(idx)
    return hits


def _solve(f: Formula, idx: list[int], charge: int, groups: bool = True) -> list[sp.Rational]:
    """Oxidation states of the sites ``idx`` (one hydrate segment, or a whole atom group) whose
    states add up to ``charge``. Returns one value per entry of ``idx``."""
    sites = f.sites
    n = {i: sites[i].n for i in idx}  # a hydrate multiplier scales a neutral segment, so it cancels
    els = list(dict.fromkeys(sites[i].el for i in idx))
    total = {el: sum(n[i] for i in idx if sites[i].el == el) for el in els}
    val: dict[int, sp.Rational] = {}

    def put(el: str, v) -> None:
        for i in idx:
            if sites[i].el == el and i not in val:
                val[i] = sp.Rational(v)

    def open_els() -> list[str]:
        return [el for el in els if any(sites[i].el == el and i not in val for i in idx)]

    def partial(skip: str | None = None):
        return sum(val[i] * n[i] for i in val if sites[i].el != skip)

    if len(els) == 1:  # rule 1: an elementary substance or a monatomic ion
        return [sp.Rational(charge) / total[els[0]]] * len(idx)

    whole = _WHOLE.get((frozenset(total.items()), charge))
    if whole and len(idx) == len(sites):
        return [whole[sites[i].el] for i in idx]
    if groups:
        for hit, values in _find_groups(f, set(idx), early=True):
            val.update(zip(hit, values))

    # rule 2: fixed values
    for el in els:
        if el in ALKALI:
            put(el, 1)
        elif el in ALKALINE:
            put(el, 2)
        elif el == "Al":
            put(el, 3)
        elif el == "F":
            put(el, -1)
    if "H" in els:
        put("H", -1 if all(el not in NONMETALS for el in els if el != "H") else 1)
    relaxable: list[int] = []
    if "O" in els and "F" not in els:
        free = [i for i in idx if sites[i].el == "O" and i not in val]
        plain = set(els) <= {"H", "O"} | ALKALI | ALKALINE and open_els() == ["O"]
        peroxide = plain and partial() - charge == sum(n[i] for i in free)
        put("O", -1 if peroxide else -2)
        relaxable = free

    # rule 3: without oxygen the halogens take -1 and sulfur -2, the most electronegative first
    if "O" not in els:
        for el, v in ANION_FORMERS:
            if len(open_els()) > 1 and el in open_els():
                put(el, v)

    # rule 4: known atom groups
    still = open_els()
    if groups and still:
        many_sites = len(still) == 1 and sum(1 for i in idx if sites[i].el == still[0] and i not in val) > 1
        if len(still) > 1 or many_sites:
            hits = _find_groups(f, set(idx), early=False)
            covered = {i for hit, _ in hits for i in hit}
            if len(still) > 1 or all(i in covered for i in idx if sites[i].el == still[0] and i not in val):
                for hit, values in hits:
                    for i, v in zip(hit, values):
                        val.setdefault(i, v)

    # rule 5: the one element left follows from the sum
    still = open_els()
    if len(still) > 1:
        raise KernelError(f"cannot assign oxidation states in {f.text}: {' and '.join(still)} are both undetermined")
    if still:
        rest = [i for i in idx if i not in val]
        v = (charge - partial()) / sum(n[i] for i in rest)
        for i in rest:
            val[i] = v
    elif partial() != charge:
        if not relaxable:  # e.g. a charge that does not fit the fixed values
            raise KernelError(f"the oxidation states in {f.text} do not add up to its charge")
        v = (charge - partial("O") - sum(val[i] * n[i] for i in idx if sites[i].el == "O" and i not in relaxable)) \
            / sum(n[i] for i in relaxable)
        for i in relaxable:  # a superoxide: oxygen is whatever balances
            val[i] = v
    return [val[i] for i in idx]


@lru_cache(maxsize=1024)
def _oxidation(f: Formula) -> tuple[sp.Rational, ...]:
    out: dict[int, sp.Rational] = {}
    for seg in sorted({s.seg for s in f.sites}):
        idx = [i for i, s in enumerate(f.sites) if s.seg == seg]
        out.update(zip(idx, _solve(f, idx, f.charge if seg == 0 else 0)))
    for i, s in enumerate(f.sites):
        lo, hi = state_range(s.el)
        if not lo <= out[i] <= hi:
            raise KernelError(f"cannot assign oxidation states in {f.text}: the rules give {s.el} {_signed(out[i])}, outside "
                              f"its possible range ({_signed(lo)} to {_signed(hi)}); the formula probably holds a peroxo "
                              "group or another bond the rule table does not know")
    return tuple(out[i] for i in range(len(f.sites)))


def _signed(v) -> str:
    v = sp.Rational(v)
    return ("+" if v > 0 else "") + str(v)


def oxidation(f: Formula) -> tuple[sp.Rational, ...]:
    """Exact oxidation state of every site of ``f``, in site order."""
    return _oxidation(f)


def states(f: Formula, el: str) -> list[sp.Rational]:
    """The distinct oxidation states of ``el`` in ``f``, in site order (usually one)."""
    return list(dict.fromkeys(v for s, v in zip(f.sites, oxidation(f)) if s.el == el))
