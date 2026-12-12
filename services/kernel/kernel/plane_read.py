"""Readings of the plane2d kernel (v0.8, WP8-C): names, relations and curve equations as the tutor says and writes
them. Numbers are read by ``reader_zh``; this module only adds what a plane construction needs on top of it.

    name_tex("A1")                         -> A_1
    name_tex("c1")                         -> c_1
    relation_reading(on(P, c1), kinds)     -> ("点 P 在圆 c1 上", "点 $P$ 在圆 $c_1$ 上")
    relation_reading(concyclic(A,B,C,D))   -> ("A、B、C、D 四点共圆", "$A$，$B$，$C$，$D$ 四点共圆")
    relation_reading(tangent(AB, c1))      -> ("直线 AB 与圆 c1 相切", "直线 $AB$ 与圆 $c_1$ 相切")
    equation_tex(x**2/4 + y**2 - 1)        -> \\frac{x^{2}}{4} + y^{2} = 1

``perp``, ``parallel``, ``eq`` and ``collinear`` keep the readings of ``reader_zh.relation_reading`` (the same words as
solid3d: 垂直于, 平行于, 等于, 共线), so a plane lesson and a solid lesson say a relation the same way.
"""

from __future__ import annotations

import re

import sympy as sp

from contracts import Call

from . import reader_zh as rd

X = sp.Symbol("x", real=True)
Y = sp.Symbol("y", real=True)
_LOWER = re.compile(r"([a-z]+)(\d*)")
_COUNT = "零一二三四五六七八九十"
# what a non-point argument of a relation is: the kernel tells the reader
KIND_WORD = {"line": "直线", "circle": "圆", "curve": "曲线"}


def point_tex(name: str) -> str:
    """``A`` -> ``A``, ``A1`` -> ``A_1``, ``B12`` -> ``B_{12}``."""
    head, digits = name[0], name[1:]
    if not digits:
        return head
    return f"{head}_{digits}" if len(digits) == 1 else f"{head}_{{{digits}}}"


def name_tex(name: str) -> str:
    """Board form of any plane name: points and point runs (``A1``, ``AB``) as ``reader_zh.tex_name``; a lower-case
    name as its letters with the digits as a subscript (``c1`` -> ``c_1``; several letters upright: ``\\mathrm{th}``)."""
    if rd.POINT.fullmatch(name) or (rd.split_points(name) and "".join(rd.split_points(name)) == name):
        return rd.tex_name(name)
    m = _LOWER.fullmatch(name)
    if not m:
        return r"\mathrm{" + name.replace("_", r"\_") + "}"
    letters, digits = m.groups()
    head = letters if len(letters) == 1 else r"\mathrm{" + letters + "}"
    if not digits:
        return head
    return f"{head}_{digits}" if len(digits) == 1 else f"{head}_{{{digits}}}"


def _object(name: str, kind: str) -> tuple[str, str]:
    """(spoken, board) of a line / circle / curve by name: 直线 AB, 圆 c1 (board: 直线 $AB$)."""
    word = KIND_WORD[kind]
    return f"{word} {name}", f"{word} ${name_tex(name)}$"


def _count(n: int) -> str:
    return _COUNT[n] if n < len(_COUNT) else str(n)


def relation_reading(rel: Call, kinds: dict[str, str] | None = None,
                     operands: list[tuple[str, str, str]] | None = None) -> tuple[str, str]:
    """(spoken, board) of a plane relation. ``kinds`` maps each text argument to ``point`` / ``line`` / ``circle`` /
    ``curve`` (the kernel knows; needed for ``on`` and ``tangent``); ``operands`` overrides the readings of the two
    sides of ``eq`` (value readings for scalar sides), as in ``reader_zh.relation_reading``.
    Raises ``reader_zh.ReaderError`` when there is no rule."""
    kinds = kinds or {}
    if rel.fn in ("perp", "parallel", "eq", "collinear"):
        return rd.relation_reading(rel, operands)
    names = [a for a in rel.args if isinstance(a, str)]
    if len(names) != len(rel.args):
        raise rd.ReaderError(f"no reading for relation {rd.show_term(rel)}")
    if rel.fn == "concyclic":
        pts = [p for a in names for p in rd.split_points(a)]
        tail = _count(len(pts)) + "点共圆"
        board = "，".join(f"${rd.tex_name(p)}$" for p in pts)
        return rd.space_latin("、".join(pts) + tail), f"{board} {tail}"
    if rel.fn == "on" and len(names) == 2:
        pt, obj = names if kinds.get(names[0]) == "point" else names[::-1]
        kind = kinds.get(obj)
        if kinds.get(pt) != "point" or kind not in KIND_WORD:
            raise rd.ReaderError(f"no reading for relation {rd.show_term(rel)}")
        say, board = _object(obj, kind)
        return rd.space_latin(f"点 {pt} 在{say}上"), f"点 ${rd.tex_name(pt)}$ 在{board} 上"
    if rel.fn == "tangent" and len(names) == 2:
        a, b = names
        if kinds.get(a) == "circle" and kinds.get(b) == "line":
            a, b = b, a
        if kinds.get(a) not in ("line", "circle") or kinds.get(b) != "circle":
            raise rd.ReaderError(f"no reading for relation {rd.show_term(rel)}")
        (sa, ba), (sb, bb) = _object(a, kinds[a]), _object(b, "circle")
        return rd.space_latin(f"{sa}与{sb}相切"), f"{ba} 与{bb} 相切"
    raise rd.ReaderError(f"no reading for relation {rd.show_term(rel)}")


def equation_tex(expr: sp.Expr) -> str:
    """The equation ``expr = 0`` of an implicit curve as it is written beside the curve: solved for y when y occurs
    once and linearly (``y = x^{2}``), otherwise the constant moved to the right (``\\frac{x^{2}}{4} + y^{2} = 1``)."""
    e = sp.expand(expr)
    if e.has(Y):
        try:
            poly = sp.Poly(e, Y)
        except sp.PolynomialError:
            poly = None
        if poly is not None and poly.degree() == 1:
            k = poly.coeff_monomial(Y)
            if not k.free_symbols and k != 0:
                return "y = " + sp.latex(sp.expand(-poly.coeff_monomial(1) / k))
    const, rest = e.as_coeff_Add()
    if const != 0 and rest != 0:
        if rd._negative(rest):
            const, rest = -const, -rest
        return f"{sp.latex(rest)} = {sp.latex(-const)}"
    return f"{sp.latex(e)} = 0"
