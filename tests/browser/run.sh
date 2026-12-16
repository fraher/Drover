#!/usr/bin/env bash
# Optional headless-browser checks for the Drover front end. Needs Node and Playwright.
# Skips cleanly if Playwright isn't installed. See tests/browser/README.md.
set -euo pipefail
cd "$(dirname "$0")/../.."
exec node tests/browser/ui_checks.mjs
