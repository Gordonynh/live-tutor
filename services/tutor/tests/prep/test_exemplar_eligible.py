"""WP12-2 (docs/V12-ARCH.md §4, §9.3): which lessons may be exemplars, ``ExemplarSource`` and ``FolderExemplars``.

Every reason code has a passing and a failing case. Packages are built in ``tmp_path`` from the evaluation cases
(``fixtures/eval/general``) compiled with the real toolchain; nothing here calls a model, opens a learner's data or
writes outside ``tmp_path``."""

from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from contracts import Lesson, MaterialDetail

from tutor.prep.exemplars import REASONS, ExemplarSource, FolderExemplars, build_row, freshen, toolchain_digest
from tutor.prep.exemplars import eligible as el
from tutor.prep.exemplars.features import without_comments
from tutor.prep.materials import text_material
from tutor.prep.toolchain import ScriptError
from tutor.testing.scenarios_v05 import load_cases

CASES = load_cases()
META = {"model": "conn-0aaad4c2:claude-sonnet-5-5",
        "prompts": {"fig": "fig@v7", "scheme": "scheme@v9", "repair": "repair@v2", "dual": "dual@v1",
                    "stanza": "stanza@v8", "qa": "qa@v6", "analyze": "analyze@v1"},
        "tier": "general", "fallback_from": None, "vet": {"ok": 4, "open": 0, "cut": 0, "timeout": 0}, "dual": "agree",
        "attempts": {"fig": 1, "scheme": 1, "stanza": 6, "qa": 1}, "teaching": {"cross_repeat": 0, "cross_repeat_at": []},
        "engine": "harness",
        "calls": [{"step": "fig", "repair": False}, {"step": "stanza", "unit": "b1", "repair": False}],
        "harness": {"review": {"asked": 5, "ok": 5, "flagged": 0}}}


@pytest.fixture(scope="module")
def compiled():
    """case id → (script, material bundle, compiled lesson), for the cases the packs are made of."""
    tc = el.default_toolchain()
    out = {}
    for cid in ("g02", "g01", "g04"):
        case = CASES[cid]
        bundle = text_material(case.problem)
        c = tc.compile(case.script, {"D1": bundle}, problem_text=bundle.material.text, strict=True)
        out[cid] = (case.script, bundle, c.lesson)
    return out


def write_pack(root: Path, lid: str, cid: str, compiled, *, meta: dict | None = None, lesson: Lesson | None = None,
               script: str | None = None, drop: tuple[str, ...] = (), extra: dict[str, str] | None = None) -> Path:
    src, bundle, compiled_lesson = compiled[cid]
    folder = root / lid
    folder.mkdir(parents=True)
    files = {
        "script.bs": script if script is not None else src,
        "lesson.json": (lesson or compiled_lesson).model_dump_json(),
        "meta.json": json.dumps(meta if meta is not None else META, ensure_ascii=False),
        "cache.json": json.dumps({"key": "0" * 64}),
        "material.json": MaterialDetail(material=bundle.material, index=bundle.index,
                                        summary=bundle.summary).model_dump_json(),
        "card.json": CASES[cid].analyze,
        **(extra or {}),
    }
    for name, text in files.items():
        if name not in drop:
            (folder / name).write_text(text, encoding="utf-8")
    return folder


def why(folder: Path, **kw) -> str | None:
    kw.setdefault("source", "pack")
    return build_row(folder, **kw).why


@pytest.fixture()
def good(tmp_path, compiled) -> Path:
    return write_pack(tmp_path, "lgood", "g02", compiled)


def with_meta(**changes) -> dict:
    return {**json.loads(json.dumps(META)), **changes}


# ---------------------------------------------------------------- one positive case


def test_good_lesson_passes(good):
    row = build_row(good, source="pack")
    assert row.ok and row.why is None and row.state == "ok"
    assert row.tier == "general" and row.kinds == ("calc",) and row.kind == "calc"
    assert row.topics and row.problem.startswith("已知等比数列")
    assert row.depth == 0 and row.uses == 0 and row.quality == 0.75 and not row.pinned
    assert row.toolchain == toolchain_digest() and len(row.script_sha) == 16
    assert row.chars == len("\n".join(without_comments(CASES["g02"].script)))


