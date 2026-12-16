#!/usr/bin/env python3
"""herdr-voice: push-to-talk voice bridge from a phone to herdr agent panes.

Phone records audio -> faster-whisper transcribes -> `herdr agent send` types it
into the chosen agent pane -> wait for the agent to go idle -> read the reply
from the Claude Code session transcript -> Piper speaks it back.

Binds to 127.0.0.1 only; expose it to your tailnet with `tailscale serve`.
"""
import json
import os
import re
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
import uuid
import datetime
import wave
import io
import shutil
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parent
PROJECTS_DIR = Path.home() / ".claude" / "projects"
TOKEN_FILE = Path.home() / ".config" / "herdr-voice" / "token"

# ---------------------------------------------------------------- settings (config file + env + defaults)
# Every user-facing knob resolves in this order: an environment variable (HV_*) wins, else the value in the
# config file (~/.config/herdr-voice/config.json, override HV_CONFIG_FILE), else a built-in default. The app's
# Settings panel reads and writes the config file over /api/settings, so a non-technical user never edits env
# vars. Defaults are deliberately NEUTRAL (no personal folders): the file/audio-folder features stay inactive
# until the user adds folders. See config.example.json.
CONFIG_FILE = Path(os.environ.get("HV_CONFIG_FILE", str(Path.home() / ".config" / "herdr-voice" / "config.json")))
_config_lock = threading.Lock()

# One registry drives both the resolver and the API. restart=True means the change only takes effect on the
# next server start (it is bound once, at startup); restart=False means it is re-read live on save.
def _voice_files():
    """Piper voice models actually installed in voices/, as full paths, so the settings dropdown only offers
    files that exist."""
    d = ROOT / "voices"
    try:
        return sorted(str(p) for p in d.glob("*.onnx"))
    except OSError:
        return []


def _folder_suggestions(limit=12):
    """Project folders the user probably wants to share: immediate subfolders of common project parents, skipping
    hidden and empty-name entries. Suggestions only; nothing is shared until the user picks them."""
    home = Path.home()
    out = []
    for parent in ("Documents/repos", "code", "projects", "src", "Projects", "dev"):   # project parents, not Documents itself
        base = home / parent
        try:
            kids = sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            continue
        for p in kids:
            if str(p) not in out:
                out.append(str(p))
            if len(out) >= limit:
                return out
    return out


def _host_suggestions():
    """Private addresses this machine can be reached at: its own Tailscale name, other Tailscale devices, and
    addresses on VPN/tunnel interfaces (WireGuard, Tailscale, ZeroTier). Empty when there is no private network."""
    out = []
    try:
        res = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=2)
        j = json.loads(res.stdout or "{}")
        for node in [j.get("Self") or {}] + list((j.get("Peer") or {}).values()):
            dns = (node.get("DNSName") or "").rstrip(".")
            if dns and dns not in out:
                out.append(dns)
    except Exception:  # noqa: BLE001 - tailscale missing or not running is normal
        pass
    try:
        res = subprocess.run(["ip", "-o", "-4", "addr", "show"], capture_output=True, text=True, timeout=2)
        for ln in res.stdout.splitlines():
            parts = ln.split()
            if len(parts) < 4 or not re.match(r"(wg|tailscale|tun|utun|zt)", parts[1].rstrip(":")):
                continue
            addr = parts[3].split("/")[0]
            if addr not in out:
                out.append(addr)
    except Exception:  # noqa: BLE001 - no iproute2 (e.g. macOS) is fine
        pass
    return out


def browse_folders(path=None):
    """List subfolders for the folder picker. Only folders inside the user's home are offered, hidden ones are
    skipped, and nothing is shared until the user picks it. Raises ValueError for anything outside home."""
    home = Path.home().resolve()
    p = Path(path).expanduser().resolve() if path else home
    if p != home and home not in p.parents:
        raise ValueError("folders must be inside your home folder")
    if not p.is_dir():
        raise ValueError("that is not a folder")
    try:
        kids = sorted(c for c in p.iterdir() if c.is_dir() and not c.name.startswith("."))
    except OSError:
        raise ValueError("that folder cannot be opened")
    return {"path": str(p), "parent": str(p.parent) if p != home else None,
            "dirs": [{"name": c.name, "path": str(c)} for c in kids[:300]]}


def _ssh_hosts(limit=20):
    """Host aliases from ~/.ssh/config (wildcards skipped). Only names are read, never keys."""
    try:
        lines = (Path.home() / ".ssh" / "config").read_text().splitlines()
    except OSError:
        return []
    hosts = []
    for ln in lines:
        m = re.match(r"\s*Host\s+(.+)$", ln, re.I)
        if not m:
            continue
        for h in m.group(1).split():
            if any(c in h for c in "*?!") or h in hosts:
                continue
            hosts.append(h)
    return hosts[:limit]


def _hint_suggestions(limit=12):
    """Words worth telling Whisper: the names of the project folders the user already shares. Tap to add."""
    names = []
    for p in [Path(x) for x in list(cfg("file_roots")) + _folder_suggestions()]:
        n = p.name
        if n and n not in names and not n.startswith("."):
            names.append(n)
    return names[:limit]


# "suggest" feeds the dropdown only: the field still accepts any value, so power users can type their own.
# "choices" is different: it is enforced by validation.
SETTINGS = [
    {"key": "file_roots", "env": "HV_FILE_ROOTS", "type": "list", "restart": False,
     "group": "Projects", "label": "Project folders",
     "help": "Folders the phone may browse and download files from. Empty means file sharing is off.",
     "default": []},
    {"key": "audio_roots", "env": "HV_AUDIO_ROOTS", "type": "list", "restart": False,
     "group": "Projects", "label": "Audio folders",
     "help": "Where to look for audio a skill just produced, for the 'play the latest' command. Empty disables it.",
     "default": []},
    {"key": "parent_agent", "env": "HV_PARENT_AGENT", "type": "str", "restart": False,
     "group": "Projects", "label": "Default assistant", "choices": ["claude", "codex", "agy", "none"],
     "help": "Which assistant represents a space in the selector when a space has more than one. "
             "'none' ignores the assistant type.",
     "default": "claude"},
    {"key": "projects_root", "env": "HV_PROJECTS_ROOT", "type": "folder", "restart": False,
     "group": "Projects", "label": "New projects folder",
     "help": "New project folders are created inside this folder. Blank uses Documents/repos in your home folder.",
     "default": ""},
    {"key": "orchestrator", "env": "HV_ORCHESTRATOR", "type": "str", "restart": False,
     "group": "Projects", "label": "Orchestrator space", "hidden": True,
     "help": "The one space allowed to hear replies from other spaces (its workspace id, e.g. w2). "
             "'none' isolates every space. Blank uses the space that launched the app.",
     "default": ""},
    {"key": "port", "env": "HV_PORT", "type": "int", "restart": True,
     "group": "Advanced", "label": "Port",
     "help": "The local port the server listens on. Changing it needs a restart.",
     "suggest": [8790, 8791, 8080],
     "default": 8790},
    {"key": "public_host", "env": "HV_PUBLIC_HOST", "type": "str", "restart": True,
     "group": "Phone & network", "label": "Public host",
     "help": "Your private hostname (e.g. a Tailscale name) used only to print the phone link at startup.",
     "suggest": _host_suggestions, "pick_only": True,
     "empty_hint": "No private address found. Connect your VPN or Tailscale, then reopen Settings.",
     "default": ""},
    {"key": "tts", "env": "HV_TTS", "type": "str", "restart": False,
     "group": "Voice", "label": "Voice engine", "choices": ["piper", "kokoro"],
     "help": "Which text-to-speech engine speaks replies by default.",
     "default": "piper"},
    {"key": "piper_voice", "env": "HV_PIPER_VOICE", "type": "str", "restart": False,
     "group": "Voice", "label": "Piper voice file",
     "help": "The Piper voice used for speech. Pick an installed voice, or type a path to another .onnx file.",
     "suggest": _voice_files,
     "default": str(ROOT / "voices" / "en_US-amy-medium.onnx")},
    {"key": "kokoro_voice", "env": "HV_KOKORO_VOICE", "type": "str", "restart": False,
     "group": "Voice", "label": "Kokoro voice",
     "help": "The voice used when the Natural (Kokoro) engine is selected.",
     "suggest": ["af_heart", "af_bella", "am_michael", "bf_emma"],
     "default": "af_heart"},
    {"key": "whisper_model", "env": "HV_WHISPER_MODEL", "type": "str", "restart": True,
     "group": "Listening", "label": "Whisper model",
     "help": "Speech-to-text model. Larger is more accurate and slower. Needs a restart.",
     "suggest": ["tiny.en", "base.en", "small.en", "medium.en", "large-v3"],
     "default": "small.en"},
    {"key": "whisper_device", "env": "HV_WHISPER_DEVICE", "type": "str", "restart": True,
     "group": "Advanced", "label": "Whisper device", "choices": ["cpu", "cuda"],
     "help": "Run transcription on cpu or cuda (GPU). Needs a restart and the CUDA libraries.",
     "default": "cpu"},
    {"key": "whisper_hints", "env": "HV_WHISPER_HINTS", "type": "str", "restart": False,
     "group": "Listening", "label": "Vocabulary hints", "multi": True, "suggest": _hint_suggestions,
     "help": "Extra words (project or plugin names) so Whisper spells them right.",
     "default": ""},
    {"key": "news_host", "env": "HV_NEWS_HOST", "type": "str", "restart": False,
     "group": "Extras", "label": "News host",
     "help": "An SSH host you run yourself for the optional daily news briefing. Blank keeps the feature off.",
     "suggest": _ssh_hosts, "pick_only": True,
     "empty_hint": "No SSH hosts in ~/.ssh/config. Add one there to enable the news briefing.",
     "default": ""},
]
_SETTINGS_BY_KEY = {s["key"]: s for s in SETTINGS}


def _load_config():
    """The config file as a dict; a missing or invalid file is an empty dict (never raises)."""
    try:
        data = json.loads(CONFIG_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001  (missing file, bad JSON, perms — all mean "no config")
        return {}


CONFIG = _load_config()


def _coerce(spec, raw, from_env):
    """Turn a raw env string or stored JSON value into the setting's typed value. Raises ValueError if invalid."""
    t = spec["type"]
    if t == "list":
        if from_env or isinstance(raw, str):
            items = [x.strip() for x in str(raw).split(os.pathsep)]
        elif isinstance(raw, (list, tuple)):
            items = [str(x).strip() for x in raw]
        else:
            raise ValueError("expected a list of folders")
        return [x for x in items if x]
    if t == "int":
        return int(str(raw).strip())
    # str
    val = str(raw).strip()
    choices = spec.get("choices")
    if choices and val and val.lower() not in choices:
        raise ValueError(f"must be one of {', '.join(choices)}")
    return val.lower() if choices else val


def _resolve(key):
    """(value, source) for a setting. source is 'env', 'config' or 'default'. Env (non-empty) wins, then config."""
    spec = _SETTINGS_BY_KEY[key]
    env_raw = os.environ.get(spec["env"])
    if env_raw is not None and env_raw.strip() != "":
        try:
            return _coerce(spec, env_raw, True), "env"
        except ValueError:
            pass
    if key in CONFIG and CONFIG[key] not in (None, "", []):
        try:
            return _coerce(spec, CONFIG[key], False), "config"
        except ValueError:
            pass
    return spec["default"], "default"


def cfg(key):
    """The effective value of a setting (env > config file > built-in default)."""
    return _resolve(key)[0]


PORT = int(cfg("port"))
WHISPER_MODEL = cfg("whisper_model")
PIPER_VOICE = cfg("piper_voice")
SPEAK_LIMIT = int(os.environ.get("HV_SPEAK_LIMIT", "1200"))
# Transcription hint: a few domain words so Whisper spells them right. Generic base, plus any vocabulary hints
# the user set (HV_WHISPER_HINTS or the config file). HV_WHISPER_PROMPT still overrides the whole prompt.
_WHISPER_BASE = "Claude, herdr, workspace, repo, commit, pull request, worktree."
WHISPER_PROMPT = os.environ.get(
    "HV_WHISPER_PROMPT",
    _WHISPER_BASE + ((" " + cfg("whisper_hints")) if cfg("whisper_hints") else ""),
)


def load_token():
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tok = TOKEN_FILE.read_text().strip() if TOKEN_FILE.exists() else ""
    if not tok:  # missing or empty — never fail open with a blank token
        tok = secrets.token_urlsafe(18)
        tmp = TOKEN_FILE.with_suffix(TOKEN_FILE.suffix + ".tmp")
        tmp.write_text(tok)
        tmp.chmod(0o600)
        tmp.replace(TOKEN_FILE)  # atomic; final file keeps 0600
    return tok


TOKEN = load_token()

# TTS comparison clips, playable hands-free via the "play the voice samples" command.
VOICE_SAMPLE_DIR = Path(os.environ.get(
    "HV_VOICE_SAMPLE_DIR", str(Path.home() / ".local" / "share" / "herdr-voice" / "samples")))
VOICE_SAMPLES = {   # name -> (spoken label, file); fixed allowlist, in play order
    "piper_amy_short": ("Current voice, Amy", "piper_amy_short.mp3"),
    "kokoro_af_heart_short": ("Heart", "kokoro_af_heart_short.mp3"),
    "kokoro_af_bella_short": ("Bella", "kokoro_af_bella_short.mp3"),
    "kokoro_am_michael_short": ("Michael", "kokoro_am_michael_short.mp3"),
    "kokoro_bf_emma_short": ("Emma", "kokoro_bf_emma_short.mp3"),
}

# ---------------------------------------------------------------- speech models

_whisper = None
_whisper_lock = threading.Lock()
_piper = None
_piper_lock = threading.Lock()


def whisper():
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            # CPU by default: the CUDA path needs libcublas/cuDNN 12 in the venv
            # (pip install nvidia-cublas-cu12 nvidia-cudnn-cu12), then HV_WHISPER_DEVICE=cuda.
            if cfg("whisper_device") == "cuda":
                _whisper = WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16")
            else:
                _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        return _whisper


def piper_voice():
    global _piper
    with _piper_lock:
        if _piper is None:
            if not Path(PIPER_VOICE).exists():
                raise RuntimeError(
                    f"Piper voice not found at {PIPER_VOICE}. Run ./setup_voice.sh to download it "
                    "(or set HV_PIPER_VOICE to a voice you have).")
            from piper import PiperVoice
            _piper = PiperVoice.load(PIPER_VOICE)
        return _piper


def transcribe(audio: bytes, suffix: str) -> str:
    import numpy as np
    with tempfile.NamedTemporaryFile(suffix=suffix) as f:
        f.write(audio)
        f.flush()
        raw = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", f.name,
             "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            capture_output=True, check=True).stdout
    samples = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if samples.size < 16000 * 0.3:
        return ""
    model = whisper()
    with _whisper_lock:
        segments, _ = model.transcribe(samples, initial_prompt=WHISPER_PROMPT, vad_filter=True)
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7).strip()
    # Whisper's usual inventions on noise (road hum, a door closing)
    if re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUCINATIONS:
        return ""
    return text


# ---------------------------------------------------------------- semantic turn detection
# Heuristic "has the user finished their thought?" on a Whisper transcript. No LLM.

TURN_COMMANDS = {
    "stop", "stop it", "stop stop", "cancel", "cancel that", "interrupt", "abort", "never mind", "nevermind",
    "stop the task", "stop talking", "quiet", "be quiet", "shut up", "silence", "shush", "skip", "skip it",
    "approve", "approved", "allow", "allow it", "yes", "yes approve", "yes allow", "go ahead", "do it", "okay", "ok",
    "deny", "denied", "no", "reject", "don't", "do not", "no deny", "mute", "stop listening", "go to sleep",
    "mute mic", "mute the mic", "repeat", "repeat that", "say that again", "say again", "what was that",
    "play the news", "play news", "the news", "news", "news briefing", "play the briefing", "morning briefing",
    "daily briefing", "play the morning news", "play my news", "play the ai news", "play the news briefing",
    "spaces overview", "overview", "read overview", "read the overview", "show spaces", "show overview", "back to chat",
    "close overview", "play the latest audio", "play latest audio", "play the podcast", "play the latest podcast", "play my podcast",
    "play the latest episode", "play the episode", "play the audio", "latest podcast", "latest audio",
}
_NUMW = "one|won|two|to|too|three|four|for|five|six|seven|eight|nine|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|\\d"
_OPTION_RE = re.compile(r"^(?:pick |choose |select |go with )?(?:option|number|choice) (?:%s)$|^(?:pick |choose |select |go with )(?:%s)$|^the (?:first|second|third|fourth|fifth) one$" % (_NUMW, _NUMW))

# Incomplete even if Whisper added a period ("...about the paper and.")
_ALWAYS_OPEN = set("""and but because or the a an of with which if when um uh umm uhh er erm hmm as my your our their
whether while although though unless until also plus cause cuz""".split())
# Incomplete only when there is no terminal punctuation ("I think so." is fine)
_MAYBE_OPEN = set("""so then to for that like on in at about from by into onto is are was were can could would should
will do does did have has had i we you it they he she what how why where who not be been than there this these those
over under around after before between through just really actually basically kind sort""".split())
_OPEN_PHRASES = ("i mean", "you know", "what about", "how about", "kind of", "sort of", "as well as", "in order to",
                 "going to", "want to", "need to", "have to", "trying to", "looking at", "is there anything")


def classify_turn(text: str) -> dict:
    """{'complete': bool, 'confidence': 'high'|'low'} for a transcript of the user's speech so far."""
    t = (text or "").strip()
    if not t:
        return {"complete": True, "confidence": "low"}
    plain = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", t.lower())).strip()
    words = plain.split()
    if plain in TURN_COMMANDS or _OPTION_RE.match(plain):
        return {"complete": True, "confidence": "high"}
    if not words:
        return {"complete": True, "confidence": "low"}
    tail = t.rstrip("\"')]} \t")
    if re.search(r"(\.\.\.|\u2026|,|;|:|-|\u2014|\u2013)$", tail):
        return {"complete": False, "confidence": "high"}
    if t.count('"') % 2 or t.count("(") > t.count(")") or t.count("\u201c") > t.count("\u201d"):
        return {"complete": False, "confidence": "high"}
    last = words[-1]
    punct = tail[-1:] if tail[-1:] in ".?!" else ""
    tail2 = " ".join(words[-2:])
    tail3 = " ".join(words[-3:])
    if punct in ("?", "!"):
        return {"complete": True, "confidence": "high"}
    if last in _ALWAYS_OPEN:
        return {"complete": False, "confidence": "high" if not punct else "low"}
    if tail2 in _OPEN_PHRASES or tail3 in _OPEN_PHRASES:
        return {"complete": False, "confidence": "high" if not punct else "low"}
    if punct == ".":
        return {"complete": True, "confidence": "high"}
    # No terminal punctuation: Whisper usually punctuates finished sentences.
    if last in _MAYBE_OPEN:
        return {"complete": False, "confidence": "high"}
    if len(words) > 4 or words[0] in ("if", "when", "while", "although", "because", "unless", "since", "whenever"):
        return {"complete": False, "confidence": "low"}
    return {"complete": True, "confidence": "low"}


