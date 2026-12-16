# Approval Readout

## Purpose

When an agent is blocked on a permission or choice dialog, a voice user cannot see it. Drover reads the
dialog from the pane's screen, reports the question and numbered options aloud, and lets the user choose by
option number, approve, deny or interrupt.

## Requirements

### Requirement: Prompt parsing

The system SHALL read the pane's visible text (last 60 lines) and parse the dialog into
`{question, options, selected}`. The dialog is located by a selection marker line (`❯ <text>`) above a footer
hint such as "Enter to confirm/select", "Esc to cancel/exit" or "to navigate". With no footer hint, only a
numbered `❯ 1.` style menu is trusted. Options are the lines at the same indentation and numbering style as
the selected one, including those above it. Fewer than two options, or no selection marker, yields no prompt.
Options are capped at 9, with trailing "(esc)", "(tab)" or "(shift+tab)" removed.

#### Scenario: Numbered menu

- WHEN the screen shows "Do you want to proceed?" above `❯ 1. Yes`, `2. No` and an "Esc to cancel" footer
- THEN the result has question "Do you want to proceed?", options ["Yes", "No"] and selected 0

#### Scenario: Not a dialog

- WHEN the screen has no selection marker
- THEN no prompt is returned

### Requirement: Question extraction

The question SHALL be the nearest non-empty line ending in "?" within the 12 lines above the options; failing
that, the last "?" sentence of the nearest line containing one; failing that, the nearest line above. It SHALL be
truncated to 300 characters.

#### Scenario: Question mark line

- WHEN the lines above the options include a line ending in "?"
- THEN that line is the question

### Requirement: Blocked state exposure

While a job's pane reports status `blocked`, the job SHALL be in state `blocked` and carry the parsed `prompt`
(or null if parsing fails); the overview card for a blocked space reports the question in its `now` line.

#### Scenario: Job blocks

- WHEN the pane's status becomes blocked during a job
- THEN the job's state is `blocked` and its prompt is read once

### Requirement: Control endpoint

`POST /api/control` with `{pane, action, option}` SHALL send keys to the pane: `interrupt` and `deny` send
Escape, `approve` sends Enter, and `choose` moves the selection with Down/Up keys to option `option` (0-based)
and presses Enter. An unknown action, or a `choose` for a missing option, SHALL fail with an error (500). The
response is `{"ok": true, "job": <id or null>}`, or `{"ok": true, "chose": <label>}` for `choose`. An
`interrupt` marks the pane's current job as interrupted.

#### Scenario: Approve

- WHEN action is `approve`
- THEN Enter is sent to the pane

#### Scenario: Choose second option

- WHEN the first option is selected and action is `choose` with option 1
- THEN Down is sent once, then Enter, and the response names the chosen label

#### Scenario: Unknown action

- WHEN action is not one of interrupt, approve, deny, choose
- THEN the request fails with an error