def test_reason_codes():
    assert REASONS == ("incomplete", "not_model", "source", "banned", "fallback", "old_prompts", "vet", "depth",
                       "too_long", "recompile", "stale")


# ---------------------------------------------------------------- incomplete


@pytest.mark.parametrize("name", ["lesson.json", "script.bs", "meta.json", "cache.json"])
def test_incomplete_missing_file(tmp_path, compiled, name):
    # cache.json is required of a question-bank lesson only (a pack from eval_run --keep has none)
    assert why(write_pack(tmp_path, "l1", "g02", compiled, drop=(name,)), source="bank") == "incomplete"
    if name != "cache.json":
        assert why(write_pack(tmp_path, "l2", "g02", compiled, drop=(name,))) == "incomplete"


def test_incomplete_job_or_cut_short(tmp_path, compiled):
    assert why(write_pack(tmp_path, "l1", "g02", compiled, extra={"job.json": "{}"})) == "incomplete"
    lesson = compiled["g02"][2].model_copy(update={"warnings": ["prep_tail: 后面的段没写完"]})
    assert why(write_pack(tmp_path, "l2", "g02", compiled, lesson=lesson)) == "incomplete"
    (tmp_path / "l3").mkdir()
    (tmp_path / "l3" / "lesson.json").write_text("{not json", encoding="utf-8")
    assert why(tmp_path / "l3") == "incomplete"


def test_complete_passes(good):
    assert el.check_complete(el.read_package(good)) is None


def test_pack_needs_no_cache_json(tmp_path, compiled):
    # eval_run --keep prepares through prepare(), not the runner: its packs never have cache.json (V12-EXP R0)
    pkg = el.read_package(write_pack(tmp_path, "l1", "g02", compiled, drop=("cache.json",)))
    assert el.check_complete(pkg, "pack") is None
    assert el.check_complete(pkg, "bank") == "incomplete"
    assert el.check_complete(pkg) == "incomplete"


# ---------------------------------------------------------------- not_model


@pytest.mark.parametrize("label", ["replay", "replay+conn-1:claude-sonnet-5-5", "conn-1:scripted", "mock", "", None])
def test_not_model(tmp_path, compiled, label):
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(model=label))) == "not_model"


def test_real_model_passes():
    assert el.check_model({"model": "conn-0aaad4c2:claude-sonnet-5-5"}) is None
    assert el.check_model({"model": "conn-5d36795a:claude-opus-5-5"}) is None


# ---------------------------------------------------------------- source


@pytest.mark.parametrize("source", ["chat", "photo", "upload", None])
def test_source_refused(good, source):
    assert why(good, source=source) == "source"


@pytest.mark.parametrize("source", ["bank", "pack"])
def test_source_accepted(good, source):
    assert why(good, source=source) is None


# ---------------------------------------------------------------- banned


def test_banned(good):
    assert why(good, mark="ban") == "banned"
    row = build_row(good, source="pack", mark="pin")
    assert row.ok and row.pinned
    assert why(good, mark=None) is None


# ---------------------------------------------------------------- fallback


def test_fallback_from(tmp_path, compiled):
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(fallback_from="exact"))) == "fallback"


@pytest.mark.parametrize("warning", ["fig_fallback: 模板图修复 3 次仍未通过编译，改用通用讲法", "vet_cut: 已截掉 1 段"])
def test_fallback_warnings(tmp_path, compiled, warning):
    lesson = compiled["g02"][2].model_copy(update={"warnings": [warning]})
    assert why(write_pack(tmp_path, "l1", "g02", compiled, lesson=lesson)) == "fallback"


def test_fallback_tier_missing(tmp_path, compiled):
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(tier="mixed"))) == "fallback"


def test_clean_tier_passes(good):
    assert el.check_tier(el.read_package(good)) is None


