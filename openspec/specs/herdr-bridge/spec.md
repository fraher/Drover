# Herdr Bridge

## Purpose

Drover talks to the running herdr instance only by shelling out to the `herdr` CLI. This capability defines
how those calls are made, how their results and failures are normalized, and how a pane's reply is read back
from a Claude Code transcript (preferred) or from the pane's screen (fallback).

## Requirements

### Requirement: CLI invocation and result normalization

The system SHALL run `herdr <args>` as a subprocess (default timeout 30 seconds), parse its stdout as JSON,
and return the `result` member when the JSON is an object that has one, otherwise the parsed JSON itself. When
stdout is empty the result SHALL be an empty object. When stdout is not JSON and the exit code is zero, the raw
stripped text SHALL be returned.

#### Scenario: Result unwrapping

- WHEN herdr prints `{"result": {"agents": []}}`
- THEN the bridge returns `{"agents": []}`

#### Scenario: Plain text output

- WHEN herdr exits 0 and prints text that is not JSON (for example a pane read)
- THEN the bridge returns that text stripped of surrounding whitespace

### Requirement: Error propagation

The system SHALL raise an error when herdr reports one: a JSON object containing an `error` member raises with
that error's `message`; a non-zero exit code raises with stderr (or stdout when stderr is empty). The HTTP
endpoints that use the bridge SHALL answer such failures with status 500 and `{"error": <message>}`.

#### Scenario: JSON error object

- WHEN herdr prints `{"error": {"message": "no such pane"}}`
- THEN the bridge raises an error with the message `no such pane`

#### Scenario: Non-JSON failure

- WHEN herdr exits non-zero with non-JSON stdout
- THEN the bridge raises an error carrying stderr, or stdout if stderr is empty

### Requirement: Agent listing endpoint

`GET /api/agents` SHALL return `{"agents": [...]}` with one record per space (see the space-selector
capability), each with `pane`, `workspace_id`, `orchestrator`, `label`, `workspace`, `status`, `cwd` and
`agent`. `status` comes from herdr's `agent_status` and is `unknown` when absent. Pane lookups of a pane's
workspace SHALL be cached for the life of the process, since a pane never changes workspace.

#### Scenario: Agents are listed

- WHEN a client requests `/api/agents`
- THEN the response is 200 with an `agents` array of one record per workspace

#### Scenario: herdr failure

- WHEN the herdr call fails
- THEN the response is 500 with an `error` message

### Requirement: Parent pane selection

For each herdr workspace the system SHALL expose exactly one entry, mapped to that workspace's parent pane.
Among a workspace's agent panes the parent SHALL be chosen by preferring the configured main agent type
(`HV_PARENT_AGENT`, default `claude`; set to `none` or empty to ignore the type), then the lowest numeric pane
(p1 before p2). Child panes (other agents, subagents, helpers) SHALL NOT appear as entries. If the parent pane
disappears, the same rule SHALL pick the next parent on the following refresh.

#### Scenario: Type preference wins

- WHEN a workspace has a `codex` pane p1 and a `claude` pane p2 and `HV_PARENT_AGENT` is `claude`
- THEN the `claude` pane p2 is chosen as the workspace's parent entry

#### Scenario: Preference disabled falls back to pane order

- WHEN `HV_PARENT_AGENT` is `none`
- THEN the lowest-numbered pane is chosen regardless of agent type

### Requirement: Reply read-back

The system SHALL obtain an agent's reply from the newest Claude Code transcript (`*.jsonl`) in the project
directory derived from the pane's working directory (every non-alphanumeric character replaced by `-`),
keeping only assistant text after the last tool call of the turn. When no transcript is usable it SHALL fall
back to the last 3000 characters of the pane's recent unwrapped screen text (last 60 lines).

#### Scenario: Text after the last tool call

- WHEN the transcript shows assistant text, then a tool call, then more assistant text
- THEN only the text after the tool call is returned as the reply

#### Scenario: No transcript

- WHEN the project directory for the pane's cwd does not exist
- THEN the transcript reader returns nothing and the screen text is used instead

### Requirement: Plain-English activity

While a pane is working, the system SHALL describe its latest tool call in plain words (for example `Bash`
becomes "running a command"; any `mcp__` tool becomes "using a tool"; unknown tools become "working on it"),
falling back to hints in the screen text, and finally to "thinking it over".

#### Scenario: Unknown tool

- WHEN the latest tool call is not in the known tool table
- THEN the activity is "working on it"

### Requirement: Last reply endpoint

`GET /api/last-reply?pane=<id>` SHALL return the newest ready job or event for that pane that has speech and
whose reply source is not `interrupt` and that is not one of Drover's own notices, as `{id, kind, speech (first 2000 chars), url}` where `url` is the
audio path for that job or event. When none exists the response SHALL be 404 `{"error": "none"}`.

#### Scenario: Reload repeats the last reply

- WHEN a pane has a ready job with speech
- THEN `/api/last-reply?pane=<id>` returns its id, kind `job`, speech and `/api/audio/<id>.wav`

#### Scenario: Nothing to repeat

- WHEN no ready job or event for the pane has speech
- THEN the response is 404 with `{"error": "none"}`
