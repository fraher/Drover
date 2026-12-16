# Audio Playback

## Purpose

Spoken replies arrive as chunked WAV audio. The v3 front end plays them with the Web Audio API so that many chunks
of one reply join into a single smooth stream without clicks, gaps or low-frequency buzz. This is browser-side
behavior and is verified manually, not by Python unit tests.

## Requirements

### Requirement: Sample-accurate scheduling

The front end SHALL play each piece of audio as an `AudioBufferSource` started at an exact time on the audio clock
(never main-thread timers), no earlier than `currentTime + 0.02 s`. Consecutive chunks of one reply SHALL start at
the previous chunk's end plus a `0.04 s` gap.

#### Scenario: Stitched reply

- WHEN a reply arrives as several chunks
- THEN each is scheduled at the previous end plus 0.04 s so they play as one stream

### Requirement: Per-chunk fades

Each scheduled chunk SHALL pass through its own gain node that ramps from 0 to 1 over a short fade (`12 ms` by
default, `6 ms` for streamed chunks) at its start and back to 0 at its end, to remove clicks at seams. Silence at
chunk edges SHALL be trimmed (threshold `0.004`, keeping `8 ms` before and `30 ms` after the audible part).

#### Scenario: No seam click

- WHEN two chunks are joined
- THEN each fades in and out at its edges rather than starting or ending at full amplitude

### Requirement: Output high-pass filter

All output SHALL pass through a `highpass` biquad filter at `90 Hz` (Q `0.5`) before the analyser and destination,
removing DC offset and sub-bass thump from chunk seams (the buzz heard on long replies) without affecting voice
frequencies.

#### Scenario: Long reply

- WHEN a long stitched reply plays
- THEN the signal is high-passed at 90 Hz so no low buzz is audible

### Requirement: Stopping and barge-in

Stopping playback SHALL ramp each live source's fade gain to zero (time constant 6 ms) and stop it about 40 ms
later, and SHALL abort the rest of a chunked reply. Talking over a reply SHALL duck output gain to `0.15` rather
than stop it until the speech is confirmed.

#### Scenario: Tap to stop

- WHEN the user taps the orb while a reply is speaking
- THEN playback fades out quickly and the remaining chunks are discarded

### Requirement: Audio unlock and resume

The front end SHALL start a silent one-sample buffer from a user gesture to unlock iOS playback and SHALL attempt
`resume()` whenever the context is not running; if it stays suspended while audio is expected the state is shown
as an error ("Audio paused", tap anywhere to resume).

#### Scenario: Suspended context

- WHEN the AudioContext is not running while a reply is current
- THEN the UI shows the error state with "Tap anywhere to resume the audio."
