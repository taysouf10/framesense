#!/bin/bash
# Make sure the local AI model server (Ollama) is running, set up for several requests at once.
set -euo pipefail

PARALLEL="${FS_AI_PARALLEL:-4}"

if curl -sf http://localhost:11434/api/version >/dev/null 2>&1; then
  echo "Ollama is already running."
  echo "  If it was started by the Ollama app, it may handle one request at a time. For $PARALLEL at once,"
  echo "  quit the Ollama app (menu bar icon > Quit) and run this script again."
  exit 0
fi

echo "Starting Ollama ($PARALLEL requests at once)…"
OLLAMA_NUM_PARALLEL="$PARALLEL" \
OLLAMA_MAX_LOADED_MODELS=1 \
OLLAMA_KEEP_ALIVE=30m \
OLLAMA_CONTEXT_LENGTH=8192 \
nohup ollama serve > /tmp/framesense-ollama.log 2>&1 &

for _ in $(seq 1 30); do
  curl -sf http://localhost:11434/api/version >/dev/null 2>&1 && { echo "Ollama is up."; exit 0; }
  sleep 1
done
echo "Ollama did not start. See /tmp/framesense-ollama.log"
exit 1
