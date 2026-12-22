## Context

`trust_watcher()` polled `herdr agent list` every 2 seconds and handed the list to `trust_tick`. herdr 0.7 (socket
protocol 16) offers `events.subscribe` on its Unix socket (`$HERDR_SOCKET_PATH`, default
`~/.config/herdr/herdr.sock`), streaming newline-delimited JSON. Observed behaviour that shapes the design:

- `pane.agent_status_changed` can only be subscribed per pane (`pane_id` is required); there is no global status
  stream. `pane.agent_detected`, `pane.closed` and `pane.exited` are global.
- One connection carries one `events.subscribe` request; a second request on it makes herdr reset the connection.
- A per-pane status subscription sends no initial status, only changes.
- A global subscription first replays recent events (pane created, agent detected, pane closed), including panes
  long past startup or already closed.
- Subscribing for a pane that no longer exists returns an error at once.
- `pane.output_matched` (a substring or regex on the pane's screen) fires as soon as the text is visible, including
  text already on screen when the subscription starts.
- herdr reuses pane ids after a pane closes.

## Goals / Non-Goals

**Goals:** no periodic work while the subscription is up; check a pane only when it starts and turns blocked; keep
the rule, its checks, the 3-second read limit and the once-a-minute answer limit exactly as they are.

**Non-Goals:** no change to `match_trust_dialog`, `trusted_candidates`, `trust_plan`, `accept_trust` or the notice;
no change to the reply `watcher()`, which polls on its own; no use of a model anywhere.

## Decisions

- **Two levels of subscription.** A long-lived connection subscribes to `pane.agent_detected`, `pane.closed` and
  `pane.exited`. On `pane_agent_detected` for `claude`, `codex` or `agy`, a thread opens a per-pane connection for
  `pane.agent_status_changed` (plus `pane.output_matched` for codex). The watch ends on the first idle, working or
  done status (the pane is then in `_trust_past` and never read again), when the pane closes, or after 10 minutes.
- **Only `blocked` reads the screen.** A blocked event fetches `herdr agent list` once (the rule needs the other
  panes) and runs `trust_check` for that pane only. `unknown` and any other status are ignored.
- **The start-of-watch race.** Because herdr sends no initial status, the watch looks once at the agent list when it
  starts (reusing a list fetched in the last 5 seconds, so the burst of replayed detections after a (re)connect costs
  no extra herdr calls) and treats a blocked pane as a blocked event and an idle, working or done pane as past
  startup.
- **Replayed events are harmless.** A replayed detection of a closed pane fails to subscribe and ends; one of a
  running pane ends at its first look at the list. Closing a pane clears its state, since ids are reused.
- **Codex.** herdr's Codex detection may never report its trust dialog as blocked, and a pane that stays `unknown`
  produces no status event. The codex watch therefore also subscribes to `pane.output_matched` with a regex for
  Codex's two trust questions. A match runs the same `trust_check` (which still requires the pane to be blocked or
  unknown, as before).
- **Startup scan and fallback.** When the long-lived subscription starts, `trust_scan` runs `trust_tick` over one
  agent list. If subscribing fails or the stream drops, Drover logs it, retries after 1, 2, 4 ... 60 seconds, runs
  `trust_scan` at most every 60 seconds meanwhile, and logs again when the subscription is back (followed by one
  catch-up scan).
- **One check at a time.** A lock around each per-pane check stops a scan and an event from answering the same pane
  together.
- **Stdlib only.** `HerdrSubscription` is a small `socket` client; the `herdr` CLI has no streaming command.

## Risks / Trade-offs

- [A pane left for the user is not re-checked unless its status changes again] → e.g. a blocked pane whose trusted
  sibling starts later. The poll would have caught that; the user answers it, as with any dialog Drover leaves.
- [herdr reports a Codex pane at its trust dialog as idle] → the watch ends and the dialog is left for the user, as
  the poll also did (it read only blocked or unknown panes).
- [herdr changes its event names or protocol] → subscribing fails, Drover logs it and falls back to the 60-second
  scan.
- [Claude Code or agy shows its trust dialog while herdr still says unknown] → no event fires until herdr classifies
  it; herdr's Claude and agy manifests flag the dialog as blocked.

## Migration Plan

Takes effect on the next restart of the Drover server. No setting changes; `auto_trust` still turns the feature off.
