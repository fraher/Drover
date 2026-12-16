# Browser checks (optional)

Headless-browser checks for the front end (`static/v3.html`) — the DOM/PWA behaviour the Python `unittest`
suite can't exercise: the empty state and its mode-aware hint, the header status pill, the ••• Quick-panels
popover, the settings-sheet sections, and the Tools **Run** flow including the cross-harness "heads up".

They are **not** part of `unittest discover`, so the main suite stays dependency-free.

## What it does

`ui_checks.mjs` starts its own server on a free port with a **throwaway `HOME`** (so it never touches your real
token, config, or tools) and a **seeded runnable tool**, drives it with Playwright/Chromium, then tears
everything down. It exits non-zero if any check fails, and exits 0 with a `SKIP` message if Playwright isn't
installed.

## Requirements

- Node (18+)
- Playwright with Chromium. Any of:
  - `PLAYWRIGHT_PATH=/path/to/node_modules/playwright/index.mjs`
  - a local install: `cd tests/browser && npm init -y && npm i playwright && npx playwright install chromium`
  - an existing Playwright in a sibling repo (auto-discovered)

## Run

```bash
tests/browser/run.sh
# or
node tests/browser/ui_checks.mjs
```

Run the full picture (Python suite then browser checks) with `./run_tests.sh` from the repo root.
