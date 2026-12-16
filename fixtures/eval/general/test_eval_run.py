"""WP8-I's tests of ``fixtures/tools/eval_run.py`` (docs/V05-ARCH.md §9.4): the ``--mock`` run of the twelve
evaluation cases through ProviderHub → provider_mock (this is the CI run), the ``--real`` code path pointed at a
settings file that only knows the provider mock (no key, no network), the guards of ``--real`` and the pure
helpers. Nothing here reads the user's settings."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from contracts import ConnectionIn, RoleAssign, RoleBinding
from tutor.providers import ProviderHub
from tutor.testing.fixtures import mock_server, provider_mock  # noqa: F401
from tutor.testing.provider_mock import KEY
from tutor.testing.scenarios_v05 import from_case, load_cases

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
CASES = load_cases(str(HERE))


def _tool():
    name = "_lt_eval_run"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "fixtures" / "tools" / "eval_run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ER = _tool()


@pytest.fixture(scope="module")
def mock_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("eval") / "mock.json"
    code = ER.main(["--mock", "--json", "--out", str(out)])
    return code, json.loads(out.read_text(encoding="utf-8")), out.read_text(encoding="utf-8")


# ---------------------------------------------------------------- --mock (CI)


@pytest.mark.slow
def test_mock_run_passes_every_case(mock_run):
    code, data, _ = mock_run
    assert code == 0
    assert data["mode"] == "mock" and data["tool"] == "eval_run"
    assert data["roles"]["lesson_writer"]["model"].endswith(f":{ER.MOCK_MODEL}")
    assert data["roles"]["lesson_writer"]["source"] == "settings"
    s = data["summary"]
    assert s["cases"] == 12 and s["ready"] == 12 and s["answer_hit"] == 12 and s["passed"] == 12
    assert s["live_asked"] == 12 and s["live_ok"] == 12
    assert s["unsourced"] == 0 and s["g2_unflagged"] == 0 and s["repairs_per_case"] == 0
    assert s["open_ratio"] is not None and s["open_ratio"] < 0.4  # G4
    assert s["prep_ms_p50"] <= s["prep_ms_p95"] and s["live_first_ms_p50"] <= s["live_first_ms_p95"]


@pytest.mark.slow
def test_mock_run_counts_every_request_through_the_wire(mock_run):
    _, data, _ = mock_run
    for c in data["cases"]:
        # scripted cases pass at the first answer: one request per step, the live turn included
        assert c["calls"] == {"fig": 1, "scheme": 1, "dual": 1, "script": 1, "live": 1}, c["id"]
        assert sum(c["repairs"].values()) == 0 and c["vet_diagnostics"] == 0
        assert set(c["model_ms"]) == set(c["calls"]) and all(v >= 0 for v in c["model_ms"].values())
        assert c["tier"] == "general" and c["dual"] == "agree" and c["vet"]["ok"] > 0
        assert c["live"]["outcome"] == "ok" and c["live"]["sentences"] >= 1 and c["live"]["first_ms"] is not None


@pytest.mark.slow
def test_mock_report_holds_no_problem_question_or_answer_text(mock_run):
    _, _, text = mock_run
    for case in CASES.values():
        for line in case.problem.splitlines():
            if len(line.strip()) >= 6:
                assert line.strip() not in text, case.id
        if case.heard:
            assert case.heard not in text
        for say in [ln[2:].strip() for ln in case.script.splitlines() if ln.startswith("> ")]:
            if len(say) >= 8:
                assert say not in text, case.id
    assert ER.DEFAULT_QUESTION not in text
    assert KEY not in text


def test_mock_gate_fails_a_wrong_answer(monkeypatch):
    """A case whose expected value is not among the facts fails the --mock exit code."""
    real = ER.answer_hit
    monkeypatch.setattr(ER, "answer_hit", lambda expected, kernel: False if expected == "155" else real(expected, kernel))
    assert ER.main(["--mock", "--case", "g01", "--no-live"]) == 1


# ---------------------------------------------------------------- --real, against a settings file of our own


def _settings(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(providers_file=tmp_path / "settings" / "providers.json")


def test_real_path_writes_dated_results(provider_mock, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CI", raising=False)
    settings = _settings(tmp_path)
    hub = ProviderHub(settings.providers_file, env={})
    conn = hub.upsert(None, ConnectionIn(name="m", kind="anthropic", base_url=provider_mock.anthropic_base, api_key=KEY))
    hub.assign([RoleAssign(role=r, binding=RoleBinding(connection=conn.id, model="claude-opus-5-5"))
                for r in ("lesson_writer", "answerer")])
    provider_mock.cfg.reply = from_case(CASES["g02"]).reply
    results = tmp_path / "results"
    assert ER.main(["--real", "--case", "g02"], settings=settings, env={}, results_dir=results) == 0
    path = results / f"eval-{date.today().isoformat()}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mode"] == "real" and data["voice"] is False
    assert [c["id"] for c in data["cases"]] == ["g02"]
    c = data["cases"][0]
    assert c["status"] == "ready" and c["answer_hit"] is True and c["live"]["outcome"] == "ok"
    paths = [e["path"] for e in provider_mock.cfg.log]
    assert paths.count("/anthropic/v1/messages") == 5  # fig, scheme, dual, script, live: no cache
    # a second run the same day does not overwrite the first
    assert ER.main(["--real", "--case", "g02", "--no-live"], settings=settings, env={}, results_dir=results) == 0
    assert (results / f"eval-{date.today().isoformat()}-2.json").is_file()
    assert KEY not in path.read_text(encoding="utf-8")


def test_real_refuses_without_a_lesson_writer(tmp_path, monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(SystemExit) as e:
        ER.main(["--real", "--case", "g01"], settings=_settings(tmp_path), env={}, results_dir=tmp_path)
    assert "lesson_writer" in str(e.value)
    assert not list(tmp_path.glob("eval-*.json"))


def test_real_refuses_in_ci(tmp_path, monkeypatch):
    monkeypatch.setenv("CI", "1")
    assert ER.main(["--real"], settings=_settings(tmp_path), env={}, results_dir=tmp_path) == 2
    assert not list(tmp_path.glob("eval-*.json"))


def test_voice_needs_real():
    with pytest.raises(SystemExit):
        ER.main(["--voice"])


# ---------------------------------------------------------------- helpers


def test_answer_hit_by_value():
    kernel = {"W": {"facts": {"s10": {"exact": "155"}, "p": {"exact": "sqrt(2)/2"}}}}
    assert ER.answer_hit("155", kernel) is True
    assert ER.answer_hit("1/sqrt(2)", kernel) is True
    assert ER.answer_hit("156", kernel) is False
    assert ER.answer_hit("155", {}) is None
    assert ER.answer_hit("155", {"W": {"facts": {}}}) is None


def test_passed_needs_ready_hit_sourced_and_live_ok():
    good = ER.CaseRun("g", "t", status="ready", answer_hit=True)
    assert good.passed
    assert not ER.CaseRun("g", "t", status="failed", answer_hit=True).passed
    assert not ER.CaseRun("g", "t", status="ready", answer_hit=None).passed
    assert not ER.CaseRun("g", "t", status="ready", answer_hit=True, unsourced=1).passed
    bad_live = ER.CaseRun("g", "t", status="ready", answer_hit=True, live=ER.LiveRun(asked=True, outcome="timeout"))
    assert not bad_live.passed


def test_nearest_rank_percentiles():
    assert ER._pct([], 0.5) is None
    assert ER._pct([5.0], 0.95) == 5.0
    vals = [float(v) for v in range(1, 21)]
    assert ER._pct(vals, 0.5) == 10.0 and ER._pct(vals, 0.95) == 19.0


def test_results_path_counts_up(tmp_path):
    d = date(2026, 12, 11)
    assert ER.results_path(d, tmp_path).name == "eval-2026-12-11.json"
    (tmp_path / "eval-2026-12-11.json").write_text("{}")
    assert ER.results_path(d, tmp_path).name == "eval-2026-12-11-2.json"


def test_step_of_by_prompt_name():
    req = SimpleNamespace(role="script", prompt="scheme@v1", system="")
    assert ER._step_of(req) == "scheme"
    assert ER._step_of(SimpleNamespace(role="live", prompt=None, system="")) == "live"


def test_repair_causes_are_summed_per_case_and_engine_and_printed():
    rows = [{"step": "stanza", "unit": "b2", "repair": True, "causes": {"P3": 1, "1:tag_dup": 2}},
            {"step": "stanza", "unit": "b2", "repair": True, "causes": {"P3": 1}},
            {"step": "fig", "unit": None, "repair": False}]
    assert ER.repair_causes(rows) == {"P3": 2, "1:tag_dup": 2} and ER.repair_causes(rows, "fig") == {}
    runs = [ER.CaseRun("g01", "数列", engine="harness", repair_causes={"P3": 2, "1:tag_dup": 2}),
            ER.CaseRun("g02", "数列", engine="harness", repair_causes={"P3": 1}),
            ER.CaseRun("g01", "数列", engine="legacy", repair_causes={"讲法:跳步": 1})]
    data = ER.report(runs, {"mode": "mock", "roles": {}})
    assert data["engines"]["harness"]["repair_causes"] == {"P3": 3, "1:tag_dup": 2}
    assert data["summary"]["repair_causes"] == {"P3": 3, "1:tag_dup": 2, "讲法:跳步": 1}
    assert data["cases"][0]["repair_causes"] == {"P3": 2, "1:tag_dup": 2}
    table = ER.text_table(data)
    assert "[harness] top repair causes: P3×3 1:tag_dup×2" in table and "[legacy] top repair causes: 讲法:跳步×1" in table


def test_fig_attempts_and_cards_per_engine_are_reported():
    """Prep harness phase 2: fig attempts per case (the acceptance number) and step A's cards, per engine."""
    runs = [ER.CaseRun("g01", "数列", engine="harness", calls={"analyze": 1, "fig": 1}, card={"ok": True, "attempts": 1}),
            ER.CaseRun("g02", "数列", engine="harness", calls={"analyze": 2, "fig": 2}, card={"ok": False, "why": "invalid"}),
            ER.CaseRun("g01", "数列", engine="legacy", calls={"fig": 3}),
            ER.CaseRun("g02", "数列", engine="legacy", calls={"fig": 2})]
    data = ER.report(runs, {"mode": "mock", "roles": {}})
    h, lg = data["engines"]["harness"], data["engines"]["legacy"]
    assert (h["fig_attempts_avg"], h["cards"], h["cards_ok"]) == (1.5, 2, 1)
    assert (lg["fig_attempts_avg"], lg["cards"], lg["cards_ok"]) == (2.5, 0, 0)
    table = ER.text_table(data)
    assert "fig attempts/case 1.5  cards 1/2" in table and "fig attempts/case 2.5  cards 0/0" in table
    assert ER._step_of(SimpleNamespace(role="analyze", prompt="analyze@v1", system="")) == "analyze"


