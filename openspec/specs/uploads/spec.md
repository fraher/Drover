# Uploads

## Purpose

The user can attach reference files (photos, PDFs, documents) from the phone to a message. They are validated,
stored privately on the host, and the agent is told where to read them.

## Requirements

### Requirement: Allowed upload types

`POST /api/upload` SHALL accept only these extensions: `.jpg .jpeg .png .gif .webp .heic .heif` (image), `.pdf`,
`.txt .md .csv .json` (text), `.docx .xlsx .pptx` (document), and `.zip` (archive). Anything else (scripts,
executables, SVG) SHALL be rejected "file type not allowed" with HTTP 415.

#### Scenario: Disallowed type

- WHEN a file named `run.sh` or `pic.svg` is uploaded
- THEN the response is 415 "file type not allowed"

### Requirement: Size limits

A file SHALL be rejected if empty ("empty file") or larger than 25 MB ("too big (max 25 MB per file)"). The
endpoint SHALL answer 413 without reading the body when `Content-Length` exceeds 60 MB or exceeds 25 MB + 1 KiB.

#### Scenario: Oversized body

- WHEN `Content-Length` is 30 MB
- THEN the response is 413 and the connection is closed

### Requirement: Content must match the type

The system SHALL check the first bytes (magic numbers): JPEG `FF D8 FF`, PNG signature, GIF87a/GIF89a, WebP
`RIFF....WEBP`, HEIC/HEIF `ftyp` with a known brand, PDF `%PDF-` within the first 1024 bytes, Office/zip `PK\x03\x04`;
text-like types SHALL contain no NUL byte in the first 8192 bytes. A mismatch SHALL be rejected "file contents do
not match its type" (HTTP 400).

#### Scenario: Renamed file

- WHEN a text file is uploaded as `a.png`
- THEN it is rejected as not matching its type

### Requirement: Safe file names

The stored name SHALL keep only the last path component, replace characters outside `A-Za-z0-9._-` with `_`,
strip leading/trailing `.`/`_`/space, collapse repeated dots in the stem, truncate the stem to 80 characters
(default `file`) and the extension to 8 lower-cased characters. The name comes from the URL-decoded `X-Filename`
header.

#### Scenario: Path traversal in name

- WHEN the name is `../../etc/passwd.txt`
- THEN the stored name is `passwd.txt`

### Requirement: Private storage

Each file SHALL be stored at `<HV_UPLOAD_DIR>/<YYYY-MM-DD>/<id>/<name>` (default
`~/.local/share/herdr-voice/uploads`) with directories mode 0700 and the file mode 0600, created exclusively. The
id is a 24-character URL-safe random token. The response is `{id, name, kind, size}`.

#### Scenario: Successful upload

- WHEN a valid PNG is uploaded
- THEN a descriptor with kind `image` is returned and the file exists under the dated folder

### Requirement: Retrieval by id

`GET /api/upload-file/<id>` SHALL find the file only if the id matches `[A-Za-z0-9_-]{16,40}`, the folder is not a
symlink, and the file is a regular non-symlink within the upload root; otherwise it returns 404. Images, PDFs and
text are served `inline`, others as `attachment`, with `nosniff` and a sandboxing CSP.

#### Scenario: Unknown or malformed id

- WHEN the id is `../x` or does not exist
- THEN the response is 404

### Requirement: Attachment note for the agent

When `/api/send` includes `attachments` (ids), the system SHALL append `[Attached by the user: <path> (<kind>), ...]`
for up to 12 ids that resolve, with a hint to read them with file tools. Unresolvable ids are skipped.

#### Scenario: No valid ids

- WHEN none of the ids resolve
- THEN no note is appended

### Requirement: Retention

A daily janitor SHALL delete upload folders whose modification time is older than 30 days and remove empty day folders.

#### Scenario: Old upload

- WHEN an id folder is 31 days old
- THEN cleanup removes it
