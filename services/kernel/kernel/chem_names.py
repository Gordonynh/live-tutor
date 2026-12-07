"""Chinese names for the chem kernel: elements 1-92 and the substances of school chemistry.

Pure data, hand-written for this project (docs/V02-ARCH.md §4.2). ``SPECIES_ZH`` is keyed by the
formula in the spelling ``chem_formula.parse`` normalises to (``Formula.ce``): brackets kept, the
hydrate dot written ``*``, charge as ``^n+`` / ``^n-``. A formula that is not listed is read as
its own text and the kernel records a warning; a neutral single atom (``Fe``, ``C``) falls back
to the element name.

``SOLUTION_ZH`` is what a species is called once the script tags it 浓 / 稀 / aq: the tag names
the solution (HCl(浓) is 浓盐酸, not 浓氯化氢).
"""

from __future__ import annotations

ELEMENT_ZH: dict[str, str] = {
    "H": "氢", "He": "氦", "Li": "锂", "Be": "铍", "B": "硼", "C": "碳", "N": "氮", "O": "氧", "F": "氟", "Ne": "氖",
    "Na": "钠", "Mg": "镁", "Al": "铝", "Si": "硅", "P": "磷", "S": "硫", "Cl": "氯", "Ar": "氩", "K": "钾", "Ca": "钙",
    "Sc": "钪", "Ti": "钛", "V": "钒", "Cr": "铬", "Mn": "锰", "Fe": "铁", "Co": "钴", "Ni": "镍", "Cu": "铜", "Zn": "锌",
    "Ga": "镓", "Ge": "锗", "As": "砷", "Se": "硒", "Br": "溴", "Kr": "氪", "Rb": "铷", "Sr": "锶", "Y": "钇", "Zr": "锆",
    "Nb": "铌", "Mo": "钼", "Tc": "锝", "Ru": "钌", "Rh": "铑", "Pd": "钯", "Ag": "银", "Cd": "镉", "In": "铟", "Sn": "锡",
    "Sb": "锑", "Te": "碲", "I": "碘", "Xe": "氙", "Cs": "铯", "Ba": "钡", "La": "镧", "Ce": "铈", "Pr": "镨", "Nd": "钕",
    "Pm": "钷", "Sm": "钐", "Eu": "铕", "Gd": "钆", "Tb": "铽", "Dy": "镝", "Ho": "钬", "Er": "铒", "Tm": "铥", "Yb": "镱",
    "Lu": "镥", "Hf": "铪", "Ta": "钽", "W": "钨", "Re": "铼", "Os": "锇", "Ir": "铱", "Pt": "铂", "Au": "金", "Hg": "汞",
    "Tl": "铊", "Pb": "铅", "Bi": "铋", "Po": "钋", "At": "砹", "Rn": "氡", "Fr": "钫", "Ra": "镭", "Ac": "锕", "Th": "钍",
    "Pa": "镤", "U": "铀",
}

