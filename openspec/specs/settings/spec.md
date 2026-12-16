# Settings

## Purpose

Give the operator one place — a config file the app reads and writes through a Settings panel — to configure
Drover without editing source or exporting environment variables. Every user-facing knob resolves the same way,
defaults are neutral so nothing personal ships, and the API is honest about what a value's source is and whether a
change takes effect immediately or only on restart.

## Requirements

### Requirement: Layered resolution

Each setting SHALL resolve in the order: its environment variable (the `HV_*` name), then the config file
(`~/.config/herdr-voice/config.json`, override `HV_CONFIG_FILE`), then a built-in default. An environment variable
that is unset or blank SHALL be treated as not set and fall through to the config file. A missing or invalid config
file SHALL be treated as empty and SHALL NOT raise.

#### Scenario: Environment wins

- WHEN `HV_PORT=9999` is set and the config file has `port` = 9001
- THEN the effective port is 9999 with source `env`

#### Scenario: Config beats default

- WHEN no `HV_PARENT_AGENT` is set and the config file has `parent_agent` = `codex`
- THEN the effective default assistant is `codex` with source `config`

#### Scenario: Blank environment falls through

- WHEN `HV_NEWS_HOST` is present but empty and the config file sets a news host
- THEN the config file's value is used

### Requirement: Neutral defaults

Built-in defaults SHALL NOT contain any personal folder. In particular the project-folder and audio-folder
settings SHALL default to empty, leaving those features inactive until the operator adds folders.

#### Scenario: Folders off by default

- WHEN there is no environment variable and no config entry for file or audio roots
- THEN both resolve to an empty list and file sharing / latest-audio are inactive

### Requirement: Settings document

`GET /api/settings` SHALL return, for every setting, its `key`, `label`, `help`, `group`, `type`, effective
`value`, `source` (`env` | `config` | `default`), `restart` flag, `choices` (when enumerated), and `env_locked`
(true when the source is `env`). It SHALL NOT return the auth token or any secret.

#### Scenario: Effective values with provenance

- WHEN the client requests `/api/settings`
- THEN each setting carries its effective value, source, restart flag, and env-lock flag, and no secret appears

### Requirement: Saving settings

`POST /api/settings` SHALL accept a JSON map of `{key: value}`, validate each against its type and choices, write
the merged config atomically (temp file then rename, parent directory created, mode `0600`), reload the in-memory
config, apply the live (non-restart) settings immediately, and return the new settings document. An unknown key or
an invalid value SHALL yield HTTP 400 and leave the config unchanged. Keys not included SHALL be preserved. The
endpoint is authenticated like other POSTs.

#### Scenario: Save applies live

- WHEN the client posts a new default assistant and a project folder
- THEN the config file is updated, the running server uses them without a restart, and the response reflects them

#### Scenario: Invalid value rejected

- WHEN the client posts a voice engine that is not an allowed choice
- THEN the response is 400 and the config file is unchanged

#### Scenario: Partial save preserves other keys

- WHEN the client posts only one setting
- THEN other keys already in the config file are left intact

### Requirement: Restart-versus-live and environment lock

The settings document SHALL mark as needing a restart those settings bound once at startup — the port, the public
host, and the transcription model and device — and SHALL mark the rest as live. A setting whose environment
variable is set SHALL be reported as `env_locked`; a saved value for such a setting MAY be stored (so it applies if
the variable is later removed) but SHALL NOT change the effective value while the variable is set.

#### Scenario: Restart flags

- WHEN the client reads the settings document
- THEN the port, public host, whisper model and whisper device are flagged `restart`, and folders, assistant, voice, vocabulary and news host are not

#### Scenario: Environment-locked setting

- WHEN `HV_PARENT_AGENT` is set and the client saves a different default assistant
- THEN the document still shows the environment value with `env_locked` true
