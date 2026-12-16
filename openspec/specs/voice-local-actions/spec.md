# Voice Local Actions

## Purpose

A voice user cannot tap the Tools, Ideas, or Review panels, so Drover MUST recognize a few spoken phrases and
answer them itself — capturing an idea, reading the review board, listing tools, and running a tool — instead
of forwarding them to the agent. These are handled before command resolution, and the server returns a
`{"spoken": ...}` response that the front end speaks and logs without starting an agent task.

## Requirements

### Requirement: Capture an idea by voice

When the spoken text begins with an idea phrase ("remember this idea", "note this idea", "save my idea",
"new idea: …", and similar), Drover SHALL store the remaining text as an idea with source `voice` and answer
with a spoken confirmation. When no idea text follows the phrase, Drover SHALL ask for it and store nothing.

#### Scenario: Idea captured

- WHEN the user says "remember this idea build a tide clock"
- THEN an idea "build a tide clock" is stored with source `voice` and Drover says "Saved that idea."

#### Scenario: No idea text

- WHEN the user says just "remember this idea"
- THEN nothing is stored and Drover asks what the idea is

### Requirement: Read the review board aloud

When the user asks for the review board ("review board", "what's ready to review", "anything to review",
"read me the review board"), Drover SHALL speak a summary of the ideas ready for review (those at least the
review threshold old and not yet closed), including a count still incubating, or say the board is empty.

#### Scenario: Empty board

- WHEN no ideas are waiting
- THEN Drover says the review board is empty

#### Scenario: Items ready

- WHEN one idea is old enough to review and one is still fresh
- THEN Drover says one idea is ready, reads it, and says one is still incubating

### Requirement: List tools aloud

When the user asks about tools ("my tools", "what tools do I have", "list tools", "which tools"), Drover SHALL
speak the number of tools and each tool's name and status, or say there are none registered.

#### Scenario: Tools listed

- WHEN two tools are registered
- THEN Drover says how many there are and names each with its status

### Requirement: Run a tool by voice

When the user says "run &lt;name&gt;" and the name matches a registered tool, Drover SHALL act on the tool's
`command`: a tool with a command is queued for the active space behind the usual spoken confirmation; a tool
without one is reported as informational with nothing sent. A "run …" phrase matching no tool SHALL fall
through to ordinary command resolution. The command SHALL be sent verbatim (never read as chat), and a harness
mismatch SHALL be surfaced in the confirmation first.

#### Scenario: Harness mismatch warns before running

- WHEN a tool declares `harness: "codex"` and the active space runs claude
- THEN the confirmation starts with a heads-up that the tool is made for codex but the space runs claude

#### Scenario: Unknown slash command for the active harness

- WHEN a tool has no declared harness and its slash command is absent from the active space's discovered catalog
- THEN the confirmation starts with a heads-up naming the harness, and the user may still confirm

#### Scenario: Run from the panel (non-spoken)

- WHEN the Tools panel Run button calls `POST /api/tools/run {pane, id}` and then again with `confirm: true`
- THEN the first call returns the confirmation and the second sends the command verbatim to the active space

#### Scenario: Runnable tool

- WHEN a tool "News digest" has a command and the user says "run news digest"
- THEN Drover asks the user to confirm running it before sending

#### Scenario: Not a tool

- WHEN "run simplify" matches no registered tool
- THEN it is resolved as a normal command, not a tool run