SPECIES_ZH: dict[str, str] = {
    # ---- elementary substances (single atoms fall back to ELEMENT_ZH)
    "H2": "氢气", "O2": "氧气", "O3": "臭氧", "N2": "氮气", "F2": "氟气", "Cl2": "氯气", "Br2": "溴单质", "I2": "碘单质",
    "P4": "白磷", "S8": "硫单质",
    # ---- oxides and peroxides
    "H2O": "水", "H2O2": "过氧化氢", "CO": "一氧化碳", "CO2": "二氧化碳", "NO": "一氧化氮", "NO2": "二氧化氮",
    "N2O": "一氧化二氮", "N2O3": "三氧化二氮", "N2O4": "四氧化二氮", "N2O5": "五氧化二氮", "SO2": "二氧化硫",
    "SO3": "三氧化硫", "SiO2": "二氧化硅", "P2O5": "五氧化二磷", "ClO2": "二氧化氯", "Cl2O": "一氧化二氯",
    "Cl2O7": "七氧化二氯", "OF2": "二氟化氧", "Na2O": "氧化钠", "Na2O2": "过氧化钠", "K2O": "氧化钾", "KO2": "超氧化钾",
    "Li2O": "氧化锂", "MgO": "氧化镁", "CaO": "氧化钙", "CaO2": "过氧化钙", "BaO": "氧化钡", "BaO2": "过氧化钡",
    "Al2O3": "氧化铝", "FeO": "氧化亚铁", "Fe2O3": "氧化铁", "Fe3O4": "四氧化三铁", "CuO": "氧化铜", "Cu2O": "氧化亚铜",
    "ZnO": "氧化锌", "MnO2": "二氧化锰", "MnO": "一氧化锰", "Mn2O7": "七氧化二锰", "Cr2O3": "三氧化二铬",
    "CrO3": "三氧化铬", "PbO": "氧化铅", "PbO2": "二氧化铅", "Pb3O4": "四氧化三铅", "Ag2O": "氧化银", "HgO": "氧化汞",
    "TiO2": "二氧化钛", "V2O5": "五氧化二钒", "Co3O4": "四氧化三钴", "NiO": "氧化镍", "SnO2": "二氧化锡",
    # ---- acids and hydrides
    "HCl": "氯化氢", "HF": "氟化氢", "HBr": "溴化氢", "HI": "碘化氢", "H2S": "硫化氢", "H2SO4": "硫酸", "H2SO3": "亚硫酸",
    "HNO3": "硝酸", "HNO2": "亚硝酸", "H3PO4": "磷酸", "H3PO3": "亚磷酸", "H2CO3": "碳酸", "H2SiO3": "硅酸",
    "HClO": "次氯酸", "HClO2": "亚氯酸", "HClO3": "氯酸", "HClO4": "高氯酸", "HBrO": "次溴酸", "HIO3": "碘酸",
    "HCN": "氰化氢", "HMnO4": "高锰酸", "H2CrO4": "铬酸", "H2S2O3": "硫代硫酸", "H2C2O4": "草酸", "H3BO3": "硼酸",
    "NH3": "氨气", "PH3": "磷化氢", "SiH4": "硅烷", "N2H4": "肼", "NH2OH": "羟胺", "NaH": "氢化钠", "KH": "氢化钾",
    "CaH2": "氢化钙", "LiH": "氢化锂", "LiAlH4": "氢化铝锂", "NaBH4": "硼氢化钠",
    # ---- bases
    "NaOH": "氢氧化钠", "KOH": "氢氧化钾", "LiOH": "氢氧化锂", "Ca(OH)2": "氢氧化钙", "Ba(OH)2": "氢氧化钡",
    "Mg(OH)2": "氢氧化镁", "Al(OH)3": "氢氧化铝", "Fe(OH)2": "氢氧化亚铁", "Fe(OH)3": "氢氧化铁", "Cu(OH)2": "氢氧化铜",
    "Zn(OH)2": "氢氧化锌", "Mn(OH)2": "氢氧化锰", "Cr(OH)3": "氢氧化铬", "NH3*H2O": "一水合氨",
    # ---- halides
    "NaCl": "氯化钠", "KCl": "氯化钾", "LiCl": "氯化锂", "MgCl2": "氯化镁", "CaCl2": "氯化钙", "BaCl2": "氯化钡",
    "AlCl3": "氯化铝", "FeCl2": "氯化亚铁", "FeCl3": "氯化铁", "CuCl2": "氯化铜", "CuCl": "氯化亚铜", "ZnCl2": "氯化锌",
    "AgCl": "氯化银", "MnCl2": "氯化锰", "NH4Cl": "氯化铵", "HgCl2": "氯化汞", "SnCl2": "氯化亚锡", "SnCl4": "四氯化锡",
    "CrCl3": "氯化铬", "CoCl2": "氯化钴", "NiCl2": "氯化镍", "PbCl2": "氯化铅", "PCl3": "三氯化磷", "PCl5": "五氯化磷",
    "SiCl4": "四氯化硅", "CCl4": "四氯化碳", "TiCl4": "四氯化钛", "NCl3": "三氯化氮", "S2Cl2": "二氯化二硫",
    "ICl": "氯化碘", "NaBr": "溴化钠", "KBr": "溴化钾", "AgBr": "溴化银", "FeBr2": "溴化亚铁", "FeBr3": "溴化铁",
    "MgBr2": "溴化镁", "NaI": "碘化钠", "KI": "碘化钾", "AgI": "碘化银", "FeI2": "碘化亚铁", "CuI": "碘化亚铜",
    "NaF": "氟化钠", "CaF2": "氟化钙", "SF6": "六氟化硫", "NF3": "三氟化氮",
    # ---- sulfides, nitrides, carbides
    "Na2S": "硫化钠", "K2S": "硫化钾", "NaHS": "硫氢化钠", "FeS": "硫化亚铁", "FeS2": "二硫化亚铁", "CuS": "硫化铜",
    "Cu2S": "硫化亚铜", "CuFeS2": "二硫化亚铁铜", "ZnS": "硫化锌", "Ag2S": "硫化银", "PbS": "硫化铅", "HgS": "硫化汞",
    "MnS": "硫化锰", "CS2": "二硫化碳", "Mg3N2": "氮化镁", "Li3N": "氮化锂", "AlN": "氮化铝", "Si3N4": "氮化硅",
    "NaN3": "叠氮化钠", "CaC2": "碳化钙", "SiC": "碳化硅", "Al4C3": "碳化铝",
    # ---- sulfates and other sulfur oxo salts
    "Na2SO4": "硫酸钠", "K2SO4": "硫酸钾", "MgSO4": "硫酸镁", "CaSO4": "硫酸钙", "BaSO4": "硫酸钡", "Al2(SO4)3": "硫酸铝",
    "FeSO4": "硫酸亚铁", "Fe2(SO4)3": "硫酸铁", "CuSO4": "硫酸铜", "ZnSO4": "硫酸锌", "MnSO4": "硫酸锰",
    "Ag2SO4": "硫酸银", "PbSO4": "硫酸铅", "NiSO4": "硫酸镍", "CoSO4": "硫酸钴", "Cr2(SO4)3": "硫酸铬",
    "Li2SO4": "硫酸锂", "(NH4)2SO4": "硫酸铵", "NaHSO4": "硫酸氢钠", "KHSO4": "硫酸氢钾", "NH4HSO4": "硫酸氢铵",
    "KAl(SO4)2": "硫酸铝钾", "KAl(SO4)2*12H2O": "明矾", "CuSO4*5H2O": "五水合硫酸铜", "FeSO4*7H2O": "七水合硫酸亚铁",
    "(NH4)2Fe(SO4)2": "硫酸亚铁铵", "NH4Fe(SO4)2": "硫酸铁铵", "Na2SO3": "亚硫酸钠", "K2SO3": "亚硫酸钾",
    "NaHSO3": "亚硫酸氢钠", "CaSO3": "亚硫酸钙", "BaSO3": "亚硫酸钡", "(NH4)2SO3": "亚硫酸铵", "NH4HSO3": "亚硫酸氢铵",
    "Na2S2O3": "硫代硫酸钠", "Na2S2O3*5H2O": "五水合硫代硫酸钠", "Na2S2O4": "连二亚硫酸钠", "Na2S2O5": "焦亚硫酸钠",
    "Na2S4O6": "连四硫酸钠", "Na2S2O8": "过二硫酸钠", "K2S2O8": "过二硫酸钾", "(NH4)2S2O8": "过二硫酸铵",
    # ---- nitrates and nitrites
    "NaNO3": "硝酸钠", "KNO3": "硝酸钾", "AgNO3": "硝酸银", "Cu(NO3)2": "硝酸铜", "Fe(NO3)2": "硝酸亚铁",
    "Fe(NO3)3": "硝酸铁", "Al(NO3)3": "硝酸铝", "Mg(NO3)2": "硝酸镁", "Zn(NO3)2": "硝酸锌", "Ba(NO3)2": "硝酸钡",
    "Ca(NO3)2": "硝酸钙", "Pb(NO3)2": "硝酸铅", "Hg(NO3)2": "硝酸汞", "Mn(NO3)2": "硝酸锰", "NH4NO3": "硝酸铵",
    "NaNO2": "亚硝酸钠", "KNO2": "亚硝酸钾", "NH4NO2": "亚硝酸铵",
    # ---- carbonates
    "Na2CO3": "碳酸钠", "NaHCO3": "碳酸氢钠", "K2CO3": "碳酸钾", "KHCO3": "碳酸氢钾", "Li2CO3": "碳酸锂",
    "CaCO3": "碳酸钙", "Ca(HCO3)2": "碳酸氢钙", "MgCO3": "碳酸镁", "BaCO3": "碳酸钡", "FeCO3": "碳酸亚铁",
    "CuCO3": "碳酸铜", "ZnCO3": "碳酸锌", "MnCO3": "碳酸锰", "Ag2CO3": "碳酸银", "(NH4)2CO3": "碳酸铵",
    "NH4HCO3": "碳酸氢铵", "Cu2(OH)2CO3": "碱式碳酸铜",
    # ---- oxo salts of Mn, Cr, Fe and the halogens
    "KMnO4": "高锰酸钾", "NaMnO4": "高锰酸钠", "K2MnO4": "锰酸钾", "K2Cr2O7": "重铬酸钾", "Na2Cr2O7": "重铬酸钠",
    "(NH4)2Cr2O7": "重铬酸铵", "K2CrO4": "铬酸钾", "Na2CrO4": "铬酸钠", "NaCrO2": "亚铬酸钠", "PbCrO4": "铬酸铅", "Ag2CrO4": "铬酸银",
    "Fe(CrO2)2": "亚铬酸亚铁", "FeCr2O4": "亚铬酸亚铁", "FeOOH": "羟基氧化铁", "Hg2Cl2": "氯化亚汞", "CuH": "氢化亚铜",
    "Pb(CH3COO)2": "醋酸铅",
    "K2FeO4": "高铁酸钾", "Na2FeO4": "高铁酸钠", "KClO3": "氯酸钾", "NaClO3": "氯酸钠", "KClO4": "高氯酸钾",
    "NaClO4": "高氯酸钠", "NaClO": "次氯酸钠", "KClO": "次氯酸钾", "Ca(ClO)2": "次氯酸钙", "NaClO2": "亚氯酸钠",
    "KIO3": "碘酸钾", "NaIO3": "碘酸钠", "KBrO3": "溴酸钾", "NaBrO3": "溴酸钠",
    # ---- silicates, phosphates, aluminates, battery materials
    "Na2SiO3": "硅酸钠", "CaSiO3": "硅酸钙", "Na3PO4": "磷酸钠", "Ca3(PO4)2": "磷酸钙", "NaH2PO4": "磷酸二氢钠",
    "Na2HPO4": "磷酸氢二钠", "NH4H2PO4": "磷酸二氢铵", "FePO4": "磷酸铁", "LiFePO4": "磷酸亚铁锂", "LiCoO2": "钴酸锂",
    "LiMn2O4": "锰酸锂", "NaAlO2": "偏铝酸钠", "KAlO2": "偏铝酸钾", "Na[Al(OH)4]": "四羟基合铝酸钠",
    # ---- cyanides, thiocyanates, complexes
    "NaCN": "氰化钠", "KCN": "氰化钾", "KSCN": "硫氰化钾", "NH4SCN": "硫氰化铵", "Fe(SCN)3": "硫氰化铁",
    "K3[Fe(CN)6]": "铁氰化钾", "K4[Fe(CN)6]": "亚铁氰化钾", "[Ag(NH3)2]OH": "氢氧化二氨合银",
    "[Cu(NH3)4]SO4": "硫酸四氨合铜", "CO(NH2)2": "尿素",
    # ---- organic compounds that turn up in redox questions
    "CH4": "甲烷", "C2H6": "乙烷", "C3H8": "丙烷", "C2H4": "乙烯", "C2H2": "乙炔", "C6H6": "苯", "CH3OH": "甲醇",
    "C2H5OH": "乙醇", "CH3CH2OH": "乙醇", "HCHO": "甲醛", "CH3CHO": "乙醛", "HCOOH": "甲酸", "CH3COOH": "乙酸",
    "CH3COONa": "乙酸钠", "CH3COONH4": "乙酸铵", "CH3COOC2H5": "乙酸乙酯", "HCOONa": "甲酸钠", "C6H12O6": "葡萄糖",
    "C6H5OH": "苯酚", "CH3Cl": "一氯甲烷", "CHCl3": "三氯甲烷", "C2H5Br": "溴乙烷", "CH3COCH3": "丙酮",
    "Na2C2O4": "草酸钠", "CaC2O4": "草酸钙",
    # ---- cations
    "H^+": "氢离子", "H3O^+": "水合氢离子", "Li^+": "锂离子", "Na^+": "钠离子", "K^+": "钾离子", "Mg^2+": "镁离子",
    "Ca^2+": "钙离子", "Ba^2+": "钡离子", "Al^3+": "铝离子", "Fe^2+": "亚铁离子", "Fe^3+": "铁离子", "Cu^2+": "铜离子",
    "Cu^+": "亚铜离子", "Zn^2+": "锌离子", "Ag^+": "银离子", "Mn^2+": "锰离子", "Cr^3+": "铬离子", "Pb^2+": "铅离子",
    "Hg^2+": "汞离子", "Sn^2+": "亚锡离子", "Sn^4+": "锡离子", "Co^2+": "钴离子", "Ni^2+": "镍离子", "NH4^+": "铵根离子",
    "[Ag(NH3)2]^+": "二氨合银离子", "[Cu(NH3)4]^2+": "四氨合铜离子",
    # ---- anions
    "OH^-": "氢氧根离子", "F^-": "氟离子", "Cl^-": "氯离子", "Br^-": "溴离子", "I^-": "碘离子", "I3^-": "碘三离子",
    "S^2-": "硫离子", "O^2-": "氧离子", "O2^2-": "过氧根离子", "HS^-": "硫氢根离子", "SO4^2-": "硫酸根离子",
    "SO3^2-": "亚硫酸根离子", "HSO4^-": "硫酸氢根离子", "HSO3^-": "亚硫酸氢根离子", "S2O3^2-": "硫代硫酸根离子",
    "S2O8^2-": "过二硫酸根离子", "S4O6^2-": "连四硫酸根离子", "NO3^-": "硝酸根离子", "NO2^-": "亚硝酸根离子",
    "CO3^2-": "碳酸根离子", "HCO3^-": "碳酸氢根离子", "PO4^3-": "磷酸根离子", "HPO4^2-": "磷酸氢根离子",
    "H2PO4^-": "磷酸二氢根离子", "ClO^-": "次氯酸根离子", "ClO2^-": "亚氯酸根离子", "ClO3^-": "氯酸根离子",
    "ClO4^-": "高氯酸根离子", "BrO3^-": "溴酸根离子", "IO3^-": "碘酸根离子", "MnO4^-": "高锰酸根离子",
    "MnO4^2-": "锰酸根离子", "Cr2O7^2-": "重铬酸根离子", "CrO4^2-": "铬酸根离子", "CrO2^-": "亚铬酸根离子",
    "FeO4^2-": "高铁酸根离子", "AlO2^-": "偏铝酸根离子", "[Al(OH)4]^-": "四羟基合铝酸根离子", "SiO3^2-": "硅酸根离子",
    "CH3COO^-": "乙酸根离子", "C2O4^2-": "草酸根离子", "HC2O4^-": "草酸氢根离子", "CN^-": "氰根离子",
    "SCN^-": "硫氰根离子", "[Fe(CN)6]^3-": "铁氰根离子", "[Fe(CN)6]^4-": "亚铁氰根离子",
}

SOLUTION_ZH: dict[str, str] = {
    "HCl": "盐酸", "H2SO4": "硫酸", "HNO3": "硝酸", "H3PO4": "磷酸", "HF": "氢氟酸", "HBr": "氢溴酸", "HI": "氢碘酸",
    "H2S": "氢硫酸", "CH3COOH": "醋酸", "NH3": "氨水", "NH3*H2O": "氨水", "NaOH": "氢氧化钠溶液", "KOH": "氢氧化钾溶液",
    "H2O2": "双氧水",
}
STRENGTH_TAGS = ("浓", "稀")  # read in front of the solution name; "aq" names the solution without a prefix
