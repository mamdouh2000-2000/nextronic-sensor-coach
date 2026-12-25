#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

sudo apt update
sudo apt install -y python3 python3-venv python3-dev i2c-tools rpicam-apps libportaudio2 portaudio19-dev libasound2-dev

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --no-cache-dir -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "Created .env. Add GEMINI_API_KEY before using Gemini features."
fi

sudo raspi-config nonint do_i2c 0 || true

echo
echo "Installation complete. Activate with: source .venv/bin/activate"
echo "Camera test: python main.py --camera-test"
echo "LCD test:    python main.py --lcd-test"
echo "Full app:    python main.py"
