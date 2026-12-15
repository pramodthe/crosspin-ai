#!/usr/bin/env bash
# Start the API (port 8000) and the web app (port 3000) together.
# Stop both with Ctrl+C. Reads apps/api/.env and apps/web/.env.local if present.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [ -f "$ROOT/apps/api/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/apps/api/.env"
  set +a
fi

(cd "$ROOT/apps/api" && uv run uvicorn main:app --port 8000 --reload) &
API_PID=$!
(cd "$ROOT/apps/web" && pnpm dev --port 3000) &
WEB_PID=$!

trap 'kill $API_PID $WEB_PID 2>/dev/null' INT TERM EXIT
wait