def test_review_remarks_and_cross_stanza_repeats_per_engine_are_reported():
    """Prep harness phase 4: step F's remarks by kind and the [讲法] 跨段重复 warnings, per engine and in the summary."""
    runs = [ER.CaseRun("g01", "数列", engine="harness", cross_repeat=1,
                       review={"asked": 6, "ok": 6, "remarks": {"skip": 2, "unclear": 1}}),
            ER.CaseRun("g02", "数列", engine="harness", review={"asked": 5, "ok": 4, "remarks": {"skip": 1}, "why": {"json": 1}}),
            ER.CaseRun("g01", "数列", engine="legacy", cross_repeat=2)]
    data = ER.report(runs, {"mode": "mock", "roles": {}})
    h, lg = data["engines"]["harness"], data["engines"]["legacy"]
    assert (h["reviews_asked"], h["reviews_ok"], h["review_remarks"], h["review_why"]) == (11, 10, {"skip": 3, "unclear": 1},
                                                                                          {"json": 1})
    assert (h["cross_repeat"], lg["cross_repeat"], data["summary"]["cross_repeat"]) == (1, 2, 3)
    assert lg["reviews_asked"] == 0 and lg["review_remarks"] == {}
    table = ER.text_table(data)
    assert "[harness] review remarks 4 (skip×3 unclear×1) from 10/11 reviews (no remarks: json×1)  cross-stanza repeats 1" in table
    assert "[legacy] review remarks 0 (none) from 0/0 reviews  cross-stanza repeats 2" in table
    assert ER._step_of(SimpleNamespace(role="review", prompt="review@v1", system="")) == "review"


