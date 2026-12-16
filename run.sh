#!/usr/bin/env bash
# Start herdr-voice and expose it privately to your tailnet over HTTPS.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${HV_PORT:-8790}"
HOST="$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"

tailscale serve --bg --https=443 "http://127.0.0.1:${PORT}" >/dev/null
echo "Tailnet-only HTTPS: https://${HOST}/  (stop with: tailscale serve --https=443 off)"

HV_PUBLIC_HOST="$HOST" exec .venv/bin/python server.py
