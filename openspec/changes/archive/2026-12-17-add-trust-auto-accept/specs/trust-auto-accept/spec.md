## Purpose

Answer a harness's folder-trust dialog on the user's behalf, but only when another pane of the same harness in the
same project already works in that folder or a parent of it, and tell the user each time it does.

## ADDED Requirements

### Requirement: Folder-trust dialog recognition

The system SHALL treat a pane's screen as a folder-trust dialog only when the pane's harness has a known trust
pattern, that harness's trust question appears in the lines just above the menu, and the menu's options are
exactly one of the harness's "yes, trust" labels plus only its known "no" labels. Any other prompt SHALL NOT match.

#### Scenario: Claude Code trust dialog

- **WHEN** a `claude` pane shows "Quick safety check: Is this a project you created or one you trust?" above the
  options "No, exit" and "Yes, I trust this folder" with an "Enter to confirm" footer
- **THEN** it is recognised as a folder-trust dialog with "Yes, I trust this folder" as the yes option

#### Scenario: Look-alike prompt

- **WHEN** a pane shows a permission or question menu whose options are not exactly the harness's trust labels
  (for example "Yes", "Yes, and don't ask again", "No", or a menu with an extra option)
- **THEN** it is not a folder-trust dialog and nothing is sent to the pane

#### Scenario: Unknown harness

- **WHEN** the pane's agent is not `claude`, `codex` or `agy`
- **THEN** no screen of that pane is treated as a folder-trust dialog

### Requirement: Trusted pane in the same project

The system SHALL accept a folder-trust dialog only when the same herdr workspace holds a different pane of the same
harness whose status is idle, done or working and whose own screen is not a folder-trust dialog. Only panes herdr
reports as blocked or unknown SHALL be checked for a trust dialog.

#### Scenario: Different workspace

- **WHEN** the only pane that trusts the folder is in another workspace
- **THEN** the dialog is left for the user

#### Scenario: Different harness

- **WHEN** the only other pane in the workspace runs a different harness
- **THEN** the dialog is left for the user

#### Scenario: Other pane also at its trust dialog

- **WHEN** the other pane of the same harness is blocked on, or shows, its own folder-trust dialog
- **THEN** neither dialog is accepted

### Requirement: Folder relation

The trusted pane's working folder, as herdr reports it and resolved (symlinks and `..` followed), SHALL be the
blocked pane's resolved folder or a parent of it, and SHALL be inside the home folder and not the home folder
itself. If the dialog names a workspace or repository folder, that folder SHALL agree with these checks.

#### Scenario: Parent folder

- **WHEN** the trusted pane works in `~/repos/app` and the blocked pane in `~/repos/app/sub`
- **THEN** the dialog is accepted

#### Scenario: Different folder

- **WHEN** the trusted pane works in `~/repos/other` and the blocked pane in `~/repos/app`
- **THEN** the dialog is left for the user

#### Scenario: Home folder is not enough

- **WHEN** the only trusted pane works in the home folder itself
- **THEN** the dialog is left for the user

#### Scenario: Dialog names another folder

- **WHEN** the dialog shows a workspace folder that is not the blocked pane's folder, or a repository folder that
  is not inside the trusted pane's folder
- **THEN** the dialog is left for the user

### Requirement: Answering the dialog

The system SHALL move the selection to the yes option with Down or Up keys, re-read the screen, and press Enter only
if the same dialog is still shown with the yes option selected. If that check fails it SHALL NOT press Enter. A
pane SHALL be answered at most once a minute.

#### Scenario: Navigate then confirm

- **WHEN** "No, exit" is selected and "Yes, I trust this folder" is the next option
- **THEN** Down is sent once, the screen is re-read, and Enter is sent after the yes option is seen selected

#### Scenario: Selection not confirmed

- **WHEN** after navigating, the re-read screen does not show the yes option selected
- **THEN** Enter is not sent

### Requirement: Notice and log

Each acceptance SHALL write a line to the server log naming the pane, harness, folder and the trusted pane, and
SHALL raise a notice event in the workspace (shown under "App" in that space's chat and spoken where unsolicited
events are spoken) saying which pane and folder were trusted and why.

#### Scenario: Notice after accepting

- **WHEN** a trust dialog is accepted
- **THEN** a notice event for the workspace's space names the pane, the folder and the pane that already trusts it

### Requirement: Auto-trust setting

The `auto_trust` setting (`HV_AUTO_TRUST`, choices `on` and `off`, default `on`, no restart) SHALL turn the
behaviour off: with it `off`, no pane's screen is checked for a trust dialog and nothing is sent.

#### Scenario: Turned off

- **WHEN** `auto_trust` is `off` and a pane is blocked on a trust dialog that would otherwise be accepted
- **THEN** no keys are sent and the dialog is left for the user
