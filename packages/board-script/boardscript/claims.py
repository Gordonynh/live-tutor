"""Claim extraction for the general tier (docs/V05-ARCH.md §2.4.2): pure text functions, no kernel.

The compiler (``general.py``) walks the board lines of a ``tier general`` lesson and turns what can be
checked into ``contracts.Claim`` objects for ``KernelPort.vet``. This module holds the parts of that walk that
only look at text:

* ``has_relation`` / ``split_eq``: an ``eq`` line is cut at its top-level ``\\Rightarrow`` ``\\Leftrightarrow``
  ``\\therefore`` ``⇒`` ``∴`` ``，`` ``\\quad`` into segments; a segment with a relation symbol is one claim, and
  a segment after an implication is a derivation step of the segment before it. Cutting a segment at its
  relation symbols (``a_{10}=2+9\\times 3=29``) is the kernel's job.
* ``continues`` / ``last_side``: a line that begins with ``=`` continues the line before it; the claim gets the
  last side of that line put in front.
* ``JOINERS``: two neighbouring ``$…$`` segments of a ``jot`` whose text between is exactly 或 / 且 / ， form one
  claim (``any`` / ``all``).
* ``RELATION_WORD_RE``: words that state a property or a relation (垂直, 单调, 最大 …). A block whose own text
  (not a ``{?F.c}`` slot) says one is ``open`` (``text``): the vet layer cannot read reasoning in words.
* ``table_bindings``: a table whose head cells bind to a calc function (``a_n``) and its variable (``n``)
  gives one claim per data cell (``a_{3}=8``).
* ``numval`` / ``same_number``: numbers are compared as exact rationals when they are rationals
  (``1.5`` = ``3/2``), otherwise as normalised strings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

# ---------------------------------------------------------------- relations in LaTeX

_REL_CMDS = ("le", "ge", "leq", "geq", "leqslant", "geqslant", "ne", "neq", "approx", "lt", "gt", "in")
RELATION_RE = re.compile(r"=|<|>|[≤≥≠≈∈＝＜＞]|\\(?:" + "|".join(sorted(_REL_CMDS, key=len, reverse=True)) + r")(?![A-Za-z])")
# separators of an eq line (top level only): "step" = the next segment follows from this one
_STEP_CMDS = ("Rightarrow", "Longrightarrow", "Leftrightarrow", "Longleftrightarrow", "implies", "iff", "therefore")
_SEP_CMDS = ("quad", "qquad", "because")
_SEP_RE = re.compile(r"\\(" + "|".join(sorted(_STEP_CMDS + _SEP_CMDS, key=len, reverse=True)) + r")(?![A-Za-z])|[⇒⇔∴∵，]")
_STEP_CHARS = "⇒⇔∴"
_TEXT_CMD_RE = re.compile(r"\\(?:text|mathrm|textrm|mbox)\s*\{")
_CONT_RE = re.compile(r"\s*(?:=|<|>|[≤≥≠≈＝]|\\(?:le|ge|leq|geq|ne|neq|approx|lt|gt)(?![A-Za-z]))")


def _depths(tex: str) -> list[int]:
    """Brace / bracket depth before every character (``\\{`` and ``\\left(`` count like ``{`` and ``(``)."""
    out, depth = [], 0
    i = 0
    while i < len(tex):
        ch = tex[i]
        if ch == "\\" and i + 1 < len(tex) and tex[i + 1] in "{}":
            out += [depth, depth]
            depth += 1 if tex[i + 1] == "{" else -1
            i += 2
            continue
        out.append(depth)
        if ch in "{([":
            depth += 1
        elif ch in "})]":
            depth = max(0, depth - 1)
        i += 1
    return out


def _text_spans(tex: str) -> list[tuple[int, int]]:
    """[start, end) of every ``\\text{…}`` group, so a relation word inside text is not a relation."""
    spans = []
    for m in _TEXT_CMD_RE.finditer(tex):
        depth, j = 1, m.end()
        while j < len(tex) and depth:
            depth += {"{": 1, "}": -1}.get(tex[j], 0)
            j += 1
        spans.append((m.start(), j))
    return spans


def relation_positions(tex: str) -> list[re.Match]:
    """Top-level relation symbols of a LaTeX string (not inside braces, brackets or ``\\text{}``)."""
    depth = _depths(tex)
    texts = _text_spans(tex)
    return [m for m in RELATION_RE.finditer(tex)
            if depth[m.start()] == 0 and not any(a <= m.start() < b for a, b in texts)]


def has_relation(tex: str) -> bool:
    return bool(relation_positions(tex))


def nested_relation(tex: str) -> bool:
    """A relation symbol at any depth outside ``\\text{}`` (``P(X=2)``, ``\\{x\\mid x>3\\}``, an unknown wrapper
    ``\\cancel{x=1}``): the formula asserts something the claim walk cannot hand to the kernel."""
    texts = _text_spans(tex)
    return any(not any(a <= m.start() < b for a, b in texts) for m in RELATION_RE.finditer(tex))


# FIX5 #2: wrappers that only change how a formula looks. Relation detection and the claim text see what is
# inside them (``\boxed{2<x<3}`` asserts ``2<x<3``); the board keeps the formula as written.
_WRAP_1 = ("boxed", "fbox", "framebox", "underline", "mathbf", "bm", "boldsymbol", "pmb", "displaystyle",
           "textstyle", "mathnormal", "mathsf", "mathtt", "smash", "phantom")
_WRAP_2 = ("color", "textcolor", "colorbox")  # \color{red}{x}: first group is the colour
_WRAP_RE = re.compile(r"\\(" + "|".join(sorted(_WRAP_1 + _WRAP_2, key=len, reverse=True)) + r")(?![A-Za-z])\s*")


def _group_end(tex: str, i: int) -> int | None:
    """Index after the brace group that starts at ``tex[i] == "{"`` (escaped braces do not count)."""
    if i >= len(tex) or tex[i] != "{":
        return None
    depth, j = 0, i
    while j < len(tex):
        ch = tex[j]
        if ch == "\\" and j + 1 < len(tex):
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return None


def _bare_brace(tex: str, i: int) -> bool:
    """``tex[i] == "{"`` opens a plain group (not an argument of a command, ``^``, ``_`` or another group)."""
    j = i - 1
    while j >= 0 and tex[j] == " ":
        j -= 1
    if j < 0:
        return True
    ch = tex[j]
    if ch in "^_}]\\":
        return False
    if ch.isalpha():
        k = j
        while k >= 0 and tex[k].isalpha():
            k -= 1
        return not (k >= 0 and tex[k] == "\\")
    return True


def unwrap(tex: str) -> str:
    """``tex`` with display-only wrappers removed: ``\\boxed{…}`` ``\\fbox`` ``\\underline`` ``\\mathbf`` ``\\bm``
    ``\\color{c}{…}`` ``\\textcolor{c}{…}`` (``\\color{c}`` without a second group just goes) and plain ``{…}``
    groups (TeX draws ``{2<x<3}`` as ``2<x<3``). Arguments of other commands, ``^`` / ``_`` and ``\\text{}`` stay."""
    for _ in range(50):
        m = _WRAP_RE.search(tex)
        if m is None:
            break
        name, at = m.group(1), m.end()
        if name in _WRAP_2:
            end = _group_end(tex, at)
            if end is None:
                tex = tex[:m.start()] + tex[at:]
                continue
            at = end
            while at < len(tex) and tex[at] == " ":
                at += 1
            if name == "color" and (at >= len(tex) or tex[at] != "{"):
                tex = tex[:m.start()] + tex[at:]  # \color{red} x: a switch, the rest of the group stays
                continue
        end = _group_end(tex, at)
        if end is None:
            tex = tex[:m.start()] + tex[at:]
            continue
        tex = tex[:m.start()] + " " + tex[at + 1:end - 1] + " " + tex[end:]
    for _ in range(50):
        texts = _text_spans(tex)
        k = next((i for i, ch in enumerate(tex) if ch == "{" and _bare_brace(tex, i)
                  and not any(a <= i < b for a, b in texts)), None)
        if k is None:
            break
        end = _group_end(tex, k)
        if end is None:
            break
        tex = tex[:k] + tex[k + 1:end - 1] + tex[end:]
    return tex


def split_eq(tex: str) -> list[tuple[str, bool]]:
    """Cut an ``eq`` line at its top-level separators: ``[(segment, is_step), …]``. ``is_step`` is true when
    the segment follows from the one before it (after ``\\Rightarrow`` / ``⇒`` / ``\\therefore`` …), false for
    the first segment and after a plain separator (``，`` ``\\quad``). Empty segments are dropped."""
    depth = _depths(tex)
    out: list[tuple[str, bool]] = []
    pos, step = 0, False
    for m in _SEP_RE.finditer(tex):
        if depth[m.start()]:
            continue
        seg = tex[pos:m.start()].strip()
        is_step = (m.group(1) in _STEP_CMDS) if m.group(1) else m.group() in _STEP_CHARS
        if seg:
            out.append((seg, step))
            step = is_step
        else:  # two separators in a row ("，\therefore"): the stronger link wins
            step = step or is_step
        pos = m.end()
    seg = tex[pos:].strip()
    if seg:
        out.append((seg, step and bool(out)))
    if out and out[0][1]:
        out[0] = (out[0][0], False)
    return [piece for seg, step in out for piece in _comma_list(seg, step)]


_EDGE = ",;，；"
_SPACING_RE = re.compile(r"^(?:\\[ ,;:!]|~|\s)+|(?:\\[ ,;:!]|~|\s)+$")


def _comma_list(seg: str, step: bool) -> list[tuple[str, bool]]:
    """2026-12-13 (``a_1=3,\\quad a_2=6``, ``\\sin\\alpha=\\frac{2}{\\sqrt{5}},\\ \\cos\\alpha=\\frac{1}{\\sqrt{5}}``): a segment that is a
    list of relations cut by top-level ASCII commas / semicolons is that many claims (the first keeps ``step``); a comma
    inside braces or brackets (``(1,2)``, ``\\{1,3\\}``) or a list whose pieces are not all relations (``x=1,2``) is left
    alone. Separators at the edges (``2^6=64,`` before a ``\\quad``) are dropped."""
    depth = _depths(seg)
    cuts = [i for i, ch in enumerate(seg) if ch in ",;" and not depth[i]]
    pieces, pos = [], 0
    for i in cuts + [len(seg)]:
        pieces.append(_SPACING_RE.sub("", seg[pos:i].strip(_EDGE + " ")))
        pos = i + 1
    pieces = [p for p in pieces if p]
    if len(pieces) > 1 and all(has_relation(p) for p in pieces):
        return [(p, step if k == 0 else False) for k, p in enumerate(pieces)]
    whole = _SPACING_RE.sub("", seg.strip(_EDGE + " "))
    return [(whole, step)] if whole else []


# 2026-12-13: a condition written after a relation in brackets (``a_n=S_n-S_{n-1}\ (n\geq2)``, ``a_n=2n+1\quad(n\ge2)``)
_LEAD_SPACE_RE = re.compile(r"(?:\\[ ,;:!]|\\q?quad(?![A-Za-z])|~|\s|[,，;；]|\\left(?![A-Za-z]))+$")
_NAME_GROUPS = re.compile(r"\\(?:mathbb|mathbf|mathrm|text|operatorname)\s*\{[^{}]*\}")
_GREEK = re.compile(r"\\(?:alpha|beta|gamma|theta|varphi|phi|omega|lambda|mu|varepsilon|epsilon)(?![A-Za-z])")


def _condition_text(inner: str) -> list[str] | None:
    """The conditions of a bracket's content (top-level commas / semicolons cut several), when every one of them is a
    relation and they speak of one unknown (one Latin letter, or a Greek angle and no Latin letter); else None."""
    depth = _depths(inner)
    cuts = [i for i, ch in enumerate(inner) if ch in ",;，；" and not depth[i]]
    parts, pos = [], 0
    for i in cuts + [len(inner)]:
        parts.append(_SPACING_RE.sub("", inner[pos:i].strip(_EDGE + " ")))
        pos = i + 1
    parts = [x for x in parts if x]
    if not parts or not all(has_relation(x) for x in parts):
        return None
    bare = _NAME_GROUPS.sub("", inner)
    greek = bool(_GREEK.search(bare))
    letters = set(re.findall(r"[A-Za-z]", re.sub(r"\\[A-Za-z]+", "", bare)))
    if not (len(letters) == 1 or (not letters and greek)):
        return None
    return parts


def split_when(seg: str) -> tuple[str, list[str]]:
    r"""``(relation, conditions)`` of a segment that ends in a bracketed condition: ``a_n=S_n-S_{n-1}\ (n\geq2)`` →
    (``a_n=S_n-S_{n-1}``, [``n\geq2``]); a segment that is only the bracket (``(n\ge2)`` after a ``\quad``) gives
    (``""``, [``n\ge2``]). The bracket must hold relations in one unknown and what is before it a relation (or nothing):
    a factor ``(x-1)`` or a point ``(1,2)`` is no condition. Otherwise ``(seg, [])``."""
    t = seg.rstrip()
    right = None
    for close in ("\\right)", "\\right）", ")", "）"):
        if t.endswith(close):
            right = len(t) - len(close)
            break
    if right is None:
        return seg, []
    depth = 0
    k = right
    start = None
    while k > 0:
        k -= 1
        ch = t[k]
        if ch in ")）" and not (k and t[k - 1] == "\\"):
            depth += 1
        elif ch in "(（":
            if depth == 0:
                start = k
                break
            depth -= 1
    if start is None:
        return seg, []
    inner = t[start + 1:right]
    if inner.endswith("\\right"):
        inner = inner[:-6]
    conds = _condition_text(inner)
    if conds is None:
        return seg, []
    head = _LEAD_SPACE_RE.sub("", t[:start])
    if head and (not has_relation(head) or re.search(
            r"(?:=|<|>|[≤≥≠≈＝＜＞]|\\(?:le|ge|leq|geq|ne|neq|approx|lt|gt|in))\s*$", head)):
        return seg, []  # 「x>(y>2)」: the bracket is a side of the relation, not its condition
    return head, conds


def strip_when(tex: str) -> str:
    """The formula without a trailing bracketed condition (``split_when``), for a continued line's last side."""
    head, conds = split_when(tex)
    return head if conds and head else tex


def continues(tex: str) -> bool:
    """A line that begins with a relation symbol (``=3n-1``, ``\\le 5``) continues the formula before it."""
    return bool(_CONT_RE.match(tex))


def last_side(tex: str) -> str:
    """What follows the last top-level relation symbol of the last segment (the whole segment if none)."""
    segs = split_eq(tex)
    seg = segs[-1][0] if segs else tex
    rels = relation_positions(seg)
    return seg[rels[-1].end():].strip() if rels else seg.strip()


# ---------------------------------------------------------------- jot: joining math segments

JOINERS = {"或": "any", "或者": "any", "or": "any", "且": "all", "并且": "all", "and": "all", "，": "all", ",": "all",
           "、": "all"}


def joiner(text: str) -> str | None:
    """``any`` / ``all`` when the text between two math segments is only 或 / 且 / ， (else None)."""
    return JOINERS.get(text.strip())


# ---------------------------------------------------------------- words that state a property or a relation

RELATION_WORDS = (
    "垂直", "平行", "相切", "相交", "全等", "相似", "单调", "递增", "递减", "增函数", "减函数", "最大", "最小", "最值",
    "极大", "极小", "极值", "恒成立", "无解", "唯一", "相等", "共线", "共面", "互斥", "独立", "充分", "必要", "等价",
    "奇函数", "偶函数", "周期", "对称", "有界", "收敛", "发散", "⊥", "∥", "≅", "∽",
)
RELATION_WORD_RE = re.compile("|".join(re.escape(w) for w in RELATION_WORDS))
# FIX5 #7: comparisons and polarities said in words (「x 在两根外侧」「开口向下」「不等式不成立」). Next to a checked
# formula they would ride on its tick, so a block with claims whose prose says one is open (``text``); in a block
# of plain words (a headline 「求两根 → 看开口」) they describe the method and get no mark.
COMPARE_WORDS = (
    "成立", "开口", "大于", "小于", "等于", "超过", "不足", "至少", "至多", "之间", "外侧", "内侧", "两侧", "两边",
    "之外", "以内", "以外", "取值", "同号", "异号", "正数", "负数", "正的", "负的", "增大", "减小", "变大", "变小",
    "不变", "相反", "倍", "一半",
)
COMPARE_WORD_RE = re.compile("|".join(re.escape(w) for w in sorted(COMPARE_WORDS, key=len, reverse=True)))


def relation_words(text: str) -> list[str]:
    return [m.group() for m in RELATION_WORD_RE.finditer(text)]


def compare_words(text: str) -> list[str]:
    return [m.group() for m in COMPARE_WORD_RE.finditer(text)]


# ---------------------------------------------------------------- coordinates outside a diagram (rule G6)

COORD_RE = re.compile(r"[(（]\s*-?\d+(?:\.\d+)?\s*[,，]\s*-?\d+(?:\.\d+)?\s*[)）]")


# ---------------------------------------------------------------- numbers

def numval(s: str) -> str:
    """Canonical form of a number for comparison: an exact rational when it is one (``1.5`` → ``3/2``,
    ``-4`` → ``-4``, ``0.25`` → ``1/4``), else the string without spaces (``2*sqrt(6)/3``)."""
    s = s.strip().replace(" ", "")
    try:
        return str(Fraction(s))
    except (ValueError, ZeroDivisionError):
        return s


def same_number(a: str, b: str) -> bool:
    return numval(a) == numval(b)


DIGITS_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")


def digits(tex: str) -> set[str]:
    """Every decimal number written in a string (indices included: ``a_{10}`` → 10), as ``numval``."""
    return {numval(m.group()) for m in DIGITS_RE.finditer(tex)}


def set_values(exact: str) -> list[str]:
    """The numbers a set / interval fact names, as ``numval`` (``{1, 3}`` → 1, 3; ``Interval.open(-1, 4)`` →
    -1, 4; infinite ends are skipped). Used to match a conclusion against a calc answer (rule G5)."""
    found = re.findall(r"-?\d+(?:\.\d+)?(?:/\d+)?", exact.replace(" ", ""))
    return [numval(x) for x in found]


# ---------------------------------------------------------------- tables whose head cells bind to a calc function

_SUB_HEAD = re.compile(r"([A-Za-z])_\{?([A-Za-z])\}?")
_CALL_HEAD = re.compile(r"([A-Za-z][0-9]*)\(([A-Za-z][0-9]*)\)")


def head_func(cell: str, funcs: dict[str, str]) -> tuple[str, str, str] | None:
    """``(function, variable, style)`` when a head cell names a calc function of ``funcs`` (name → variable):
    ``a_n`` / ``a_{n}`` (style ``sub``) or ``f(x)`` (style ``call``); None otherwise."""
    cell = cell.replace("$", "").replace(" ", "")
    for style, rx in (("sub", _SUB_HEAD), ("call", _CALL_HEAD)):
        m = rx.fullmatch(cell)
        if m and m.group(1) in funcs and funcs[m.group(1)] == m.group(2):
            return m.group(1), m.group(2), style
    return None


@dataclass(frozen=True)
class CellClaim:
    """One data cell of a bound table: ``fn(x) = y`` where x is the variable cell and y the value cell."""

    row: int  # of the value cell, 0-based
    col: int
    fn: str
    x: str  # LaTeX of the variable's value
    y: str  # LaTeX of the cell
    style: str  # sub | call

    @property
    def tex(self) -> str:
        lhs = f"{self.fn}_{{{self.x}}}" if self.style == "sub" else f"{self.fn}({self.x})"
        return f"{lhs}={self.y}"


def table_bindings(heads: list[list[str]], values: list[list[str | None]], funcs: dict[str, str]) -> list[CellClaim]:
    """Cell claims of a table (V05-ARCH §2.4.2, revision 7). ``heads[r][c]`` is the plain text of a cell (math
    markers removed) used to recognise head cells; ``values[r][c]`` is the LaTeX to put in a claim, or None
    for a cell that gives no claim (empty, a slot: checked by construction). Head cells sit in column 0
    (one row per quantity: ``n | 1 | 2 / a_n | 2 | 5``) or in row 0 (one column per quantity). For every
    function head whose variable also heads a row (column), each data cell with a value under a variable
    cell with a value is one claim."""
    out: list[CellClaim] = []
    if not heads or not heads[0]:
        return out
    nrow, ncol = len(heads), len(heads[0])

    def plain(s: str) -> str:
        return s.replace("$", "").replace(" ", "")

    for by_col in (True, False):  # head cells in column 0, then in row 0
        n_heads = nrow if by_col else ncol
        head = (lambda i: heads[i][0]) if by_col else (lambda i: heads[0][i])
        found = []
        for i in range(n_heads):
            hit = head_func(head(i), funcs)
            if hit is None:
                continue
            var_at = next((j for j in range(n_heads) if j != i and plain(head(j)) == hit[1]), None)
            if var_at is not None:
                found.append((i, var_at, hit))
        for i, j, (fn, _, style) in found:
            for k in range(1, ncol if by_col else nrow):
                r, c, xr, xc = (i, k, j, k) if by_col else (k, i, k, j)
                x, y = values[xr][xc], values[r][c]
                if x is not None and y is not None:
                    out.append(CellClaim(r, c, fn, x, y, style))
        if found:
            return out
    return out
