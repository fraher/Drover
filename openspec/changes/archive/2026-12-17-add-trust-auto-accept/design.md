## Context

See proposal.md for the motivation. Drover already reads dialogs from a pane's screen (`read_prompt`, the approval
readout) and polls `herdr agent list` every second in `watcher()` for unsolicited replies. herdr's own detection
manifest for Claude Code classifies the trust dialog as `blocked` (rule `live_blocked_form`); its Antigravity
manifest has a `trust_prompt` rule; its Codex manifest has none, so a Codex pane at a trust dialog may show as
`unknown` or not be flagged at all.

## Goals / Non-Goals

**Goals:** answer only the folder-trust dialog, only under the rule in the spec, and fail closed whenever anything
is unclear (an unknown harness, an unfamiliar option, a path that cannot be parsed or resolved, a selection that
cannot be confirmed).

**Non-Goals:** no change to approval readout, `/api/control`, `choose()`, or how `read_prompt` parses normal
prompts; no reading or writing of `~/.claude.json`, `~/.codex/config.toml` or any other harness setting; no other
key ever sent to a pane.

## Decisions

- **Own thread, own poll.** A `trust_watcher()` thread polls `herdr agent list` every 2 seconds instead of hooking
  into `watcher()`, so a slow trust check (screen reads, key presses) never delays reply events, and the existing
  watcher stays untouched. Only panes reported `blocked` or `unknown`, of a known harness, are read; a pane is read
  at most every 3 seconds and answered at most once a minute.
- **Reuse the prompt parser.** `read_prompt` is split into a screen read plus `parse_prompt(text, marks, footer)`.
  `read_prompt` calls it with its current marker (`❯`) and footer, so its behaviour is unchanged (its tests still
  pass). The trust matcher calls the same parser with Codex's `›` marker and the Codex/agy footers added.
- **Per-harness patterns, exact labels.** Each harness has a question regex and exact yes/no labels. The menu must
  hold exactly one yes label and otherwise only that harness's no labels. Claude's repository variant ("Yes, I trust
  this folder and its repository") and worktree variant are not on the list, so they are left for the user.
  The Claude labels come from the user's description and the strings in the installed Claude Code 2.1.351 binary;
  agy's from herdr's agy manifest and its binary; Codex's from the Codex 0.178 binary. Only Claude's has been
  checked against herdr's own classifier.
- **Folders.** Use herdr's `cwd` (not `foreground_cwd`, which follows child processes such as MCP servers),
  resolved with `realpath`, and require an existing directory. The trusted folder must be inside home and not home
  itself, because Claude Code treats a Yes for the home folder as session-only, so a pane there is not evidence of
  lasting trust below it. If the dialog prints its workspace folder or "part of the repository at <path>", the
  printed workspace must resolve to the blocked folder, and the repository must be an ancestor of the blocked folder
  inside the trusted folder; an unparseable path fails closed.
- **Explicit navigation and check.** Send Down/Up the exact number of steps, wait, re-read and re-match the screen
  (up to three reads), and send Enter only if the same options are shown with the yes option selected.
- **Notice as an event.** The notice is an `EVENTS` entry with `notice: true`, keyed to the workspace's parent pane
  so it lands in that space's chat. Its audio is synthesized lazily by `serve_audio`. The page shows notices under
  "App". `/api/last-reply` skips notices.
- **Log.** A plain `print` line to the server log (`~/.cache/herdr-voice/server.log`), as the server already does
  for other diagnostics.

## Risks / Trade-offs

- [A harness changes its dialog wording] → nothing matches and the dialog is left for the user, as before.
- [herdr does not flag a Codex trust dialog as blocked or unknown] → Codex dialogs may never be checked; harmless.
- [The screen changes between the read and the key presses] → Enter is sent only after a fresh read confirms the
  same dialog with the yes option selected; a Down/Up may still land in whatever replaced the dialog.
- [A pane that looks idle is in fact at its own trust dialog] → the trusted pane's screen is also checked.

## Migration Plan

On by default after a restart of the Drover server. To roll back, set `auto_trust` to `off` in Settings (live, no
restart) or `HV_AUTO_TRUST=off`.
