#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "${SCRIPT_DIR}"

if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp ".env.example" ".env"
    echo ""
    echo "Created local/.env from .env.example."
    echo "Please edit local/.env, fill in the 6 required lines, and run ./start.sh again."
    echo ""
    exit 1
  else
    echo "ERROR: Missing .env file in ${SCRIPT_DIR}"
    exit 1
  fi
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 (3.11+) was not found. Please install Python 3 first."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[OpenFallGuard] Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

echo "[OpenFallGuard] Installing / verifying Python dependencies..."
.venv/bin/python -m pip install --upgrade --quiet pip
.venv/bin/python -m pip install --quiet -r requirements.txt

echo "[OpenFallGuard] Starting home box fall watcher..."
echo "Tip: Keep your laptop/mini PC awake 24/7 (on macOS you can run: caffeinate -s ./start.sh)."
exec .venv/bin/python app.py
