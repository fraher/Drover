# AGENTS.md — install and configure Drover for this machine

You are helping someone install **Drover**, a phone voice-and-chat remote for AI coding agents running in
**herdr** on their own computer. Your job is to get it running, reachable from their phone over the VPN they
already use, and verified. Work with the user, ask before anything that changes their network or public
exposure, and keep the result simple.

Read `README.md` and `SECURITY.md` first. Those are the source of truth for behaviour; this file is the install
procedure.

## Ground rules

- **Never expose Drover publicly.** It must bind to `127.0.0.1` and be reachable only over a private network.
  If a step would open a public port, stop and ask.
- **Never print the access token** into logs, commits, or chat beyond the single pairing link the user needs.
  The token lives at `~/.config/herdr-voice/token` (mode 0600). Don't copy it into the repo.
- **Never commit secrets or personal data.** Don't add the user's email, hostnames, or paths to tracked files.
  Machine-specific values belong in `~/.config/herdr-voice/config.json` or environment variables.
- **Don't change the user's network or install system packages without asking.** Show the exact command first.
- **Don't rewrite existing config.** If `~/.config/herdr-voice/config.json` exists, merge; never overwrite.

## Step 1 — check the machine

1. Confirm Linux (or macOS) and that `python3` ≥ 3.10 is present.
2. Confirm `herdr` is on `PATH` and a workspace is open. Without herdr there is nothing to talk to; say so and stop
   if it is missing.
3. Note which agent CLIs exist (`claude`, `codex`, `agy`). The default parent agent is `claude`
   (`HV_PARENT_AGENT`). Ask which one they use as the main assistant if more than one is installed.

## Step 2 — ask what they need

Ask only what the answers change. Offer sensible defaults:

- **Network:** which VPN do they already run? Detect first (see Step 3), then confirm.
  - Tailscale → the supported path, `run.sh` handles it.
  - WireGuard or another VPN → the install script detects the VPN address and sets up HTTPS for it.
- **Voice:** default Piper voice (recommended) or the optional Natural (Kokoro) voice (~350 MB, own venv).
- **Folders:** which project folders the phone may browse for files. Default is **none**. Suggest specific project
  directories, never the whole home directory.
- **Vocabulary:** any project or plugin names the transcription should spell correctly (optional).

## Step 3 — detect the VPN and choose the hostname

Detect, don't assume:

- Tailscale: `tailscale status --json` succeeds and reports `Self.DNSName`. Use that hostname.
- WireGuard / other: list interfaces (`ip -brief addr` on Linux, `ifconfig` on macOS). Look for a `wg*` or
  tunnel interface with a private address (`100.64.0.0/10`, `10.x`, `172.16–31.x`, `192.168.x`). Record that address.

Then choose how the phone reaches it over HTTPS:

1. **The user owns a domain** → a public certificate (Let's Encrypt) for a private hostname that resolves only to the
   VPN address. Preferred when available.
2. **No domain** → a private certificate authority: create a root CA on this machine, issue a server certificate for
   the chosen hostname, and tell the user to install the root CA on the phone **once**. Keep the CA key private
   (mode 0600, never in the repo).

Use a reverse proxy (for example Caddy) that listens on the VPN address over HTTPS and forwards to
`127.0.0.1:8790`. Do not bind Drover itself to the VPN address.

Set, in `~/.config/herdr-voice/config.json` or the environment:

- `HV_PUBLIC_HOST` — the hostname that appears in the printed pairing link.
- `HV_PORT` — leave at `8790` unless it conflicts.

## Step 4 — install

```bash
./setup.sh          # venv, requirements.txt, downloads the default Piper voice
./setup_kokoro.sh   # only if they chose the Natural voice
```

Both are idempotent; re-running is safe.

## Step 5 — start

- Tailscale: `./run.sh` (it sets up `tailscale serve` and starts the server).
- Other VPN: start the proxy, then `.venv/bin/python server.py` with `HV_PUBLIC_HOST` set.

Startup prints the pairing link `https://<host>/?k=<token>`. Show it to the user once and tell them to open it on
the phone while connected to the VPN. Then tell them to add it to the home screen.

## Step 6 — verify, and report honestly

Run these and report each result:

1. `.venv/bin/python -m unittest discover -s tests` — must pass.
2. `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/` — expect `401` (no token).
3. Over the VPN hostname, the page should load (`200`) with the token, and the response should carry a
   `Content-Security-Policy` header.
4. If Playwright is available: `./run_tests.sh` (browser checks). If not, say they were skipped.
5. Speech: a short test synthesis should produce audio. Recognition needs a real recording; ask the user to try one
   phrase.

Do not claim the phone works until the user confirms it loads and the microphone and playback work on the phone.

## What not to do

- Don't disable the token, loosen the CSP, or add a public bind to "make it work".
- Don't add the default `~/Documents` tree as a shared folder.
- Don't run Drover tools or agent commands during install. Installation only sets things up; it never sends text
  to a live agent.
- Don't create, publish, or push anything to a remote without explicit confirmation.

## Troubleshooting pointers

- **Phone says the connection isn't private:** the certificate isn't trusted on the phone. Re-check the root CA install.
- **Page loads but login fails:** the pairing cookie is `Secure`, so the page must be opened over HTTPS, not
  `http://`.
- **No voice:** `voices/` is missing the model. Re-run `./setup_voice.sh`.
- **Herdr says no workspaces:** open a herdr workspace with an agent running, then reload.
