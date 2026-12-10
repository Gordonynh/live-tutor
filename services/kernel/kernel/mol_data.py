"""Data of the molecule kernel (``kernel.mol``, docs/V03-ARCH.md §4.2). Pure data, hand-written
for this project; nothing here is computed from a script.

* ``VALENCE``: valence electrons (the main-group number) of the elements a school problem puts in
  the centre of a molecule or around it.
* ``TERMINAL``: the elements accepted around the centre; ``CENTRE_LIGANDS``: which of them each
  centre takes, and the two bounds the counting rule does not know (the octet of the second
  period, four hydrogens). ``NOT_MOLECULES``: formulas that look like AXn and are not discrete
  molecules, each with the reason.
* ``TEMPLATES``: unit vectors of the electron pairs by (pairs, lone pairs), exact SymPy values:
  first the bonds, then the lone pairs. Viewer at -y, z up; the first two bonds are the ones the
  angle arc is drawn between. Normative (the figure of fixtures/golden/p06.kernel.json).
* ``BOND_ANGLES``: the reviewed table of bond angles that the ideal geometry does not give. A row
  needs a source, which goes into ``Fact.source`` as it stands; a number without a source does
  not belong here (the kernel then refuses to give one instead of estimating).
* ``MOL_ZH``: Chinese names of molecules and ions of the structure chapter that the dictionary of
  the chem kernel (``chem_names.SPECIES_ZH``, looked up first) does not have. ``STRUCTURE_ZH``:
  the few molecules whose name in that dictionary is the bulk substance (氨气), under the name the
  structure chapter uses (氨, as in 氨分子); it wins over both.
"""

from __future__ import annotations

import sympy as sp

VALENCE: dict[str, int] = {
    "H": 1, "Be": 2, "B": 3, "Al": 3, "C": 4, "Si": 4, "N": 5, "P": 5, "As": 5, "O": 6, "S": 6, "Se": 6,
    "F": 7, "Cl": 7, "Br": 7, "I": 7, "Xe": 8,
}
SECOND_PERIOD = frozenset({"Be", "B", "C", "N", "O", "F"})
BALL_H, BALL_SECOND, BALL_LOWER = 0.22, 0.32, 0.38  # radius of the ball, bond length 1

# Atoms that sit around a centre in the AXn molecules of the syllabus: hydrogen, the halogens and
# the oxygen group. Anything else as the outer atom (the nitrogens of N2O, whose real skeleton is
# N-N-O) would get a wrong skeleton from the counting rule, so it is refused.
TERMINAL = frozenset({"H", "F", "Cl", "Br", "I", "O", "S", "Se"})

# Which atoms a centre takes in the AXn species of the syllabus (FIX3 §6). The counting rule is
# arithmetic: left alone it "solves" OS2 (oxygen in the middle of two sulfurs), FH2+ or ClH3. A
# centre that is not listed, or a ligand its row does not have, is refused. Hydrogen is never a
# centre, fluorine only in H2F+; sulfur and selenium sit at the end only on carbon (CS2).
CENTRE_LIGANDS: dict[str, frozenset[str]] = {
    "Be": frozenset({"H", "F", "Cl", "Br", "I"}),
    "B": frozenset({"H", "F", "Cl", "Br", "I", "O"}),
    "Al": frozenset({"H", "F", "Cl", "Br", "I"}),
    "C": frozenset({"H", "F", "Cl", "Br", "I", "O", "S", "Se"}),
    "Si": frozenset({"H", "F", "Cl", "Br", "I", "O"}),
    "N": frozenset({"H", "F", "Cl", "Br", "I", "O"}),
    "P": frozenset({"H", "F", "Cl", "Br", "I", "O"}),
    "As": frozenset({"H", "F", "Cl", "Br", "I", "O"}),
    "O": frozenset({"H", "F", "Cl", "Br"}),
    "F": frozenset({"H"}),  # only H2F+
    "S": frozenset({"H", "F", "Cl", "Br", "O"}),
    "Se": frozenset({"H", "F", "Cl", "Br", "O"}),
    "Cl": frozenset({"F", "O"}),
    "Br": frozenset({"F", "O"}),
    "I": frozenset({"F", "Cl", "O"}),
    "Xe": frozenset({"F", "O"}),
}
MAX_PAIRS_SECOND_PERIOD = 4  # no d orbitals: NF5, NCl5, OF6 do not exist
MAX_HYDROGENS = 4  # PH5, SH6: no hydride has five hydrogens round one atom

# Formula (as ``Formula.ce``) -> why the counting rule must not be applied. Not exhaustive: it
# holds the cases a school problem actually sets as a trap.
NOT_MOLECULES: dict[str, str] = {
    "SiO2": "silicon dioxide is a covalent network solid, there is no SiO2 molecule (each Si is bonded to four O)",
    "AlF3": "aluminium fluoride is an ionic solid, there is no AlF3 molecule",
    "AlO2^-": "the aluminate ion in solution is [Al(OH)4]^- (tetrahedral); AlO2^- is a shorthand, not a linear ion",
}

HYBRID: dict[int, str] = {2: "sp", 3: "sp2", 4: "sp3", 5: "sp3d", 6: "sp3d2"}

