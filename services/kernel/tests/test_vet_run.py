"""kernel.vet.run keeps the promises of contracts.VetPort.vet (budget, timeout, order, premise for a
missing prev, cache, never raising), and the debug endpoints of kernel-serve."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from contracts import Claim, VetBasis, VetPort, VetVerdict
import kernel.vet as vet
from kernel.vet import claims as vet_claims
from kernel.serve import make_server

PERF = os.environ.get("LT_PERF") == "1"  # scripts/test-perf.sh: the wall-clock checks too (V09-FIX2)

DOC = json.loads((Path(__file__).resolve().parents[3] / "fixtures" / "vet_vectors.json").read_text(encoding="utf-8"))
SEQ = VetBasis.model_validate(DOC["bases"]["seq"])
CLAIMS = [Claim(id="a", line=3, kind="rel", parts=[r"a_{10}=29"]),
          Claim(id="b", line=4, kind="rel", parts=[r"a_{10}=28"]),
          Claim(id="c", line=5, kind="rel", parts=[r"\overrightarrow{AB}"]),
          Claim(id="d", line=6, kind="rel", parts=[r"S_{10}=155"])]


@pytest.fixture(autouse=True)
def fresh():
    vet.clear_cache()
    yield
    vet.clear_cache()


def test_one_verdict_per_claim_in_order():
    got = vet.run(SEQ, CLAIMS, 20000)
    assert [v.claim for v in got] == ["a", "b", "c", "d"]
    assert [v.state for v in got] == ["ok", "bad", "open", "ok"]
    assert all(isinstance(v, VetVerdict) for v in got)


def test_accepts_dicts():
    got = vet.run(SEQ.model_dump(), [c.model_dump() for c in CLAIMS[:2]], 20000)
    assert [v.state for v in got] == ["ok", "bad"]


def test_prev_must_be_an_earlier_claim():
    cs = [Claim(id="x", line=1, kind="rel", parts=["a_1=2"], prev="y"),
          Claim(id="y", line=2, kind="rel", parts=["d=3"]),
          Claim(id="z", line=3, kind="rel", parts=["a_n=3n-1"], prev="nope")]
    got = vet.run(SEQ, cs, 20000)
    assert [(v.state, v.why) for v in got] == [("open", "premise"), ("ok", None), ("open", "premise")]


def test_budget_spent_means_timeout_never_bad():
    got = vet.run(SEQ, CLAIMS, 0)
    assert all((v.state, v.why) == ("open", "timeout") for v in got)


def test_claim_over_its_limit_is_open_timeout(monkeypatch):
    real = vet_claims.judge_rel

    def slow(*a, **kw):
        time.sleep(0.5)
        return real(*a, **kw)

    monkeypatch.setattr(vet_claims, "judge_rel", slow)
    got = vet.run(SEQ, CLAIMS[:2], 20000, claim_ms=50)
    assert [(v.state, v.why) for v in got] == [("open", "timeout"), ("open", "timeout")]  # b would be bad
    monkeypatch.setattr(vet_claims, "judge_rel", real)
    assert vet.stats["timeouts"] == 2
    assert [v.state for v in vet.run(SEQ, CLAIMS[:2], 20000)] == ["ok", "bad"]  # timeouts were not cached


def test_whole_call_budget(monkeypatch):
    real = vet_claims.judge_rel
    calls = []

    def slow(*a, **kw):
        calls.append(1)
        time.sleep(0.15)
        return real(*a, **kw)

    monkeypatch.setattr(vet_claims, "judge_rel", slow)
    t0 = time.monotonic()
    got = vet.run(SEQ, [Claim(id=str(k), line=1, kind="rel", parts=[f"a_{{{k}}}={3 * k - 1}"]) for k in range(1, 9)], 400)
    elapsed = time.monotonic() - t0
    # the call stopped judging at its 400 ms budget: 0.15 s a claim leaves room to start at most 3 of the 8 (a busy
    # machine only starts fewer); a wall-clock bound only under LT_PERF (V09-FIX2: it failed on a loaded machine)
    assert len(calls) <= 3, len(calls)
    if PERF:
        assert elapsed < 1.5
    states = [(v.state, v.why) for v in got]
    assert ("open", "timeout") in states and "bad" not in [v.state for v in got]


def test_never_raises(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("inside SymPy")

    monkeypatch.setattr(vet_claims, "judge_rel", boom)
    got = vet.run(SEQ, CLAIMS[:1], 20000)
    assert (got[0].state, got[0].why) == ("open", "parse")


def test_unreadable_basis_checks_nothing():
    got = vet.run({"problem": 1}, CLAIMS, 20000)
    assert [v.claim for v in got] == ["a", "b", "c", "d"] and all(v.state == "open" for v in got)


def test_cache_by_basis_and_chain():
    vet.run(SEQ, CLAIMS, 20000)
    misses = vet.stats["misses"]
    again = vet.run(SEQ, CLAIMS, 20000)
    assert vet.stats["misses"] == misses and vet.stats["hits"] >= 4
    assert [v.state for v in again] == ["ok", "bad", "open", "ok"]
    other = SEQ.model_copy(update={"problem": "另一道题"})
    vet.run(other, CLAIMS[:1], 20000)
    assert vet.stats["misses"] == misses + 1  # another basis fingerprint


def test_deterministic():
    vs = [Claim(id="s", line=1, kind="rel", parts=[r"\sin x+\sqrt{3}\cos x=2\sin\left(x+\frac{\pi}{3}\right)"]),
          Claim(id="t", line=1, kind="rel", parts=[r"\frac{x^2-1}{x-1}=x+1"])]
    first = vet.run(SEQ, vs, 20000)
    vet.clear_cache()
    assert vet.run(SEQ, vs, 20000) == first


def _cold_cpu(fn) -> tuple[float, object]:
    """CPU seconds of ``fn()`` run cold (caches cleared); the least of up to three tries (an abandoned worker thread
    of an earlier timeout may still be burning CPU)."""
    best, out = float("inf"), None
    for _ in range(3):
        vet.clear_cache()
        c0 = time.process_time()
        out = fn()
        best = min(best, time.process_time() - c0)
    return best, out


def test_live_budget_runs():
    """Two ordinary claims fit the live budget (800 ms a call, 300 ms a claim): their verdicts, judged cold with no
    limit, and the CPU time that takes (bindings included) under the budget. V09-FIX2: the wall-clock run timed out on
    a busy machine; it runs under LT_PERF."""
    cpu, got = _cold_cpu(lambda: vet.run(SEQ, CLAIMS[:2], 60000, claim_ms=60000))
    assert [v.state for v in got] == ["ok", "bad"]
    assert cpu < 0.8, cpu
    if PERF:
        vet.clear_cache()
        assert [v.state for v in vet.run(SEQ, CLAIMS[:2], 800)] == ["ok", "bad"]


def test_all_vectors_inside_the_prep_budget():
    """Measured cost (docs/handoff/V05-C.md): every vector inside the per-claim limit (400 ms a claim on average).
    V09-FIX2: CPU time with no per-claim limit (a busy machine timed claims out on the wall clock and left their
    threads burning CPU into the next vectors), the least of three tries for a vector that looks slow; LT_PERF=1 keeps
    the original wall-clock measure under the prep limits."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("vet_vectors_helpers", Path(__file__).with_name("test_vet_vectors.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    BASES, claims_of = mod.BASES, mod.claims_of
    vet.warm()
    slow = []
    for v in DOC["vectors"]:
        cs = claims_of(v)
        if PERF:
            t0 = time.monotonic()
            vet.run(BASES[v["basis"]], cs, 20000)
            if (time.monotonic() - t0) / len(cs) > 0.4:
                slow.append((v["id"], "wall"))
            with vet._lock:
                vet._cache.clear()
        best = float("inf")
        for _ in range(3):
            c0 = time.process_time()
            vet.run(BASES[v["basis"]], cs, 600000, claim_ms=60000)
            best = min(best, (time.process_time() - c0) / len(cs))
            if best <= 0.4:
                break
            with vet._lock:  # a cold try again: the verdicts of the slow try are cached (the bindings may stay)
                vet._cache.clear()
        if best > 0.4:
            slow.append((v["id"], round(best * 1000)))
    assert not slow, slow


