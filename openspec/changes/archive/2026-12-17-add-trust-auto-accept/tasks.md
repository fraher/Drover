# Tasks

## 1. Matching

- [x] 1.1 Split `read_prompt` into a screen read and `parse_prompt(text, marks, footer)` with unchanged behaviour; verify the existing `ReadPrompt` tests in tests/test_spaces.py still pass
- [x] 1.2 Add per-harness trust patterns and `match_trust_dialog(harness, text)`; verify with tests for the Claude dialog, look-alike prompts and an unknown harness

## 2. Rule and action

- [x] 2.1 Add `trusted_candidates` and `trust_plan` (same workspace, same harness, idle/done/working, folder equal or parent, inside home, not home, not itself at a trust dialog); verify with tests for each failing condition
- [x] 2.2 Add `accept_trust` (navigate, re-read, check selection, Enter), the server-log line and the notice event; verify with tests on the keys sent and the notice
- [x] 2.3 Add the `trust_watcher` thread and the `auto_trust` setting (on by default, live); verify with a test that `off` sends nothing
- [x] 2.4 Skip notices in `/api/last-reply` and show notices under "App" in static/v3.html; verify with a test on the last-reply selection

## 3. Docs and checks

- [x] 3.1 Document the rule in SECURITY.md, README.md (Settings), docs/REFERENCE.md and config.example.json
- [x] 3.2 Run `./run_tests.sh` and `openspec validate --all`; both pass
