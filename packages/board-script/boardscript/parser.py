"""``parse(text) -> Script``: line-oriented reader for ``.bs`` files (MVP-ARCH §4.1, §9.2;
figure kinds ``plot2d`` and ``chem``: docs/V02-ARCH.md §2; ``pedigree`` and ``mol3d``:
docs/V03-ARCH.md §2; v0.5: ``tier`` / ``aim`` / ``brief``, figure kinds ``calc`` / ``line1d`` /
``diagram``, the verbs ``tab`` / ``pic``, ``mark #tag``, ``jot term`` / ``quote``, ``#tag``, ``chain=`` and
inline emphasis: docs/V05-ARCH.md §2.3, docs/handoff/V05-A.md; v0.6: ``poll`` blocks with ``+ - =`` lines and
``opt … why=``, the verbs ``swap`` / ``wipe`` / ``page``, and the ``% <calc statement>`` lines of a live answer:
docs/V05-ARCH.md §3.3, §3.4, §4.4, docs/handoff/V06-A.md; v0.8: the figure kind ``plane2d``, the plot2d slider
``param a in [lo, hi] step s [= v]``, units after a calc value (``let v0 = 20 m/s``, ``var t pos s``,
``check v == 20 m/s``) and ``pic gen := 图注``: docs/V05-ARCH.md §2.3, docs/handoff/V08-0.md).

Each line is classified by its head word; structured lines are parsed with the Lark grammar in
``grammar.lark`` and every name is then checked against a whitelist. Nothing is evaluated.
All syntax errors of a file are collected and raised together as one ``ScriptError``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from lark import Lark, Token, Tree
from lark.exceptions import UnexpectedCharacters, UnexpectedEOF, UnexpectedInput, UnexpectedToken

from pydantic import TypeAdapter

from collections.abc import Mapping

from contracts import AnyScene, CalcScene, Call, ConstDecl, Fact

from .errors import Diag, ScriptError
from .nodes import SLOT_FORMATS, Action, CalcImport, Cue, FigBlock, Marked, Opt, Part, PollBlock, Ref, Say, Script, Section, Slot

# Figure kinds this parser / compiler implements (docs/V02-ARCH.md §2, docs/V03-ARCH.md §2). Each
# kind has its own model-layer statements (``KIND_HEADS``), measures and predicates; the
# presentation layer is shared.
FIG_KINDS = frozenset({"solid3d", "plot2d", "chem", "pedigree", "mol3d", "calc", "line1d", "diagram", "plane2d"})
# v0.5: the exact-tier template figures; v0.8 adds plane2d (V05-ARCH §2.1). tutor/prep/generate.py keeps a copy.
TEMPLATE_KINDS = frozenset({"solid3d", "plot2d", "chem", "pedigree", "mol3d", "plane2d"})
TIERS = ("exact", "general")  # v0.5 header `tier <name>`; exact when absent

TEMPLATES = {"pyramid", "prism", "cube", "cuboid", "bipyramid", "cylinder", "cone", "frustum"}
ROUND_TEMPLATES = {"cylinder", "cone", "frustum"}  # 2026-12: solids of revolution (rims, generatrices, lateral nets)
SOLID_KEYS = {"apex", "apex2", "base", "over", "height", "depth", "top", "slant", "rim", "rim2"}
RIM_KEYS = ("rim", "rim2")  # points on the base / top circle with their angle in degrees: rim=A(0),B(180)
BASES = {"square", "rect", "rtri", "regtri", "circle"}
CONSTRUCTORS = {"mid", "foot", "meet", "divide"}
MEASURES = {"len", "ang", "dihedral", "line_plane", "line_line", "dist", "volume", "area", "cos", "sin", "tan",
            "lateral", "slant", "arc"}
PREDICATES = {"perp", "parallel", "coplanar", "eq"}
OBJECTS = {"plane", "face"}
GEOM_FNS = BASES | CONSTRUCTORS | MEASURES | PREDICATES | OBJECTS
SCALAR_FNS = {"sqrt"}

# ---- plot2d (V02-ARCH §2.1). Arguments are leaves: names and scalar expressions, never nested calls.
FUNC_FNS = {"sqrt", "exp", "ln", "sin", "cos", "tan", "abs"}  # allowed inside a function body
FUNC_NAME_RE = re.compile(r"[a-z][0-9]*")
PLOT_RESERVED = {"x", "lo", "hi", "span", "pi", "e"}
PLOT_MEASURES = {"expr", "factored", "root", "value", "val", "piece", "incr", "decr", "interval", "max", "min",
                 "argmax", "argmin"}
PLOT_PREDICATES = {"pos", "neg", "rising", "falling", "localmax", "localmin", "eq"}

# ---- chem (V02-ARCH §2.2)
CHEM_MEASURES = {"ox", "gain", "loss", "lcm", "coef", "transfer", "atoms", "val", "equation"}
CHEM_PREDICATES = {"reduced", "oxidized", "oxidant", "reductant", "conserved", "balanced", "eq"}
CHEM_RESERVED = {"left", "right"}
ARROW_RE = re.compile(r"\s(->|<=>|=)\s")
_FORMULA = r"(?:[A-Z][a-z]?\d*|\(|\)\d*|\[|\]\d*)+(?:\^\d*[+-])?"
SPECIES_RE = re.compile(r"(%s)(?:\(([一-鿿]+|aq|s|l|g)\))?(?:\s+([\^v]))?" % _FORMULA)
FORMULA_TOKEN_RE = re.compile(r"([A-Z][a-z]?)(\d*)|[(\[]|[)\]]\d*")
STATES = {"^": "gas", "v": "ppt", None: None}

# ---- pedigree (V03-ARCH §2.1). Individuals, genotypes, events and modes are leaves of flat calls.
IND_ID = r"(?:I|II|III|IV|V)[1-9][0-9]?"  # generation numeral + number within the generation
IND_ID_RE = re.compile(IND_ID)
SEXES = ("male", "female", "unknown")
PHENOS = ("normal", "affected", "unknown")
IND_KEYS = ("of", "geno", "carrier")
MODES = ("AD", "AR", "XD", "XR", "Y")
EVENT_WORDS = ("affected", "normal", "carrier", "male", "female")
GENO_SHAPE_RE = re.compile(r"[A-Za-z]{2}|X[A-Za-z]X[A-Za-z]|X[A-Za-z]Y")  # the letters are checked against `gene`
PED_MEASURES = {"geno", "prob", "cond", "share", "val"}
PED_PREDICATES = {"recessive", "dominant", "autosomal", "xlinked", "excluded", "mode", "genotype", "eq"}

# ---- mol3d (V03-ARCH §2.2)
MOL_RE = re.compile(_FORMULA)  # one molecule or ion, written like a chem species; no tag, no ^ / v
MOL_MEASURES = {"sigma", "valence", "need", "lone", "pairs", "hybrid", "angle", "ideal"}
MOL_PREDICATES = {"shape", "model", "polar", "nonpolar", "lt", "eq"}
SHAPES = ("linear", "trigonal", "bent", "tetra", "pyramid", "bipyramid", "octa")
MODELS = ("linear", "trigonal", "tetra", "bipyramid", "octa")  # the shapes that are also a VSEPR model
ANGLE_SOURCES = ("measured",)  # angle(<molecule>, measured): the value of the experiment

# Signatures of the v0.3 operators: (kinds of the fixed arguments, kind of the optional tail).
# I individual, G genotype, E event, T cross table, W mode, S scalar expression over earlier asks,
# M molecule id, H shape id, V VSEPR model id, A an earlier ask (its name, not an expression: the
# molecule kernel compares two asks), K a keyword of ANGLE_SOURCES. A tail "E*" takes any number
# of further events, "K?" at most one keyword. The parser checks the number of arguments
# (a syntax error on that line); what each argument refers to is rule 1 of the compiler.
PED_SIG: dict[str, tuple[str, str]] = {
    "cross": ("GG", ""),
    "geno": ("I", ""), "prob": ("IE", "E*"), "cond": ("IEE", "E*"), "share": ("TE", "E*"), "val": ("S", ""),
    "recessive": ("", ""), "dominant": ("", ""), "autosomal": ("", ""), "xlinked": ("", ""),
    "excluded": ("W", ""), "mode": ("W", ""), "genotype": ("IG", ""), "eq": ("SS", ""),
}
MOL_SIG: dict[str, tuple[str, str]] = {
    "sigma": ("M", ""), "valence": ("M", ""), "need": ("M", ""), "lone": ("M", ""), "pairs": ("M", ""),
    "hybrid": ("M", ""), "angle": ("M", "K?"), "ideal": ("M", ""),
    "shape": ("MH", ""), "model": ("MV", ""), "polar": ("M", ""), "nonpolar": ("M", ""), "lt": ("AA", ""),
    "eq": ("AA", ""),
}

# ---- calc (V05-ARCH §2.3.1). Expressions are written back as text; the kernel parses them with its whitelist.
VAR_DOMAINS = ("real", "int", "pos", "nonneg")
VAR_NAME_RE = re.compile(r"[a-z][0-9]*")
CALC_FUNC_NAME_RE = re.compile(r"[A-Za-z][0-9]*")
CALC_FNS = FUNC_FNS | {"asin", "acos", "atan", "floor", "ceil", "choose", "perm", "fact", "gcd", "lcm"}
CALC_TOP = {"value", "solve", "roots", "factored", "expand", "simplify", "sum", "prod", "limit", "deriv", "integral",
            "interval"}  # only as the outermost call of an `ask`
CALC_RELS = {"eq", "lt", "le", "gt", "ge", "any", "all"}  # relations: arguments of a top-level operator or of holds
CALC_PREDICATES = {"holds"}
CALC_RESERVED = CALC_FNS | CALC_TOP | CALC_RELS | CALC_PREDICATES | {"e", "pi", "inf"}

# ---- calc units (v0.8, WP8-H): a unit written after a value, `let v0 = 20 m/s`. These are the words the parser
# accepts; kernel/calc_units.py maps each to a sympy.physics.units quantity. ASCII only (um, uF, ohm). No `t`
# (tonne): `v0 t` would silently read as a mass instead of failing as a missing `*`.
UNIT_WORDS = frozenset({
    "m", "km", "cm", "mm", "um", "nm",  # length
    "kg", "g", "mg",  # mass
    "s", "ms", "min", "h",  # time
    "N", "kN", "J", "kJ", "MJ", "eV", "W", "kW",  # force, energy, power
    "Pa", "kPa", "MPa",  # pressure
    "C", "V", "kV", "mV", "A", "mA", "ohm", "F", "uF", "T", "Wb", "Hz",  # electricity and magnetism
    "K", "mol", "mmol", "L", "mL", "rad",  # temperature, amount, volume, angle
})
UNIT_RE = re.compile(r"([A-Za-z]+)(?:\^(-?[1-9][0-9]*))?")
UNIT_SEP_RE = re.compile(r"\s*([*/·])\s*")

# ---- plot2d slider (v0.8, WP8-E)
SLIDER_MAX = 41  # values lo, lo+step, …, hi; the kernel refuses more (the script must take a larger step)

# ---- plane2d (v0.8, TEACH §20.3 as adapted in V05-ARCH §2.3; kernel WP8-C, compiler entities WP8-D)
PLANE_CONSTRUCTORS = {"mid", "foot", "meet", "divide", "touch"}
PLANE_CONSTRUCTOR_KW = {"meet": {"pick", "other", "near"}, "touch": {"pick", "other", "near"}, "divide": {"t"}}
PLANE_MEASURES = {"len", "ang", "dist", "area", "slope", "radius", "xof", "yof", "cos", "sin", "tan", "val"}
PLANE_PREDICATES = {"perp", "parallel", "eq", "collinear", "concyclic", "on", "tangent"}
PLANE_SHAPES = {"circle": {"r"}, "implicit": set()}  # right side of `circ` / `curve`, and its keywords
PLANE_RESERVED = {"x", "y", "e", "pi", "axes", "all"}  # not a name of a circle, curve, angle, ask or prove

# ---- line1d (V05-ARCH §2.3.2)
FACT_REF_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)(?::([1-9][0-9]*))?")
LINE_LEAVES = {"inf", "pi", "e"}  # the only names a literal end or point may contain

# ---- diagram (V05-ARCH §2.3.3)
DIAGRAM_ITEMS = ("box", "oval", "line", "arrow", "poly", "arc", "angle", "label")
_NUM = r"-?\d+(?:\.\d+)?"
DIAGRAM_TOKEN_RE = re.compile(
    rf'\s*(?:\(\s*({_NUM})\s*,\s*({_NUM})\s*\)|"([^"]*)"|({_NUM})(?![\w.])|([A-Za-z_][A-Za-z0-9_]*))')

VERBS = {"jot", "eq", "show", "pulse", "mark", "meas", "view", "grid", "tab", "pic", "swap", "wipe", "page"}
PIC_CAPTION_MAX = 40  # v0.8 `pic gen := 图注`: characters of the caption
ROLES = {"headline", "derive", "remark", "conclusion", "term", "quote"}
STYLES = {"rule", "ring", "frame", "shade", "bar"}  # material marks
MARK_STYLES = ("stress", "shade", "rule", "ring")  # v0.5: inline emphasis and `mark #tag`
TAB_STYLES = ("table", "pair")  # v0.5: `tab [style]`, table when absent
EMPHASIS = {"**": ("stress", "**"), "==": ("shade", "=="), "__": ("rule", "__"), "[[": ("ring", "]]")}  # opener -> (mark, closer)
TAG_RE = re.compile(r"#([A-Za-z_][A-Za-z0-9_]*)")
CHAIN_RE = re.compile(r"chain=([A-Za-z_][A-Za-z0-9_]*)")
TAG_MARK_RE = re.compile(r'#([A-Za-z_][A-Za-z0-9_]*)(?:\s+~"([^"]*)")?(?:\s+([A-Za-z_]+))?\s*(?::=(.*))?')
# ---- poll (V05-ARCH §3.4, v0.6)
POLL_KINDS = ("open", "choice")
POLL_GROUPS = {">": "ask", "+": "right", "-": "hint", "=": "reveal"}  # line mark -> PollBlock list
POLL_GROUP_ZH = {"ask": "> 行（问题）", "right": "+ 行（答对时说的话）", "hint": "- 行（提示）", "reveal": "= 行（揭晓答案）"}
OPT_LETTERS = "ABCD"
POLL_WAIT = (5, 120)  # seconds a `wait=` may give
_VALUE = r"\{[^{}]*\}|\$[^$]*\$"  # a slot or a $…$ LaTeX value
POLL_ARG_RE = re.compile(rf"\s*(?:after=(\S*)|wait=(\S*)|expect=({_VALUE}|\S*)|(\S+))")
OPT_RE = re.compile(rf"([A-Za-z])\s+({_VALUE})(?:\s+why=(.*))?")

# ---- live answer (V05-ARCH §3.3, v0.6): `% <calc statement>` lines before the first sentence of a qa branch
LIVE_FIG = "Z"  # name of the calc block the `% ` lines make
IMPORT_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)")

KIND_HEADS = {  # model-layer statements per figure kind, in the order they are listed to the author
    "solid3d": ("solid", "param", "let", "seg", "ask", "prove", "check"),
    "plot2d": ("func", "param", "span", "let", "ask", "prove", "check"),  # param: v0.8 slider
    "chem": ("rxn", "ask", "prove", "check"),
    "pedigree": ("gene", "ind", "mate", "mode", "let", "ask", "prove", "check"),
    "mol3d": ("mol", "ask", "prove", "check"),
    "calc": ("var", "func", "let", "ask", "prove", "check"),
    "line1d": ("from", "span", "pt"),
    "diagram": ("pt", *DIAGRAM_ITEMS),
    "plane2d": ("axes", "pt", "net", "let", "seg", "line", "tri", "poly", "circ", "curve", "angle", "ask", "prove",
                "check"),
}
MODEL_HEADS = {head for heads in KIND_HEADS.values() for head in heads}

# ---- drawing in a live answer (v1.1, docs/V11-ARCH.md §3): header lines inside the `% ` block of a `qa live<k>`
# branch. `% on F` adds statements to the lesson figure F, `% fig Y <kind>` draws a new figure named Y, `% calc` goes
# back to the calc block Z (the lines before any header are Z's, as in v0.6). None of this enters KIND_HEADS:
# cheatsheet("model") is built from it, and the prep prompts must not change.
LIVE_QA_RE = re.compile(r"live\d+")  # the id of a live answer's qa branch (the pattern of general.is_live_qa)
LIVE_NEW = "Y"  # name of the figure a live answer draws anew (reserved like LIVE_FIG)
LIVE_HEADERS = ("on", "fig", "calc")
LIVE_ADD_HEADS = {  # statements a live answer may add to a lesson figure (§3.2) or write after the first line of Y
    "solid3d": ("let", "seg", "ask", "prove"),
    "plane2d": ("let", "seg", "line", "tri", "poly", "circ", "angle", "ask", "prove"),
}
LIVE_NEW_KINDS = {"plane2d": ("flat", "net"), "solid3d": ("solid",)}  # kind of Y -> the statement Y begins with (§3.3)
LIVE_ONLY_HEADS = {"plane2d": ("flat",)}  # statements parsed only in a live drawing block (§3.4)
LIVE_BLOCK_MAX = 20  # `% ` lines of one answer, header and calc lines included (§3.5)
LIVE_DRAW_MAX = 16  # drawing statements of one answer (headers not counted)
LIVE_FIG_MAX = 10  # drawing statements under one header
LIVE_NAME_RE = re.compile(r"z[A-Za-z0-9_]*")  # names of the asks / proves a live answer draws
# the statement a fig block cannot do without ("a 或 b": one of them)
REQUIRED = {"solid3d": "solid", "plot2d": "func", "chem": "rxn", "pedigree": "ind", "mol3d": "mol", "calc": "ask",
            "line1d": "from 或 span", "diagram": " 或 ".join(DIAGRAM_ITEMS), "plane2d": "pt 或 net"}
# where the scene keeps it (default: its own name)
_REQUIRED_KEY = {"func": "funcs", "ind": "inds", "mol": "mols", "ask": "asks", "from": "sets", "span": "sets", "pt": "pts",
                 **{head: "items" for head in DIAGRAM_ITEMS}}
_FACT_KINDS = TEMPLATE_KINDS | {"calc"}  # kinds whose scene has asks / proves / checks

POINT = r"[A-Z][0-9]*'*"  # 2026-12: primes name the moved copy of a vertex in an unfolded net (D', A1'')
POINT_RE = re.compile(POINT)
POINTS_RE = re.compile(f"(?:{POINT})+")
NAME_RE = re.compile(r"[a-z_][A-Za-z0-9_]*")
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_ID = r"[A-Za-z_][A-Za-z0-9_]*"
SLOT_RE = re.compile(r"\{([=?])(%s)\.(%s)(?::(%s))?\}" % (_ID, _ID, _ID))
SAY_RE = re.compile(r"@(\d+)|" + SLOT_RE.pattern)
ACTION_RE = re.compile(r"@(\d+)\s+([A-Za-z_]+)\s*(.*)")

STARTS = ["m_fig", "m_solid", "m_param", "m_def", "m_seg", "m_check", "m_func", "m_span", "m_var", "m_expr",
          "m_slider", "m_pt", "a_refs", "a_mark", "a_view", "a_grid"]


_SCENE = TypeAdapter(AnyScene)


class _Bad(Exception):
    """A problem on the current line (turned into a Diag by ``parse``)."""


@lru_cache(maxsize=1)
def _lark() -> Lark:
    grammar = Path(__file__).with_name("grammar.lark").read_text(encoding="utf-8")
    return Lark(grammar, parser="lalr", start=STARTS, maybe_placeholders=True)


def split_points(s: str) -> list[str] | None:
    """``"A1M"`` → ``["A1", "M"]``; None when ``s`` is not a run of point names."""
    return POINT_RE.findall(s) if POINTS_RE.fullmatch(s) else None


def _tree(start: str, src: str) -> Tree:
    try:
        return _lark().parse(src, start=start)
    except UnexpectedEOF:
        raise _Bad(f"这一行不完整：「{src}」") from None
    except UnexpectedToken as e:
        if e.token.type == "$END":
            raise _Bad(f"这一行不完整：「{src}」") from None
        raise _Bad(f"语法错误：「{e.token}」不该出现在这里（「{src}」第 {e.column} 列）") from None
    except UnexpectedCharacters as e:
        raise _Bad(f"语法错误：不认识的字符「{src[e.pos_in_stream]}」（「{src}」第 {e.column} 列）") from None
    except UnexpectedInput as e:  # pragma: no cover - other Lark input errors
        raise _Bad(f"语法错误：{e}") from None


# ---------------------------------------------------------------- expressions

_OPS = {"add": "+", "sub": "-", "mul": "*", "div": "/", "pow": "**"}


def _scalar(node: Tree | Token, fns: set[str] = SCALAR_FNS) -> str:
    """Write a scalar expression back as text (``2*pi/3``, ``sqrt(6)/3``, ``x**3-3*x+1``); no
    geometry inside. ``fns``: the functions that may be called in it."""
    if isinstance(node, Token):
        return str(node)
    if node.data in _OPS:
        a, b = node.children
        return f"{_scalar(a, fns)}{_OPS[node.data]}{_scalar(b, fns)}"
    if node.data == "neg":
        return f"-{_scalar(node.children[0], fns)}"
    if node.data == "paren":
        return f"({_scalar(node.children[0], fns)})"
    fn, args, kws = node.children  # call
    if fn not in fns or kws is not None or args is None:
        raise _Bad(f"算式里不能用「{fn}(…)」，可用的函数：{'、'.join(sorted(fns))}")
    return f"{fn}({','.join(_scalar(a, fns) for a in args.children)})"


def _flat_call(node: Tree | Token, allowed: set[str], what: str, fns: set[str]) -> Call:
    """A v0.2 call (plot2d / chem): ``fn(leaf, …)`` where every argument is written back as a
    string — a name (``f``, ``span``, ``KMnO4``) or a scalar expression (``lo**3``, ``nHCl-clox``)."""
    if not (isinstance(node, Tree) and node.data == "call") or node.children[0] in fns:
        raise _Bad(f"{what} 的右边必须是一个算子调用（{'、'.join(sorted(allowed))}）")
    fn, args, kws = node.children
    if fn not in allowed:
        raise _Bad(f"{what} 这里不能用「{fn}(…)」，可用：{'、'.join(sorted(allowed))}")
    if kws is not None:
        raise _Bad(f"「{fn}(…)」不带「;」后面的命名参数")
    return Call(fn=str(fn), args=[_scalar(a, fns) for a in (args.children if args else [])])


def _term(node: Tree | Token, allowed: set[str]) -> str | Call:
    """An argument: a leaf name, a geometry ``Call`` from ``allowed``, or a scalar expression."""
    if isinstance(node, Tree) and node.data == "call" and node.children[0] not in SCALAR_FNS:
        fn, args, kws = node.children
        if fn not in GEOM_FNS:
            raise _Bad(f"未知的算子「{fn}」")
        if fn not in allowed:
            raise _Bad(f"这里不能用「{fn}(…)」，可用：{'、'.join(sorted(allowed))}")
        inner = OBJECTS | MEASURES
        kw = {str(k.children[0]): _scalar(k.children[1]) for k in (kws.children if kws else [])}
        return Call(fn=str(fn), args=[_term(a, inner) for a in (args.children if args else [])], kw=kw)
    return _scalar(node)


def _call(node: Tree | Token, allowed: set[str], what: str) -> Call:
    term = _term(node, allowed)
    if not isinstance(term, Call):
        raise _Bad(f"{what} 的右边必须是一个算子调用（{'、'.join(sorted(allowed))}）")
    return term


# ---------------------------------------------------------------- model layer


def _model_line(head: str, rest: str, no: int, fig: dict) -> None:
    kind = fig["kind"]
    if head not in KIND_HEADS[kind]:
        raise _Bad(f"{kind} 的图里不能写「{head}」，可用的语句：{' '.join(KIND_HEADS[kind])}")
    if kind == "plot2d":
        _plot_line(head, rest, no, fig)
    elif kind == "chem":
        _chem_line(head, rest, no, fig)
    elif kind == "pedigree":
        _ped_line(head, rest, no, fig)
    elif kind == "mol3d":
        _mol_line(head, rest, no, fig)
    elif kind == "calc":
        _calc_line(head, rest, no, fig)
    elif kind == "line1d":
        _line1d_line(head, rest, no, fig)
    elif kind == "diagram":
        _diagram_line(head, rest, no, fig)
    elif kind == "plane2d":
        _plane_line(head, rest, no, fig)
    else:
        _solid_line(head, rest, no, fig)


def _def(head: str, rest: str) -> tuple[str, Tree | Token]:
    """``<name> = <expr>`` of an ``ask`` / ``prove`` line; the name starts with a lower-case letter."""
    name, expr = _tree("m_def", rest).children
    if not NAME_RE.fullmatch(name):
        raise _Bad(f"{head} 的名字应以小写字母开头，而不是「{name}」")
    return str(name), expr


def _check(rest: str, no: int, fig: dict, fns: set[str] = SCALAR_FNS) -> None:
    name, expr = _tree("m_check", rest).children
    fig["checks"].append({"name": str(name), "expr": _scalar(expr, fns), "line": no})


def _plot_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``plot2d`` figure (V02-ARCH §2.1)."""
    if head == "func":
        name, var, body = _tree("m_func", rest).children
        if not FUNC_NAME_RE.fullmatch(name) or name in PLOT_RESERVED:
            raise _Bad(f"函数名是一个小写字母加可选数字（x、e 除外），而不是「{name}」")
        if var != "x":
            raise _Bad(f"func 的自变量固定写 x，而不是「{var}」")
        fig["funcs"].append({"name": str(name), "var": "x", "expr": _scalar(body, FUNC_FNS), "line": no})
    elif head == "param":
        _slider_line(rest, no, fig)
    elif head == "span":
        if fig["span"] is not None:
            raise _Bad("一个 fig 只能有一行 span")
        lbr, lo, hi, rbr = _tree("m_span", rest).children
        fig["span"] = {"lo": _scalar(lo, FUNC_FNS), "hi": _scalar(hi, FUNC_FNS),
                       "closed": [lbr.data == "closed", rbr.data == "closed"], "line": no}
    elif head == "let":
        name, expr = _tree("m_def", rest).children
        if POINT_RE.fullmatch(name):
            fig["lets"].append({"name": str(name), "expr": _flat_call(expr, {"at"}, "点的 let", FUNC_FNS), "line": no})
        elif FUNC_NAME_RE.fullmatch(name) and name not in PLOT_RESERVED:
            call = _flat_call(expr, {"deriv"}, "函数的 let", FUNC_FNS)
            fig["funcs"].append({"name": str(name), "var": "x", "expr": call, "line": no})
        else:
            raise _Bad(f"let 定义的是函数（一个小写字母加可选数字，x、e 除外；右边写 deriv(…)）"
                       f"或点（一个大写字母加可选数字；右边写 at(…)），而不是「{name}」")
    elif head in ("ask", "prove"):
        name, expr = _def(head, rest)
        if name in PLOT_RESERVED:
            raise _Bad(f"「{name}」是保留名（{'、'.join(sorted(PLOT_RESERVED))}），不能当作 {head} 的名字")
        call = _flat_call(expr, PLOT_MEASURES if head == "ask" else PLOT_PREDICATES, head, FUNC_FNS)
        fig[head + "s"].append({"name": name, "expr": call, "line": no})
    else:  # check
        _check(rest, no, fig, FUNC_FNS)


