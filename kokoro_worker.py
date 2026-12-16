#!/usr/bin/env python3
"""Kokoro TTS worker. Runs under its own venv python, NOT inside the herdr-voice server.

Kept as a separate process so the server never imports kokoro-onnx or espeak-ng (GPL-3.0).
Protocol on stdin/stdout, binary-safe:
  request  (one JSON line):  {"text": "...", "voice": "af_heart", "speed": 1.0, "lang": "en-us"}
  response (one JSON line):  {"ok": true, "sr": 24000, "n": <bytes>}   followed by n bytes of float32 mono PCM
                             {"ok": false, "error": "..."}            on failure
The worker prints {"ready": true} once the model is loaded.
"""
import json
import os
import sys

out = sys.stdout.buffer
sys.stdout = sys.stderr            # stray prints from libraries must not corrupt the protocol


def reply(obj, payload=b""):
    out.write(json.dumps(obj).encode() + b"\n" + payload)
    out.flush()


def main():
    base = os.environ.get("HV_KOKORO_DIR") or os.path.join(os.path.expanduser("~"), ".local/share/herdr-voice/kokoro")
    from kokoro_onnx import Kokoro
    k = Kokoro(os.path.join(base, "kokoro-v1.0.onnx"), os.path.join(base, "voices-v1.0.bin"))
    k.create("ready", voice="af_heart", lang="en-us")        # warm-up
    reply({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            voice = req.get("voice", "af_heart")
            lang = req.get("lang") or ("en-gb" if voice.startswith("b") else "en-us")
            a, sr = k.create(req["text"], voice=voice, speed=float(req.get("speed", 1.0)), lang=lang)
            data = a.astype("float32").tobytes()
            reply({"ok": True, "sr": int(sr), "n": len(data)}, data)
        except Exception as e:  # noqa: BLE001
            reply({"ok": False, "error": str(e)})


if __name__ == "__main__":
    main()
