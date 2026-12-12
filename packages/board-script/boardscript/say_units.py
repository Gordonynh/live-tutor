"""FIX8 #5: the unit word said right after a value slot must be the value's unit.

A calc fact with a unit (``Fact.unit``, e.g. ``s``) is spoken as its bare magnitude (「四」); the script writes the
unit itself (``{=W.t1}秒落回``). If the word after the slot names another unit (``{=W.t1}分钟``), the tutor would
say "four minutes" for a fact of 4 s, so the compiler refuses it.

Self-contained (the board-script package does not depend on the kernel): a small table of the parser's
``UNIT_WORDS`` with their SI scale and dimension, and of the spoken Chinese unit words. Only unambiguous Chinese
words are recognised (时 / 分 / 度 alone are not: 「…时」「…分之一」 are ordinary words); a word that is not in
the table is not checked.
"""

from __future__ import annotations

import re
from fractions import Fraction



def _d(L=0, M=0, T=0, I=0, H=0, N=0):  # noqa: E741
    """A dimension: powers of (L, M, T, I, Θ, N)."""
    return (L, M, T, I, H, N)


_L, _M, _T, _I = _d(L=1), _d(M=1), _d(T=1), _d(I=1)


_ASCII: dict[str, tuple[Fraction, tuple]] = {
    "m": (Fraction(1), _L), "km": (Fraction(1000), _L), "cm": (Fraction(1, 100), _L), "mm": (Fraction(1, 1000), _L),
    "um": (Fraction(1, 10**6), _L), "nm": (Fraction(1, 10**9), _L),
    "kg": (Fraction(1), _M), "g": (Fraction(1, 1000), _M), "mg": (Fraction(1, 10**6), _M),
    "s": (Fraction(1), _T), "ms": (Fraction(1, 1000), _T), "min": (Fraction(60), _T), "h": (Fraction(3600), _T),
    "N": (Fraction(1), _d(1, 1, -2)), "kN": (Fraction(1000), _d(1, 1, -2)),
    "J": (Fraction(1), _d(2, 1, -2)), "kJ": (Fraction(1000), _d(2, 1, -2)), "MJ": (Fraction(10**6), _d(2, 1, -2)),
    "W": (Fraction(1), _d(2, 1, -3)), "kW": (Fraction(1000), _d(2, 1, -3)),
    "Pa": (Fraction(1), _d(-1, 1, -2)), "kPa": (Fraction(1000), _d(-1, 1, -2)), "MPa": (Fraction(10**6), _d(-1, 1, -2)),
    "C": (Fraction(1), _d(T=1, I=1)), "V": (Fraction(1), _d(2, 1, -3, -1)), "kV": (Fraction(1000), _d(2, 1, -3, -1)),
    "mV": (Fraction(1, 1000), _d(2, 1, -3, -1)), "A": (Fraction(1), _I), "mA": (Fraction(1, 1000), _I),
    "ohm": (Fraction(1), _d(2, 1, -3, -2)), "Hz": (Fraction(1), _d(T=-1)),
    "K": (Fraction(1), _d(H=1)), "mol": (Fraction(1), _d(N=1)), "L": (Fraction(1, 1000), _d(L=3)),
    "mL": (Fraction(1, 10**6), _d(L=3)),
}

# spoken words → ASCII word (longest first when matching)
_ZH = {
    "千米": "km", "公里": "km", "厘米": "cm", "毫米": "mm", "微米": "um", "纳米": "nm", "米": "m",
    "千克": "kg", "公斤": "kg", "毫克": "mg", "克": "g",
    "毫秒": "ms", "秒钟": "s", "秒": "s", "分钟": "min", "小时": "h",
    "千牛": "kN", "牛顿": "N", "牛": "N", "千焦": "kJ", "焦耳": "J", "焦": "J", "千瓦": "kW", "瓦特": "W", "瓦": "W",
    "千帕": "kPa", "兆帕": "MPa", "帕斯卡": "Pa", "帕": "Pa", "库仑": "C", "千伏": "kV", "毫伏": "mV", "伏特": "V",
    "伏": "V", "毫安": "mA", "安培": "A", "欧姆": "ohm", "赫兹": "Hz", "开尔文": "K", "摩尔": "mol", "毫升": "mL",
    "升": "L",
}
_ZH_KEYS = sorted(_ZH, key=len, reverse=True)
_UNIT_PART = re.compile(r"([A-Za-z]+)(?:\^(-?[1-9][0-9]*))?$")


def _mul(a, b, k):
    return tuple(x + k * y for x, y in zip(a, b))


def unit_value(form: str | None) -> tuple[Fraction, tuple] | None:
    """Normal form (``m/s^2``) → (SI scale, dimension); None when a word is not in the table."""
    if not form:
        return None
    parts = re.split(r"\s*([*/])\s*", form.strip().replace("·", "*"))
    scale, dim, pol = Fraction(1), (0,) * 6, 1
    for i, part in enumerate(parts):
        if i % 2:
            pol = 1 if part == "*" else -1
            continue
        m = _UNIT_PART.match(part)
        if not m or m.group(1) not in _ASCII:
            return None
        k, d = _ASCII[m.group(1)]
        p = pol * int(m.group(2) or 1)
        scale *= k ** p
        dim = _mul(dim, d, p)
    return scale, dim


def _word_at(text: str, i: int) -> tuple[str, int] | None:
    for k in _ZH_KEYS:
        if text.startswith(k, i):
            return k, i + len(k)
    return None


def spoken_unit(text: str) -> tuple[str, tuple[Fraction, tuple]] | None:
    """The unit word(s) at the start of ``text`` (米每秒, 平方米, 米每二次方秒, 米每秒平方, 千米每小时) →
    (the words, (SI scale, dimension)); None when the text does not start with one."""
    i, n = 0, len(text)
    while i < n and text[i] in " 　":
        i += 1
    start = i
    scale, dim = Fraction(1), (0,) * 6
    pol, got = 1, False
    while i < n:
        power, back = 1, i
        for pre, p in (("平方", 2), ("立方", 3), ("二次方", 2)):
            if text.startswith(pre, i):
                power, i = p, i + len(pre)
                break
        w = _word_at(text, i)
        if w is None:
            i = back
            break
        word, i = w
        if text.startswith("平方", i) and pol == -1:  # 米每秒平方
            power, i = 2, i + 2
        k, d = _ASCII[_ZH[word]]
        scale *= k ** (pol * power)
        dim = _mul(dim, d, pol * power)
        got = True
        if text.startswith("每", i) and _word_at(text, i + 1) or text.startswith("每二次方", i) \
                or text.startswith("每平方", i):
            pol, i = -1, i + 1
            continue
        break
    return (text[start:i], (scale, dim)) if got else None


def check_after_slot(unit_form: str | None, after: str) -> str | None:
    """None when fine; else the unit words said after a slot whose fact has ``unit_form``, which disagree with it."""
    want = unit_value(unit_form)
    if want is None:
        return None
    said = spoken_unit(after)
    if said is None:
        return None
    words, got = said
    return None if got == want else words


__all__ = ["unit_value", "spoken_unit", "check_after_slot"]
