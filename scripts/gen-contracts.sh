#!/usr/bin/env bash
# pydantic models -> packages/contracts/schema/*.json + packages/contracts/ts/index.ts
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/scripts/py" python -m contracts.gen "$@"