# (pairs, lone pairs) -> id of the molecular shape; pairs -> id of the VSEPR model
SHAPE_OF: dict[tuple[int, int], str] = {
    (2, 0): "linear", (3, 0): "trigonal", (3, 1): "bent", (4, 0): "tetra", (4, 1): "pyramid", (4, 2): "bent",
    (5, 0): "bipyramid", (6, 0): "octa",
}
MODEL_OF: dict[int, str] = {2: "linear", 3: "trigonal", 4: "tetra", 5: "bipyramid", 6: "octa"}
SHAPE_ZH: dict[str, str] = {
    "linear": "直线形", "trigonal": "平面三角形", "bent": "V 形", "tetra": "正四面体形", "pyramid": "三角锥形",
    "bipyramid": "三角双锥形", "octa": "正八面体形",
}
MODEL_ZH: dict[str, str] = {  # bent and pyramid are shapes of molecules, not arrangements of pairs
    "linear": "直线形", "trigonal": "平面三角形", "tetra": "四面体形", "bipyramid": "三角双锥形", "octa": "八面体形",
}

_R = sp.Rational
_S = sp.sqrt
_C15, _S15 = (_S(6) + _S(2)) / 4, (_S(6) - _S(2)) / 4  # cos 15°, sin 15°
TEMPLATES: dict[tuple[int, int], tuple[tuple, ...]] = {
    (2, 0): ((1, 0, 0), (-1, 0, 0)),
    (3, 0): ((0, 0, 1), (_S(3) / 2, 0, -_R(1, 2)), (-_S(3) / 2, 0, -_R(1, 2))),
    (3, 1): ((_S(3) / 2, 0, -_R(1, 2)), (-_S(3) / 2, 0, -_R(1, 2)), (0, 0, 1)),
    (4, 0): ((0, 0, 1), (_S(6) / 3, _S(2) / 3, -_R(1, 3)), (-_S(6) / 3, _S(2) / 3, -_R(1, 3)), (0, -2 * _S(2) / 3, -_R(1, 3))),
    (4, 1): ((_S(6) / 3, _S(2) / 3, -_R(1, 3)), (0, -2 * _S(2) / 3, -_R(1, 3)), (-_S(6) / 3, _S(2) / 3, -_R(1, 3)), (0, 0, 1)),
    (4, 2): ((_S(6) / 3, 0, -_S(3) / 3), (-_S(6) / 3, 0, -_S(3) / 3), (0, -_S(6) / 3, _S(3) / 3), (0, _S(6) / 3, _S(3) / 3)),
    # Five and six pairs are posed for the default camera (FIX3 §9): with an equatorial atom on the y
    # axis it sat right behind the centre (or in front of it). The equator is turned about z, by 15
    # degrees (bipyramid: one atom to the right, one in front on the left, one behind on the left)
    # and by 45 degrees (octahedron), the way textbooks draw them.
    (5, 0): ((0, 0, 1), (_C15, _S15, 0), (-_S(2) / 2, _S(2) / 2, 0), (-_S15, -_C15, 0), (0, 0, -1)),
    (6, 0): ((0, 0, 1), (_S(2) / 2, -_S(2) / 2, 0), (_S(2) / 2, _S(2) / 2, 0), (-_S(2) / 2, _S(2) / 2, 0),
             (-_S(2) / 2, -_S(2) / 2, 0), (0, 0, -1)),
}
# The nine edges of the bipyramid in template order (axial, three equatorial, axial).
BIPYRAMID_EDGES = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3), (1, 4), (2, 4), (3, 4))

# Angle between two neighbouring pairs of the ideal arrangement, in degrees. Five pairs have two
# different angles (90 and 120), so there is no entry.
IDEAL_ANGLE: dict[int, sp.Expr] = {
    2: sp.Integer(180), 3: sp.Integer(120), 4: 180 * sp.acos(_R(-1, 3)) / sp.pi, 6: sp.Integer(90),
}

_PEP = "人教版《化学 选择性必修2 物质结构与性质》第二章"
# formula -> {"textbook" | "measured": (degrees as a rational, where the number comes from)}
BOND_ANGLES: dict[str, dict[str, tuple[str, str]]] = {
    "NH3": {"textbook": ("107", _PEP)},
    "H2O": {"textbook": ("105", _PEP), "measured": ("209/2", "气态水分子的实验测定值")},
}

CAMERA_YAW, CAMERA_PITCH = -20.0, 18.0

# What a molecule is called in the structure chapter when the substance dictionary names the
# bulk substance instead (FIX3 §11): the textbook writes 氨分子, never 氨气分子. Looked up first.
STRUCTURE_ZH: dict[str, str] = {"NH3": "氨"}

MOL_ZH: dict[str, str] = {
    "BF3": "三氟化硼", "BCl3": "三氯化硼", "BBr3": "三溴化硼", "BeCl2": "氯化铍", "AlBr3": "溴化铝",
    "CF4": "四氟化碳", "CBr4": "四溴化碳", "SiF4": "四氟化硅", "PF3": "三氟化磷", "PBr3": "三溴化磷", "PF5": "五氟化磷",
    "AsH3": "砷化氢", "AsCl3": "三氯化砷", "H2Se": "硒化氢", "SCl2": "二氯化硫", "SeO3": "三氧化硒",
    "XeO3": "三氧化氙", "XeO4": "四氧化氙",
    "NH2^-": "氨基负离子", "BF4^-": "四氟硼酸根离子", "BH4^-": "硼氢根离子", "BO3^3-": "硼酸根离子",
    "SiO4^4-": "原硅酸根离子", "SiF6^2-": "六氟硅酸根离子", "AlF6^3-": "六氟合铝酸根离子", "AsO4^3-": "砷酸根离子",
    "SeO4^2-": "硒酸根离子", "IO4^-": "高碘酸根离子", "NO2^+": "硝酰阳离子", "CH3^+": "甲基正离子", "CH3^-": "甲基负离子",
}
