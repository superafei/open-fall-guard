#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "${SCRIPT_DIR}"

if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp ".env.example" ".env"
    echo ""
    echo "Created edge/python/.env from .env.example."
    echo "Please edit edge/python/.env, fill in the 6 required lines, and run ./start.sh again."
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

find_host_pip() {
  for candidate in pip3 pip "$HOME/.local/bin/pip3" "$HOME/.local/bin/pip"; do
    if command -v "${candidate}" >/dev/null 2>&1; then
      echo "${candidate}"
      return 0
    fi
  done
  return 1
}

if [ ! -x ".venv/bin/python" ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  echo "[OpenFallGuard] Creating virtual environment (.venv)..."
  rm -rf .venv
  if ! python3 -m venv .venv 2>/dev/null; then
    HOST_PIP="$(find_host_pip || true)"
    if [ -n "${HOST_PIP}" ]; then
      echo "[OpenFallGuard] ensurepip not installed; bootstrapping .venv using ${HOST_PIP}..."
      rm -rf .venv
      python3 -m venv --without-pip .venv
      "${HOST_PIP}" --python .venv/bin/python install --quiet pip
    else
      rm -rf .venv
      PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
      echo "ERROR: Could not create virtual environment (ensurepip / python3-venv is missing)."
      echo "On Ubuntu/Debian/WSL, run: sudo apt update && sudo apt install -y python${PY_VER}-venv"
      exit 1
    fi
  fi
fi

echo "[OpenFallGuard] Installing / verifying Python dependencies..."
.venv/bin/python -m pip install --upgrade --quiet pip
.venv/bin/python -m pip install --quiet -r requirements.txt

echo "[OpenFallGuard] Starting home box fall watcher..."
echo "Tip: Keep your laptop/mini PC awake 24/7 (on macOS you can run: caffeinate -s ./start.sh)."
exec .venv/bin/python app.py "$@"
