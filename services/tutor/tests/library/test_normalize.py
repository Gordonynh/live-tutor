"""WP9-E: ``tutor.library.normalize`` (docs/V09-ARCH.md §4.5) against ``fixtures/library/search_vectors.json``.

Spellings of one thing normalise to one text (x² / x^2 / x^{2}, a₁ / a_1 / a_{1}, ≤ / \\leq, full width / half width),
the fast ``normalize`` and the position-keeping ``normalize_map`` agree, and every word of the result maps back to the
original text it came from."""

from __future__ import annotations

import json
import random

import pytest
from tutor.prep.config import repo_root

from tutor.library.normalize import normalize, normalize_map
from tutor.library.search import cut, cut_text

VECTORS = json.loads((repo_root() / "fixtures" / "library" / "search_vectors.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text,expected", VECTORS["norm"])
def test_normal_form(text, expected):
    assert normalize(text) == expected


@pytest.mark.parametrize("group", VECTORS["equiv"], ids=lambda g: g[0])
def test_spellings_are_one_text(group):
    assert len({normalize(x) for x in group}) == 1
    assert len({cut_text(normalize(x)) for x in group}) == 1  # and one set of index tokens


def test_the_three_spellings_the_acceptance_names():
    assert normalize("x²") == normalize("x^2") == normalize("x^{2}") == "x^2"
    assert normalize("a₁") == normalize("a_1") == normalize("a_{1}") == "a_1"
    assert normalize("≤") == normalize("\\le") == normalize("\\leq") == "≤"
    assert normalize("（ｘ＋１）") == normalize("(x+1)")


@pytest.mark.parametrize("text,_", VECTORS["norm"])
def test_map_agrees_and_round_trips(text, _):
    n = normalize_map(text)
    assert n.text == normalize(text)
    assert len(n.starts) == len(n.ends) == len(n.text)
    assert all(0 <= s <= e <= len(text) for s, e in zip(n.starts, n.ends))
    pos = 0
    for word in n.text.split(" "):
        a = n.text.index(word, pos) if word else pos
        pos = a + len(word)
        if not word:
            continue
        s, e = n.span(a, a + len(word))
        assert normalize(text[s:e]).strip() == word, (text, word, text[s:e])


def test_map_of_the_fixture_corpus_round_trips():
    for p, ordn, _qt, _f, _a, text in [(q[0], q[1], q[2], q[3], q[4], q[5]) for q in VECTORS["corpus"]["questions"]]:
        n = normalize_map(text)
        assert n.text == normalize(text)
        for tok, kind in cut(n.text):
            if kind == "gap":
                continue
            i = n.text.find(tok)
            if i < 0:  # a bigram of a run is inside the run
                continue
            s, e = n.span(i, i + len(tok))
            assert normalize(text[s:e]).find(tok) >= 0, (p, ordn, tok, text[s:e])


def test_expansions_and_dropped_characters():
    n = normalize_map("a…b​c")
    assert n.text == "a...bc"
    assert [(n.starts[i], n.ends[i]) for i in (1, 2, 3)] == [(1, 2)] * 3  # the three dots are the one …
    assert n.span(4, 5) == (2, 3) and n.span(5, 6) == (4, 5)  # the zero-width character is simply not there
    assert normalize_map("x\\frac{a}{b}y").text == "xa/by"
    s, e = normalize_map("x\\frac{a}{b}y").span(1, 4)
    assert "x\\frac{a}{b}y"[s:e] == "\\frac{a}{b}"


def test_latex_details():
    assert normalize("\\frac{a+b}{c}") == "(a+b)/c"
    assert normalize("\\sqrt{x+1}") == "√(x+1)"
    assert normalize("x^{n+1}") == "x^(n+1)" == normalize("xⁿ⁺¹")
    assert normalize("\\{1,2\\}") == "{1,2}" == normalize("{1,2}")  # a set keeps its braces
    assert normalize("{a{b}c}") == "{a{b}c}"
    assert normalize("\\Rightarrow") != normalize("\\rightarrow")  # case matters inside a command name
    assert normalize("\\alpha x") == "αx"
    assert normalize("\\sin x") == "sin x"
    assert normalize("\\unknowncmd") == "unknowncmd"
    assert normalize("a\\") == "a" and normalize("\\") == ""  # a dangling backslash does not raise
    assert normalize("x^{") == "x^"
    assert normalize("") == "" and normalize_map("").span(0, 0) == (0, 0)


def test_cut():
    toks = cut("单调递增")
    assert [t for t, _ in toks] == ["单调", "调递", "递增"]
    assert [t for t, _ in cut("圆")] == ["圆"]
    assert [t for t, _ in cut("x^2")] == ["x", "2"]  # ^ and _ do not break a phrase
    assert [t for t, _ in cut("x=2")] == ["x", "qq3d", "2"]  # one punctuation character: its own separator token
    assert [t for t, _ in cut("x = 2")] == ["x", "qq3d", "2"]  # white space around it does not matter
    assert [t for t, _ in cut("1/2")] != [t for t, _ in cut("1=2")]
    assert [t for t, _ in cut("2ax+1")] == ["2ax", "qq2b", "1"]
    assert [t for t, _ in cut("x y")] == ["x", "qqgap", "y"]
    assert [t for t, _ in cut("x^-2")] == ["x", "qqgap", "2"]  # several characters between: the general one
    assert [t for t, _ in cut("求x")] == ["求", "x"]  # adjacent: no gap
    assert [t for t, _ in cut("二面,面角")] == ["二面", "qq2c", "面角"]


def test_random_strings_agree_and_stay_in_range():
    rnd = random.Random(9)
    alphabet = list("ab 12x²₁^_{}\\()[]+-=≤≥…，。（）ＡＢ１２三角形\n\t​") + ["\\frac", "\\left", "\\right", "\\sqrt", "\\alpha",
                                                                             "\\le", "^{", "_{", "}{", "°", "\\circ", "\\text{"]
    for _ in range(400):
        text = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 40)))
        n = normalize_map(text)
        assert n.text == normalize(text), text
        assert n.text == n.text.lower() or "\\" in text
        assert all(0 <= s <= e <= len(text) for s, e in zip(n.starts, n.ends)), text
        if n.text:
            a, b = n.span(0, len(n.text))
            assert 0 <= a <= b <= len(text)
