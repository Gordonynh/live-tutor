"""WP12-4 (docs/V12-ARCH.md §3.3, §3.4, §4, §7): scoring, threshold, ordering, exclusions, the two stages, picks and
what a lesson records. Rows are built in memory (a fake ``ExemplarSource``); one end-to-end case uses
``FolderExemplars`` over packages compiled from the evaluation cases in ``tmp_path``. No model, no database."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from contracts import MaterialDetail

from tutor.prep.exemplars import FolderExemplars, query_features
from tutor.prep.exemplars import eligible as el
from tutor.prep.exemplars import retrieve as rt
from tutor.prep.exemplars.features import Features
from tutor.prep.exemplars.source import ExemplarRow, ExemplarSource, script_sha
from tutor.prep.materials import text_material
from tutor.prep.prompts import MARKERS
from tutor.testing.scenarios_v05 import load_cases

CASES = load_cases()
G02 = CASES["g02"]
CALC_FIG = "fig W calc\n  let a1 = 3\n  ask s = sum(a(k), k, 1, 6)"
SOLID_FIG = "fig F solid3d\n  solid cube ABCD-A1B1C1D1 a=2\n  ask d = dihedral(A, BD, C1)"


def row(lid: str, **kw) -> ExemplarRow:
    base = dict(lesson_id=lid, state="ok", why=None, source="pack", tier="general", kind="calc", kinds=("calc",),
                ops=(), topics=(), chapters=(), methods=(), qtype="other", pkey=f"key-{lid}", problem=f"无关的题目{lid}",
                script_sha=script_sha(G02.script), chars=0, depth=0, uses=0, quality=0.0, pinned=False, toolchain="t")
    base.update(kw)
    return ExemplarRow(**base)


def query(**kw) -> Features:
    base = dict(kind=None, topics=(), chapters=(), methods=(), qtype="other", text="今天天气很好")
    base.update(kw)
    return Features(**base)


class FakeSource:
    """An in-memory ``ExemplarSource``: every row ok, every script G02's unless given."""

    def __init__(self, rows, scripts=None, vets=None):
        self.rows = list(rows)
        self.scripts = scripts or {}
        self.vets = vets or {}

    def candidates(self, tier):
        return sorted((r for r in self.rows if r.ok and (tier is None or r.tier == tier)), key=lambda r: r.lesson_id)

    def script(self, lesson_id):
        if lesson_id not in {r.lesson_id for r in self.rows}:
            raise KeyError(lesson_id)
        return self.scripts.get(lesson_id, G02.script)

    def vet(self, lesson_id):
        self.script(lesson_id)
        return self.vets.get(lesson_id, {})


@pytest.fixture(autouse=True)
def no_text_similarity(monkeypatch):
    """Unless a test sets it, two texts are 0 similar (the problem texts here are placeholders)."""
    sims: dict[tuple[str, str], float] = {}
    real = rt.similarity
    monkeypatch.setattr(rt, "similarity", lambda q, r: sims.get((q.text, r.lesson_id), 0.0))
    return sims, real


def only(terms: dict[str, float]) -> dict[str, float]:
    return {k: v for k, v in terms.items() if v}


# ---------------------------------------------------------------- one case per scoring term


def test_nothing_shared_scores_zero():
    assert only(rt.terms_of(query(), row("l1"))) == {}


def test_term_kind():
    assert only(rt.terms_of(query(kind="calc"), row("l1"))) == {"kind": 4.0}
    assert only(rt.terms_of(query(kind="line1d"), row("l1"))) == {}
    assert only(rt.terms_of(query(kind=None), row("l1", kinds=()))) == {}  # unknown kind: not counted
    assert only(rt.terms_of(query(kind="plot2d"), row("l1", kinds=("calc", "plot2d")))) == {"kind": 4.0}


def test_term_topics():
    q = query(topics=(("math.seq.arith", 0.6), ("math.seq.geom", 0.2)))
    r = row("l1", topics=(("math.seq.arith", 0.4), ("math.seq.geom", 0.5), ("math.trig.identity", 0.9)))
    assert only(rt.terms_of(q, r)) == {"topics": round(3 * (0.4 + 0.2), 4)}


