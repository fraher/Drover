# Unsolicited Replies

## Purpose

An agent may finish work the user did not just request through a job, for example a background subagent
waking the main agent or a task typed in the terminal. A watcher notices these completions and surfaces the new
reply as a spoken event, without ever replaying something already delivered.

## Requirements

### Requirement: Watcher detects unsolicited completions

The system SHALL poll the agent list once per second and track each pane that is `working` or `blocked`. When a
tracked pane has been `idle` or `done` for two consecutive polls, the system SHALL treat the work as finished and
try to emit an event, unless the pane is covered by an active job, is finishing a job, or was covered during the
run (and has no pending background work).

#### Scenario: Terminal-typed task finishes

- WHEN a pane with no job goes working then stays idle for two polls
- THEN the system tries to emit an event for the reply since the work began

#### Scenario: Job-covered pane

- WHEN a pane's work was covered by a job in an active state
- THEN no event is emitted, because the job delivers the reply

#### Scenario: Brief idle blip

- WHEN a pane is idle for only one poll before working again
- THEN no event is emitted and the idle count resets

### Requirement: Background wake-up polling

For panes with background work pending, the system SHALL check the transcript at most every 3 seconds for a
new reply and emit an event for it, even when herdr never reports a clean working-to-idle change. Pending
entries SHALL expire after one hour.

#### Scenario: Wake-up reply

- WHEN a pane with background work pending gets a new transcript reply that was not delivered
- THEN an event is emitted for it

### Requirement: No duplicate delivery

An event SHALL be built only from reply text after the last delivered mark for the pane, SHALL record a new
delivered mark, and SHALL be skipped when there is no reply or no speech. Event emission SHALL be serialized
by a lock. Events SHALL carry id, pane, workspace, speech, reply, created time and audio, and events older than
three hours SHALL be dropped.

#### Scenario: Already delivered reply

- WHEN the only reply found was already delivered for the pane
- THEN no event is created

### Requirement: Events endpoint and visibility

`GET /api/events?pane=&since=` without a `since` parameter SHALL return no events and the server clock as
`now`. With `since`, it SHALL return events created after that time, oldest first, without audio fields. `since`
SHALL be a numeric timestamp or an event id (resolved to that event's creation time, or 0 if unknown). An event
SHALL be visible to the asking pane only when it came from that pane, except that the orchestrator's pane sees
events from every pane. Event audio is served from `/api/event-audio/<id>.wav`.

#### Scenario: First poll

- WHEN the page polls `/api/events` without `since`
- THEN it receives an empty list and `now`

#### Scenario: Isolation between panes

- WHEN a non-orchestrator pane asks for events
- THEN it receives only events whose pane is its own

#### Scenario: Orchestrator sees all

- WHEN the orchestrator's pane asks for events
- THEN it receives events from all panes

### Requirement: Last reply endpoint

`GET /api/last-reply?pane=` SHALL return the newest finished spoken reply for the pane across jobs and events
(ready, with speech, not interrupted, and not one of Drover's own notices) as `id`, `kind` ("job" or "event"),
`speech` (at most 2000 characters) and an audio `url`, or 404 with `{"error": "none"}` when there is none.

#### Scenario: Repeat after reload

- WHEN the page asks for the last reply and an event is newer than the pane's last job
- THEN the event is returned with an `/api/event-audio/` url

#### Scenario: Nothing yet

- WHEN the pane has no finished spoken reply
- THEN the response is 404

#### Scenario: Notices are not replies

- WHEN the newest event for the pane is a folder-trust notice
- THEN the notice is skipped and the newest reply before it is returned
