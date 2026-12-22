# Drover reference

The detailed reference for Drover: what each part does and how it is built. For setup, start with the [README](../README.md).


**Drover** is a phone front end for [herdr](https://github.com/herdrdev/herdr), the terminal workspace manager
for AI coding agents. herdr runs your agents in panes, grouped into workspaces, one per project. Drover lets you
run that herd from your phone, by voice or text, over your own private network.

What Drover adds on top of herdr:

- **Voice and chat from the phone.** Speak to an agent (faster-whisper for speech in, Piper or Kokoro for speech out)
  or type. It is installed as a home-screen app.
- **A spaces overview.** One card per herdr workspace showing what each agent last did, what it is doing now, and
  what it recommends next. Blocked agents are flagged.
- **Start a project from the phone.** Create a new folder in your projects folder, or pick an existing one, and open a
  herdr workspace on it with your default assistant running. A voice command asks you to confirm first.
- **Access control between projects.** A project hears only its own agent by default. You can grant one project
  access to others in Settings, for example an orchestrator project.
- **Confirmed tool runs.** Saved commands are shown before they run, and only the previewed command is sent.

Drover does not run agents itself and does not replace herdr. It calls the `herdr` command to list workspaces, read
what an agent said, and type your words into it. Everything below the bridge (herdr, your agents and their accounts,
the private network) you bring yourself.

> **Security:** a device paired to Drover can type into agent panes and approve their prompts — that is arbitrary
> command execution as you. Keep Drover loopback-only behind your own private network, and treat the pairing link
> like an SSH key. See [SECURITY.md](SECURITY.md) before exposing it to anything.

## Getting started

The quickest route is to let an AI agent do the install for your machine. From a clone of this repo, start Claude Code
(or Codex) in that folder and say:

> Read AGENTS.md and install Drover for this machine.

[AGENTS.md](AGENTS.md) is the install guide the agent follows. It checks what you already have (herdr, Tailscale,
Python), asks only the questions that change the result (which private hostname to use, which default assistant), runs
the setup, starts Drover, and checks it works: the unit tests, the token, and the page over HTTPS. It will not expose
Drover publicly, print your token more than once, or change your network without asking first. The same guide works
for someone setting up on a different VPN, because it detects their network rather than assuming Tailscale.

To do it by hand instead:

    ./setup.sh        # creates .venv, installs requirements.txt, downloads the default Piper voice
    ./run.sh          # serves it to your private network over HTTPS (needs Tailscale and herdr running)

The first time, `run.sh` may need a one-off permission so it can configure Tailscale's HTTPS route:
`sudo tailscale set --operator=$USER`. Open the printed `https://<your-host>/?k=<token>` link on your phone once.

`setup.sh` is idempotent. The optional **Natural** (Kokoro) voice installs separately with `./setup_kokoro.sh`.
Voice models are not bundled in this repo; `setup_voice.sh` downloads the default one from its official source.

## Before you start — what you need

1. **herdr, installed and running.** Drover calls the `herdr` CLI directly (`herdr agent list/send`, `herdr pane
   read/send-keys`, `herdr workspace list`). The `herdr` command must be on your `PATH` and you must have at least one
   herdr workspace open. Without it, Drover has nothing to talk to. This is the one hard dependency that is **not** in
   this repo.
2. **Your own agent CLIs and subscriptions.** The agents live in herdr's panes — Claude Code (`claude`), and optionally
   `codex`, `agy`, etc. Bring your own accounts; Drover never signs in for you. The parent pane defaults to the `claude`
   agent type (`HV_PARENT_AGENT`).
3. **A VPN to reach it privately.** The server binds to `127.0.0.1` only. We expose it to the phone over
   [Tailscale](https://tailscale.com): `run.sh` reads your tailnet name from `tailscale status` and runs
   `tailscale serve` for HTTPS, so the app is reachable only inside your own tailnet. Any equivalent private network
   that can terminate HTTPS works, but Tailscale is the supported path. Nothing is ever exposed publicly.
4. **Python 3 with the server's venv.** `run.sh` uses `.venv/bin/python`; the server needs `faster-whisper` (speech to
   text) and a Piper voice. `./setup.sh` creates the venv, installs `requirements.txt`, and downloads the default
   Piper voice into `voices/` (it is not bundled — see the licensing note below). Linux host (the orchestration uses
   tmux via herdr).
5. **A phone.** Open the printed `https://<your-tailnet-host>/?k=<token>` link once; the token (auto-generated on first
   run at `~/.config/herdr-voice/token`) becomes a cookie and the app installs as a PWA.

Optional: the **Natural** voice (Kokoro, see below), an NVIDIA GPU for CUDA transcription (`HV_WHISPER_DEVICE=cuda`), and
a news feed fetched over SSH (`HV_NEWS_HOST`). All of these are off or overridable by default.

## Settings

Everything you'd normally configure lives in the in-app **Settings** panel (the gear button, top right): project
folders, the default assistant, the port and public host, the voice engine and voice, the transcription model, and
the optional news host. It saves to a private config file at `~/.config/herdr-voice/config.json` (override the path
with `HV_CONFIG_FILE`) — you shouldn't need to edit it by hand, but `config.example.json` documents every key.

Each setting resolves in this order: an **environment variable** (the matching `HV_*` name) wins, else the **config
file**, else a **built-in default**. A setting pinned by an environment variable shows as locked in the panel. Most
changes apply immediately; the port, public host, and transcription model/device are read once at startup, so the
panel marks those as needing a restart. Defaults are deliberately neutral — the file- and audio-folder features stay
off until you add folders — so nothing personal is baked into the repo.

## Wiring in your own skills and plugins

Drover ships with nothing project-specific. It learns what commands a pane can run by **discovering** them from
whatever harness (CLI) is running there — Claude Code's built-in commands, plus every skill and plugin you have
installed. Install a new skill and it just appears; you say its name (or a phrase from its own description) and
Drover confirms the command by voice before sending it. MCP servers need no setup here at all — you ask in plain
language ("email me the summary") and the agent reaches for the right MCP tool itself.

Two optional local files let you tune recognition for *your* setup without editing the source:

- **`~/.config/herdr-voice/synonyms.json`** (or `HV_SYNONYMS_FILE`): extra spoken phrases for any command, merged
  on top of the built-in ones. A plain map of canonical command to phrases:

      {
        "my-plugin:build":  ["build me", "make me a", "spin up a project"],
        "my-plugin:deploy": ["ship it", "cut a release"]
      }

- `HV_NO_ARG_CMDS` (comma-separated): namespaced plugin skills that take **no** spoken argument, so trailing words
  aren't passed along.

Related settings also live in the Settings panel above: **Vocabulary hints** (extra words to help transcription spell
your project/plugin names, or `HV_WHISPER_HINTS`), **Audio folders** (where to find audio a skill produced, or
`HV_AUDIO_ROOTS`), and **News host** (an SSH host for a daily briefing — off unless set, or `HV_NEWS_HOST`).

## Tests

The server logic — voice-command recognition, settings, file serving, spaces, the tools registry and run flow,
ideas and the review board — is covered by a stdlib `unittest` suite that needs no network, no herdr, and no live
harness:

    .venv/bin/python -m unittest discover -s tests -v

Optional headless-browser checks cover the front end (empty state, the ••• Quick-panels popover, the settings
sheet, the Tools Run flow) using Playwright; they skip cleanly if it isn't installed. See `tests/browser/`.
Run both suites together with:

    ./run_tests.sh

## Optional: "Natural" voice (Kokoro)

The default voice is Piper (`en_US-amy-medium`), shown as **Standard** in the page header. You can opt in to a more
natural voice, Kokoro `af_heart`, shown as **Natural**.

Install (idempotent, about 350 MB, nothing is added to the server's own venv):

    ./setup_kokoro.sh     # creates ~/.local/share/herdr-voice/kokoro with its own venv + model files

Then tap the **Standard / Natural** button in the page header. The choice is stored per device and sent with each
request, so the server picks the engine per request. `HV_TTS=kokoro` makes Kokoro the server default for requests that
do not name an engine (the page always names one). Other knobs: `HV_KOKORO_DIR`, `HV_KOKORO_VOICE`, `HV_KOKORO_IDLE`
(seconds before the idle worker is stopped, default 1800).

How it works: `kokoro_worker.py` runs under the separate venv as its own process, started on first use and kept warm,
and the server talks to it over stdin/stdout. Replies are split into sentence-aligned chunks that are synthesized in
order while the page plays them back to back, so sound starts after about 2 seconds (roughly 0.4x real time on CPU).
If Kokoro is missing, slow or fails, the server falls back to Piper for that chunk and the page shows a short note once.

Licenses: the Kokoro model is Apache-2.0, `kokoro-onnx` is MIT, and espeak-ng (used for phonemes, pulled in through
`espeakng-loader`) is GPL-3.0. Because of the GPL part, Kokoro is a separate optional install that runs in its own
process and is not bundled with, or imported by, the server.

## Voice licensing (default Piper voice)

The default voice, `en_US-amy-medium`, is **not** redistributed in this repo. `setup_voice.sh` downloads it from
the official [Piper voices](https://huggingface.co/rhasspy/piper-voices) repository. Its model card gives the
dataset license only as "See URL" (pointing at [mimic3-voices](https://github.com/MycroftAI/mimic3-voices)), so
Drover fetches it at setup rather than shipping it. To use a different voice, download any Piper `.onnx`/`.onnx.json`
pair and point `HV_PIPER_VOICE` at it. The `piper-tts` engine is GPL-3.0; Drover loads it in-process, so if you
redistribute a combined build, account for that — or run Piper out-of-process.

## Uploads (photos and files)

Use the paperclip next to the type box (or the one beside the keyboard button) to attach photos from the library or
camera, or files, as reference material. Chips above the input show what is pending; they stay until the next message
(typed or spoken) is sent or you remove them. The agent gets your text plus a trailing note listing the absolute file
paths, which it reads with its own file tools.

- Where: `~/.local/share/herdr-voice/uploads/<YYYY-MM-DD>/<random>/<safe name>` (override with `HV_UPLOAD_DIR`), dirs
  0700, files 0600, never inside the repo. Files are only served back through the authenticated `/api/upload-file/<id>`
  route (used for thumbnails), and are never executed.
- Limits: 25 MB per file, 60 MB per batch. Allowed: images (jpg, png, gif, webp, heic), pdf, txt, md, csv, json, docx,
  xlsx, pptx. No scripts, executables, archives or SVG. Images, PDFs and Office files are also checked by magic bytes.
- Photos are downscaled in the browser (long edge 2000 px, JPEG 0.85, rotation fixed, HEIC converted to JPEG).
- Retention: uploads older than 30 days are deleted at server start and then daily. Chat history keeps only references,
  so an old attachment shows as a plain name chip.

## Files the assistant makes (downloads and images)

`/api/file?path=<absolute path>` serves images (shown inline) and documents (pdf, mp4, srt, md, txt, csv, json, html,
docx, xlsx, pptx, zip; sent as downloads). Files are streamed in chunks and HTTP Range requests work, so an mp4 plays and
seeks on a phone. In a reply, a markdown link to a local file shows as a download button (mp4 also gets a player):

    [Wave Memory Paper](/home/you/Documents/general-assistant/Wave_Memory_Paper.pdf)

Only files inside the allowed **project folders** are served. Paths are resolved first (symlinks and `..` followed),
then checked. Dotfiles, hidden folders, secret-looking names (.env, keys, tokens, credentials, ssh, server.py) and
every other file type are refused. There are **no project folders by default** — file sharing is off until you add
them in the Settings panel (or `HV_FILE_ROOTS`, absolute folders separated by `os.pathsep`). Avoid adding `~/Documents`
as a whole, since it usually holds personal papers; point at specific project directories instead.

- `HV_MAX_DOWNLOAD_MB` caps file size (default 1024).

## One entry per space

The selector shows one entry per herdr workspace (space), named after the space. You talk to the space, so the entry maps
to its parent pane; messages, push-to-talk and spoken replies go to that pane only. Other agent panes in the space
(codex, subagents, helpers) are children: they never appear in the selector and raise no events of their own.

Parent rule: among the space's agent panes, prefer the main assistant's agent type (`HV_PARENT_AGENT`, default `claude`;
set it to `none` to ignore the type), then the lowest pane number (p1 before p2). If the parent pane closes, the same
rule picks the next one on the next refresh. A space with one pane behaves as before.

**Cross-project access.** By default each project hears only its own replies. In Settings, under Cross-project access,
pick for each project: *Own project only* (the default), *Selected projects* (tick the ones it may hear from), or
*All projects*. Nothing is granted automatically, and the project that launched Drover has no special access.

## Folder-trust prompts

A new agent pane can stop on its harness's folder-trust dialog (Claude Code: "Quick safety check: Is this a project
you created or one you trust?"). Drover answers it **yes** for you when another pane of the same harness in the same
herdr workspace is already past its own trust dialog and works in that folder or a parent of it, inside your home
folder and not the home folder itself. It navigates to the yes option, checks the selection on screen, then presses
Enter; it logs a line to the server log and posts a notice under **App** in that project's chat, spoken like other
unsolicited replies. Anything unfamiliar (other wording, an extra option, a repository-wide or worktree-wide trust
variant, a folder it cannot resolve) is left for you.

Drover does not poll for this. It subscribes to herdr's event stream (`events.subscribe` on herdr's socket,
`$HERDR_SOCKET_PATH`): when herdr detects a new Claude Code, Codex or Antigravity pane, Drover watches that pane's
status until it is first idle, working or done. Only a change to **blocked** makes Drover read that pane's screen
and apply the rule; once the pane is past startup it is not read again. Codex panes are also watched for Codex's
trust question on screen, since herdr may not mark that dialog as blocked. Drover scans herdr's agent list once
when the subscription starts, to catch panes that were already blocked. If the subscription fails or drops, the
server log says so, Drover reconnects with growing waits (up to a minute) and scans once a minute until it is back,
then logs that too. All of this is plain code; no model is asked.

Patterns: Claude Code ("Yes, I trust this folder" / "No, exit"), Antigravity ("Do you trust the contents of this
project?", same labels) and Codex ("Trust this folder?" with "Trust and continue" / "Open restricted", or the older
"Do you trust the contents of this directory?" with "Yes, continue" / "No, quit"). The Antigravity and Codex patterns
come from their installed binaries and herdr's detection rules rather than from live captures. herdr does not flag a
Codex trust dialog as blocked, so for Codex Drover relies on the on-screen match above; a Codex dialog that herdr
reports as idle is left for you. Turn the feature off with the
**Auto-accept folder trust** setting or `HV_AUTO_TRUST=off`. The security rule is in [SECURITY.md](../SECURITY.md).

## Spaces overview

Tap **Spaces** next to Voice / Chat only (it shows a red count when a space is blocked), or say "spaces overview" or
"what's happening". You get one big card per open space, blocked spaces first with a red **Blocked** badge, then working,
then idle: **Last** (the last thing the assistant said or did, with its age), **Now** (working, idle or blocked, plus a
one-line description of the current task), and **Next** (recommended next steps). Tap a card to open that space's chat.
**Read overview** speaks one sentence per space (tap again to stop). The view refreshes every 15 seconds and when the app
regains focus. It is read-only and separate from the chat views; nothing from one space is added to another space's chat.

How it is built (`GET /api/overview`, same cookie auth as everything else, results cached about 4 seconds, and per space
until its transcript or status changes): status comes from herdr (helpers busy in the space are counted); Last and Now
come from the parent pane's newest Claude Code transcript (last assistant text trimmed to two sentences, last human
prompt, last tool call), or the pane's screen text if no transcript is found; a blocked space shows the question its
approval dialog asks. Next is, in order: pending items from the last TodoWrite, a "Next steps / Recommended" list in the
last reply, or the question the reply ended with ("want me to ...?"). It is deterministic extraction only: no model is
called and there is no paid API. (The Claude CLI could be used for nicer summaries behind a cache keyed on the
transcript, but the repo had no existing way to do that, so it was not added.) Two spaces sharing the same working
folder share a transcript lookup, so their cards can show the same text.