HALLUCINATIONS = {"thank you", "thanks", "thanks for watching", "thank you for watching", "you", "bye",
                  "so", "uh", "um", "hmm", "the end", "subtitles by the amaraorg community"}


def synthesize(text: str) -> bytes:
    import numpy as np
    voice = piper_voice()
    raw = io.BytesIO()
    with _piper_lock, wave.open(raw, "wb") as wf:
        voice.synthesize_wav(text, wf)
    raw.seek(0)
    with wave.open(raw, "rb") as rf:
        sr = rf.getframerate()
        x = np.frombuffer(rf.readframes(rf.getnframes()), np.int16).astype(np.float32) / 32768.0
    # Piper renders right up to full scale (and clips a few samples). Phone speakers and
    # car Bluetooth turn those peaks into pops, so leave headroom and soften what's left.
    peak = float(np.abs(x).max()) or 1.0
    x = x * (HEADROOM / peak)
    x = np.tanh(x * 1.2) / np.tanh(1.2)                 # gentle soft-clip, no hard edges
    n = min(len(x) // 4, int(sr * 0.01))
    if n:
        x[:n] *= np.linspace(0, 1, n); x[-n:] *= np.linspace(1, 0, n)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return out.getvalue()


HEADROOM = float(os.environ.get("HV_HEADROOM", "0.6"))   # peak level, 0.6 is about -4.4 dB


# ---------------------------------------------------------------- optional Kokoro backend
# Kokoro (and its espeak-ng dependency, GPL-3.0) lives in a separate venv and process
# (kokoro_worker.py); this server only talks to it over stdin/stdout. See README.

KOKORO_DIR = Path(os.environ.get("HV_KOKORO_DIR", str(Path.home() / ".local" / "share" / "herdr-voice" / "kokoro")))
KOKORO_VOICE = cfg("kokoro_voice")
KOKORO_IDLE = int(os.environ.get("HV_KOKORO_IDLE", "1800"))        # stop the worker after this many idle seconds
DEFAULT_TTS = cfg("tts")                                          # engine when a request doesn't name one
KOKORO_GAIN = 0.7


def pick_engine(name):
    name = (name or DEFAULT_TTS or "piper").strip().lower()
    return "kokoro" if name == "kokoro" else "piper"


class KokoroWorker:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.last = 0.0
        self.fail_until = 0.0           # after a failed start, don't retry for a bit (callers fall back to Piper)

    def available(self):
        return (KOKORO_DIR / "venv" / "bin" / "python").exists() and (KOKORO_DIR / "kokoro-v1.0.onnx").exists()

    def _start(self):
        if time.time() < self.fail_until:
            raise RuntimeError("kokoro unavailable (recent failure)")
        if not self.available():
            raise RuntimeError("kokoro not installed (run setup_kokoro.sh)")
        env = dict(os.environ, HV_KOKORO_DIR=str(KOKORO_DIR))
        proc = subprocess.Popen([str(KOKORO_DIR / "venv" / "bin" / "python"), str(ROOT / "kokoro_worker.py")],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        timer = threading.Timer(90, proc.kill)
        timer.start()
        try:
            line = proc.stdout.readline()
            if not line or not json.loads(line).get("ready"):
                raise RuntimeError("kokoro worker did not start")
        except Exception:
            self.fail_until = time.time() + 60
            proc.kill()
            raise
        finally:
            timer.cancel()
        self.proc = proc

    def synth(self, text, voice=None):
        """float32 numpy array + sample rate; raises on any failure."""
        import numpy as np
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            proc = self.proc
            timer = threading.Timer(60, proc.kill)
            timer.start()
            try:
                proc.stdin.write(json.dumps({"text": text, "voice": voice or KOKORO_VOICE}).encode() + b"\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("kokoro worker died")
                h = json.loads(line)
                if not h.get("ok"):
                    raise RuntimeError(h.get("error", "kokoro error"))
                buf = proc.stdout.read(h["n"])
                if len(buf) != h["n"]:
                    raise RuntimeError("kokoro worker died")
            except Exception:
                proc.kill()
                self.proc = None
                raise
            finally:
                timer.cancel()
            self.last = time.time()
            return np.frombuffer(buf, np.float32).copy(), h["sr"]

    def reap_idle(self):
        with self.lock:
            if self.proc and self.proc.poll() is None and time.time() - self.last > KOKORO_IDLE:
                self.proc.kill()
                self.proc = None


_kokoro = KokoroWorker()


def _wav16(x, sr):
    import numpy as np
    x = np.tanh(x * KOKORO_GAIN * 1.2) / np.tanh(1.2)            # fixed gain (chunks must match in level) + soft clip
    n = min(len(x) // 4, int(sr * 0.008))
    if n:
        x[:n] *= np.linspace(0, 1, n); x[-n:] *= np.linspace(1, 0, n)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def synth_kokoro(text):
    x, sr = _kokoro.synth(text)
    return _wav16(x, sr)


# Small LRU of finished audio keyed by engine+text, so repeating a reply (or a reload that asks for the same
# parts again) never re-synthesizes. Bounded by entries and bytes.
_tts_cache = {}                    # key -> (wav, engine_used); dict order = recency
_tts_cache_lock = threading.Lock()
TTS_CACHE_ENTRIES, TTS_CACHE_BYTES = 96, 60 * 1024 * 1024


def _cache_key(engine, text):
    import hashlib
    return hashlib.sha1(f"{engine}\0{text}".encode()).hexdigest()


def cache_get(engine, text):
    with _tts_cache_lock:
        k = _cache_key(engine, text)
        v = _tts_cache.pop(k, None)
        if v:
            _tts_cache[k] = v
        return v


def cache_put(engine, text, wav, used):
    if not wav:
        return
    with _tts_cache_lock:
        _tts_cache[_cache_key(engine, text)] = (wav, used)
        while len(_tts_cache) > TTS_CACHE_ENTRIES or sum(len(v[0]) for v in _tts_cache.values()) > TTS_CACHE_BYTES:
            _tts_cache.pop(next(iter(_tts_cache)))


def tts(text, engine="piper"):
    """(wav bytes, engine actually used). Kokoro failures fall back to Piper. Results are cached by text."""
    hit = cache_get(engine, text)
    if hit:
        return hit
    if engine == "kokoro":
        try:
            r = synth_kokoro(text), "kokoro"
            cache_put(engine, text, *r)
            return r
        except Exception as e:  # noqa: BLE001
            print(f"kokoro failed, using piper: {e}", flush=True)
    r = synthesize(text), "piper"
    cache_put(engine, text, *r)
    return r


# Chunk size ramps up: a small first chunk so sound starts fast, then each next chunk may hold about 1.8x the
# words of the one before (min 18, max 70). Kokoro runs at roughly 0.4x real time, so chunk i+1 is finished
# while chunk i is still playing, and later chunks get more context for better prosody.
CHUNK_GROWTH, CHUNK_MIN, CHUNK_MAX = 1.8, 18, 70


def split_chunks(text):
    """Sentence-aligned chunks with a growing size limit. A sentence is never split unless it is very long."""
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    out = []
    for s in sents:                                           # very long sentence: split at clause punctuation
        if len(s.split()) <= CHUNK_MAX + 20:
            out.append(s); continue
        cur = []
        for piece in re.split(r"(?<=[,;:])\s+", s):
            if cur and len(" ".join(cur + [piece]).split()) > CHUNK_MAX:
                out.append(" ".join(cur)); cur = []
            cur.append(piece)
        if cur:
            out.append(" ".join(cur))
    chunks, cur = [], []
    wc = lambda c: len(c.split())
    for s in out:
        limit = max(CHUNK_MIN, min(CHUNK_MAX, int(CHUNK_GROWTH * wc(chunks[-1])))) if chunks else 14
        if cur and sum(wc(c) for c in cur) + wc(s) > limit:
            chunks.append(" ".join(cur)); cur = []
            limit = max(CHUNK_MIN, min(CHUNK_MAX, int(CHUNK_GROWTH * wc(chunks[-1]))))
        cur.append(s)
        if not chunks and sum(wc(c) for c in cur) >= 6:            # first chunk: one sentence is enough
            chunks.append(" ".join(cur)); cur = []
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def kparts(holder):
    """Start (once) background Kokoro synthesis of holder['speech'] in order; returns the part list."""
    with _kparts_lock:
        if "kparts" not in holder:
            parts = [{"text": t, "ev": threading.Event(), "audio": None, "engine": None} for t in split_chunks(holder.get("speech", ""))]
            holder["kparts"] = parts
            def run():                       # every part starts right away, in order, back to back
                for pt in parts:
                    try:
                        pt["audio"], pt["engine"] = tts(pt["text"], "kokoro")
                    except Exception as e:  # noqa: BLE001
                        print(f"tts part failed: {e}", flush=True)
                    finally:
                        pt["ev"].set()
            threading.Thread(target=run, daemon=True).start()
        return holder["kparts"]


_kparts_lock = threading.Lock()


def serve_audio(holder, q, piper_default):
    """(status, body, headers) for /api/audio and /api/event-audio, honoring ?engine= and ?part=."""
    engine = pick_engine(q.get("engine", [None])[0])
    if engine == "kokoro" and holder.get("speech"):
        parts = kparts(holder)
        try:
            i = int(q.get("part", ["0"])[0])
        except ValueError:
            i = 0
        if not 0 <= i < len(parts):
            return 404, {"error": "no such part"}, {}
        pt = parts[i]
        if not pt["ev"].wait(40) or not pt["audio"]:    # worker slow or stuck: Piper for this chunk
            wav, used = tts(pt["text"], "piper")
        else:
            wav, used = pt["audio"], pt["engine"]
        return 200, wav, {"X-HV-Parts": str(len(parts)), "X-HV-Engine": used}
    if holder.get("pev"):                                 # a streamed segment already being synthesized by Piper
        holder["pev"].wait(40)
    audio = holder.get("audio")
    if not audio and holder.get("speech"):
        audio = holder["audio"] = tts(holder["speech"], "piper")[0]
    return 200, audio or b"", {"X-HV-Parts": "1", "X-HV-Engine": "piper"}


_SPEAK_RE = re.compile(r"<speak>(.*?)</speak>", re.S | re.I)


def split_speak(reply: str):
    """(display, spoken): `reply` without <speak> blocks, and the blocks joined (None if absent)."""
    reply = reply or ""
    blocks = [b.strip() for b in _SPEAK_RE.findall(reply) if b.strip()]
    display = _SPEAK_RE.sub("", reply)
    display = re.sub(r"</?speak>", "", display, flags=re.I)      # stray/unclosed tags
    display = re.sub(r"\n{3,}", "\n\n", display).strip()
    spoken = "\n\n".join(blocks) if blocks else None
    if not display and spoken:
        display = spoken
    return display, spoken


def speech_for(reply: str) -> str:
    """Text to speak for a reply: only the <speak> blocks if present, else the reply itself."""
    display, spoken = split_speak(reply)
    return speakable(spoken if spoken is not None else display)


def speakable(md: str) -> str:
    s = re.sub(r"</?speak>", " ", md, flags=re.I)
    s = re.sub(r"```.*?```", " (skipping some code) ", s, flags=re.S)
    s = re.sub(r"<svg\b.*?</svg>", " ", s, flags=re.S | re.I)      # inline graphics
    s = re.sub(r"<iframe\b.*?</iframe>|<iframe\b[^>]*>", " ", s, flags=re.S | re.I)   # interactive embeds
    s = re.sub(r"(?i)!?\[\s*interactive\b[^\]]*\](\([^)]*\))?", " ", s)          # [interactive: path] / [interactive](path)
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)                    # markdown images
    s = re.sub(r"<img\b[^>]*>", " ", s, flags=re.I)
    s = re.sub(r"(?mi)^[ \t]*`?(?:file://)?(?:/|~/)\S+\.(?:png|jpe?g|gif|webp|svg)`?[ \t]*$", " ", s)  # bare image paths
    s = re.sub(r"<[a-zA-Z/][^>]*>", " ", s)                          # leftover html tags
    s = re.sub(r"(?m)^\s*\|.*\|\s*$\n?", "", s)            # tables
    # links to local files become just their title (never a path); a bare path as the title is dropped
    s = re.sub(r"\[([^\]]*)\]\(\s*<?(?:file://|/|~/)[^)]*\)",
               lambda m: " " if re.match(r"\s*(?:file://|/|~/)", m.group(1)) else m.group(1), s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)         # links
    s = re.sub(r"https?://\S+", "a link", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"(?m)^\s*(#+|>|[-*•]|\d+\.)[ \t]+(.*?)[.:;,]?[ \t]*$",  # headings, quotes, bullets
               lambda m: m.group(2) + ("" if m.group(2)[-1:] in "?!" else "."), s)
    s = re.sub(r"[*_]{1,3}([^*_]+)[*_]{1,3}", r"\1", s)    # emphasis
    s = s.replace("→", " to ").replace("—", ", ").replace("·", ",")
    s = re.sub(r"\n{2,}", ". ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\.\s*\.", ".", s)
    if len(s) > SPEAK_LIMIT:
        cut = s[:SPEAK_LIMIT]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        s = (cut[: end + 1] if end > SPEAK_LIMIT // 2 else cut) + " That's the short version. Ask me if you want the rest."
    return s

# ---------------------------------------------------------------- herdr


def herdr(*args, timeout=30):
    r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout)
    out = r.stdout.strip()
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        if r.returncode:
            raise RuntimeError((r.stderr or out).strip())
        return out
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(data["error"].get("message", str(data["error"])))
    if r.returncode:
        raise RuntimeError((r.stderr or out).strip())
    return data.get("result", data) if isinstance(data, dict) else data


# ---------------------------------------------------------------- cross-space access (per space, you choose)
# By default a space hears only its own replies. Each space can be granted more, in Settings:
#   "own"       only its own replies (the default for every space)
#   "selected"  its own replies plus replies from the spaces it lists
#   "all"       replies from every space
# Access is stored per space in the config file as space_access = {workspace_id: {mode, allow}}. The older
# orchestrator setting (HV_ORCHESTRATOR / "orchestrator") still works: it grants "all" to that one space. Nothing
# is granted automatically: the space that launched Drover is NOT special any more.
ACCESS_MODES = ("own", "selected", "all")
_WS_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def _legacy_orchestrator():
    v = cfg("orchestrator").strip()
    return None if (not v or v.lower() in ("none", "off", "no", "false", "0")) else v


def _space_access_map():
    raw = CONFIG.get("space_access")
    return raw if isinstance(raw, dict) else {}


def space_policy(ws):
    """(mode, allowed workspace ids) for a space. An explicit per-space entry wins over the legacy setting."""
    if not ws:
        return ("own", set())
    entry = _space_access_map().get(ws)
    if isinstance(entry, dict) and entry.get("mode") in ACCESS_MODES:
        mode = entry["mode"]
        allow = {str(x) for x in (entry.get("allow") or [])} if mode == "selected" else set()
        return (mode, allow)
    if _legacy_orchestrator() == ws:
        return ("all", set())
    return ("own", set())


def may_hear(receiver_ws, event_ws):
    """True if replies from event_ws should reach a pane in receiver_ws."""
    if receiver_ws and event_ws == receiver_ws:
        return True
    mode, allowed = space_policy(receiver_ws)
    return mode == "all" or (mode == "selected" and bool(event_ws) and event_ws in allowed)


def has_cross_access(ws):
    return space_policy(ws)[0] != "own"


def set_space_access(ws, mode, allow=()):
    """Store one space's access. Raises ValueError for a bad id or mode. 'allow' only applies to 'selected'."""
    ws = str(ws or "").strip()
    if not _WS_RE.fullmatch(ws):
        raise ValueError("workspace id is missing or invalid")
    mode = str(mode or "").strip().lower()
    if mode not in ACCESS_MODES:
        raise ValueError("mode must be own, selected or all")
    picks = []
    if mode == "selected":
        for x in allow or []:
            x = str(x).strip()
            if not _WS_RE.fullmatch(x):
                raise ValueError(f"invalid space id in the selection: {x!r}")
            if x != ws and x not in picks:
                picks.append(x)
    with _config_lock:
        merged = _load_config()
        access = dict(merged.get("space_access") or {})
        access[ws] = {"mode": mode, "allow": picks}
        merged["space_access"] = access
        _write_config(merged)
        CONFIG.clear()
        CONFIG.update(merged)
    return space_policy(ws)


_pane_ws = {}              # pane id -> workspace id (a pane never changes workspace)


def pane_workspace(pane):
    """Workspace id of a pane, or "" if herdr can't say."""
    if pane not in _pane_ws:
        try:
            _pane_ws[pane] = herdr("agent", "get", pane)["agent"].get("workspace_id", "")
        except Exception:  # noqa: BLE001
            return ""
    return _pane_ws[pane]


def is_orchestrator(pane):
    """True if this pane's space has any cross-space access (kept for the existing callers and the restart guard)."""
    return has_cross_access(pane_workspace(pane))


# One entry per space. The user talks to a space, so each workspace is represented by its PARENT pane; the other
# agent panes in it (codex, subagents, helpers) are its children and never appear in the selector or raise events.
# Parent rule (deterministic): among the workspace's agent panes, prefer the main assistant's agent type
# (HV_PARENT_AGENT, default "claude"), then the lowest pane number (p1 before p2 ...). If the parent closes, the
# same rule picks the next pane on the next poll. Nothing here depends on which CLI or subscription a pane uses.
PARENT_AGENT = cfg("parent_agent").strip().lower()


def _pane_num(pane):
    m = re.search(r"(\d+)$", pane or "")
    return int(m.group(1)) if m else 1 << 30


def parent_agents(agents):
    """Reduce herdr agent records (dicts with pane_id, workspace_id, agent) to one parent per workspace."""
    best = {}
    for a in agents:
        key = (PARENT_AGENT not in ("", "none") and (a.get("agent") or "").lower() != PARENT_AGENT,
               _pane_num(a["pane_id"]), a["pane_id"])
        w = a["workspace_id"]
        if w not in best or key < best[w][0]:
            best[w] = (key, a)
    return [v[1] for v in best.values()]


def list_agents():
    labels = {w["workspace_id"]: w["label"] for w in herdr("workspace", "list")["workspaces"]}
    agents = []
    for a in parent_agents(herdr("agent", "list")["agents"]):
        ws = labels.get(a["workspace_id"], a["workspace_id"])
        _pane_ws[a["pane_id"]] = a["workspace_id"]
        agents.append({
            "pane": a["pane_id"],
            "workspace_id": a["workspace_id"],
            "orchestrator": has_cross_access(a["workspace_id"]),
            "label": ws,
            "workspace": ws,
            "status": a.get("agent_status", "unknown"),
            "cwd": a.get("cwd", ""),
            "agent": a.get("agent", ""),
        })
    for x in agents:
        ls = pane_login_state(x)
        if ls:
            x["needs_login"] = ls
    return agents


def agent_status(pane):
    return herdr("agent", "get", pane)["agent"].get("agent_status", "unknown")


def agent_cwd(pane):
    return herdr("agent", "get", pane)["agent"].get("cwd", "")


def _content_text(content):
    if isinstance(content, str):
        return content
    return " ".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")


def _prompt_text(e):
    """Text of a human prompt entry: a normal turn, or a message queued mid-turn."""
    if e.get("type") == "user":
        return _content_text(e.get("message", {}).get("content", ""))
    att = e.get("attachment") or {}
    if e.get("type") == "attachment" and att.get("type") == "queued_command":
        return str(att.get("prompt", ""))
    return ""


def reply_from_transcript(cwd, sent_texts, since):
    """Find the Claude Code session that received our prompts and return the final reply text.

    sent_texts includes messages injected while the agent was working; we start from the
    latest one we can find, whether it became its own turn or was absorbed mid-turn.
    """
    proj = PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd)
    if not proj.is_dir():
        return None
    needles = [t.strip()[:80] for t in sent_texts if t.strip()]
    files = sorted((p for p in proj.glob("*.jsonl") if p.stat().st_mtime >= since - 2),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files:
        entries = []
        with path.open(errors="replace") as fh:
            for line in fh:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        start = None
        for i in range(len(entries) - 1, -1, -1):
            text = _prompt_text(entries[i])
            if text and any(n in text for n in needles):
                start = i
                break
        if start is None:
            continue
        buf = []
        for e in entries[start + 1:]:
            content = e.get("message", {}).get("content", "")
            if e.get("type") == "assistant" and isinstance(content, list):
                for c in content:
                    if c.get("type") == "text" and c.get("text", "").strip():
                        buf.append(c["text"].strip())
                    elif c.get("type") == "tool_use":
                        buf = []          # only keep the text after the last tool call
            elif e.get("type") == "user":
                if (e.get("origin") or {}).get("kind") == "human":
                    break             # next human prompt: the reply turn is over
                if isinstance(content, list) and any(
                        c.get("type") == "tool_result" for c in content if isinstance(c, dict)):
                    buf = []
        return "\n\n".join(buf)
    return None


def reply_from_screen(pane):
    text = herdr("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "60")
    if isinstance(text, dict):
        text = text.get("text") or text.get("content") or json.dumps(text)
    return str(text).strip()[-3000:]


def _ts(e):
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(e.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def _tail_entries(path, nbytes=262144):
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - nbytes))
        data = fh.read().decode(errors="replace")
    lines = data.splitlines()
    if size > nbytes:
        lines = lines[1:]                      # first line is probably cut off
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def _newest_transcript(cwd, since):
    proj = PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd)
    if not proj.is_dir():
        return None
    files = [p for p in proj.glob("*.jsonl") if p.stat().st_mtime >= since - 2]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


TOOL_ACTIVITY = {
    "Bash": "running a command", "BashOutput": "checking on a background command",
    "WebSearch": "searching the web", "WebFetch": "reading a web page",
    "Edit": "editing a file", "Write": "writing a file", "MultiEdit": "editing a file",
    "NotebookEdit": "editing a notebook", "Read": "reading a file",
    "Grep": "searching the code", "Glob": "looking for files",
    "Task": "waiting on a helper agent", "Agent": "waiting on a helper agent",
    "TodoWrite": "planning the steps", "Skill": "using a skill",
}


def activity_from_transcript(cwd, since):
    """Plain-English description of the latest tool call made since `since`, or None."""
    path = _newest_transcript(cwd, since) if cwd else None
    if not path:
        return None
    for e in reversed(_tail_entries(path)):
        if _ts(e) < since - 1:
            break
        content = e.get("message", {}).get("content", "")
        if e.get("type") == "assistant" and isinstance(content, list):
            for c in reversed(content):
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    name = c.get("name", "")
                    if name.startswith("mcp__"):
                        return "using a tool"
                    return TOOL_ACTIVITY.get(name, "working on it")
    return None


_SCREEN_HINTS = [
    (r"web search|searching the web", "searching the web"),
    (r"\b(task|agent)\(|subagent|background (agent|task)", "waiting on a helper agent"),
    (r"\b(update|edit|write)\(", "editing a file"),
    (r"\bbash\(|running", "running a command"),
    (r"\bread\(", "reading a file"),
    (r"\b(grep|glob|search)\(", "searching the code"),
]


def activity_from_screen(pane):
    try:
        text = reply_from_screen(pane)[-1500:].lower()
    except Exception:  # noqa: BLE001
        return None
    best = None
    for pat, label in _SCREEN_HINTS:
        for m in re.finditer(pat, text):
            if best is None or m.start() >= best[0]:
                best = (m.start(), label)
    return best[1] if best else None


def current_activity(pane, cwd, since):
    return activity_from_transcript(cwd, since) or activity_from_screen(pane) or "thinking it over"


def reply_since(cwd, since, after=None):
    """Reply text produced since `since` (epoch), after the last tool call, ignoring older turns.

    `after` ({"uuid","ts"}) skips everything up to and including an entry that was already spoken.
    """
    path = _newest_transcript(cwd, since)
    if not path:
        return None
    buf = []
    entries = _tail_entries(path, 1048576)
    skip_to = -1
    if after and after.get("uuid"):
        for i, e in enumerate(entries):
            if e.get("uuid") == after["uuid"]:
                skip_to = i
    for i, e in enumerate(entries):
        if i <= skip_to:
            continue
        if after and _ts(e) <= after.get("ts", 0):
            continue
        if _ts(e) < since - 1:
            continue
        content = e.get("message", {}).get("content", "")
        if e.get("type") == "assistant" and isinstance(content, list):
            for c in content:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and c.get("text", "").strip():
                    buf.append(c["text"].strip())
                elif c.get("type") == "tool_use":
                    buf = []
        elif e.get("type") == "user":
            if (e.get("origin") or {}).get("kind") == "human":
                buf = []                  # a human prompt starts the turn; only what follows counts
            elif isinstance(content, list) and any(
                    isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                buf = []
    return "\n\n".join(buf)


DELIVERED = {}            # pane -> {"uuid", "ts"} of the last assistant entry already spoken
FINISHING = set()         # panes whose job is done but whose reply is not yet marked delivered
BG_PENDING = {}           # pane -> {"since"}: a job was answered while the pane kept working in the background


def _blocks(e):
    c = (e.get("message") or {}).get("content", "")
    return c if isinstance(c, list) else []


def transcript_turn(cwd, texts, since):
    """State of the Claude Code turn answering our prompt, from the transcript.

    Returns {"finished": bool, "last_uuid", "last_ts"} or None if the prompt isn't found.
    Finished means: after the prompt, the last assistant entry has no tool_use and ended its turn
    (stop_reason end_turn), with no later user/tool_result/queued prompt entries.
    """
    path = _newest_transcript(cwd, since) if cwd else None
    if not path:
        return None
    needles = [t.strip()[:80] for t in texts if t.strip()]
    entries = _tail_entries(path, 2097152)
    start = None
    for i in range(len(entries) - 1, -1, -1):
        text = _prompt_text(entries[i])
        if text and any(n in text for n in needles):
            start = i
            break
    if start is None:
        return None
    last_a = None
    pending_input = False
    for e in entries[start + 1:]:
        t = e.get("type")
        if t == "assistant" and not e.get("isSidechain"):
            last_a = e
            pending_input = False
        elif t == "user" and not e.get("isSidechain"):
            pending_input = True      # tool_result, human prompt or task notification
        elif t == "attachment" and (e.get("attachment") or {}).get("type") == "queued_command":
            pending_input = True
    if last_a is None:
        return {"finished": False, "last_uuid": None, "last_ts": 0.0}
    msg = last_a.get("message") or {}
    ended = (msg.get("stop_reason") in ("end_turn", "stop_sequence")
             and not any(isinstance(b, dict) and b.get("type") == "tool_use" for b in _blocks(last_a))
             and any(isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip()
                     for b in _blocks(last_a)))
    return {"finished": bool(ended and not pending_input), "last_uuid": last_a.get("uuid"),
            "last_ts": _ts(last_a)}


def new_reply_ready(cwd, after, since):
    """True when the agent has finished a turn that ends in spoken text we haven't delivered yet."""
    path = _newest_transcript(cwd, since) if cwd else None
    if not path:
        return False
    last_a, pending = None, False
    for e in _tail_entries(path, 1048576):
        t = e.get("type")
        if t == "assistant" and not e.get("isSidechain"):
            last_a, pending = e, False
        elif t == "user" and not e.get("isSidechain"):
            pending = True
        elif t == "attachment" and (e.get("attachment") or {}).get("type") == "queued_command":
            pending = True
    if last_a is None or pending or (after and last_a.get("uuid") == after.get("uuid")):
        return False
    if after and _ts(last_a) <= after.get("ts", 0):
        return False
    blocks = _blocks(last_a)
    return ((last_a.get("message") or {}).get("stop_reason") in ("end_turn", "stop_sequence")
            and not any(isinstance(b, dict) and b.get("type") == "tool_use" for b in blocks)
            and any(isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip() for b in blocks)
            and time.time() - _ts(last_a) >= 2.5)


def last_assistant_mark(cwd, since):
    path = _newest_transcript(cwd, since) if cwd else None
    if not path:
        return None
    for e in reversed(_tail_entries(path, 1048576)):
        if e.get("type") == "assistant" and not e.get("isSidechain"):
            return {"uuid": e.get("uuid"), "ts": _ts(e)}
    return None

# ---------------------------------------------------------------- speak as it arrives
# Claude Code writes the transcript one finished content block at a time. While a job waits for its reply we
# tail the transcript and turn every new assistant text block (also those before tool calls and helper-agent
# waits) into a "segment": speakable text that is synthesized right away and fetched by the page as
# /api/audio/<job>.wav?seg=N. Each block is spoken once; the end of the turn only adds blocks not yet spoken.


def turn_blocks(path, texts):
    """([(key, raw_text)] for every assistant text block of the turn answering `texts`, set of keys in the
    final reply, i.e. after the last tool call). Sub-agent (sidechain) entries are ignored."""
    needles = [t.strip()[:80] for t in texts if t.strip()]
    entries = _tail_entries(path, 2097152)
    start = None
    for i in range(len(entries) - 1, -1, -1):
        text = _prompt_text(entries[i])
        if text and any(n in text for n in needles):
            start = i
            break
    if start is None:
        return [], set()
    blocks, tail = [], []
    for e in entries[start + 1:]:
        if e.get("isSidechain"):
            continue
        t, content = e.get("type"), (e.get("message") or {}).get("content", "")
        if t == "assistant" and isinstance(content, list):
            for n, c in enumerate(content):
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and c.get("text", "").strip():
                    key = f"{e.get('uuid') or _ts(e)}#{n}"
                    blocks.append((key, c["text"].strip())); tail.append(key)
                elif c.get("type") == "tool_use":
                    tail = []
        elif t == "user":
            if (e.get("origin") or {}).get("kind") == "human":
                if not any(n in _prompt_text(e) for n in needles):
                    break                     # a different human prompt: our turn is over
            elif isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                tail = []
    return blocks, set(tail)


def add_segment(job, raw):
    """Make `raw` the next speakable segment of the job and start synthesizing it right away."""
    speech = speech_for(raw)
    if not speech:
        return None
    seg = {"speech": speech}
    with _jobs_lock:
        segs = job.setdefault("_segs", [])
        seg["i"] = len(segs)
        segs.append(seg)
        job.setdefault("segments", []).append({"i": seg["i"], "speech": speech, "at": round(time.time() - job["created"], 2)})
    if job.get("engine") == "kokoro" and _kokoro.available():
        kparts(seg)
    else:
        seg["pev"] = ev = threading.Event()
        def run():
            try:
                seg["audio"] = tts(speech, "piper")[0]
            except Exception as e:  # noqa: BLE001
                print(f"segment tts failed: {e}", flush=True)
            finally:
                ev.set()
        threading.Thread(target=run, daemon=True).start()
    return seg


_stream_lock = threading.Lock()


def stream_watch(job, cwd, since):
    """Check the transcript a few times a second (a cheap stat when nothing changed) while the job is active."""
    while job.get("state") in ACTIVE and not job.get("interrupted") and not job.get("cancel") and not job.get("_streamed_end"):
        try:
            stream_poll(job, cwd, since)
        except Exception as e:  # noqa: BLE001
            print(f"stream poll failed: {e}", flush=True)
        time.sleep(0.3)


def stream_poll(job, cwd, since, final=False):
    with _stream_lock:
        _stream_poll(job, cwd, since, final)


def _stream_poll(job, cwd, since, final=False):
    """Expose new finished text blocks of this job's turn as segments. final=True (the turn ended): only
    blocks of the final reply that were not spoken yet are added, older missed progress text is dropped."""
    path = _newest_transcript(cwd, since) if cwd else None
    if not path:
        return
    st = path.stat()
    sig = (str(path), st.st_size, st.st_mtime_ns, len(job["texts"]))
    if not final and job.get("_tsig") == sig:
        return
    job["_tsig"] = sig
    blocks, tail = turn_blocks(path, job["texts"])
    spoken = job.setdefault("_spoken", set())
    new = [(k, r) for k, r in blocks if k not in spoken and (not final or k in tail)]
    spoken.update(k for k, _ in blocks)
    if final:
        if new:
            add_segment(job, "\n\n".join(r for _, r in new))
        return
    for _, raw in new:
        add_segment(job, raw)


# ---------------------------------------------------------------- spaces overview (read-only dashboard)
# One status card per space, built only from data already here: herdr status for the space's panes, the parent
# pane's newest Claude Code transcript (or its screen text as a fallback). Deterministic extraction, no model
# call and no paid API. Cards are cached per pane until its transcript or status changes. The result is only
# returned by /api/overview; nothing from one space is ever mixed into another space's chat, jobs or events.

_OV_LOCK = threading.Lock()
_OV_CARD = {}                 # pane -> (signature, card)
_OV_ALL = {"at": 0.0, "data": None}
OV_TTL = 4.0
_NEXT_HEAD = re.compile(r"(?i)^\W*(?:\*\*|__)?\s*(next steps?|recommended(?: next)?(?: steps?| actions?)?|upcoming|to ?-?do|follow[- ]?ups?|"
                        r"what(?:'s| is) next|suggested(?: next)?(?: steps?)?|remaining)\b")
_ASK = re.compile(r"(?i)\b(want me to|would you like|shall i|should i|do you want|let me know if|ready (?:for|to)|say the word|"
                  r"i can also|i could also|i(?:'d| would) recommend|next,? i|next up)\b")


def _plain(s, limit=140):
    """One short plain-text line from markdown: no code, links, paths or emphasis."""
    s = re.sub(r"```.*?```", " ", s or "", flags=re.S)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"https?://\S+", "a link", s)
    s = re.sub(r"(?<![\w])(?:~|/)[\w.~-]+(?:/[\w.@+-]+)+/?", "a file", s)
    s = re.sub(r"[*_#>|]+", " ", s)
    s = re.sub(r"^\s*(?:[-•]|\d+[.)])\s+", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -:\u2014")
    if len(s) > limit:
        cut = s[:limit]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        s = cut[:end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"
    return s


def _first_sentences(text, n=2, limit=170):
    t = _plain(text, 600)
    parts = re.split(r"(?<=[.!?])\s+", t)
    return _plain(" ".join(parts[:n]), limit)


def _next_steps(text, todos):
    """Up to 3 recommended next actions: pending todos, a 'next steps' list, or what the reply ended by asking."""
    out = [_plain(t, 110) for t in todos if t][:3]
    if out:
        return out
    lines = [l for l in (text or "").splitlines()]
    for i, l in enumerate(lines):
        if _NEXT_HEAD.match(l):
            inline = _NEXT_HEAD.sub("", l).strip(" :*_-\u2014")
            if len(inline) > 12:
                out.append(_plain(inline, 110))
            for m in lines[i + 1:i + 12]:
                if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+\S", m):
                    out.append(_plain(m, 110))
                elif m.strip() and not out:
                    continue
                elif not m.strip() and out:
                    break
            if out:
                return [o for o in out if o][:3]
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    for p in reversed(paras[-2:]):
        for sent in reversed(re.split(r"(?<=[.!?])\s+", _plain(p, 800))):
            if _ASK.search(sent) or sent.endswith("?"):
                out.append(_plain(sent, 130))
                break
        if out:
            break
    return out[:3]


def _scan_transcript(cwd):
    """Facts about the newest transcript of a working directory (main thread only, sidechains ignored)."""
    path = _newest_transcript(cwd, 0) if cwd else None
    if not path:
        return None
    st = path.stat()
    info = {"sig": (str(path), st.st_size, st.st_mtime_ns), "human": "", "text": "", "text_ts": 0.0,
            "tool": None, "tool_ts": 0.0, "todos": [], "ts": st.st_mtime, "after_human_tool": None}
    for e in _tail_entries(path, 1048576):
        if e.get("isSidechain"):
            continue
        t = e.get("type")
        c = (e.get("message") or {}).get("content", "")
        if t == "user":
            txt = _prompt_text(e).strip()
            if txt and (e.get("origin") or {}).get("kind", "human") == "human":
                info["human"] = txt.split(VOICE_TAG, 1)[-1].strip() if VOICE_TAG in txt else txt
                info["after_human_tool"] = None
        elif t == "assistant" and isinstance(c, list):
            for b in c:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text", "").strip():
                    info["text"], info["text_ts"] = b["text"].strip(), _ts(e)
                elif b.get("type") == "tool_use":
                    info["tool"], info["tool_ts"] = b.get("name", ""), _ts(e)
                    info["after_human_tool"] = info["tool"]
                    if b.get("name") == "TodoWrite":
                        items = (b.get("input") or {}).get("todos") or []
                        info["todos"] = [str(x.get("content") or x.get("activeForm") or "") for x in items
                                         if isinstance(x, dict) and x.get("status") in ("pending", "in_progress")]
    return info


def _age_words(ts):
    if not ts:
        return ""
    d = max(0, time.time() - ts)
    if d < 90:
        return "just now"
    if d < 5400:
        return f"{round(d / 60)} min ago"
    if d < 129600:
        return f"{round(d / 3600)} h ago"
    return f"{round(d / 86400)} d ago"


def _space_card(a, kids):
    pane, status = a["pane_id"], (a.get("agent_status") or "unknown")
    state = "blocked" if status == "blocked" else "working" if status == "working" else "idle"
    cwd = a.get("cwd", "")
    try:
        info = _scan_transcript(cwd)
    except Exception:  # noqa: BLE001
        info = None
    helpers = sum(1 for k in kids if k.get("agent_status") == "working")
    sig = (state, helpers, info["sig"] if info else None, int(time.time() // 30) if state == "blocked" else 0)
    hit = _OV_CARD.get(pane)
    if hit and hit[0] == sig:
        return hit[1]
    screen = None
    if not info or not info["text"]:
        try:
            screen = _plain(reply_from_screen(pane)[-600:], 160)
        except Exception:  # noqa: BLE001
            screen = None
    # (1) last thing that happened
    if info and info["text"]:
        last = _first_sentences(info["text"], 2, 130)
        last_at = info["text_ts"]
    elif info and info["tool"]:
        last = "Last action: " + TOOL_ACTIVITY.get(info["tool"], "working on it")
        last_at = info["tool_ts"]
    else:
        last, last_at = (screen or "Nothing yet."), 0.0
    # (2) what is being worked on
    task = _plain(info["human"], 80) if info and info["human"] else ""
    question = ""
    if state == "blocked":
        try:
            p = read_prompt(pane)
            question = _plain(p["question"], 110) if p else ""
        except Exception:  # noqa: BLE001
            question = ""
        now = "Waiting on you: " + (question or "approval needed")
    elif state == "working":
        act = TOOL_ACTIVITY.get(info["after_human_tool"], "working on it") if info and info["after_human_tool"] else "thinking it over"
        now = (task + " \u2014 " if task else "") + act
    else:
        now = ("Idle. Last request: " + task) if task else "Idle."
    if helpers:
        now += f" ({helpers} helper{'s' if helpers != 1 else ''} busy)"
    # (3) recommended next steps
    steps = _next_steps(info["text"] if info else "", info["todos"] if info else [])
    if state == "blocked":
        steps = ["Answer the prompt in this space"] + steps[:2]
    elif not steps:
        steps = ["Waiting for your next request"] if state == "idle" else ["Let it finish, then check the result"]
    # one spoken sentence
    label = a.get("_label", pane)
    if state == "blocked":
        say_s = f"{label} is blocked, waiting on you" + (f": {question}" if question else "")
    elif state == "working":
        say_s = f"{label} is working" + (f" on {task}" if task else "")
    else:
        say_s = f"{label} is idle" + (f". Last: {last}" if last and last != "Nothing yet." else "")
    card = {"pane": pane, "workspace_id": a["workspace_id"], "label": label, "state": state, "last": last,
            "last_ago": _age_words(last_at), "now": now, "next": steps, "helpers": helpers,
            "orchestrator": has_cross_access(a["workspace_id"]),
            "spoken": _plain(say_s, 230).rstrip(".") + "."}
    _OV_CARD[pane] = (sig, card)
    return card


def overview():
    """Status cards for every open space, blocked first. Cached for a few seconds across callers."""
    with _OV_LOCK:
        if _OV_ALL["data"] is not None and time.time() - _OV_ALL["at"] < OV_TTL:
            return _OV_ALL["data"]
        labels = {w["workspace_id"]: w["label"] for w in herdr("workspace", "list")["workspaces"]}
        agents = herdr("agent", "list")["agents"]
        parents = parent_agents(agents)
        cards = []
        for a in parents:
            a = dict(a, _label=labels.get(a["workspace_id"], a["workspace_id"]))
            kids = [k for k in agents if k["workspace_id"] == a["workspace_id"] and k["pane_id"] != a["pane_id"]]
            cards.append(_space_card(a, kids))
        for gone in [p for p in _OV_CARD if p not in {c["pane"] for c in cards}]:
            _OV_CARD.pop(gone, None)
        rank = {"blocked": 0, "working": 1, "idle": 2}
        cards.sort(key=lambda c: (rank[c["state"]], c["label"].lower()))
        n_b = sum(c["state"] == "blocked" for c in cards)
        n_w = sum(c["state"] == "working" for c in cards)
        head = f"{len(cards)} space{'s' if len(cards) != 1 else ''}: {n_b} blocked, {n_w} working, {len(cards) - n_b - n_w} idle."
        data = {"cards": cards, "now": time.time(), "spoken": [head] + [c["spoken"] for c in cards]}
        _OV_ALL.update(at=time.time(), data=data)
        return data


# ---------------------------------------------------------------- daily news (made on the Pi)

# Optional daily news briefing fetched over SSH from a host you run yourself. Off unless a news host is set
# (HV_NEWS_HOST or the config file / Settings panel).
NEWS_HOST = cfg("news_host")
_news_cache = {}


def _pi(cmd, text=True):
    if not NEWS_HOST:
        raise RuntimeError("News briefing is not configured (set HV_NEWS_HOST).")
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", NEWS_HOST, cmd],
                       capture_output=True, text=text, timeout=60)
    if r.returncode:
        raise RuntimeError("Couldn't reach the news briefing on the Pi.")
    return r.stdout


def latest_news():
    out = _pi("cd ai-news/latest && basename \"$(readlink -f .)\" && cat script.txt")
    day, _, script = out.partition("\n")
    return {"date": day.strip(), "script": script.strip()}


def latest_news_audio(day):
    if day not in _news_cache:
        _news_cache.clear()
        _news_cache[day] = _pi("cat ai-news/latest/briefing.mp3", text=False)
    return _news_cache[day]


# ---------------------------------------------------------------- approval prompts read aloud

_FOOTER = re.compile(r"(Enter to (confirm|select)|Esc to (cancel|exit)|to navigate)", re.I)
_OPT = re.compile(r"^(\s*)(❯\s+)?(?:(\d+)\.\s+)?(\S.*)$")


def read_prompt(pane):
    """Parse the dialog an agent is blocked on: {question, options, selected} or None."""
    raw = herdr("pane", "read", pane, "--source", "visible", "--lines", "60")
    if isinstance(raw, dict):
        raw = raw.get("text") or raw.get("content") or ""
    lines = [l.replace("│", " ").rstrip() for l in str(raw).splitlines()]
    foot = max((i for i, l in enumerate(lines) if _FOOTER.search(l)), default=None)
    if foot is not None:
        sel = max((i for i in range(foot) if re.match(r"^\s*❯\s+\S", lines[i])), default=None)
    else:                             # no key hints: only trust a numbered "❯ 1." style menu
        foot = len(lines)
        sel = max((i for i in range(foot) if re.match(r"^\s*❯\s+\d+\.\s", lines[i])), default=None)
    if sel is None:
        return None
    m = _OPT.match(lines[sel])
    col = len(m.group(1)) + len(m.group(2) or "")       # column where option text starts
    numbered = bool(m.group(3))

    def is_opt(l):
        mm = _OPT.match(l)
        if not mm or "─" in l:
            return False
        c = len(mm.group(1)) + len(mm.group(2) or "")
        return c == col and (bool(mm.group(3)) == numbered)

    def label(l):
        return _OPT.match(l).group(4).strip()

    lo = sel
    i = sel - 1
    while i >= 0:                     # walk up over options and their deeper-indented descriptions
        l = lines[i]
        if is_opt(l):
            lo = i
        elif l.strip() and (len(l) - len(l.lstrip())) <= col:
            break
        i -= 1
    opts, sel_idx = [], 0
    for j in range(lo, foot):
        if is_opt(lines[j]):
            if j == sel:
                sel_idx = len(opts)
            opts.append(label(lines[j]))
    if len(opts) < 2:
        return None
    above = [l.strip() for l in lines[max(0, lo - 12):lo] if l.strip() and "─" not in l]
    q = next((l for l in reversed(above) if l.endswith("?")), None)
    if not q:
        qs = [l for l in above if "?" in l]
        q = (re.findall(r"[^.?!]*\?", qs[-1])[-1].strip() if qs else (above[-1] if above else ""))
    opts = [re.sub(r"\s*\((esc|shift\+tab|tab)\)\s*$", "", o) for o in opts]
    return {"question": q[:300], "options": opts[:9], "selected": sel_idx}


def choose(pane, n):
    """Pick option n (0-based) in the dialog the agent is blocked on."""
    p = read_prompt(pane)
    if not p or not 0 <= n < len(p["options"]):
        raise ValueError("no such option")
    d = n - p["selected"]
    for _ in range(abs(d)):
        herdr("pane", "send-keys", pane, "Down" if d > 0 else "Up")
        time.sleep(0.08)
    herdr("pane", "send-keys", pane, "Enter")
    return {"ok": True, "chose": p["options"][n]}

# ---------------------------------------------------------------- latest finished audio (plugin artifacts, repos)
# Where to look for audio a skill produced. Set in the Settings panel / config file (audio_roots) or override
# with HV_AUDIO_ROOTS (absolute dirs separated by os.pathsep). Empty by default: the feature is simply off.
AUDIO_ROOTS = [Path(p) for p in cfg("audio_roots")]
_AUDIO_EXT = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav"}


def latest_audio():
    best = None
    for root in AUDIO_ROOTS:
        if not root.exists():
            continue
        cmd = ["find", str(root), "-maxdepth", "8", "(", "-name", "node_modules", "-o", "-name", ".venv",
               "-o", "-name", ".git", "-o", "-path", str(ROOT), ")", "-prune", "-o", "-type", "f",
               "(", "-name", "*.mp3", "-o", "-name", "*.m4a", ")",
               "-size", "+200k", "-printf", "%T@ %p\n"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
        for line in out.splitlines():
            t, _, path = line.partition(" ")
            if path and (best is None or float(t) > best[0]):
                best = (float(t), path)
    if not best:
        return None
    p = Path(best[1])
    name = re.sub(r"[_-]+", " ", p.stem)
    order = next((part for part in p.parts if part.startswith("order-")), "")
    if order:
        name = re.sub(r"^order \d+ ", "", re.sub(r"[_-]+", " ", order))
    age_h = (time.time() - best[0]) / 3600
    return {"path": str(p), "title": name, "age_hours": round(age_h, 1),
            "type": _AUDIO_EXT.get(p.suffix.lower(), "audio/mpeg")}

# ---------------------------------------------------------------- jobs

JOBS = {}
PANE_JOBS = {}            # pane -> job id of the task currently running there
ACTIVE = ("sending", "thinking", "blocked")
_jobs_lock = threading.Lock()


VOICE_TAG = ("(voice: I'm listening, not looking at a screen. Reply in short spoken sentences, "
             "no tables, links, code or file paths. Keep this chat fast: if the request needs more than "
             "a few quick steps, start the work in a background subagent, answer right away in one or two "
             "sentences saying what you started, and speak the result when it finishes. If your reply includes a "
             "chart, image, table or diagram, add a <speak>...</speak> block that talks me through it like a "
             "person describing a picture: what it shows, the key trend or takeaway, notable numbers; no file "
             "paths, no 'as you can see'. Only the speak block is read aloud, so keep everything else brief. For an "
             "interactive chart, save a self-contained .html file (scripts only from cdnjs/jsdelivr/unpkg) and put "
             "![interactive](/abs/path/chart.html) on its own line; SVGs with <title> tooltips also work. To offer a file you "
             "made (pdf, mp4, srt, md, txt, csv, json, docx, xlsx, pptx, zip) for download, put "
             "[Short title](/abs/path/file.pdf) on its own line; it shows as a download button.) ")


def type_into(pane, text, voice=False):
    herdr("agent", "send", pane, (VOICE_TAG + text) if voice else text)
    time.sleep(0.15)
    herdr("pane", "send-keys", pane, "Enter")


def run_job(job_id, pane):
    job = JOBS[job_id]
    try:
        cwd = agent_cwd(pane)
        was_busy = agent_status(pane) in ("working", "blocked")
        t0 = time.time()
        type_into(pane, job["texts"][0], job.get("voice", False))
        job.update(state="thinking", queued=was_busy)
        if job.get("stream"):
            threading.Thread(target=stream_watch, args=(job, cwd, t0), daemon=True).start()
        saw_working = False
        last_act = 0
        last_tcheck = 0
        bg = False
        while True:
            time.sleep(1)
            st = agent_status(pane)
            job["agent_status"] = st
            job["elapsed"] = round(time.time() - t0)
            if st == "working" and time.time() - last_act >= 3:
                last_act = time.time()
                try:
                    job["activity"] = current_activity(pane, cwd, t0)
                except Exception:  # noqa: BLE001
                    pass
            if st == "working":
                saw_working = True
            if st == "blocked":
                if job["state"] != "blocked" or not job.get("prompt"):
                    try:
                        job["prompt"] = read_prompt(pane)
                    except Exception:  # noqa: BLE001
                        job["prompt"] = None
                job["state"] = "blocked"
                continue
            if job["state"] == "blocked":
                job["state"] = "thinking"
                job.pop("prompt", None)
            if st == "working" and time.time() - t0 > 4 and time.time() - last_tcheck >= 1.5 and not job.get("interrupted"):
                # The agent may have answered and handed the rest to background tasks while herdr
                # still reports "working". If its turn ended in the transcript, don't wait for herdr.
                last_tcheck = time.time()
                try:
                    tt = transcript_turn(cwd, job["texts"], t0)
                except Exception:  # noqa: BLE001
                    tt = None
                if tt and tt["finished"] and time.time() - tt["last_ts"] >= 2.5:
                    time.sleep(0.5)
                    if agent_status(pane) == "working":
                        bg = True
                        break
            if st in ("idle", "done", "unknown") and (saw_working or time.time() - t0 > 10):
                # A message queued mid-task can start a new turn right after this one ends,
                # so make sure the agent stays idle before calling the task finished.
                time.sleep(2.5)
                if agent_status(pane) in ("idle", "done", "unknown"):
                    break
                continue
            if job.get("cancel"):
                job.update(state="cancelled")
                return
            if time.time() - t0 > 3600:
                raise RuntimeError("Timed out after an hour waiting for the agent.")
        job["background_pending"] = bg
        # Background work may keep going (and herdr's status is unreliable about it), so keep
        # watching this pane's transcript for later wake-up replies for a while.
        BG_PENDING[pane] = {"since": t0, "until": time.time() + 3600, "poll": 0.0,
                            "bg": bg or bool(BG_PENDING.get(pane, {}).get("bg"))}
        FINISHING.add(pane)
        with _jobs_lock:
            if PANE_JOBS.get(pane) == job_id:
                PANE_JOBS.pop(pane)       # later messages start a fresh task
        if job.get("interrupted"):
            job.update(state="synthesizing", reply="(interrupted)", reply_source="interrupt")
            job["audio"] = synthesize("Got it, stopped.")
            job.update(state="ready", speech="Got it, stopped.")
            if job.get("engine") == "kokoro":
                kparts(job)
            return
        time.sleep(0.8)  # let the transcript flush
        reply = reply_from_transcript(cwd, job["texts"], t0) if cwd else None
        source = "transcript"
        if not reply:
            reply, source = reply_from_screen(pane), "screen"
        mark = last_assistant_mark(cwd, t0)
        if mark:
            DELIVERED[pane] = mark
        FINISHING.discard(pane)
        display, _ = split_speak(reply)
        job["_streamed_end"] = True
        if job.get("stream") and source == "transcript":
            try:
                stream_poll(job, cwd, t0, final=True)
            except Exception as e:  # noqa: BLE001
                print(f"stream finish failed: {e}", flush=True)
        if job.get("_segs"):                               # already spoken as it arrived
            job.update(reply=display, reply_source=source, streamed=True,
                       speech=" ".join(sg["speech"] for sg in job["_segs"]), state="ready")
            return
        job.update(state="synthesizing", reply=display, reply_source=source)
        speech = speech_for(reply) if source == "transcript" else "The agent finished, but I couldn't pick up its reply. Ask it to say that again."
        if job.get("engine") == "kokoro" and speech and _kokoro.available():
            job.update(state="ready", speech=speech)      # parts are synthesized in the background, fetched per chunk
            kparts(job)
        else:
            job["audio"] = synthesize(speech) if speech else b""
            job.update(state="ready", speech=speech)
    except Exception as e:  # noqa: BLE001
        job.update(state="error", error=str(e))
    finally:
        FINISHING.discard(pane)
        with _jobs_lock:
            if PANE_JOBS.get(pane) == job_id:
                PANE_JOBS.pop(pane)



# ---- voice commands: turn spoken command phrases into slash commands before they reach the agent.
# A spoken command ("slash code review", "run simplify", "/cost") is normalised to a real slash command and,
# except for a few harmless read-only ones, always read back for a spoken yes/no before it is sent. The confirm
# step is the guardrail, so any command is allowed — the agent itself rejects a name it doesn't have.
#
# KNOWN_CMDS is the canonical spelling of each command we expect (hyphens and colons intact). A spoken phrase is
# matched against these by their spoken form (hyphen/colon -> space), longest match first, so "code review"
# becomes "/code-review" and "my plugin build" becomes "/my-plugin:build"; whatever follows is passed as arguments.
# An unrecognised first word still works: it is sent verbatim as "/word", behind the same confirm.
# Hand-written synonyms, layered on top of whatever is discovered, so natural phrasings work even when a
# skill's own description doesn't list them. Keyed by canonical command; ignored for a command a harness
# doesn't actually have, so this list never invents a command that isn't there.
# Only commands every Claude Code user has (built-in slash commands + stable built-in skills) are named here, so
# the shipped repo carries nothing project-specific. Your own plugin/skill phrasings load from a local file —
# ~/.config/herdr-voice/synonyms.json (or HV_SYNONYMS_FILE), a simple {"canonical:command": ["phrase", ...]} map —
# which is merged on top at import. That is how anyone wires in their own skills without editing the source.
COMMAND_SYNONYMS = {
    "code-review": ["code review", "review code", "review my code", "review the code", "review the changes",
                    "review this", "check my code", "look over the code", "do a review"],
    "security-review": ["security review", "security check", "security audit", "audit security",
                        "check for vulnerabilities", "check security"],
    "simplify": ["simplify", "clean up", "clean up the code", "tidy up", "tidy the code", "refactor this"],
    "generate-image": ["generate image", "generate an image", "make an image", "create an image", "make a picture",
                       "draw", "draw an image"],
    "cost": ["cost", "how much", "what's the cost", "spend"],
    "status": ["status", "what's the status", "where are we"],
    "clear": ["clear", "clear the chat", "start over"],
    "compact": ["compact", "compact the context", "summarize the conversation"],
    "model": ["model", "switch model", "change model", "which model"],
    "resume": ["resume", "continue", "pick up where we left off"],
}


def _load_user_synonyms():
    """Merge extra spoken phrases from the user's own config, so personal plugins/skills need no code edit."""
    path = Path(os.environ.get("HV_SYNONYMS_FILE", Path.home() / ".config/herdr-voice/synonyms.json"))
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return
    if not isinstance(data, dict):
        return
    for canon, phrases in data.items():
        if isinstance(phrases, list):
            COMMAND_SYNONYMS.setdefault(canon, [])
            for p in phrases:
                if isinstance(p, str) and p not in COMMAND_SYNONYMS[canon]:
                    COMMAND_SYNONYMS[canon].append(p)


_load_user_synonyms()
# Commands that take a free-text argument spoken after the name (the request, topic or target). Everything else
# drops trailing words so "code review of the thing" becomes a clean "/code-review". Most namespaced plugin
# skills take a brief, so they are included by a rule below.
ARG_OK = {"generate-image", "schedule", "loop", "run", "research", "security-review", "code-review"}
# Namespaced plugin skills (ns:name) usually take a spoken brief; list any that take none in HV_NO_ARG_CMDS
# (comma-separated) so trailing words aren't passed to them.
_ARG_NONE = {c.strip() for c in os.environ.get("HV_NO_ARG_CMDS", "").split(",") if c.strip()}
SLASH_IMMEDIATE = {"clear", "compact", "cost", "status", "help"}   # read-only/local: run without a confirm
_TRAIL = re.compile(r"\s+(?:please|thanks|thank you|now|for me|real quick)\s*$", re.I)
_CMD_LEAD = re.compile(r"^(?:hey |please |can you |could you |let'?s |let us |go to |switch to |set |change |use |run |slash |command |the |/)+", re.I)
_CMD_WORDS = re.compile(r"^(?:slash|/|use|run|command|let'?s go to|go to|switch to|set|change)\b", re.I)
PENDING_CMD = {}          # pane -> slash command waiting for a yes
PENDING_PROJECT = {}      # pane -> {"name": ...} project waiting for a yes
_NEWPROJ = re.compile(r"^(?:please )?(?:start |open |create |make |new )?(?:a |an )?new project"
                      r"(?:\s+(?:called|named)\s+(.+))?$", re.I)


def _takes_args(canon):
    return canon in ARG_OK or (":" in canon and canon not in _ARG_NONE)


# ---- harness skill discovery -------------------------------------------------
# Drover learns a pane's commands by asking the harness (CLI) running in it, rather than from a hardcoded list,
# so every herdr user gets their own real catalog with no edits. One adapter per harness returns
# {canonical_command: [spoken synonyms pulled from the skill's own description]}. Built-ins the CLI provides
# with no skill file are folded in, then the curated synonyms above for any command that actually exists.
HARNESS_BUILTINS = {
    # Claude Code ships these everywhere (slash commands + stable built-in skills), so they are the same for
    # every user and safe to name; plugin and user skills are discovered, not listed here.
    "claude": ["clear", "compact", "cost", "status", "help", "config", "model", "review", "resume",
               "init", "memory", "agents", "mcp", "export", "code-review", "simplify", "security-review"],
    "codex":  ["clear", "compact", "status", "help", "model", "init", "review"],
    "agy":    ["clear", "help"],
}
_CATALOG_TTL = 120
_catalog_cache = {}        # harness -> (expires_at, structures)


def _trigger_phrases(desc):
    """Spoken trigger phrases from a skill description: the quoted 'phrases', minus slash-commands and flags."""
    out = []
    for p in re.findall(r"""['"]([^'"]{3,48})['"]""", desc or ""):
        p = p.strip().lower()
        if p and not p.startswith(("/", "-")) and re.fullmatch(r"[a-z0-9 :\-]+", p):
            out.append(p)
    return out


def _read_frontmatter(path):
    try:
        txt = path.read_text(errors="ignore")[:4000]
    except OSError:
        return {}
    m = re.match(r"^---\s*\n(.*?)\n---", txt, re.S)
    body = m.group(1) if m else txt
    out = {}
    for key in ("name", "description"):
        km = re.search(rf"^{key}:\s*(.+)$", body, re.M)
        if km:
            out[key] = km.group(1).strip().strip("\"'")
    return out


def discover_claude():
    """Claude Code: user skills (~/.claude/skills -> /name) and plugin skills (-> /plugin:skill)."""
    cmds, home = {}, Path.home()
    for sk in (home / ".claude" / "skills").glob("*/SKILL.md"):
        fm = _read_frontmatter(sk)
        cmds.setdefault(fm.get("name") or sk.parent.name, set()).update(_trigger_phrases(fm.get("description", "")))
    skip = {"cache", "data", "store", "marketplaces", "_marketplaces"}
    for sk in (home / ".claude" / "plugins").glob("*/skills/*/SKILL.md"):
        plugin = sk.parts[-4]
        if plugin in skip:
            continue
        pname = plugin
        try:
            pj = sk.parents[2] / ".claude-plugin" / "plugin.json"
            if pj.exists():
                pname = json.loads(pj.read_text()).get("name", plugin)
        except Exception:
            pass
        fm = _read_frontmatter(sk)
        cmds.setdefault(f"{pname}:{sk.parent.name}", set()).update(_trigger_phrases(fm.get("description", "")))
    return {k: sorted(v) for k, v in cmds.items()}


def discover_codex():
    """Codex: custom prompts under ~/.codex/prompts/*.md map to /name (thin; most commands are built in)."""
    cmds = {}
    for p in (Path.home() / ".codex" / "prompts").glob("*.md"):
        cmds.setdefault(p.stem, [])
    return cmds


def discover_agy():
    """Agy/antigravity exposes no file-based command catalog today; built-ins only."""
    return {}


_HARNESS_ADAPTERS = {"claude": discover_claude, "codex": discover_codex, "agy": discover_agy}


def harness_catalog(harness):
    """Discovered + built-in + synonym catalog for a harness, cached briefly so new skills appear on their own."""
    harness = (harness or "claude").lower()
    now = time.time()
    hit = _catalog_cache.get(harness)
    if hit and hit[0] > now:
        return hit[1]
    try:
        cmds = {c: list(s) for c, s in _HARNESS_ADAPTERS.get(harness, dict)().items()}
    except Exception:
        cmds = {}
    for b in HARNESS_BUILTINS.get(harness, []):
        cmds.setdefault(b, [])
    for canon, phrases in COMMAND_SYNONYMS.items():
        if canon in cmds:
            cmds[canon] = sorted(set(cmds[canon]) | set(phrases))
    # A plugin skill's bare name is the natural way to say it ("run story" -> /my-plugin:story). Alias it when
    # that bare name is unambiguous across the catalog and isn't already a command of its own.
    bare = {}
    for canon in cmds:
        if ":" in canon:
            bare.setdefault(canon.split(":", 1)[1], []).append(canon)
    for name, owners in bare.items():
        if len(owners) == 1 and name not in cmds:
            cmds[owners[0]] = sorted(set(cmds[owners[0]]) | {name.replace("-", " ")})
    spoken = []
    for canon, phrases in cmds.items():
        spoken.append((canon.replace("-", " ").replace(":", " "), canon))
        spoken.extend((ph, canon) for ph in phrases)
    spoken.sort(key=lambda p: -len(p[0]))
    struct = {"spoken": spoken, "fuzzy": {ph: c for ph, c in spoken}}
    _catalog_cache[harness] = (now + _CATALOG_TTL, struct)
    return struct


def _build(canon, args):
    """Assemble the slash command, keeping arguments only for commands that take them."""
    args = _TRAIL.sub("", (args or "").strip()).strip()
    if _takes_args(canon) and args:
        return "/" + canon + " " + args
    return "/" + canon


def _resolve_command(rest, struct):
    """Spoken words -> (canonical_slash_command, confident), matched against one harness's catalog. Tries an
    exact name/synonym (longest wins), then a fuzzy nearest match; confident is False for a fuzzy guess."""
    rest = _TRAIL.sub("", rest.strip(" .!?,")).strip()
    for phrase, canon in struct["spoken"]:            # longest exact name or synonym wins
        if rest == phrase or rest.startswith(phrase + " "):
            return _build(canon, rest[len(phrase):]), True
    import difflib                                     # nearest match: catch an approximate phrasing
    keys = list(struct["fuzzy"])
    hit = difflib.get_close_matches(rest, keys, n=1, cutoff=0.62)
    if not hit:
        hit = difflib.get_close_matches(" ".join(rest.split()[:3]), keys, n=1, cutoff=0.7)
    if hit:
        return "/" + struct["fuzzy"][hit[0]], False
    word, _, args = rest.partition(" ")                # nothing close: send the first word verbatim
    return "/" + word.strip(" .!?,") + (" " + args.strip() if args.strip() else ""), False


def pane_harness(pane):
    """The harness (claude / codex / agy) running in a pane, best-effort; defaults to claude."""
    try:
        return (herdr("agent", "get", pane)["agent"].get("agent") or "claude").lower()
    except Exception:
        return "claude"


def _known_commands(harness):
    """The set of canonical slash commands (no leading slash) this harness advertises."""
    return {canon for _, canon in harness_catalog(harness)["spoken"]}


def tool_run_note(pane, command, want_harness=None):
    """A short spoken 'heads up' when a tool's command may not fit the active space's harness, else ''.

    The declared harness is authoritative: if a tool says which harness it targets, we only warn on a
    mismatch and otherwise trust it. With no declared harness we fall back to a catalog check, but only
    when discovery clearly worked (plugin-style 'name:cmd' entries are present) so we never cry wolf when
    the CLI couldn't be reached."""
    cmd = (command or "").strip()
    if not cmd:
        return ""
    active = pane_harness(pane)
    want = (want_harness or "").strip().lower()
    if want:
        return "" if want == active else f"Heads up: this tool is made for {want}, but this space runs {active}. "
    if cmd.startswith("/"):
        known = _known_commands(active)
        if any(":" in c for c in known):
            head = cmd[1:].split()[0].lower()
            if head not in known:
                return f"Heads up: this space runs {active}, which doesn't list {cmd.split()[0]}. "
    return ""


# ---- local voice actions: things Drover answers itself instead of forwarding to the agent. A voice user
# can't tap the Tools / Ideas / Review panels, so these spoken phrases reach the same features hands-free.
_IDEA_TRIG = re.compile(r"^(?:remember|note|capture|save|jot(?:\s+down)?)\s+(?:this|that|a|an|the|my)?\s*idea\b[:,\-\s]*", re.I)
_IDEA_TRIG2 = re.compile(r"^(?:new idea|idea)\b[:,\-\s]+", re.I)
_REVIEW_TRIG = re.compile(r"^(?:review board|what(?:'?s| is)\s+(?:ready|on the review board)|anything to review|read (?:me )?the review board)\b", re.I)
_TOOLS_TRIG = re.compile(r"^(?:my tools|what tools(?:\s+do i have|\s+are (?:there|available))?|list (?:my )?tools|which tools)\b", re.I)
_RUNTOOL_TRIG = re.compile(r"^run\s+(?:the\s+)?(.+)$", re.I)


def _match_tool(query):
    q = query.strip().lower().strip(" .!?")
    for t in tools_doc().get("tools", []):
        for key in (t.get("name"), t.get("id")):
            if key and q == str(key).lower():
                return t
    return None


def speak_review_board():
    b = review_board()
    ready, inc = b["ready"], b["incubating"]
    if not ready and not inc:
        return "The review board is empty. No ideas are waiting."
    out = []
    if ready:
        out.append(f"{len(ready)} idea{'s' if len(ready) != 1 else ''} ready to review.")
        out.extend((r.get("text", "") or "").strip()[:160] for r in ready[:5])
        if len(ready) > 5:
            out.append(f"and {len(ready) - 5} more")
    else:
        out.append("Nothing is ready to review yet.")
    if inc:
        out.append(f"{inc} still incubating.")
    return " ".join(p for p in out if p)


def speak_tools():
    tools = tools_doc().get("tools", [])
    if not tools:
        return "You have no tools registered yet."
    out = [f"You have {len(tools)} tool{'s' if len(tools) != 1 else ''}."]
    for t in tools:
        name = t.get("name") or t.get("id") or "a tool"
        status = str(t.get("status", "")).replace("_", " ").strip()
        out.append(f"{name}{', ' + status if status else ''}.")
    return " ".join(out)


def interpret_local(text):
    """A spoken phrase Drover handles itself. Returns None, or a dict: {"idea": text}, {"review": True},
    {"tools": True}, {"run_tool": command, "name": name}, {"project": name}, or {"spoken": sentence}."""
    t = (text or "").strip()
    low = t.lower()
    pm = _NEWPROJ.match(t.strip(" .!?"))
    if pm:
        return {"project": (pm.group(1) or "").strip()}
    m = _IDEA_TRIG.match(t) or _IDEA_TRIG2.match(t)
    if m:
        return {"idea": t[m.end():].strip(" .,:-")}
    if _REVIEW_TRIG.match(low):
        return {"review": True}
    if _TOOLS_TRIG.match(low):
        return {"tools": True}
    rm = _RUNTOOL_TRIG.match(low)
    if rm:
        tool = _match_tool(rm.group(1))
        if tool:
            if tool.get("command"):
                out = {"run_tool": tool["command"], "name": tool.get("name") or tool.get("id")}
                if tool.get("harness"):
                    out["harness"] = tool["harness"]
                return out
            return {"spoken": f"{tool.get('name') or 'That tool'} is informational. There's nothing to run."}
    return None


def interpret_command(pane, text):
    """Return None for ordinary chat, or {"send": text} / {"confirm": spoken question} /
    {"spoken": sentence} (Drover answers locally) for command phrases."""
    t = (text or "").strip()
    low = t.lower().strip(" .!?")
    if low in ("yes", "yes please", "confirm", "do it", "go ahead", "send it", "correct", "that's right") and pane in PENDING_PROJECT:
        return {"project": PENDING_PROJECT.pop(pane)}
    if low in ("yes", "yes please", "confirm", "do it", "go ahead", "send it", "correct", "that's right") and pane in PENDING_CMD:
        return {"send": PENDING_CMD.pop(pane)}
    if low in ("no", "cancel", "don't", "do not", "never mind", "nevermind", "stop", "wrong") and (pane in PENDING_CMD or pane in PENDING_PROJECT):
        PENDING_CMD.pop(pane, None)
        PENDING_PROJECT.pop(pane, None)
        return {"confirm": "Okay, cancelled. Nothing sent."}
    loc = interpret_local(t)
    if loc is not None:
        if "project" in loc:
            name = (loc["project"] or "").strip()
            if not name:
                return {"spoken": "What should the project be called? Say new project called, then the name."}
            PENDING_PROJECT[pane] = {"name": name}
            return {"confirm": f"Create a project called {name} in your projects folder and start "
                               f"{AGENT_NAMES.get((cfg('parent_agent') or 'claude').lower(), 'your assistant')}? "
                               "Say yes to confirm, or no to cancel."}
        if "idea" in loc:
            body = loc["idea"]
            if not body:
                return {"spoken": "What is the idea? Say remember this idea, then the idea."}
            try:
                add_idea(body, "voice")
                return {"spoken": "Saved that idea."}
            except Exception:
                return {"spoken": "I couldn't save that idea."}
        if loc.get("review"):
            return {"spoken": speak_review_board()}
        if loc.get("tools"):
            return {"spoken": speak_tools()}
        if loc.get("run_tool"):
            PENDING_CMD[pane] = loc["run_tool"]
            note = tool_run_note(pane, loc["run_tool"], loc.get("harness"))
            return {"confirm": note + "Run " + str(loc["name"]) + "? Say yes to confirm, or no to cancel."}
        if "spoken" in loc:
            return {"spoken": loc["spoken"]}
    if t.startswith("/"):
        cmd = t.strip()
        if not cmd[1:].strip():
            return None
        if cmd[1:].split()[0].lower() in SLASH_IMMEDIATE:
            return {"send": cmd}
        PENDING_CMD[pane] = cmd
        note = tool_run_note(pane, cmd)
        return {"confirm": note + "Run " + cmd + "? Say yes to confirm, or no to cancel."}
    if not _CMD_WORDS.match(low):
        return None                                 # ordinary sentence: send as chat
    rest = _CMD_LEAD.sub("", low).strip()
    if not rest:
        return None
    cmd, confident = _resolve_command(rest, harness_catalog(pane_harness(pane)))
    head = cmd[1:].split()[0]
    if confident and head in SLASH_IMMEDIATE:
        return {"send": cmd}
    PENDING_CMD[pane] = cmd
    if confident:
        return {"confirm": "Run " + cmd + "? Say yes to confirm, or no to cancel."}
    return {"confirm": "The closest command I have is " + cmd + ". Shall I run it? Say yes, or no to cancel."}

def submit(pane, text, voice=False, engine=None, stream=False):
    """Start a task, or inject into the one already running on this pane."""
    workspace = pane_workspace(pane)          # looked up before taking the lock (may call herdr)
    with _jobs_lock:
        running = PANE_JOBS.get(pane)
        if running and JOBS.get(running, {}).get("state") in ACTIVE:
            job = JOBS[running]
            job["texts"].append(text)
            job["injected"] = len(job["texts"]) - 1
            inject = True
        else:
            job_id = uuid.uuid4().hex
            job = JOBS[job_id] = {"id": job_id, "state": "sending", "pane": pane,
                                  "workspace": workspace, "texts": [text],
                                  "text": text, "voice": voice, "engine": pick_engine(engine), "created": time.time(),
                                  "stream": bool(stream)}
            PANE_JOBS[pane] = job_id
            inject = False
        for old in [k for k, v in JOBS.items() if time.time() - v["created"] > 3 * 3600]:
            JOBS.pop(old, None)
    if inject:
        type_into(pane, text, voice)
    else:
        threading.Thread(target=run_job, args=(job["id"], pane), daemon=True).start()
    return {"id": job["id"], "injected": inject}



# ---------------------------------------------------------------- unsolicited replies (watcher)

EVENTS = {}               # id -> {id, pane, speech, reply, created, audio}
_events_lock = threading.Lock()


def _pane_covered(pane):
    jid = PANE_JOBS.get(pane)
    return bool(jid and JOBS.get(jid, {}).get("state") in ACTIVE)


_emit_lock = threading.Lock()


def _emit_event(pane, cwd, since):
    with _emit_lock:
        _emit_event_locked(pane, cwd, since)


def _emit_event_locked(pane, cwd, since):
    time.sleep(0.8)                      # let the transcript flush
    after = DELIVERED.get(pane)
    reply = reply_since(cwd, since, after) if cwd else None
    if not reply:
        return
    mark = last_assistant_mark(cwd, since)
    if mark:
        DELIVERED[pane] = mark
    speech = speech_for(reply)
    if not speech:
        return
    reply, _ = split_speak(reply)
    audio = synthesize(speech)
    with _events_lock:
        eid = uuid.uuid4().hex
        EVENTS[eid] = {"id": eid, "pane": pane, "workspace": pane_workspace(pane), "speech": speech, "reply": reply,
                       "created": time.time(), "audio": audio}
        for old in [k for k, v in EVENTS.items() if time.time() - v["created"] > 3 * 3600]:
            EVENTS.pop(old, None)


def _poll_background(agents):
    """Catch wake-up replies on panes with background work, even if herdr never shows a clean
    working -> idle transition for them."""
    cwds = {a["pane_id"]: a.get("cwd", "") for a in agents}
    for pane, bg in list(BG_PENDING.items()):
        if time.time() > bg["until"]:
            BG_PENDING.pop(pane, None)
            continue
        if _pane_covered(pane) or pane in FINISHING or time.time() - bg["poll"] < 3 or pane not in cwds:
            continue
        bg["poll"] = time.time()
        try:
            if new_reply_ready(cwds[pane], DELIVERED.get(pane), bg["since"]):
                threading.Thread(target=_try_emit, args=(pane, cwds[pane], bg["since"]), daemon=True).start()
        except Exception:  # noqa: BLE001
            pass


def watcher():
    track = {}            # pane -> {"start": epoch, "covered": bool, "idle_polls": int}
    while True:
        time.sleep(1)
        try:
            agents = herdr("agent", "list")["agents"]
        except Exception:  # noqa: BLE001
            continue
        agents = parent_agents(agents)          # child panes raise no events; their parent carries the space
        _poll_background(agents)
        for a in agents:
            pane, st = a["pane_id"], a.get("agent_status", "unknown")
            t = track.get(pane)
            if st in ("working", "blocked"):
                if t is None:
                    t = track[pane] = {"start": time.time() - 3, "covered": False, "idle_polls": 0}
                t["idle_polls"] = 0
                t["covered"] = t["covered"] or _pane_covered(pane)
            elif t is not None and st in ("idle", "done"):
                t["idle_polls"] += 1
                if t["idle_polls"] < 2:           # stay idle for two polls before calling it finished
                    continue
                track.pop(pane)
                bgp = BG_PENDING.get(pane)
                bgp = bgp if bgp and bgp.get("bg") else None
                if _pane_covered(pane) or pane in FINISHING or (t["covered"] and not bgp):
                    continue
                since0 = min(t["start"], bgp["since"]) if bgp else t["start"]
                threading.Thread(target=lambda p=pane, c=a.get("cwd", ""), s=since0: _try_emit(p, c, s),
                                 daemon=True).start()
            elif t is not None:
                t["idle_polls"] = 0


def _try_emit(pane, cwd, since):
    try:
        _emit_event(pane, cwd, since)
    except Exception:  # noqa: BLE001
        pass


def events_since(pane, since):
    """Events for the asking pane: its own pane's replies, plus other spaces' replies that its space has been
    granted (see may_hear / space_policy). Each event says which pane/workspace it is from."""
    ws = pane_workspace(pane)
    with _events_lock:
        if since and not re.fullmatch(r"[0-9.]+", since):
            since = str(EVENTS.get(since, {}).get("created", 0))
        t = float(since or 0)
        evs = [{k: v for k, v in e.items() if k not in ("audio", "kparts")} for e in EVENTS.values()
               if (e["pane"] == pane or may_hear(ws, e.get("workspace"))) and e["created"] > t]
    return sorted(evs, key=lambda e: e["created"])


CONTROL_KEYS = {"interrupt": "Escape", "approve": "Enter", "deny": "Escape"}


def control(pane, action, option=None):
    if action == "choose":
        return choose(pane, int(option))
    if action not in CONTROL_KEYS:
        raise ValueError("unknown action")
    herdr("pane", "send-keys", pane, CONTROL_KEYS[action])
    job = JOBS.get(PANE_JOBS.get(pane, ""))
    if job and action == "interrupt":
        job["interrupted"] = True
    return {"ok": True, "job": job["id"] if job else None}


# ---------------------------------------------------------------- restart a pane's Claude session
# "Restart session" closes Claude Code in ONE agent pane and reopens it in the same pane resuming the same
# conversation, so a fresh login is picked up. Only agent panes this app lists are eligible. The command run is a
# fixed template: clear; cd <cwd> && claude [whitelisted flags] --resume <uuid>. No credential file is ever read.
LOGIN_RE = re.compile(
    r"please run /login|login reached its time limit|invalid api key|not logged in|oauth token has expired|"
    r"select login method|paste code here|api error: 401|authentication_error|browser didn.t open", re.I)
LOGIN_CHOOSER_RE = re.compile(r"select login method|paste code here|browser didn.t open|choose the text style", re.I)
READY_RE = re.compile(r"❯|\? for shortcuts|shift\+tab to cycle|bypass permissions|accept edits|plan mode", re.I)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PERM_MODES = {"acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"}
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,63}")
EFFORT_RE = re.compile(r"[a-z]{2,10}")
PROTECTED_PANES = {"wB:p1"}                       # the orchestrator pane; restarting it would kill the controlling session
RESTARTS = {}                                     # job id -> status dict
_login_cache = {}                                 # pane -> (checked_at, result)
_login_spoken = set()


def _pane_text(pane, lines=40):
    raw = herdr("pane", "read", pane, "--source", "visible", "--lines", str(lines))
    if isinstance(raw, dict):
        raw = raw.get("text") or raw.get("content") or ""
    return str(raw)


def login_state(text):
    """None, 'expired' (Claude is up but its login failed) or 'chooser' (stuck at an interactive sign-in menu).
    Only the last lines of the screen count, so an old mention in scrollback does not trigger it."""
    tail = "\n".join([l for l in text.splitlines() if l.strip()][-14:])
    if not LOGIN_RE.search(tail):
        return None
    return "chooser" if LOGIN_CHOOSER_RE.search(tail) else "expired"


def pane_login_state(a, ttl=8.0):
    """Cached login check for one listed agent (claude panes that are not mid-task)."""
    if (a.get("agent") or "").lower() != "claude" or a.get("status") == "working":
        return None
    now = time.time()
    hit = _login_cache.get(a["pane"])
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        res = login_state(_pane_text(a["pane"]))
    except Exception:  # noqa: BLE001
        res = None
    _login_cache[a["pane"]] = (now, res)
    return res


def _is_claude_proc(p):
    argv = p.get("argv") or []
    names = [os.path.basename(x) for x in argv[:2]]
    return bool(names) and (names[0] == "claude" or (len(names) > 1 and names[1] == "claude"))


def _claude_proc(pane):
    info = herdr("pane", "process-info", "--pane", pane).get("process_info", {})
    return next((p for p in info.get("foreground_processes", []) if _is_claude_proc(p)), None)


def restart_flags(argv):
    """Whitelisted launch flags from the running claude's argv, each validated. Anything else is dropped."""
    out, i, a = [], 0, list(argv or [])
    while i < len(a):
        t = a[i]
        nxt = a[i + 1] if i + 1 < len(a) else ""
        if t in ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions"):
            out.append(t)
        elif t == "--permission-mode" and nxt in PERM_MODES:
            out += [t, nxt]; i += 1
        elif t == "--model" and MODEL_RE.fullmatch(nxt):
            out += [t, nxt]; i += 1
        elif t == "--effort" and EFFORT_RE.fullmatch(nxt):
            out += [t, nxt]; i += 1
        i += 1
    return out


def session_for(cwd, argv):
    """Session id to resume: the one on claude's own command line if it has one, else the newest transcript file
    name for this directory (a file NAME only; transcript contents and ~/.claude credentials are never read)."""
    a = list(argv or [])
    for flag in ("--resume", "-r", "--session-id"):
        if flag in a:
            j = a.index(flag)
            if j + 1 < len(a) and UUID_RE.fullmatch(a[j + 1]):
                return a[j + 1]
    proj = PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd)
    files = [p for p in proj.glob("*.jsonl") if UUID_RE.fullmatch(p.stem)] if proj.is_dir() else []
    return max(files, key=lambda p: p.stat().st_mtime).stem if files else None


def build_restart_cmd(cwd, flags, sid):
    """The only command this feature ever runs. Every piece is validated; the cwd is shell-quoted."""
    if not UUID_RE.fullmatch(sid or ""):
        raise ValueError("bad session id")
    if not cwd or not cwd.startswith("/") or "\n" in cwd or "\0" in cwd:
        raise ValueError("bad directory")
    return "clear; cd " + shlex.quote(cwd) + " && claude " + " ".join(shlex.quote(f) for f in flags + ["--resume", sid])


def _restart_set(job, state, detail):
    job["state"], job["detail"], job["ts"] = state, detail, time.time()
    if state in ("ready", "failed"):
        _login_cache.pop(job["pane"], None)


def _wait(pred, timeout, step=0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(step)
    return False


def restart_refusal(pane, agents):
    """Why this pane must not be restarted, or None when allowed."""
    me = next((a for a in agents if a["pane"] == pane), None)
    if me is None:
        return "That pane is not one of the agents Drover lists."
    if pane in PROTECTED_PANES or pane == os.environ.get("HERDR_PANE_ID") or me.get("orchestrator"):
        return ("That is the orchestrator pane, which is the session that runs Drover and controls the other agents. "
                "Restarting it would kill the controlling session, so Drover will not do it. Restart it from the computer.")
    if (me.get("agent") or "").lower() != "claude":
        return "That pane is not running Claude Code."
    if me.get("status") == "working":
        return "That agent is in the middle of a task. Wait until it is idle, or interrupt it first."
    return None


def run_restart(job, pane, step_wait=0.5, exit_timeout=25, ready_timeout=60):
    try:
        _restart_set(job, "closing", "Closing Claude")
        proc = _claude_proc(pane)
        agent = herdr("agent", "get", pane)["agent"]
        cwd = (proc or {}).get("cwd") or agent.get("cwd") or ""
        argv = (proc or {}).get("argv") or []
        sid = session_for(cwd, argv)
        if not sid:
            return _restart_set(job, "failed", "I could not find which conversation to resume in " + (cwd or "that folder") + ".")
        flags = restart_flags(argv)
        cmd = build_restart_cmd(cwd, flags, sid)          # validated before anything is closed
        job["flags"] = "kept " + " ".join(flags) if flags else "default settings (no launch flags could be read)"
        if proc:
            herdr("pane", "send-text", pane, "/exit")
            time.sleep(0.3)
            herdr("pane", "send-keys", pane, "Enter")
            if not _wait(lambda: _claude_proc(pane) is None, exit_timeout, step_wait):
                for _ in range(2):                         # fallback: Ctrl-C twice
                    herdr("pane", "send-keys", pane, "C-c")
                    time.sleep(0.5)
                if not _wait(lambda: _claude_proc(pane) is None, 10, step_wait):
                    return _restart_set(job, "failed", "Claude would not close. Nothing was reopened; close it on the computer.")
        _restart_set(job, "reopening", "Reopening the same conversation")
        time.sleep(0.5)
        herdr("pane", "run", pane, cmd)
        if not _wait(lambda: _claude_proc(pane) is not None, 20, step_wait):
            return _restart_set(job, "failed", "Claude did not start again. The pane is at a shell; try again or start it on the computer.")
        seen = {"t": ""}

        def ready():
            seen["t"] = _pane_text(pane)
            return login_state(seen["t"]) is not None or bool(READY_RE.search(seen["t"]))
        if not _wait(ready, ready_timeout, 1.0):
            return _restart_set(job, "failed", "Claude started but its prompt never appeared. Check the pane.")
        ls = login_state(seen["t"])
        if ls:
            return _restart_set(job, "failed", "Claude restarted but still says the login is not valid. Sign in once on the computer, then restart again.")
        _login_cache.pop(pane, None)
        _restart_set(job, "ready", "Session restarted")
    except Exception as e:  # noqa: BLE001
        _restart_set(job, "failed", "Restart failed: " + str(e)[:160])


def start_restart(pane):
    agents = list_agents()
    why = restart_refusal(pane, agents)
    if why:
        raise PermissionError(why)
    for j in RESTARTS.values():
        if j["pane"] == pane and j["state"] in ("starting", "closing", "reopening"):
            return j
    job = {"id": uuid.uuid4().hex[:12], "pane": pane, "state": "starting", "detail": "Starting", "ts": time.time()}
    RESTARTS[job["id"]] = job
    for k in [k for k, v in RESTARTS.items() if time.time() - v["ts"] > 3600 and v["state"] in ("ready", "failed")]:
        RESTARTS.pop(k, None)
    threading.Thread(target=run_restart, args=(job, pane), daemon=True).start()
    return job


_say_cache = {}


def say(text, engine=None):
    text = text.strip()[:300]
    engine = pick_engine(engine)
    if (text, engine) not in _say_cache:
        if len(_say_cache) > 64:
            _say_cache.clear()
        _say_cache[(text, engine)] = tts(text, engine)[0]
    return _say_cache[(text, engine)]

# ---------------------------------------------------------------- instant spoken acknowledgements
# Short canned phrases, synthesized once per engine in the background and played by the page
# right after a request is sent, while the agent is still working. The page picks the category.
ACK_PHRASES = {
    "question": ["Good question, let me check.", "Let me look into that.", "Hmm, let me find out.", "One moment, let me check."],
    "command": ["Got it, I'll take care of that.", "On it.", "Sure, I'll get started.", "Got it, working on that.", "Got it, one moment."],
    "status": ["Sure, checking on that.", "Let me check the status.", "Sure, let me take a look."],
    "comment": ["Got it.", "Sure.", "Got it, one moment.", "Sure, one moment."],
}
# Note: avoid "OK"/"Okay" here, it sounds wrong in the TTS voices. The bank is built in memory at server
# start (nothing is cached on disk), so a restart regenerates it with whatever phrases are listed above.
_ack_bank = {}          # engine -> {id: {"cat", "text", "wav"}}
_ack_lock = threading.Lock()


def _ack_build(engine):
    for cat, phrases in ACK_PHRASES.items():
        for i, text in enumerate(phrases):
            try:
                wav = tts(text, engine)[0]
            except Exception as e:  # noqa: BLE001
                print(f"ack synth failed ({text!r}): {e}", flush=True)
                continue
            _ack_bank[engine][f"{cat}{i}"] = {"cat": cat, "text": text, "wav": wav}


def ack_manifest(engine=None):
    """{category: [{id, text}]} of the acks that are ready; starts building the bank on first use."""
    engine = pick_engine(engine)
    with _ack_lock:
        if engine not in _ack_bank:
            _ack_bank[engine] = {}
            threading.Thread(target=_ack_build, args=(engine,), daemon=True).start()
    out = {}
    for aid, a in list(_ack_bank[engine].items()):
        out.setdefault(a["cat"], []).append({"id": aid, "text": a["text"]})
    return {"engine": engine, "total": sum(len(v) for v in ACK_PHRASES.values()), "acks": out}


def ack_wav(aid, engine=None):
    a = _ack_bank.get(pick_engine(engine), {}).get(aid)
    return a["wav"] if a else None


# ---------------------------------------------------------------- images from the agent's machine

HOME = Path.home()
# Folders /api/file may serve from (everything else is refused). Set in the Settings panel / config file
# (file_roots) or override with HV_FILE_ROOTS, a list of absolute folders separated by os.pathsep. EMPTY by
# default: nothing personal ships, so file sharing is off until the user adds folders. Keep the list short:
# anything in these folders (below hidden folders and secret-looking names, see safe_file) can be fetched by the
# signed-in phone. ~/Documents as a whole is a poor choice: it usually holds personal papers (tax, ID, resumes).
FILE_ROOTS = [Path(x).expanduser() for x in cfg("file_roots")]
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml"}
# Downloadable documents the assistant may create. Served as attachments (images stay inline).
DOWNLOAD_TYPES = {
    ".pdf": "application/pdf", ".mp4": "video/mp4", ".srt": "application/x-subrip",
    ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8",
    ".json": "application/json", ".html": "text/html; charset=utf-8", ".zip": "application/zip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
FILE_TYPES = {**IMAGE_TYPES, **DOWNLOAD_TYPES}
MAX_DOWNLOAD = int(os.environ.get("HV_MAX_DOWNLOAD_MB", "1024")) * 1024 * 1024   # streamed, never held in memory
CHUNK = 256 * 1024
MAX_FILE = 15 * 1024 * 1024
MAX_EMBED = 5 * 1024 * 1024
EMBED_CSP = ("sandbox allow-scripts; default-src 'none'; "
             "script-src 'unsafe-inline' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com; "
             "style-src 'unsafe-inline' https://fonts.googleapis.com; img-src data: blob:; "
             "font-src https://fonts.gstatic.com data:; connect-src 'none'")
# CSP for the main app page. The front end has its own inline scripts/styles ('unsafe-inline'); the only
# off-origin loads are the SRI-pinned marked/KaTeX/DOMPurify assets (and KaTeX fonts) from cdnjs. XHR/fetch
# and the service worker stay same-origin; framing and plugins are blocked.
PAGE_CSP = ("default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
            "font-src 'self' https://cdnjs.cloudflare.com data:; "
            "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
            "worker-src 'self'; manifest-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
_SECRET_BITS = (".ssh", ".config", ".env", "token", "credential", "secret", "id_rsa", "id_ed25519", "password",
                ".gnupg", ".aws", ".pem", ".key", "apikey", "api_key", "private", "server.py")


def image_file(raw: str):
    """Resolve `raw` to a servable image or downloadable document Path, or raise PermissionError/FileNotFoundError."""
    return safe_file(raw, FILE_TYPES, MAX_DOWNLOAD)


def embed_file(raw: str):
    """Resolve `raw` to a servable .html Path (same rules as images, 5 MB cap)."""
    return safe_file(raw, {".html": "text/html"}, MAX_EMBED)


def safe_file(raw, types, limit):
    if not raw or "\0" in raw:
        raise PermissionError("bad path")
    if raw.startswith("file://"):
        raw = raw[7:]
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise PermissionError("absolute paths only")
    real = p.resolve()                                  # follows symlinks and ..
    if real.suffix.lower() not in types:
        raise PermissionError("file type not allowed")
    try:
        if real == Path(__file__).resolve():            # never serve this program itself
            raise PermissionError("forbidden")
        if TOKEN_FILE.exists() and real == TOKEN_FILE.resolve():
            raise PermissionError("forbidden")
    except OSError:
        pass
    for root in FILE_ROOTS:
        try:
            rroot = root.resolve()
            rel = real.relative_to(rroot)
        except (ValueError, OSError):
            continue
        parts = [x.lower() for x in rel.parts]
        if any(x.startswith(".") for x in parts):
            raise PermissionError("hidden path")
        if any(b in "/".join(parts) for b in _SECRET_BITS):
            raise PermissionError("forbidden")
        break
    else:
        raise PermissionError("outside allowed folders")
    if not real.is_file():
        raise FileNotFoundError(raw)
    if real.stat().st_size > limit:
        raise PermissionError("too large")
    return real


# ---------------------------------------------------------------- uploads (reference files from the phone)

UPLOAD_ROOT = Path(os.environ.get("HV_UPLOAD_DIR", str(Path.home() / ".local" / "share" / "herdr-voice" / "uploads")))
UPLOAD_MAX = 25 * 1024 * 1024            # per file
UPLOAD_MAX_REQUEST = 60 * 1024 * 1024    # per request (the page sends one file per request and caps a batch at this)
UPLOAD_KEEP_DAYS = 30
# extension -> (kind, served content type). No scripts, executables, archives or SVG (SVG can carry script).
UPLOAD_TYPES = {
    ".jpg": ("image", "image/jpeg"), ".jpeg": ("image", "image/jpeg"), ".png": ("image", "image/png"),
    ".gif": ("image", "image/gif"), ".webp": ("image", "image/webp"),
    ".heic": ("image", "image/heic"), ".heif": ("image", "image/heif"),
    ".pdf": ("pdf", "application/pdf"),
    ".txt": ("text", "text/plain; charset=utf-8"), ".md": ("text", "text/plain; charset=utf-8"),
    ".csv": ("text", "text/plain; charset=utf-8"), ".json": ("text", "text/plain; charset=utf-8"),
    ".docx": ("document", "application/octet-stream"), ".xlsx": ("document", "application/octet-stream"),
    ".pptx": ("document", "application/octet-stream"),
    ".zip": ("archive", "application/zip"),
}
_UPLOAD_ID = re.compile(r"[A-Za-z0-9_-]{16,40}")


def safe_upload_name(raw):
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._ ")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = re.sub(r"\.+", ".", stem)[:80].strip("._") or "file"
    return f"{stem}.{ext.lower()[:8]}" if ext else stem


def sniff_ok(ext, head):
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in (".heic", ".heif"):
        return head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis")
    if ext == ".pdf":
        return b"%PDF-" in head[:1024]
    if ext in (".docx", ".xlsx", ".pptx", ".zip"):
        return head.startswith(b"PK\x03\x04")
    return b"\0" not in head            # text-like: no binary bytes


def save_upload(raw_name, data):
    """Validate and store one file; returns its descriptor. Raises ValueError with a user-facing message."""
    if not data:
        raise ValueError("empty file")
    if len(data) > UPLOAD_MAX:
        raise ValueError("too big (max 25 MB per file)")
    name = safe_upload_name(raw_name)
    ext = Path(name).suffix.lower()
    if ext not in UPLOAD_TYPES:
        raise ValueError("file type not allowed")
    if not sniff_ok(ext, data[:8192]):
        raise ValueError("file contents do not match its type")
    uid = secrets.token_urlsafe(18)
    d = UPLOAD_ROOT / time.strftime("%Y-%m-%d") / uid
    d.mkdir(parents=True, mode=0o700)
    for q in (d.parent, UPLOAD_ROOT):
        q.chmod(0o700)
    f = d / name
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return {"id": uid, "name": name, "kind": UPLOAD_TYPES[ext][0], "size": len(data)}


def find_upload(uid):
    """Path of an uploaded file by id, or None. Never leaves UPLOAD_ROOT."""
    if not isinstance(uid, str) or not _UPLOAD_ID.fullmatch(uid) or not UPLOAD_ROOT.is_dir():
        return None
    root = UPLOAD_ROOT.resolve()
    for day in UPLOAD_ROOT.iterdir():
        d = day / uid
        try:
            if d.is_dir() and not d.is_symlink():
                for f in d.iterdir():
                    r = f.resolve()
                    if f.is_file() and not f.is_symlink() and r.parent.parent.parent == root:
                        return r
        except OSError:
            continue
    return None


def attachment_note(ids):
    """The trailing note that tells the agent where the attached files are."""
    parts = []
    for uid in ids[:12]:
        f = find_upload(uid)
        if f is None:
            continue
        kind = UPLOAD_TYPES.get(f.suffix.lower(), ("file",))[0]
        parts.append(f"{f} ({'file' if kind == 'document' else kind})")
    if not parts:
        return ""
    tail = "Read them with your file tools; images can be viewed." if any("(image)" in x for x in parts) \
        else "Read them with your file tools."
    return f"[Attached by the user: {', '.join(parts)}. {tail}]"


def cleanup_uploads(days=UPLOAD_KEEP_DAYS, root=None):
    root = root or UPLOAD_ROOT
    if not root.is_dir():
        return 0
    cutoff, n = time.time() - days * 86400, 0
    for day in root.iterdir():
        if day.is_symlink() or not day.is_dir():
            continue
        for d in day.iterdir():
            try:
                if not d.is_symlink() and d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d); n += 1
            except OSError:
                pass
        try:
            day.rmdir()          # only succeeds when empty
        except OSError:
            pass
    return n


def upload_janitor():
    while True:
        try:
            cleanup_uploads()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(24 * 3600)


# ---------------------------------------------------------------- idea bucket (capture, review on your terms)
# Capture, list, comment on and rate ideas, and surface the ones ready for review. It is operator-driven:
# nothing is scheduled and no experiment runs on its own. Ideas are user data, so they live outside the repo.

def _user_file(name, env):
    """A per-user data file: an explicit env path, else ~/.config/herdr-voice/<name> if present, else the
    repo's own copy (shipped empty). Keeps personal content out of the shared repo while still working."""
    p = os.environ.get(env)
    if p:
        return Path(p)
    cfg = Path.home() / ".config" / "herdr-voice" / name
    return cfg if cfg.exists() else ROOT / name


def tools_doc():
    """The tools registry: a local ~/.config/herdr-voice/tools.json if present, else the repo's empty copy."""
    try:
        return json.loads(_user_file("tools.json", "HV_TOOLS_FILE").read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {"tools": []}


PROJECT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,59}")
AGENT_LAUNCH = {"claude": ["claude"], "codex": ["codex"], "agy": ["agy"]}
AGENT_NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


def projects_root():
    raw = cfg("projects_root").strip()
    return Path(raw).expanduser() if raw else Path.home() / "Documents" / "repos"


def _inside_home(p):
    home = Path.home().resolve()
    return p == home or home in p.parents


def _find_workspace_id(obj):
    if isinstance(obj, dict):
        if obj.get("workspace_id"):
            return obj["workspace_id"]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            found = _find_workspace_id(v)
            if found:
                return found
    return None


def create_project(name="", folder="", confirm=False):
    """Start a project. Either a new folder named `name` inside the projects folder, or an existing `folder` inside
    the home folder. Then a herdr space on that folder, with the default assistant started in it. Refuses to run
    without confirm=True: the buttons and the voice command both ask first."""
    if not confirm:
        raise ValueError("confirm is required")
    folder, name = (folder or "").strip(), (name or "").strip()
    if folder:
        path = Path(folder).expanduser().resolve()
        if not _inside_home(path):
            raise ValueError("folders must be inside your home folder")
        if not path.is_dir():
            raise ValueError("that folder does not exist")
        label = path.name
    else:
        if not PROJECT_NAME.fullmatch(name):
            raise ValueError("use up to 60 letters, numbers, spaces, dots, dashes or underscores")
        root = projects_root().expanduser().resolve()
        if not _inside_home(root):
            raise ValueError("the projects folder must be inside your home folder")
        path = root / name
        if path.exists():
            raise ValueError(f"a folder called {name} already exists there. Start it from its folder instead")
        root.mkdir(parents=True, exist_ok=True)
        path.mkdir()
        label = name
    agent = (cfg("parent_agent") or "claude").strip().lower()
    ws_id = _find_workspace_id(herdr("workspace", "create", "--cwd", str(path), "--label", label, "--no-focus"))
    if not ws_id:
        raise RuntimeError("herdr did not return the new space")
    started = None
    if agent in AGENT_LAUNCH:
        herdr("agent", "start", label, "--workspace", ws_id, "--cwd", str(path), "--no-focus",
              "--", *AGENT_LAUNCH[agent])
        started = agent
    return {"workspace_id": ws_id, "path": str(path), "label": label, "agent": started}


def project_spoken(out):
    if out.get("agent"):
        return f"Started {out['label']} and {AGENT_NAMES.get(out['agent'], out['agent'])} is running there."
    return f"Created {out['label']}. No assistant is set to start there, so pick one in Settings."


def project_voice_reply(plan):
    """Run a voice-confirmed project and say how it went. Never reads paths aloud."""
    try:
        return project_spoken(create_project(name=plan.get("name", ""), confirm=True))
    except (ValueError, RuntimeError) as e:
        return f"I couldn't start that project. {e}"


def run_tool_action(pane, tid, confirm=False, voice=False, engine=None, stream=False, expect=None):
    """Run a registered tool by id or name. This is the explicit tap-Run path: it looks the tool up in the
    registry and sends its command verbatim, so a tool run can never be re-read as ordinary chat. First call
    (confirm False) returns a spoken confirm (with a harness heads-up when relevant) and the exact command;
    call again with confirm True AND that same command echoed back as `expect` to actually send. Binding the
    confirm to the previewed command means a registry edit between preview and confirm can't cause a different
    command to run, and the tap path never arms the voice "yes", so a cancelled tap leaves nothing behind.
    Informational tools (no command) just return a spoken note."""
    tid = str(tid or "")
    tool = next((t for t in tools_doc().get("tools", [])
                 if str(t.get("id")) == tid or str(t.get("name")) == tid), None)
    if not tool:
        return {"error": "tool not found", "status": 404}
    cmd = (tool.get("command") or "").strip()
    name = tool.get("name") or tool.get("id") or "that tool"
    if not cmd:
        return {"spoken": f"{name} is informational. There's nothing to run."}
    note = tool_run_note(pane, cmd, tool.get("harness"))
    if not confirm:
        return {"confirm": note + f"Run {name}?", "command": cmd}
    if (expect or "").strip() != cmd:   # the previewed command must still be the current one
        return {"confirm": note + f"Run {name}?", "command": cmd, "changed": True}
    return submit(pane, cmd, voice, engine, stream)


IDEAS_FILE = Path(os.environ.get("HV_IDEAS_FILE", Path.home() / ".local" / "share" / "herdr-voice" / "ideas.json"))
IDEA_STATUSES = ("new", "reviewing", "approved", "rejected", "dead_end")
IDEA_SOURCES = ("voice", "chat")
IDEA_MAX_CHARS = 2000
_ideas_lock = threading.Lock()


def _ideas_doc():
    try:
        return json.loads(IDEAS_FILE.read_text())
    except FileNotFoundError:
        return {"ideas": []}


def list_ideas():
    with _ideas_lock:
        return _ideas_doc()


def add_idea(text, source):
    text = str(text or "").strip()
    if not text:
        raise ValueError("text is required")
    if len(text) > IDEA_MAX_CHARS:
        raise ValueError(f"text is too long (max {IDEA_MAX_CHARS} characters)")
    idea = {"id": uuid.uuid4().hex[:12], "text": text,
            "source": source if source in IDEA_SOURCES else "chat",
            "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": "new"}
    with _ideas_lock:
        doc = _ideas_doc()
        doc.setdefault("ideas", []).append(idea)
        _save_ideas(doc)
    return idea


REVIEW_AFTER_HOURS = 48           # an idea surfaces on the review board this long after it was added
IDEA_POTENTIALS = ("low", "medium", "high")


def _idea_age_hours(idea):
    """Hours since the idea was created, or None if the timestamp can't be parsed."""
    try:
        t = datetime.datetime.strptime(idea.get("created", ""), "%Y-%m-%dT%H:%M:%S%z")
    except (ValueError, TypeError):
        return None
    now = datetime.datetime.now(t.tzinfo)
    return (now - t).total_seconds() / 3600.0


def _find_idea(doc, idea_id):
    for i in doc.get("ideas", []):
        if i.get("id") == idea_id:
            return i
    return None


def review_board():
    """Ideas that are ready for review (>= REVIEW_AFTER_HOURS old and not yet approved/rejected/dead_end),
    plus a count of those still incubating. Operator-driven: nothing here runs on its own."""
    with _ideas_lock:
        doc = _ideas_doc()
        ready, incubating = [], 0
        for i in doc.get("ideas", []):
            if i.get("status") in ("approved", "rejected", "dead_end"):
                continue
            age = _idea_age_hours(i)
            if age is None:
                continue
            if age >= REVIEW_AFTER_HOURS:
                row = dict(i)
                row["age_hours"] = round(age, 1)
                row.setdefault("comments", [])
                row.setdefault("potential", None)
                ready.append(row)
            else:
                incubating += 1
        ready.sort(key=lambda r: r["age_hours"], reverse=True)
        return {"review_after_hours": REVIEW_AFTER_HOURS, "ready": ready,
                "incubating": incubating, "now": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def _save_ideas(doc):
    IDEAS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = IDEAS_FILE.with_name(IDEAS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2) + "\n")
    tmp.replace(IDEAS_FILE)                     # atomic: a crash never leaves half a file


def add_idea_comment(idea_id, text):
    text = str(text or "").strip()
    if not text:
        raise ValueError("comment text is required")
    if len(text) > IDEA_MAX_CHARS:
        raise ValueError(f"comment is too long (max {IDEA_MAX_CHARS} characters)")
    with _ideas_lock:
        doc = _ideas_doc()
        idea = _find_idea(doc, idea_id)
        if not idea:
            raise ValueError("idea not found")
        idea.setdefault("comments", []).append(
            {"text": text, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        if idea.get("status") == "new":
            idea["status"] = "reviewing"
        _save_ideas(doc)
        return idea


def set_idea_potential(idea_id, rating, note):
    rating = str(rating or "").strip().lower()
    if rating not in IDEA_POTENTIALS:
        raise ValueError("potential must be low, medium or high")
    note = str(note or "").strip()[:IDEA_MAX_CHARS]
    with _ideas_lock:
        doc = _ideas_doc()
        idea = _find_idea(doc, idea_id)
        if not idea:
            raise ValueError("idea not found")
        idea["potential"] = {"rating": rating, "note": note,
                             "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        if idea.get("status") == "new":
            idea["status"] = "reviewing"
        _save_ideas(doc)
        return idea


def set_idea_status(idea_id, status):
    if status not in IDEA_STATUSES:
        raise ValueError("invalid status")
    with _ideas_lock:
        doc = _ideas_doc()
        idea = _find_idea(doc, idea_id)
        if not idea:
            raise ValueError("idea not found")
        idea["status"] = status
        _save_ideas(doc)
        return idea



# ---------------------------------------------------------------- http


class Handler(BaseHTTPRequestHandler):
    server_version = "herdr-voice/0.1"

    def log_message(self, fmt, *args):
        pass

    def _authed(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return "hv" in c and secrets.compare_digest(c["hv"].value, TOKEN)

    def _send(self, code, body, ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, f: Path):
        """Stream an already-validated file (see safe_file) in chunks, with HTTP Range support so video seeks."""
        ext = f.suffix.lower()
        ctype = FILE_TYPES[ext]
        size = f.stat().st_size
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range", "")
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip()) if rng else None   # single range only
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:                                         # "bytes=-N": the last N bytes
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                return self._send(416, "", "text/plain", {"Content-Range": f"bytes */{size}"})
            code = 206
        # Header-safe download name: ASCII fallback plus the UTF-8 form (RFC 5987).
        ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", f.name) or "download"
        disp = "inline" if ext in IMAGE_TYPES else "attachment"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(f.name)}")
        self.send_header("Cache-Control", "private, max-age=300")
        self.send_header("X-Content-Type-Options", "nosniff")
        # Documents (notably .html/.svg) must never run script in this origin.
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'; media-src 'self'")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with f.open("rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    buf = fh.read(min(CHUNK, left))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    left -= len(buf)
        except (BrokenPipeError, ConnectionResetError):
            pass                                          # the phone closed the connection (normal while seeking)

    def _body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n > 25 * 1024 * 1024:
            raise ValueError("request too large")
        return self.rfile.read(n)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/" and q.get("k", [""])[0] == TOKEN:
            return self._send(302, "", "text/plain", {
                "Location": "/",
                "Set-Cookie": f"hv={TOKEN}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Strict"})
        # PWA plumbing: served without auth (not sensitive) so the install + icons always work.
        if url.path == "/sw.js":
            return self._send(200, (ROOT / "static" / "sw.js").read_bytes(), "application/javascript",
                              {"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})
        if url.path == "/manifest.webmanifest":
            return self._send(200, (ROOT / "static" / "manifest.webmanifest").read_bytes(),
                              "application/manifest+json", {"Cache-Control": "no-cache"})
        m = re.fullmatch(r"/(icon-(?:180|192|512)\.png)", url.path)
        if m:
            f = ROOT / "static" / m.group(1)
            if f.exists():
                return self._send(200, f.read_bytes(), "image/png", {"Cache-Control": "public, max-age=86400"})
            return self._send(404, {"error": "not found"})
        if not self._authed():
            return self._send(401, "Open the link printed by the herdr-voice server (it includes ?k=...).", "text/plain")
        if url.path in ("/", "/v3"):              # the single front end (/v3 kept as a harmless alias)
            return self._send(200, (ROOT / "static" / "v3.html").read_bytes(), "text/html; charset=utf-8",
                              {"Content-Security-Policy": PAGE_CSP, "X-Content-Type-Options": "nosniff",
                               "Referrer-Policy": "no-referrer"})
        if url.path == "/api/acks":
            return self._send(200, ack_manifest(q.get("engine", [None])[0]))
        m = re.fullmatch(r"/api/ack/([a-z0-9]+)\.wav", url.path)
        if m:
            wav = ack_wav(m.group(1), q.get("engine", [None])[0])
            return self._send(200, wav, "audio/wav", {"Cache-Control": "private, max-age=3600"}) if wav else self._send(404, {"error": "not ready"})
        if url.path == "/api/file":
            try:
                return self._serve_file(image_file(q.get("path", [""])[0]))
            except FileNotFoundError:
                return self._send(404, {"error": "not found"})
            except PermissionError:
                return self._send(403, {"error": "not allowed"})
            except OSError:
                return self._send(404, {"error": "not found"})
        m = re.fullmatch(r"/api/upload-file/([A-Za-z0-9_-]+)", url.path)
        if m:
            f = find_upload(m.group(1))
            if f is None:
                return self._send(404, {"error": "not found"})
            kind, ctype = UPLOAD_TYPES.get(f.suffix.lower(), ("file", "application/octet-stream"))
            disp = "inline" if kind in ("image", "pdf", "text") else "attachment"
            return self._send(200, f.read_bytes(), ctype, {
                "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'{disp}; filename="{f.name}"',
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"})
        if url.path == "/api/embed":
            try:
                f = embed_file(q.get("path", [""])[0])
                return self._send(200, f.read_bytes(), "text/html; charset=utf-8", {
                    "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer", "Content-Security-Policy": EMBED_CSP})
            except FileNotFoundError:
                return self._send(404, {"error": "not found"})
            except PermissionError:
                return self._send(403, {"error": "not allowed"})
            except OSError:
                return self._send(404, {"error": "not found"})
        if url.path == "/api/folders":           # folder picker: subfolders inside the home folder only
            try:
                return self._send(200, browse_folders((q.get("path") or [None])[0]))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
        if url.path == "/api/space-access":      # each space and how much of other spaces it may hear
            return self._send(200, space_access_doc())
        if url.path == "/api/settings":           # effective settings + source + restart/env-lock flags (no secrets)
            try:
                return self._send(200, settings_doc())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        if url.path == "/api/tools":              # read-only registry; a tool with a "command" can be run
            try:
                return self._send(200, tools_doc())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        if url.path == "/api/ideas":              # idea bucket v1: list only (see ideas.json)
            try:
                return self._send(200, list_ideas())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        if url.path == "/api/review-board":       # ideas ready for review (>= 48h old), with comments and potential
            try:
                return self._send(200, review_board())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        if url.path == "/api/overview":
            try:
                return self._send(200, overview())
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        m = re.fullmatch(r"/api/restart-session/([0-9a-f]{12})", url.path)
        if m:
            j = RESTARTS.get(m.group(1))
            if not j:
                return self._send(404, {"error": "unknown restart job"})
            return self._send(200, {k: j.get(k) for k in ("id", "pane", "state", "detail", "flags")})
        if url.path == "/api/agents":
            try:
                return self._send(200, {"agents": list_agents()})
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
        if url.path in ("/api/news", "/api/news.mp3"):
            try:
                news = latest_news()
                if url.path == "/api/news":
                    return self._send(200, news)
                return self._send(200, latest_news_audio(news["date"]), "audio/mpeg")
            except Exception as e:  # noqa: BLE001
                return self._send(502, {"error": str(e)})
        if url.path == "/api/voice-samples":
            return self._send(200, [{"name": n, "label": l} for n, (l, _f) in VOICE_SAMPLES.items()])
        m = re.fullmatch(r"/api/voice-sample/([a-z0-9_]+)\.mp3", url.path)
        if m:
            ent = VOICE_SAMPLES.get(m.group(1))
            f = VOICE_SAMPLE_DIR / ent[1] if ent else None
            if not f or not f.is_file():
                return self._send(404, {"error": "not found"})
            return self._send(200, f.read_bytes(), "audio/mpeg")
        if url.path in ("/api/latest-audio", "/api/latest-audio.bin"):
            a = latest_audio()
            if not a:
                return self._send(404, {"error": "no recent audio"})
            if url.path == "/api/latest-audio":
                return self._send(200, {k: v for k, v in a.items() if k != "path"})
            return self._send(200, Path(a["path"]).read_bytes(), a["type"])
        if url.path == "/api/events":
            if "since" not in q:                 # first poll: just learn the server clock
                return self._send(200, {"events": [], "now": time.time()})
            return self._send(200, {"events": events_since(q.get("pane", [""])[0], q["since"][0]),
                                    "now": time.time()})
        m = re.fullmatch(r"/api/event-audio/([0-9a-f]+)\.wav", url.path)
        if m and m.group(1) in EVENTS:
            code, body, hdr = serve_audio(EVENTS[m.group(1)], q, True)
            return self._send(code, body, "audio/wav", hdr)
        if url.path == "/api/last-reply":        # newest finished spoken reply for a pane (so a reload can repeat it)
            pane = q.get("pane", [""])[0]
            best = None
            for kind, store in (("job", JOBS), ("event", EVENTS)):
                for k, v in list(store.items()):
                    if v.get("pane") == pane and v.get("state", "ready") == "ready" and v.get("speech") and v.get("reply_source") != "interrupt" \
                            and (best is None or v.get("created", 0) > best[0]):
                        best = (v.get("created", 0), kind, k, v)
            if not best:
                return self._send(404, {"error": "none"})
            return self._send(200, {"id": best[2], "kind": best[1], "speech": best[3]["speech"][:2000],
                                    "url": ("/api/audio/" if best[1] == "job" else "/api/event-audio/") + best[2] + ".wav"})
        if url.path == "/api/replies":           # finished replies for a pane since T, so a reload back-fills the chat log
            pane = q.get("pane", [""])[0]
            try:
                since = float(q.get("since", ["0"])[0])
            except (ValueError, TypeError):
                since = 0.0
            out = []
            for k, v in list(JOBS.items()):       # the user's own pane replies (covered jobs never become events)
                if v.get("pane") == pane and v.get("state", "ready") == "ready" and v.get("reply_source") != "interrupt" \
                        and (v.get("reply") or v.get("speech")) and v.get("created", 0) > since:
                    out.append({"id": k, "kind": "job", "created": v.get("created", 0),
                                "reply": (v.get("reply") or v.get("speech") or "")[:8000]})
            out.sort(key=lambda e: e["created"])
            return self._send(200, {"replies": out[-25:], "now": time.time()})
        m = re.fullmatch(r"/api/job/([0-9a-f]+)", url.path)
        if m and m.group(1) in JOBS:
            job = {k: v for k, v in list(JOBS[m.group(1)].items()) if k not in ("audio", "kparts") and not k.startswith("_")}
            job["segments"] = list(job.get("segments") or [])
            job["pane_active"] = PANE_JOBS.get(job["pane"]) == job["id"]
            return self._send(200, job)
        m = re.fullmatch(r"/api/audio/([0-9a-f]+)\.wav", url.path)
        if m and m.group(1) in JOBS and "seg" in q:        # one streamed segment of a job still being worked on
            segs = JOBS[m.group(1)].get("_segs") or []
            try:
                seg = segs[int(q["seg"][0])]
            except (ValueError, IndexError):
                return self._send(404, {"error": "no such segment"})
            code, body, hdr = serve_audio(seg, q, True)
            return self._send(code, body, "audio/wav", hdr)
        if m and m.group(1) in JOBS and (JOBS[m.group(1)].get("audio") or JOBS[m.group(1)].get("speech")):
            code, body, hdr = serve_audio(JOBS[m.group(1)], q, True)
            return self._send(code, body, "audio/wav", hdr)
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        url = urlparse(self.path)
        try:
            if url.path == "/api/clientlog":    # temporary voice diagnostic: phone reports what the mic tap did
                try:
                    data = json.loads(self._body() or b"{}")
                    line = datetime.datetime.now().strftime("%H:%M:%S") + " " + json.dumps(data, ensure_ascii=False)
                    (ROOT / "client.log").open("a").write(line + "\n")
                    print("CLIENTLOG", line, flush=True)
                except Exception as e:
                    print("clientlog error", e, flush=True)
                return self._send(200, {"ok": True})
            if url.path == "/api/transcribe":
                ctype = self.headers.get("Content-Type", "")
                suffix = ".mp4" if "mp4" in ctype or "m4a" in ctype else ".webm" if "webm" in ctype else ".wav"
                return self._send(200, {"text": transcribe(self._body(), suffix)})
            if url.path == "/api/turn-check":
                ctype = self.headers.get("Content-Type", "")
                suffix = ".mp4" if "mp4" in ctype or "m4a" in ctype else ".webm" if "webm" in ctype else ".wav"
                text = transcribe(self._body(), suffix)
                return self._send(200, {"text": text, **classify_turn(text)})
            if url.path == "/api/upload":
                n = int(self.headers.get("Content-Length", "0"))
                if n > UPLOAD_MAX_REQUEST or n > UPLOAD_MAX + 1024:
                    self.close_connection = True
                    return self._send(413, {"error": "too big (max 25 MB per file)"})
                from urllib.parse import unquote
                try:
                    info = save_upload(unquote(self.headers.get("X-Filename", "")), self.rfile.read(n))
                except ValueError as e:
                    return self._send(415 if "type" in str(e) else 400, {"error": str(e)})
                return self._send(200, info)
            if url.path == "/api/send":
                data = json.loads(self._body() or b"{}")
                pane, text = data.get("pane", ""), (data.get("text") or "").strip()
                atts = data.get("attachments") or []
                note = attachment_note([a for a in atts if isinstance(a, str)]) if isinstance(atts, list) else ""
                if note:
                    text = (text + " " + note).strip()
                if not pane or not text:
                    return self._send(400, {"error": "pane and text are required"})
                cmd = interpret_command(pane, text)
                if cmd and "spoken" in cmd:
                    return self._send(200, {"spoken": cmd["spoken"]})
                if cmd and "confirm" in cmd:
                    return self._send(200, {"confirm": cmd["confirm"]})
                if cmd and "project" in cmd:
                    return self._send(200, {"spoken": project_voice_reply(cmd["project"])})
                if cmd and "send" in cmd:
                    text = cmd["send"]
                return self._send(200, submit(pane, text, bool(data.get("voice")), data.get("engine"), bool(data.get("stream"))))
            if url.path == "/api/projects":         # start a project from a name or an existing folder (confirmed)
                data = json.loads(self._body() or b"{}")
                try:
                    out = create_project(data.get("name", ""), data.get("folder", ""), bool(data.get("confirm")))
                    return self._send(200, {**out, "spoken": project_spoken(out)})
                except (ValueError, RuntimeError) as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/tools/run":        # explicit tap-Run: send a tool's command verbatim (never chat)
                data = json.loads(self._body() or b"{}")
                pane, tid = data.get("pane", ""), (data.get("id") or data.get("name"))
                if not pane or not tid:
                    return self._send(400, {"error": "pane and id are required"})
                out = run_tool_action(pane, tid, bool(data.get("confirm")), bool(data.get("voice")),
                                      data.get("engine"), bool(data.get("stream")), data.get("expect"))
                code = out.pop("status", 200) if isinstance(out, dict) else 200
                return self._send(code, out)
            if url.path == "/api/restart-session":   # close and reopen Claude in one listed pane, same conversation
                data = json.loads(self._body() or b"{}")
                try:
                    j = start_restart(str(data.get("pane", "")))
                    return self._send(202, {"job": j["id"], "state": j["state"], "detail": j["detail"]})
                except PermissionError as e:
                    return self._send(403, {"error": str(e)})
            if url.path == "/api/control":
                data = json.loads(self._body() or b"{}")
                return self._send(200, control(data.get("pane", ""), data.get("action", ""), data.get("option")))
            if url.path == "/api/say":
                data = json.loads(self._body() or b"{}")
                return self._send(200, say(data.get("text", ""), data.get("engine")), "audio/wav")
            if url.path == "/api/space-access":    # grant one space own / selected / all cross-space access
                data = json.loads(self._body() or b"{}")
                try:
                    set_space_access(data.get("workspace_id"), data.get("mode"), data.get("allow") or [])
                    return self._send(200, space_access_doc())
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/settings":        # save settings to the config file, then apply the live ones
                data = json.loads(self._body() or b"{}")
                try:
                    return self._send(200, save_settings(data))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/ideas":          # idea bucket v1: add only; status starts at "new"
                data = json.loads(self._body() or b"{}")
                try:
                    return self._send(200, add_idea(data.get("text"), data.get("source")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/ideas/comment":  # add a review comment to an idea
                data = json.loads(self._body() or b"{}")
                try:
                    return self._send(200, add_idea_comment(data.get("id"), data.get("text")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/ideas/potential": # set an idea's potential: low / medium / high, with a note
                data = json.loads(self._body() or b"{}")
                try:
                    return self._send(200, set_idea_potential(data.get("id"), data.get("rating"), data.get("note")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/api/ideas/status":    # operator decision: approved / rejected / dead_end / reviewing
                data = json.loads(self._body() or b"{}")
                try:
                    return self._send(200, set_idea_status(data.get("id"), data.get("status")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            m = re.fullmatch(r"/api/job/([0-9a-f]+)/cancel", url.path)
            if m and m.group(1) in JOBS:
                JOBS[m.group(1)]["cancel"] = True
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})


# ---------------------------------------------------------------- settings: live apply + API + seed
def apply_live_config():
    """Re-read the no-restart settings from the current CONFIG/env and rebind the live globals. Called after a
    save so folder, assistant, voice, news and vocabulary changes take effect without a restart."""
    global FILE_ROOTS, AUDIO_ROOTS, PARENT_AGENT, DEFAULT_TTS, PIPER_VOICE, KOKORO_VOICE
    global NEWS_HOST, WHISPER_PROMPT
    FILE_ROOTS = [Path(x).expanduser() for x in cfg("file_roots")]
    AUDIO_ROOTS = [Path(p) for p in cfg("audio_roots")]
    PARENT_AGENT = cfg("parent_agent").strip().lower()
    DEFAULT_TTS = cfg("tts")
    PIPER_VOICE = cfg("piper_voice")
    KOKORO_VOICE = cfg("kokoro_voice")
    NEWS_HOST = cfg("news_host")
    WHISPER_PROMPT = os.environ.get(
        "HV_WHISPER_PROMPT", _WHISPER_BASE + ((" " + cfg("whisper_hints")) if cfg("whisper_hints") else ""))


def settings_doc():
    """Every setting's effective value, source, whether it needs a restart, choices, and whether it is locked
    by an environment variable. No secrets are included."""
    out = []
    for s in SETTINGS:
        if s.get("hidden"):          # superseded by Cross-project access; still accepted by the API for old configs
            continue
        value, source = _resolve(s["key"])
        sug = s.get("suggest")
        if callable(sug):
            sug = sug()
        row = {
            "key": s["key"], "label": s["label"], "help": s["help"], "group": s["group"],
            "type": s["type"], "restart": s["restart"], "choices": s.get("choices"),
            "options": list(sug) if sug else None,
            "multi": bool(s.get("multi")), "pick_only": bool(s.get("pick_only")),
            "empty_hint": s.get("empty_hint", ""),
            "value": value, "source": source, "env_locked": source == "env",
        }
        if s["type"] == "list":
            row["suggested_folders"] = _folder_suggestions()
        out.append(row)
    return {"settings": out, "config_path": str(CONFIG_FILE)}


def space_access_doc():
    """Every open space with its access mode and, for 'selected', the spaces it may hear. Names come from herdr;
    if herdr can't be reached the list is empty and the UI says so."""
    try:
        spaces = herdr("workspace", "list")["workspaces"]
    except Exception:  # noqa: BLE001
        spaces = []
    out = []
    for w in spaces:
        ws = w.get("workspace_id", "")
        mode, allowed = space_policy(ws)
        out.append({"workspace_id": ws, "label": w.get("label") or ws, "mode": mode, "allow": sorted(allowed)})
    return {"spaces": out, "modes": list(ACCESS_MODES)}


def _write_config(merged):
    """Atomically write the config file, owner-readable only. Caller holds _config_lock."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG_FILE.parent), prefix=".config.", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(merged, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, CONFIG_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save_settings(data):
    """Validate and persist a map of {key: value} to the config file, then apply the live ones. Returns the new
    settings_doc. Raises ValueError on an unknown key or an invalid value. A value whose env var is set is still
    written (so it applies if the env var is later removed) but stays env-locked in the returned doc."""
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object of settings")
    cleaned = {}
    for key, raw in data.items():
        spec = _SETTINGS_BY_KEY.get(key)
        if not spec:
            raise ValueError(f"unknown setting: {key}")
        if raw in (None, "", []):
            cleaned[key] = [] if spec["type"] == "list" else ("" if spec["type"] == "str" else spec["default"])
            continue
        cleaned[key] = _coerce(spec, raw, isinstance(raw, str) and spec["type"] == "list")  # validates; may raise
        if spec["type"] == "folder" and cleaned[key]:
            if not _inside_home(Path(cleaned[key]).expanduser().resolve()):
                raise ValueError("folders must be inside your home folder")
    with _config_lock:
        merged = {**_load_config(), **cleaned}
        _write_config(merged)
        CONFIG.clear()
        CONFIG.update(merged)
    apply_live_config()
    return settings_doc()


def seed_config_if_missing():
    """First run only, and only when explicitly opted in via HV_SEED_LEGACY=1. A clean install starts empty:
    no file or audio roots are shared until the user adds them in Settings, matching the README. The opt-in
    exists so a pre-existing personal install can restore its historical roots after the built-in defaults were
    neutralised. Never overwrites an existing file; never stores secrets."""
    if CONFIG_FILE.exists():
        return
    if os.environ.get("HV_SEED_LEGACY", "").strip() not in ("1", "true", "yes"):
        return  # default: clean installs start with nothing shared
    seed = {
        "file_roots": [str(HOME / "Documents" / "repos"), str(HOME / "Documents" / "general-assistant"),
                       "/tmp", str(HOME / ".claude" / "tmp"), str(HOME / ".claude" / "scratchpad"),
                       str(HOME / ".claude" / "plugins" / "data")],
        "audio_roots": [str(HOME / ".claude" / "plugins" / "data"), str(HOME / "Documents" / "repos")],
        "parent_agent": "claude",
    }
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(seed, indent=2))
        CONFIG_FILE.chmod(0o600)
        CONFIG.update(seed)
        apply_live_config()
        print(f"Wrote starter settings to {CONFIG_FILE}", flush=True)
    except Exception as e:  # noqa: BLE001
        print("could not seed config:", e, flush=True)


def main():
    seed_config_if_missing()
    threading.Thread(target=lambda: (whisper(), piper_voice()), daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    threading.Thread(target=upload_janitor, daemon=True).start()
    threading.Thread(target=ack_manifest, daemon=True).start()      # warm the quick-reply bank
    threading.Thread(target=lambda: [(time.sleep(60), _kokoro.reap_idle()) for _ in iter(int, 1)], daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", int(cfg("port"))), Handler)
    host = cfg("public_host")
    print(f"herdr-voice listening on http://127.0.0.1:{int(cfg('port'))}", flush=True)
    print("cross-space access: every space is isolated unless granted in Settings", flush=True)
    if host:
        print(f"Open on your phone: https://{host}/?k={TOKEN}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
