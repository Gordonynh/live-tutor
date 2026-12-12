#!/usr/bin/env bash
# Run every test suite: name guard, contracts freshness, exact-tier golden regression (p01–p06 content
# byte for byte against v0.4 with --mask-timing, and the v0.6 timing) and the compiled general-tier samples, Python (main env, with the v0.5
# evaluation set), ingest env, web packages.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
fail=0
run() { echo; echo "== $*"; "$@" || fail=1; }

run scripts/py python fixtures/audio/make_fixtures.py --ensure  # local say clips (not in the repo, see fixtures/audio/README.md)
run scripts/py python scripts/check-names.py
run scripts/py python -m contracts.gen --check
run scripts/py python fixtures/tools/golden_check.py check --mask-timing  # content vs v0.4 (v04.sha256)
run scripts/py python fixtures/tools/golden_check.py check                # v0.6 timing (v06-timing.sha256)
run scripts/py python fixtures/tools/build_golden_v05.py --check
run scripts/py pytest packages/contracts packages/board-script services/kernel services/tutor fixtures/eval/general -q
run scripts/py-ingest pytest services/ingest -q
run pnpm -r --if-present typecheck
run pnpm -r --if-present test
exit $fail