# ---------------------------------------------------------------- v1.2 (docs/V12-ARCH.md §10, WP12-0)

UPSTREAM = ("analyze", "fig", "scheme", "dual")


def _run(tmp_path: Path, name: str, *flags: str) -> tuple[int, dict]:
    out = tmp_path / f"{name}.json"
    code = ER.main(["--mock", "--json", "--out", str(out), *flags])
    return code, json.loads(out.read_text(encoding="utf-8"))


@pytest.mark.slow
def test_replay_steps_answer_upstream_from_the_cache_and_ask_the_stanzas_again(tmp_path):
    cache = tmp_path / "answers"
    base = ("--case", "g01", "--case", "g04", "--engine", "harness", "--no-live", "--answer-cache", str(cache))
    code, first = _run(tmp_path, "r0", *base)
    assert code == 0 and first["answer_cache"] == {"replay_steps": "all"}
    assert all(c["cache_hits"] == {} for c in first["cases"])  # an empty cache: every request went out
    code, second = _run(tmp_path, "r1", *base, "--replay-steps", ",".join(UPSTREAM))
    assert code == 0 and second["answer_cache"] == {"replay_steps": sorted(UPSTREAM)}
    assert second["roles"]["lesson_writer"]["model"] == f"{ER.MOCK_CONN_ID}:{ER.MOCK_MODEL}"
    for c in second["cases"]:
        assert c["status"] == "ready" and c["passed"], c["id"]
        for step in UPSTREAM:  # every request of these steps came from the cache: 0 provider calls
            assert c["calls"][step] >= 1 and c["cache_hits"].get(step) == c["calls"][step], (c["id"], step)
            assert sum(c["step_tokens"].get(step, {}).values()) == 0
        assert c["calls"]["stanza"] > 0 and "stanza" not in c["cache_hits"] and "qa" not in c["cache_hits"]
        assert c["unit_first_pass"] == {"units": c["calls"]["stanza"], "first_pass": c["calls"]["stanza"], "rate": 1.0}
    assert second["summary"]["cache_hits"] == {s: sum(c["calls"][s] for c in second["cases"]) for s in UPSTREAM}
    # without --replay-steps every step reads: now the stanzas come from the cache too
    _, third = _run(tmp_path, "r2", *base)
    assert all(c["cache_hits"].get("stanza") == c["calls"]["stanza"] for c in third["cases"])


