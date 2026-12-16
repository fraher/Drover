# Drover

**Drover** is a phone app for running your AI coding agents. You talk or type to them from your phone, and they
work in your projects on your computer.

It sits on top of [herdr](https://github.com/herdrdev/herdr), which runs your agents in panes, grouped into one
workspace per project. Drover adds:

- **Voice and chat** from your phone, installed as a home-screen app.
- **A spaces overview:** one card per project showing what its agent did last, what it is doing now, and what it
  suggests next.
- **Starting new projects** from your phone, with your default agent running in them.
- **Control between projects:** a project only hears its own agent unless you allow more in Settings.

Drover does not run agents itself and does not replace herdr. Everything runs on your own computer, and your phone
reaches it over your private network.

> **Security:** a phone paired to Drover can type into your agents, which means running commands as you. Keep it on
> your private network and treat the pairing link like a password. See [SECURITY.md](SECURITY.md).

## What you need

- **Linux**. Drover's server and tests run without herdr, but to talk to agents you need **herdr** installed and running, with at least one workspace open.
- **An agent CLI** in herdr, such as Claude Code (`claude`), Codex (`codex`), or Antigravity (`agy`). Use your own
  accounts. Drover never signs in for you.

> **Known issue: sign in on the computer itself.** You can't sign in to your agent subscriptions remotely from Drover
> or your phone. Sign in to each agent (for example, run `claude` and log in) directly on the machine that runs Drover.
> If a login expires, the token only refreshes after you sign in again at that machine.
- **A private network** between your computer and your phone. `run.sh` is set up for [Tailscale](https://tailscale.com).
  Other VPNs can work too; AGENTS.md explains how.
- **Python 3** and a phone.

## Getting started

### Option 1: let your agent install it (recommended)

Open a terminal in the folder where you cloned this repo, start your agent there, and say:

> Read AGENTS.md and install Drover for this machine.

- **Claude Code:** run `claude`, then paste the line.
- **Codex:** run `codex`, then paste the line.
- **Antigravity:** start `agy` in that folder and paste the line.

[AGENTS.md](AGENTS.md) is the install guide. It checks what you already have, asks only the questions that change
the result (such as your private hostname), runs the setup, starts Drover, and checks it works. It won't expose
Drover publicly, and it won't change your network without asking.

### Option 2: install it yourself

    ./setup.sh     # creates .venv, installs what it needs, downloads the default voice
    ./run.sh       # starts Drover and serves it over HTTPS on your private network (set up for Tailscale)

The first time, `run.sh` may ask you to run this once: `sudo tailscale set --operator=$USER`. Then open the link it
prints on your phone. The link pairs your phone, and the app installs to your home screen.

## Settings

Open the **gear** in the top right. The main settings are:

- **Projects:** which folders the phone can see, where new projects go, and your default agent.
- **Cross-project access:** which projects can hear from each other.
- **Voice:** the spoken voice, and optionally the more natural Kokoro voice.
- **Listening:** the speech model, plus extra words to help it spell project names.
- **Phone and network:** your private hostname, so the link on your phone works.
- **Extras:** an optional news briefing from a server you run.
- **Advanced:** the port and the speech device.

Settings save to a private file, and you don't need to edit anything by hand. An environment variable overrides a
setting and shows as locked. Some changes need a restart, which the panel marks.

## More

- [docs/REFERENCE.md](docs/REFERENCE.md): how each part works, uploads, voice licensing, and the spaces overview.
- [SECURITY.md](SECURITY.md): the threat model and how to report a problem.
- Tests: `./run_tests.sh`. The unit tests always run. The browser checks need Node.js and Playwright, and are skipped
  with a notice if they aren't installed.

---

Created by [Fraher AI](https://www.fraher.ai).