def test_term_chapter():
    assert only(rt.terms_of(query(chapters=("math.seq",)), row("l1", chapters=("math.seq", "math.trig")))) == {
        "chapter": 1.0}


def test_term_methods_capped_at_three():
    q = query(methods=("通项", "错位相减", "裂项", "累加", "换元"))
    assert only(rt.terms_of(q, row("l1", methods=("通项",)))) == {"methods": 2.0}
    assert only(rt.terms_of(q, row("l1", methods=("通项", "裂项")))) == {"methods": 4.0}
    assert only(rt.terms_of(q, row("l1", methods=("通项", "错位相减", "裂项", "累加", "换元")))) == {"methods": 6.0}


def test_term_qtype():
    assert only(rt.terms_of(query(qtype="choice"), row("l1", qtype="choice"))) == {"qtype": 1.0}
    assert only(rt.terms_of(query(qtype="choice"), row("l1", qtype="answer"))) == {}
    assert only(rt.terms_of(query(qtype="other"), row("l1", qtype="other"))) == {}  # unknown type is no type


def test_term_text(no_text_similarity):
    sims, _ = no_text_similarity
    sims[("今天天气很好", "l1")] = 0.61
    assert only(rt.terms_of(query(), row("l1"))) == {"text": 1.22}
    assert rt.terms_of(query(), row("l1"), sim=0.3)["text"] == 0.6


def test_term_text_real_similarity(no_text_similarity):
    _, real = no_text_similarity
    q = query_features(CASES["g01"].problem)
    r = row("g02", problem=G02.problem)
    s = real(q, r)
    assert 0.4 < s < 0.85 and rt.terms_of(q, r, s)["text"] == round(2 * s, 4)


def test_term_pin():
    assert only(rt.terms_of(query(), row("l1", pinned=True))) == {"pin": 2.0}


def test_term_quality():
    assert only(rt.terms_of(query(), row("l1", quality=0.75))) == {"quality": 0.75}
    assert only(rt.terms_of(query(), row("l1", quality=0.5))) == {"quality": 0.5}


def test_score_is_the_sum():
    q = query(kind="calc", chapters=("math.seq",), methods=("通项",), qtype="answer")
    s = rt.score_of(q, row("l1", chapters=("math.seq",), methods=("通项",), qtype="answer", quality=0.25), sim=0.5)
    assert s.score == 4 + 1 + 2 + 1 + 1.0 + 0.25 and dict(s.terms)["text"] == 1.0 and s.sim == 0.5


def test_custom_scorer():
    q = query(kind="calc", chapters=("math.seq",))
    r = row("l1", chapters=("math.seq",))
    assert rt.score_of(q, r, scorer=lambda q, r: 9.5).score == 9.5
    assert rt.default_scorer(q, r) == 5.0


# ---------------------------------------------------------------- threshold and order


def test_threshold_kind_alone_does_not_select():
    q = query(kind="calc", qtype="answer")
    alone = rt.score_of(q, row("l1", qtype="answer", pinned=True))  # 4 + 1 + 2 = 7 ≥ 4, but nothing shared
    assert alone.score >= rt.THRESHOLD and not rt.passes(q, alone)
    plan = rt.first_stage(FakeSource([row("l1", qtype="answer", pinned=True)]), q, pkey="mine")
    assert plan.state == "none" and plan.candidates == () and plan.passed == 0


def test_threshold_needs_four_points():
    q = query(kind="calc", chapters=("math.seq",))
    assert rt.passes(q, rt.score_of(q, row("l1", chapters=("math.seq",))))  # 4 + 1
    q2 = query(chapters=("math.seq",), methods=("通项",))
    low = rt.score_of(q2, row("l1", chapters=("math.seq",), methods=("通项",)))  # 1 + 2 = 3
    assert low.score == 3.0 and not rt.passes(q2, low)
    for shared in (dict(topics=(("math.seq.arith", 1.0),)), dict(methods=("通项",))):
        q3 = query(kind="calc", **shared)
        assert rt.passes(q3, rt.score_of(q3, row("l1", **shared)))


