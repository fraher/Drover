# Text To Speech

## Purpose

Drover reads agent replies and short phrases aloud. Piper is the default offline voice; Kokoro is an optional
higher-quality voice run as a separate worker process, and any Kokoro failure falls back to Piper. Audio is
levelled for phone speakers and cached so repeated text is never synthesized twice.

## Requirements

### Requirement: Engine selection

The system SHALL choose the engine as `kokoro` only when the requested engine name (trimmed, lowercased) is
`kokoro`; every other value SHALL select `piper`. When a request names no engine, the default SHALL be taken
from `HV_TTS` (default `piper`).

#### Scenario: Default engine

- WHEN `HV_TTS` is unset and a request names no engine
- THEN Piper is used

#### Scenario: Unknown engine name

- WHEN a request asks for engine `festival`
- THEN Piper is used

### Requirement: Piper synthesis with phone-safe levelling

The system SHALL synthesize with the Piper voice at `HV_PIPER_VOICE` (default `voices/en_US-amy-medium.onnx`
under the repo), loaded lazily, and return a mono 16-bit WAV. It SHALL scale the peak to `HV_HEADROOM` (default
0.6), apply a gentle tanh soft clip, and fade the first and last 10 ms so speakers do not pop.

#### Scenario: Loud Piper output

- WHEN Piper renders audio up to full scale
- THEN the returned WAV peaks near 0.6 of full scale with no hard clipping

### Requirement: Optional Kokoro worker

The system SHALL talk to Kokoro through a separate worker process (`kokoro_worker.py`) run with the python of
`HV_KOKORO_DIR` (default `~/.local/share/herdr-voice/kokoro`), exchanging JSON lines over stdin and stdout.
Kokoro SHALL count as available only when `venv/bin/python` and `kokoro-v1.0.onnx` exist in that directory.
The voice SHALL be `HV_KOKORO_VOICE` (default `af_heart`). The worker SHALL be started on demand, with a 90
second start timeout and a 60 second per-request timeout after which it is killed. After a failed start the
system SHALL not retry for 60 seconds. The worker SHALL be stopped after `HV_KOKORO_IDLE` seconds idle
(default 1800). Kokoro output SHALL use a fixed gain of 0.7, a soft clip and 8 ms edge fades, so chunks match
in level.

#### Scenario: Kokoro not installed

- WHEN the Kokoro directory lacks the venv python or model file
- THEN starting the worker fails with "kokoro not installed" and speech falls back to Piper

#### Scenario: Worker idle

- WHEN no Kokoro request has been made for more than `HV_KOKORO_IDLE` seconds and the reaper runs
- THEN the worker process is killed and restarted on the next request

### Requirement: Fallback and caching

`tts(text, engine)` SHALL return the WAV and the engine actually used. When Kokoro fails, the system SHALL log
the error and synthesize with Piper instead. Finished audio SHALL be kept in an LRU cache keyed by a hash of
engine and text, bounded to 96 entries and 60 MiB, and a cache hit SHALL return the stored audio and engine
without synthesizing. Empty audio SHALL NOT be cached.

#### Scenario: Repeated reply

- WHEN the same text is requested twice with the same engine
- THEN the second call returns the cached WAV

#### Scenario: Kokoro crash

- WHEN the Kokoro worker raises an error for a request
- THEN the result is Piper audio and the reported engine is `piper`

### Requirement: Say endpoint

The system SHALL expose `POST /api/say` with JSON `{"text": ..., "engine": ...}` and SHALL respond with
`audio/wav`. The text SHALL be trimmed and cut to 300 characters, and results SHALL be memoized per (text,
engine) with the memo cleared once it exceeds 64 entries.

#### Scenario: Long text

- WHEN the posted text is 500 characters
- THEN only the first 300 characters are spoken

### Requirement: Preparing a reply for speech

The system SHALL speak only the contents of `<speak>...</speak>` blocks when a reply has them (joined by blank
lines), and the whole reply otherwise; the `<speak>` tags SHALL be removed from the displayed text, and if
nothing else is left the spoken text SHALL be shown. Text to be spoken SHALL be cleaned of: code blocks
(replaced by "(skipping some code)"), inline SVG, iframes, interactive markers, HTML comments, images and image
paths, HTML tags, and table rows; local-file links SHALL become their title (never a path), other links their
text, and URLs the words "a link". Markdown headings, quotes and bullets SHALL become sentences, emphasis and
code ticks SHALL be removed, and "→", "—" and "·" SHALL be spoken as "to" and commas. Text longer than
`HV_SPEAK_LIMIT` (default 1200) characters SHALL be cut at the last sentence end after the halfway point (or
hard-cut) and followed by "That's the short version. Ask me if you want the rest."

#### Scenario: Speak block

- WHEN a reply is "Here is the full table. <speak>Done, three files changed.</speak>"
- THEN the display text omits the tags and the spoken text is "Done, three files changed."

#### Scenario: Code and URLs

- WHEN a reply contains a fenced code block and the URL https://example.com
- THEN the speech says "(skipping some code)" and "a link"

#### Scenario: Over the limit

- WHEN the cleaned text exceeds the limit
- THEN it is shortened and ends with the "short version" sentence

### Requirement: Audio endpoint and engine fallback

The system SHALL serve job audio as `audio/wav` from `/api/audio/<job>.wav` (and event audio from
`/api/event-audio/<id>.wav`), honouring `?engine=` and `?part=`. For Kokoro with speech present, the text SHALL
be split into ordered parts synthesized in the background, `?part=N` SHALL select a part (default 0, invalid
values read as 0, out-of-range gives 404 "no such part"), and the response SHALL carry `X-HV-Parts` and
`X-HV-Engine`. When a Kokoro part is not ready within 40 seconds or failed, that part SHALL be synthesized
with Piper. For Piper the response SHALL carry `X-HV-Parts: 1` and `X-HV-Engine: piper`.

#### Scenario: Part out of range

- WHEN a Kokoro request asks for `part=9` of a 3-part reply
- THEN the response is 404 with `{"error": "no such part"}`

#### Scenario: Slow Kokoro part

- WHEN a part is still unsynthesized after 40 seconds
- THEN Piper audio is returned for that part and `X-HV-Engine` is `piper`

### Requirement: Chunking for Kokoro

The system SHALL split text into sentence-aligned chunks with a growing size limit: the first chunk ends after
a sentence once it holds at least 6 words (limit 14), and each later chunk may hold up to 1.8 times the words
of the previous chunk, clamped to between 18 and 70 words. A sentence longer than 90 words SHALL be split at
commas, semicolons and colons into pieces of at most 70 words.

#### Scenario: Short reply

- WHEN the text is "Done. All good."
- THEN it is returned as the single chunk "Done. All good."

#### Scenario: Growing chunks

- WHEN a long multi-sentence text is chunked
- THEN no sentence is split and later chunks may be larger than earlier ones, up to 70 words

### Requirement: Voice samples

The system SHALL list preview voices at `GET /api/voice-samples` as `[{"name", "label"}]` in a fixed order, and
SHALL serve `GET /api/voice-sample/<name>.mp3` as `audio/mpeg` only for names in that fixed allowlist whose
file exists in `HV_VOICE_SAMPLE_DIR`, else 404.

#### Scenario: Unknown sample

- WHEN a client requests `/api/voice-sample/other.mp3`
- THEN the response is 404 `{"error": "not found"}`
