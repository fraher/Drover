# HTTP Transport

## Purpose

Drover is a single stdlib `ThreadingHTTPServer` that serves the front end and a JSON/audio API to the phone. This
spec covers routing, response conventions, file streaming with byte ranges, request limits, configuration knobs
and the client diagnostic log.

## Requirements

### Requirement: Server configuration

The system SHALL listen on `127.0.0.1` at the configured port (the `port` setting — see the Settings capability:
`HV_PORT`, then the config file, then the default `8790`), serving each request on its own thread. When a public
host is configured (the `public_host` setting / `HV_PUBLIC_HOST`) it SHALL print the phone URL
`https://<host>/?k=<token>` at startup. Port and public host are read once at startup (restart-only). The access
log is suppressed.

#### Scenario: Default port

- WHEN `HV_PORT` is unset
- THEN the server listens on port 8790

#### Scenario: Public host hint

- WHEN `HV_PUBLIC_HOST=box.tailnet.ts.net` is set
- THEN startup prints `Open on your phone: https://box.tailnet.ts.net/?k=<token>`

### Requirement: Routing and page entry points

The system SHALL serve the single front end `static/v3.html` at `/`, as `text/html; charset=utf-8` and only to
authenticated clients. `/v3` SHALL be kept as an alias to the same page so an already-open tab or bookmark does
not break. Unknown paths SHALL return `404 {"error": "not found"}`; unhandled exceptions in POST handlers SHALL
return `500 {"error": "<message>"}`.

#### Scenario: Front end at the root

- WHEN an authenticated client requests `/` (or the `/v3` alias)
- THEN it receives `static/v3.html`

#### Scenario: Unknown path

- WHEN an authenticated client requests an unrouted path
- THEN it receives 404 JSON

### Requirement: Response defaults

The system SHALL send `Cache-Control: no-store` on responses unless the route supplies its own `Cache-Control`.
Dict or list bodies SHALL be JSON-encoded and every response SHALL carry an exact `Content-Length`.

#### Scenario: JSON response

- WHEN a route returns a dict
- THEN the body is JSON with `Content-Type: application/json` and `Cache-Control: no-store`

### Requirement: Streamed file serving with Range

The system SHALL serve validated files (`/api/file`) in 256 KiB chunks with `Accept-Ranges: bytes`. It SHALL
support a single `Range: bytes=a-b`, `bytes=a-`, or `bytes=-N` header, answering `206` with `Content-Range`; an
unsatisfiable range SHALL return `416` with `Content-Range: bytes */<size>`. A malformed or multi-range header SHALL
be ignored and the full file served with `200`. Images SHALL be sent `inline`, other types as `attachment`, with a
header-safe ASCII filename plus RFC 5987 UTF-8 name. Responses SHALL carry `X-Content-Type-Options: nosniff`, a
sandboxing `Content-Security-Policy`, and `Cache-Control: private, max-age=300`. HEAD SHALL send headers only. A
client closing the connection mid-stream SHALL be ignored.

#### Scenario: Seek into a video

- WHEN the client sends `Range: bytes=100-199` for a larger file
- THEN the response is 206 with `Content-Range: bytes 100-199/<size>` and 100 bytes

#### Scenario: Suffix range

- WHEN the client sends `Range: bytes=-50`
- THEN the response is the last 50 bytes with status 206

#### Scenario: Out of range

- WHEN the start offset is at or beyond the file size
- THEN the response is 416

### Requirement: Request size limit

The system SHALL reject a request body over 25 MiB (generic body reader) and SHALL answer `413` for uploads larger
than the upload limit.

#### Scenario: Oversized upload

- WHEN `/api/upload` receives a Content-Length above the upload cap
- THEN it closes the connection and returns 413 "too big (max 25 MB per file)"

### Requirement: Agent control endpoint

The system SHALL accept `POST /api/control` with JSON `{pane, action, option}` and return the result of the
server's `control` function as JSON. The front end uses it for approve, deny and choose actions on a blocked pane.

#### Scenario: Approve from the UI

- WHEN the client posts `{"pane": "w6:p1", "action": "approve"}`
- THEN the server runs the control action for that pane and returns its JSON result

### Requirement: Client diagnostic log

The system SHALL accept `POST /api/clientlog` with a JSON body, append a line `HH:MM:SS <json>` to `client.log` in
the repo root, echo it to stdout as `CLIENTLOG ...`, and always return `{"ok": true}`, swallowing parse or write
errors. The endpoint is authenticated like other POSTs. The v3 front end does not call it.

#### Scenario: Log line written

- WHEN an authenticated client posts `{"ev": "tap"}`
- THEN a timestamped line is appended to client.log and `{"ok": true}` is returned

#### Scenario: Bad body

- WHEN the body is not valid JSON
- THEN the error is printed, nothing is appended, and `{"ok": true}` is still returned
