# Authentication

## Purpose

Drover controls coding agents on the user's machine, so every API call and page MUST be gated by a secret. The
secret is a per-install token generated on first run (never shipped in source), delivered to the phone once in a
link, and then carried by a cookie. The server listens only on loopback; reaching it from a phone is done by
exposing it over the tailnet with HTTPS (`tailscale serve`).

## Requirements

### Requirement: Token is generated, not hardcoded

The system SHALL load its token from `~/.config/herdr-voice/token`. If that file does not exist the system SHALL
create its parent directory, write a new random token (`secrets.token_urlsafe(18)`), and set the file mode to
`0600`. The token value SHALL NOT be present in the source code. The token is read once at process start.

#### Scenario: First run creates a token

- WHEN the server starts and the token file does not exist
- THEN a random URL-safe token is written to the file with mode 0600 and used for the process

#### Scenario: Existing token is reused

- WHEN the token file already exists
- THEN its stripped contents are used as the token and the file is not rewritten

### Requirement: Token delivery by link then cookie

The system SHALL accept the token as the query parameter `k` on `GET /`. When it equals the token exactly, the
system SHALL respond `302` to `/` and set cookie `hv=<token>; Path=/; Max-Age=31536000; HttpOnly; Secure;
SameSite=Strict`. When `HV_PUBLIC_HOST` is set the startup output SHALL print `https://<host>/?k=<token>`.

#### Scenario: Valid link sets the cookie

- WHEN a browser requests `/?k=<token>` with the correct token
- THEN the response is a 302 to `/` carrying the `hv` cookie (one year, HttpOnly, Secure, SameSite=Strict)

#### Scenario: Wrong link token

- WHEN a browser requests `/?k=wrong`
- THEN no cookie is set and the request falls through to the normal auth check, which returns 401

### Requirement: Authenticated requests

Every request other than the unauthenticated PWA assets (see pwa-install) SHALL require a cookie `hv` whose value
equals the token, compared with a constant-time comparison. The token is accepted ONLY from the cookie (or the
`?k=` redirect on `/`), not from headers or other query parameters.

#### Scenario: Unauthorized GET

- WHEN an unauthenticated client sends `GET /api/agents` or `GET /v3`
- THEN the response is `401` with a plain-text hint to open the link containing `?k=`

#### Scenario: Unauthorized POST

- WHEN a client without a valid `hv` cookie sends any POST
- THEN the response is `401 {"error": "unauthorized"}` before any body is read or action taken

#### Scenario: Wrong or missing cookie

- WHEN the `hv` cookie is absent or differs from the token
- THEN the request is rejected as unauthenticated

### Requirement: Network exposure

The system SHALL bind its HTTP listener to `127.0.0.1` only, on port `HV_PORT` (default `8790`). Remote access is
provided by the operator exposing that port over the tailnet with HTTPS; the `Secure` cookie flag means the cookie
is only returned over HTTPS.

#### Scenario: Loopback only

- WHEN the server starts
- THEN it listens on `127.0.0.1:<HV_PORT>` and not on any external interface