@pytest.mark.slow
def test_budget_stops_opening_cases_once_reached(tmp_path):
    code, data = _run(tmp_path, "b", "--case", "g01", "--case", "g02", "--case", "g04", "--engine", "harness",
                      "--no-live", "--budget-usd", "0.0001")
    assert code == 0 and [c["id"] for c in data["cases"]] == ["g01"]  # the first case ran to the end
    assert data["cases"][0]["status"] == "ready"
    b = data["budget"]
    assert b["usd"] == 0.0001 and b["spent_usd"] == data["cases"][0]["cost_usd"] > 0
    assert b["skipped"] == [{"case": "g02", "engine": "harness"}, {"case": "g04", "engine": "harness"}]
    _, roomy = _run(tmp_path, "b2", "--case", "g01", "--no-live", "--budget-usd", "50")
    assert [c["id"] for c in roomy["cases"]] == ["g01"] and roomy["budget"]["skipped"] == []
    assert "budget $" in ER.text_table(roomy)


def test_exemplars_none_is_the_control_arm(tmp_path, monkeypatch):
    monkeypatch.delenv(ER.EXEMPLAR_ENV, raising=False)
    seen: list[str | None] = []
    real = ER.run_case

    async def spy(*a, **kw):
        seen.append(os.environ.get(ER.EXEMPLAR_ENV))
        assert kw["arm"].deps == {}
        return await real(*a, **kw)

    monkeypatch.setattr(ER, "run_case", spy)
    code, data = _run(tmp_path, "none", "--case", "g01", "--no-live", "--exemplars", "none")
    assert code == 0 and seen == ["off"] and data["exemplars"] == {"mode": "off", "pack": None}
    assert ER.EXEMPLAR_ENV not in os.environ  # put back after the run
    assert data["cases"][0]["exemplars"] == {} and data["cases"][0]["copy_ratio"] is None


def test_exemplar_folder_needs_the_pipeline_side(tmp_path, capsys):
    from dataclasses import fields

    from tutor.prep.pipeline import PrepDeps

    if "exemplars" in {f.name for f in fields(PrepDeps)}:
        pytest.skip("PrepDeps.exemplars exists (WP12-5): covered by the pipeline's own tests")
    (tmp_path / "pack").mkdir()
    assert ER.main(["--mock", "--case", "g01", "--no-live", "--exemplars", str(tmp_path / "pack")]) == 2
    assert "only --exemplars none works" in capsys.readouterr().err
    assert ER.main(["--mock", "--exemplars", str(tmp_path / "missing")]) == 2