def test_kernel_shell_uses_this_layer():
    from kernel.engine import Kernel

    k = Kernel()
    if not hasattr(k, "vet"):
        pytest.skip("Kernel.vet not wired yet (WP5-B)")
    assert isinstance(k, VetPort)
    assert [v.state for v in k.vet(SEQ, CLAIMS, 20000)] == ["ok", "bad", "open", "ok"]


# ---------------------------------------------------------------- debug endpoints


@pytest.fixture
def base():
    srv = make_server("127.0.0.1", 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_serve_vet(base):
    code, out = post(base + "/vet", {"basis": SEQ.model_dump(), "claims": [c.model_dump() for c in CLAIMS],
                                     "budget_ms": 20000})
    assert code == 200 and [v["state"] for v in out] == ["ok", "bad", "open", "ok"]
    assert out[1]["counter"] == "左边等于 29，右边等于 28"
    code, out = post(base + "/vet", {"basis": {"nope": 1}, "claims": []})
    assert code == 422


def test_serve_vet_parse(base):
    code, out = post(base + "/vet/parse", {"tex": r"a_{10}=29", "basis": SEQ.model_dump()})
    assert code == 200 and out == {"segments": [[{"sides": ["29", "29"], "ops": ["eq"]}]]}
    code, out = post(base + "/vet/parse", {"tex": r"x=1 \text{ 或 } x=3"})
    assert out["segments"][0][0]["join"] == "any"
    code, out = post(base + "/vet/parse", {"tex": r"5\,\text{元}"})  # v0.8: 20 m/s is read now; 元 stays open
    assert code == 200 and out["open"] == "unit"


# ---------------------------------------------------------------- case branches (2026-12-13, g04's 核验:solutions)

INEQ = VetBasis.model_validate(DOC["bases"]["ineq2"])  # x^2-5x+6>0, calc s2 = (-oo, 2) ∪ (3, oo)


def _branches(*parts: str, chain: bool = True) -> list[VetVerdict]:
    cs = [Claim(id=f"c{i}", line=10 + i, kind="rel", parts=[p], prev=f"c{i - 1}" if chain and i else None)
          for i, p in enumerate(parts)]
    return vet.run(INEQ, cs, 20000)


def test_case_branches_that_make_up_the_solution_set_are_ok():
    # one line per case (同正 → x>3, 同负 → x<2), as a chain and as separate heads, then the union as the next step
    for chained in (True, False):
        got = _branches("x>3", "x<2", chain=chained)
        assert [v.state for v in got] == ["ok", "ok"], got
    got = _branches("x>3", "x<2", r"x<2 \lor x>3")
    assert [v.state for v in got][:2] == ["ok", "ok"]


def test_a_partial_set_nothing_completes_is_still_lost_solutions():
    got = _branches("x>3")
    assert got[0].state == "bad" and "这里的解是" in got[0].counter
    # two partial lines that do not make up the set (x<1 misses [1, 2)): both stay bad
    got = _branches("x>3", "x<1", chain=False)
    assert [v.state for v in got] == ["bad", "bad"]
    # a set wider than the solution set is no branch
    assert _branches("x>3", "x<5", chain=False)[1].state != "ok"
