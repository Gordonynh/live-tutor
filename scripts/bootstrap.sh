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

# Demo lessons (ReplayModel + edge-tts). About 20 s each the first time, 2 s once the TTS cache is
# warm. Voicing is all or nothing: sentences edge-tts failed on are retried, and if one is still
# missing (or edge-tts is unreachable) the lesson is built silent with an interpolated timeline.
# That is still a playable lesson, so it is reported below rather than treated as an error.
echo "== demo lessons (p01 … p06, p03-poll)"
report=()
attention=0
log="$(mktemp "${TMPDIR:-/tmp}/lt-bootstrap.XXXXXX")"
trap 'rm -f "$log"' EXIT
for id in p01 p02 p03 p04 p05 p06 p03-poll; do  # p03-poll: p03 plus two polls (v0.6 sample)
  if bash scripts/py tutor-prep "$id" 2>&1 | tee "$log"; then
    audio="$(sed -n 's/^audio  *\([0-9][0-9]*\)\/\([0-9][0-9]*\).*/\1 \2/p' "$log" | head -n 1)"
    voiced="${audio%% *}"; total="${audio##* }"
    if [ -n "$audio" ] && [ "$voiced" = "$total" ]; then
      report+=("$id  voiced $voiced/$total")
    else
      attention=1
      why="$(sed -n 's/^warning  *//p' "$log" | head -n 1)"
      report+=("$id  NOT FULLY VOICED: ${voiced:-?}/${total:-?} sentences have audio${why:+ ($why)}")
    fi
  else
    attention=1
    report+=("$id  NOT PREPARED (run: scripts/py tutor-prep $id)")
  fi
done

echo "== voicing"
printf '  %s\n' "${report[@]}"
if [ "$attention" = 1 ]; then
  echo "  A silent lesson plays normally, without sound. edge-tts is an online service: check the"
  echo "  network, then run 'scripts/py tutor-prep <id>' again (voiced sentences are cached)."
fi

echo "bootstrap done. Next: pnpm dev, then open http://127.0.0.1:5273/"
