"""WP12-2 (docs/V12-ARCH.md §2.5, §3.1, §3.2): retrieval features of a new problem and of an exemplar lesson,
``METHOD_WORDS`` and the ``ops`` signature. No model, no database, no learner data."""

from __future__ import annotations

import hashlib
import itertools
import json

import pytest

from tutor.modelport.replay import text_similarity
from tutor.prep.config import repo_root
from tutor.prep.exemplars import METHOD_WORDS, RETRIEVER, lesson_features, ops_signature, query_features
from tutor.prep.exemplars.features import (chapters_of, kind_from_words, method_hits, parse_script, script_kinds,
                                           squash)
from tutor.prep.exemplars.source import script_sha
from tutor.prep.prompts import guess_kind
from tutor.testing.scenarios_v05 import load_cases

ROOT = repo_root()
SCRIPTS = ROOT / "fixtures" / "scripts"
LESSONS = ROOT / "data" / "lessons"
CASES = load_cases()


def card_of(case) -> dict:
    return json.loads(case.analyze)


# ---------------------------------------------------------------- the §2.5 probe


# The leaves the §2.5 probe names (rule_tags of each evaluation problem); g07 and g12 get none, g03 also math.comb.binom.
PROBE_TOPICS = {"g01": "math.seq.arith", "g02": "math.seq.geom", "g04": "math.ineq.quad", "g05": "math.ineq.quad",
                "g06": "math.ineq.abs", "g08": "math.comb.perm", "g09": "math.prob.classical",
                "g10": "math.trig.identity", "g11": "math.trig.sumdiff"}


def test_twelve_cases_present():
    assert sorted(CASES) == [f"g{i:02d}" for i in range(1, 13)]


@pytest.mark.parametrize("cid", sorted(CASES))
def test_topics_match_probe(cid):
    f = query_features(CASES[cid].problem)
    ids = f.topic_ids
    if cid in ("g07", "g12"):
        assert ids == () and f.chapters == ()
    elif cid == "g03":
        assert "math.comb.binom" in ids
    else:
        assert PROBE_TOPICS[cid] in ids
        assert PROBE_TOPICS[cid].rsplit(".", 1)[0] in f.chapters
    assert all(t.startswith("math.") for t in ids)  # no subject: only the strongest leaf's subject is kept
    assert all(0 < w <= 1 for _, w in f.topics)


@pytest.mark.parametrize("cid", sorted(CASES))
def test_kind_without_card_only_on_a_real_keyword(cid):
    problem = CASES[cid].problem
    f = query_features(problem)
    if cid in ("g08", "g10", "g11", "g12"):  # guess_kind falls through to its default solid3d
        assert guess_kind(problem) == "solid3d"
        assert f.kind is None
    else:
        assert f.kind == guess_kind(problem) == "calc"


@pytest.mark.parametrize("cid", sorted(CASES))
def test_kind_from_card(cid):
    card = card_of(CASES[cid])
    assert query_features(CASES[cid].problem, card).kind == card["figure"]
    assert card["figure"] in ("calc", "line1d")


def test_card_figure_general_falls_back_to_words():
    case = CASES["g01"]
    card = {**card_of(case), "figure": "general"}
    assert query_features(case.problem, card).kind == "calc"
    assert query_features(CASES["g10"].problem, {**card_of(CASES["g10"]), "figure": "general"}).kind is None


def test_siblings_are_not_near_duplicates():
    sims = {(a, b): text_similarity(CASES[a].problem, CASES[b].problem) for a, b in itertools.combinations(sorted(CASES), 2)}
    assert max(sims.values()) < 0.85
    assert round(sims[("g04", "g05")], 2) == 0.70 and round(sims[("g01", "g02")], 2) == 0.61


