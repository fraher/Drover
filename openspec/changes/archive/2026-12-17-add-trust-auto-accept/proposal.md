## Why

When a new agent pane opens in a project, its harness (Claude Code, and possibly Codex or Antigravity) can stop
on a folder-trust dialog ("Quick safety check: Is this a project you created or one you trust?"). Today the user
has to answer it by hand, often from the phone, even when another pane of the same harness in the same project is
already working in that folder or a parent of it, so the trust decision has in effect already been made.

## What Changes

- Drover watches for agent panes blocked on a harness's folder-trust dialog, matched by a specific per-harness
  pattern (question text plus the exact option labels), and never on any other prompt.
- It accepts the dialog only when the same herdr workspace holds another pane of the same harness that is past its
  own trust dialog (idle, done or working) and whose resolved working folder is the blocked pane's folder or a parent
  of it, inside the home folder and not the home folder itself.
- It moves the selection to the "yes, trust" option explicitly, re-reads the screen to check the selection, and only
  then presses Enter.
- Each acceptance writes a line to the server log and raises a short notice in the space's chat, spoken where
  Drover speaks unsolicited events. Notices are not repeated as the "last reply".
- A new setting, **Auto-accept folder trust** (`auto_trust`, `HV_AUTO_TRUST`), on by default, turns it off.
- SECURITY.md and the docs describe the rule.

## Capabilities

### New Capabilities

- `trust-auto-accept`: when and how Drover answers a harness's folder-trust dialog on the user's behalf, the
  notice it gives, and the setting that turns it off.

### Modified Capabilities

- `unsolicited-replies`: the last-reply endpoint skips Drover's own notices, so a reload repeats the agent's last
  reply rather than a trust notice.

## Impact

- `server.py`: a trust watcher thread, a trust-dialog matcher that reuses the existing prompt parser, a new setting,
  a notice event, and a filter in `/api/last-reply`.
- `static/v3.html`: a notice event is shown under "App" rather than the agent's name.
- Tests: `tests/test_trust.py`.
- Docs: SECURITY.md, README.md (Settings), docs/REFERENCE.md, config.example.json.
- No new dependency. No change to approval readout, `/api/control`, or any other prompt handling.
