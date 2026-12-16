# Spaces Overview

## Purpose

A read-only dashboard gives one status card per space: its state, what happened last, what is happening now,
and recommended next steps. Cards are built deterministically from herdr status and the parent pane's newest
Claude Code transcript (or screen text as a fallback), with no model call. Nothing from one space is mixed
into another space's chat, jobs or events.

## Requirements

### Requirement: Overview endpoint

`GET /api/overview` SHALL return `{cards, now, spoken}`: one card per space (its parent pane), the server time,
and a list of spoken lines whose first is a headline like "3 spaces: 1 blocked, 1 working, 1 idle." (singular
"space" for one) followed by each card's spoken sentence. Failures return 500 `{"error": ...}`. The result is
cached across callers for 4 seconds.

#### Scenario: Headline counts

- WHEN there are three spaces, one blocked, one working and one idle
- THEN the first spoken line is "3 spaces: 1 blocked, 1 working, 1 idle."

#### Scenario: Cached result

- WHEN a second request arrives within 4 seconds of the first
- THEN the cached data is returned without calling herdr again

### Requirement: Card state and ordering

Each card SHALL have a `state` of `blocked` (herdr status `blocked`), `working` (status `working`) or `idle`
(anything else, including unknown). Cards SHALL be sorted blocked, then working, then idle, then by label
case-insensitively. A card reports `helpers`, the count of the space's other panes whose status is working.

#### Scenario: Sort order

- WHEN an idle space, a blocked space and a working space exist
- THEN the cards appear blocked, working, idle

### Requirement: Card contents

A card SHALL include `pane`, `workspace_id`, `label`, `state`, `last` (first two sentences of the newest
assistant text, else "Last action: <plain activity>", else the screen text, else "Nothing yet."), `last_ago`,
`now`, `next` and `spoken`. `now` is "Waiting on you: <question or 'approval needed'>" when blocked; the latest
request plus current activity when working; "Idle. Last request: <request>" or "Idle." when idle; with
" (N helper(s) busy)" appended when helpers are working. `spoken` is a single sentence of at most about 230
characters ending in a period.

#### Scenario: Blocked card

- WHEN a space is blocked on a prompt asking "Proceed?"
- THEN `now` is "Waiting on you: Proceed?" and `next` starts with "Answer the prompt in this space"

#### Scenario: Idle with nothing suggested

- WHEN a space is idle and no next steps can be extracted
- THEN `next` is ["Waiting for your next request"]

#### Scenario: Working with nothing suggested

- WHEN a space is working and no next steps can be extracted
- THEN `next` is ["Let it finish, then check the result"]

### Requirement: Next steps extraction

`next` SHALL hold at most three short items chosen in this order: pending or in-progress items from the latest
TodoWrite; otherwise the items of a list under a heading such as "Next steps", "Recommended", "Follow-ups" or
"What's next" (plus any text on the heading line); otherwise the last sentence in the final two paragraphs
that ends in a question mark or contains an offer phrase such as "want me to" or "would you like".

#### Scenario: Todos win

- WHEN the transcript has pending todos and the text also has a "Next steps" list
- THEN the todos are used

#### Scenario: Next steps list

- WHEN the reply has a "Next steps:" heading followed by bullets
- THEN the bullets become the next steps, at most three

#### Scenario: Trailing question

- WHEN the reply has no list but ends "Want me to run the tests?"
- THEN that sentence is the single next step

### Requirement: Plain-text trimming

Text shown on cards SHALL be reduced to plain single lines: code blocks, link markup, HTML, URLs ("a link"),
file paths ("a file") and markdown emphasis removed; over-length text is cut at the last sentence end past
half the limit, else at a word boundary with an ellipsis. Summaries use at most the first N sentences.

#### Scenario: Link and path removal

- WHEN text contains `[docs](https://x.io)` and `/home/a/b.py`
- THEN the output contains "docs" and "a file" and no URL

### Requirement: Per-pane card cache

A card SHALL be recomputed only when its signature changes (state, busy-helper count, newest transcript's path,
size and mtime; blocked cards also change every 30 seconds). Cards for panes that no longer exist SHALL be
dropped.

#### Scenario: Unchanged space

- WHEN a space's state and transcript are unchanged between polls
- THEN the previous card object is reused
