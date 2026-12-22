## Why

The folder-trust auto-accept (`trust-auto-accept`) finds blocked panes by polling `herdr agent list` every 2
seconds, for as long as Drover runs. A trust dialog only appears when an agent starts, so almost every one of those
polls is wasted work. herdr's socket API can push the same information as events.

## What Changes

- Drover subscribes to herdr's event stream (`events.subscribe` on herdr's socket) instead of polling. One
  long-lived subscription reports new agent panes and closed panes. Each newly detected `claude`, `codex` or `agy`
  pane gets a short startup watch of its own status changes.
- Only a change to `blocked` reads that pane's screen; the existing rule then decides, unchanged. The first idle,
  working or done status ends the watch, and the pane is not read again until herdr detects a new agent in it.
- Codex: herdr may not flag a Codex trust dialog as blocked, so a codex pane's watch also asks herdr to report
  Codex's trust wording on screen (`pane.output_matched`).
- One full scan of the agent list (the existing `trust_tick`) when the subscription starts, to catch panes already
  blocked, and again after a reconnect.
- If the subscription fails or drops: reconnect with backoff (1 s doubling to 60 s) and scan every 60 seconds until
  it is back. Both switches are logged.
- SECURITY.md and docs/REFERENCE.md describe the new trigger.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `trust-auto-accept`: adds a requirement for when a pane is checked (herdr events, a startup scan, a 60-second
  fallback). The rule itself, its checks and the once-a-minute limit are unchanged.

## Impact

- `server.py`: `trust_watcher()` becomes an event loop; new `HerdrSubscription` (a stdlib socket client for
  herdr's `events.subscribe`), per-pane startup watches, and `trust_check()` (the body of `trust_tick`'s loop, moved
  into a function so a scan and an event run the same code).
- Tests: `tests/test_trust.py`.
- Docs: SECURITY.md, docs/REFERENCE.md.
- No new dependency. No change to the reply watcher, which still polls on its own.