def _slider_line(rest: str, no: int, fig: dict) -> None:
    """``param a in [-2, 2] step 0.5 [= 1]`` in a plot2d block (v0.8 slider). The function bodies may use the name;
    which values are allowed (lo < hi, step > 0, at most ``SLIDER_MAX`` values, the default one of them) is the
    kernel's check, the parser reads the shape."""
    if fig["sliders"]:
        raise _Bad("一个函数图只能有一行 param（一个滑块）")
    try:
        name, lo, hi, step, default = _tree("m_slider", rest).children
    except _Bad:
        raise _Bad("滑块要写成「param <名> in [<最小>, <最大>] step <步长> [= <讲课用的值>]」，"
                   "如 param a in [-2, 2] step 0.5 = 1") from None
    if not FUNC_NAME_RE.fullmatch(name) or name in PLOT_RESERVED:
        raise _Bad(f"参数名是一个小写字母加可选数字（x、e 除外），而不是「{name}」")
    if any(f["name"] == name for f in fig["funcs"]):
        raise _Bad(f"「{name}」已经是函数名，不能再当参数名")
    fig["sliders"].append({"name": str(name), "lo": _scalar(lo, FUNC_FNS), "hi": _scalar(hi, FUNC_FNS),
                           "step": _scalar(step, FUNC_FNS),
                           "default": _scalar(default, FUNC_FNS) if default is not None else None, "line": no})


