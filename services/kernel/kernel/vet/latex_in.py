"""LaTeX → SymPy for the vet layer (docs/V05-ARCH.md §2.4.3, revisions 6 and 9).

Model output is untrusted, so this is a whitelist reader of our own: a lexer, a token-level
pre-rewrite and a hand-written recursive-descent parser that builds the SymPy tree from a fixed set
of nodes. Nothing goes through ``eval`` / ``sympify`` / ``parse_expr`` / ``parse_latex``. The
SymPy ``parse_latex`` lark backend was measured against ``fixtures/vet_vectors.json`` and is not
used (it reads ``a_{10}=29``, ``1<x<3`` and ``20\\,\\text{m/s}`` as errors, ``BE`` as ``B*E`` and turns
whole numeric relations into ``True`` / ``False``); a hand-written parser was chosen over a Lark LALR
grammar because LaTeX's implicit multiplication and the argument extent of ``\\sin 2x`` conflict in
LALR. See docs/handoff/V05-C.md for the measured coverage of both.

Steps, in order:

1. Normalise: full-width → half-width, ``−×÷·`` and the Unicode relation / set symbols to their
   commands, ``²`` ``³`` → ``^2`` ``^3``; drop ``\\left`` ``\\right`` ``\\,`` ``\\;`` ``\\!`` ``\\quad`` and the
   size commands; ``\\dfrac`` ``\\tfrac`` → ``\\frac``; ``\\cdot`` ``\\times`` → ``*``; ``^\\circ`` ``°`` → degrees
   (``·π/180``); ``\\%`` → ``/100``.
2. Lex. CJK outside ``\\text{}`` → open (``parse``; rule 5 forbids it anyway).
3. Units (v0.8, WP8-H; ``fold_units`` and ``vet/units.py``): a ``\\text{}`` / ``\\mathrm{}`` whose content is a
   physical unit (``m/s``, ``\\text{m/s}^2``, ``米``), or letters right after a number that form a unit word
   when the basis has units and binds none of them (``20 m/s``), become one ``unit`` token: a quantity, SI
   magnitude × dimension markers. Letters after a number in a basis without units, or that the basis binds,
   and unit words that cannot be checked (元, 个, °C …) → open (``unit``), as in v0.5 (the m of 20 m is never
   the mass m). Each side is then split into its SI magnitude and dimension, and ``units.reconcile`` checks
   every relation: written dimensions that disagree → ``bad``; consistent → the sides are compared as SI
   magnitudes (a side without any unit is read in the relation's unit).
4. ``\\text{或}`` / ``且`` / ``or`` / ``and`` split a piece into any / all groups; other ``\\text{}`` → parse.
5. Top level: ``\\Rightarrow`` ``\\therefore`` ``\\Leftrightarrow`` ``⇒`` ``∴`` cut segments (one derivation
   step each); relation symbols ``= < > \\le \\ge \\ne \\approx \\in`` cut a segment into sides, each side is
   parsed on its own (a numeric relation is never evaluated as a whole, so the sides keep their
   values for the diagnostic).
6. Pre-rewrite of names (by placeholder, never by guessing after parsing): a run of letters / digits
   that is a bound multi-letter name (``BE``, ``a1``) becomes one name; ``X_{…}`` / ``X_d`` becomes the
   placeholder ``X__…`` that the environment binds (``a_{10}`` → ``a(10)`` for a calc ``func a``);
   a bound function name before ``(`` is a call, ``f'(x)`` is the derivative of a bound ``f``.
7. Parse each side; decimals are exact rationals from their digits (``0.25`` → ``1/4``); the result
   must contain only whitelisted nodes (``WHITELIST``), length ≤ 400, depth ≤ 40.

Public entry: ``read(tex, env) -> list[Node]`` (one node per derivation segment) and
``parse_side(tex, env)``. Anything that cannot be read raises ``VetOpen(why)``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Protocol

import sympy as sp

from .. import calc_units as cu
from . import units as vu

MAX_LEN = 400
MAX_DEPTH = 40
MAX_DIGITS = 15
MAX_EXP = 200  # |integer exponent| on a numeric base
MAX_FACT = 200

# Common unit letters (§2.4.3 item 6) plus the usual length prefixes; longest first when matching. Since v0.8 only
# the fallback for letters after a number that cannot be read as a unit here (open / unit).
UNIT_LETTERS = ("mol", "min", "kg", "Pa", "Hz", "km", "cm", "mm", "m", "s", "g", "N", "J", "W", "V", "A", "K",
                "h", "L")
_UNIT_TEXT = set(UNIT_LETTERS) | {"ms", "kJ", "kW", "mA", "mL", "t", "C", "Ω", "°C", "rad"}
_UNIT_ZH = ("厘米", "毫米", "千米", "公里", "千克", "小时", "分钟", "平方米", "立方米", "米", "秒", "克", "牛", "焦",
            "瓦", "伏", "安", "元", "度", "吨", "升", "毫升", "天", "年", "个", "人", "次", "分", "时")
OR_WORDS = {"或", "或者", "or"}
AND_WORDS = {"且", "并且", "and"}

WHITELIST = (
    sp.Add, sp.Mul, sp.Pow, sp.Symbol, sp.Integer, sp.Rational, sp.Float, sp.Abs, sp.exp, sp.log, sp.sin, sp.cos,
    sp.tan, sp.asin, sp.acos, sp.atan, sp.factorial, sp.binomial, sp.floor, sp.ceiling, sp.Sum, sp.Product,
    sp.Limit, sp.Derivative, sp.Integral, sp.Tuple,
)
_CONSTS = (sp.pi, sp.E, sp.I, sp.oo, -sp.oo)

GREEK = {"alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta", "iota",
         "kappa", "lambda", "mu", "nu", "xi", "rho", "sigma", "tau", "upsilon", "phi", "varphi", "chi", "psi",
         "omega", "Gamma", "Delta", "Theta", "Lambda", "Sigma", "Phi", "Psi", "Omega"}
FUNCS = {"sin", "cos", "tan", "cot", "sec", "csc", "ln", "log", "lg", "exp", "arcsin", "arccos", "arctan"}
_SKIP = {"left", "right", "big", "Big", "bigl", "bigr", "Bigl", "Bigr", "bigg", "Bigg", "biggl", "biggr", "quad",
         "qquad", "displaystyle", "textstyle", "limits", "nolimits", "middle"}
_ALIAS = {
    "dfrac": ("cmd", "frac"), "tfrac": ("cmd", "frac"), "cfrac": ("cmd", "frac"), "frac": ("cmd", "frac"),
    "dbinom": ("cmd", "binom"), "tbinom": ("cmd", "binom"), "binom": ("cmd", "binom"),
    "cdot": ("op", "*"), "times": ("op", "*"), "ast": ("op", "*"), "div": ("op", "/"),
    "le": ("rel", "le"), "leq": ("rel", "le"), "leqslant": ("rel", "le"), "leqq": ("rel", "le"),
    "ge": ("rel", "ge"), "geq": ("rel", "ge"), "geqslant": ("rel", "ge"), "geqq": ("rel", "ge"),
    "ne": ("rel", "ne"), "neq": ("rel", "ne"), "lt": ("rel", "lt"), "gt": ("rel", "gt"),
    "approx": ("rel", "approx"), "thickapprox": ("rel", "approx"), "in": ("rel", "in"),
    "to": ("cmd", "to"), "rightarrow": ("cmd", "to"), "longrightarrow": ("cmd", "to"),
    "Rightarrow": ("arrow", "=>"), "Longrightarrow": ("arrow", "=>"), "implies": ("arrow", "=>"),
    "therefore": ("arrow", "=>"), "Leftrightarrow": ("arrow", "<=>"), "iff": ("arrow", "<=>"),
    "Longleftrightarrow": ("arrow", "<=>"),
    "vert": ("bar", "|"), "lvert": ("bar", "|"), "rvert": ("bar", "|"), "mid": ("bar", "|"),
    "lbrace": ("setl", "{"), "rbrace": ("setr", "}"),
    "emptyset": ("cmd", "empty"), "varnothing": ("cmd", "empty"),
    "sqrt": ("cmd", "sqrt"), "sum": ("cmd", "sum"), "prod": ("cmd", "prod"), "lim": ("cmd", "lim"),
    "int": ("cmd", "int"), "infty": ("cmd", "infty"), "pi": ("cmd", "pi"), "pm": ("cmd", "pm"), "mp": ("cmd", "mp"),
    "lfloor": ("cmd", "lfloor"), "rfloor": ("cmd", "rfloor"), "lceil": ("cmd", "lceil"), "rceil": ("cmd", "rceil"),
    "cup": ("cmd", "cup"), "cap": ("cmd", "cap"), "circ": ("cmd", "circ"),
    "arcsin": ("func", "arcsin"), "arccos": ("func", "arccos"), "arctan": ("func", "arctan"),
}
_TEXTLIKE = {"text", "mathrm", "textrm", "mbox", "operatorname", "mathit", "textit", "mathbf", "textbf", "rm"}
_UNI = {
    "≤": r"\le ", "⩽": r"\le ", "≥": r"\ge ", "⩾": r"\ge ", "≠": r"\ne ", "≈": r"\approx ", "∞": r"\infty ",
    "π": r"\pi ", "√": r"\sqrt ", "∪": r"\cup ", "∩": r"\cap ", "∈": r"\in ", "⇒": r"\Rightarrow ",
    "⟹": r"\Rightarrow ", "∴": r"\therefore ", "⇔": r"\Leftrightarrow ", "±": r"\pm ", "∓": r"\mp ",
    "°": r"^\circ ", "∅": r"\varnothing ", "→": r"\to ", "−": "-", "–": "-", "×": "*", "÷": "/", "·": "*",
    "⋅": "*", "∗": "*", "²": "^2", "³": "^3", "′": "'", "　": " ", "（": "(", "）": ")",
    "α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "θ": r"\theta ", "λ": r"\lambda ", "μ": r"\mu ",
    "ω": r"\omega ", "φ": r"\varphi ", "ρ": r"\rho ", "σ": r"\sigma ", "Δ": r"\Delta ",
}
_CJK = re.compile(r"[㐀-䶿一-鿿　-〿＀-￯]")
_DECIMAL = re.compile(r"^[+-]?\d+(\.\d+)?$")
PM = sp.Symbol("vet_pm__")  # ± marker: expanded into the + and − readings after parsing
# FIX8 #4: a written 0 with a unit (0\,\text{m}) is this symbol × markers while the dimensions are checked, so it
# keeps its dimension (0 × markers would be 0); it becomes 0 again in the side's magnitude
ZQ = sp.Symbol("vet_zero_q__", positive=True)


class VetOpen(Exception):
    """The claim cannot be judged: ``why`` is one of the ``VetWhy`` values (parse, unbound, unit…)."""

    def __init__(self, why: str, detail: str = ""):
        super().__init__(f"{why}: {detail}" if detail else why)
        self.why = why
        self.detail = detail


@dataclass(frozen=True)
class Tok:
    k: str  # num let greek cmd func op rel lp rp lb rb lc rc setl setr bar text arrow deg pct comma name dmark
    v: str


@dataclass
class Side:
    text: str  # canonical source text (tokens joined), for diagnostics and the approx rule
    expr: object  # sp.Expr (v0.8: the SI magnitude when units are involved), or an sp.Set for the right side of \in
    toks: tuple = ()
    dim: object = None  # v0.8: calc_units.Dim of a side with a unit or a quantity on it; None = bare
    err: tuple | None = None  # v0.8: ("conflict" | "mixed", message) when the side mixes dimensions
    unit: object = None  # v0.8: the calc_units.Unit the side's value is written / shown in
    num: str | None = None  # v0.8: the plain number of a side that is one number (with or without a unit)
    bare: bool = False  # v0.8: a side without units read in the relation's unit


@dataclass
class Piece:
    """One relation or chain of relations: ``sides[0] ops[0] sides[1] ops[1] …``."""

    sides: list[Side]
    ops: list[str]
    unit_state: tuple | None = None  # v0.8: None, ("bad", counter) or ("open", detail) from units.reconcile


@dataclass
class Group:
    join: str  # any | all | pm (the two readings of ±)
    kids: list = field(default_factory=list)  # Piece | Group


class Names(Protocol):
    """What the parser asks the environment (``binds.Env``)."""

    multi: frozenset

    def letter(self, name: str) -> sp.Expr: ...

    def named(self, name: str) -> sp.Expr: ...

    def subscripted(self, base: str, sub: str, arg) -> sp.Expr: ...

    def func(self, name: str): ...

    def explicit(self, key: str): ...


class NoNames:
    """Environment with no bindings (tests, the debug endpoint without a basis)."""

    multi = frozenset()

    def letter(self, name: str) -> sp.Expr:
        return {"e": sp.E, "i": sp.I}.get(name) or sp.Symbol(name, real=True)

    def named(self, name: str) -> sp.Expr:
        raise VetOpen("unbound", name)

    def subscripted(self, base: str, sub: str, arg) -> sp.Expr:
        return sp.Symbol(f"{base}__{sub}", real=True)

    def func(self, name: str):
        return None

    def explicit(self, key: str):
        return None


# ---------------------------------------------------------------- normalise + lex


def normalise(tex: str) -> str:
    out = []
    for ch in tex:
        if ch in _UNI:
            out.append(_UNI[ch])
        elif "！" <= ch <= "～":
            out.append(chr(ord(ch) - 0xFEE0))
        else:
            out.append(ch)
    # FIX8 #11: the old switch form {\rm s} is \mathrm{s}
    return _RM_SWITCH.sub(lambda m: "\\mathrm{" + m.group(2) + "}", "".join(out))


_RM_SWITCH = re.compile(r"\{\s*\\(rm|mathrm)\s+([^{}\\]*?)\s*\}")


def _group_raw(s: str, i: int) -> tuple[str, int]:
    """``s[i]`` is ``{`` (after optional spaces): return the raw content and the index after ``}``."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s) or s[i] != "{":
        # \mathrm d, \text x: one character
        if i < len(s):
            return s[i], i + 1
        raise VetOpen("parse", "missing group")
    depth, j = 0, i
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    raise VetOpen("parse", "unbalanced braces")


def lex(tex: str) -> list[Tok]:
    s = normalise(tex)
    toks: list[Tok] = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch.isspace() or ch == "~":
            if toks and toks[-1].k == "num":
                toks.append(Tok("sp", " "))  # v0.8: space after a number (20 m vs 2g), dropped by fold_units
            i += 1
        elif ch.isdigit() or (ch == "." and i + 1 < n and s[i + 1].isdigit()):
            j = i
            while j < n and s[j].isdigit():
                j += 1
            if j < n - 1 and s[j] == "." and s[j + 1].isdigit():
                j += 1
                while j < n and s[j].isdigit():
                    j += 1
            num = s[i:j]
            toks.append(Tok("num", "0" + num if num.startswith(".") else num))
            i = j
        elif ch.isascii() and ch.isalpha():
            toks.append(Tok("let", ch))
            i += 1
        elif ch == "\\":
            if i + 1 >= n:
                raise VetOpen("parse", "dangling backslash")
            nxt = s[i + 1]
            if not nxt.isalpha():
                i += 2
                if nxt in ",;:! ":
                    if toks and toks[-1].k == "num":
                        toks.append(Tok("sp", " "))
                    continue
                if nxt == "{":
                    toks.append(Tok("setl", "{"))
                elif nxt == "}":
                    toks.append(Tok("setr", "}"))
                elif nxt == "%":
                    toks.append(Tok("pct", "%"))
                else:
                    raise VetOpen("parse", f"\\{nxt}")
                continue
            j = i + 1
            while j < n and s[j].isalpha():
                j += 1
            name = s[i + 1:j]
            i = j
            if name in _SKIP:
                if name in ("left", "right", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "middle") \
                        and i < n and s[i] == ".":
                    i += 1
                continue
            if name in _TEXTLIKE:
                raw, i = _group_raw(s, i)
                prev = toks[-2] if len(toks) > 1 and toks[-1].k == "sp" else (toks[-1] if toks else None)
                toks.extend(_text_token(raw.strip(), name, prev))
                continue
            if name == "mathbb":
                raw, i = _group_raw(s, i)
                sets = {"R": "reals", "Z": "integers", "N": "naturals0", "Q": "rationals"}
                if raw.strip() not in sets:
                    raise VetOpen("parse", f"mathbb {raw}")
                toks.append(Tok("cmd", sets[raw.strip()]))
                continue
            if name in GREEK:
                toks.append(Tok("greek", name))
            elif name in FUNCS:
                toks.append(Tok("func", name))
            elif name in _ALIAS:
                k, v = _ALIAS[name]
                toks.append(Tok(k, v))
            else:
                raise VetOpen("parse", f"\\{name}")
        else:
            i += 1
            simple = {"+": ("op", "+"), "-": ("op", "-"), "*": ("op", "*"), "/": ("op", "/"), "^": ("op", "^"),
                      "_": ("op", "_"), "!": ("op", "!"), "'": ("op", "'"), "=": ("rel", "eq"), "<": ("rel", "lt"),
                      ">": ("rel", "gt"), "(": ("lp", "("), ")": ("rp", ")"), "[": ("lb", "["), "]": ("rb", "]"),
                      "{": ("lc", "{"), "}": ("rc", "}"), "|": ("bar", "|"), ",": ("comma", ",")}
            if ch in simple:
                toks.append(Tok(*simple[ch]))
            elif _CJK.match(ch):
                raise VetOpen("parse", "CJK in formula")
            else:
                raise VetOpen("parse", f"character {ch!r}")
    # ^\circ / ^{\circ} → degree marker; >= written as > = is not LaTeX, leave it
    out: list[Tok] = []
    k = 0
    while k < len(toks):
        t = toks[k]
        if t == Tok("op", "^") and k + 1 < len(toks) and toks[k + 1] == Tok("cmd", "circ"):
            out.append(Tok("deg", "°"))
            k += 2
            continue
        if (t == Tok("op", "^") and k + 3 < len(toks) and toks[k + 1].k == "lc" and toks[k + 2] == Tok("cmd", "circ")
                and toks[k + 3].k == "rc"):
            out.append(Tok("deg", "°"))
            k += 4
            continue
        out.append(t)
        k += 1
    return out


def _text_token(raw: str, cmd: str, prev: Tok | None = None) -> list[Tok]:
    if not raw:
        return []
    if cmd in ("mathrm", "operatorname", "rm") and raw in FUNCS:
        return [Tok("func", raw)]
    if cmd in ("mathrm", "rm") and prev is not None and prev.k == "num" and raw in cu.UNIT_WORDS:
        return [Tok("text", raw)]  # 10\,\mathrm{N}: an upright letter after a number is a unit (v0.8)
    if cmd in ("mathrm", "mathit", "mathbf", "rm") and len(raw) == 1 and raw.isascii() and raw.isalpha():
        return [Tok("dmark", "d")] if raw == "d" else [Tok("let", raw)]
    return [Tok("text", raw)]


def is_unit_text(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    if any(s.startswith(z) or s.endswith(z) for z in _UNIT_ZH) and len(s) <= 6:
        return True
    letters = re.sub(r"[\s/^*·.\-0-9{}()\\]", " ", s).split()
    if not letters:
        return False
    for w in letters:
        if w in _UNIT_TEXT:
            continue
        if not _segment_units(w):
            return False
    return True


def _segment_units(w: str) -> bool:
    if not w:
        return True
    return any(w.startswith(u) and _segment_units(w[len(u):]) for u in sorted(_UNIT_TEXT, key=len, reverse=True))


def _letter_run(toks: list[Tok], j: int) -> tuple[str, int]:
    run = ""
    while j < len(toks) and toks[j].k == "let":
        run += toks[j].v
        j += 1
    return run, j


def _old_unit_rule(run: str, nxt: Tok | None) -> bool:
    """v0.5 (revision 6): letters after a number that look like a unit."""
    if run and any(run == u for u in UNIT_LETTERS):
        return True
    return bool(run and any(run.startswith(u) for u in UNIT_LETTERS) and nxt in (Tok("op", "/"), Tok("op", "^"))
                and _segment_units(run))


def _bound(env, word: str) -> bool:
    """Does the basis bind this word or one of its letters (then 20 m might be 20 times the mass m)?"""
    names = getattr(env, "names", None) or {}
    table = getattr(env, "table", None) or {}
    funcs = getattr(env, "funcs", None) or {}
    return any(x in names or x in table or x in funcs for x in {word, *word})


def _power(toks: list[Tok], j: int) -> tuple[int | None, int]:
    """``^2``, ``^{-1}``, ``^-1`` at ``j`` → (power, index after), or (None, j)."""
    if j >= len(toks) or toks[j] != Tok("op", "^"):
        return None, j
    k = j + 1
    brace = k < len(toks) and toks[k].k == "lc"
    k += brace
    neg = k < len(toks) and toks[k] == Tok("op", "-")
    k += neg
    if k >= len(toks) or toks[k].k != "num" or not toks[k].v.isdigit() or (not brace and len(toks[k].v) > 1):
        return None, j
    p = int(toks[k].v) * (-1 if neg else 1)
    k += 1
    if brace:
        if k >= len(toks) or toks[k].k != "rc":
            return None, j
        k += 1
    return (p if p else None), k


def _unit_at(toks: list[Tok], j: int, env, letters: bool) -> tuple[list | None, int]:
    """One unit piece at ``j``: a ``\\text{}`` unit, or (``letters``) a run of letters that is a unit word the
    basis does not bind; with a power right after it."""
    t = toks[j] if j < len(toks) else None
    if t is None:
        return None, j
    if t.k == "text" and t.v not in OR_WORDS | AND_WORDS:
        f = vu.text_unit(t.v)
        if f is None:
            return None, j
        j += 1
    elif t.k == "greek" and t.v == "Omega" and letters:
        f, j = [("ohm", 1)], j + 1
    elif t.k == "let" and letters:
        run, k = _letter_run(toks, j)
        if run not in cu.UNIT_WORDS or _bound(env, run):
            return None, j
        f, j = [(run, 1)], k
    else:
        return None, j
    p, j = _power(toks, j)
    if p is not None:
        w, q = f[-1]
        f[-1] = (w, (1 if q > 0 else -1) * p)
    return f, j


def fold_units(toks: list[Tok], env) -> list[Tok]:
    """v0.8: unit literals → one ``unit`` token each (see the module docstring, step 3). Raises
    ``VetOpen("unit")`` for what still cannot be checked."""
    on = bool(getattr(env, "units_on", False))
    clean, gaps, pending = [], [], False
    for t in toks:  # the space markers of lex: dropped here, remembered as "a space before this token"
        if t.k == "sp":
            pending = True
            continue
        clean.append(t)
        gaps.append(pending)
        pending = False
    toks = clean
    out: list[Tok] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        after_num = bool(out) and out[-1].k == "num"
        gap = gaps[i]
        start = None
        if t.k == "text" and t.v not in OR_WORDS | AND_WORDS:
            # a unit follows what it measures: a number, a bracket or another unit (P(\text{A}) is an event)
            if out and out[-1].k in ("num", "rp", "rc", "rb", "unit"):
                start, j = _unit_at(toks, i, env, letters=False)
            if start is None and (vu.not_checked(t.v) or is_unit_text(t.v)):
                raise VetOpen("unit", t.v)
        elif after_num and t.k == "greek" and t.v == "Omega" and not _bound(env, "Omega"):
            start, j = [("ohm", 1)], i + 1  # FIX8 #11: 3\,\Omega
            p, j = _power(toks, j)
            if p is not None:
                start = [("ohm", p)]
        elif (after_num and t == Tok("greek", "mu") and i + 1 < len(toks) and toks[i + 1].k == "text"
              and not _bound(env, "mu")):
            start = vu.text_unit("μ" + toks[i + 1].v)  # FIX8 #11: 2\,\mu\text{m}
            if start is None:
                raise VetOpen("unit", "μ" + toks[i + 1].v)
            start, j = list(start), i + 2
            p, j = _power(toks, j)
            if p is not None:
                w, q = start[-1]
                start[-1] = (w, (1 if q > 0 else -1) * p)
        elif after_num and t.k in ("let", "greek"):
            run, k = _letter_run(toks, i)
            nxt = toks[k] if k < len(toks) else None
            if on:  # a basis with units: a unit word the basis does not bind is a unit
                start, j = _unit_at(toks, i, env, letters=True)
                if start is None and run in cu.UNIT_WORDS:
                    if gap:  # 20 m with a bound m: the unit or the mass? open, as in v0.5
                        raise VetOpen("unit", run)
                    # 2g with a bound g, no space: the product 2·g (2g, mg, 2gh are how physics writes it)
                elif start is None and _old_unit_rule(run, nxt):
                    raise VetOpen("unit", run)
            elif _old_unit_rule(run, nxt):  # no units in the basis: the v0.5 rule, unchanged
                raise VetOpen("unit", run)
        if start is None:
            out.append(t)
            i += 1
            continue
        factors = list(start)
        while j < len(toks) and toks[j] in (Tok("op", "/"), Tok("op", "*")):
            more, k = _unit_at(toks, j + 1, env, letters=on and after_num)
            if more is None:
                # FIX8 #2: km/h with a bound h: the unit hour or km ÷ the value of h? open, as 4 h is
                if toks[j].v == "/" and j + 1 < len(toks) and toks[j + 1].k == "let":
                    run, _ = _letter_run(toks, j + 1)
                    if run in cu.UNIT_WORDS and _bound(env, run):
                        raise VetOpen("unit", run)
                break
            polarity = -1 if toks[j].v == "/" else 1
            factors += [(w, polarity * p) if n == 0 else (w, p) for n, (w, p) in enumerate(more)]
            j = k
        out.append(Tok("unit", vu.form_of(factors)))
        i = j
    return out


def _depth_split(toks: list[Tok], is_cut) -> tuple[list[list[Tok]], list[Tok]]:
    parts, cuts, cur, depth = [], [], [], 0
    for t in toks:
        if t.k in ("lp", "lb", "lc", "setl"):
            depth += 1
        elif t.k in ("rp", "rb", "rc", "setr"):
            depth -= 1
        if depth == 0 and is_cut(t):
            parts.append(cur)
            cuts.append(t)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts, cuts


def text_of(toks) -> str:
    out = []
    for t in toks:
        if t.k == "unit":  # v0.8: a unit shows as written in diagnostics (20 m/s)
            out.append(" " + vu.unit_of(t.v).form)
            continue
        out.append({"cmd": "\\" + t.v, "func": "\\" + t.v, "greek": "\\" + t.v}.get(t.k, t.v)
                   if t.k not in ("rel",) else {"eq": "=", "lt": "<", "gt": ">", "le": "\\le", "ge": "\\ge",
                                                "ne": "\\ne", "approx": "\\approx", "in": "\\in"}[t.v])
    return "".join(x if not x.startswith("\\") else x + " " for x in out).strip()


# ---------------------------------------------------------------- pre-rewrite


def rewrite_names(toks: list[Tok], env: Names) -> list[Tok]:
    """Bound multi-letter names (``BE``, ``a1``) → one ``name`` token, longest match from the left.
    A run never crosses an operator, a subscript or a command.

    2026-12-13: a run of two or more capital letters that are all points of the problem or a figure (``Env.points``:
    ``AB``, ``BC``, ``ABC``) is one name too — a segment (or a figure) named by its points, never the product A·B. It means
    what the basis binds to it (a fact with ``bind`` ``AB``), else it is an unbound placeholder."""
    points = getattr(env, "points", None) or frozenset()
    if not env.multi and not points:
        return toks
    out, i = [], 0
    longest = max((len(m) for m in env.multi), default=0)
    while i < len(toks):
        t = toks[i]
        if t.k == "let" and t.v in points and (not out or out[-1] != Tok("op", "_")):
            j = i
            while j < len(toks) and toks[j].k == "let" and toks[j].v in points:
                j += 1
            if j - i >= 2 and not (j < len(toks) and toks[j] == Tok("op", "_")):
                out.append(Tok("name", "".join(x.v for x in toks[i:j])))
                i = j
                continue
        if longest and t.k == "let" and (not out or out[-1] != Tok("op", "_")):
            best, best_j, acc, j = None, i, "", i
            while j < len(toks) and toks[j].k in ("let", "num") and len(acc) < longest:
                acc += toks[j].v
                j += 1
                if len(acc) > 1 and acc in env.multi:
                    best, best_j = acc, j
            # a name must not be followed by more letters it would cut in half (BEF with only BE bound is fine:
            # B E F reads as BE·F), nor be the base of a subscript (a1_x)
            if best is not None and not (best_j < len(toks) and toks[best_j] == Tok("op", "_")):
                out.append(Tok("name", best))
                i = best_j
                continue
        out.append(t)
        i += 1
    return out


# ---------------------------------------------------------------- parser


class _Parser:
    def __init__(self, toks: list[Tok], env: Names, local: dict | None = None):
        self.t = toks
        self.i = 0
        self.env = env
        self.local = dict(local or {})
        self.depth = 0
        self.abs_open = 0

    # -- helpers
    def peek(self, k: int = 0) -> Tok | None:
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def take(self) -> Tok:
        t = self.peek()
        if t is None:
            raise VetOpen("parse", "unexpected end")
        self.i += 1
        return t

    def expect(self, kind: str, v: str | None = None) -> Tok:
        t = self.take()
        if t.k != kind or (v is not None and t.v != v):
            raise VetOpen("parse", f"expected {v or kind}, got {t.v}")
        return t

    def at(self, kind: str, v: str | None = None) -> bool:
        t = self.peek()
        return t is not None and t.k == kind and (v is None or t.v == v)

    def enter(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise VetOpen("parse", "nesting too deep")

    def leave(self):
        self.depth -= 1

    def done(self) -> bool:
        return self.i >= len(self.t)

    # -- grammar
    def expr(self):
        self.enter()
        left = self.term()
        while True:
            t = self.peek()
            if t == Tok("op", "+"):
                self.take()
                left = left + self.term()
            elif t == Tok("op", "-"):
                self.take()
                left = left - self.term()
            elif t == Tok("cmd", "pm"):
                self.take()
                left = left + PM * self.term()
            elif t == Tok("cmd", "mp"):
                self.take()
                left = left - PM * self.term()
            else:
                break
        self.leave()
        return left

    def _starts_factor(self, t: Tok | None) -> bool:
        if t is None:
            return False
        if t.k in ("num", "let", "greek", "name", "func", "lp", "lc", "unit"):
            return True
        if t.k == "bar":
            return self.abs_open == 0
        if t.k == "lb":
            return True
        return t.k == "cmd" and t.v in ("frac", "sqrt", "binom", "pi", "lfloor", "lceil", "sum", "prod", "lim", "int")

    def term(self):
        left = self.unary()
        while True:
            t = self.peek()
            if t == Tok("op", "*"):
                self.take()
                left = left * self.unary()
            elif t == Tok("op", "/"):
                self.take()
                right = self.unary()
                left = _div(left, right)
            elif self._starts_factor(t):
                left = left * self.power()
            else:
                break
        return left

    def unary(self):
        t = self.peek()
        if t == Tok("op", "-"):
            self.take()
            return -self.unary()
        if t == Tok("op", "+"):
            self.take()
            return self.unary()
        if t == Tok("cmd", "pm"):
            self.take()
            return PM * self.unary()
        return self.power()

    def power(self):
        base = self.postfix()
        if self.at("op", "^"):
            self.take()
            base = _pow(base, self.sup())
            base = self.post_ops(base)
        # FIX8 #3: a number with its unit is one factor, tighter than * and / (20 m / 4 s = (20 m)/(4 s))
        while self.at("unit") and not (isinstance(base, sp.Expr) and cu.has_marks(base)):
            t = self.take()
            if isinstance(base, sp.Expr) and base == 0:
                base = ZQ  # FIX8 #4: 0 m keeps its dimension
            base = base * vu.quantity_of(t.v)
        return base

    def postfix(self):
        return self.post_ops(self.primary())

    def post_ops(self, v):
        while True:
            t = self.peek()
            if t == Tok("op", "!"):
                self.take()
                if v.is_number and not (v.is_Integer and 0 <= v <= MAX_FACT):
                    raise VetOpen("parse", "factorial of a non-integer or too large")
                v = sp.factorial(v)
            elif t is not None and t.k == "deg":
                self.take()
                v = v * sp.pi / 180
            elif t is not None and t.k == "pct":
                self.take()
                v = v / 100
            elif t == Tok("op", "'"):
                self.take()
                free = sorted(v.free_symbols - {PM}, key=str)
                if len(free) != 1:
                    raise VetOpen("parse", "derivative of what")
                v = sp.diff(v, free[0])
            else:
                return v

    def sup(self):
        """Argument of ^ or _ : a group or one token (``x^23`` is ambiguous → open)."""
        t = self.peek()
        if t is None:
            raise VetOpen("parse", "missing exponent")
        if t.k == "lc":
            return self.group()
        if t.k == "num":
            self.take()
            if len(t.v) > 1:
                raise VetOpen("parse", f"ambiguous script {t.v}: write braces")
            return sp.Integer(int(t.v))
        if t == Tok("op", "-"):
            self.take()
            return -self.sup()
        if t.k in ("let", "greek", "name"):
            return self.atom_letter(allow_script=False)
        if t.k == "cmd" and t.v in ("pi", "infty", "frac", "sqrt"):
            return self.primary()
        raise VetOpen("parse", f"exponent {t.v}")

    def group(self):
        self.expect("lc")
        v = self.expr()
        self.expect("rc")
        return v

    def arg(self):
        """Argument of \\frac / \\sqrt / \\binom: a group or one token."""
        t = self.peek()
        if t is None:
            raise VetOpen("parse", "missing argument")
        if t.k == "lc":
            return self.group()
        if t.k == "num":
            self.take()
            if len(t.v) > 1 and "." not in t.v:
                # \frac12 = 1/2: the first digit only, the rest goes back
                self.t[self.i - 1:self.i] = [Tok("num", t.v[0]), Tok("num", t.v[1:])]
                self.i -= 1
                self.take()
                return sp.Integer(int(t.v[0]))
            return _num(t.v)
        if t.k in ("let", "greek", "name"):
            return self.atom_letter(allow_script=False)
        if t.k == "cmd" and t.v == "pi":
            self.take()
            return sp.pi
        if t.k == "lp":
            return self.primary()
        raise VetOpen("parse", f"argument {t.v}")

    def primary(self):
        self.enter()
        try:
            return self._primary()
        finally:
            self.leave()

    def _primary(self):
        t = self.peek()
        if t is None:
            raise VetOpen("parse", "unexpected end")
        if t.k == "num":
            self.take()
            return _num(t.v)
        if t.k == "unit":
            self.take()
            return vu.quantity_of(t.v)
        if t.k in ("let", "greek", "name"):
            return self.atom_letter()
        if t.k == "lp":
            self.take()
            v = self.expr()
            if self.at("comma"):
                raise VetOpen("parse", "tuple or interval in an expression")
            self.expect("rp")
            return v
        if t.k == "lb":
            self.take()
            v = self.expr()
            self.expect("rb")
            return v
        if t.k == "lc":
            return self.group()
        if t.k == "bar":
            self.take()
            self.abs_open += 1
            v = self.expr()
            self.abs_open -= 1
            self.expect("bar")
            return sp.Abs(v)
        if t.k == "func":
            return self.function()
        if t.k == "cmd":
            self.take()
            c = t.v
            if c == "pi":
                return sp.pi
            if c == "infty":
                return sp.oo
            if c == "frac":
                a = self.arg()
                b = self.arg()
                return _div(a, b)
            if c == "binom":
                a = self.arg()
                b = self.arg()
                return _binom(a, b)
            if c == "sqrt":
                idx = None
                if self.at("lb"):
                    self.take()
                    idx = self.expr()
                    self.expect("rb")
                a = self.arg()
                if idx is None:
                    return sp.sqrt(a)
                if not (idx.is_Integer and 2 <= idx <= 12):
                    raise VetOpen("parse", "root index")
                return sp.root(a, idx) if not (a.is_number and a.is_negative) else -sp.root(-a, idx) if idx % 2 else sp.root(a, idx)
            if c in ("lfloor", "lceil"):
                v = self.expr()
                self.expect("cmd", "rfloor" if c == "lfloor" else "rceil")
                return sp.floor(v) if c == "lfloor" else sp.ceiling(v)
            if c in ("sum", "prod"):
                return self.big_op(c)
            if c == "lim":
                return self.limit()
            if c == "int":
                return self.integral()
            raise VetOpen("parse", f"\\{c} here")
        raise VetOpen("parse", f"unexpected {t.v}")

    def atom_letter(self, allow_script: bool = True):
        t = self.take()
        if t.k == "name":
            v = self.env.named(t.v)
            return self.call_or(t.v, v)
        base = t.v
        if t.k == "let" and base in self.local:
            v = self.local[base]
            if allow_script and self.at("op", "_"):
                raise VetOpen("parse", "subscript on a bound index")
            return v
        sub_toks = None
        if allow_script and self.at("op", "_"):
            self.take()
            sub_toks = self.script_tokens()
        # C_n^k / A_n^k (combinations / arrangements, Chinese notation)
        if (sub_toks is not None and t.k == "let" and base in ("C", "A") and self.at("op", "^")
                and self.env.func(base) is None and self.env.explicit(base) is None):
            self.take()
            k = self.sup()
            n = _Parser(sub_toks, self.env, self.local).whole()
            return _binom(n, k) if base == "C" else _perm(n, k)
        primes = 0
        while self.at("op", "'"):
            self.take()
            primes += 1
        if sub_toks is not None:
            sub = text_of(sub_toks).replace(" ", "")
            if primes:
                raise VetOpen("parse", "prime on a subscripted name")
            return self.env.subscripted(base, sub, lambda: _Parser(sub_toks, self.env, self.local).whole())
        name = base if t.k == "let" else base
        fn = self.env.func(name) if t.k == "let" else None
        if fn is not None and self.at("lp"):
            return self.apply(fn, self.paren_arg(), primes)
        if t.k == "let" and name in ("f", "g", "h", "F", "G", "H", "P") and self.at("lp") and fn is None:
            start = self.i
            self.paren_arg()
            argtext = text_of(self.t[start:self.i]).replace(" ", "")
            return sp.Symbol(f"{name}{chr(39) * primes}__{argtext}", real=True)
        if primes:
            if fn is None:
                return sp.Symbol(f"{name}{chr(39) * primes}__", real=True)
            var, body = fn
            return sp.diff(body, var, primes)
        if t.k == "greek":
            ex = self.env.explicit(name)
            return ex if ex is not None else sp.Symbol(name, real=True)
        return self.env.letter(name)

    def call_or(self, name, v):
        fn = self.env.func(name)
        if fn is not None and self.at("lp"):
            return self.apply(fn, self.paren_arg(), 0)
        return v

    def apply(self, fn, arg, primes: int = 0):
        """A bound function at ``arg`` (v0.8: the environment may convert a quantity argument, ``units.DimView``)."""
        hook = getattr(self.env, "apply", None)
        if hook is not None:
            return hook(fn, arg, primes)
        var, body = fn
        body = sp.diff(body, var, primes) if primes else body
        return body.subs(var, arg)

    def paren_arg(self):
        self.expect("lp")
        v = self.expr()
        self.expect("rp")
        return v

    def script_tokens(self) -> list[Tok]:
        t = self.peek()
        if t is None:
            raise VetOpen("parse", "missing subscript")
        if t.k == "lc":
            depth, start = 0, self.i
            while True:
                u = self.take()
                if u.k == "lc":
                    depth += 1
                elif u.k == "rc":
                    depth -= 1
                    if depth == 0:
                        return self.t[start + 1:self.i - 1]
        self.take()
        if t.k == "num" and len(t.v) > 1:
            raise VetOpen("parse", f"ambiguous subscript {t.v}: write braces")
        return [t]

    def whole(self):
        v = self.expr()
        if not self.done():
            raise VetOpen("parse", f"unexpected {self.peek().v}")
        return v

    def function(self):
        name = self.take().v
        base = None
        if self.at("op", "_"):
            self.take()
            if name != "log":
                raise VetOpen("parse", f"subscript on \\{name}")
            base = _Parser(self.script_tokens(), self.env, self.local).whole()
        power = None
        if self.at("op", "^"):
            self.take()
            power = self.sup()
            if power == -1:
                raise VetOpen("parse", "inverse function written as ^{-1}")
        if self.at("lp"):
            arg = self.paren_arg()
        else:
            arg = self.func_arg()
        if name in ("sin", "cos", "tan"):
            v = getattr(sp, name)(arg)
        elif name == "cot":
            v = sp.cos(arg) / sp.sin(arg)
        elif name == "sec":
            v = 1 / sp.cos(arg)
        elif name == "csc":
            v = 1 / sp.sin(arg)
        elif name == "arcsin":
            v = sp.asin(arg)
        elif name == "arccos":
            v = sp.acos(arg)
        elif name == "arctan":
            v = sp.atan(arg)
        elif name == "exp":
            v = sp.exp(arg)
        elif name == "ln":
            v = sp.log(arg)
        elif name == "lg":
            v = sp.log(arg, 10)
        else:  # log
            if base is None:
                raise VetOpen("parse", "\\log without a base")
            v = sp.log(arg, base)
        return _pow(v, power) if power is not None else v

    def func_arg(self):
        """``\\sin 2x``, ``\\cos\\alpha``, ``\\sin\\frac{\\pi}{6}``: a tight product of plain factors."""
        parts = []
        while True:
            t = self.peek()
            if t is None:
                break
            plain = t.k in ("num", "let", "greek", "name", "lc") or (t.k == "cmd" and t.v in ("pi", "frac", "sqrt"))
            if not plain:
                break
            parts.append(self.power())
        if not parts:
            raise VetOpen("parse", "function without an argument")
        out = parts[0]
        for p in parts[1:]:
            out = out * p
        return out

    def big_op(self, c):
        self.expect("op", "_")
        sub = self.script_tokens()
        if len(sub) < 3 or sub[0].k != "let" or sub[1] != Tok("rel", "eq"):
            raise VetOpen("parse", f"\\{c} needs _{{k=…}}")
        k = sp.Symbol(sub[0].v, integer=True)
        lo = _Parser(sub[2:], self.env, self.local).whole()
        self.expect("op", "^")
        hi = self.sup()
        body = _Parser(self.t, self.env, {**self.local, sub[0].v: k})
        body.i = self.i
        b = body.term()
        self.i = body.i
        cls = sp.Sum if c == "sum" else sp.Product
        return cls(b, (k, lo, hi)).doit()

    def limit(self):
        self.expect("op", "_")
        sub = self.script_tokens()
        if len(sub) < 3 or sub[0].k != "let" or sub[1] != Tok("cmd", "to"):
            raise VetOpen("parse", "\\lim needs _{x\\to a}")
        x = sp.Symbol(sub[0].v, real=True)
        rest = list(sub[2:])
        direction = "+-"
        if len(rest) >= 2 and rest[-2] == Tok("op", "^") and rest[-1].k == "op" and rest[-1].v in "+-":
            direction, rest = rest[-1].v, rest[:-2]
        elif len(rest) >= 4 and rest[-4] == Tok("op", "^") and rest[-3].k == "lc" and rest[-1].k == "rc":
            direction, rest = rest[-2].v, rest[:-4]
        a = _Parser(rest, self.env, self.local).whole()
        body = _Parser(self.t, self.env, {**self.local, sub[0].v: x})
        body.i = self.i
        b = body.term()
        self.i = body.i
        if direction == "+-" and a.is_infinite:
            direction = "+" if a == -sp.oo else "-"
        return sp.Limit(b, x, a, direction).doit()

    def integral(self):
        lo = hi = None
        if self.at("op", "_"):
            self.take()
            lo = self.sup()
            self.expect("op", "^")
            hi = self.sup()
        # the body runs to the differential d<var> at depth 0
        depth, j = 0, self.i
        while j < len(self.t) - 1:
            u = self.t[j]
            if u.k in ("lp", "lb", "lc"):
                depth += 1
            elif u.k in ("rp", "rb", "rc"):
                depth -= 1
            elif depth == 0 and (u.k == "dmark" or u == Tok("let", "d")) and self.t[j + 1].k == "let":
                break
            j += 1
        else:
            raise VetOpen("parse", "integral without dx")
        var = self.t[j + 1].v
        x = sp.Symbol(var, real=True)
        b = _Parser(self.t[self.i:j], self.env, {**self.local, var: x}).whole()
        self.i = j + 2
        if lo is None:
            raise VetOpen("parse", "indefinite integral")
        return sp.Integral(b, (x, lo, hi)).doit()


# ---------------------------------------------------------------- node helpers


def _num(s: str) -> sp.Rational:
    if len(s.replace(".", "")) > MAX_DIGITS:
        raise VetOpen("parse", "number literal too long")
    return sp.Rational(s)  # decimal digits → exact rational, never a binary float


def _div(a, b):
    if b == 0:
        raise VetOpen("parse", "division by zero")
    return a / b


def _pow(a, b):
    if b.is_Integer and a.is_number and abs(b) > MAX_EXP:
        raise VetOpen("parse", "exponent too large")
    if b.is_number and not b.is_Rational and a.is_number and a.free_symbols:
        raise VetOpen("parse", "exponent")
    if a == 0 and b.is_number and b.is_negative:
        raise VetOpen("parse", "division by zero")
    return a**b


def _binom(n, k):
    if n.is_number and (not n.is_Integer or n > 1000):
        raise VetOpen("parse", "binomial")
    return sp.binomial(n, k)


def _perm(n, k):
    if n.is_number and k.is_number:
        if not (n.is_Integer and k.is_Integer and 0 <= k <= n <= 1000):
            raise VetOpen("parse", "arrangement")
    return sp.factorial(n) / sp.factorial(n - k)


def check_tree(v) -> None:
    """Whitelist walk of a parsed expression (§2.4.3 item 3)."""
    stack = [v]
    seen = 0
    while stack:
        x = stack.pop()
        seen += 1
        if seen > 5000:
            raise VetOpen("parse", "expression too large")
        if x in _CONSTS or isinstance(x, (sp.Integer, sp.Rational, sp.Symbol, sp.Float)) or x.is_Number:
            continue
        if not isinstance(x, WHITELIST):
            raise VetOpen("parse", f"node {type(x).__name__}")
        stack.extend(x.args)


# ---------------------------------------------------------------- sets (right side of \in, set claims)


def parse_set(toks: list[Tok], env: Names):
    """``(a,b]``, ``[a,+\\infty)``, ``\\{1,3\\}``, ``\\varnothing``, ``\\mathbb{R}``, joined by ``\\cup`` / ``\\cap``."""
    parts, cuts = _depth_split(toks, lambda t: t.k == "cmd" and t.v in ("cup", "cap"))
    out = _set_atom(parts[0], env)
    for cut, p in zip(cuts, parts[1:]):
        s = _set_atom(p, env)
        out = sp.Union(out, s) if cut.v == "cup" else sp.Intersection(out, s)
    return out


def _endpoint(toks, env):
    v = _Parser(toks, env).whole()
    check_tree(v)
    if v.free_symbols:
        raise VetOpen("unbound", "set end with a free symbol")
    if not (v.is_real or v in (sp.oo, -sp.oo)):
        raise VetOpen("parse", "set end not real")
    return v


def _set_atom(toks: list[Tok], env: Names):
    if not toks:
        raise VetOpen("parse", "empty set expression")
    if len(toks) == 1 and toks[0].k == "cmd":
        named = {"reals": sp.S.Reals, "integers": sp.S.Integers, "naturals0": sp.S.Naturals0, "empty": sp.S.EmptySet}
        if toks[0].v in named:
            return named[toks[0].v]
    if len(toks) >= 2 and toks[0] == Tok("cmd", "naturals0") and toks[1] in (Tok("op", "^"), Tok("op", "_")):
        return sp.S.Naturals
    first, last = toks[0], toks[-1]
    if first.k == "setl" and last.k == "setr":
        inner = toks[1:-1]
        if any(t.k == "bar" for t in inner):
            raise VetOpen("parse", "set-builder notation")
        if not inner:
            return sp.S.EmptySet
        items, _ = _depth_split(inner, lambda t: t.k == "comma")
        return sp.FiniteSet(*(_endpoint(it, env) for it in items))
    if first.k in ("lp", "lb") and last.k in ("rp", "rb"):
        items, _ = _depth_split(toks[1:-1], lambda t: t.k == "comma")
        if len(items) != 2:
            raise VetOpen("parse", "interval needs two ends")
        lo, hi = _endpoint(items[0], env), _endpoint(items[1], env)
        if lo == sp.oo or hi == -sp.oo or (lo.is_number and hi.is_number and (lo > hi) is sp.true):
            raise VetOpen("parse", "interval ends in the wrong order")
        return sp.Interval(lo, hi, first.k == "lp" or lo == -sp.oo, last.k == "rp" or hi == sp.oo)
    raise VetOpen("parse", "not a set")


# ---------------------------------------------------------------- relations


def _side(toks: list[Tok], env: Names) -> Side:
    if not toks:
        raise VetOpen("parse", "empty side")
    toks = rewrite_names(toks, env)
    try:
        v = _Parser(toks, env).whole()
        syms = getattr(env, "unit_syms", None)
        # a dimensional side (a unit, a quantity on it), or a side that is just an unknown with a unit (t = 1 s):
        # its unknowns carry their units
        if syms and isinstance(v, sp.Expr) and (cu.has_marks(v) or v in syms):
            v = _Parser(toks, vu.DimView(env)).whole()
    except vu.UnitOpen as e:
        raise VetOpen("unit", str(e)) from None
    if isinstance(v, sp.Basic) and not isinstance(v, sp.Expr):
        raise VetOpen("parse", "not an expression")
    if isinstance(v, int):
        v = sp.Integer(v)
    info = vu.side_info(v)
    if isinstance(info.mag, sp.Basic) and info.mag.has(ZQ):
        info.mag = info.mag.subs(ZQ, 0)
    check_tree(info.mag)
    units = [t for t in toks if t.k == "unit"]
    if units and info.dim is None and info.err is None:
        # FIX8 #2: written units that cancel (km/m) make a pure number, not a bare side that would be read
        # in the relation's unit
        info.dim = cu.ZERO
    own = vu.unit_of(units[0].v) if len(units) == 1 else None
    if own is not None and own.dim != info.dim:
        own = None
    body = [t for t in toks if t.k != "unit"]
    num = None
    if body and body[-1].k == "num" and all(t == Tok("op", "-") for t in body[:-1]) and len(body) <= 2 \
            and (not units or toks[-1].k == "unit"):
        num = ("-" if len(body) == 2 else "") + body[-1].v
    return Side(text_of(toks), info.mag, tuple(toks), dim=info.dim, err=info.err, unit=own, num=num)


def read_piece(toks: list[Tok], env: Names):
    """One segment without arrows → Piece or Group (or/and words, ±)."""
    words, cuts = _depth_split(toks, lambda t: t.k == "text" and t.v in OR_WORDS | AND_WORDS)
    if cuts:
        joins = {"any" if c.v in OR_WORDS else "all" for c in cuts}
        if len(joins) > 1:
            raise VetOpen("parse", "或 and 且 mixed")
        return Group(joins.pop(), [read_piece(w, env) for w in words])
    for t in toks:
        if t.k == "text":
            raise VetOpen("parse", f"text {t.v}")
    # commas between relations: all
    pieces, _ = _depth_split(toks, lambda t: t.k == "comma")
    if len(pieces) > 1:
        if all(any(t.k == "rel" for t in p) for p in pieces):
            return Group("all", [read_piece(p, env) for p in pieces])
        raise VetOpen("parse", "comma outside brackets")
    sides_t, rels = _depth_split(toks, lambda t: t.k == "rel")
    ops = [r.v for r in rels]
    sides: list[Side] = []
    for k, st in enumerate(sides_t):
        if k > 0 and ops[k - 1] == "in":
            if k != len(sides_t) - 1:
                raise VetOpen("parse", "\\in must be last")
            sides.append(Side(text_of(st), parse_set(rewrite_names(st, env), env), tuple(st)))
        else:
            sides.append(_side(st, env))
    piece = Piece(sides, ops)
    if any(s.dim is not None or s.err is not None for s in sides):
        piece.unit_state = vu.reconcile(piece, env)
    if any(isinstance(s.expr, sp.Expr) and s.expr.has(PM) for s in sides):
        plus = Piece([replace(s, expr=s.expr.subs(PM, 1) if isinstance(s.expr, sp.Expr) else s.expr) for s in sides],
                     ops, piece.unit_state)
        minus = Piece([replace(s, expr=s.expr.subs(PM, -1) if isinstance(s.expr, sp.Expr) else s.expr) for s in sides],
                      ops, piece.unit_state)
        return Group("pm", [plus, minus])
    return piece


def tokens(tex: str) -> list[Tok]:
    """Lex and run the checks that do not need bindings (length, CJK). Units need the bindings (v0.8):
    ``fold_units``."""
    if len(tex) > MAX_LEN:
        raise VetOpen("parse", "formula too long")
    return lex(tex)


def read(tex: str, env: Names | None = None) -> list:
    """A claim part → its derivation segments (cut at ⇒ ∴ ⇔), each a ``Piece`` or ``Group``."""
    env = env or NoNames()
    toks = fold_units(tokens(tex), env)
    if not toks:
        raise VetOpen("parse", "empty formula")
    segs, _ = _depth_split(toks, lambda t: t.k == "arrow")
    return [read_piece(s, env) for s in segs if s]


def parse_side(tex: str, env: Names | None = None) -> sp.Expr:
    """One expression (no relation) → SymPy; for the debug endpoint and tests."""
    env = env or NoNames()
    return _side(fold_units(tokens(tex), env), env).expr


def read_set(tex: str, env: Names | None = None):
    env = env or NoNames()
    return parse_set(rewrite_names(fold_units(tokens(tex), env), env), env)


def decimal_places(text: str) -> int | None:
    """Digits after the point of a plain decimal side (``1.41`` → 2, ``3`` → 0); None if not one."""
    s = text.replace(" ", "")
    pct = s.endswith("%")
    s = s.rstrip("%")
    if not _DECIMAL.match(s):
        return None
    d = len(s.split(".")[1]) if "." in s else 0
    return d + 2 if pct else d
