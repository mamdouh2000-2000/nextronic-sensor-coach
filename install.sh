#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[Error] python3 is required." >&2; exit 1
fi

if [[ ! -d "$APP_DIR/.venv" ]]; then
  python3 -m venv --system-site-packages "$APP_DIR/.venv"
fi
# shellcheck disable=SC1091
source "$APP_DIR/.venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install -r "$APP_DIR/requirements.txt"
mkdir -p "$APP_DIR/captures" "$APP_DIR/generated_projects" "$APP_DIR/data"
python -m py_compile "$APP_DIR/main.py" "$APP_DIR/learning_store.py" "$APP_DIR/memory_manager.py"
python "$APP_DIR/main.py" --memory-status

echo
echo "Installation checks passed."
echo "Run: cd \"$APP_DIR\" && source .venv/bin/activate && python main.py"
echo "Tests: python main.py --camera-test | --lcd-test | --audio-test"