@pytest.mark.parametrize("argv", [
    ["--replay-steps", "fig"],  # needs --answer-cache
    ["--answer-cache", "x", "--replay-steps", "fig,nope"],
    ["--exemplar-steps", "stanza"],  # needs --exemplars DIR
    ["--exemplars", "none", "--exemplar-steps", "all"],
    ["--budget-usd", "-1"],
])
def test_v12_flag_errors(argv):
    with pytest.raises(SystemExit):
        ER.main(["--mock", *argv])


def test_unit_first_pass_and_cache_hits_from_rows():
    rows = [{"step": "fig", "result": "cached"}, {"step": "stanza", "unit": "b1", "repair": False, "result": "ok"},
            {"step": "stanza", "unit": "b2", "repair": False, "result": "ok"},
            {"step": "stanza", "unit": "b2", "repair": True, "result": "ok"},
            {"step": "stanza", "unit": "b3", "repair": False, "result": "cached"},
            {"step": "qa", "unit": None, "repair": True, "result": "ok"}]
    assert ER.unit_first_pass(rows) == {"units": 3, "first_pass": 2, "rate": 0.667}
    assert ER.unit_first_pass([{"step": "fig"}]) is None
    assert ER.cache_hits(rows) == {"fig": 1, "stanza": 1}
    runs = [ER.CaseRun("g01", "数列", unit_first_pass={"units": 3, "first_pass": 2, "rate": 0.667}),
            ER.CaseRun("g02", "数列", unit_first_pass={"units": 5, "first_pass": 5, "rate": 1.0}), ER.CaseRun("g03", "x")]
    assert ER.first_pass_total(runs) == {"units": 8, "first_pass": 7, "rate": 0.875}


def test_copy_ratio_counts_clauses_said_word_for_word():
    p08 = (ROOT / "fixtures" / "scripts" / "p08.bs").read_text(encoding="utf-8")
    p09 = (ROOT / "fixtures" / "scripts" / "p09.bs").read_text(encoding="utf-8")
    clauses = ER.spoken_clauses(p08)
    assert clauses and all(len(c) >= ER.COPY_MIN for c in clauses) and not any("@" in c for c in clauses)
    assert ER.copy_ratio(p08, [p08]) == 1.0
    assert ER.copy_ratio(p08, []) is None
    assert ER.copy_ratio(p08, [p09]) < 0.15
    mine = "> @1首项是二，公差是三，所以第十项是二十九。\n> 这句话例课里没有说过的呀。"
    theirs = "> 首项是二，@2公差是三，所以第十项是二十九！"
    assert ER.copy_ratio(mine, [theirs]) == 0.5  # 「所以第十项是二十九」 copied, 「这句话例课里没有说过的呀」 not
    assert ER.pick_ids({"picks": {"stanza": [{"id": "g02", "score": 3}], "fig": [], "outline": [{"id": "g02"}, {"id": "g05"}]}}) \
        == ["g02", "g05"]


# ---------------------------------------------------------------- exemplar_ab.py


def _ab():
    name = "_lt_exemplar_ab"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "fixtures" / "tools" / "exemplar_ab.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


AB = _ab()


def _case(cid: str, units: int, first: int, stanza_rep: int, *, copy: float | None = None, used: bool = False,
          first_ms: float = 1000.0) -> dict:
    return {"id": cid, "engine": "harness", "status": "ready", "answer_hit": True, "passed": True,
            "unit_first_pass": {"units": units, "first_pass": first, "rate": first / units},
            "repairs": {"stanza": stanza_rep, "qa": 0}, "vet": {"ok": 9, "open": 1}, "teaching_diags": 0,
            "repair_causes": {}, "first_unit_ms": first_ms, "copy_ratio": copy,
            "exemplars": {"state": "used"} if used else {},
            "step_tokens": {"stanza": {"input_tokens": 1000, "output_tokens": 1000, "cache_read_tokens": 0,
                                       "cache_write_tokens": 0}}}


