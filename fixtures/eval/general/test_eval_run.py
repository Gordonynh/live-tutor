"""WP8-I's tests of ``fixtures/tools/eval_run.py`` (docs/V05-ARCH.md §9.4): the ``--mock`` run of the twelve
evaluation cases through ProviderHub → provider_mock (this is the CI run), the ``--real`` code path pointed at a
settings file that only knows the provider mock (no key, no network), the guards of ``--real`` and the pure
helpers. Nothing here reads the user's settings."""

from __future__ import annotations

import importlib.util
import json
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