def test_methods_from_card_and_text():
    g08 = query_features(CASES["g08"].problem, card_of(CASES["g08"]))
    assert g08.methods[:2] == ("捆绑法", "排列组合")
    g11 = query_features(CASES["g11"].problem, card_of(CASES["g11"]))
    assert g11.methods == ("同角三角函数", "二倍角公式", "二倍角")  # the card's phrases, then METHOD_WORDS inside them
    assert query_features("用捆绑法和插空法分别计算").methods == ("捆绑法", "插空法")
    assert query_features(CASES["g07"].problem).methods == ()


def test_card_methods_are_normalised():
    card = {"parts": [{"methods": ["  弦 化 切 ", "ＡＢ法", "弦化切"]}], "figure": "calc"}
    assert query_features("求值", card).methods == ("弦化切", "AB法")


def test_qtype_and_text():
    f = query_features(CASES["g01"].problem)
    assert f.qtype == "other" and f.text.startswith("已知等差数列") and "\n" not in f.text
    assert query_features("x" * 4000).text == "x" * 1500
    assert query_features("").kind is None and query_features("").topics == ()


def test_teacher_topic_edits():
    f = query_features(CASES["g01"].problem, added=["math.seq.sum"], removed=["math.seq.general"])
    assert dict(f.topics) == {"math.seq.arith": 0.667, "math.seq.sum": 1.0}


def test_chapters():
    assert chapters_of(["math.seq.arith", "math.seq.geom", "math.trig", "math"]) == ("math.seq", "math.trig")


def test_deterministic():
    for case in CASES.values():
        assert query_features(case.problem, card_of(case)) == query_features(case.problem, card_of(case))


# ---------------------------------------------------------------- METHOD_WORDS


def test_method_words():
    assert 40 <= len(METHOD_WORDS) <= 70
    assert len(set(METHOD_WORDS)) == len(METHOD_WORDS)
    assert all(w == squash(w) and w for w in METHOD_WORDS)
    for w in ("捆绑法", "插空法", "列举", "分类讨论", "配方", "数轴", "穿根", "弦化切", "错位相减", "裂项", "平移", "建系", "向量法",
              "等体积", "展开图", "二项分布", "换元", "判别式"):
        assert w in METHOD_WORDS
    assert method_hits("先 配 方，再用判别式") == ["配方", "判别式"]
    assert RETRIEVER == "r1"


def test_kind_from_words():
    assert kind_from_words("求四棱锥的体积") == "solid3d"
    assert kind_from_words("求 sin2α 的值") is None


# ---------------------------------------------------------------- the lesson side and ops


OPS = {
    "p01": ("cos", "dihedral", "foot", "len", "meet", "perp", "plane", "seg", "solid pyramid", "square"),
    "p02": ("len", "line_plane", "mid", "perp", "plane", "rtri", "seg", "sin", "solid prism"),
    "p03": ("argmax", "argmin", "at", "decr", "deriv", "expr", "factored", "func", "incr", "interval", "localmax",
            "localmin", "max", "min", "neg", "piece", "pos", "root", "span", "val", "value"),
    "p04": ("atoms", "balanced", "coef", "conserved", "equation", "gain", "lcm", "loss", "ox", "oxidant", "oxidized",
            "reduced", "reductant", "rxn", "transfer", "val"),
    "p05": ("autosomal", "cond", "cross", "excluded", "geno", "genotype", "ind", "mode", "prob", "recessive", "share"),
    "p06": ("angle", "hybrid", "lone", "lt", "model", "mol", "need", "nonpolar", "pairs", "polar", "shape", "sigma",
            "valence"),
    "p08": ("func", "gt", "holds", "simplify", "sum", "value", "var"),
    "p09": ("eq", "from", "func", "lt", "pt", "solve", "var"),
}


@pytest.mark.parametrize("name", sorted(OPS))
def test_ops_snapshot_fixtures(name):
    assert ops_signature((SCRIPTS / f"{name}.bs").read_text(encoding="utf-8")) == OPS[name]


