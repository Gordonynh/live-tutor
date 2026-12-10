"""``parse(text) -> Script``: line-oriented reader for ``.bs`` files (MVP-ARCH §4.1, §9.2;
figure kinds ``plot2d`` and ``chem``: docs/V02-ARCH.md §2; ``pedigree`` and ``mol3d``:
docs/V03-ARCH.md §2).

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

from contracts import AnyScene, Call

from .errors import Diag, ScriptError
from .nodes import Action, Cue, FigBlock, Part, Ref, Say, Script, Section, Slot

# Figure kinds this parser / compiler implements (docs/V02-ARCH.md §2, docs/V03-ARCH.md §2). Each
# kind has its own model-layer statements (``KIND_HEADS``), measures and predicates; the
# presentation layer is shared.
FIG_KINDS = frozenset({"solid3d", "plot2d", "chem", "pedigree", "mol3d"})

TEMPLATES = {"pyramid", "prism", "cube", "cuboid"}
SOLID_KEYS = {"apex", "base", "over", "height", "top"}
BASES = {"square", "rect", "rtri", "regtri"}
CONSTRUCTORS = {"mid", "foot", "meet", "divide"}
MEASURES = {"len", "ang", "dihedral", "line_plane", "line_line", "dist", "volume", "area", "cos", "sin", "tan"}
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

VERBS = {"jot", "eq", "show", "pulse", "mark", "meas", "view", "grid"}
ROLES = {"headline", "derive", "remark", "conclusion"}
STYLES = {"rule", "ring", "frame", "shade", "bar"}
KIND_HEADS = {  # model-layer statements per figure kind, in the order they are listed to the author
    "solid3d": ("solid", "param", "let", "seg", "ask", "prove", "check"),
    "plot2d": ("func", "span", "let", "ask", "prove", "check"),
    "chem": ("rxn", "ask", "prove", "check"),
    "pedigree": ("gene", "ind", "mate", "mode", "let", "ask", "prove", "check"),
    "mol3d": ("mol", "ask", "prove", "check"),
}
MODEL_HEADS = {head for heads in KIND_HEADS.values() for head in heads}
# the statement a fig block cannot do without
REQUIRED = {"solid3d": "solid", "plot2d": "func", "chem": "rxn", "pedigree": "ind", "mol3d": "mol"}
_REQUIRED_KEY = {"func": "funcs", "ind": "inds", "mol": "mols"}  # where the scene keeps it (default: its own name)

POINT = r"[A-Z][0-9]*"
POINT_RE = re.compile(POINT)
POINTS_RE = re.compile(f"(?:{POINT})+")
NAME_RE = re.compile(r"[a-z_][A-Za-z0-9_]*")
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_ID = r"[A-Za-z_][A-Za-z0-9_]*"
SLOT_RE = re.compile(r"\{([=?])(%s)\.(%s)(?::(%s))?\}" % (_ID, _ID, _ID))
SAY_RE = re.compile(r"@(\d+)|" + SLOT_RE.pattern)
ACTION_RE = re.compile(r"@(\d+)\s+([A-Za-z_]+)\s*(.*)")

STARTS = ["m_fig", "m_solid", "m_param", "m_def", "m_seg", "m_check", "m_func", "m_span",
          "a_refs", "a_mark", "a_view", "a_grid"]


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
            if len(vals) > 1 or key == "top":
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
    if fmt is not None and (kind == "?" or fmt != "deg"):
        raise _Bad(f"槽位「{m.group(0)}」的格式只能是 :deg，且只用于 {{=…}}")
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


def _ref(node: Tree) -> Ref:
    *ids, args = node.children
    return Ref(str(ids[0]), tuple(str(i) for i in ids[1:]),
               tuple(str(a) for a in args.children) if args is not None else None)


def _action(no: int, cue: int, verb: str, rest: str) -> Action:
    if verb not in VERBS:
        raise _Bad(f"未知的动词「{verb}」，可用：{'、'.join(sorted(VERBS))}")
    act = Action(line=no, cue=cue, verb=verb)
    if verb in ("jot", "eq"):
        head, sep, text = rest.partition(":=")
        head, text = head.strip(), text.strip()
        if not sep or not text:
            raise _Bad(f"{verb} 要写成「{verb}{' <角色>' if verb == 'jot' else ''} := 内容」")
        if verb == "jot":
            if head not in ROLES:
                raise _Bad(f"jot 的角色「{head}」不认识，可用：{'、'.join(sorted(ROLES))}")
            act.role = head
        elif head:
            raise _Bad("eq 和 := 之间不能有别的东西")
        act.text = _payload(text)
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


# ---------------------------------------------------------------- file


def parse(text: str) -> Script:
    script = Script()
    diags: list[Diag] = []
    figs: list[dict] = []
    fig: dict | None = None  # the open fig block
    lost_fig = False  # the last `fig` header was bad: its statements are skipped, not reported one by one
    sec: Section | None = None
    seen_ids: set[tuple[str, str]] = set()
    has_header = False

    for no, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, rest = line.partition(" ")
        rest = rest.strip()
        try:
            if line.startswith(">"):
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
            elif head == "fig":
                fig, lost_fig = None, True
                if sec is not None:
                    raise _Bad("fig 块必须写在第一个 stanza 之前")
                name, kind = _tree("m_fig", rest).children
                if kind not in FIG_KINDS:
                    raise _Bad(f"只支持 {'、'.join(sorted(FIG_KINDS))}，不支持「{kind}」")
                if any(f["name"] == name for f in figs):
                    raise _Bad(f"图「{name}」重复定义")
                fig = {"name": str(name), "kind": str(kind), "asks": [], "proves": [], "checks": [], "line": no,
                       "seg_lines": {}, "bad": set(), "once": set()}
                fig.update({"solid3d": {"solid": None, "params": [], "lets": [], "segs": []},
                            "plot2d": {"funcs": [], "span": None, "lets": []},
                            "chem": {"rxn": None},
                            "pedigree": {"alleles": ["A", "a"], "inds": [], "mates": [], "mode": None, "lets": []},
                            "mol3d": {"mols": []}}[fig["kind"]])
                figs.append(fig)
                lost_fig = False
            elif head in MODEL_HEADS:
                if fig is None and lost_fig:
                    continue
                if fig is None:
                    raise _Bad(f"「{head}」只能写在 fig 块里（呈现层不能新增实体或事实）")
                _model_line(head, rest.split(" #")[0].split("\t#")[0].strip(), no, fig)
            elif head in ("stanza", "qa"):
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

    for f in figs:
        line, seg_lines, bad = f.pop("line"), f.pop("seg_lines"), f.pop("bad")
        f.pop("once")
        need = REQUIRED[f["kind"]]
        if not f[_REQUIRED_KEY.get(need, need)]:
            if need not in bad:
                diags.append(Diag(line, None, f"图「{f['name']}」缺少 {need} 行"))
            continue
        if not diags:
            script.figs.append(FigBlock(_SCENE.validate_python(f), line, seg_lines))
    if diags:
        raise ScriptError(diags)
    return script
