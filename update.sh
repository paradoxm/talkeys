#!/bin/bash
# Updates Talkeys in place and downloads any speech model the new version
# needs, without touching config or bound hotkeys.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/nerd-dictation"

echo "==> Updating Talkeys"
"$APP_DIR/venv/bin/pip" install --quiet --upgrade "$SCRIPT_DIR"

echo "==> Checking speech models (downloads new ones)"
"$APP_DIR/venv/bin/python" -c 'from talkeys import stt; [stt.load(lang) for lang in stt.MODEL_BY_LANG]; stt.load_speech_detector()'
# Replaced by GigaAM-v4; only removed once the new model has loaded.
rm -rf "$APP_DIR/models/gigaam-v3-e2e-rnnt"

echo "Done."