# Four real lessons of this machine (data/lessons, read only): (script.bs sha16, kinds, ops). Skipped where the
# package is absent or was re-prepared since.
REAL = {
    "l1603ba0cf9": ("2cd63968b3d32a28", ("calc", "diagram"), ("arrow", "box", "func", "value", "var")),
    "l18300f1dde": ("352e30d84bf9a080", ("calc", "line1d"), ("eq", "from", "func", "gt", "pt", "solve", "var")),
    "ld42825afe3": ("ad53b13ba7fc05e0", ("solid3d",),
                    ("len", "line_line", "parallel", "param", "seg", "solid cube", "square")),
    "le3c927b2a7": ("a9075f3abc64e946", ("plane2d", "solid3d"),
                    ("ang", "angle", "circle", "len", "net", "seg", "slant", "solid cone", "val")),
}


@pytest.mark.parametrize("lid", sorted(REAL))
def test_ops_snapshot_local_lessons(lid):
    path = LESSONS / lid / "script.bs"
    if not path.is_file():
        pytest.skip(f"{lid}: not on this machine")
    script = path.read_text(encoding="utf-8")
    sha, kinds, ops = REAL[lid]
    if script_sha(script) != sha:
        pytest.skip(f"{lid}: re-prepared since the snapshot")
    assert script_kinds(script) == kinds
    assert ops_signature(script) == ops


def test_ops_ignores_checks_own_functions_quotes_and_formulas():
    script = ("lesson x 测试\nuse D1\nfig W calc\n  func f(x) = g(x) + 1\n  ask a = value(f, 2)\n  check a == sqrt(2)\n"
              "fig D diagram\n  box b1 (0,0) (1,1) \"$f(x)$\"\nfig R chem\n  rxn HCl(浓) + MnO2 -> Cl2\n"
              "stanza b1 读题\n> 看题。\n@0 view D1 focus=q1\n")
    assert ops_signature(script) == ("box", "func", "g", "rxn", "value")


def test_parse_script_sections():
    parsed = parse_script((SCRIPTS / "p08.bs").read_text(encoding="utf-8"))
    assert parsed.head["lesson"].startswith("p08") and parsed.head["tier"] == "general"
    assert parsed.figs == (("W", "calc"),)
    assert [s.id for s in parsed.sections if s.kind == "stanza"] == ["b1", "b2", "b3", "b4", "b5", "b6"]
    assert not any(ln.lstrip().startswith("#") for ln in parsed.front.splitlines())
    assert parsed.front.startswith("lesson p08") and "stanza" not in parsed.front


def test_lesson_features():
    case = CASES["g04"]
    script = (SCRIPTS / "p09.bs").read_text(encoding="utf-8")
    scheme = {"aim": "x", "parts": [{"id": "b1", "title": "穿根", "brief": "用数轴看符号", "kind": "idea", "facts": []}]}
    f = lesson_features(case.problem, script, card_of(case), scheme)
    assert f.tier == "general" and f.kinds == ("calc", "line1d") and f.kind == "line1d"
    assert f.ops == OPS["p09"]
    assert f.methods[0] == "因式分解" and "穿根" in f.methods and "数轴" in f.methods
    assert f.pkey and f.topic_ids == ("math.ineq.quad",)
    bare = lesson_features(CASES["g10"].problem, script)  # no card, no keyword: the script's first fig kind
    assert bare.kind == "calc"
    assert lesson_features(case.problem, (SCRIPTS / "p01.bs").read_text(encoding="utf-8")).tier == "exact"


def test_prompts_module_unchanged():
    path = ROOT / "services" / "tutor" / "tutor" / "prep" / "prompts" / "__init__.py"
    assert hashlib.sha256(path.read_bytes()).hexdigest()[:16] == "714c68c6afc39cb7"


def test_import_touches_no_library_package():
    import subprocess
    import sys

    code = ("import sys, tutor.prep.exemplars; "
            "print(any(m == 'tutor.library' or m.startswith('tutor.library.') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), check=True)
    assert out.stdout.strip() == "False"