def test_three_level_ordering():
    q = query(kind="calc", chapters=("math.seq",))
    rows = [row("lc", chapters=("math.seq",), uses=0),
            row("lb", chapters=("math.seq",), uses=3),
            row("la", chapters=("math.seq",), uses=3),
            row("ld", chapters=("math.seq",), uses=9, quality=0.5)]
    plan = rt.first_stage(FakeSource(rows), q, pkey="mine")
    # ld scores highest despite its uses; then equal scores by uses (lc 0), then by lesson_id (la before lb)
    assert [s.lesson_id for s in plan.candidates] == ["ld", "lc", "la", "lb"]
    assert rt.rank(reversed(plan.candidates)) == list(plan.candidates)


def test_shortlist_of_four():
    q = query(kind="calc", chapters=("math.seq",))
    rows = [row(f"l{i}", chapters=("math.seq",)) for i in range(7)]
    plan = rt.first_stage(FakeSource(rows), q, pkey="mine")
    assert len(plan.candidates) == 4 and plan.passed == 7 and plan.state == "found"


# ---------------------------------------------------------------- exclusions


def test_excluded_self_same_and_near():
    q = query(kind="calc", chapters=("math.seq",))
    rows = [row("lself", chapters=("math.seq",)), row("lsame", chapters=("math.seq",), pkey="mine"),
            row("lok", chapters=("math.seq",))]
    plan = rt.first_stage(FakeSource(rows), q, pkey="mine", exclude="lself")
    assert [s.lesson_id for s in plan.candidates] == ["lok"]
    assert rt.excluded(q, rows[0], 0.0, pkey="mine", exclude="lself") == "self"
    assert rt.excluded(q, rows[1], 0.0, pkey="mine", exclude=None) == "same"


@pytest.mark.parametrize("sim, kept", [(0.85, False), (0.9, False), (0.84, True), (0.849, True)])
def test_near_duplicate_boundary(no_text_similarity, sim, kept):
    sims, _ = no_text_similarity
    q = query(kind="calc", chapters=("math.seq",))
    sims[(q.text, "lnear")] = sim
    plan = rt.first_stage(FakeSource([row("lnear", chapters=("math.seq",))]), q, pkey="mine")
    assert bool(plan.candidates) is kept
    assert (rt.excluded(q, row("lnear"), sim, pkey="mine", exclude=None) == "near") is not kept


def test_near_min_is_the_library_figure():
    from tutor.library import dedup

    assert rt.NEAR_MIN == dedup.NEAR_MIN


def test_same_problem_key_by_default(no_text_similarity):
    """Without ``pkey`` the problem's own ``problem_key`` (of the query text) is used."""
    from tutor.modelport.replay import problem_key

    q = query_features(G02.problem, json.loads(G02.analyze))
    rows = [row("lsame", kinds=("calc",), topics=q.topics, chapters=q.chapters, pkey=problem_key(G02.problem))]
    assert rt.first_stage(FakeSource(rows), q).candidates == ()
    assert rt.first_stage(FakeSource(rows), q, pkey="other").candidates


# ---------------------------------------------------------------- tiers and the two stages


def test_first_stage_tier_compatibility():
    exact = row("lexact", tier="exact", kinds=("solid3d",), chapters=("math.solid",))
    general = row("lgen", tier="general", kinds=("calc",), chapters=("math.solid",))
    src = FakeSource([exact, general])
    pick = lambda kind: [s.lesson_id for s in rt.first_stage(src, query(kind=kind, chapters=("math.solid",),
                                                                          methods=("建系",)), pkey="k").candidates]
    assert rt.tier_for("solid3d") == "exact" and rt.tier_for("calc") == "general" and rt.tier_for(None) is None
    assert pick("solid3d") == ["lexact"]
    assert pick("calc") == ["lgen"]
    assert rt.first_stage(src, query(chapters=("math.solid",)), pkey="k").state == "none"  # both tiers, < 4 points


