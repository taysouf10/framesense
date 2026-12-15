#!/bin/bash
# Start FrameSense on this Mac (after ./scripts/mac-setup.sh). Stop it with Ctrl+C.
#
#   ./scripts/mac-run.sh            interface at http://localhost:8000, this Mac only
#   FS_HOST=0.0.0.0 ./scripts/mac-run.sh   also reachable from other devices on your network
#                                   (set FS_PASSWORD in backend/.env first)
set -euo pipefail
cd "$(dirname "$0")/.."

[ -x .venv/bin/uvicorn ] || { echo "Run ./scripts/mac-setup.sh first."; exit 1; }

# the AI model runs locally unless backend/.env points somewhere else (Modal)
if grep -q "^FS_VLM_BASE_URL=http://localhost:11434" backend/.env 2>/dev/null; then
  FS_AI_PARALLEL="$(grep -E '^FS_AI_PARALLEL=' backend/.env | cut -d= -f2 || true)" ./scripts/ollama-start.sh
fi

HOST="${FS_HOST:-127.0.0.1}"
PORT="${FS_PORT:-8000}"
echo "FrameSense: http://localhost:$PORT"
(sleep 4 && open "http://localhost:$PORT") >/dev/null 2>&1 &

cd backend
# some detection operations are not available on the Apple GPU yet: let those run on the CPU
export PYTORCH_ENABLE_MPS_FALLBACK=1
exec ../.venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
