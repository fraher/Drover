#!/usr/bin/env bash
# Optional: install the Kokoro "Natural" voice backend for herdr-voice. Idempotent.
#   ./setup_kokoro.sh                 # download model (~350 MB) + create venv
#   HV_KOKORO_SEED=/dir ./setup_kokoro.sh   # copy kokoro-v1.0.onnx / voices-v1.0.bin from /dir instead of downloading
# Installs into ~/.local/share/herdr-voice/kokoro (override with HV_KOKORO_DIR). Nothing is added to the server's venv.
set -euo pipefail
DIR="${HV_KOKORO_DIR:-$HOME/.local/share/herdr-voice/kokoro}"
BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
mkdir -p "$DIR"
if [ ! -x "$DIR/venv/bin/python" ]; then
  python3 -m venv "$DIR/venv"
fi
if ! "$DIR/venv/bin/python" -c 'import kokoro_onnx' 2>/dev/null; then
  "$DIR/venv/bin/pip" install --quiet --upgrade pip
  "$DIR/venv/bin/pip" install --quiet kokoro-onnx
fi
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
  if [ ! -s "$DIR/$f" ]; then
    if [ -n "${HV_KOKORO_SEED:-}" ] && [ -s "$HV_KOKORO_SEED/$f" ]; then
      cp "$HV_KOKORO_SEED/$f" "$DIR/$f.part"
    else
      curl -fL --retry 3 -o "$DIR/$f.part" "$BASE/$f"
    fi
    mv "$DIR/$f.part" "$DIR/$f"
  fi
done
echo "Kokoro ready in $DIR"
