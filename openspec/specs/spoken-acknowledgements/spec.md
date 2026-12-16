# Spoken Acknowledgements

## Purpose

After the user sends a request the agent may take a while, so Drover can instantly play a short canned phrase
such as "On it." to show it heard. The phrases are pre-synthesized per voice engine so playback is immediate.

## Requirements

### Requirement: Phrase categories

The system SHALL define acknowledgement phrases in four categories: `question`, `command`, `status` and
`comment`. The page chooses the category. The phrases SHALL avoid "OK"/"Okay" because it sounds wrong in the
voices.

#### Scenario: Categories available

- WHEN the acknowledgement bank is fully built
- THEN the manifest lists phrases under question, command, status and comment, each with an id of the form category plus index

### Requirement: Bank built in memory per engine

The system SHALL synthesize each phrase once per engine in a background thread, starting on first use for that
engine (and warmed at server start for the default engine). The bank SHALL be kept in memory only, nothing is
cached on disk, and a restart regenerates it. A phrase whose synthesis fails SHALL be skipped. The engine is
`kokoro` when requested, otherwise `piper`; when unspecified it is the `HV_TTS` setting (default `piper`).

#### Scenario: First request starts the build

- WHEN the manifest is requested for an engine with no bank yet
- THEN a background build starts and the manifest lists only the acks ready so far, with `total` the number of defined phrases

#### Scenario: Engine defaults

- WHEN no engine is given and HV_TTS is unset
- THEN the engine is piper

### Requirement: Acknowledgement endpoints

`GET /api/acks?engine=` SHALL return `{engine, total, acks}` where acks maps each category to a list of `{id,
text}`. `GET /api/ack/<id>.wav?engine=` SHALL return the audio as `audio/wav` with
`Cache-Control: private, max-age=3600`, or 404 `{"error": "not ready"}` when the id is not yet synthesized.

#### Scenario: Fetch ready ack

- WHEN the page requests the wav of an id that appears in the manifest
- THEN it receives the audio with a one hour private cache header

#### Scenario: Ack not ready

- WHEN the page requests an id that has not been synthesized
- THEN the response is 404 "not ready"
