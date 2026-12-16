# File Serving

## Purpose

The assistant in a pane often produces images and documents on the host machine. `GET /api/file?path=...` lets
the signed-in phone fetch them, but only from a short list of allowed folders and never anything that looks
private. The safety check (`safe_file`) is the security boundary, so its rules are stated exactly here.

## Requirements

### Requirement: Absolute, resolved paths only

The system SHALL accept only a non-empty absolute path without NUL bytes (a leading `file://` is stripped and `~`
is expanded). The path SHALL be fully resolved (symlinks and `..` followed) BEFORE any other check, and all later
checks SHALL apply to the resolved path.

#### Scenario: Relative path refused

- WHEN the path is `notes/a.png`
- THEN the request is refused with "absolute paths only" (HTTP 403)

#### Scenario: Traversal resolved before the root check

- WHEN the path is `<allowed root>/../../etc/x.txt`
- THEN it resolves outside every allowed root and is refused as "outside allowed folders"

#### Scenario: Symlink out of a root

- WHEN a file inside an allowed root is a symlink whose target is outside all roots
- THEN it is refused, because the resolved target is what is checked

#### Scenario: Empty or NUL path

- WHEN the path is empty or contains a NUL byte
- THEN it is refused as "bad path"

### Requirement: Allowed extensions

The system SHALL serve only files whose resolved lower-cased extension is one of the image types (`.png`, `.jpg`,
`.jpeg`, `.gif`, `.webp`, `.svg`) or the document types (`.pdf`, `.mp4`, `.srt`, `.md`, `.txt`, `.csv`, `.json`,
`.html`, `.zip`, `.docx`, `.xlsx`, `.pptx`). Any other extension SHALL be refused as "file type not allowed".
The extension check happens first, before the roots are consulted.

#### Scenario: Script refused

- WHEN the path ends in `.py`, `.sh` or has no extension
- THEN it is refused even inside an allowed root

### Requirement: Allowed roots

The system SHALL serve only files whose resolved path lies under one of the configured project folders. The roots
come from the `file_roots` setting (see the Settings capability: `HV_FILE_ROOTS` — absolute folders separated by
`os.pathsep` — then the config file, then the built-in default). The built-in default is EMPTY, so file sharing is
off until the operator adds folders; this keeps any personal path out of the shipped repo. `~/Documents` as a whole
is a poor choice of root. A path outside every root SHALL be refused as "outside allowed folders"; with no roots
configured, every file request is refused.

#### Scenario: Inside a root

- WHEN a `.png` exists directly under an allowed root
- THEN its resolved path is returned and the file is served

#### Scenario: No roots configured

- WHEN no project folders are configured (empty default)
- THEN every file request is refused

### Requirement: Hidden and secret-looking paths refused

For the root that contains the file, the system SHALL examine the path RELATIVE to that root, lower-cased. If any
component starts with `.` it SHALL be refused as "hidden path". If the joined relative path contains any of
`.ssh`, `.config`, `.env`, `token`, `credential`, `secret`, `id_rsa`, `id_ed25519`, `password`, `.gnupg`, `.aws`,
`.pem`, `.key`, `apikey`, `api_key`, `private`, `server.py` (substring match), it SHALL be refused as
"forbidden". Components of the root itself are not examined.

#### Scenario: Dotfile or dot-folder

- WHEN the file is `<root>/proj/.cache/chart.png`
- THEN it is refused as hidden

#### Scenario: Secret-looking name

- WHEN the file is `<root>/proj/my_token_chart.png` or `<root>/secrets/a.pdf`
- THEN it is refused as forbidden (substring match, any case)

### Requirement: Never serve the server or the token

The system SHALL refuse the resolved path of `server.py` itself and of the auth token file
(`~/.config/herdr-voice/token`) as "forbidden", regardless of roots.

#### Scenario: Token file

- WHEN the path resolves to the token file
- THEN it is refused (the extensionless token name also fails the extension rule)

### Requirement: Existence and size cap

After the checks above, the system SHALL return not-found if the resolved path is not a regular file, and SHALL
refuse a file larger than `HV_MAX_DOWNLOAD_MB` megabytes (default 1024) as "too large".

#### Scenario: Missing file

- WHEN an allowed path does not exist
- THEN the endpoint responds 404 `{"error": "not found"}`

#### Scenario: Oversize

- WHEN the file is larger than the cap
- THEN it is refused with 403 "not allowed"

### Requirement: Endpoint response

`GET /api/file` SHALL respond 403 `{"error":"not allowed"}` on any PermissionError, 404 on a missing file or OS
error, and otherwise stream the file in 256 KiB chunks with a single-range HTTP `Range` support (206 / 416),
`Accept-Ranges: bytes`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, max-age=300`, and a
`Content-Security-Policy` of `sandbox; default-src 'none'; ...` so documents cannot run script. Images are
`inline`; all other types are `attachment`.

#### Scenario: Range request

- WHEN the client sends `Range: bytes=0-99` for a large video
- THEN the response is 206 with `Content-Range: bytes 0-99/<size>`

#### Scenario: Unsatisfiable range

- WHEN the range start is past the end of the file
- THEN the response is 416

### Requirement: Embedded HTML

`GET /api/embed?path=...` SHALL apply the same path rules but only for `.html` files up to 5 MB, and serve them
with a restrictive CSP (`sandbox allow-scripts`, `connect-src 'none'`, scripts only from three named CDNs).

#### Scenario: Non-HTML embed

- WHEN `/api/embed` is asked for a `.png`
- THEN it is refused with 403
