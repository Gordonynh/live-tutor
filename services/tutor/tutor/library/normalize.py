"""One text normalisation for the library's search (docs/V09-ARCH.md §4.5; WP9-E): the same function cuts the
index, reads the query and finds the highlights, so two spellings of one thing are the same thing.

What it does, in this order (``normalize`` and ``normalize_map`` run the same code; the map version also remembers
where every character came from):

1. runs of superscript / subscript characters become ``^`` / ``_`` and their characters (``x²`` → ``x^2``,
   ``a₁`` → ``a_1``, ``10⁻²`` → ``10^-2``); a run that is not one number or word is parenthesised (``aₙ₊₁`` →
   ``a_(n+1)``);
2. NFKC (full-width → half-width, ``①`` → ``1``, ``…`` → ``...``), every dash → ``-``, ``≦ ⩽`` → ``≤``, ``≧ ⩾`` → ``≥``,
   ``⋅ ∙ ·`` → ``×``, ``∶`` → ``:``, any white space → one space, zero-width and control characters dropped;
3. LaTeX written flat (only when the text has a backslash or a brace): ``\\left`` ``\\right`` and sizing commands go,
   ``\\frac{a}{b}`` → ``a/b``, ``\\sqrt{x}`` → ``√x``, ``\\cdot`` ``\\times`` → ``×``, ``\\le`` ``\\leq`` → ``≤``,
   ``\\ne`` → ``≠``, Greek commands → the letter, ``\\text{..}`` ``\\mathrm{..}`` ``\\vec{..}`` → their content,
   ``x^{2}`` → ``x^2``, ``a_{1}`` → ``a_1``, ``^{\\circ}`` → ``°``; braces around one word or number after ``^`` / ``_``
   or a command argument go, any other braces stay;
4. lower case.

``normalize_map`` returns a ``Normalized``: the text and, for every character of it, the half-open range of the
original text it came from (``starts[i]``, ``ends[i]``, code points). An expansion (``…`` → three dots, ``\\frac`` →
``a/b``) gives all its characters the range of what produced them; ``Normalized.span(a, b)`` is the original range of
the normalised range ``[a, b)``. Pure functions, no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SUP = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ", "0123456789+-=()ni"))
_SUB = dict(zip("₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜᵢⱼ", "0123456789+-=()aeoxhklmnpstij"))
_SUP_T = str.maketrans(_SUP)
_SUB_T = str.maketrans(_SUB)
_DASHES = "−–—‐‑‒﹣－⁃˗"
_FOLD = str.maketrans({**{c: "-" for c in _DASHES}, "≦": "≤", "⩽": "≤", "≧": "≥", "⩾": "≥", "⋅": "×", "∙": "×",
                       "·": "×", "∶": ":", "﹤": "<", "﹥": ">"})
_SIMPLE = re.compile(r"[+-]?[a-z0-9]+[+-]?", re.I)  # 2, -2, n, 3+ (a charge)
_MAIN = re.compile(
    r"(?P<plain>[ -\[\]-z|~㐀-䶿一-鿿]+)"
    r"|(?P<sup>[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ]+)"
    r"|(?P<sub>[₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜᵢⱼ]+)"
    r"|(?P<other>.[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]*)", re.S)


@dataclass(frozen=True)
class Normalized:
    """The normalised text and where each of its characters came from (``text[i]`` ← ``original[starts[i]:ends[i]]``)."""

    text: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def span(self, a: int, b: int) -> tuple[int, int]:
        """The original range that produced the normalised range ``[a, b)`` (empty range → empty at the next char)."""
        if not self.text:
            return 0, 0
        if b <= a:
            k = min(a, len(self.text) - 1)
            return self.starts[k], self.starts[k]
        return min(self.starts[a:b]), max(self.ends[a:b])


def normalize(text: str) -> str:
    """The normalised text (fast: no position bookkeeping). Always equal to ``normalize_map(text).text``."""
    return _run(text or "", False)[0]


def normalize_map(text: str) -> Normalized:
    out, st, en = _run(text or "", True)
    return Normalized(out, tuple(st), tuple(en))


def _script(run: str, mark: str, table: dict) -> str:
    body = run.translate(_SUP_T if table is _SUP else _SUB_T)
    if _SIMPLE.fullmatch(body) or (body.startswith("(") and body.endswith(")")):
        return mark + body
    return f"{mark}({body})"


def _run(text: str, track: bool) -> tuple[str, list[int] | None, list[int] | None]:
    early_lower = "\\" not in text
    parts: list[str] = []
    st: list[int] = []
    en: list[int] = []
    for m in _MAIN.finditer(text):
        a, b = m.span()
        kind = m.lastgroup
        if kind == "plain":
            run = m.group()
            if early_lower:
                run = run.lower()
            parts.append(run)
            if track:
                st.extend(range(a, b))
                en.extend(range(a + 1, b + 1))
            continue
        if kind == "sup" or kind == "sub":
            s = _script(m.group(), "^" if kind == "sup" else "_", _SUP if kind == "sup" else _SUB)
        else:
            s = unicodedata.normalize("NFKC", m.group()).translate(_FOLD)
            if early_lower:
                s = s.lower()
            s = "".join(" " if c.isspace() else c for c in s if c.isspace() or c.isprintable())
        if s:
            parts.append(s)
            if track:
                st.extend([a] * len(s))
                en.extend([b] * len(s))
    out = "".join(parts)
    if "\\" in out or "{" in out:
        cells = _tex(list(zip(out, st if track else [0] * len(out), en if track else [0] * len(out))))
        if not early_lower:
            cells = [(c2, s2, e2) for (c, s2, e2) in cells for c2 in c.lower()]
        out = "".join(c for c, _, _ in cells)
        if track:
            st = [s for _, s, _ in cells]
            en = [e for _, _, e in cells]
    elif not early_lower:
        low = out.lower()
        if len(low) == len(out):
            out = low
        else:  # a character that lower-cases to several: rebuild one by one
            cells = [(c2, s2, e2) for c, s2, e2 in zip(out, st or [0] * len(out), en or [0] * len(out))
                     for c2 in c.lower()]
            out = "".join(c for c, _, _ in cells)
            if track:
                st = [s for _, s, _ in cells]
                en = [e for _, _, e in cells]
    return out, (st if track else None), (en if track else None)


# ------------------------------------------------------------------ LaTeX, written flat

Cell = tuple[str, int, int]

_GREEK_NAMES = ("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau "
                "upsilon phi chi psi omega").split()
_GREEK_CHARS = "αβγδεζηθικλμνξοπρστυφχψω"
_SYM: dict[str, str] = {
    "le": "≤", "leq": "≤", "leqslant": "≤", "ge": "≥", "geq": "≥", "geqslant": "≥", "ne": "≠", "neq": "≠",
    "times": "×", "cdot": "×", "div": "÷", "pm": "±", "mp": "∓", "infty": "∞", "to": "→", "rightarrow": "→",
    "leftarrow": "←", "leftrightarrow": "↔", "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "cup": "∪", "cap": "∩",
    "approx": "≈", "angle": "∠", "perp": "⊥", "parallel": "∥", "triangle": "△", "sum": "∑", "prod": "∏", "int": "∫",
    "forall": "∀", "exists": "∃", "emptyset": "∅", "varnothing": "∅", "therefore": "∴", "because": "∵",
    "circ": "°", "degree": "°", "equiv": "≡", "propto": "∝", "partial": "∂", "nabla": "∇", "uparrow": "↑",
    "downarrow": "↓", "varepsilon": "ε", "vartheta": "θ", "varphi": "φ", "varpi": "π", "varrho": "ρ", "varsigma": "ς",
    "ll": "≪", "gg": "≫", "sim": "∼", "cong": "≅",
}
for _n, _c in zip(_GREEK_NAMES, _GREEK_CHARS):
    _SYM[_n] = _c
    _SYM[_n.capitalize()] = _c.upper()
_DROP = {"left", "right", "big", "bigg", "bigl", "bigr", "biggl", "biggr", "displaystyle", "textstyle",
         "scriptstyle", "limits", "nolimits", "mathop", "bigm"}
_SPACE = {"quad", "qquad", "enspace"}
_TRANSPARENT = {"text", "mathrm", "mathbf", "mathit", "mathbb", "mathcal", "mathscr", "mathsf", "mathtt", "textbf",
                "textit", "textrm", "operatorname", "boldsymbol", "vec", "overrightarrow", "overleftarrow", "overline",
                "underline", "hat", "bar", "widehat", "tilde", "mbox", "rm", "bf", "it", "dot", "ddot", "bm"}
_ENV = {"begin", "end"}
_FRAC = {"frac", "dfrac", "tfrac", "cfrac"}
_OPERATORS = " +-*/×÷=<>±,()≤≥≠"


def _arg(cells: list[Cell], j: int) -> tuple[list[Cell], int]:
    """One argument of a command at ``j``: a ``{group}`` (braces dropped), a command, or one character."""
    n = len(cells)
    while j < n and cells[j][0] == " ":
        j += 1
    if j >= n:
        return [], j
    c = cells[j][0]
    if c == "{":
        grp, k, _ = _seq(cells, j + 1, True)
        return grp, k
    if c == "\\":
        tmp: list[Cell] = []
        k = _command(cells, j, tmp)
        return tmp, k
    return [cells[j]], j + 1


def _text_of(cells: list[Cell]) -> str:
    return "".join(c for c, _, _ in cells)


def _atom(cells: list[Cell]) -> list[Cell]:
    """A fraction's or root's operand: left alone when it is one word / number, else in parentheses."""
    s = _text_of(cells)
    if len(cells) <= 1 or not any(ch in _OPERATORS for ch in s):
        return cells
    if s.startswith("(") and s.endswith(")") and s.count("(") == 1:
        return cells
    lo, hi = min(c[1] for c in cells), max(c[2] for c in cells)
    return [("(", lo, lo), *cells, (")", hi, hi)]


def _command(cells: list[Cell], i: int, out: list[Cell]) -> int:
    n = len(cells)
    j = i + 1
    while j < n and cells[j][0].isascii() and cells[j][0].isalpha():
        j += 1
    cs = cells[i][1]
    if j == i + 1:  # \{ \} \, \; \\ and friends
        if j >= n:
            return j
        c, s, e = cells[j]
        if c in ",!":
            pass
        elif c in ";: \\":
            out.append((" ", cs, e))
        elif c == "|":
            out.append(("‖", cs, e))
        else:
            out.append((c, cs, e))
        return j + 1
    name = "".join(c for c, _, _ in cells[i + 1:j])
    ce = cells[j - 1][2]
    first = len(out)
    if name in _SYM or name in _DROP or name in _FRAC or name == "sqrt" or name in _TRANSPARENT:
        while j < n and cells[j][0] == " ":  # TeX: white space after a control word is not text
            j += 1
    if name in _FRAC:
        a, j = _arg(cells, j)
        b, j = _arg(cells, j)
        out += _atom(a) + [("/", cs, ce)] + _atom(b)
    elif name == "sqrt":
        index: list[Cell] = []
        if j < n and cells[j][0] == "[":
            k = j + 1
            while k < n and cells[k][0] != "]":
                index.append(cells[k])
                k += 1
            j = min(k + 1, n)
        a, j = _arg(cells, j)
        out += index + [("√", cs, ce)] + _atom(a)
    elif name in _TRANSPARENT:
        a, j = _arg(cells, j)
        out += a
    elif name in _ENV:
        _, j = _arg(cells, j)
    elif name in _DROP:
        pass
    elif name in _SPACE:
        out.append((" ", cs, ce))
    elif name in ("ldots", "cdots", "dots", "vdots", "ddots"):
        out += [(".", cs, ce)] * 3
    elif name in _SYM:
        out.append((_SYM[name], cs, ce))
    else:  # \sin, \log, \lim, … an unknown command is its name
        out += [(c, cs, ce) for c in name]
    if name in _FRAC or name == "sqrt" or name in _TRANSPARENT:  # what a command with arguments makes comes from all of it
        end = cells[j - 1][2] if j > i else ce
        out[first:] = [(c, cs, end) for c, _, _ in out[first:]]
    return j


def _seq(cells: list[Cell], i: int, in_group: bool) -> tuple[list[Cell], int, bool]:
    out: list[Cell] = []
    n = len(cells)
    while i < n:
        c = cells[i][0]
        if c == "}" and in_group:
            return out, i + 1, True
        if c == "\\":
            i = _command(cells, i, out)
        elif c == "^" or c == "_":
            mark = cells[i]
            i += 1
            if c == "^" and i < n and cells[i][0] == "\\" and _text_of(cells[i + 1:i + 5]) == "circ" and (
                    i + 5 >= n or not cells[i + 5][0].isalpha()):
                out.append(("°", mark[1], cells[i + 4][2]))  # ^\circ
                i += 5
                continue
            if i < n and cells[i][0] == "{":
                grp, i, _ = _seq(cells, i + 1, True)
                s = _text_of(grp)
                if c == "^" and s == "°":  # ^{\circ}
                    out.append(("°", mark[1], grp[0][2]))
                    continue
                out.append(mark)
                if grp and not (_SIMPLE.fullmatch(s) or (s.startswith("(") and s.endswith(")"))):
                    lo, hi = min(g[1] for g in grp), max(g[2] for g in grp)
                    grp = [("(", lo, lo), *grp, (")", hi, hi)]
                out += grp
            else:
                out.append(mark)
        elif c == "{":
            opener = cells[i]
            grp, i, closed = _seq(cells, i + 1, True)
            out.append(opener)
            out += grp
            if closed:
                out.append(cells[i - 1])
        else:
            out.append(cells[i])
            i += 1
    return out, i, False


def _tex(cells: list[Cell]) -> list[Cell]:
    return _seq(cells, 0, False)[0]
