# Background Jobs

## Purpose

Sending a request to an agent pane can take minutes, so Drover runs each request as a background job that the
page polls. A job types the request into the pane, tracks the agent's status, surfaces blocking prompts, and
finally turns the agent's reply into speech. Job state is held in memory only.

## Requirements

### Requirement: Job lifecycle states

The system SHALL track each job in memory with a `state` that moves through `sending`, `thinking`, optionally
`blocked`, then `synthesizing` and `ready`, or ends in `error` or `cancelled`. The states `sending`, `thinking`
and `blocked` SHALL be treated as active.

#### Scenario: Job types the request and starts thinking

- WHEN a job starts for a pane
- THEN the request text is typed into the pane (prefixed with the voice instruction tag when the job is a voice job) followed by Enter
- AND the job state becomes `thinking`, with `queued` set when the agent was already working or blocked

#### Scenario: Agent failure is recorded

- WHEN any step of the job raises an error, including waiting longer than one hour for the agent
- THEN the job state becomes `error` and the message is stored in `error`

### Requirement: Blocked prompts

While the agent status is `blocked`, the system SHALL set the job state to `blocked` and capture the pane's
prompt in `prompt`. When the agent is no longer blocked, the system SHALL return the state to `thinking` and
remove the prompt.

#### Scenario: Agent asks for permission

- WHEN the agent status becomes `blocked` during a job
- THEN the job state is `blocked` and `prompt` holds the prompt read from the pane

#### Scenario: Permission resolved

- WHEN a blocked agent resumes working
- THEN the job state returns to `thinking` and `prompt` is removed

### Requirement: Completion detection

The system SHALL poll the agent status once per second. It SHALL treat the job as finished when the status is
`idle`, `done` or `unknown` after the agent was seen working (or more than 10 seconds have passed) and the
status is still idle after a further 2.5 seconds. It SHALL also finish early, marking background work pending,
when the transcript shows the turn ended while herdr still reports `working`.

#### Scenario: Message queued mid-task

- WHEN the agent goes idle but starts a new turn within 2.5 seconds
- THEN the job keeps waiting instead of finishing

#### Scenario: Cancel

- WHEN the job's `cancel` flag is set while it is waiting
- THEN the job state becomes `cancelled` and the worker stops

### Requirement: Reply delivery

When the job finishes, the system SHALL read the reply from the agent's transcript, falling back to the screen
text when no transcript reply is found, and synthesize speech for it. The job SHALL end in `ready` with `reply`,
`reply_source` (`transcript`, `screen` or `interrupt`) and `speech`. If the reply came from the screen, the
spoken text SHALL tell the user the reply could not be picked up. If segments were already spoken while
streaming, the speech SHALL be the joined segment speech. The pane SHALL be released from the job so later
messages start a fresh task.

#### Scenario: Interrupted job

- WHEN the job was interrupted
- THEN the reply is "(interrupted)" with source `interrupt` and the speech is "Got it, stopped."

#### Scenario: Reply only on screen

- WHEN no reply is found in the transcript
- THEN the speech says the agent finished but its reply could not be picked up and asks to say it again

### Requirement: Pane control

The system SHALL let the user send `interrupt` (Escape), `approve` (Enter), `deny` (Escape) or `choose` an
option to a pane. Interrupting SHALL mark the pane's current job `interrupted`. Any other action SHALL be
rejected as unknown.

#### Scenario: Interrupt marks job

- WHEN the user sends `interrupt` to a pane that has a job
- THEN Escape is sent to the pane, the job is flagged `interrupted`, and the result is `{"ok": true, "job": <id>}`

#### Scenario: Unknown action

- WHEN an action other than interrupt, approve, deny or choose is requested
- THEN the request fails with "unknown action"

### Requirement: Job HTTP endpoints

`GET /api/job/<id>` SHALL return the job record without `audio`, `kparts` or underscore-prefixed fields, with
`segments` as a list and `pane_active` true only while that job is the pane's current job; an unknown id SHALL
return 404. `POST /api/job/<id>/cancel` SHALL set the job's `cancel` flag and return `{"ok": true}`; an unknown
id SHALL return 404. `GET /api/replies?pane=&since=` SHALL return up to the 25 newest `ready` jobs for the pane
created after `since` (default 0, invalid values treated as 0), excluding interrupted ones and ones with no
reply or speech, oldest first, each as `id`, `kind` "job", `created` and `reply` (at most 8000 characters), plus
`now`.

#### Scenario: Poll a job

- WHEN the page requests `/api/job/<id>` for an existing job
- THEN it receives the job fields with internal and audio fields removed and a `pane_active` flag

#### Scenario: Back-fill after reload

- WHEN the page requests `/api/replies` for a pane with since set to an earlier time
- THEN it receives that pane's finished job replies created after that time in chronological order