def formula_elements(formula: str) -> list[str] | None:
    """Element symbols of ``KMnO4`` / ``Ca(OH)2`` / ``MnO4^-`` in order of first appearance; None
    when the text is not a formula (unknown characters, unbalanced brackets, no element)."""
    body = formula.partition("^")[0]
    found: list[str] = []
    stack: list[str] = []
    pos = 0
    for m in FORMULA_TOKEN_RE.finditer(body):
        if m.start() != pos:
            return None
        pos = m.end()
        tok = m.group()
        if m.group(1):
            if m.group(1) not in found:
                found.append(m.group(1))
        elif tok in "([":
            stack.append(tok)
        elif not stack or stack.pop() != {")": "(", "]": "["}[tok[0]]:
            return None
    return found if pos == len(body) and not stack and found else None


def species_id(formula: str) -> str:
    """Slot- and entity-safe id of a species: brackets dropped, a charge written ``_np`` / ``_nm``
    (``Ca(OH)2`` → ``CaOH2``, ``MnO4^-`` → ``MnO4_m``, ``Fe^3+`` → ``Fe_3p``)."""
    body, _, charge = formula.partition("^")
    sid = re.sub(r"[()\[\]]", "", body)
    return sid + ("_" + charge.replace("+", "p").replace("-", "m") if charge else "")


def _rxn(rest: str, no: int) -> dict:
    """``KMnO4 + HCl(浓) -> KCl + MnCl2 + Cl2 ^ + H2O``: the unbalanced skeleton. Read with regular
    expressions (so the ``+`` of ``Fe^3+`` is not a separator); nothing is computed here."""
    arrows = list(ARROW_RE.finditer(f" {rest} "))
    if len(arrows) != 1:
        raise _Bad("rxn 要写成「反应物 -> 生成物」：恰好一个箭头（->、= 或 <=>），箭头两边留空格")
    arrow = arrows[0]
    sides: list[list[dict]] = []
    seen: set[str] = set()
    for side in (f" {rest} "[: arrow.start()], f" {rest} "[arrow.end():]):
        if not side.strip():
            raise _Bad("rxn 的箭头两边都要有物质")
        out = []
        for tok in re.split(r"\s\+\s", side.strip()):
            m = SPECIES_RE.fullmatch(tok.strip())
            if not m or formula_elements(m.group(1)) is None:
                hint = "；系数由内核算，不要写" if re.match(r"\d", tok.strip()) else ""
                raise _Bad(f"rxn 里的「{tok.strip()}」不是一种物质：写化学式（KMnO4、Ca(OH)2、Fe^3+），后面可带"
                           f"（浓）之类的标注和「 ^」「 v」，物质之间用两边带空格的 +{hint}")
            sid = species_id(m.group(1))
            if sid in seen:
                raise _Bad(f"物质 {m.group(1)} 在 rxn 里出现了两次")
            seen.add(sid)
            out.append({"formula": m.group(1), "tag": m.group(2), "state": STATES[m.group(3)]})
        sides.append(out)
    return {"lhs": sides[0], "rhs": sides[1], "arrow": arrow.group(1), "line": no}


def _chem_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``chem`` figure (V02-ARCH §2.2)."""
    if head == "rxn":
        if fig["rxn"] is not None:
            raise _Bad("一个 fig 只能有一行 rxn（一张图一条方程式）")
        fig["rxn"] = _rxn(rest, no)
    elif head in ("ask", "prove"):
        name, expr = _def(head, rest)
        if name in CHEM_RESERVED:
            raise _Bad(f"「{name}」是保留名（{'、'.join(sorted(CHEM_RESERVED))}），不能当作 {head} 的名字")
        call = _flat_call(expr, CHEM_MEASURES if head == "ask" else CHEM_PREDICATES, head, SCALAR_FNS)
        fig[head + "s"].append({"name": name, "expr": call, "line": no})
    else:  # check
        _check(rest, no, fig)


def _arity(call: Call, sigs: dict[str, tuple[str, str]]) -> Call:
    """The number of arguments of a v0.3 operator (``PED_SIG`` / ``MOL_SIG``)."""
    fixed, tail = sigs[call.fn]
    n, least = len(call.args), len(fixed)
    most = least + 1 if tail.endswith("?") else None if tail else least
    if n < least or (most is not None and n > most):
        want = f"至少 {least} 个" if most is None else f"{least} 个" if most == least else f"{least} 或 {most} 个"
        raise _Bad(f"「{call.fn}(…)」要 {want}参数，这里写了 {n} 个")
    return call


def _ped_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``pedigree`` figure (V03-ARCH §2.1). ``gene`` / ``ind`` /
    ``mate`` / ``mode`` are read word by word, not through Lark."""
    toks = rest.split()
    if head == "gene":
        if "gene" in fig["once"]:
            raise _Bad("一个 fig 只能有一行 gene")
        if len(toks) != 2 or not re.fullmatch(r"[A-WZ]", toks[0]) or toks[1] != toks[0].lower():
            raise _Bad("gene 要写成「gene <显性字母> <隐性字母>」：一个大写字母和它的小写（X、Y 除外），如 gene B b")
        fig["once"].add("gene")
        fig["alleles"] = toks
    elif head == "ind":
        usage = "ind 要写成「ind <编号> <性别> <表现型> [of=父,母] [geno=基因型] [carrier=yes|no]」"
        if len(toks) < 3:
            raise _Bad(usage)
        iid, sex, pheno, *opts = toks
        if not IND_ID_RE.fullmatch(iid):
            raise _Bad(f"个体编号是代次的罗马数字（I–V）加代内序号，如 I1、II3，而不是「{iid}」")
        if sex not in SEXES:
            raise _Bad(f"性别写 {' / '.join(SEXES)}，而不是「{sex}」")
        if pheno not in PHENOS:
            raise _Bad(f"表现型写 {' / '.join(PHENOS)}，而不是「{pheno}」")
        kv: dict[str, str] = {}
        for opt in opts:
            key, sep, val = opt.partition("=")
            if not sep or key not in IND_KEYS or key in kv or not val:
                raise _Bad(f"{usage}；看不懂「{opt}」（选项不重复，= 两边和逗号后面不留空格）")
            kv[key] = val
        parents = kv["of"].split(",") if "of" in kv else None
        if parents is not None and (len(parents) != 2 or not all(IND_ID_RE.fullmatch(p) for p in parents)):
            raise _Bad(f"of= 后面是父母两个人的编号，用逗号隔开、不留空格（of=I1,I2），而不是「{kv['of']}」")
        if "geno" in kv and not GENO_SHAPE_RE.fullmatch(kv["geno"]):
            raise _Bad(f"geno= 后面是一个基因型（AA、Aa、aa、XAXa、XaY …），而不是「{kv['geno']}」")
        if kv.get("carrier") not in (None, "yes", "no"):
            raise _Bad(f"carrier= 只能写 yes 或 no，而不是「{kv['carrier']}」")
        fig["inds"].append({"id": iid, "sex": sex, "pheno": pheno, "parents": parents, "geno": kv.get("geno"),
                            "carrier": {"yes": True, "no": False, None: None}[kv.get("carrier")], "line": no})
    elif head == "mate":
        if len(toks) != 2 or not all(IND_ID_RE.fullmatch(t) for t in toks):
            raise _Bad("mate 要写成「mate <编号> <编号>」：一对没有列出孩子的夫妻")
        fig["mates"].append({"a": toks[0], "b": toks[1], "line": no})
    elif head == "mode":
        if fig["mode"] is not None:
            raise _Bad("一个 fig 只能有一行 mode（题目说明的遗传方式）")
        if len(toks) != 1 or toks[0] not in MODES:
            raise _Bad(f"mode 后面写 {' / '.join(MODES)} 之一，而不是「{rest}」")
        fig["mode"] = {"mode": toks[0], "line": no}
    elif head == "let":
        name, expr = _def(head, rest)
        call = _arity(_flat_call(expr, {"cross"}, "let", SCALAR_FNS), PED_SIG)
        if not all(GENO_SHAPE_RE.fullmatch(a) for a in call.args):
            raise _Bad("棋盘格要写成「let <名> = cross(<父方基因型>, <母方基因型>)」，如 cross(Aa, Aa)")
        fig["lets"].append({"name": name, "expr": call, "line": no})
    elif head in ("ask", "prove"):
        name, expr = _def(head, rest)
        call = _flat_call(expr, PED_MEASURES if head == "ask" else PED_PREDICATES, head, SCALAR_FNS)
        fig[head + "s"].append({"name": name, "expr": _arity(call, PED_SIG), "line": no})
    else:  # check
        _check(rest, no, fig)


