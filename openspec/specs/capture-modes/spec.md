# Capture Modes

## Purpose

The user talks to Drover through one orb in one of three capture modes, chosen in settings and remembered. Mic audio
is captured on the audio thread and sent as 16 kHz WAV for transcription. In hands-free mode a voice-activity
detector with echo guards decides when the user starts and stops. Browser-side; verified manually.

## Requirements

### Requirement: Three modes

The front end SHALL offer `hold` (press and hold the orb, release to send), `tap` (tap to start, tap again to send)
and `hands` (hands-free, always listening). The mode SHALL persist in localStorage (default `tap`) and MAY be set
from the URL hash `#mode=hold|tap|hands`. A mode change SHALL cancel any capture in progress; leaving hands-free
SHALL close the mic.

#### Scenario: Hold mode

- WHEN the user presses and holds the orb then releases
- THEN capture begins on press and the utterance is finished on release

#### Scenario: Tap mode

- WHEN the user taps the orb, speaks, and taps again
- THEN the first tap starts capture and the second finishes it

#### Scenario: Hands-free mode

- WHEN the mode is hands and the mic is open
- THEN capture starts and ends automatically from voice activity

### Requirement: Audio-thread capture

The front end SHALL open the mic with echo cancellation, noise suppression and auto gain, using an `AudioWorklet`
processor (`hv-capture`, 2048-sample blocks) and falling back to a `ScriptProcessor` only if the worklet fails. If
the mic does not start within 8 seconds or is denied, the UI SHALL show an error and a tap SHALL retry. A lost mic
track SHALL be reopened automatically in hands-free mode.

#### Scenario: Mic blocked

- WHEN microphone permission is denied
- THEN an error asks the user to allow mic access in Safari settings

### Requirement: Minimum utterance and encoding

A finished capture SHALL be encoded as 16 kHz mono WAV. Hold and tap captures shorter than 450 ms and hands-free
captures with under 250 ms of voiced audio SHALL be discarded as "too short" and not sent. A 0.45 s pre-roll ring
is prepended to hands-free utterances.

#### Scenario: Accidental tap

- WHEN a tap-mode capture lasts under 450 ms
- THEN nothing is sent and "Too short." is flashed

### Requirement: Hands-free voice detection with echo guards

In hands-free mode the detector SHALL start an utterance when RMS exceeds an adaptive threshold (at least `0.012`,
3.2x the learned noise floor) for 170 ms, and end it after a silence pause plus extra time as the utterance grows
longer. While the app's own audio is playing or just ended (800 ms tail), thresholds SHALL be raised from a learned
echo coefficient, the required duration rises to 350 ms, and the coefficient adapts. No new listening SHALL start
within 1.5 s after a too-short capture or 2 s after an empty transcript. Speaking over a reply ducks it.

#### Scenario: Own voice does not trigger

- WHEN a reply is playing and the mic hears only its echo
- THEN the raised threshold prevents a new utterance from starting

### Requirement: Clear voice on iOS

With the clear-voice setting on (default) in hands-free mode, the front end SHALL release the mic while a reply
speaks so iOS routes playback to the loud speaker, then reopen it when the reply ends. Turning it off keeps the mic
open for mid-sentence barge-in.

#### Scenario: Reply in hands-free

- WHEN a reply starts speaking with clear voice on
- THEN the mic is released and reopened when the reply finishes

### Requirement: Mute

Mute SHALL close the mic and block capture, persisted in localStorage, and unmuting in hands-free mode SHALL reopen
the mic.

#### Scenario: Muted press

- WHEN the user presses the orb while muted
- THEN a "Muted. Tap Unmute to talk." message is shown and nothing is captured
