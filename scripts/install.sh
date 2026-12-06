#!/usr/bin/env bash
# One-shot setup for macOS and Linux. Safe to re-run.
set -euo pipefail

cd "$(dirname "$0")/.."
echo "HarvWave setup"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10+ is required. Install it, then run this again." >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo
  echo "ffmpeg is missing. HarvWave cannot convert audio without it:"
  if [[ "$OSTYPE" == darwin* ]]; then
    echo "   brew install ffmpeg"
  elif command -v apt >/dev/null 2>&1; then
    echo "   sudo apt install ffmpeg"
  elif command -v dnf >/dev/null 2>&1; then
    echo "   sudo dnf install ffmpeg"
  elif command -v pacman >/dev/null 2>&1; then
    echo "   sudo pacman -S ffmpeg"
  fi
  echo
  read -r -p "Carry on anyway? [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]] || exit 1
fi

python3 -m venv .venv
./.venv/bin/pip install --quiet --upgrade pip
./.venv/bin/pip install --quiet -e .

echo
echo "Done. Start HarvWave with:"
echo "   ./scripts/harvwave"
echo
echo "Keep the music sources working with an occasional:"
echo "   ./.venv/bin/pip install --upgrade yt-dlp"
