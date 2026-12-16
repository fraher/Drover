#!/usr/bin/env bash
# Run Drover's full test picture: the Python unittest suite, then the optional headless-browser checks.
# The browser checks skip cleanly (and do not fail this script) when Playwright isn't installed.
set -uo pipefail
cd "$(dirname "$0")"

echo "== Python unittest suite =="
.venv/bin/python -m unittest discover -s tests
py=$?

echo
echo "== Browser checks (optional) =="
if command -v node >/dev/null 2>&1; then
  node tests/browser/ui_checks.mjs
  br=$?
else
  echo "SKIP: node not found"
  br=0
fi

echo
if [ "$py" -ne 0 ] || [ "$br" -ne 0 ]; then
  echo "FAILED (python=$py browser=$br)"
  exit 1
fi
echo "ALL PASSED"