# ---------------------------------------------------------------- old_prompts


@pytest.mark.parametrize("prompts, expect", [
    ({"fig": "fig@v5", "stanza": "stanza@v6"}, None),
    ({"fig": "fig@v7", "stanza": "stanza@v8", "qa": "qa@v6"}, None),
    ({"fig": "fig@v5", "scheme": "scheme@v7", "script": "script@v7"}, None),
    ({"fig": "fig@v4", "stanza": "stanza@v6"}, "old_prompts"),
    ({"fig": "fig@v5", "stanza": "stanza@v5"}, "old_prompts"),
    ({"stanza": "stanza@v8"}, "old_prompts"),
    ({"fig": "fig@v5", "script": "script@v6"}, "old_prompts"),
    ({}, "old_prompts"),
])
def test_old_prompts(prompts, expect):
    assert el.check_prompts({"prompts": prompts}) == expect


def test_old_prompts_in_package(tmp_path, compiled):
    meta = with_meta(prompts={"fig": "fig@v2", "scheme": "scheme@v1", "dual": "dual@v1", "script": "script@v2"})
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=meta)) == "old_prompts"


# ---------------------------------------------------------------- vet


def marked(lesson: Lesson, n_open: int, n_ok: int) -> Lesson:
    """``lesson`` with the first ``n_open`` ops marked open and the next ``n_ok`` ok (the rest unmarked)."""
    lesson = lesson.model_copy(deep=True)
    ops = [op for st in lesson.stanzas for u in st.utts for op in u.ops]
    assert len(ops) >= n_open + n_ok
    for i, op in enumerate(ops):
        op.vet = "open" if i < n_open else "ok" if i < n_open + n_ok else None
        op.vet_why = "text" if i < n_open else None
    return lesson


def test_vet_natural_case(tmp_path, compiled):
    """g01 as the evaluation scripts it: one 未核验 block in nine (11 %)."""
    folder = write_pack(tmp_path, "l1", "g01", compiled)
    assert el.open_share(el.read_package(folder).lesson) == pytest.approx(1 / 9)
    assert why(folder) == "vet"


def test_vet_dual(tmp_path, compiled):
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(dual="differ"))) == "vet"
    assert why(write_pack(tmp_path, "l2", "g02", compiled, meta=with_meta(dual=None))) == "vet"


def test_vet_open_share(tmp_path, compiled):
    lesson = compiled["g02"][2]
    over = write_pack(tmp_path, "l1", "g02", compiled, lesson=marked(lesson, 2, 8))
    assert el.open_share(el.read_package(over).lesson) == pytest.approx(0.2)
    assert why(over) == "vet"
    edge = el.read_package(write_pack(tmp_path, "l2", "g02", compiled, lesson=marked(lesson, 1, 9)))
    assert el.open_share(edge.lesson) == pytest.approx(0.1)
    assert el.check_vet(edge) is None  # exactly 10 % is allowed


def test_vet_only_for_general(tmp_path, compiled):
    pkg = el.read_package(write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(dual=None)))
    assert el.check_vet(pkg) == "vet"
    assert el.check_vet(replace(pkg, meta={**pkg.meta, "tier": "exact"})) is None


def test_stanza_vet(compiled):
    lesson = marked(compiled["g02"][2], 1, 3)
    got = el.stanza_vet(lesson)
    first = next(st.id for st in lesson.stanzas if any(op.vet == "open" for u in st.utts for op in u.ops))
    assert got[first] is False and sum(not v for v in got.values()) == 1
    assert el.stanza_vet(None) == {}


# ---------------------------------------------------------------- depth


def test_depth(tmp_path, compiled):
    used = {"state": "used", "depth": 2, "picks": {"stanza": [{"id": "lx", "sha": "0" * 16}], "fig": [], "outline": []}}
    deep = write_pack(tmp_path, "l1", "g02", compiled, meta=with_meta(exemplars=used))
    assert why(deep) == "depth"
    assert why(deep, mark="pin") is None  # a pinned lesson counts 0
    assert build_row(deep, source="pack", mark="pin").depth == 0
    one = write_pack(tmp_path, "l2", "g02", compiled, meta=with_meta(exemplars={**used, "depth": 1}))
    assert why(one) is None and build_row(one, source="pack").depth == 1
    assert why(one, depth=2) == "depth"  # the caller's depth over the whole index wins