def _mol_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``mol3d`` figure (V03-ARCH §2.2)."""
    if head == "mol":
        if not MOL_RE.fullmatch(rest) or formula_elements(rest) is None:
            hint = "；一行写一个分子" if re.search(r"\s", rest) else ""
            raise _Bad(f"mol 后面是一个分子或离子的化学式（CH4、NH4^+、SO4^2-），不带标注和「^」「v」，"
                       f"而不是「{rest}」{hint}")
        if any(species_id(m["formula"]) == species_id(rest) for m in fig["mols"]):
            raise _Bad(f"分子 {rest} 在这张图里写了两次")
        fig["mols"].append({"formula": rest, "line": no})
    elif head in ("ask", "prove"):
        name, expr = _def(head, rest)
        call = _flat_call(expr, MOL_MEASURES if head == "ask" else MOL_PREDICATES, head, SCALAR_FNS)
        fig[head + "s"].append({"name": name, "expr": _arity(call, MOL_SIG), "line": no})
    else:  # check
        _check(rest, no, fig)


def _calls(node: Tree | Token) -> list[str]:
    """Names of every function called in an expression tree, outermost first."""
    if isinstance(node, Token):
        return []
    found = [str(node.children[0])] if node.data == "call" else []
    for child in node.children:
        if isinstance(child, Tree):
            found += _calls(child)
    return found


def _leaves(node: Tree | Token) -> list[str]:
    """Names (not numbers, not called functions) used in an expression tree."""
    if isinstance(node, Token):
        return [str(node)] if node.type == "ID" else []
    kids = node.children[1:] if node.data == "call" else node.children
    return [name for child in kids if child is not None for name in _leaves(child)]


def _calc_name(fig: dict, name: str, head: str) -> str:
    """One namespace for the names of a calc block (var, func, let, ask, prove)."""
    if name in CALC_RESERVED:
        raise _Bad(f"「{name}」是函数名或保留名，不能当作 {head} 的名字")
    if name in fig["aux"]["names"]:
        raise _Bad(f"名字「{name}」在这个 calc 块里已经用过")
    fig["aux"]["names"].add(name)
    return name


def _calc_scalar(node: Tree | Token, fig: dict, what: str, rels: bool = False) -> str:
    """A calc expression written back as text. Calls: ``CALC_FNS``, the block's functions and, when
    ``rels``, the relations; a top-level operator (``CALC_TOP``) is never allowed here."""
    top = next((fn for fn in _calls(node) if fn in CALC_TOP), None)
    if top:
        raise _Bad(f"「{top}(…)」只能写在 ask 的最外层（ask <名> = {top}(…)），{what}里不能用")
    return _scalar(node, CALC_FNS | fig["aux"]["funcs"] | (CALC_RELS if rels else set()))


def unit_form(text: str) -> str | None:
    """The normal form of a unit literal (v0.8): ``"m / s^2"`` → ``"m/s^2"``, ``"kg·m/s^2"`` → ``"kg*m/s^2"``; None when
    ``text`` is not one (a word outside ``UNIT_WORDS``, a power that is not a non-zero integer, two operators in a
    row, an operator at either end)."""
    parts = UNIT_SEP_RE.split(text.strip())
    if not parts or len(parts) % 2 == 0:
        return None
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            out.append("*" if part == "·" else part)
            continue
        m = UNIT_RE.fullmatch(part)
        if not m or m.group(1) not in UNIT_WORDS:
            return None
        out.append(part)
    return "".join(out)


def split_unit(text: str) -> tuple[str, str | None]:
    """Cut a unit off the end of a calc value (v0.8): ``"20 m/s"`` → ``("20", "m/s")``; ``"2*pi m"`` → ``("2*pi", "m")``;
    ``"m*g"`` → ``("m*g", None)``. The value and the unit are separated by white space and the value alone must be a
    complete expression: an expression never ends in a bare word after a space, so this cannot misread a valid
    expression. The leftmost such cut wins (the longest unit)."""
    text = text.strip()
    for m in re.finditer(r"\s+", text):
        left, right = text[:m.start()], text[m.end():]
        unit = unit_form(right)
        if unit is None or not left:
            continue
        try:
            _lark().parse(left, start="m_expr")
        except Exception:  # noqa: BLE001 - any Lark error: this is not the cut
            continue
        return left, unit
    return text, None


def _calc_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``calc`` figure (V05-ARCH §2.3.1; v0.8: a unit after the value of ``let``,
    after the domain or condition of ``var`` and after the expected value of ``check``)."""
    unit = None
    if head in ("let", "check"):
        lhs, sep, value = rest.partition("==" if head == "check" else "=")
        if sep:
            value, unit = split_unit(value)
            rest = f"{lhs.strip()} {sep} {value}"
    if head == "var":
        words = rest.split(None, 2)
        if len(words) == 3 and not re.match(r"[<>]", words[2]):  # var t pos s
            unit = unit_form(words[2])
            if unit is None:
                raise _Bad(f"var 的定义域后面只能写条件（> 0）或单位（{'、'.join(sorted(UNIT_WORDS)[:6])} …），"
                           f"而不是「{words[2][:20]}」")
            rest = " ".join(words[:2])
        elif len(words) == 3:  # var t pos > 0 s
            m = re.match(r"(>=|<=|>|<)\s*(.*)", words[2])
            bound, unit = split_unit(m.group(2)) if m else (words[2], None)
            rest = f"{words[0]} {words[1]} {m.group(1) if m else ''} {bound}"
        name, domain, cmp_, expr = _tree("m_var", rest).children
        if not VAR_NAME_RE.fullmatch(name) or name == "e":
            raise _Bad(f"未知量的名字是一个小写字母加可选数字（e 除外），而不是「{name}」")
        if domain not in VAR_DOMAINS:
            raise _Bad(f"var 的定义域写 {' / '.join(VAR_DOMAINS)} 之一，而不是「{domain}」（例：var n int > 0）")
        cond = f"{cmp_} {_calc_scalar(expr, fig, 'var 的条件')}" if cmp_ is not None else None
        fig["vars"].append({"name": _calc_name(fig, str(name), head), "domain": str(domain), "cond": cond, "line": no,
                            **({"unit": unit} if unit else {})})
    elif head == "func":
        name, var, body = _tree("m_func", rest).children
        if not CALC_FUNC_NAME_RE.fullmatch(name) or name == "e":
            raise _Bad(f"calc 的函数名是一个字母加可选数字（e 除外），而不是「{name}」")
        if not VAR_NAME_RE.fullmatch(var) or var == "e" or var == name:
            raise _Bad(f"func 括号里的自变量是一个小写字母加可选数字，而不是「{var}」")
        expr = _calc_scalar(body, fig, "函数体")
        fig["funcs"].append({"name": _calc_name(fig, str(name), head), "var": str(var), "expr": expr, "line": no})
        fig["aux"]["funcs"].add(str(name))
    elif head == "let":
        name, expr = _def(head, rest)
        fig["lets"].append({"name": _calc_name(fig, name, head), "expr": _calc_scalar(expr, fig, "let 的右边"),
                            "line": no, **({"unit": unit} if unit else {})})
    elif head == "ask":
        name, expr = _def(head, rest)
        if isinstance(expr, Tree) and expr.data == "call" and expr.children[0] in CALC_TOP:
            fn, args, kws = expr.children
            if kws is not None or args is None:
                raise _Bad(f"「{fn}(…)」要写参数，且不带「;」后面的命名参数")
            call = Call(fn=str(fn), args=[_calc_scalar(a, fig, f"{fn} 的参数", rels=True) for a in args.children])
        else:
            call = Call(fn="value", args=[_calc_scalar(expr, fig, "ask 的右边")])
        fig["asks"].append({"name": _calc_name(fig, name, head), "expr": call, "line": no})
    elif head == "prove":
        name, expr = _def(head, rest)
        if not (isinstance(expr, Tree) and expr.data == "call" and expr.children[0] in CALC_PREDICATES):
            raise _Bad("calc 的 prove 要写成「prove <名> = holds(<关系>)」，关系用 eq lt le gt ge any all 写")
        _, args, kws = expr.children
        rel = args.children[0] if args is not None and len(args.children) == 1 and kws is None else None
        if not (isinstance(rel, Tree) and rel.data == "call" and rel.children[0] in CALC_RELS):
            raise _Bad("holds(…) 里恰好写一个关系：eq lt le gt ge any all 之一，如 holds(gt(s10, 100))")
        call = Call(fn="holds", args=[_calc_scalar(rel, fig, "holds 的参数", rels=True)])
        fig["proves"].append({"name": _calc_name(fig, name, head), "expr": call, "line": no})
    else:  # check
        name, expr = _tree("m_check", rest).children
        fig["checks"].append({"name": str(name), "expr": _calc_scalar(expr, fig, "check 的右边"), "line": no,
                              **({"unit": unit} if unit else {})})


def _line_scalar(node: Tree | Token, what: str) -> str:
    """A literal number of a line1d figure: numbers, + - * / ^, sqrt …, pi, e; inf only as a whole end."""
    bad = next((n for n in _leaves(node) if n not in LINE_LEAVES), None)
    if bad:
        raise _Bad(f"{what}只能写数（可用 pi、e、sqrt(…)），不能写「{bad}」；要用内核算出的值请写 from W.s 或 pt A = W.x")
    text = _scalar(node, FUNC_FNS)
    if "inf" in text and text not in ("inf", "-inf"):
        raise _Bad(f"{what}里的 inf 只能单独写成 inf 或 -inf")
    return text


def _line1d_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``line1d`` figure (V05-ARCH §2.3.2)."""
    if head == "from":
        m = FACT_REF_RE.fullmatch(rest)
        if not m or m.group(3):
            raise _Bad("from 要写成「from <图>.<事实>」，如 from W.s（取 calc 的区间或有限解集）")
        name = m.group(2)
        if any(s["name"] == name for s in fig["sets"]):
            raise _Bad(f"集合「{name}」在这条数轴上写了两次")
        fig["sets"].append({"name": name, "src": f"{m.group(1)}.{name}", "lo": None, "hi": None, "closed": None,
                            "line": no})
    elif head == "span":
        if any(s["name"] == "span" for s in fig["sets"]):
            raise _Bad("一条数轴只能有一行 span")
        lbr, lo, hi, rbr = _tree("m_span", rest).children
        lo, hi = _line_scalar(lo, "span 的端点"), _line_scalar(hi, "span 的端点")
        closed = [lbr.data == "closed", rbr.data == "closed"]
        if lo == "inf" or hi == "-inf":
            raise _Bad("span 左端不能是 inf，右端不能是 -inf")
        if (lo == "-inf" and closed[0]) or (hi == "inf" and closed[1]):
            raise _Bad("无穷的一端要用圆括号：span (-inf, 2]")
        fig["sets"].append({"name": "span", "src": None, "lo": lo, "hi": hi, "closed": closed, "line": no})
    else:  # pt
        name, sep, value = rest.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not POINT_RE.fullmatch(name) or not value:
            raise _Bad("pt 要写成「pt <点名> = <图>.<事实>[:<第几个>]」或「pt <点名> = <数>」，如 pt A = W.r:1")
        if any(p["name"] == name for p in fig["pts"]):
            raise _Bad(f"点 {name} 在这条数轴上写了两次")
        m = FACT_REF_RE.fullmatch(value)
        if m:
            pt = {"src": f"{m.group(1)}.{m.group(2)}", "index": int(m.group(3)) if m.group(3) else None, "expr": None}
        else:
            expr = _line_scalar(_tree("m_expr", value).children[0], "pt 的值")
            if "inf" in expr:
                raise _Bad("点不能在无穷远处")
            pt = {"src": None, "index": None, "expr": expr}
        fig["pts"].append({"name": name, **pt, "line": no})


def _diagram_tokens(rest: str) -> list[tuple[str, object]]:
    """``("pair", (x, y))``, ``("text", s)``, ``("num", v)`` or ``("word", w)`` for each token."""
    out: list[tuple[str, object]] = []
    pos = 0
    while pos < len(rest):
        if rest[pos:].strip() == "":
            break
        m = DIAGRAM_TOKEN_RE.match(rest, pos)
        if not m or m.end() == pos:
            raise _Bad(f"看不懂「{rest[pos:].strip()[:20]}」：坐标写 (x, y)，文字加英文双引号，点名用 pt 声明过的名字")
        x, y, text, num, word = m.groups()
        out.append(("pair", (float(x), float(y))) if x is not None else ("text", text) if text is not None
                   else ("num", float(num)) if num is not None else ("word", word))
        pos = m.end()
    return out


def _diagram_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``diagram`` figure (V05-ARCH §2.3.3). Read token by token, not by Lark."""
    toks = _diagram_tokens(rest)
    points = {p["name"] for p in fig["pts"]}

    def where(tok: tuple[str, object]) -> str | list[float]:
        kind, val = tok
        if kind == "pair":
            return list(val)  # type: ignore[arg-type]
        if kind == "word" and POINT_RE.fullmatch(str(val)):
            if val not in points:
                raise _Bad(f"点 {val} 没有用 pt 声明（pt {val} (x, y)），要先声明再用")
            return str(val)
        raise _Bad(f"这里要一个坐标 (x, y) 或一个声明过的点名，而不是「{val}」")

    if head == "pt":
        if len(toks) != 2 or toks[0][0] != "word" or not POINT_RE.fullmatch(str(toks[0][1])) or toks[1][0] != "pair":
            raise _Bad("示意图的 pt 要写成「pt <点名> (x, y)」，点名是一个大写字母加可选数字")
        name = str(toks[0][1])
        if name in points:
            raise _Bad(f"点 {name} 在这张图里写了两次")
        fig["pts"].append({"name": name, "at": list(toks[1][1]), "line": no})  # type: ignore[arg-type]
        return

    label = None
    if head == "label":
        name = None
        if toks and toks[0][0] == "word" and NAME_RE.fullmatch(str(toks[0][1])) and toks[0][1] != "at":
            name = str(toks.pop(0)[1])
        if len(toks) != 3 or toks[0][0] != "text" or toks[1] != ("word", "at"):
            raise _Bad('label 要写成「label [名字] "文字" at (x, y)」或「… at <点名>」')
        label, pts = str(toks[0][1]), [where(toks[2])]
        if name is None:
            fig["aux"]["labels"] += 1
            name = f"label{fig['aux']['labels']}"
        item = {"pts": pts}
    else:
        if not toks or toks[0][0] != "word" or not NAME_RE.fullmatch(str(toks[0][1])) or toks[0][1] == "all":
            raise _Bad(f"{head} 后面先写这个图形的名字（小写字母开头，all 除外），如 {head} car …")
        name = str(toks.pop(0)[1])
        if toks and toks[-1][0] == "text":
            label = str(toks.pop()[1])
        item = _diagram_item(head, toks, where)
    if name in fig["aux"]["items"]:
        raise _Bad(f"图形名「{name}」在这张图里用了两次")
    fig["aux"]["items"].add(name)
    if label is not None and not label.strip():
        raise _Bad("标签文字是空的")
    fig["items"].append({"name": name, "kind": head, "pts": item["pts"], "r": item.get("r"), "deg": item.get("deg"),
                         "right": item.get("right", False), "label": label, "line": no})


def _diagram_item(head: str, toks: list[tuple[str, object]], where) -> dict:
    """The geometry part of one diagram statement (after the name, before the label)."""
    if head in ("box", "oval", "line", "arrow"):
        if len(toks) != 2:
            what = "两个对角" if head in ("box", "oval") else "起点和终点"
            raise _Bad(f'{head} 要写成「{head} <名字> <{what}> ["标签"]」，每个点写 (x, y) 或点名')
        return {"pts": [where(t) for t in toks]}
    if head == "poly":
        if len(toks) < 3:
            raise _Bad('poly 至少要三个顶点：「poly <名字> P1 P2 P3 … ["标签"]」')
        return {"pts": [where(t) for t in toks]}
    if head == "arc":
        if len(toks) != 4 or any(t[0] != "num" for t in toks[1:]):
            raise _Bad('arc 要写成「arc <名字> <圆心> <半径> <起始角> <终止角> ["标签"]」，角用度、逆时针')
        r, d0, d1 = (float(t[1]) for t in toks[1:])  # type: ignore[arg-type]
        if r <= 0:
            raise _Bad("arc 的半径要大于 0")
        return {"pts": [where(toks[0])], "r": r, "deg": [d0, d1]}
    # angle
    right = bool(toks) and toks[-1] == ("word", "right")
    if right:
        toks = toks[:-1]
    if len(toks) != 3 or not all(t[0] == "word" and POINT_RE.fullmatch(str(t[1])) for t in toks):
        raise _Bad('angle 要写成「angle <名字> P V Q [right] ["标签"]」：三个声明过的点名，角在中间那个点')
    return {"pts": [where(t) for t in toks], "right": right}


