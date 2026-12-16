# Daily News

## Purpose

An optional daily news briefing (script text and MP3) produced on another machine and fetched on demand over SSH.

## Requirements

### Requirement: Off unless configured

The feature SHALL be disabled unless a news host is configured (the `news_host` setting — see the Settings
capability: `HV_NEWS_HOST`, then the config file; blank by default). Without it, any fetch fails with "News
briefing is not configured (set HV_NEWS_HOST)".

#### Scenario: Not configured

- WHEN `HV_NEWS_HOST` is empty and `/api/news` is requested
- THEN the response is 502 with that error

### Requirement: Fetch over SSH

The system SHALL run `ssh -o BatchMode=yes -o ConnectTimeout=8 <host>` with a 60 second timeout. A non-zero exit
SHALL yield "Couldn't reach the news briefing on the Pi.". `GET /api/news` returns `{date, script}`, where date is
the basename of the resolved `ai-news/latest` directory and script is `script.txt`.

#### Scenario: Unreachable host

- WHEN ssh exits non-zero
- THEN `/api/news` and `/api/news.mp3` answer 502 with `{"error": ...}`

### Requirement: Audio caching

`GET /api/news.mp3` SHALL return `ai-news/latest/briefing.mp3` as `audio/mpeg`. The bytes are cached in memory for
one day key only; a new date clears the previous entry.

#### Scenario: Same day

- WHEN the MP3 is requested twice for the same date
- THEN the second request is served from the cache
