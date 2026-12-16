# Edge Glow

## Purpose

A soft glow hugging the screen edges tells the user, without reading, what Drover is doing. The body's `data-state`
attribute drives both the glow and the status word and caption. Browser-side; verified manually.

## Requirements

### Requirement: Seven states

The front end SHALL set `body[data-state]` to exactly one of `idle`, `listening`, `thinking`, `speaking`, `muted`,
`blocked`, `error`, with status words Ready, Listening, Thinking, Speaking, Muted, Needs approval and "Something
broke". The glow element is a fixed, non-interactive full-screen inset box-shadow.

#### Scenario: Listening

- WHEN the mic is capturing an utterance
- THEN the state is listening and a red edge glow pulses

### Requirement: State precedence

State SHALL be chosen in this order: capturing (listening); transcribing (thinking); audio suspended while a reply
is current (error "Audio paused"); a reply playing (speaking); the active job blocked (blocked); an active job
(thinking); an error message (error); then the visible project's own agent status (blocked, working as thinking),
otherwise muted or idle.

#### Scenario: Approval needed

- WHEN the active job reports blocked
- THEN the state is blocked and the caption says the agent needs approval, "approve" or "deny"

#### Scenario: Other panes do not glow

- WHEN a different project is working
- THEN the visible project's glow follows only its own status

### Requirement: Visual treatment per state

Each state SHALL have its own edge color: listening red, thinking orange, speaking green, blocked amber, error
light red (static), muted a faint grey, idle none. Listening, thinking, speaking and blocked SHALL pulse at
different periods (1.5, 2.1, 2.4 and 1.8 s).

#### Scenario: Idle

- WHEN the state is idle
- THEN no glow is drawn

### Requirement: Demo preview

The URL hash `#demo=<state>` SHALL force a state for previewing, with caption "Demo preview".

#### Scenario: Preview

- WHEN the page loads with `#demo=thinking`
- THEN the thinking state is shown regardless of real activity
