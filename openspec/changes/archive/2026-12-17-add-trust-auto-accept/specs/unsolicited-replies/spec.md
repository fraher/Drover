## MODIFIED Requirements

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
