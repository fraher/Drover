# Review Board

## Purpose

Ideas surface for review only after they have aged, so the operator reviews with a cool head. Nothing runs on its own.

## Requirements

### Requirement: Ready and incubating ideas

`GET /api/review-board` SHALL return `{review_after_hours: 48, ready, incubating, now}`. Ideas with status
`approved`, `rejected` or `dead_end` are excluded. Ideas whose `created` timestamp cannot be parsed are skipped.
An idea at least 48 hours old goes into `ready`; younger ones only increase the `incubating` count.

#### Scenario: Old idea ready

- WHEN a `new` idea is 50 hours old
- THEN it appears in `ready`

#### Scenario: Fresh idea incubating

- WHEN an idea is 2 hours old
- THEN it is counted in `incubating` and not listed

#### Scenario: Decided idea hidden

- WHEN an old idea is `approved`
- THEN it is in neither list nor count

### Requirement: Ready row shape and order

Each ready row SHALL be a copy of the idea plus `age_hours` (rounded to 1 decimal), `comments` defaulting to `[]`
and `potential` defaulting to null. Rows are sorted oldest first.

#### Scenario: Ordering

- WHEN two ideas are ready, 60h and 100h old
- THEN the 100h idea is first
