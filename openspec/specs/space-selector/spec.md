# Space Selector

## Purpose

Each herdr space (agent pane) is a project the user can talk to. The v3 front end lets the user switch between
them by touch and by voice, keeping each space's chat and speech isolated. Browser-side; verified manually.

## Requirements

### Requirement: Project grid launcher

Tapping the project chip, or long-pressing (500 ms, without moving over 12 px) the middle of the screen away from
controls, SHALL open a grid of tiles, one per agent, showing initials, label, and a badge "needs you" for blocked
or "working..." for working agents. Tapping a tile opens that space; Escape or tapping the backdrop closes the grid.

#### Scenario: Pick a project

- WHEN the user opens the grid and taps a tile
- THEN the grid closes and that space becomes active

### Requirement: Switching isolates the view

Switching spaces SHALL stop playback, clear the current job and error, store the chosen pane in localStorage and
reload that space's log. The pane may also be set by the URL hash `#pane=<id>`. If the stored pane disappears the
first agent SHALL be selected.

#### Scenario: Old reply stops

- WHEN a reply is speaking and the user switches space
- THEN playback stops before the new space is shown

### Requirement: Per-space speech

The front end SHALL speak replies only for the visible space; only the orchestrator space also hears replies from
other spaces aloud. A "Needs you: N" pill and a Spaces badge SHALL count blocked agents.

#### Scenario: Other space replies

- WHEN a non-orchestrator space is visible and another space replies
- THEN that reply is not spoken in the visible space

### Requirement: Spaces overview

The Spaces overview SHALL show every space from `GET /api/overview`, refresh every 15 seconds while open, and be
readable aloud; the voice phrases "spaces overview" or "close spaces" open and close it.

#### Scenario: Open by voice

- WHEN the user says "spaces overview"
- THEN the overview opens and is read aloud
