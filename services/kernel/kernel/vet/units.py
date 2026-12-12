"""Units on the board (docs/V05-ARCH.md §9.4 WP8-H, replacing the v0.5 rule §2.4.3 item 6; TEACH §20.2.4
item 4): a unit literal becomes a quantity, every relation is checked for dimension, values are compared in
coherent SI.

What counts as a unit (``latex_in.fold_units`` finds them, this module reads them):

* ``\\text{…}`` / ``\\mathrm{…}`` whose content is a unit: ``m/s``, ``m/s^2``, ``kg*m/s^2``, ``N*m``, ``km/h``,
  ``Ω``, Chinese ``米``, ``千米/时``, ``米每秒``, ``平方米``; a power right after it belongs to its last word
  (``\\text{m/s}^2`` is m/s²); ``\\cdot`` / ``/`` join it to the next unit;
* letters right after a number (``20 m/s``, ``2s``), only when the basis has units and none of the letters is a
  name the basis binds (the m of 20 m is never the mass m); otherwise the claim is ``open`` / ``unit`` as in v0.5;
* words that are units but not physical ones (元, 个, 人, 次, 天, 年, 度 …) stay ``open`` / ``unit``.

A quantity is SI magnitude × markers (``calc_units.MARK``); an unknown of the basis with a unit is its magnitude
in its own unit × its SI factor × ``UMARK`` markers, but only on a side that is already dimensional (a written
unit, a constant or fact with a unit). A side with none of these is *bare*: its numbers are written in some
unit the board does not say (``15 = 20t - 5t^2``, the usual way of substituting).

``reconcile`` then judges one relation (``latex_in.Piece``):

* two written dimensions disagree (inside a side, or between two dimensional sides) → ``bad`` 「量纲不一致 …」;
* a pure number, or a dimension only an unknown brings, mixed with a written one (``v_0 t - 5t^2``) → ``open`` /
  ``unit``: half substituted, not a contradiction;
* otherwise the bare sides are read in the relation's unit for that dimension (the unit written in the
  relation, else the basis's first unit of that dimension, else coherent SI) and every side becomes its SI
  magnitude, so the rest of the vet layer compares plain numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import sympy as sp

from .. import calc_units as cu

# ---------------------------------------------------------------- words

_ZH = {
    "米": "m", "千米": "km", "公里": "km", "厘米": "cm", "毫米": "mm", "微米": "um", "纳米": "nm",
    "千克": "kg", "公斤": "kg", "克": "g", "毫克": "mg", "吨": "tonne",
    "秒": "s", "毫秒": "ms", "分钟": "min", "小时": "h", "时": "h",
    "牛": "N", "牛顿": "N", "千牛": "kN", "焦": "J", "焦耳": "J", "千焦": "kJ", "电子伏": "eV",
    "瓦": "W", "瓦特": "W", "千瓦": "kW", "帕": "Pa", "帕斯卡": "Pa", "千帕": "kPa", "兆帕": "MPa",
    "库": "C", "库仑": "C", "伏": "V", "伏特": "V", "千伏": "kV", "毫伏": "mV", "安": "A", "安培": "A",
    "毫安": "mA", "欧": "ohm", "欧姆": "ohm", "法拉": "F", "微法": "uF", "特斯拉": "T", "韦伯": "Wb",
    "赫": "Hz", "赫兹": "Hz", "开尔文": "K", "摩尔": "mol", "毫摩尔": "mmol", "升": "L", "毫升": "mL",
    "弧度": "rad",
}
_ZH_POWER = {"平方": 2, "立方": 3}
_ASCII_ALIAS = {"Ω": "ohm", "Ohm": "ohm", "μF": "uF", "µF": "uF", "μm": "um", "µm": "um", "sec": "s", "hr": "h",
                "l": "L", "ml": "mL", "t": "tonne"}  # FIX8 #11: \text{t} is the tonne
# unit-like words the vet layer cannot check (not physical, or ambiguous): the claim stays open / unit
NOT_CHECKED = ("元", "角", "分", "个", "人", "次", "天", "年", "月", "周", "度", "°C", "℃", "台", "件", "只", "条", "本", "张",
               "辆", "棵", "名", "位", "户", "盒", "箱", "页", "块", "倍", "岁", "%", "斤", "两", "亩", "公顷")
OR_AND = {"或", "或者", "or", "且", "并且", "and"}


@lru_cache(maxsize=None)
def _words() -> dict:
    table = dict(cu._word_table())
    # from 吨 and \text{t} (FIX8 #11); a bare letter t after a number is never a unit word (it is time)
    table["tonne"] = (sp.Integer(1000), table["kg"][1])
    return table


def _word(w: str):
    """One unit word → (scale, dim), or None."""
    w = _ASCII_ALIAS.get(w, w)
    return _words().get(w)


def _zh_split(w: str) -> list[str] | None:
    """Greedy longest match of a run of CJK unit words (米每秒 → 米 / 秒 is handled by the caller)."""
    out, i = [], 0
    keys = sorted(_ZH, key=len, reverse=True)
    while i < len(w):
        for k in keys:
            if w.startswith(k, i):
                out.append(k)
                i += len(k)
                break
        else:
            return None
    return out


_PIECE = re.compile(r"\s*([/*])\s*|\s*\^\s*\{?\s*(-?\d+)\s*\}?|([A-Za-zΩμµ]+)|([一-鿿]+)|(\s+)")


def text_unit(raw: str) -> list[tuple[str, int]] | None:
    """The content of ``\\text{…}`` as unit factors ``[(word, power), …]`` (``m/s^2`` → [(m, 1), (s, -2)]), or
    None when it is not a physical unit."""
    s = (raw or "").strip().replace("每", "/").replace("·", "*").replace("⋅", "*")
    # FIX8 #11: \mu / \Omega inside the text (normalise turns μ into \mu), kWh
    s = re.sub(r"\\mu\s*", "μ", s).replace("\\Omega", "Ω")
    s = re.sub(r"(?<![A-Za-z])kWh(?![A-Za-z])", "kW*h", s)
    if not s:
        return None
    out: list[tuple[str, int]] = []
    polarity, pending, i, joined = 1, 1, 0, False
    while i < len(s):
        m = _PIECE.match(s, i)
        if not m or m.end() == i:
            return None
        i = m.end()
        op, power, ascii_w, zh, space = m.groups()
        if op:
            if not out or joined:
                return None
            polarity, joined = (1 if op == "*" else -1), True
            continue
        if power is not None:
            if not out or joined or int(power) == 0:
                return None
            w, p = out[-1]
            out[-1] = (w, (1 if p > 0 else -1) * int(power))  # the power belongs to the last word: m/s^2
            continue
        if space is not None:
            continue
        if ascii_w:
            w = _ASCII_ALIAS.get(ascii_w, ascii_w)
            if _word(w) is None:
                return None
            out.append((w, polarity * pending))
            polarity, pending, joined = 1, 1, False
            continue
        # CJK: 平方米 / 立方厘米, then plain words
        k = 0
        while k < len(zh):
            pw = next((p for p in _ZH_POWER if zh.startswith(p, k)), None)
            if pw:
                pending = _ZH_POWER[pw]
                k += len(pw)
                continue
            parts = _zh_split(zh[k:])
            if not parts:
                return None
            for j, part in enumerate(parts):
                out.append((_ZH[part], polarity * (pending if j == 0 else 1)))
                pending = 1
            polarity, joined = 1, False
            break
    return None if joined else (out or None)


def not_checked(raw: str) -> bool:
    """A unit word the vet layer cannot check (元, 个, °C …)."""
    s = (raw or "").strip()
    return bool(s) and len(s) <= 6 and any(s == z or s.startswith(z) or s.endswith(z) for z in NOT_CHECKED)


def form_of(factors: list[tuple[str, int]]) -> str:
    """Canonical text of unit factors, the key of a ``unit`` token: ``m*s^-2``."""
    return "*".join(w if p == 1 else f"{w}^{p}" for w, p in factors)


@lru_cache(maxsize=4096)
def unit_of(form: str) -> cu.Unit:
    """A ``unit`` token's text → ``calc_units.Unit`` (the form shown in diagnostics is the usual one, m/s^2)."""
    scale, dim = sp.Integer(1), cu.ZERO
    pos, neg = [], []
    for part in form.split("*"):
        w, _, p = part.partition("^")
        p = int(p or 1)
        k, d = _words()[w]
        scale *= k ** p
        dim = cu.add(dim, d, p)
        shown = "t" if w == "tonne" else w
        (pos if p > 0 else neg).append(shown if abs(p) == 1 else f"{shown}^{abs(p)}")
    text = ("*".join(pos) if pos else "1") + "".join("/" + x for x in neg)
    return cu.Unit(scale, dim, text)


