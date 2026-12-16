# Finished Audio

## Purpose

Let the phone play the newest audio file a skill produced (for example a podcast or narration) without knowing where it was saved.

## Requirements

### Requirement: Search roots

The system SHALL search the folders from the `audio_roots` setting (see the Settings capability: `HV_AUDIO_ROOTS`
— absolute folders separated by `os.pathsep` — then the config file, then the built-in default). The built-in
default is EMPTY, so the feature is inactive until the operator adds folders, keeping any personal path out of the
shipped repo. Missing roots are skipped. The search is to depth 8, skips `node_modules`, `.venv`, `.git` and the
Drover repo itself, and considers only `*.mp3` and `*.m4a` files larger than 200 KB. The most recently modified
file wins.

#### Scenario: Newest wins

- WHEN two qualifying files exist
- THEN the newer one is reported

#### Scenario: Nothing found

- WHEN no file qualifies
- THEN `/api/latest-audio` answers 404 `{"error": "no recent audio"}`

### Requirement: Title and metadata

`GET /api/latest-audio` SHALL return `{title, age_hours, type}` without the filesystem path. The title is the file
stem with `_`/`-` turned into spaces, or, if a path component starts with `order-`, that component with the
`order-<n>-` prefix removed. `type` is `audio/mpeg` for `.mp3`, `audio/mp4` for `.m4a`, `audio/wav` for `.wav`
(default `audio/mpeg`). `age_hours` is rounded to 1 decimal.

#### Scenario: Order folder title

- WHEN the file is under `order-12-weekly-brief/`
- THEN the title is "weekly brief"

### Requirement: Fetch the bytes

`GET /api/latest-audio.bin` SHALL return the bytes of the same newest file with its content type.

#### Scenario: Download

- WHEN `/api/latest-audio.bin` is requested and a file exists
- THEN the body is that file's content
