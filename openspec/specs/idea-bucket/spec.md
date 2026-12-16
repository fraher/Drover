# Idea Bucket

## Purpose

A place to capture ideas by voice or chat and keep them for later review. Ideas are user data, stored outside
the repo in a per-user JSON file (default `~/.local/share/herdr-voice/ideas.json`, override `HV_IDEAS_FILE`);
its parent directory is created on first write. Capture, review, comment and rating are operator-driven —
nothing is scheduled and no experiment runs on its own.

## Requirements

### Requirement: Capture an idea

`POST /api/ideas` with `{text, source}` SHALL append `{id, text, source, created, status:"new"}` to `ideas.json`
and return it. The id is 12 hex characters; `created` is a local ISO timestamp with offset. Text is trimmed;
empty text is rejected "text is required", text over 2000 characters "text is too long" (HTTP 400). A source other
than `voice` or `chat` SHALL be stored as `chat`.

#### Scenario: Valid idea

- WHEN text "build a tide clock" with source "voice" is posted
- THEN the stored idea has status `new` and source `voice`

#### Scenario: Unknown source

- WHEN source is "email"
- THEN the stored source is `chat`

#### Scenario: Empty text

- WHEN text is blank
- THEN the response is 400

### Requirement: List ideas

`GET /api/ideas` SHALL return the whole document (`{"ideas": [...]}`, including any extra keys); a missing file
yields `{"ideas": []}`; other errors yield 500.

#### Scenario: No file

- WHEN `ideas.json` does not exist
- THEN the list is empty

### Requirement: Atomic writes

Writes SHALL be serialised by a lock and done by writing a temp file then renaming it over `ideas.json`.

#### Scenario: Concurrent adds

- WHEN two ideas are added
- THEN both are present afterward

### Requirement: Comments, potential and status

The system SHALL support these operations:

- `POST /api/ideas/comment {id,text}` appends `{text, at}` to the idea's comments (text required, max 2000) and
  moves status `new` to `reviewing`.
- `POST /api/ideas/potential {id,rating,note}` sets `potential` to `{rating, note, at}` where rating is `low`,
  `medium` or `high` (case-insensitive, stored lower-case) and the note is truncated to 2000; `new` becomes `reviewing`.
- `POST /api/ideas/status {id,status}` sets status to one of `new`, `reviewing`, `approved`, `rejected`, `dead_end`.

An unknown id yields "idea not found", and invalid values yield an error, all as HTTP 400.

#### Scenario: Comment promotes status

- WHEN a comment is added to a `new` idea
- THEN its status becomes `reviewing`

#### Scenario: Bad rating

- WHEN rating is "huge"
- THEN the request is rejected

#### Scenario: Bad status

- WHEN status is "done"
- THEN the request is rejected "invalid status"
