#!/usr/bin/env bash
# Wall-clock performance checks (V09-FIX2): the tests that measure time assert CPU time in `pnpm test`, so a busy
# machine does not fail them; LT_PERF=1 adds the original wall-clock ceilings (cold plane2d solve ≤ 60 ms, vet claims
# under the live / prep budgets, the whole-call budget returning in time). Run it on an idle machine.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
LT_PERF=1 exec scripts/py pytest -q \
  "services/kernel/tests/test_flat.py::test_cold_solve_median_is_within_60_ms" \
  "services/kernel/tests/test_vet_units.py::test_unit_claims_fit_the_live_budget" \
  "services/kernel/tests/test_vet_run.py::test_whole_call_budget" \
  "services/kernel/tests/test_vet_run.py::test_live_budget_runs" \
  "services/kernel/tests/test_vet_run.py::test_all_vectors_inside_the_prep_budget" "$@"
