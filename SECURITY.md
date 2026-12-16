# Security

Drover is a bridge between a phone and AI coding agents running on your machine. Please read this before
exposing it to any device.

## Threat model — what a paired device can do

Drover types into agent panes and approves their prompts on your behalf. Those agents can run shell commands,
edit code, and use your credentials (git, cloud CLIs, SSH keys). **Anyone who can reach a paired Drover and
holds the token can therefore run commands as you.** Treat the pairing link like an SSH private key.

Because of that, Drover is built to be reachable only by you:

- **Loopback only.** The server binds to `127.0.0.1`. It is never meant to listen on a public interface.
- **Private transport.** `run.sh` exposes it over your own Tailscale tailnet with HTTPS (`tailscale serve`).
  Any equivalent private network that terminates HTTPS works. **Never put Drover on the public internet.**
- **One token.** Access is gated by a random token auto-generated at `~/.config/herdr-voice/token`
  (file mode `0600`), delivered once via `?k=<token>` and then stored as a `Secure`, `HttpOnly`,
  `SameSite=Strict` cookie. The link embeds the token — keep it private, don't paste it into shared channels.
- **Rotate the token** by deleting `~/.config/herdr-voice/token` and restarting; the next launch prints a new link.

## File sharing is opt-in

A clean install shares **no** folders. File download (`/api/file`) and audio features stay off until you
add specific project folders in Settings (or `HV_FILE_ROOTS`). Add only directories you are willing to expose
to a paired device; avoid broad roots like your whole home directory. Secret-looking paths (`.env`, keys,
tokens, credentials, `.ssh`, `server.py`, dotfiles) are refused even inside an allowed root, and paths are
resolved (symlinks and `..` followed) before the check.

## Tool runs are explicit and verbatim

Registered tools run only through an explicit confirm step, are sent to the agent **verbatim** (never
re-interpreted as chat), and the confirmation is bound to the exact command previewed — a change to the tool
registry between preview and confirm cancels the run rather than sending something else.

## Dependencies

Front-end libraries (marked, KaTeX, DOMPurify) load from cdnjs pinned with Subresource Integrity hashes, under
a Content-Security-Policy that keeps XHR/fetch and the service worker same-origin and blocks framing. Voice
models are **not** redistributed in this repo; they are downloaded from their official sources at setup.

## Reporting a vulnerability

Please open a private security advisory on the repository, or contact the maintainer, rather than filing a
public issue. Include steps to reproduce and the impact you observed.
