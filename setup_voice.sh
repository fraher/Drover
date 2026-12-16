#!/usr/bin/env bash
# Download the default Piper voice (en_US-amy-medium) into voices/ if it isn't already there.
# The voice model is NOT bundled in this repo: its dataset license is only given upstream as "See URL"
# (https://github.com/MycroftAI/mimic3-voices), so Drover fetches it from the official Piper voices repo
# at setup time rather than redistributing it. Idempotent. Override the voice with HV_PIPER_VOICE.
set -euo pipefail
cd "$(dirname "$0")"

DIR="voices"
BASE="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium"
mkdir -p "$DIR"

for f in en_US-amy-medium.onnx en_US-amy-medium.onnx.json; do
  if [ -s "$DIR/$f" ]; then
    echo "have $f"
    continue
  fi
  echo "downloading $f ..."
  curl -fL --retry 3 -o "$DIR/$f.part" "$BASE/$f"
  mv "$DIR/$f.part" "$DIR/$f"
done
echo "Piper voice ready in $DIR/ (license: see https://github.com/MycroftAI/mimic3-voices)"
