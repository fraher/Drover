#!/usr/bin/env bash
# One-time setup for Drover from a clean clone: create the server venv, install dependencies,
# and download the default Piper voice. Idempotent — safe to re-run. Optional extras:
#   ./setup_kokoro.sh   # the "Natural" (Kokoro) voice, ~350 MB, its own venv
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "creating .venv ..."
  python3 -m venv .venv
fi
echo "installing dependencies ..."
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

./setup_voice.sh

cat <<'EOF'

Setup complete. Next:
  - Make sure herdr is installed and at least one workspace is open.
  - Start Drover with ./run.sh (exposes it to your tailnet over HTTPS via Tailscale),
    or run the server directly: .venv/bin/python server.py
EOF