def test_empty_source():
    plan = rt.first_stage(FakeSource([]), query(kind="calc"), pkey="k")
    assert plan.state == "empty" and plan.candidates == () and len(plan.index) == 16


def test_second_stage_reranks_by_ops():
    q = query(kind="calc", chapters=("math.seq",))
    a = row("la", chapters=("math.seq",), quality=0.5, ops=("func", "value"))
    b = row("lb", chapters=("math.seq",), ops=("func", "sum", "value"))
    src = FakeSource([a, b])
    plan = rt.first_stage(src, q, pkey="k")
    assert [s.lesson_id for s in plan.candidates] == ["la", "lb"]
    fig = "fig W calc\n  func a(n) = 3*n\n  ask s = sum(a(k), k, 1, 6)\n  ask t = value(a, 2)"
    got = rt.second_stage(src, plan, tier="general", fig_src=fig)
    assert rt.ops_signature(fig) == ("func", "sum", "value")
    assert [s.lesson_id for s in got] == ["lb", "la"]  # Jaccard 1 × 4 outranks 0.5 + 2/3 × 4 − 0.5
    assert dict(got[0].terms)["ops"] == 4.0 and dict(got[1].terms)["ops"] == round(4 * 2 / 3, 4)


def test_second_stage_keeps_tier_and_kinds():
    q = query(chapters=("math.seq",), methods=("通项",))  # kind unknown: both tiers in the first stage
    rows = [row("lexact", tier="exact", kinds=("plot2d",), chapters=("math.seq",), methods=("通项",)),
            row("lline", tier="general", kinds=("line1d",), chapters=("math.seq",), methods=("通项",)),
            row("lcalc", tier="general", kinds=("calc",), chapters=("math.seq",), methods=("通项",))]
    src = FakeSource(rows)
    plan = rt.first_stage(src, q, pkey="k")
    assert plan.state == "none"  # 1 + 2 = 3 points without a kind
    got = rt.second_stage(src, plan, tier="general", fig_src=CALC_FIG)
    assert [s.lesson_id for s in got] == ["lcalc"]  # searched again with the fig's kind: calc, general only
    assert dict(got[0].terms)["kind"] == 4.0


def test_second_stage_after_a_tier_change():
    """The problem looked like solid geometry (exact); fig fell back to the general tier: the shortlist has nothing of
    that tier, so the source is searched again with the real kind and ops."""
    q = query(kind="solid3d", chapters=("math.solid",), methods=("等体积",))
    exact = row("lexact", tier="exact", kinds=("solid3d",), chapters=("math.solid",), methods=("等体积",),
                ops=("dihedral", "solid cube"))
    general = row("lgen", tier="general", kinds=("calc",), chapters=("math.solid",), methods=("等体积",),
                  ops=("sum",))
    src = FakeSource([exact, general])
    plan = rt.first_stage(src, q, pkey="k")
    assert [s.lesson_id for s in plan.candidates] == ["lexact"]
    assert [s.lesson_id for s in rt.second_stage(src, plan, tier="exact", fig_src=SOLID_FIG)] == ["lexact"]
    got = rt.second_stage(src, plan, tier="general", fig_src=CALC_FIG)
    assert [s.lesson_id for s in got] == ["lgen"] and dict(got[0].terms)["ops"] > 0
    assert rt.stanza_pick(src, plan, tier="general", fig_src=CALC_FIG).lesson_id == "lgen"


def test_second_stage_keeps_exclusions():
    q = query(kind="calc", chapters=("math.seq",))
    src = FakeSource([row("lself", chapters=("math.seq",)), row("lsame", chapters=("math.seq",), pkey="k")])
    plan = rt.first_stage(src, q, pkey="k", exclude="lself")
    assert rt.second_stage(src, plan, tier="general", fig_src=CALC_FIG) == []
    assert rt.stanza_pick(src, plan, tier="general", fig_src=CALC_FIG) is None


# ---------------------------------------------------------------- picks


def seq_rows(*ids, **kw):
    return [row(i, chapters=("math.seq",), **kw) for i in ids]