def _plane_call(node: Tree | Token, allowed: set[str], what: str, kws: Mapping[str, set[str]] | None = None) -> Call:
    """A plane2d call: ``fn(leaf, …; key=leaf, …)``, flat. Leaves are point names (``B``), lines (``BC``), circle
    names (``c1``), earlier asks or scalar expressions, written back as text; the kernel tells them apart."""
    if not (isinstance(node, Tree) and node.data == "call"):
        raise _Bad(f"{what} 的右边必须是一个算子调用（{'、'.join(sorted(allowed))}）")
    fn, args, kwnode = node.children
    if fn not in allowed:
        raise _Bad(f"{what} 这里不能用「{fn}(…)」，可用：{'、'.join(sorted(allowed))}")
    if args is None:
        raise _Bad(f"「{fn}(…)」要写参数")
    kw: dict[str, str] = {}
    for item in (kwnode.children if kwnode is not None else []):
        key, val = item.children
        ok = (kws or {}).get(str(fn), set())
        if key not in ok:
            hint = f"，可用：{'、'.join(sorted(ok))}" if ok else "（它不带命名参数）"
            raise _Bad(f"「{fn}(…)」不认识命名参数「{key}=」{hint}")
        if key in kw:
            raise _Bad(f"「{fn}(…)」的命名参数「{key}=」写了两次")
        kw[str(key)] = _scalar(val, FUNC_FNS)
    return Call(fn=str(fn), args=[_scalar(a, FUNC_FNS) for a in args.children], kw=kw)


def _plane_name(fig: dict, name: str, head: str) -> str:
    """Names of circles, curves, angles, asks and proves: lower-case first, one namespace per figure."""
    if not NAME_RE.fullmatch(name) or name in PLANE_RESERVED:
        raise _Bad(f"{head} 的名字以小写字母开头（{'、'.join(sorted(PLANE_RESERVED))} 除外），而不是「{name}」")
    if name in fig["aux"]["names"]:
        raise _Bad(f"名字「{name}」在这张图里已经用过")
    fig["aux"]["names"].add(name)
    return name


def _plane_item(fig: dict, name: str, kind: str, pts: list[str], no: int, expr: Call | None = None,
                right: bool = False) -> None:
    if name in fig["aux"]["items"]:
        raise _Bad(f"「{name}」在这张图里画了两次（seg / line / tri / poly 同名的只能有一个）")
    fig["aux"]["items"].add(name)
    fig["items"].append({"name": name, "kind": kind, "pts": pts, "expr": expr, "right": right, "line": no})


def _plane_line(head: str, rest: str, no: int, fig: dict) -> None:
    """Model-layer statements of a ``plane2d`` figure (v0.8; ``contracts.kernel.PlaneScene``)."""
    if head == "axes":
        if rest:
            raise _Bad("axes 单独一行，后面不写东西（画坐标轴）")
        if fig["axes"]:
            raise _Bad("一张图只能有一行 axes")
        fig["axes"] = True
    elif head == "pt":
        name, x, y = _tree("m_pt", rest).children
        if not POINT_RE.fullmatch(name):
            raise _Bad(f"点名是一个大写字母加可选数字，而不是「{name}」")
        if name in fig["aux"]["names"]:
            raise _Bad(f"点 {name} 在这张图里定义了两次")
        fig["aux"]["names"].add(str(name))
        fig["pts"].append({"name": str(name), "at": [_scalar(x, FUNC_FNS), _scalar(y, FUNC_FNS)], "line": no})
    elif head == "net":
        _plane_net(rest, no, fig)
    elif head == "let":
        name, expr = _tree("m_def", rest).children
        if not POINT_RE.fullmatch(name):
            raise _Bad(f"plane2d 的 let 定义的是点，名字是一个大写字母加可选数字，而不是「{name}」")
        if name in fig["aux"]["names"]:
            raise _Bad(f"点 {name} 在这张图里定义了两次")
        call = _plane_call(expr, PLANE_CONSTRUCTORS, "let", PLANE_CONSTRUCTOR_KW)
        fig["aux"]["names"].add(str(name))
        fig["lets"].append({"name": str(name), "expr": call, "line": no})
    elif head in ("seg", "line"):
        for name in _tree("m_seg", rest).children:
            pts = split_points(name)
            if len(pts or []) != 2 or pts[0] == pts[1]:
                raise _Bad(f"{head} 后面是两个不同的点名连写，如 {head} AB，而不是「{name}」")
            _plane_item(fig, str(name), head, pts, no)
    elif head in ("tri", "poly"):
        pts = split_points(rest)
        need = "恰好三个" if head == "tri" else "至少三个"
        if pts is None or (len(pts) != 3 if head == "tri" else len(pts) < 3) or len(set(pts)) != len(pts):
            raise _Bad(f"{head} 后面是{need}不同的点名连写，如 {'tri ABC' if head == 'tri' else 'poly ABCD'}")
        _plane_item(fig, rest, "poly", pts, no)
    elif head in ("circ", "curve"):
        name, expr = _tree("m_def", rest).children
        fn = "circle" if head == "circ" else "implicit"
        call = _plane_call(expr, {fn}, head, PLANE_SHAPES)
        if fn == "circle" and not (1 <= len(call.args) <= 3 and (len(call.args) == 1) == ("r" in call.kw)):
            raise _Bad("圆要写成 circ c1 = circle(O, A)（圆心、圆上一点）、circle(O; r=2)（圆心、半径）"
                       "或 circle(A, B, C)（过三点）")
        if fn == "implicit" and len(call.args) != 1:
            raise _Bad("曲线要写成 curve k = implicit(<x 和 y 的式子>)，曲线是这个式子等于 0 的点")
        _plane_item(fig, _plane_name(fig, str(name), head), head, [], no, expr=call)
    elif head == "angle":
        words = rest.split()
        right = bool(words) and words[-1] == "right"
        words = words[:-1] if right else words
        if len(words) != 4 or not all(POINT_RE.fullmatch(w) for w in words[1:]):
            raise _Bad("angle 要写成「angle <名字> P V Q [right]」：三个点名，角在中间那个点")
        _plane_item(fig, _plane_name(fig, words[0], head), "angle", words[1:], no, right=right)
    elif head in ("ask", "prove"):
        name, expr = _tree("m_def", rest).children
        call = _plane_call(expr, PLANE_MEASURES if head == "ask" else PLANE_PREDICATES, head)
        fig[head + "s"].append({"name": _plane_name(fig, str(name), head), "expr": call, "line": no})
    else:  # check
        _check(rest, no, fig, FUNC_FNS)


NET_USAGE = ("net 要写成「net <立体图名> <面> <面> … [参数=值]」，面是立体的面的顶点连写，如 net F EBC ECD h=sqrt(2)；"
             "圆柱、圆锥、圆台的侧面展开写「net <立体图名> side <剪开的母线> [laps=2]」，如 net F side PA、net F side AA1")


def _plane_net(rest: str, no: int, fig: dict) -> None:
    """``net F EBC ECD [h=sqrt(2)] [h=W.hc]`` (2026-12, 展开图): the faces of the solid figure ``F``, in unfolding order,
    and values for the solid's params (a scalar expression without spaces, or a fact of an earlier figure). Whether the
    faces are faces of ``F`` and form a chain is the compiler's (it has the solid); the layout is the kernel's.
    ``net F side PA [laps=2]``: the lateral surface of a cylinder / cone / frustum cut open along the generatrix PA
    (``laps``: copies side by side, 1 to 3)."""
    if fig["net"] is not None:
        raise _Bad("一张图只能有一行 net（一张展开图）")
    words = rest.split()
    if len(words) < 3 or not IDENT_RE.fullmatch(words[0]):
        raise _Bad(NET_USAGE)
    faces: list[list[str]] = []
    cut: list[str] = []
    laps: int | None = None
    given: dict[str, str] = {}
    side = words[1] == "side"
    for w in words[2 if side else 1:]:
        if "=" in w:
            key, _, val = w.partition("=")
            if side and key == "laps":
                if val not in ("1", "2", "3") or laps is not None:
                    raise _Bad(f"laps= 是展开几圈：1、2 或 3，而不是「{val}」")
                laps = int(val) if val != "1" else None
                continue
            if not NAME_RE.fullmatch(key) or not val:
                raise _Bad(f"net 的参数要写成「名字=值」（值里不要空格），而不是「{w}」")
            if key in given:
                raise _Bad(f"net 的参数「{key}=」写了两次")
            if FACT_REF_RE.fullmatch(val) and ":" not in val:
                given[key] = val
            else:
                given[key] = _scalar(_tree("m_expr", val).children[0], FUNC_FNS)
            continue
        if given or laps:
            raise _Bad("net 的参数（名字=值）写在所有的面后面")
        pts = split_points(w)
        if side:
            if cut or pts is None or len(pts) != 2 or pts[0] == pts[1] or any(p.endswith("'") for p in pts):
                raise _Bad(f"net … side 后面是剪开的那条母线（两个点名连写，如 PA、AA1），而不是「{w}」；{NET_USAGE}")
            cut = pts
            continue
        if pts is None or len(pts) < 3 or len(set(pts)) != len(pts) or any(p.endswith("'") for p in pts):
            raise _Bad(f"net 的每个面是三个以上不同的顶点连写（立体图里的点名，不带撇），而不是「{w}」；{NET_USAGE}")
        faces.append(pts)
    if side:
        if not cut:
            raise _Bad(f"net … side 要写剪开的母线；{NET_USAGE}")
        fig["net"] = {"solid": words[0], "faces": [], "cut": cut, "laps": laps, "given": given, "line": no}
        return
    if len(faces) < 2:
        raise _Bad(f"net 至少要两个面（沿公共棱展开）；{NET_USAGE}")
    fig["net"] = {"solid": words[0], "faces": faces, "given": given, "line": no}


def _rim_point(node: Tree | Token, key: str) -> Call:
    """``A(0)`` in ``rim=A(0),B(180)``: a point on a circle of a solid of revolution and its angle in degrees
    (counter-clockwise seen from above, 0 along +x). Kept as ``Call(fn=<point>, args=[<angle>])``."""
    if not (isinstance(node, Tree) and node.data == "call"):
        raise _Bad(f"{key}= 的每一项是「点名(角度)」，如 {key}=A(0),B(180)（角度是度，从上往下看逆时针）")
    fn, args, kws = node.children
    if not POINT_RE.fullmatch(str(fn)) or "'" in str(fn) or kws is not None or args is None or len(args.children) != 1:
        raise _Bad(f"{key}= 的每一项是「点名(角度)」，如 {key}=A(0),B(180)，而不是「{fn}(…)」")
    return Call(fn=str(fn), args=[_scalar(args.children[0])])


def _solid_line(head: str, rest: str, no: int, fig: dict) -> None:
    if head == "solid":
        if fig["solid"] is not None:
            raise _Bad("一个 fig 只能有一行 solid")
        template, *items = _tree("m_solid", rest).children
        if template not in TEMPLATES:
            raise _Bad(f"未知的立体模板「{template}」，可用：{'、'.join(sorted(TEMPLATES))}")
        args: dict[str, str | Call | list[str]] = {}
        for item in items:
            key, *vals = item.children
            if key not in SOLID_KEYS or key in args:
                raise _Bad(f"solid 的参数「{key}」不认识或重复，可用：{'、'.join(sorted(SOLID_KEYS))}")
            if key in RIM_KEYS:
                args[str(key)] = [_rim_point(v, str(key)) for v in vals]
            elif key == "top" and template in ROUND_TEMPLATES and len(vals) == 1:
                args[str(key)] = _term(vals[0], {"circle"})
            elif len(vals) > 1 or key == "top":
                args[str(key)] = [_scalar(v) for v in vals]
            else:
                args[str(key)] = _term(vals[0], BASES)
        fig["solid"] = {"template": str(template), "args": args, "line": no}
    elif head == "param":
        name, cmp_, expr = _tree("m_param", rest).children
        cond = f"{cmp_} {_scalar(expr)}" if cmp_ is not None else None
        fig["params"].append({"name": str(name), "cond": cond, "line": no})
    elif head in ("let", "ask", "prove"):
        name, expr = _tree("m_def", rest).children
        if head == "let":
            if not POINT_RE.fullmatch(name):
                raise _Bad(f"let 定义的是点，名字应是一个大写字母加可选数字，而不是「{name}」")
            call = _call(expr, CONSTRUCTORS, "let")
        else:
            if not NAME_RE.fullmatch(name):
                raise _Bad(f"{head} 的名字应以小写字母开头，而不是「{name}」")
            call = _call(expr, MEASURES if head == "ask" else PREDICATES, head)
        fig[head + "s"].append({"name": str(name), "expr": call, "line": no})
    elif head == "seg":
        for name in _tree("m_seg", rest).children:
            if len(split_points(name) or []) != 2:
                raise _Bad(f"seg 后面是两个点名连写的线段，而不是「{name}」")
            fig["segs"].append(str(name))
            fig["seg_lines"].setdefault(str(name), no)
    elif head == "check":
        _check(rest, no, fig)


# ---------------------------------------------------------------- presentation layer