def quantity_of(form: str) -> sp.Expr:
    return cu.quantity(sp.Integer(1), unit_of(form))


# ---------------------------------------------------------------- sides and relations


_ZQ = sp.Symbol("vet_zero_q__", positive=True)  # latex_in.ZQ (a written 0 with a unit)


class UnitOpen(Exception):
    """A unit the vet layer cannot read here (an argument with the wrong dimension …): open / unit."""


@dataclass
class Info:
    """What the unit reading found on one side."""

    mag: object  # SI magnitude (markers set to 1)
    dim: object  # calc_units.Dim; None for a bare side (no unit, no quantity on it)
    err: tuple | None = None  # ("conflict" | "mixed", message)


def side_info(v) -> Info:
    if not isinstance(v, sp.Expr) or not cu.has_marks(v):
        return Info(v, None)
    try:
        s = cu.split(v)
    except cu.DimError as e:
        return Info(strip(v).subs(_ZQ, 0) if isinstance(v, sp.Basic) else v, None, (e.kind, e.msg))
    return Info(s.mag, s.dim)


def strip(v):
    """Markers → 1 (for the display of a side the unit check rejected)."""
    if not isinstance(v, sp.Basic):
        return v
    marks = v.free_symbols & cu.ALL_MARKS
    return v.subs({m: 1 for m in marks}) if marks else v