def _file(path: Path, mode: str | None, cases: list[dict]) -> Path:
    data = {"tool": "eval_run", "version": 1, "mode": "real", "cases": cases}
    if mode is not None:
        data["exemplars"] = {"mode": mode, "pack": "lessons" if mode != "off" else None}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_exemplar_ab_constant_effect_has_a_point_interval(tmp_path, capsys):
    ctl = _file(tmp_path / "r0.json", None, [_case("g01", 4, 2, 2), _case("g02", 4, 2, 2)])
    ex = _file(tmp_path / "r1.json", "stanza", [_case("g01", 4, 4, 0, copy=0.05, used=True),
                                                _case("g02", 4, 4, 0, copy=0.1, used=True)])
    out_path = tmp_path / "ab.json"
    assert AB.main([str(ctl), str(ex), "--json", "--out", str(out_path)]) == 0
    out = json.loads(out_path.read_text(encoding="utf-8"))
    assert out["files"] == {"control": ["r0.json"], "exemplar": ["r1.json"]}
    c, e, p = out["arms"]["control"], out["arms"]["exemplar"], out["paired"]
    assert (c["units"], c["first_pass"], c["first_pass_rate"], c["sq_repairs_per_case"]) == (8, 4, 0.5, 2.0)
    assert (e["first_pass_rate"], e["sq_repairs_per_case"], e["covered"], e["copy_ratio_max"]) == (1.0, 0.0, 2, 0.1)
    assert p["cases"] == ["g01", "g02"] and p["first_pass_diff"] == 0.5 and p["first_pass_ci"] == [0.5, 0.5]
    assert p["sq_repairs_diff"] == -2.0 and p["sq_repairs_ci"] == [-2.0, -2.0]
    assert all(g["ok"] is True for g in out["guards"]) and out["verdict"] == "pass"
    assert "verdict: pass" in AB.text_table(out)


def test_exemplar_ab_mixed_effect_interval_and_verdicts():
    ctl = [{"tool": "eval_run", "cases": [_case("g01", 4, 2, 2), _case("g02", 4, 2, 2)]}]
    ex = [{"tool": "eval_run", "exemplars": {"mode": "stanza"},
           "cases": [_case("g01", 4, 2, 2), _case("g02", 4, 4, 0)]}]
    out = AB.compare(ctl, ex)
    p = out["paired"]
    # resampled diffs are 0 (g01 twice), 0.25 or 0.5 (g02 twice), each case drawn with probability 1/2
    assert p["first_pass_diff"] == 0.25 and p["first_pass_ci"] == [0.0, 0.5]
    assert p["sq_repairs_diff"] == -1.0 and p["sq_repairs_ci"] == [-2.0, 0.0]
    assert out["verdict"] == "pass" and AB.compare(ctl, ex) == out  # same files, same interval
    # a small gain is not a pass
    even = [{"tool": "eval_run", "cases": [_case("g01", 20, 10, 10), _case("g02", 20, 10, 10)]}]
    small = [{"tool": "eval_run", "cases": [_case("g01", 20, 11, 9), _case("g02", 20, 10, 10)]}]
    assert AB.compare(even, small)["paired"]["first_pass_diff"] == 0.025
    assert AB.compare(even, small)["verdict"] == "uncertain"
    # a guard that fails makes it harmful, whatever the gain
    copied = [{"tool": "eval_run", "cases": [_case("g01", 4, 4, 0, copy=0.2), _case("g02", 4, 4, 0)]}]
    bad = AB.compare(ctl, copied)
    assert bad["verdict"] == "harmful" and [g["guard"] for g in bad["guards"] if g["ok"] is False] == ["copy_ratio"]
    slow = [{"tool": "eval_run", "cases": [_case("g01", 4, 4, 0, first_ms=3000), _case("g02", 4, 4, 0, first_ms=3000)]}]
    assert [g["guard"] for g in AB.compare(ctl, slow)["guards"] if g["ok"] is False] == ["first_stanza_p50"]


def test_exemplar_ab_pools_rounds_and_reports_unpaired_cases(tmp_path):
    r0 = _file(tmp_path / "r0.json", "off", [_case("g01", 4, 2, 2), _case("g02", 4, 2, 2)])
    r3 = _file(tmp_path / "r3.json", "off", [_case("g01", 4, 4, 0), _case("g02", 4, 4, 0)])
    r1 = _file(tmp_path / "r1.json", "stanza", [_case("g01", 4, 4, 0), _case("g05", 4, 4, 0)])
    out = AB.compare([AB.load(r0), AB.load(r3)], [AB.load(r1)])
    assert out["arms"]["control"]["rounds"] == 2 and out["arms"]["control"]["first_pass_rate"] == 0.75
    assert out["paired"]["cases"] == ["g01"] and out["paired"]["only_control"] == ["g02"]
    assert out["paired"]["only_exemplar"] == ["g05"]
    assert out["paired"]["first_pass_diff"] == 0.25  # g01: 8/8 vs 6/8
    with pytest.raises(SystemExit):
        AB.main([str(r0)])  # one file is not a comparison
    with pytest.raises(SystemExit):
        AB.main([str(r0), str(r3)])  # no exemplar arm