def test_depth_of():
    used = {"state": "used", "picks": {"stanza": [{"id": "a"}], "fig": [{"id": "b"}], "outline": []}}
    assert el.depth_of({}) == 0
    assert el.depth_of({"exemplars": {"state": "none"}}) == 0
    assert el.depth_of({"exemplars": used}) == 1
    assert el.depth_of({"exemplars": used}, lookup={"a": 0, "b": 1}.get) == 2
    assert el.depth_of({"exemplars": {**used, "depth": 1}}, lookup=lambda i: 5) == 1
    assert el.depth_of({"exemplars": used}, pinned=True) == 0
    assert el.pick_ids({"exemplars": used}) == ["b", "a"]


# ---------------------------------------------------------------- too_long


def test_kept_stanzas(compiled):
    script = compiled["g02"][0]
    problem = CASES["g02"].problem
    n = sum(1 for s in el.parse_script(script).sections if s.kind == "stanza")
    assert el.kept_stanzas(script, problem) == n  # a short general lesson fits whole
    assert el.kept_stanzas(script, problem, budget=len(el.parse_script(script).front)) == 0
    ids = [s.id for s in el.parse_script(script).sections if s.kind == "stanza"]
    assert el.kept_stanzas(script, problem, {i: False for i in ids[1:]}) == 1  # open stanzas are skipped


def test_cut_problem():
    assert el.cut_problem("短题") == "短题"
    assert el.cut_problem("题" * 300) == "题" * 200 + "…"


def test_too_long(tmp_path, compiled):
    script = compiled["g02"][0]
    long_say = "> " + "很长的一句讲解，" * 200
    padded = script.replace("stanza b2 ", long_say + "\n\nstanza b2 ", 1).replace("stanza b3 ", long_say + "\n\nstanza b3 ", 1)
    pkg = el.read_package(write_pack(tmp_path, "l1", "g02", compiled, script=padded))
    assert el.check_fit(pkg, CASES["g02"].problem) == "too_long"
    assert why(tmp_path / "l1") == "too_long"  # fails before the compile is even tried


def test_too_long_when_only_one_stanza_is_clean(tmp_path, compiled):
    lesson = compiled["g02"][2].model_copy(deep=True)
    for st in lesson.stanzas[1:]:
        for u in st.utts:
            for op in u.ops:
                op.vet, op.vet_why = "open", "text"
    pkg = el.read_package(write_pack(tmp_path, "l1", "g02", compiled, lesson=lesson))
    assert el.check_fit(pkg, CASES["g02"].problem) == "too_long"


def test_fit_passes(good):
    assert el.check_fit(el.read_package(good), CASES["g02"].problem) is None


# ---------------------------------------------------------------- recompile and the toolchain digest


def test_recompile_error(tmp_path, compiled):
    script = compiled["g02"][0].replace("check a6 == 96", "check a6 == 97")
    assert script != compiled["g02"][0]
    with pytest.raises(ScriptError):
        el.default_toolchain().compile(script, {"D1": compiled["g02"][1]}, problem_text=CASES["g02"].problem)
    folder = write_pack(tmp_path, "l1", "g02", compiled, script=script)
    assert why(folder) == "recompile"
    assert why(folder, recompile=False) is None  # the caller knows it passed under today's digest


def test_recompile_teaching_problem(tmp_path, compiled):
    """A script that compiles but waves a step through (``[讲法] 跳步``) is not clean."""
    script = compiled["g02"][0]
    assert "\nstanza b5 " in script
    hand_wave = script.replace("\nstanza b5 ", "\n> 列出方程，解得答案。\n\nstanza b5 ", 1)
    pkg = el.read_package(write_pack(tmp_path, "l1", "g02", compiled, script=hand_wave))
    el.default_toolchain().compile(hand_wave, {"D1": compiled["g02"][1]}, problem_text=CASES["g02"].problem)
    assert el.recompile_problems(pkg) >= 1
    assert el.check_recompile(pkg) == "recompile"


