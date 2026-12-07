#!/usr/bin/env bash
# One-time setup: install JS and Python dependencies, generate contracts.
# No AI model weights are downloaded (MVP-ARCH §9); RapidOCR ships its small OCR models in the wheel.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
MAIN="${LT_MAIN_VENV:-$HOME/.venvs/live-tutor-main}"
INGEST="${LT_INGEST_VENV:-$HOME/.venvs/live-tutor-ingest}"

echo "== pnpm install"
pnpm install --frozen-lockfile

echo "== uv sync (main env: $MAIN)"
UV_PROJECT_ENVIRONMENT="$MAIN" uv sync --frozen

echo "== uv sync (ingest env: $INGEST)"
UV_PROJECT_ENVIRONMENT="$INGEST" uv sync --frozen --project services/ingest

echo "== contracts"
bash scripts/gen-contracts.sh

mkdir -p data/materials data/lessons data/sessions data/cache

# Demo lessons (ReplayModel + edge-tts; when edge-tts is unreachable they are built silent with an
# interpolated timeline). About 20 s each the first time, 2 s once the TTS cache is warm.
echo "== demo lessons (p01, p02)"
for id in p01 p02; do
  bash scripts/py tutor-prep "$id" || echo "warning: lesson $id was not prepared (run: scripts/py tutor-prep $id)"
done

echo "bootstrap done. Next: pnpm dev, then open http://127.0.0.1:5273/"
