#!/bin/bash
# Put the AI model on your own Modal GPU, asleep until called. Run from a Mac or Linux terminal:
#
#   ./scripts/modal-deploy.sh
#
# It installs the Modal tool, signs you in (a browser window opens the first time), creates the
# access key, deploys gpu/qwen_vlm.py and prints the three values to paste in FrameSense.
# Safe to run again: the same key is reused, the deployment is updated.
#   ./scripts/modal-deploy.sh --new-key     replace the access key
#   ./scripts/modal-deploy.sh --economy     the same model stored in 8 bits on a cheaper GPU (about 22% less per
#                                           second, quicker wake-ups). Scan your reference video afterwards: if it
#                                           finds the same thefts, keep it; if not, run the script again without
#                                           the option to go back.
set -euo pipefail
cd "$(dirname "$0")/.."

KEY_FILE="gpu/.modal-key"      # stays on this computer (ignored by git)
NEW_KEY=0
for arg in "$@"; do
  case "$arg" in
    --new-key) NEW_KEY=1 ;;
    --economy) export FS_MODAL_MODEL="Qwen/Qwen3-VL-30B-A3B-Instruct-FP8" FS_MODAL_GPU="L40S"; PROFILE="economy (8-bit model on an L40S)" ;;
    *) echo "Unknown option: $arg"; exit 1 ;;
  esac
done
PROFILE="${PROFILE:-standard (full model on an A100 80 GB)}"
step() { printf "\n\033[1m%s\033[0m\n" "$1"; }

step "1/4  Modal tool"
# The Modal tool needs Python 3.11 or newer; the python3 that ships with macOS is older.
recent() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; }
find_python() {
  for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 && recent "$c"; then command -v "$c"; return 0; fi
  done
  return 1
}
if [ -x .venv/bin/python ] && recent .venv/bin/python; then
  PY=.venv/bin/python
else
  if [ -x .venv-modal/bin/python ] && ! recent .venv-modal/bin/python; then
    rm -rf .venv-modal                       # made earlier with a Python that is too old
  fi
  if [ ! -x .venv-modal/bin/python ]; then
    if ! BASE="$(find_python)"; then
      if command -v brew >/dev/null 2>&1; then
        echo "Installing a recent Python with Homebrew (the one on this Mac is too old for Modal)…"
        brew install python@3.12
        BASE="$(brew --prefix python@3.12)/bin/python3.12"
      else
        echo "Modal needs Python 3.11 or newer, and this computer has $(python3 --version 2>&1 || echo none)."
        echo "Install Homebrew from https://brew.sh, then run this script again (it installs Python by itself)."
        exit 1
      fi
    fi
    "$BASE" -m venv .venv-modal
  fi
  PY=.venv-modal/bin/python
fi
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet --upgrade "modal>=1.5"
echo "modal $("$PY" -m modal --version 2>/dev/null | awk '{print $NF}') on $("$PY" --version 2>&1)"

step "2/4  Modal account"
if "$PY" -m modal token info >/dev/null 2>&1; then
  echo "Already signed in."
else
  echo "A browser window opens: sign in to Modal (or create the account), then come back here."
  "$PY" -m modal setup
fi

step "3/4  Access key"
if [ "$NEW_KEY" = 1 ] || [ ! -s "$KEY_FILE" ]; then
  "$PY" -c "import secrets; print('fs-' + secrets.token_urlsafe(32))" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  echo "New key created."
else
  echo "Existing key reused."
fi
KEY="$(cat "$KEY_FILE")"
"$PY" -m modal secret create --force framesense-vlm "VLM_API_KEY=$KEY" >/dev/null
echo "Key stored on Modal (secret framesense-vlm)."

step "4/4  Deploy: $PROFILE"
LOG="$(mktemp)"
"$PY" -m modal deploy gpu/qwen_vlm.py 2>&1 | tee "$LOG"
URL="$(grep -Eo 'https://[A-Za-z0-9.-]+\.modal\.run' "$LOG" | grep -- '-serve' | tail -1 || true)"
rm -f "$LOG"

if [ -n "$URL" ]; then
  step "Starting the model once (downloads it the first time: allow 10 to 15 minutes)"
  echo "You can stop waiting with Ctrl+C: the deployment itself is finished."
  START=$(date +%s)
  while :; do
    CODE="$(curl -s -o /dev/null -w '%{http_code}' -L --max-time 140 -H "Authorization: Bearer $KEY" "$URL/v1/models" || true)"
    WAITED=$(( $(date +%s) - START ))
    if [ "$CODE" = "200" ]; then echo "The model answers (after ${WAITED} s)."; break; fi
    if [ "$CODE" = "401" ]; then echo "The model is up but refused the key: run this script again with --new-key."; break; fi
    if [ "$WAITED" -gt 1800 ]; then echo "Still not up after 30 minutes: look at the logs on modal.com (app framesense-qwen, function serve)."; break; fi
    printf "  waiting… %d min\r" $(( WAITED / 60 ))
    sleep 5
  done
fi

printf "\n\033[1mDone. In FrameSense, open the GPU page and paste:\033[0m\n\n"
printf "  API address   %s\n" "${URL:-<the https://…-serve…modal.run address printed above>}"
printf "  Model         qwen-vl\n"
printf "  API key       %s\n\n" "$KEY"
echo "If these three values are already saved in FrameSense and the key did not change, there is nothing to paste again."
echo "The people-detection service (the address ending in -detect) is found by FrameSense by itself."
echo "Both GPUs stop by themselves after 5 minutes without requests. To remove everything: modal app stop framesense-qwen"
