#!/usr/bin/env bash
# Run every test suite: name guard, contracts freshness, Python (main env), ingest env, web packages.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
fail=0
run() { echo; echo "== $*"; "$@" || fail=1; }

run scripts/py python scripts/check-names.py
run scripts/py python -m contracts.gen --check
run scripts/py pytest packages/contracts packages/board-script services/kernel services/tutor -q
run scripts/py-ingest pytest services/ingest -q
run pnpm -r --if-present typecheck
run pnpm -r --if-present test
exit $fail
