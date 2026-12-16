# Streaming Speech

## Purpose

Long agent turns write several text blocks before they finish. Drover tails the harness transcript while a job
waits for its reply and turns each new finished text block into a speakable segment that is synthesized at
once, so the user hears progress as it arrives rather than only at the end. Each block is spoken once.

## Requirements

### Requirement: Collecting the turn's text blocks

The system SHALL find the turn answering a job by locating, scanning backwards in the last 2 MiB of the
transcript, the newest human prompt that contains the first 80 characters of one of the job's texts. It SHALL
then collect every assistant text block after it, keyed `<entry uuid or timestamp>#<block index>`, in order. It
SHALL ignore sub-agent (sidechain) entries and stop at a different human prompt. When no matching prompt is
found it SHALL return no blocks.

#### Scenario: Text before and after a tool call

- WHEN the assistant writes a text block, calls a tool, then writes another text block
- THEN both blocks are returned, and only the one after the last tool call is in the final-reply set

#### Scenario: Helper agent chatter

- WHEN transcript entries are marked as sidechain
- THEN their text is not collected

### Requirement: Segments synthesized as they arrive

For each new block the system SHALL clean it into speakable text and, if any remains, append a numbered segment
to the job (index = its position), record `{i, speech, at}` in the job's public `segments` list with `at` the
seconds since the job was created, and start synthesizing it immediately in the background. A block that
cleans to nothing SHALL create no segment. When the job's engine is Kokoro and Kokoro is available, the segment
SHALL be synthesized in Kokoro parts; otherwise it SHALL be synthesized with Piper on a background thread, and
a failure there SHALL be logged without stopping later segments.

#### Scenario: Code-only block

- WHEN a block contains only a fenced code block
- THEN the segment text is the "(skipping some code)" note, and a block that cleans to empty creates no segment

#### Scenario: Piper segment

- WHEN the job engine is not Kokoro
- THEN the segment is synthesized with Piper in the background and its audio is served when ready

### Requirement: Each block is spoken once

The system SHALL remember which block keys it has already exposed and SHALL NOT expose them again. While the
turn is in progress, each new block SHALL become its own segment. When the turn has ended (final poll), only
blocks of the final reply (after the last tool call) that were not already spoken SHALL be added, joined into
one segment, and older unspoken progress text SHALL be dropped.

#### Scenario: Polling twice

- WHEN the transcript has not changed between polls
- THEN no new segments are created

#### Scenario: Final poll

- WHEN the turn ends and the final reply was not yet spoken, but an earlier progress block was also missed
- THEN only the final reply is added as a segment

### Requirement: Transcript watching

While the job is active and not interrupted, cancelled or already streamed to the end, the system SHALL poll
the newest transcript for the job's working directory roughly every 0.3 seconds. A poll SHALL be skipped when
the transcript path, size, modification time and the job's text count are all unchanged, unless it is final.
Polls SHALL be serialized with a lock, and an error in one poll SHALL be logged and not end the watch.

#### Scenario: Job cancelled

- WHEN the job is cancelled
- THEN the watcher stops polling

### Requirement: Serving a streamed segment

The system SHALL serve a segment at `GET /api/audio/<job>.wav?seg=N` as `audio/wav`, using the same engine,
part and fallback rules as other audio. A non-numeric or out-of-range `seg` SHALL give 404 `{"error": "no such
segment"}`. For a Piper segment still being synthesized the response SHALL wait up to 40 seconds for it. The
public job record SHALL omit audio and internal fields (those starting with `_`).

#### Scenario: Unknown segment

- WHEN a client requests `?seg=7` for a job with 2 segments
- THEN the response is 404 `no such segment`

#### Scenario: Segment still synthesizing

- WHEN a client requests a Piper segment before its audio is ready
- THEN the server waits up to 40 seconds for it, then responds with its audio