def test_recompile_cross_repeat_and_material(tmp_path, compiled):
    meta = with_meta(teaching={"cross_repeat": 1, "cross_repeat_at": [{"stanza": "b4", "first": "b2", "line": 40}]})
    assert why(write_pack(tmp_path, "l1", "g02", compiled, meta=meta)) == "recompile"
    assert why(write_pack(tmp_path, "l2", "g02", compiled, drop=("material.json",))) == "recompile"


def test_recompile_passes(good):
    pkg = el.read_package(good)
    assert el.recompile_problems(pkg) == 0 and el.check_recompile(pkg) is None


def test_recompile_with_injected_toolchain(good):
    class Broken:
        def compile(self, *a, **k):
            raise ScriptError(["第1行 坏了", "第2行 也坏了"])

    assert el.recompile_problems(el.read_package(good), Broken()) == 2
    assert why(good, toolchain=Broken()) == "recompile"


def make_tree(root: Path, body: bytes) -> Path:
    (root / "boardscript").mkdir(parents=True)
    (root / "boardscript" / "a.py").write_bytes(body)
    (root / "boardscript" / "__pycache__").mkdir()
    (root / "boardscript" / "__pycache__" / "a.cpython.pyc").write_bytes(b"noise")
    return root / "boardscript"


def test_toolchain_digest(tmp_path):
    a = make_tree(tmp_path / "a", b"x = 1\n")
    b = make_tree(tmp_path / "b", b"x = 1\n")
    c = make_tree(tmp_path / "c", b"x = 2\n")
    assert el.toolchain_digest((a,)) == el.toolchain_digest((b,))  # same names and bytes, another place
    assert el.toolchain_digest((a,)) != el.toolchain_digest((c,))
    (b / "__pycache__" / "a.cpython.pyc").write_bytes(b"other noise")
    el._digest.cache_clear()
    assert el.toolchain_digest((a,)) == el.toolchain_digest((b,))
    real = toolchain_digest()
    assert len(real) == 16 and real == toolchain_digest()


def test_stale(good):
    row = build_row(good, source="pack")
    assert row.ok
    assert freshen(row) == row  # indexed under today's toolchain
    old = freshen(replace(row, toolchain="0123456789abcdef"))
    assert old.state == "skip" and old.why == "stale"
    assert el.stale("0123456789abcdef") and not el.stale(row.toolchain)
    skipped = replace(row, state="skip", why="vet", toolchain="0123456789abcdef")
    assert freshen(skipped).why == "vet"  # a skipped row keeps its own reason


# ---------------------------------------------------------------- quality


def test_quality():
    assert el.quality(META) == 0.75
    assert el.quality({**META, "calls": [{"repair": True}]}) == 0.25
    assert el.quality({**META, "harness": {"review": {"asked": 5, "flagged": 2}}}) == 0.5
    assert el.quality({"attempts": {"fig": 1, "scheme": 1, "script": 1}}) == 0.5
    assert el.quality({"attempts": {"fig": 2}}) == 0.0


# ---------------------------------------------------------------- the row and the source


def test_row_round_trip(good):
    row = build_row(good, source="bank", question_id=7)
    data = json.loads(json.dumps(row.as_dict(), ensure_ascii=False))
    back = type(row).from_dict(data)
    assert back == row and back.question_id == 7
    assert row.features.ops == row.ops and row.features.tier == "general"


def test_problem_override(good):
    row = build_row(good, source="bank", problem=CASES["g01"].problem)
    assert row.problem.startswith("已知等差数列") and "math.seq.arith" in dict(row.topics)


