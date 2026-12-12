"""Units and dimensions of ``calc`` (docs/V05-ARCH.md §9.4 WP8-H; TEACH §20.2.4 item 4; contract in
docs/handoff/V08-0.md §2.3 / §3.5).

A unit literal is the normal form the parser stores in ``ConstDecl.unit`` / ``VarDecl.unit`` / ``CheckDecl.unit``:
words of ``UNIT_WORDS`` joined by ``*`` and ``/`` left to right, each with an optional integer power
(``m/s^2``, ``kg*m/s^2``, ``km/h``, ``s^-1``). ``parse_unit`` turns it into a ``Unit``: the exact factor to
the coherent SI unit of its dimension (``km/h`` → 5/18) and the dimension as a vector over the six base
dimensions length, mass, time, current, temperature, amount of substance. Both come from
``sympy.physics.units`` (``convert_to`` onto metre, kilogram, second, ampere, kelvin, mole), made exact
(the electronvolt's float factor is read back from its decimal digits).

Dimensions travel through SymPy expressions as *markers*: one positive symbol per base dimension
(``MARK``), multiplied into a quantity (20 m/s → ``20*⟦L⟧/⟦T⟧``). ``split`` walks such an expression,
checks that every sum, relation, function argument and exponent is consistent, and returns the magnitude
(markers set to 1, in coherent SI) and the dimension. The vet layer uses a second family ``UMARK`` for the
unit of a calc unknown, so it can tell a dimension the board wrote (a unit, a constant with a unit) from one
that only an unknown brings (``v_0 t - 5t^2``: half substituted, not a written contradiction).

``Dims`` is the dimension pass of one calc block (``calc.py`` runs it beside the exact values, only when the
block has a unit anywhere): every statement's dimension, or a ``KernelError`` 「量纲不一致 …」.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import sympy as sp

from .errors import KernelError

# ---------------------------------------------------------------- dimensions

BASE = ("L", "M", "T", "I", "H", "N")  # length, mass, time, current, temperature (Θ), amount of substance
BASE_WORD = ("m", "kg", "s", "A", "K", "mol")
Dim = tuple  # six SymPy Rationals, one power per base dimension
ZERO: Dim = (sp.Integer(0),) * 6

# the words of boardscript.parser.UNIT_WORDS (tests assert the two sets are equal): word -> (factor, quantity name)
_WORDS = {
    "m": (1, "meter"), "km": (1, "kilometer"), "cm": (1, "centimeter"), "mm": (1, "millimeter"),
    "um": (1, "micrometer"), "nm": (1, "nanometer"),
    "kg": (1, "kilogram"), "g": (1, "gram"), "mg": (1, "milligram"),
    "s": (1, "second"), "ms": (1, "millisecond"), "min": (1, "minute"), "h": (1, "hour"),
    "N": (1, "newton"), "kN": (1000, "newton"), "J": (1, "joule"), "kJ": (1000, "joule"),
    "MJ": (10**6, "joule"), "eV": (1, "electronvolt"), "W": (1, "watt"), "kW": (1000, "watt"),
    "Pa": (1, "pascal"), "kPa": (1000, "pascal"), "MPa": (10**6, "pascal"),
    "C": (1, "coulomb"), "V": (1, "volt"), "kV": (1000, "volt"), "mV": (sp.Rational(1, 1000), "volt"),
    "A": (1, "ampere"), "mA": (sp.Rational(1, 1000), "ampere"), "ohm": (1, "ohm"), "F": (1, "farad"),
    "uF": (sp.Rational(1, 10**6), "farad"), "T": (1, "tesla"), "Wb": (1, "weber"), "Hz": (1, "hertz"),
    "K": (1, "kelvin"), "mol": (1, "mole"), "mmol": (sp.Rational(1, 1000), "mole"),
    "L": (1, "liter"), "mL": (1, "milliliter"), "rad": (1, "radian"),
}
UNIT_WORDS = frozenset(_WORDS)
_UNIT_PART = re.compile(r"([A-Za-z]+)(?:\^(-?[1-9][0-9]*))?$")


@dataclass(frozen=True)
class Unit:
    """One unit: ``scale`` × coherent SI unit of ``dim``; ``form`` is its normal-form text."""

    scale: sp.Expr
    dim: Dim
    form: str


@lru_cache(maxsize=None)
def _word_table() -> dict:
    from sympy.physics import units as u
    from sympy.physics.units import convert_to

    base = [u.meter, u.kilogram, u.second, u.ampere, u.kelvin, u.mole]
    out = {}
    for word, (factor, qname) in _WORDS.items():
        q = getattr(u, qname)
        e = convert_to(q, base)
        powers = e.as_powers_dict()
        scale = sp.Integer(1) * sp.sympify(factor)
        dim = [sp.Integer(0)] * 6
        for k, p in powers.items():
            if k in base:
                dim[base.index(k)] += sp.Integer(p)
            elif k.is_number:
                scale *= sp.Rational(str(k)) ** p if isinstance(k, sp.Float) else k ** p
            elif k == u.radian:  # SI: the radian is a pure number
                continue
            else:  # pragma: no cover - a sympy release that converts differently
                raise KernelError(f"内核不认识单位 {word} 的换算")
        out[word] = (scale, tuple(dim))
    return out


def parse_unit(form: str) -> Unit:
    """Normal form (``m/s^2``) → ``Unit``. A word outside ``UNIT_WORDS`` or a malformed power is a
    ``KernelError`` (the caller adds the line)."""
    text = (form or "").strip().replace("·", "*")
    if not text:
        raise KernelError("单位是空的")
    parts = re.split(r"\s*([*/])\s*", text)
    table = _word_table()
    scale, dim = sp.Integer(1), [sp.Integer(0)] * 6
    polarity = 1
    for i, part in enumerate(parts):
        if i % 2:
            polarity = 1 if part == "*" else -1  # left to right: a/b/c = a/(b*c), a/b*c = (a/b)*c
            continue
        m = _UNIT_PART.match(part)
        if not m or m.group(1) not in table:
            raise KernelError(f"不认识的单位「{part}」（可用：{' '.join(sorted(UNIT_WORDS))}）")
        k, d = table[m.group(1)]
        p = polarity * int(m.group(2) or 1)
        scale *= k ** p
        dim = [a + b * p for a, b in zip(dim, d)]
    return Unit(scale, tuple(dim), text.replace(" ", ""))


# ---------------------------------------------------------------- names of dimensions


def _d(L=0, M=0, T=0, I=0, H=0, N=0) -> Dim:  # noqa: E741
    return tuple(sp.Integer(x) for x in (L, M, T, I, H, N))


# coherent SI units with a name of their own, preferred when nothing in the block names the dimension
NAMED = {
    _d(L=1, M=1, T=-2): "N", _d(L=2, M=1, T=-2): "J", _d(L=2, M=1, T=-3): "W", _d(L=-1, M=1, T=-2): "Pa",
    _d(T=1, I=1): "C", _d(L=2, M=1, T=-3, I=-1): "V", _d(L=2, M=1, T=-3, I=-2): "ohm",
    _d(L=-2, M=-1, T=4, I=2): "F", _d(M=1, T=-2, I=-1): "T", _d(L=2, M=1, T=-2, I=-1): "Wb",
}
DIM_ZH = {
    _d(L=1): "长度", _d(M=1): "质量", _d(T=1): "时间", _d(I=1): "电流", _d(H=1): "温度", _d(N=1): "物质的量",
    _d(L=1, T=-1): "速度", _d(L=1, T=-2): "加速度", _d(L=1, M=1, T=-2): "力", _d(L=2, M=1, T=-2): "能量",
    _d(L=2, M=1, T=-3): "功率", _d(L=-1, M=1, T=-2): "压强", _d(L=1, M=1, T=-1): "动量", _d(T=-1): "频率",
    _d(L=2): "面积", _d(L=3): "体积", _d(L=-3, M=1): "密度", _d(T=1, I=1): "电荷量", _d(L=2, M=1, T=-3, I=-1): "电压",
    _d(L=2, M=1, T=-3, I=-2): "电阻", _d(L=-2, M=-1, T=4, I=2): "电容", _d(M=1, T=-2, I=-1): "磁感应强度",
    _d(L=2, M=1, T=-2, I=-1): "磁通量", _d(M=1, T=-2): "劲度系数",
}


def si_form(dim: Dim) -> str | None:
    """Normal form of the coherent SI unit of ``dim`` (``m/s^2``, ``N``); None for a pure number or a
    fractional power."""
    if dim == ZERO:
        return None
    if any(not p.is_Integer for p in dim):
        return None
    if dim in NAMED:
        return NAMED[dim]
    pos = [(w, int(p)) for w, p in zip(BASE_WORD, dim) if p > 0]
    neg = [(w, -int(p)) for w, p in zip(BASE_WORD, dim) if p < 0]

    def word(w, p):
        return w if p == 1 else f"{w}^{p}"

    if not pos:
        return "*".join(f"{w}^-{p}" for w, p in neg)
    return "*".join(word(w, p) for w, p in pos) + "".join("/" + word(w, p) for w, p in neg)


def si_unit(dim: Dim) -> Unit | None:
    form = si_form(dim)
    return None if form is None else Unit(sp.Integer(1), dim, form)


def describe(dim: Dim | None, form: str | None = None) -> str:
    """「速度（m/s）」, 「纯数」: for diagnostics."""
    if dim is None or dim == ZERO:
        return "纯数"
    form = form or si_form(dim) or "·".join(f"{b}^{p}" for b, p in zip(BASE, dim) if p)
    name = DIM_ZH.get(dim)
    return f"{name}（{form}）" if name else f"单位 {form} 的量"


def display_unit(dim: Dim | None, prefer: list[Unit]) -> Unit | None:
    """The unit a value of dimension ``dim`` is shown in: the first unit of ``prefer`` with that dimension
    (a check's unit, then the units the block writes, in line order), else the coherent SI unit. None for
    a pure number."""
    if dim is None or dim == ZERO:
        return None
    for u in prefer:
        if u is not None and u.dim == dim:
            return u
    out = si_unit(dim)
    if out is None:
        raise KernelError(f"结果的量纲（{describe(dim)}）不是整数次幂，没有可以写出的单位")
    return out


def add(a: Dim, b: Dim, k=1) -> Dim:
    return tuple(x + k * y for x, y in zip(a, b))


def times(a: Dim, k) -> Dim:
    return tuple(x * k for x in a)


# ---------------------------------------------------------------- markers and split

MARK = tuple(sp.Symbol(f"⟦{b}⟧", positive=True) for b in BASE)
UMARK = tuple(sp.Symbol(f"⟦{b}'⟧", positive=True) for b in BASE)
_INDEX = {s: (i, True) for i, s in enumerate(MARK)} | {s: (i, False) for i, s in enumerate(UMARK)}
ALL_MARKS = frozenset(_INDEX)
_KEEP_DIM = (sp.Abs, sp.floor, sp.ceiling)


def marked(dim: Dim, family=MARK) -> sp.Expr:
    out = sp.Integer(1)
    for m, p in zip(family, dim):
        if p:
            out *= m ** p
    return out


def quantity(value, unit: Unit | None, family=MARK) -> sp.Expr:
    """A value written in ``unit`` → SI magnitude × markers."""
    if unit is None:
        return value
    return value * unit.scale * marked(unit.dim, family)


def has_marks(e) -> bool:
    return isinstance(e, sp.Basic) and bool(e.free_symbols & ALL_MARKS)


def authored(e) -> bool:
    return isinstance(e, sp.Basic) and any(s in _INDEX and _INDEX[s][1] for s in e.free_symbols)


class DimError(Exception):
    """An inconsistent expression. ``kind``: conflict (two written dimensions disagree) or mixed (a pure
    number, or a dimension only an unknown brings, against a written one)."""

    def __init__(self, kind: str, msg: str):
        super().__init__(msg)
        self.kind = kind
        self.msg = msg


@dataclass(frozen=True)
class Split:
    mag: sp.Expr
    dim: Dim


def split(e) -> Split:
    """Magnitude (markers → 1, coherent SI) and dimension of a marked expression; ``DimError`` when a sum,
    a relation, a function argument or an exponent is inconsistent."""
    if not isinstance(e, sp.Basic) or not has_marks(e):
        return Split(e, ZERO)
    return Split(*_walk(e, 0))


def _walk(e, depth: int):
    if depth > 60:
        raise DimError("mixed", "式子嵌套太深")
    if e in _INDEX:
        i, _ = _INDEX[e]
        d = [sp.Integer(0)] * 6
        d[i] = sp.Integer(1)
        return sp.Integer(1), tuple(d)
    if not has_marks(e):
        return e, ZERO
    if isinstance(e, sp.Mul):
        mag, dim = sp.Integer(1), ZERO
        for a in e.args:
            m, d = _walk(a, depth + 1)
            mag, dim = mag * m, add(dim, d)
        return mag, dim
    if isinstance(e, sp.Pow):
        b, x = e.args
        bm, bd = _walk(b, depth + 1)
        xm, xd = _walk(x, depth + 1)
        if xd != ZERO:
            raise DimError("conflict" if authored(x) else "mixed", f"指数里不能有单位（{describe(xd)}）")
        if bd == ZERO:
            return bm ** xm, ZERO
        if not xm.is_Rational:
            raise DimError("conflict" if authored(b) else "mixed", "带单位的量只能做固定的整数或分数次幂")
        return bm ** xm, times(bd, xm)
    if isinstance(e, sp.Add):
        terms = []
        for a in e.args:
            m, d = _walk(a, depth + 1)
            if m == 0:
                continue
            terms.append((m, d, authored(a)))
        dims = {d for _, d, _ in terms}
        if len(dims) > 1:
            written = {d for _, d, w in terms if w}
            kind = "conflict" if len(written) > 1 else "mixed"
            shown = sorted(dims, key=lambda d: (d == ZERO, str(d)))
            raise DimError(kind, "把" + "和".join(describe(d) for d in shown[:3]) + "相加")
        return sp.Add(*(m for m, _, _ in terms)), (dims.pop() if dims else ZERO)
    if isinstance(e, sp.Function):
        if isinstance(e, _KEEP_DIM) and len(e.args) == 1:
            m, d = _walk(e.args[0], depth + 1)
            return e.func(m), d
        mags = []
        for a in e.args:
            m, d = _walk(a, depth + 1)
            if d != ZERO:
                raise DimError("conflict" if authored(a) else "mixed",
                               f"{type(e).__name__}(…) 里要是纯数，这里是{describe(d)}")
            mags.append(m)
        return e.func(*mags), ZERO
    if isinstance(e, sp.Rel):
        lm, ld = _walk(e.lhs, depth + 1)
        rm, rd = _walk(e.rhs, depth + 1)
        check_same(ld, rd, lm, rm, authored(e.lhs) and authored(e.rhs))
        return e.func(lm, rm, evaluate=False), ZERO
    raise DimError("mixed", f"{type(e).__name__} 里带了单位")


def check_same(ld: Dim, rd: Dim, lm=None, rm=None, written: bool = True) -> None:
    """Two sides of a relation: the same dimension, or one of them exactly 0."""
    if ld == rd or (lm is not None and lm == 0) or (rm is not None and rm == 0):
        return
    kind = "conflict" if written and ld != ZERO and rd != ZERO else "mixed"
    raise DimError(kind, f"两边量纲不一致：左边是{describe(ld)}，右边是{describe(rd)}")


# ---------------------------------------------------------------- the dimension pass of one calc block

_REL_NAMES = ("eq", "lt", "le", "gt", "ge")


def _hint(dim: Dim) -> str:
    return "（纯数要先写成带单位的 let）" if dim == ZERO else ""
_JOIN_NAMES = ("any", "all")


class Dims:
    """Dimensions of a calc block's names, statement by statement. ``st`` is the block's ``calc.Solved``
    (its exact SI values: a quantity is read as value × markers so the parse behaves exactly as the value
    pass); ``self.dims`` / ``self.funcs`` grow as ``calc._solve`` walks the statements."""

    def __init__(self, st):
        self.st = st
        self.dims: dict[str, Dim] = {}  # unknowns, lets, scalar / expr asks
        self.funcs: dict[str, tuple[Dim, Dim]] = {}  # func name -> (dimension of the variable, of the value)
        self.units: dict[str, Unit] = {}  # declared units of vars and lets

    # -- expressions
    def _resolve(self, local: dict):
        st = self.st

        def resolve(name: str):
            if name in local:
                return local[name]
            if name in st.unknowns:
                return st.unknowns[name].sym * marked(self.dims.get(name, ZERO))
            if name in st.consts:
                return st.consts[name] * marked(self.dims.get(name, ZERO))
            if name in st.values:
                val = st.values[name]
                if val.kind in ("scalar", "expr"):
                    return val.v * marked(self.dims.get(name, ZERO))
                return None
            return None

        return resolve

    def _call(self, name: str, args: list):
        st = self.st
        if name in st.funcs and name in self.funcs:
            if len(args) != 1:
                return None
            vd, bd = self.funcs[name]
            a = self._split(args[0])
            if a.dim != vd and a.mag != 0:
                raise KernelError(f"函数 {name} 的自变量是{describe(vd)}，这里给的是{describe(a.dim)}{_hint(a.dim)}")
            return st.funcs[name](a.mag) * marked(bd)
        if name in _REL_NAMES:
            if len(args) != 2:
                return None
            a, b = self._split(args[0]), self._split(args[1])
            self._same(a, b, name)
            return sp.Eq(sp.Integer(0), sp.Integer(0), evaluate=False)
        if name in _JOIN_NAMES:
            return sp.Eq(sp.Integer(0), sp.Integer(0), evaluate=False)
        return None

    def _split(self, e) -> Split:
        if isinstance(e, (sp.Rel, sp.logic.boolalg.Boolean)) and not isinstance(e, sp.Expr):
            return Split(sp.Integer(0), ZERO)
        try:
            return split(e)
        except DimError as err:
            hint = "（纯数要先写成带单位的 let）" if err.kind == "mixed" else ""
            raise KernelError(f"量纲不一致：{err.msg}{hint}") from None

    @staticmethod
    def _same(a: Split, b: Split, what: str) -> None:
        try:
            check_same(a.dim, b.dim, a.mag, b.mag)
        except DimError as err:
            raise KernelError(f"{what}(…) {err.msg}") from None

    def parse(self, text: str, local: dict | None = None):
        from .func_expr import CALC, parse

        try:
            return parse(text, self._resolve(local or {}), dialect=CALC, call=self._call)
        except KernelError as e:  # the value pass took this text: what fails now is a unit in an exponent
            if e.msg.startswith("a variable exponent"):
                raise KernelError("量纲不一致：指数里不能有单位，带单位的量也不能做变指数的底") from None
            raise

    def dim(self, text: str, local: dict | None = None) -> Dim:
        """Dimension of one expression (a relation is checked and has none: ZERO)."""
        out = self.parse(text, local)
        if not isinstance(out, sp.Expr):
            return ZERO
        return self._split(out).dim

    def check_rel(self, text: str, local: dict | None = None) -> None:
        self.parse(text, local)

    def bound(self, name: str) -> dict:
        """The local binding of a bound variable (the k of a sum, the x of deriv): an unknown keeps its
        dimension, any other name is a pure number."""
        name = name.strip()
        st = self.st
        if name in st.unknowns:
            return {name: st.unknowns[name].sym * marked(self.dims.get(name, ZERO))}
        return {name: sp.Symbol(name, real=True)}

    def bound_dim(self, name: str) -> Dim:
        return self.dims.get(name.strip(), ZERO) if name.strip() in self.st.unknowns else ZERO

    def end_dim(self, text: str, local: dict, want: Dim, what: str) -> None:
        t = text.strip().replace(" ", "")
        if t in ("inf", "+inf", "oo", "-inf", "-oo"):
            return
        out = self.parse(text, local)
        s = self._split(out)
        if s.dim != want and s.mag != 0:
            raise KernelError(f"{what}是{describe(s.dim)}，应当是{describe(want)}{_hint(s.dim)}")

    # -- statements
    def declare(self, name: str, unit: Unit | None) -> None:
        self.dims[name] = unit.dim if unit else ZERO
        if unit:
            self.units[name] = unit

    def func(self, name: str, var: str, body: str) -> None:
        vd = self.dims.get(var, ZERO) if var in self.st.unknowns else ZERO
        local = {var: (self.st.unknowns[var].sym if var in self.st.unknowns else sp.Symbol(var, real=True)) * marked(vd)}
        self.funcs[name] = (vd, self.dim(body, local))

    def ask(self, c) -> Dim | tuple | None:
        """Dimension of an ask's value: a Dim (scalar / expr / set of one unknown), a tuple of Dims (a system),
        None for a truth value."""
        fn, a = c.fn, [x for x in c.args]
        st = self.st
        if fn == "value":
            if len(a) == 2:
                vd, bd = self.funcs.get(a[0].strip(), (ZERO, ZERO))
                s = self._split(self.parse(a[1]))
                if s.dim != vd and s.mag != 0:
                    raise KernelError(f"函数 {a[0].strip()} 的自变量是{describe(vd)}，这里给的是{describe(s.dim)}"
                                      f"{_hint(s.dim)}")
                return bd
            out = self.parse(a[0])
            if not isinstance(out, sp.Expr):
                return None
            return self._split(out).dim
        if fn in ("solve", "roots", "interval"):
            if fn == "interval" and len(a) == 1:
                return self.funcs.get(a[0].strip(), (ZERO, ZERO))[0]
            if fn == "roots":
                self.dim(a[0])
            else:
                self.check_rel(a[0])
            xs = [x.strip() for x in a[1:]]
            ds = tuple(self.dims.get(x, ZERO) for x in xs)
            return ds[0] if len(ds) == 1 else ds
        if fn in ("factored", "expand", "simplify"):
            out = self.parse(a[0])
            return self._split(out).dim if isinstance(out, sp.Expr) else None
        if fn in ("sum", "prod"):
            local = self.bound(a[1])
            if self.bound_dim(a[1]) != ZERO:
                raise KernelError(f"{fn}(…) 的求和变量要是纯数")
            body = self.dim(a[0], local)
            for end in (a[2], a[3]):
                self.end_dim(end, local, ZERO, f"{fn}(…) 的上下限")
            if fn == "prod" and body != ZERO:
                raise KernelError("prod(…) 的每一项要是纯数")
            return body
        if fn == "limit":
            local = self.bound(a[1])
            self.end_dim(a[2], local, self.bound_dim(a[1]), "limit(…) 趋向的值")
            return self.dim(a[0], local)
        if fn == "deriv":
            if len(a) == 1:
                vd, bd = self.funcs.get(a[0].strip(), (ZERO, ZERO))
                return add(bd, vd, -1)
            local = self.bound(a[1])
            order = 1
            if len(a) == 3:
                o = st.scalar(a[2])
                order = int(o) if o.is_Integer else 1
            return add(self.dim(a[0], local), self.bound_dim(a[1]), -order)
        if fn == "integral":
            local = self.bound(a[1])
            xd = self.bound_dim(a[1])
            if len(a) == 4:
                for end in (a[2], a[3]):
                    self.end_dim(end, local, xd, "积分的上下限")
            return add(self.dim(a[0], local), xd)
        return None


__all__ = ["UNIT_WORDS", "Unit", "parse_unit", "si_form", "si_unit", "display_unit", "describe", "Dim", "ZERO",
           "MARK", "UMARK", "marked", "quantity", "split", "Split", "DimError", "check_same", "has_marks", "authored",
           "Dims"]
