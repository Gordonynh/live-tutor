"""Arithmetic a board line or a spoken sentence states with slots (FIX3 §5).

Every number of a lesson comes from a kernel slot (rule 2), but a line can still put true numbers
into a false statement: ``\\dfrac{1}{2}({=M.a2}-{=M.x1}\\times{=M.b1})={=M.e1}`` reads ½(5 − 4×1) = 0.
``check_board`` reads the arithmetic of one ``jot`` / ``eq`` line, with each numeric slot replaced by
its exact value, and evaluates every ``=`` / ``<`` / ``>`` whose two sides are pure arithmetic;
``check_spoken`` does the same for 「{a}乘{b}，等于{c}」. Anything that is not pure arithmetic (a
letter, a function, a power, a slot that is not a number) is left alone, and so is the side next
to it: ``f(-2)=-1`` and ``x_1=-1`` are not statements this module can judge.

A line that begins with a relation continues the line before it (``$P=…\\times…$`` then ``$=$…``):
``check_board`` takes and returns that running value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

Number = Fraction | float

_RELS = {"=": "=", "<": "<", ">": ">", "\\lt": "<", "\\gt": ">", "\\le": "<=", "\\leq": "<=", "\\leqslant": "<=", "≤": "<=",
         "\\ge": ">=", "\\geq": ">=", "\\geqslant": ">=", "≥": ">=", "\\ne": "!=", "\\neq": "!=", "≠": "!=",
         "\\approx": "~", "≈": "~"}
_OPS = {"+": "+", "-": "-", "−": "-", "\\times": "*", "×": "*", "\\cdot": "*", "*": "*", "\\div": "/", "÷": "/", "/": "/"}
_FRACS = ("\\dfrac", "\\tfrac", "\\frac")
_SKIP = ("\\left", "\\right", "\\,", "\\;", "\\!", "\\ ", "\\quad", "\\displaystyle", "^\\circ", "^{\\circ}", "°", "$")
# what may stand between two statements without belonging to either: Chinese text and punctuation
_SEP_RE = re.compile(r"[⺀-鿿　-〿＀-￯,;:，；：。、]")
_TOKEN_RE = re.compile(r"\\[A-Za-z]+|\\.|\d+(?:\.\d+)?|\s+|.", re.S)
_REL_ZH = {"=": "等于", "<": "小于", ">": "大于", "<=": "不大于", ">=": "不小于", "!=": "不等于", "~": "约等于"}


@dataclass(frozen=True)
class Val:
    """A numeric slot on a line: its value and how the script wrote it (for messages)."""

    value: Number
    text: str


@dataclass(frozen=True)
class Opaque:
    """A slot that is not a number (a species, a genotype, an interval)."""

    text: str


def number(exact: str, approx: float | None) -> Number | None:
    """The value of a fact form: exact when its ``exact`` is an integer or a ratio, else its float."""
    m = re.fullmatch(r"\s*(-?\d+)\s*(?:/\s*(\d+))?\s*", exact or "")
    if m and (m.group(2) is None or int(m.group(2)) != 0):
        return Fraction(int(m.group(1)), int(m.group(2) or 1))
    return None if approx is None else float(approx)


def show(v: Number) -> str:
    if isinstance(v, Fraction):
        return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
    return f"{v:.6g}"


def _same(a: Number, b: Number) -> bool:
    if isinstance(a, Fraction) and isinstance(b, Fraction):
        return a == b
    return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)), abs(float(b)))


def holds(a: Number, rel: str, b: Number) -> bool:
    if rel == "=":
        return _same(a, b)
    if rel == "!=":
        return not _same(a, b)
    if rel == "~":  # 约等于: to the precision a board line is written with
        return abs(float(a) - float(b)) <= 0.05 * max(1.0, abs(float(b)))
    if rel in ("<=", ">="):
        return _same(a, b) or holds(a, rel[0], b)
    return not _same(a, b) and (float(a) < float(b) if rel == "<" else float(a) > float(b))


# ---- tokens: ("num", Number) ("op", "+-*/") ("rel", …) ("(", ) (")", ) ("{", ) ("}", ) ("frac", ) ("sep", ) ("sym", )

def _tokens(parts: list[str | Val | Opaque]) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    for part in parts:
        if isinstance(part, Val):
            out.append(("num", part.value))
            continue
        if isinstance(part, Opaque):
            out.append(("sym", part.text))
            continue
        text = part
        for skip in _SKIP:
            text = text.replace(skip, " ")
        for m in _TOKEN_RE.finditer(text):
            tok = m.group()
            if tok.isspace():
                continue
            if tok in _RELS:
                out.append(("rel", _RELS[tok]))
            elif tok in _OPS:
                out.append(("op", _OPS[tok]))
            elif tok in _FRACS:
                out.append(("frac", tok))
            elif tok in "(){}":
                out.append((tok, tok))
            elif tok[0].isdigit():
                out.append(("num", Fraction(tok)))
            elif _SEP_RE.fullmatch(tok):
                out.append(("sep", tok))
            else:
                out.append(("sym", tok))
    return out


class _Parser:
    """expr := term (('+' | '-') term)*; term := unary (('*' | '/' | implicit) unary)*."""

    def __init__(self, toks: list[tuple[str, object]]):
        self.toks, self.i = toks, 0

    def peek(self) -> str | None:
        return self.toks[self.i][0] if self.i < len(self.toks) else None

    def take(self, kind: str) -> object:
        if self.peek() != kind:
            raise ValueError(kind)
        self.i += 1
        return self.toks[self.i - 1][1]

    def expr(self) -> Number:
        v = self.term()
        while self.peek() == "op" and self.toks[self.i][1] in "+-":
            op = self.take("op")
            w = self.term()
            v = v + w if op == "+" else v - w
        return v

    def term(self) -> Number:
        v = self.unary()
        while True:
            if self.peek() == "op" and self.toks[self.i][1] in "*/":
                op = self.take("op")
                w = self.unary()
                if op == "/" and w == 0:
                    raise ValueError("division by zero")
                v = v * w if op == "*" else _div(v, w)
            elif self.peek() in ("(", "frac"):  # ½(4 − 4×1), 2(3)
                v = v * self.atom()
            else:
                return v

    def unary(self) -> Number:
        if self.peek() == "op" and self.toks[self.i][1] in "+-":
            op = self.take("op")
            v = self.unary()
            return -v if op == "-" else v
        return self.atom()

    def atom(self) -> Number:
        kind = self.peek()
        if kind == "num":
            return self.take("num")  # type: ignore[return-value]
        if kind == "(":
            self.take("(")
            v = self.expr()
            self.take(")")
            return v
        if kind == "{":
            self.take("{")
            v = self.expr()
            self.take("}")
            return v
        if kind == "frac":
            self.take("frac")
            self.take("{")
            a = self.expr()
            self.take("}")
            self.take("{")
            b = self.expr()
            self.take("}")
            if b == 0:
                raise ValueError("division by zero")
            return _div(a, b)
        raise ValueError(kind or "end")


def _div(a: Number, b: Number) -> Number:
    return Fraction(a) / Fraction(b) if isinstance(a, Fraction) and isinstance(b, Fraction) else float(a) / float(b)


def _value(toks: list[tuple[str, object]]) -> Number | None:
    if not toks:
        return None
    p = _Parser(toks)
    try:
        v = p.expr()
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return v if p.i == len(toks) else None


def check_board(parts: list[str | Val | Opaque], prev: Number | None = None) -> tuple[list[str], Number | None]:
    """The false statements of one board line, and the value its last expression leaves for a line
    that continues it (None when the line does not end in pure arithmetic)."""
    toks = _tokens(parts)
    errors: list[str] = []
    last: Number | None = None
    runs: list[tuple[int, int]] = []  # [start, end) of each stretch without a separator or a symbol
    start = 0
    for i, (kind, _) in enumerate([*toks, ("sep", "")]):
        if kind in ("sep", "sym"):
            if i > start:
                runs.append((start, i))
            start = i + 1
    for a, b in runs:
        tainted_left = a > 0 and toks[a - 1][0] == "sym"  # f(…), x_1, P: the first side belongs to a name
        tainted_right = b < len(toks) and toks[b][0] == "sym"
        sides: list[list[tuple[str, object]]] = [[]]
        rels: list[str] = []
        for tok in toks[a:b]:
            if tok[0] == "rel":
                rels.append(tok[1])  # type: ignore[arg-type]
                sides.append([])
            else:
                sides[-1].append(tok)
        values = [_value(s) for s in sides]
        if tainted_left:
            values[0] = None
        if tainted_right:
            values[-1] = None
        if not sides[0] and rels and a == 0 and not tainted_left:
            values[0] = prev  # the line begins with a relation: it continues the one before
        for k, rel in enumerate(rels):
            x, y = values[k], values[k + 1]
            if x is not None and y is not None and not holds(x, rel, y):
                errors.append(f"左边是 {show(x)}，右边是 {show(y)}，{_REL_ZH[rel]}不成立")
        last = values[-1] if b == len(toks) else None
    return errors, last


# ---- spoken: {a}乘{b}，等于{c}

_SAY_OPS = {"乘": "*", "乘以": "*", "乘上": "*", "再乘": "*", "再乘上": "*", "加": "+", "加上": "+", "再加上": "+", "减": "-", "减去": "-",
            "再减去": "-", "除以": "/", "再除以": "/"}
_SAY_EQ_RE = re.compile(r"[，,]?(?:结果)?(?:就)?(?:正好)?(?:等于|得到|得)")


def check_spoken(parts: list[str | Val | Opaque | None]) -> list[str]:
    """False sums in a sentence: a run of numeric slots joined by 乘 / 加 / 减 / 除以, then 等于 / 得 and
    a numeric slot. ``None`` parts (cues) are skipped. Anything looser is not judged."""
    seq = [p for p in parts if p is not None]
    errors: list[str] = []
    i = 0
    while i < len(seq):
        if not isinstance(seq[i], Val):
            i += 1
            continue
        toks: list[tuple[str, object]] = [("num", seq[i].value)]  # type: ignore[union-attr]
        words = [seq[i].text]  # type: ignore[union-attr]
        j = i + 1
        while j + 1 < len(seq) and isinstance(seq[j], str) and seq[j].strip() in _SAY_OPS and isinstance(seq[j + 1], Val):
            toks += [("op", _SAY_OPS[seq[j].strip()]), ("num", seq[j + 1].value)]  # type: ignore[union-attr]
            words += [seq[j].strip(), seq[j + 1].text]  # type: ignore[union-attr]
            j += 2
        if len(toks) > 1 and j + 1 < len(seq) and isinstance(seq[j], str) and _SAY_EQ_RE.fullmatch(seq[j].strip()) \
                and isinstance(seq[j + 1], Val):
            got, said = _value(toks), seq[j + 1]
            if got is not None and not holds(got, "=", said.value):  # type: ignore[union-attr]
                errors.append(f"{''.join(words)} 是 {show(got)}，这句话说它等于 {said.text}（{show(said.value)}）")  # type: ignore[union-attr]
            i = j + 1
        else:
            i = max(j, i + 1)
    return errors
