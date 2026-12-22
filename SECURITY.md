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

## Folder-trust prompts can be answered for you

Claude Code (and possibly Codex and Antigravity) ask whether to trust a folder the first time an agent starts in
it. Saying yes lets that folder's project settings, hooks and MCP servers run. Drover answers this one question
**yes** on your behalf, but only when all of these hold:

1. The screen is the harness's **folder-trust dialog**, matched by its own question and its exact option labels
   (for Claude Code: "Quick safety check: Is this a project you created or one you trust?" with only
   "Yes, I trust this folder" and "No, exit"). Permission, tool-approval and every other prompt are never touched.
   Variants that trust more than the folder (Claude's "trust this folder and its repository" or "every listed
   worktree") are left for you.
2. The **same herdr workspace** (project) has another pane running the **same harness** that is past its own trust
   dialog: idle, done or working, and not showing a trust dialog itself.
3. That pane's working folder, as herdr reports it and with symlinks and `..` resolved, is the blocked pane's folder
   or a **parent** of it, inside your home folder and not the home folder itself. If the dialog names a workspace
   or repository folder, it must agree with this.

Drover then moves the selection to the yes option, re-reads the screen to check it is selected, and only then
presses Enter. It writes a line to the server log and shows a notice in that project's chat (spoken if you are
listening) naming the pane, the folder, and the pane that already trusted it. If any check fails, the prompt is left
for you as before. Turn it off with **Settings → Your projects → Auto-accept folder trust** (or
`HV_AUTO_TRUST=off`); it is on by default.

Drover only looks when herdr says to. It listens to herdr's event stream on herdr's own socket and reads a pane's
screen only when a newly started agent pane turns blocked (or, for Codex, shows its trust question), plus one scan
of herdr's agent list at startup. A pane that has been idle, working or done since it started is never read for
this again. If the event stream is unavailable, Drover falls back to one scan a minute and logs the switch.

## Dependencies

Front-end libraries (marked, KaTeX, DOMPurify) load from cdnjs pinned with Subresource Integrity hashes, under
a Content-Security-Policy that keeps XHR/fetch and the service worker same-origin and blocks framing. Voice
models are **not** redistributed in this repo; they are downloaded from their official sources at setup.

## Reporting a vulnerability

Please open a private security advisory on the repository, or contact the maintainer, rather than filing a
public issue. Include steps to reproduce and the impact you observed.