def _slot(m: re.Match, g: int = 0) -> Slot:
    kind, fig, name, fmt = m.group(g + 1, g + 2, g + 3, g + 4)
    if fmt is not None and (kind == "?" or fmt not in SLOT_FORMATS):
        raise _Bad(f"槽位「{m.group(0)}」的格式只能是 :deg 或 :rad，且只用于 {{=…}}（角默认读角度，:rad 才读弧度）")
    return Slot(kind, fig, name, fmt)


def _say_parts(text: str) -> list[Part]:
    parts: list[Part] = []
    seen: set[int] = set()
    pos = 0

    def literal(s: str) -> None:
        bad = next((ch for ch in s if ch in "@{}"), None)
        if bad:
            raise _Bad(f"讲稿里的「{bad}」只能用于提示点 @n 或槽位 {{=F.x}}、{{?F.c}}")
        if s:
            parts.append(s)

    for m in SAY_RE.finditer(text):
        literal(text[pos:m.start()])
        pos = m.end()
        if m.group(1) is None:
            parts.append(_slot(m, 1))
            continue
        n = int(m.group(1))
        if n in seen:
            raise _Bad(f"提示点 @{n} 在这句讲稿里出现了两次")
        seen.add(n)
        if n == 0 and parts:
            raise _Bad("@0 固定指句首，不要写在讲稿中间")
        if n:
            parts.append(Cue(n))
    literal(text[pos:])
    if not any(isinstance(p, (str, Slot)) for p in parts):
        raise _Bad("讲稿是空的")
    return parts


def _payload(text: str) -> list[str | Slot]:
    """Board text / LaTeX with slots. Braces that are not a slot stay literal (LaTeX groups)."""
    parts: list[str | Slot] = []
    pos = 0
    for m in SLOT_RE.finditer(text):
        if m.start() > pos:
            parts.append(text[pos:m.start()])
        parts.append(_slot(m))
        pos = m.end()
    if pos < len(text):
        parts.append(text[pos:])
    return parts


def _split_top(text: str, at) -> list[str]:
    """Cut ``text`` where ``at(text, i)`` is true for a character outside ``$…$``; the cut character is dropped."""
    out, pos, math = [], 0, False
    for i, ch in enumerate(text):
        if ch == "$":
            math = not math
        elif not math and at(text, i):
            out.append(text[pos:i])
            pos = i + 1
    return [*out, text[pos:]]


def _is_bar(text: str, i: int) -> bool:
    return text[i] in "|｜"


def _is_row_sep(text: str, i: int) -> bool:
    """A ``/`` with white space (or the end of the payload) on both sides separates two table rows."""
    return text[i] == "/" and (i == 0 or text[i - 1].isspace()) and (i + 1 == len(text) or text[i + 1].isspace())


def _merge(parts: list[str | Slot], piece: str | Slot) -> None:
    if isinstance(piece, str) and parts and isinstance(parts[-1], str):
        parts[-1] += piece
    elif piece != "":
        parts.append(piece)


def _emphasis(payload: list[str | Slot]) -> list[Marked]:
    """Cut a jot payload at the inline emphasis markers (``**…**`` stress, ``==…==`` shade, ``__…__`` rule,
    ``[[…]]`` ring). Markers inside ``$…$`` are LaTeX and stay; markers do not nest."""
    out: list[Marked] = []
    cur: list[str | Slot] = []
    mark: str | None = None
    closer: str | None = None
    math = False

    def flush(next_mark: str | None) -> None:
        nonlocal cur, mark
        if mark is not None and not any(p.strip() if isinstance(p, str) else True for p in cur):
            raise _Bad("强调记号中间是空的")
        if cur:
            out.append(Marked(mark, tuple(cur)))
        cur, mark = [], next_mark

    for part in payload:
        if isinstance(part, Slot):
            cur.append(part)
            continue
        buf, i = "", 0
        while i < len(part):
            two = part[i:i + 2]
            if part[i] == "$":
                math = not math
            elif not math and closer is not None and two == closer:
                _merge(cur, buf)
                buf, closer = "", None
                flush(None)
                i += 2
                continue
            elif not math and two in EMPHASIS:
                if closer is not None:
                    raise _Bad(f"强调记号不能嵌套：「{two}」写在了另一个强调里面")
                _merge(cur, buf)
                buf = ""
                flush(EMPHASIS[two][0])
                closer = EMPHASIS[two][1]
                i += 2
                continue
            elif not math and two == "]]":
                raise _Bad("强调记号「]]」前面没有「[[」")
            buf += part[i]
            i += 1
        _merge(cur, buf)
    if closer is not None:
        raise _Bad(f"强调记号没有配对：缺少收尾的「{closer}」")
    flush(None)
    return out


def emphasis(payload: list[str | Slot]) -> list[Marked]:
    """Public form of the inline-emphasis cut (v0.6, for ``swap #tag := …`` whose target turns out to be a text
    block): ``ValueError`` with a Chinese message when the markers do not pair up or nest."""
    try:
        return _emphasis(payload)
    except _Bad as e:
        raise ValueError(str(e)) from None


def _heads(head: str, verb: str, words: tuple[str, ...] | set[str], chain: bool = False) -> dict[str, str]:
    """The words between the verb and ``:=``: ``#tag``, ``chain=<name>`` (only when ``chain``) and one
    plain word out of ``words`` (a role or a style), each at most once."""
    found: dict[str, str] = {}
    for word in head.split():
        m_tag, m_chain = TAG_RE.fullmatch(word), CHAIN_RE.fullmatch(word)
        key, val = ("tag", m_tag.group(1)) if m_tag else ("chain", m_chain.group(1)) if m_chain else ("word", word)
        if key == "chain" and not chain:
            raise _Bad(f"只有 eq 能写 chain=，{verb} 不行")
        if key == "word" and word not in words:
            raise _Bad(f"{verb} 和 := 之间看不懂「{word}」")
        if key in found:
            raise _Bad(f"{verb} 的「{word}」重复了")
        found[key] = val
    return found


def _tab_rows(text: str, style: str) -> list[list[list[str | Slot]]]:
    """``n | 1 | 2 / a_n | {=W.a1} | {=W.a2}``: rows split at a `` / `` (white space on both sides), cells at
    ``|``; neither counts inside ``$…$``. Cells may be empty; every row has the same number of cells."""
    rows = [[_payload(cell.strip()) for cell in _split_top(row, _is_bar)] for row in _split_top(text, _is_row_sep)]
    if any(all(not cell for cell in row) for row in rows):
        raise _Bad("tab 里有一行全是空的（行之间用两边带空格的 / 隔开，单元之间用 |）")
    if len({len(row) for row in rows}) != 1:
        raise _Bad(f"tab 每行的单元数要相同，这里是 {'、'.join(str(len(r)) for r in rows)}")
    if style == "pair" and len(rows[0]) != 2:
        raise _Bad(f"tab pair 是两栏对照，每行恰好两个单元，这里是 {len(rows[0])} 个")
    return rows


def _ref(node: Tree) -> Ref:
    *ids, args = node.children
    return Ref(str(ids[0]), tuple(str(i) for i in ids[1:]),
               tuple(str(a) for a in args.children) if args is not None else None)


def _action(no: int, cue: int, verb: str, rest: str) -> Action:
    if verb not in VERBS:
        raise _Bad(f"未知的动词「{verb}」，可用：{'、'.join(sorted(VERBS))}")
    act = Action(line=no, cue=cue, verb=verb)
    if verb in ("jot", "eq", "tab"):
        head, sep, text = rest.partition(":=")
        head, text = head.strip(), text.strip()
        if not sep or not text:
            usage = {"jot": "jot <角色> [#标签] := 内容", "eq": "eq [#标签] [chain=名] := 公式",
                     "tab": "tab [pair] [#标签] := 单元 | 单元 / 单元 | 单元"}[verb]
            raise _Bad(f"{verb} 要写成「{usage}」")
        if verb == "jot":
            role = head.split()[0] if head.split() else ""
            if role not in ROLES:
                raise _Bad(f"jot 的角色「{role}」不认识，可用：{'、'.join(sorted(ROLES))}")
            act.tag = _heads(" ".join(head.split()[1:]), verb, ()).get("tag")
            act.role = role
            if role == "term":
                halves = _split_top(text, _is_bar)
                if len(halves) != 2 or not halves[0].strip() or not halves[1].strip():
                    raise _Bad("术语签要写成「jot term := 术语 | 释义」：恰好一个 |，两边都不空")
                text = halves[0].strip()
                act.gloss = _payload(halves[1].strip())
            act.pieces = _emphasis(_payload(text))
            act.text = []
            for piece in act.pieces:
                for part in piece.parts:
                    _merge(act.text, part)
        elif verb == "eq":
            found = _heads(head, verb, (), chain=True)
            act.tag, act.chain = found.get("tag"), found.get("chain")
            act.text = _payload(text)
        else:
            found = _heads(head, verb, TAB_STYLES)
            act.tag, act.style = found.get("tag"), found.get("word", "table")
            act.rows = _tab_rows(text, act.style)
    elif verb == "pic":
        if rest.split()[:1] == ["gen"] or rest.startswith("gen:="):
            head, sep, text = rest.partition(":=")
            text = text.strip()
            if head.strip() != "gen" or not sep or not text:
                raise _Bad("生成插图要写成「pic gen := 一句图注」")
            if "$" in text or SLOT_RE.search(text) or "{" in text:
                raise _Bad("生成插图的图注是一句普通的话，不写公式（$…$）和槽位：插图只作示意，讲稿不依赖图里的细节")
            if len(text) > PIC_CAPTION_MAX:
                raise _Bad(f"图注最多 {PIC_CAPTION_MAX} 个字，这里有 {len(text)} 个")
            act.caption = text
            return act
        if ":=" in rest:
            raise _Bad("pic 后面写一个材料里的题图「pic D1.q1.fig1」，或生成插图「pic gen := 一句图注」")
        refs = [_ref(r) for r in _tree("a_refs", rest).children]
        if len(refs) != 1 or not refs[0].path or refs[0].args is not None:
            raise _Bad("pic 后面写一个材料里的题图，如「pic D1.q1.fig1」")
        act.refs = refs
    elif verb == "mark" and rest.startswith("#"):
        m = TAG_MARK_RE.fullmatch(rest)
        if not m:
            raise _Bad('标注已写的块要写成「mark #标签 [~"引文"] [stress|shade|rule|ring] [:= 批注]」')
        tag, quote, style, gloss = m.groups()
        if quote is not None and not quote:
            raise _Bad("mark 的引文是空的")
        if style is not None and style not in MARK_STYLES:
            raise _Bad(f"mark #{tag} 的样式「{style}」不认识，可用：{'、'.join(MARK_STYLES)}")
        if gloss is not None and not gloss.strip():
            raise _Bad("mark 的 := 后面是空的")
        act.tag, act.quote, act.style = tag, quote, style or "shade"
        act.gloss = _payload(gloss.strip()) if gloss is not None else None
    elif verb == "swap":
        head, sep, text = rest.partition(":=")
        tag = TAG_RE.fullmatch(head.strip())
        if not sep or not tag or not text.strip():
            raise _Bad("改写已写的块要写成「swap #标签 := 新内容」（jot 的块写文字，eq 的块写公式）")
        act.tag, act.text = tag.group(1), _payload(text.strip())
    elif verb == "wipe":
        tag = TAG_RE.fullmatch(rest)
        if not tag:
            raise _Bad("擦掉一块要写成「wipe #标签」，一次一个标签")
        act.tag = tag.group(1)
    elif verb == "page":
        if rest:
            raise _Bad(f"page 后面不写东西（换一页板），这里多了「{rest[:20]}」")
    elif verb in ("show", "pulse"):
        act.refs = [_ref(r) for r in _tree("a_refs", rest).children]
    elif verb == "meas":
        head, sep, text = rest.partition("=")
        if not sep or not text.strip():
            raise _Bad("meas 要写成「meas F.XY … = 值」")
        act.refs = [_ref(r) for r in _tree("a_refs", head).children]
        act.text = _payload(text.strip())
    elif verb == "mark":
        ref, quote, style = _tree("a_mark", rest).children
        act.refs = [_ref(ref)]
        act.quote = quote[2:-1] if quote is not None else None
        if style is not None and style not in STYLES:
            raise _Bad(f"未知的标注样式「{style}」，可用：{'、'.join(sorted(STYLES))}")
        act.style = str(style) if style is not None else None
    else:  # view / grid
        target, *opts = _tree("a_view" if verb == "view" else "a_grid", rest).children
        act.refs = [Ref(str(target), ())] if verb == "view" else [_ref(target)]
        for opt in opts:
            key, val = opt.children
            if key in act.opts:
                raise _Bad(f"{verb} 的选项「{key}」重复")
            text = ".".join(str(c) for c in val.children)
            act.opts[str(key)] = text if val.data == "path" else float(text) * (-1 if val.data == "neg_num" else 1)
    return act


# ---------------------------------------------------------------- poll blocks (v0.6)


def _poll_value(text: str, what: str) -> Slot | str:
    """A poll's expected value or an option: a value slot ``{=W.x}`` / ``{=W.x:deg}``, or ``$…$`` LaTeX."""
    if text.startswith("{"):
        m = SLOT_RE.fullmatch(text)
        if not m:
            raise _Bad(f"{what}「{text}」不是槽位，写成 {{=W.x}} 或 $…$")
        slot = _slot(m)
        if slot.kind != "=":
            raise _Bad(f"{what}要写一个值 {{=W.x}}，关系结论 {text} 不能当答案")
        return slot
    if len(text) >= 2 and text[0] == text[-1] == "$" and text[1:-1].strip():
        return text[1:-1].strip()
    raise _Bad(f"{what}写成槽位 {{=W.x}} 或 $…$，而不是「{text}」")


