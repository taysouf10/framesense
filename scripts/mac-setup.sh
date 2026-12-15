#!/bin/bash
# FrameSense on a Mac with Apple Silicon: one-time setup.
#
#   ./scripts/mac-setup.sh
#
# Installs what is missing (Python, Node, FFmpeg, Ollama), downloads the AI model, prepares the
# Python environment, builds the interface and writes backend/.env. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${FS_VLM_MODEL:-qwen3-vl:8b-instruct}"   # about 6 GB; fits a 24 GB Mac next to everything else
step() { printf "\n\033[1m%s\033[0m\n" "$1"; }

[ "$(uname -s)" = "Darwin" ] || { echo "This script is for macOS. On Linux use docker compose (see README)."; exit 1; }
[ "$(uname -m)" = "arm64" ] || echo "Warning: this Mac is not Apple Silicon; the Apple GPU will not be used."
command -v brew >/dev/null || { echo "Homebrew is needed first: install it from https://brew.sh then run this script again."; exit 1; }

step "1/5  Tools (Python, Node, FFmpeg, Ollama)"
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
command -v node   >/dev/null || brew install node
command -v ffmpeg >/dev/null || brew install ffmpeg
command -v ollama >/dev/null || brew install ollama
PY="$(brew --prefix python@3.12)/bin/python3.12"

step "2/5  AI model: $MODEL"
./scripts/ollama-start.sh
ollama pull "$MODEL"

step "3/5  Python environment"
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r backend/requirements.txt
(cd backend && ../.venv/bin/python -c "from ultralytics import YOLO; [YOLO(m) for m in ('yolo11m.pt', 'yolo11n-pose.pt')]")

step "4/5  Interface"
(cd frontend && npm ci --no-audit --no-fund --silent && npm run build --silent)

step "5/5  Settings"
if [ -f backend/.env ]; then
  echo "backend/.env already exists: left as it is."
else
  cat > backend/.env <<EOF
# FrameSense on this Mac. Everything here can be changed; restart with ./scripts/mac-run.sh afterwards.

# AI model: Ollama on this machine. To use your Modal GPU instead, put its address here
# (https://<workspace>--framesense-qwen-serve.modal.run/v1), its key, and FS_VLM_MODEL=qwen-vl.
# The same three values can also be changed in the "AI engine" tab of the interface.
FS_VLM_BASE_URL=http://localhost:11434/v1
FS_VLM_API_KEY=ollama
FS_VLM_MODEL=$MODEL

# AI requests running at the same time
FS_AI_PARALLEL=4

# People detection: Apple GPU when available
FS_DEVICE=auto
FS_YOLO_MODEL=yolo11m.pt

FS_STATIC_DIR=../frontend/dist
FS_DATA_DIR=../data
EOF
  echo "backend/.env written."
fi

printf "\n\033[1mReady.\033[0m Start FrameSense with:  ./scripts/mac-run.sh\n"
