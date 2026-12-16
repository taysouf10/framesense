#!/bin/bash
# Put the AI model on your own Modal GPU, asleep until called. Run from a Mac or Linux terminal:
#
#   ./scripts/modal-deploy.sh
#
# It installs the Modal tool, signs you in (a browser window opens the first time), creates the
# access key, deploys gpu/qwen_vlm.py and prints the three values to paste in FrameSense.
# Safe to run again: the same key is reused, the deployment is updated.
#   ./scripts/modal-deploy.sh --new-key     replace the access key
set -euo pipefail
cd "$(dirname "$0")/.."

KEY_FILE="gpu/.modal-key"      # stays on this computer (ignored by git)
step() { printf "\n\033[1m%s\033[0m\n" "$1"; }

step "1/4  Modal tool"
if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  command -v python3 >/dev/null || { echo "Python 3 is needed (on a Mac: brew install python)."; exit 1; }
  [ -d .venv-modal ] || python3 -m venv .venv-modal
  PY=.venv-modal/bin/python
fi
"$PY" -m pip install --quiet --upgrade modal
echo "modal $("$PY" -m modal --version 2>/dev/null | awk '{print $NF}')"

step "2/4  Modal account"
if "$PY" -m modal token info >/dev/null 2>&1; then
  echo "Already signed in."
else
  echo "A browser window opens: sign in to Modal (or create the account), then come back here."
  "$PY" -m modal setup
fi

step "3/4  Access key"
if [ "${1:-}" = "--new-key" ] || [ ! -s "$KEY_FILE" ]; then
  "$PY" -c "import secrets; print('fs-' + secrets.token_urlsafe(32))" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  echo "New key created."
else
  echo "Existing key reused."
fi
KEY="$(cat "$KEY_FILE")"
"$PY" -m modal secret create --force framesense-vlm "VLM_API_KEY=$KEY" >/dev/null
echo "Key stored on Modal (secret framesense-vlm)."

step "4/4  Deploy"
LOG="$(mktemp)"
"$PY" -m modal deploy gpu/qwen_vlm.py 2>&1 | tee "$LOG"
URL="$(grep -Eo 'https://[A-Za-z0-9.-]+\.modal\.run' "$LOG" | tail -1 || true)"
rm -f "$LOG"

printf "\n\033[1mDone. In FrameSense, open the AI engine tab and paste:\033[0m\n\n"
printf "  API address   %s\n" "${URL:-<the https://…modal.run address printed above>}"
printf "  Model         qwen-vl\n"
printf "  API key       %s\n\n" "$KEY"
echo "Save, then press \"Wake GPU\". The very first start also downloads the model (about 18 GB),"
echo "so allow up to ten minutes that one time; later wake-ups only load it."
echo "The GPU stops by itself after 5 minutes without requests. To remove everything: modal app stop framesense-qwen"
