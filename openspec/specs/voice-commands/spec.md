# Voice Commands

## Purpose

A voice user cannot see which slash commands or skills are available, so Drover MUST recognize a spoken
command, identify the most likely one from the catalog of the harness actually running in the pane, and read
it back for a spoken confirmation before sending it. The catalog is discovered from the harness at runtime —
never hardcoded — so each user's own skills and plugins work with no code changes.

## Requirements

### Requirement: Per-harness command discovery

The system SHALL build the command catalog for a pane from the harness running in that pane, discovered at
runtime, combining the harness's built-in commands with its discovered skills. The system SHALL NOT rely on a
hardcoded list of project- or user-specific commands.

#### Scenario: Discovered skill becomes a spoken command

- WHEN a Claude Code skill `my-plugin:build` is installed and the user speaks "my plugin build a todo app"
- THEN the system resolves it to `/my-plugin:build a todo app` as a confident match

#### Scenario: Built-in commands are always present

- WHEN the catalog for the `claude` harness is built
- THEN it includes the built-in commands such as `clear`, `compact`, `status`, `model`, `code-review`, and `simplify`

### Requirement: Confirmation before sending

The system SHALL read the resolved command back for a spoken yes/no before sending it, except for a small set
of read-only local commands. A confident match and an approximate (fuzzy) guess SHALL be distinguished in the
spoken prompt.

#### Scenario: Confident match

- WHEN the user speaks "code review"
- THEN the system resolves `/code-review` as confident and asks the user to confirm before sending

#### Scenario: Approximate guess

- WHEN the user speaks a near-miss such as "securty review"
- THEN the system resolves `/security-review` as a non-confident guess and asks the user to confirm it is the one they meant

### Requirement: Natural phrasing and bare names

The system SHALL match a command by its canonical name, by a phrase taken from the skill's own description, and
by the skill's bare name when that bare name is unambiguous across the catalog.

#### Scenario: Synonym phrase

- WHEN the user speaks "clean up this file"
- THEN the system resolves `/simplify`

#### Scenario: Unambiguous bare name

- WHEN only one catalog command ends in `:build` and the user speaks "build a todo app"
- THEN the system resolves that command (`/my-plugin:build a todo app`)

### Requirement: Argument handling

The system SHALL pass spoken text after the command name as arguments only for commands that take arguments
(namespaced plugin skills and a known arg-taking set), and SHALL drop trailing words for commands that take
none. Trailing politeness ("please", "thanks") SHALL be stripped.

#### Scenario: Command that takes no arguments

- WHEN the user speaks "cost, how much have we spent"
- THEN the system sends `/cost` with no arguments

#### Scenario: Command that takes a brief

- WHEN the user speaks "generate image of a red bird please"
- THEN the system sends `/generate-image of a red bird`

### Requirement: User-extensible recognition without code changes

The system SHALL merge extra spoken phrases from an optional local config file (`~/.config/herdr-voice/synonyms.json`
or `HV_SYNONYMS_FILE`) on top of the built-in phrases, and SHALL ignore a missing or malformed file without error.

#### Scenario: Local synonyms file present

- WHEN the local config maps `my-plugin:build` to `["spin up a project"]`
- THEN "spin up a project" resolves to `/my-plugin:build`

#### Scenario: Local synonyms file absent

- WHEN no local config file exists
- THEN recognition still works using the built-in phrases and no error is raised