def test_choose_skips_unusable():
    q = query(kind="calc", chapters=("math.seq",))
    one_stanza = "lesson x\n\nfig W calc\n  let a = 1\n\nstanza b1 读题\n> 读。"
    rows = [row("la", chapters=("math.seq",), quality=0.5, script_sha="0" * 16),  # changed since indexed
            row("lb", chapters=("math.seq",), quality=0.5, script_sha=script_sha(one_stanza)),  # < 2 stanzas
            row("lc", chapters=("math.seq",), quality=0.25),  # every stanza unverified
            row("ld", chapters=("math.seq",))]
    src = FakeSource(rows, scripts={"lb": one_stanza}, vets={"lc": {f"b{i}": False for i in range(1, 7)}})
    plan = rt.first_stage(src, q, pkey="k")
    assert [s.lesson_id for s in plan.candidates] == ["la", "lb", "lc", "ld"]
    pick = rt.choose(src, plan.candidates, "stanza")
    assert [p.lesson_id for p in pick] == ["ld"]
    gone = FakeSource(rows[3:])
    assert rt.choose(gone, plan.candidates, "stanza")[0].lesson_id == "ld"  # la–lc KeyError: skipped


def test_stanza_pick_block():
    src = FakeSource(seq_rows("la", problem=G02.problem))
    plan = rt.first_stage(src, query(kind="calc", chapters=("math.seq",)), pkey="k")
    pick = rt.stanza_pick(src, plan, tier="general", fig_src=CALC_FIG)
    assert pick.step == "stanza" and pick.sha == script_sha(G02.script) and pick.chars == pick.cut.chars <= 3000
    text = rt.block([pick])
    assert text.startswith("<exemplars>") and G02.problem in text and "stanza b3 求第六项" in text
    assert not [m for m in MARKERS.values() if m in text]
    assert rt.block([]) == ""


def test_fig_and_outline_picks():
    src = FakeSource(seq_rows("la", "lb", "lc", problem=G02.problem))
    plan = rt.first_stage(src, query(kind="calc", chapters=("math.seq",)), pkey="k")
    fig = rt.fig_pick(src, plan)
    assert fig.step == "fig" and fig.lesson_id == "la" and fig.chars <= 1200
    outline = rt.outline_picks(src, plan)
    assert [p.lesson_id for p in outline] == ["la", "lb"] and sum(p.chars for p in outline) <= 600
    assert '<exemplar n="2">' in rt.block(outline)


# ---------------------------------------------------------------- what the lesson records


def test_record_and_key_basis():
    rows = seq_rows("la", "lb", problem=G02.problem)
    rows[0] = replace(rows[0], depth=1)
    src = FakeSource(rows)
    plan = rt.first_stage(src, query(kind="calc", chapters=("math.seq",)), pkey="k")
    stanza = rt.stanza_pick(src, plan, tier="general", fig_src=CALC_FIG)
    fig = rt.fig_pick(src, plan)
    rec = rt.record(plan, [stanza, fig], mode="all")
    assert rec["state"] == "used" and rec["mode"] == "all" and rec["retriever"] == "r1" and rec["cut"] == "c1"
    assert rec["prompt"] == "exemplar@v1" and rec["candidates"] == 2 and rec["index"] == plan.index
    assert rec["depth"] == 2  # 1 + the deepest exemplar used (la: depth 1)
    assert rec["picks"]["stanza"] == [{"id": stanza.lesson_id, "sha": stanza.sha, "score": stanza.score,
                                       "chars": stanza.chars}]
    assert rec["picks"]["outline"] == [] and len(rec["picks"]["fig"]) == 1
    dumped = json.dumps(rec, ensure_ascii=False)
    assert G02.problem[:10] not in dumped and "stanza b1" not in dumped  # ids and numbers only
    key = rt.key_basis([stanza, fig])
    assert key["prompt"] == "exemplar@v1" and key["cut"] == "c1" and len(key["digest"]) == 16
    assert key["picks"] == [["fig", fig.lesson_id, fig.sha], ["stanza", stanza.lesson_id, stanza.sha]]
    assert rt.key_basis([]) is None