def show(value, unit: cu.Unit | None) -> tuple[object, str]:
    """A side's SI magnitude in its display unit, with the unit text for a diagnostic."""
    if unit is None or unit.dim == cu.ZERO:
        return value, ""
    return value / unit.scale, f" {unit.form}"


def reconcile(piece, env) -> tuple[str, str] | None:
    """Check the dimensions of one relation and turn every side into its SI magnitude (in place).
    Returns None, ("bad", counter) or ("open", detail)."""
    sides = [s for s in piece.sides if isinstance(s.expr, sp.Expr) or s.dim is not None or s.err is not None]
    errs = [s.err for s in sides if s.err]
    if any(e[0] == "conflict" for e in errs):
        return "bad", "量纲不一致：" + next(e[1] for e in errs if e[0] == "conflict")
    if errs:
        return "open", errs[0][1]
    dims = [s for s in sides if s.dim is not None]
    if not dims:
        return None
    if "in" in piece.ops:
        return "open", "a quantity with a unit in a set"
    # a side with a dimension is a written one (FIX8 #4: 0\,\text{m} keeps its dimension, so it is checked too)
    live = dims
    common = live[0].dim if live else dims[0].dim
    for s in live[1:]:
        if s.dim != common:
            a, b = live[0], s
            return "bad", (f"量纲不一致：{_name(a)}是{cu.describe(a.dim, a.unit.form if a.unit else None)}，"
                           f"{_name(b)}是{cu.describe(b.dim, b.unit.form if b.unit else None)}")
    if common == cu.ZERO:
        return None
    ref = next((s.unit for s in dims if s.unit is not None and s.unit.dim == common), None)
    if ref is None:
        ref = env_ref(env, common) or cu.si_unit(common)
    for s in piece.sides:
        if s.dim is None and s.err is None and isinstance(s.expr, sp.Expr):
            s.expr = s.expr * ref.scale  # a bare side is written in the relation's unit
            s.unit = ref
            s.dim = common
            s.bare = True
        elif s.dim is not None and s.unit is None:
            s.unit = ref
    return None


def _name(s) -> str:
    t = (s.text or "").strip()
    return f"「{t[:24]}」" if t else "一边"


def env_ref(env, dim):
    refs = getattr(env, "ref_units", None) or {}
    return refs.get(dim)


# ---------------------------------------------------------------- the dimensional view of the bindings


def apply_fn(env, fn, arg, primes: int = 0, dimensional: bool = False):
    """A bound function at ``arg``. The variable of a function whose unknown has a unit is its magnitude in
    that unit: on a dimensional side a quantity argument is converted back to it (``x(t_1)`` with ``t_1 = 2\\,s``),
    a bare one is taken as written (``x(2)`` is at 2 s); a derivative is divided by the unit of the variable."""
    var, body = fn
    unit = (getattr(env, "unit_syms", None) or {}).get(var)
    if primes:
        body = sp.diff(body, var, primes)
    if not dimensional or unit is None:
        return body.subs(var, arg)
    if cu.has_marks(arg):
        try:
            s = cu.split(arg)
        except cu.DimError as e:
            raise UnitOpen(e.msg) from None
        if s.dim != unit.dim:
            raise UnitOpen(f"argument is {cu.describe(s.dim)}, the variable is {cu.describe(unit.dim)}")
        arg = s.mag / unit.scale
    out = body.subs(var, arg)
    if primes:
        out = out / (unit.scale * cu.marked(unit.dim, cu.UMARK)) ** primes
    return out


class DimView:
    """The bindings as a dimensional side reads them: an unknown with a unit carries it."""

    def __init__(self, env):
        self.env = env
        self.multi = env.multi

    def __getattr__(self, name):
        return getattr(self.env, name)

    def _dim(self, v):
        unit = (getattr(self.env, "unit_syms", None) or {}).get(v) if isinstance(v, sp.Symbol) else None
        return cu.quantity(v, unit, cu.UMARK) if unit is not None else v

    def letter(self, name: str):
        return self._dim(self.env.letter(name))

    def named(self, name: str):
        return self._dim(self.env.named(name))

    def explicit(self, key: str):
        v = self.env.explicit(key)
        return None if v is None else self._dim(v)

    def func(self, name: str):
        return self.env.func(name)

    def apply(self, fn, arg, primes: int = 0):
        return apply_fn(self.env, fn, arg, primes, dimensional=True)

    def subscripted(self, base: str, sub: str, arg):
        v = self.env.explicit(f"{base}_{sub}")
        if v is not None:
            return self._dim(v)
        fn = self.env.func(base)
        if fn is not None:
            return self.apply(fn, arg())
        return self._dim(self.env.subscripted(base, sub, arg))


__all__ = ["text_unit", "not_checked", "form_of", "unit_of", "quantity_of", "UnitOpen", "Info", "side_info", "strip",
           "show", "reconcile", "apply_fn", "DimView", "OR_AND"]
