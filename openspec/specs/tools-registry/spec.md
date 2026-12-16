# Tools Registry

## Purpose

Expose a read-only list of tools the operator has set up. The list is maintained by hand, kept out of the
shared repo, and shown on the phone. A tool is informational unless it carries a command, in which case it can
be run — through the normal confirm-before-send path, never on its own.

## Requirements

### Requirement: Read-only listing with per-user override

`GET /api/tools` SHALL return `{"tools": [...]}`. The list SHALL be read from the first available of:
`HV_TOOLS_FILE`, then `~/.config/herdr-voice/tools.json` (if it exists), then the repo's own `tools.json`
(shipped empty). There is no write endpoint. A missing or invalid file SHALL yield an empty list, not an error.

#### Scenario: Per-user file overrides the repo copy

- WHEN `~/.config/herdr-voice/tools.json` exists
- THEN its tools are returned, not the repo's example copy

#### Scenario: Missing or broken file

- WHEN no tools file can be read or parsed
- THEN the response is 200 with `{"tools": []}`

### Requirement: Runnable tools

A tool entry MAY carry a `command` (a slash command or spoken phrase). A tool with a command SHALL be
runnable — from the Tools panel's Run button or by saying "run &lt;name&gt;" — behind the usual confirmation, so
nothing runs on its own. The command SHALL be sent to the active space verbatim and SHALL NOT be re-interpreted
as chat. A tool without a command SHALL be treated as information only.

#### Scenario: Runnable tool

- WHEN a tool named "News digest" has `command: "/news-digest"` and the user says "run news digest"
- THEN the command `/news-digest` is queued for the active space behind a spoken confirmation

#### Scenario: Informational tool

- WHEN a tool has no command and the user says "run" that tool
- THEN Drover says it is informational and nothing is sent

### Requirement: Explicit run endpoint

`POST /api/tools/run {pane, id}` SHALL look a tool up by `id` or `name` and run its command verbatim, so a run
can never be read as chat. The confirm SHALL be bound to the exact previewed command and the tap-Run path SHALL
NOT arm the spoken "yes". An unknown tool SHALL return 404, a tool without a command SHALL return a spoken
informational note, and a missing `pane` or `id` SHALL return 400.

#### Scenario: Two-step confirm then send

- WHEN the Run button posts `{pane, id}` and then `{pane, id, confirm: true, expect: <previewed command>}`
- THEN the first call returns a confirmation with the command and the second sends that command verbatim to the pane

#### Scenario: Command changed between preview and confirm

- WHEN the second call's `expect` no longer matches the tool's current command
- THEN the response is a fresh confirmation with `changed: true` and nothing is sent

#### Scenario: Unknown tool

- WHEN the posted `id` matches no tool
- THEN the response is 404 `{"error": "tool not found"}`

### Requirement: Harness awareness

A tool entry MAY declare a `harness` (`claude`, `codex` or `agy`) naming the CLI its command targets. Before a
run is confirmed, Drover SHALL prepend a short "heads up" to the confirmation when the declared harness differs
from the one the active space runs. With no declared harness, Drover SHALL warn when the slash command is
absent from the active space's discovered catalog, and only when that catalog was actually discovered (so an
unreachable CLI never produces a false warning). The user MAY still confirm and run in either case.

#### Scenario: Declared harness mismatch

- WHEN a tool declares `harness: "codex"` and the active space runs claude
- THEN the confirmation begins with a heads-up naming both harnesses, and the user may still confirm