@pytest.fixture()
def pack(tmp_path, compiled) -> Path:
    root = tmp_path / "pack"
    write_pack(root, "la", "g02", compiled)
    write_pack(root, "lb", "g04", compiled,
               meta=with_meta(exemplars={"state": "used", "depth": 1,
                                         "picks": {"stanza": [{"id": "la", "sha": "x"}], "fig": [], "outline": []}}))
    write_pack(root, "lc", "g01", compiled, meta=with_meta(model="replay"))
    exact = with_meta(tier="exact", dual=None)
    write_pack(root, "lp", "g02", compiled, meta=exact, lesson=compiled["g02"][2].model_copy(update={"tier": "exact"}))
    (root / ".hidden").mkdir()
    (root / "readme.txt").write_text("ignored", encoding="utf-8")
    return root


def test_folder_exemplars(pack):
    src = FolderExemplars(pack)
    assert isinstance(src, ExemplarSource)
    rows = src.rows()
    assert [r.lesson_id for r in rows] == ["la", "lb", "lc", "lp"]
    by = {r.lesson_id: r for r in rows}
    assert by["lc"].why == "not_model" and by["la"].ok and by["lb"].ok and by["lp"].ok
    assert by["la"].uses == 1 and by["lb"].uses == 0
    assert by["la"].depth == 0 and by["lb"].depth == 1
    assert all(r.source == "pack" for r in rows)
    assert [r.lesson_id for r in src.candidates(None)] == ["la", "lb", "lp"]
    assert [r.lesson_id for r in src.candidates("general")] == ["la", "lb"]
    assert [r.lesson_id for r in src.candidates("exact")] == ["lp"]
    assert src.script("la") == CASES["g02"].script
    assert set(src.vet("la").values()) == {True}
    with pytest.raises(KeyError):
        src.script("nope")
    with pytest.raises(KeyError):
        src.vet("lax")


def test_folder_exemplars_deterministic(pack):
    a, b = FolderExemplars(pack), FolderExemplars(pack)
    assert a.rows() == b.rows() and a.candidates(None) == b.candidates(None)
    assert a.rows() == a.rows()
    copy = pack.parent / "copy"
    shutil.copytree(pack, copy)
    assert FolderExemplars(copy).rows() == a.rows()


def test_folder_marks_and_problems(pack):
    src = FolderExemplars(pack, marks={"la": "ban", "lb": "pin"}, problems={"lp": CASES["g01"].problem})
    by = {r.lesson_id: r for r in src.rows()}
    assert by["la"].why == "banned" and by["lb"].pinned and by["lb"].depth == 0
    assert by["lp"].problem.startswith("已知等差数列")


def test_folder_missing_or_empty(tmp_path):
    assert FolderExemplars(tmp_path / "none").candidates(None) == []
    assert FolderExemplars(tmp_path).rows() == []


def test_no_learner_data(pack, monkeypatch):
    """Indexing a pack never opens a database (learner.db, sessions.db or any other)."""
    def refuse(*a, **k):
        raise AssertionError("a database was opened")

    monkeypatch.setattr(sqlite3, "connect", refuse)
    assert len(FolderExemplars(pack).rows()) == 4


def test_scheme_file_used_when_present(tmp_path, compiled):
    """WP12-1's scheme.json: read when there, its words join the methods; absent or broken is no scheme."""
    scheme = json.loads(CASES["g02"].scheme)
    scheme["parts"][1]["brief"] = "用求和公式，不用错位相减"
    with_scheme = write_pack(tmp_path, "l1", "g02", compiled, extra={"scheme.json": json.dumps(scheme, ensure_ascii=False)})
    pkg = el.read_package(with_scheme)
    assert pkg.scheme is not None and [p.id for p in pkg.scheme.parts] == [p["id"] for p in scheme["parts"]]
    row = build_row(with_scheme, source="pack")
    assert row.ok and "错位相减" in row.methods
    broken = write_pack(tmp_path, "l2", "g02", compiled, extra={"scheme.json": "{"})
    assert el.read_package(broken).scheme is None and build_row(broken, source="pack").ok
    assert "错位相减" not in build_row(broken, source="pack").methods
