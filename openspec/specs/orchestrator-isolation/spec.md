# Orchestrator Isolation

## Purpose

Each space (project) hears only its own replies unless the user grants it more. A space may be granted access to
the replies of selected other spaces, or of all spaces, so one project's conversation never leaks into another's
by default.

## Requirements

### Requirement: Per-space access modes

Each space SHALL have one access mode: `own` (its own replies only, the default), `selected` (its own replies
plus those of the spaces it lists), or `all` (replies from every space). Access is stored per space in the config
file as `space_access`, keyed by workspace id.

#### Scenario: Default is own only

- WHEN no access has been set for a space
- THEN that space's mode is `own`

#### Scenario: Selected spaces only

- WHEN space `w1` is set to `selected` with allow list `["w2"]`
- THEN `w1` hears replies from `w2` and not from `w3`

### Requirement: Access is granted explicitly

No space SHALL receive cross-space access automatically. The space that launched Drover is NOT special.

#### Scenario: Launching space is not granted

- WHEN Drover starts from a pane in space `w1` with no access configured
- THEN `w1` hears only its own replies

### Requirement: Legacy orchestrator setting

`HV_ORCHESTRATOR` (or the `orchestrator` config key) SHALL name one space that is granted `all`. The values `none`,
`off`, `no`, `false` and `0` (case-insensitive) SHALL grant nothing.

#### Scenario: Legacy setting grants all to that space only

- WHEN `HV_ORCHESTRATOR=w2` is set and no per-space entry exists for `w2`
- THEN `w2` has mode `all` and every other space has mode `own`

#### Scenario: An explicit entry beats the legacy setting

- WHEN `w2` has an explicit `own` entry and `HV_ORCHESTRATOR=w2`
- THEN `w2` has mode `own`

### Requirement: Event filtering

`events_since` for a pane SHALL return its own pane's replies, plus replies from other spaces that its space may
hear under its mode. Each event carries its pane and workspace.

#### Scenario: A grant does not leak to another space

- WHEN `w1` is set to `all`
- THEN a pane in `w2` still receives only its own replies

### Requirement: Saving access

`POST /api/space-access` with `{workspace_id, mode, allow}` SHALL store the mode for that space and return the
updated list. It SHALL reject an unknown mode or a malformed id with 400, and SHALL keep other config keys.

#### Scenario: Invalid mode is rejected

- WHEN a POST uses mode `everyone`
- THEN the response is 400 and nothing is stored

### Requirement: Listing access

`GET /api/space-access` SHALL return every open space with its label, mode and allow list. If herdr cannot be
reached the list SHALL be empty.

#### Scenario: Herdr unreachable

- WHEN herdr cannot be reached
- THEN the response has an empty `spaces` list

### Requirement: Orchestrator flag

The `orchestrator` field in `/api/agents` entries and `/api/overview` cards SHALL be true only when the entry's
space has any cross-space access (mode `selected` or `all`).

#### Scenario: Flag reflects access

- WHEN `w1` is `all` and `w2` is `own`
- THEN the entry for `w1` has `orchestrator: true` and the entry for `w2` has `orchestrator: false`
