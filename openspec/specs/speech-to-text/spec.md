# Speech To Text

## Purpose

Drover turns the user's recorded speech into text locally with faster-whisper, so the phone page can send
what was said to the agent. The transcriber converts any browser recording format to 16 kHz mono audio,
drops silence and noise, and filters out the phrases Whisper tends to invent on noise.

## Requirements

### Requirement: Local transcription endpoint

The system SHALL expose `POST /api/transcribe` taking the raw audio bytes as the request body and SHALL respond
with JSON `{"text": <transcript>}`. The temporary file suffix SHALL be chosen from the request `Content-Type`:
`.mp4` when it contains `mp4` or `m4a`, `.webm` when it contains `webm`, otherwise `.wav`. The audio SHALL be
decoded with `ffmpeg` to signed 16-bit, mono, 16 kHz PCM before transcription.

#### Scenario: Browser WebM recording

- WHEN the page posts a recording with `Content-Type: audio/webm`
- THEN the server decodes it as `.webm` and responds 200 with `{"text": "<what was said>"}`

#### Scenario: Safari MP4 recording

- WHEN the page posts a recording with `Content-Type: audio/mp4`
- THEN the server decodes it as `.mp4`

#### Scenario: Unknown content type

- WHEN the request has a content type naming neither mp4, m4a, nor webm
- THEN the server treats the bytes as `.wav`

### Requirement: Model and device selection

The system SHALL load the faster-whisper model lazily on first use and keep it for later requests. The model
name SHALL come from `HV_WHISPER_MODEL` (default `small.en`). The system SHALL run on CPU with `int8` compute
by default, and SHALL run on CUDA with `float16` only when `HV_WHISPER_DEVICE` is exactly `cuda`.

#### Scenario: Default configuration

- WHEN no `HV_WHISPER_*` variables are set
- THEN the model `small.en` is loaded on the CPU with `int8` compute

#### Scenario: GPU opt-in

- WHEN `HV_WHISPER_DEVICE=cuda` is set
- THEN the model is loaded on CUDA with `float16` compute

### Requirement: Transcription hint prompt

The system SHALL pass an initial prompt to Whisper so domain words are spelled correctly. The prompt SHALL
default to `Claude, herdr, workspace, repo, commit, pull request, worktree.`, SHALL be replaceable with
`HV_WHISPER_PROMPT`, and SHALL have the contents of `HV_WHISPER_HINTS` appended when that variable is set.

#### Scenario: Extra vocabulary

- WHEN `HV_WHISPER_HINTS` is set to project names
- THEN those names are appended to the default prompt used for every transcription

### Requirement: Silence, noise and hallucination filtering

The system SHALL return an empty string for audio shorter than 0.3 seconds (fewer than 4800 samples at 16 kHz).
Transcription SHALL use Whisper's voice-activity filter and SHALL discard segments whose `no_speech_prob` is
0.7 or higher. After joining the remaining segments, the system SHALL return an empty string when the
lowercased text, reduced to letters a-z and spaces, equals one of Whisper's known noise inventions: "thank
you", "thanks", "thanks for watching", "thank you for watching", "you", "bye", "so", "uh", "um", "hmm", "the
end", or "subtitles by the amaraorg community".

#### Scenario: Too-short clip

- WHEN the decoded audio is under 0.3 seconds
- THEN the transcript is empty and the model is not run

#### Scenario: Whisper hallucinates on road noise

- WHEN Whisper returns "Thank you." for a clip with no real speech
- THEN the response text is the empty string

#### Scenario: Real speech passes through

- WHEN Whisper returns "Thank you for the summary" for spoken audio
- THEN the text is returned unchanged, because only exact matches are discarded

### Requirement: Serialized model use

The system SHALL hold a lock around model inference so only one transcription runs on the model at a time.

#### Scenario: Two simultaneous requests

- WHEN two transcription requests arrive at once
- THEN their inference runs one after the other, not concurrently