def test_record_states():
    none = rt.first_stage(FakeSource(seq_rows("la")), query(kind="calc"), pkey="k")
    assert rt.record(none, [], mode="stanza")["state"] == "none"
    empty = rt.first_stage(FakeSource([]), query(kind="calc"), pkey="k")
    rec = rt.record(empty, [], mode="stanza")
    assert rec["state"] == "empty" and rec["depth"] == 0 and rec["picks"] == {"fig": [], "outline": [], "stanza": []}


def test_prompt_digest():
    import hashlib

    from tutor.prep.prompts import HERE

    assert rt.prompt_digest() == hashlib.sha256((HERE / "exemplar.v1.md").read_bytes()).hexdigest()[:16]


def test_deterministic():
    rows = seq_rows("la", "lb", "lc", problem=G02.problem)
    q = query(kind="calc", chapters=("math.seq",))
    one = rt.first_stage(FakeSource(rows), q, pkey="k")
    two = rt.first_stage(FakeSource(list(reversed(rows))), q, pkey="k")
    assert one == two
    assert rt.stanza_pick(FakeSource(rows), one, tier="general", fig_src=CALC_FIG) == \
        rt.stanza_pick(FakeSource(rows), two, tier="general", fig_src=CALC_FIG)


def test_fake_source_is_a_source():
    assert isinstance(FakeSource([]), ExemplarSource)


# ---------------------------------------------------------------- end to end over a folder of packages


META = {"model": "conn-0aaad4c2:claude-sonnet-5-5",
        "prompts": {"fig": "fig@v7", "scheme": "scheme@v9", "stanza": "stanza@v8", "qa": "qa@v6"},
        "tier": "general", "fallback_from": None, "vet": {"ok": 4, "open": 0}, "dual": "agree",
        "teaching": {"cross_repeat": 0}, "engine": "harness"}


def write_pack(root, lid, cid, tc):
    case = CASES[cid]
    bundle = text_material(case.problem)
    lesson = tc.compile(case.script, {"D1": bundle}, problem_text=bundle.material.text, strict=True).lesson
    folder = root / lid
    folder.mkdir()
    for name, text in {"script.bs": case.script, "lesson.json": lesson.model_dump_json(),
                       "meta.json": json.dumps(META), "cache.json": json.dumps({"key": "0" * 64}),
                       "material.json": MaterialDetail(material=bundle.material, index=bundle.index,
                                                       summary=bundle.summary).model_dump_json(),
                       "card.json": case.analyze}.items():
        (folder / name).write_text(text, encoding="utf-8")


def test_folder_end_to_end(tmp_path, no_text_similarity, monkeypatch):
    """§10.2: g01 finds its sibling g02, g05 finds g04; the stanza block is cut and rendered marker-free."""
    _, real = no_text_similarity
    monkeypatch.setattr(rt, "similarity", real)
    tc = el.default_toolchain()
    for lid, cid in (("lg02", "g02"), ("lg04", "g04")):
        write_pack(tmp_path, lid, cid, tc)
    src = FolderExemplars(tmp_path, recompile=False)
    assert [r.lesson_id for r in src.candidates(None)] == ["lg02", "lg04"]
    for cid, want in (("g01", "lg02"), ("g05", "lg04")):
        case = CASES[cid]
        q = query_features(case.problem, json.loads(case.analyze))
        plan = rt.first_stage(src, q)
        assert plan.state == "found" and plan.candidates[0].lesson_id == want, cid
        fig_src = case.script.split("\nstanza ", 1)[0]
        pick = rt.stanza_pick(src, plan, tier="general", fig_src=fig_src)
        assert pick.lesson_id == want and pick.chars <= 3000 and len(pick.cut.stanzas) >= 2
        text = rt.block([pick])
        assert not [m for m in MARKERS.values() if m in text]
        assert rt.record(plan, [pick], mode="stanza")["state"] == "used"
    # the same problem as a pack's own is never its exemplar
    same = rt.first_stage(src, query_features(G02.problem, json.loads(G02.analyze)))
    assert "lg02" not in [s.lesson_id for s in same.candidates]
