from __future__ import annotations

import pytest
import sympy as sp

from contracts import Call
from kernel import reader_zh as rd

a = sp.Symbol("a", positive=True)
S = sp.sympify


@pytest.mark.parametrize("expr, exact, tex, say", [
    # docs/handoff/WP0.md §6 table
    ("-1/2", "-1/2", r"- \dfrac{1}{2}", "负二分之一"),
    ("2*sqrt(6)/3", "2*sqrt(6)/3", r"\dfrac{2 \sqrt{6}}{3}", "三分之二倍根号六"),
    ("sqrt(6)/3", "sqrt(6)/3", r"\dfrac{\sqrt{6}}{3}", "三分之根号六"),
    ("2*sqrt(2)", "2*sqrt(2)", r"2 \sqrt{2}", "二倍根号二"),
    ("sqrt(2)", "sqrt(2)", r"\sqrt{2}", "根号二"),
    ("2", "2", "2", "二"),
    ("2*pi/3", "2*pi/3", r"\dfrac{2 \pi}{3}", "三分之二派"),
    ("asin(sqrt(6)/3)", "asin(sqrt(6)/3)", r"\arcsin{\left(\dfrac{\sqrt{6}}{3} \right)}", "反正弦三分之根号六"),
    # more
    ("pi/3", "pi/3", r"\dfrac{\pi}{3}", "三分之派"),
    ("-sqrt(3)/3", "-sqrt(3)/3", r"- \dfrac{\sqrt{3}}{3}", "负三分之根号三"),
    ("(1+sqrt(5))/2", "1/2 + sqrt(5)/2", r"\dfrac{1 + \sqrt{5}}{2}", "二分之一加根号五"),
    ("sqrt(5)-1", "-1 + sqrt(5)", r"-1 + \sqrt{5}", "根号五减一"),
    ("acos(-1/3)", "acos(-1/3)", r"\arccos{\left(- \dfrac{1}{3} \right)}", "反余弦负三分之一"),
    ("3/2", "3/2", r"\dfrac{3}{2}", "二分之三"),
])
def test_values(expr, exact, tex, say):
    e = S(expr)
    assert str(e) == exact
    assert rd.latex(e) == tex
    assert rd.spoken(e) == say


@pytest.mark.parametrize("e, say", [
    (sp.sqrt(3) * a, "根号三 a"),
    (a**3, "a 的立方"),
    (a / 2, "二分之 a"),
    (sp.sqrt(2) * a / 2, "二分之根号二 a"),
    (2 * a, "二 a"),
    (sp.sqrt(a**2 + 4), "根号下 a 的平方加四"),
    (2 * a * sp.sqrt(a**2 + 1), "二 a 根号下 a 的平方加一"),
    (sp.sqrt(3) * a**2 * sp.Symbol("h", positive=True) / 12, "十二分之根号三 a 的平方 h"),
    (3 * a * sp.Symbol("h", positive=True), "三 a h"),
])
def test_parametric(e, say):
    assert rd.spoken(e) == say


@pytest.mark.parametrize("n, say", [
    (0, "零"), (7, "七"), (10, "十"), (12, "十二"), (20, "二十"), (105, "一百零五"), (110, "一百一十"),
    (120, "一百二十"), (1001, "一千零一"), (10000, "一万"), (10010, "一万零一十"), (-3, "负三"),
    (100000000, "一亿"),
])
def test_integers(n, say):
    assert rd.zh_int(n) == say


def test_degrees():
    d = rd.degree_form(2 * sp.pi / 3, 120.0)
    assert d == {"exact": "120", "latex": r"120^\circ", "spoken": "一百二十度", "float": 120.0}
    d = rd.degree_form(sp.asin(sp.sqrt(6) / 3), 54.735610317)
    assert (d["latex"], d["spoken"]) == (r"\approx 54.7^\circ", "约五十四点七度")
    d = rd.degree_form(sp.pi / 8, 22.5)
    assert (d["exact"], d["latex"], d["spoken"]) == ("45/2", r"22.5^\circ", "二十二点五度")
    d = rd.degree_form(sp.pi / 2, 90.0)
    assert d["spoken"] == "九十度"


def test_unreadable_raises():
    with pytest.raises(rd.ReaderError):
        rd.spoken(sp.exp(sp.Symbol("x")))


def P(*pts):
    return Call(fn="plane", args=list(pts))


@pytest.mark.parametrize("rel, say, board", [
    (Call(fn="perp", args=["BD", P("P", "A", "C")]), "BD 垂直于平面 PAC", r"$BD\perp$ 平面 $PAC$"),
    (Call(fn="perp", args=["DE", "PC"]), "DE 垂直于 PC", r"$DE\perp PC$"),
    (Call(fn="perp", args=["BB1", "AM"]), "BB1 垂直于 AM", r"$BB_1\perp AM$"),
    (Call(fn="perp", args=["AM", P("B", "C", "C1", "B1")]), "AM 垂直于平面 BCC1B1", r"$AM\perp$ 平面 $BCC_1B_1$"),
    (Call(fn="perp", args=[P("P", "A", "B"), P("P", "C", "D")]), "平面 PAB 垂直于平面 PCD",
     r"平面 $PAB\perp$ 平面 $PCD$"),
    (Call(fn="parallel", args=["MN", P("P", "A", "B")]), "MN 平行于平面 PAB", r"$MN\parallel$ 平面 $PAB$"),
    (Call(fn="parallel", args=["AB", "CD"]), "AB 平行于 CD", r"$AB\parallel CD$"),
    (Call(fn="eq", args=["AB", "AC"]), "AB 等于 AC", "$AB=AC$"),
    (Call(fn="coplanar", args=["A", "B", "C1", "D1"]), "A、B、C1、D1 四点共面", "$A$，$B$，$C_1$，$D_1$ 四点共面"),
])
def test_relations(rel, say, board):
    assert rd.relation_reading(rel) == (say, board)


def test_no_cjk_inside_math():
    import re

    for rel in (Call(fn="perp", args=["BD", P("P", "A", "C")]), Call(fn="coplanar", args=["A", "B", "C", "D"])):
        board = rd.relation_reading(rel)[1]
        for math in re.findall(r"\$([^$]*)\$", board):
            assert not re.search(r"[一-鿿]", math)
