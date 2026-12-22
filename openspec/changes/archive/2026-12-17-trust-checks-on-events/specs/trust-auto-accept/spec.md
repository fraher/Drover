## ADDED Requirements

### Requirement: Event-driven checks

The system SHALL decide when to check a pane from herdr's event stream rather than by polling. It SHALL watch each
newly detected `claude`, `codex` or `agy` pane's status until the pane is first idle, working or done, and only a
change to blocked SHALL read that pane's screen and apply the rule. A pane idle, working or done since its agent
started SHALL NOT be read again. A `codex` pane's watch SHALL also match Codex's trust question on screen.

#### Scenario: New pane turns blocked

- **WHEN** herdr detects a new `claude` pane and its status changes to blocked
- **THEN** that pane's screen is read and the folder-trust rule is applied to it

#### Scenario: Other status changes

- **WHEN** a watched pane's status changes to unknown
- **THEN** no screen is read

#### Scenario: Past startup

- **WHEN** a pane has been idle, working or done since its agent started and later turns blocked
- **THEN** its screen is not read

#### Scenario: Codex trust question

- **WHEN** a newly detected `codex` pane shows "Trust this folder?" while herdr does not report it blocked
- **THEN** that pane is checked under the same rule

### Requirement: Startup scan and fallback

When herdr's event subscription starts, the system SHALL scan herdr's agent list once under the same rule. While
the subscription cannot be opened or has dropped, it SHALL reconnect with growing waits, scan every 60 seconds, and
log the switch to and from this fallback.

#### Scenario: Already blocked at startup

- **WHEN** Drover starts while a pane is blocked on a folder-trust dialog
- **THEN** one scan of herdr's agent list checks it under the same rule

#### Scenario: Subscription down

- **WHEN** herdr's event subscription cannot be opened or drops
- **THEN** the switch is logged, Drover retries with growing waits and scans every 60 seconds, and logs again when
  the subscription is back
