# Tasks

## 1. Trigger

- [x] 1.1 Move the body of `trust_tick`'s loop into `trust_check(agent, agents)` without changing it; verify the existing rule tests still pass
- [x] 1.2 Add `HerdrSubscription`, a stdlib client for herdr's `events.subscribe`; verify against a fake socket (events, refusal, no socket)
- [x] 1.3 Add per-pane startup watches (status changes; codex trust wording) and the long-lived subscription handler; verify blocked events are checked, other statuses ignored, panes past startup never read again, closed panes forgotten
- [x] 1.4 Replace the 2-second poll in `trust_watcher` with the event loop, a startup scan, reconnect with backoff and a 60-second fallback scan; verify the startup scan, the fallback interval, reconnecting and the log lines

## 2. Docs and checks

- [x] 2.1 Update SECURITY.md and docs/REFERENCE.md
- [x] 2.2 Run `./run_tests.sh` and `openspec validate --all`; both pass