def _poll_header(rest: str, no: int) -> PollBlock:
    """``k1 after=b4 open expect={=W.a10} wait=30`` (keys in any order, each once)."""
    pid, _, tail = rest.partition(" ")
    if not IDENT_RE.fullmatch(pid):
        raise _Bad("poll 要写成「poll <id> after=<段> open|choice [expect=…] [wait=秒]」，id 由字母、数字、下划线组成")
    found: dict[str, object] = {}
    pos, tail = 0, tail.strip()
    while pos < len(tail):
        m = POLL_ARG_RE.match(tail, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
        after, wait, expect, word = m.groups()
        key = "after" if after is not None else "wait" if wait is not None else "expect" if expect is not None else "kind"
        if key in found:
            raise _Bad(f"poll {pid} 的 {key if key != 'kind' else 'open / choice'} 写了两次")
        if key == "after":
            if not IDENT_RE.fullmatch(after):
                raise _Bad(f"after= 后面写段的 id（如 after=b4），而不是「{after}」")
            found[key] = after
        elif key == "wait":
            if not re.fullmatch(r"\d+", wait) or not POLL_WAIT[0] <= int(wait) <= POLL_WAIT[1]:
                raise _Bad(f"wait= 写等待的秒数，{POLL_WAIT[0]} 到 {POLL_WAIT[1]} 之间的整数，而不是「{wait}」")
            found[key] = int(wait)
        elif key == "expect":
            found[key] = _poll_value(expect, "expect=")
        else:
            if word not in POLL_KINDS:
                raise _Bad(f"poll {pid} 看不懂「{word}」：写 after=…、open 或 choice、expect=…、wait=…")
            found[key] = word
    if "after" not in found:
        raise _Bad(f"poll {pid} 要写 after=<段>：它跟在哪一段后面")
    if "kind" not in found:
        raise _Bad(f"poll {pid} 要写 open（说出或打出答案）或 choice（选择题）")
    return PollBlock(id=pid, line=no, after=str(found["after"]), kind=str(found["kind"]),
                     expect=found.get("expect"), wait=found.get("wait"))  # type: ignore[arg-type]


def _poll_opt(rest: str, no: int, poll: PollBlock) -> None:
    """``opt B {=W.s2} why=…``: appended to ``poll.opts``. A bad line with a readable letter is still counted (with
    a placeholder value; the script fails anyway), so the letters after it are not reported too."""
    if poll.kind != "choice":
        raise _Bad(f"poll {poll.id} 是 open，不能写 opt（选项只属于 choice）")
    i = OPT_LETTERS.index(poll.opts[-1].letter) + 1 if poll.opts and poll.opts[-1].letter in OPT_LETTERS else 0
    if i >= len(OPT_LETTERS):
        raise _Bad(f"poll {poll.id} 最多 {len(OPT_LETTERS)} 个选项")
    letter = rest[:1]
    try:
        m = OPT_RE.fullmatch(rest)
        if not m:
            raise _Bad("选项要写成「opt <字母> {=W.x} [why=错因]」或「opt <字母> $…$ [why=错因]」")
        _, value, why = m.groups()
        if why is not None and not why.strip():
            raise _Bad(f"选项 {letter} 的 why= 后面是空的")
        if letter != OPT_LETTERS[i]:
            raise _Bad(f"poll {poll.id} 的选项按 A、B、C、D 的顺序写，这里应是 {OPT_LETTERS[i]}，而不是「{letter}」")
        poll.opts.append(Opt(no, letter, _poll_value(value, f"选项 {letter} "), why.strip() if why is not None else None))
    except _Bad:
        if letter.upper() in OPT_LETTERS:
            poll.opts.append(Opt(no, letter.upper(), "?", None))
        raise


def _poll_done(poll: PollBlock) -> list[Diag]:
    """Structure of a finished poll block (the meaning, rules P1–P4, is the compiler's)."""
    diags = []
    for group, zh in POLL_GROUP_ZH.items():
        if not getattr(poll, group):
            diags.append(Diag(poll.line, None, f"poll {poll.id} 缺少 {zh}"))
    if poll.kind == "open" and poll.expect is None:
        diags.append(Diag(poll.line, None, f"poll {poll.id} 是 open，要写 expect=<期望答案>（槽位 {{=W.x}} 或 $…$）"))
    if poll.kind == "choice" and len(poll.opts) < 2:
        diags.append(Diag(poll.line, None, f"poll {poll.id} 是 choice，至少要两个 opt 行"))
    return diags


# ---------------------------------------------------------------- live answers (v0.6)


def fold_imports(fb: FigBlock, facts: Mapping[str, Fact]) -> CalcScene:
    """The scene the kernel evaluates for a calc block with imports (the ``% `` lines of a live answer): each
    ``% let h = F.be`` becomes ``let h = <SymPy exact value of F.be>`` in front of the block's own lets, and the
    block is otherwise unchanged. ``facts`` maps ``"F.be"`` to the fact computed by the earlier figure. Only facts
    with one number (``float`` not null) can be imported; anything else raises ``ScriptError`` with the import's
    line. Without imports the scene is returned as it is."""
    sc = fb.scene
    if not fb.imports:
        return sc  # type: ignore[return-value]
    assert isinstance(sc, CalcScene)
    diags, lets = [], []
    for imp in fb.imports:
        fact = facts.get(imp.src)
        if fact is None:
            diags.append(Diag(imp.line, None, f"事实 {imp.src} 不存在（% let 只能取前面图里算出的事实）"))
        elif fact.float is None:
            diags.append(Diag(imp.line, None, f"{imp.src} 不是一个数（{fact.kind}），不能拿来现算"))
        else:
            lets.append(ConstDecl(name=imp.name, expr=fact.exact, line=imp.line))
    if diags:
        raise ScriptError(diags)
    return sc.model_copy(update={"lets": [*lets, *sc.lets]})


_LOST = "lost"  # drawing-block target after a bad header: its statements are skipped, not reported one by one
FLAT_USAGE = "flat 要写成「flat <立体图名> <多边形的顶点连写> [同一平面上的点 …] [参数=值]」，如 flat F BDE O"


def _live_line(line: str, no: int, sec: Section | None, state: dict, figs: list[dict]) -> None:
    """One ``% `` line of a qa branch. v0.6: a calc statement of the live calc block ``Z`` (made by its first statement).
    v1.1 (docs/V11-ARCH.md §3): in a ``qa live<k>`` branch, also the header lines ``% on F`` / ``% fig Y <kind>`` /
    ``% calc`` and the drawing statements under the first two. The lines form one block, before the first sentence or
    (beginning with a header line) right after it; ``state`` holds the block: ``owner`` (the qa branch), ``start``,
    ``last`` (line of the last ``% `` line), ``lines`` / ``draw`` / ``per`` (counts), ``heads`` (headers seen),
    ``target`` (None = Z, a figure dict, or ``_LOST``) and ``fig`` (Z once made)."""
    if sec is None or sec.kind != "qa":
        raise _Bad("% 行只能写在临场回答（qa 分支）里")
    stmt = line[1:].strip()
    head, _, rest = stmt.partition(" ")
    rest = rest.split(" #")[0].split("\t#")[0].strip()
    live_qa = bool(LIVE_QA_RE.fullmatch(sec.id))
    header = head in LIVE_HEADERS
    if state.get("owner") not in (None, sec.id):
        if (sec.id, state["owner"]) in state.setdefault("refused", set()):
            return  # reported at this branch's first `% ` line
        state["refused"].add((sec.id, state["owner"]))
        raise _Bad(f"只有一个 qa 分支能写 % 行（qa {state['owner']} 已经写了）")
    if state.get("dead"):
        return  # the block is misplaced: reported once, at its first line
    if header and not live_qa:
        raise _Bad(f"「% {head}」是现场回答画图用的头行，只能写在 qa live<k> 里，备课的 qa 分支不能写")
    if state.get("start") is None:
        if sec.says and not (live_qa and header and len(sec.says) == 1):
            if live_qa:
                state.update(owner=sec.id, dead=True)  # v1.1: one report, not one per line (v0.6: every line)
            where = "，或者以头行（% on / % fig / % calc）开头、紧跟在第一句后面" if live_qa else ""
            raise _Bad(f"% 行要写在这个 qa 分支的第一句讲稿（>）前面{where}")
        state.update(owner=sec.id, start=no, last=no, lines=0, draw=0, per=0, heads=set(), target=None)
    elif state["last"] != state.get("prev"):
        state["dead"] = True
        raise _Bad("% 行要写成连续的一块，中间不能夹讲稿行或动作行")
    else:
        state["last"] = no
    if live_qa:
        state["lines"] += 1
        if state["lines"] > LIVE_BLOCK_MAX:
            if state["lines"] == LIVE_BLOCK_MAX + 1:
                raise _Bad(f"% 块最多 {LIVE_BLOCK_MAX} 行（头行、演算行、画图语句都算）；画不下就少画，或者不画")
            return
    if header:
        _live_header(head, rest, no, sec, state, figs)
        return
    target = state["target"]
    if target is _LOST:
        return
    if target is None:
        _live_calc(head, rest, no, sec, state, figs)
        return
    state["draw"] += 1
    state["per"] += 1
    if state["draw"] > LIVE_DRAW_MAX:
        if state["draw"] == LIVE_DRAW_MAX + 1:
            raise _Bad(f"一个回答的画图语句合计最多 {LIVE_DRAW_MAX} 行")
        return
    if state["per"] > LIVE_FIG_MAX:
        if state["per"] == LIVE_FIG_MAX + 1:
            raise _Bad(f"一张图的画图语句最多 {LIVE_FIG_MAX} 行")
        return
    target["live_lines"].append(no)
    try:
        _live_draw(head, rest, no, target, first=state["per"] == 1)
    except _Bad:
        target["bad"].add(head)  # reported already; do not also report "Y needs its first line"
        raise


def _live_header(head: str, rest: str, no: int, sec: Section, state: dict, figs: list[dict]) -> None:
    """``% on F`` / ``% fig Y <kind>`` / ``% calc``: where the following ``% `` lines go."""
    if head in state["heads"]:
        what = {"on": "只能接着画一张图", "fig": "只能另画一张图", "calc": "演算行写在一处"}[head]
        state["target"] = _LOST
        raise _Bad(f"「% {head}」在一个回答里只能写一次（{what}）")
    state["heads"].add(head)
    state["per"] = 0
    if head == "calc":
        state["target"] = None
        if rest:
            raise _Bad("% calc 单独一行，后面不写东西（之后的 % 行回到现算块 Z）")
        return
    state["target"] = _LOST
    if head == "on":
        if not IDENT_RE.fullmatch(rest):
            raise _Bad("% on 后面写课里的一张图的名字，如「% on F」")
        target = next((f for f in figs if f["name"] == rest and not f.get("live")), None)
        if target is None:
            raise _Bad(f"课里没有图「{rest}」；% on 只能在课里已有的图上接着画")
        if target["kind"] not in LIVE_ADD_HEADS:
            raise _Bad(f"图「{rest}」是 {target['kind']}，现场回答只能在 {'、'.join(LIVE_ADD_HEADS)} 的图上接着画")
        target.setdefault("live_lines", [])
        state["target"] = target
        return
    words = rest.split()
    if len(words) != 2:
        forms = "或".join(f"「% fig {LIVE_NEW} {k}」" for k in LIVE_NEW_KINDS)
        raise _Bad(f"另画一张图写成{forms}")
    name, kind = words
    if name != LIVE_NEW:
        raise _Bad(f"另画的图名字固定是 {LIVE_NEW}，而不是「{name}」")
    if kind not in LIVE_NEW_KINDS:
        raise _Bad(f"另画的图只能是 {'、'.join(LIVE_NEW_KINDS)}，不能是「{kind}」")
    if any(f["name"] == LIVE_NEW for f in figs):
        raise _Bad(f"课里已经有图「{LIVE_NEW}」，这节课的回答不能另画")
    new = _new_fig(LIVE_NEW, kind, no)
    new.update(live=sec.id, live_lines=[])
    z = next((i for i, f in enumerate(figs) if f["name"] == LIVE_FIG and f.get("live")), None)
    figs.insert(len(figs) if z is None else z, new)  # before Z: `% let t = Y.zbe` takes a fact of Y
    state["target"] = new


def _live_draw(head: str, rest: str, no: int, fig: dict, first: bool) -> None:
    """A drawing statement under ``% on F`` (a lesson figure, §3.2) or ``% fig Y <kind>`` (§3.3)."""
    kind, new = fig["kind"], bool(fig.get("live"))
    if new and first:
        if head not in LIVE_NEW_KINDS[kind]:
            begin = " 或 ".join(LIVE_NEW_KINDS[kind])
            why = "（形状由立体图给出）" if kind == "plane2d" else "（立体模板）"
            raise _Bad(f"另画的 {kind} 图第一条语句是 {begin}{why}，而不是「{head[:20]}」")
    elif head not in LIVE_ADD_HEADS[kind]:
        allowed = " ".join(LIVE_ADD_HEADS[kind])
        if new:
            raise _Bad(f"另画的 {kind} 图里，第一条语句之后只能写 {allowed}，不能写「{head[:20]}」")
        raise _Bad(f"在课里的 {kind} 图上接着画只能写 {allowed}，不能写「{head[:20]}」（课里的图不能改形状和坐标系）")
    if head in ("ask", "prove"):
        name = rest.partition("=")[0].strip()
        if not LIVE_NAME_RE.fullmatch(name):
            raise _Bad(f"现场回答里新的 {head} 名字以 z 开头（如 zom、zc1），而不是「{name[:20]}」")
    if head in LIVE_ONLY_HEADS.get(kind, ()):
        _plane_flat(rest, no, fig)
    else:
        _model_line(head, rest, no, fig)


def _live_calc(head: str, rest: str, no: int, sec: Section, state: dict, figs: list[dict]) -> None:
    """A calc statement of the live calc block ``Z`` (v0.6), made by its first statement."""
    live = state.get("fig")
    if live is None:
        if any(f["name"] == LIVE_FIG for f in figs):
            raise _Bad(f"脚本里已经有图「{LIVE_FIG}」，% 行算出的块要用这个名字")
        live = {"name": LIVE_FIG, "kind": "calc", "line": no, "seg_lines": {}, "bad": set(), "once": set(),
                "aux": {"names": set(), "funcs": set(), "items": set(), "labels": 0, "imports": []},
                "asks": [], "proves": [], "checks": [], "vars": [], "funcs": [], "lets": [], "live": sec.id}
        figs.append(live)
        state["fig"] = live
    try:
        if head not in KIND_HEADS["calc"]:
            raise _Bad(f"% 后面写一条 calc 语句：{' / '.join(KIND_HEADS['calc'])}，而不是「{head[:20]}」")
        m = IMPORT_RE.fullmatch(rest) if head == "let" else None
        if m:
            name, src = m.groups()
            if not NAME_RE.fullmatch(name):
                raise _Bad(f"let 的名字应以小写字母开头，而不是「{name}」")
            if src.partition(".")[0] == LIVE_FIG:
                raise _Bad(f"% let 取的是前面图里的事实，不能取 {LIVE_FIG} 自己的")
            live["aux"]["imports"].append(CalcImport(_calc_name(live, name, head), src, no))
        else:
            _model_line(head, rest, no, live)
    except _Bad:
        live["bad"].add("ask")  # reported already; do not also report "needs an ask"
        raise


def _plane_flat(rest: str, no: int, fig: dict) -> None:
    """``flat F BDE [O …] [h=sqrt(2)] [h=W.hc]`` (v1.1, §3.4; live drawing blocks only): points of the solid figure
    ``F`` laid flat in their true shape — a polygon (three or more vertices in order) and single points in its plane —
    and values for the solid's params, as for ``net``. Whether the points are F's, coplanar and not collinear is the
    compiler's (``plane.flat_pts``); the isometry is the kernel's."""
    if fig.get("flat") is not None:
        raise _Bad("一张图只能有一行 flat")
    if fig["pts"] or fig["axes"] or fig["net"] is not None:
        raise _Bad("flat 与 pt、axes、net 不能在同一张图里")
    words = rest.split()
    if len(words) < 2 or not IDENT_RE.fullmatch(words[0]):
        raise _Bad(FLAT_USAGE)
    poly = split_points(words[1])
    if poly is None or len(poly) < 3 or len(set(poly)) != len(poly) or any(p.endswith("'") for p in poly):
        raise _Bad(f"flat 的多边形是三个以上不同的顶点连写（立体图里的点名，不带撇），而不是「{words[1]}」；{FLAT_USAGE}")
    extra: list[str] = []
    given: dict[str, str] = {}
    for w in words[2:]:
        if "=" in w:
            key, _, val = w.partition("=")
            if not NAME_RE.fullmatch(key) or not val:
                raise _Bad(f"flat 的参数要写成「名字=值」（值里不要空格），而不是「{w}」")
            if key in given:
                raise _Bad(f"flat 的参数「{key}=」写了两次")
            if FACT_REF_RE.fullmatch(val) and ":" not in val:
                given[key] = val
            else:
                given[key] = _scalar(_tree("m_expr", val).children[0], FUNC_FNS)
            continue
        if given:
            raise _Bad("flat 的参数（名字=值）写在所有的点后面")
        if not POINT_RE.fullmatch(w) or w.endswith("'"):
            raise _Bad(f"flat 的多边形后面是同一平面上的单个点，一个一个写（如 flat F BDE O M），而不是「{w}」")
        if w in poly or w in extra:
            raise _Bad(f"点 {w} 在 flat 里写了两次")
        extra.append(w)
    fig["aux"]["names"].update(poly + extra)
    fig["aux"]["items"].add("".join(poly))
    fig["flat"] = {"solid": words[0], "poly": poly, "extra": extra, "given": given, "line": no}


# ---------------------------------------------------------------- file


def _new_fig(name: str, kind: str, no: int) -> dict:
    """The dict a fig block is collected in (validated into its scene when the file is read)."""
    fig = {"name": name, "kind": kind, "line": no, "seg_lines": {}, "bad": set(), "once": set(),
           "aux": {"names": set(), "funcs": set(), "items": set(), "labels": 0}}
    if kind in _FACT_KINDS:
        fig.update({"asks": [], "proves": [], "checks": []})
    fig.update({"solid3d": {"solid": None, "params": [], "lets": [], "segs": []},
                "plot2d": {"funcs": [], "span": None, "lets": [], "sliders": []},
                "chem": {"rxn": None},
                "pedigree": {"alleles": ["A", "a"], "inds": [], "mates": [], "mode": None, "lets": []},
                "mol3d": {"mols": []},
                "calc": {"vars": [], "funcs": [], "lets": []},
                "line1d": {"sets": [], "pts": []},
                "diagram": {"pts": [], "items": []},
                "plane2d": {"axes": False, "pts": [], "lets": [], "items": [], "net": None}}[kind])
    return fig


def parse(text: str) -> Script:
    script = Script()
    diags: list[Diag] = []
    figs: list[dict] = []
    fig: dict | None = None  # the open fig block
    lost_fig = False  # the last `fig` header was bad: its statements are skipped, not reported one by one
    sec: Section | None = None
    seen_ids: set[tuple[str, str]] = set()
    has_header = False
    poll: PollBlock | None = None  # v0.6: the open poll block
    poll_last: Say | None = None  # its last sentence, of any group (action lines attach to it)
    lost_poll = False  # the last `poll` header was bad: its lines are skipped
    live: dict = {}  # v0.6: the calc block of the `% ` lines ("fig") and the qa branch that wrote them ("owner"); v1.1:
    # the drawing block's state (see _live_line) and "prev", the line number of the line before the current one
    last_no = 0

    def close_poll() -> None:
        nonlocal poll, poll_last, lost_poll
        if poll is not None:
            diags.extend(_poll_done(poll))
        poll, poll_last, lost_poll = None, None, False

    for no, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        live["prev"], last_no = last_no, no
        head, _, rest = line.partition(" ")
        rest = rest.strip()
        body = sec is not None or poll is not None or lost_poll or bool(script.polls)
        try:
            if (poll is not None or lost_poll) and (line[0] in POLL_GROUPS or line[0] == "@" or head == "opt"):
                if lost_poll:
                    continue
                assert poll is not None
                if line[0] in POLL_GROUPS:
                    poll_last = Say(no, [])
                    getattr(poll, POLL_GROUPS[line[0]]).append(poll_last)
                    poll_last.parts = _say_parts(line[1:].strip())
                elif line[0] == "@":
                    m = ACTION_RE.fullmatch(line)
                    if not m:
                        raise _Bad("动作行要写成「@n <动词> …」")
                    if poll_last is None:
                        raise _Bad("动作行必须跟在一句讲稿（> + - =）后面")
                    poll_last.actions.append(_action(no, int(m.group(1)), m.group(2), m.group(3).strip()))
                else:
                    _poll_opt(rest, no, poll)
            elif line[0] in "+-=" or head == "opt":
                raise _Bad("+ - = 行和 opt 行只能写在 poll 块里")
            elif line.startswith("%"):
                _live_line(line, no, sec, live, figs)
            elif head == "poll":
                close_poll()
                fig, lost_fig, sec, lost_poll = None, False, None, True
                if not script.stanzas:
                    raise _Bad("poll 块写在它跟着的那个 stanza 后面")
                block = _poll_header(rest, no)
                if any(p.id == block.id for p in script.polls):
                    raise _Bad(f"poll 的 id「{block.id}」重复")
                poll, lost_poll = block, False
                script.polls.append(poll)
            elif line.startswith(">"):
                if sec is None:
                    raise _Bad("讲稿行（>）必须写在 stanza 或 qa 下面")
                sec.says.append(Say(no, _say_parts(line[1:].strip())))
            elif line.startswith("@"):
                m = ACTION_RE.fullmatch(line)
                if not m:
                    raise _Bad("动作行要写成「@n <动词> …」")
                if sec is None or not sec.says:
                    raise _Bad("动作行必须跟在一句讲稿（>）后面")
                sec.says[-1].actions.append(_action(no, int(m.group(1)), m.group(2), m.group(3).strip()))
            elif head == "lesson":
                if has_header:
                    raise _Bad("lesson 头只能出现一次")
                has_header = True
                lid, _, title = rest.partition(" ")
                if not re.fullmatch(r"[\w.-]+", lid, re.A):
                    raise _Bad("lesson 头要写成「lesson <id> <标题>」")
                script.id, script.title, script.line = lid, title.strip(), no
            elif head == "use":
                for alias in rest.split():
                    if not IDENT_RE.fullmatch(alias) or alias in dict(script.uses):
                        raise _Bad(f"use 的材料别名「{alias}」不合法或重复")
                    script.uses.append((alias, no))
            elif head == "!unsupported":
                script.unsupported.append((rest or "未说明原因", no))
            elif head in ("tier", "aim"):
                fig, lost_fig = None, False
                if body:
                    raise _Bad(f"{head} 是脚本头，要写在第一个 stanza 之前")
                if getattr(script, f"{head}_line") is not None:
                    raise _Bad(f"{head} 只能写一次")
                if head == "tier":
                    if rest not in TIERS:
                        raise _Bad(f"tier 后面写 {' 或 '.join(TIERS)}，而不是「{rest}」")
                    script.tier, script.tier_line = rest, no
                else:
                    if not rest:
                        raise _Bad("aim 后面写这节课的核心问题，一句话")
                    script.aim, script.aim_line = rest, no
            elif head == "brief":
                if sec is None or sec.kind != "stanza":
                    raise _Bad("brief 写在 stanza 下面，一句话概括这一段")
                if sec.brief_line is not None:
                    raise _Bad(f"stanza {sec.id} 的 brief 只能写一次")
                if not rest:
                    raise _Bad("brief 后面要写一句话")
                sec.brief, sec.brief_line = rest, no
            elif head == "fig":
                fig, lost_fig = None, True
                if body:
                    raise _Bad("fig 块必须写在第一个 stanza 之前")
                name, kind = _tree("m_fig", rest).children
                if kind not in FIG_KINDS:
                    raise _Bad(f"只支持 {'、'.join(sorted(FIG_KINDS))}，不支持「{kind}」")
                if any(f["name"] == name for f in figs):
                    raise _Bad(f"图「{name}」重复定义")
                fig = _new_fig(str(name), str(kind), no)
                figs.append(fig)
                lost_fig = False
            elif head in MODEL_HEADS:
                if fig is None and lost_fig:
                    continue
                if fig is None:
                    raise _Bad(f"「{head}」只能写在 fig 块里（呈现层不能新增实体或事实）")
                _model_line(head, rest.split(" #")[0].split("\t#")[0].strip(), no, fig)
            elif head in ("stanza", "qa"):
                close_poll()
                fig, lost_fig = None, False
                sid, _, tail = rest.partition(" ")
                if not IDENT_RE.fullmatch(sid):
                    raise _Bad(f"{head} 要写成「{head} <id> …」，id 由字母、数字、下划线组成")
                if (head, sid) in seen_ids:
                    raise _Bad(f"{head} 的 id「{sid}」重复")
                seen_ids.add((head, sid))
                sec = Section(kind=head, id=sid, line=no)
                if head == "stanza":
                    sec.title = tail.strip()
                    script.stanzas.append(sec)
                else:
                    sec.triggers = [t.strip() for t in re.split(r"[|｜]", tail) if t.strip()]
                    script.qas.append(sec)
            else:
                raise _Bad(f"看不懂这一行：「{line[:40]}」")
        except _Bad as e:
            diags.append(Diag(no, None, str(e)))
            if line.startswith(">") and sec is not None:
                sec.says.append(Say(no, []))  # keep the following action lines attached
            elif head in MODEL_HEADS and fig is not None:
                fig["bad"].add(head)  # reported already; do not also report "missing solid / func / rxn"
    close_poll()

    for f in figs:
        line, seg_lines, bad = f.pop("line"), f.pop("seg_lines"), f.pop("bad")
        owner, imports = f.pop("live", None), f["aux"].get("imports", [])
        live_lines = f.pop("live_lines", [])
        f.pop("once"), f.pop("aux")
        need = REQUIRED[f["kind"]]
        alts = need.split(" 或 ")
        if not any(f[_REQUIRED_KEY.get(h, h)] for h in alts) and not f.get("flat"):
            if owner and f["kind"] != "calc":  # v1.1: the figure Y of a live answer
                if not bad:
                    first = " 或 ".join(LIVE_NEW_KINDS[f["kind"]])
                    diags.append(Diag(line, None, f"另画的图 {f['name']} 下面要先写一行 {first}"))
            elif not bad & set(alts):
                what = "% 行里至少要有一条 ask（现算的量）" if owner else f"图「{f['name']}」缺少 {need} 行"
                diags.append(Diag(line, None, what))
            continue
        if not diags:
            script.figs.append(FigBlock(_SCENE.validate_python(f), line, seg_lines, live=owner, imports=imports,
                                        live_lines=live_lines))
    if diags:
        raise ScriptError(diags)
    return script
