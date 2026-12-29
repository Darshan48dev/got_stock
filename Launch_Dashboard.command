#!/bin/bash
# Double-click on macOS. First launch creates a local virtual environment.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  PY="$(command -v python3.12 || true)"
  if [ -z "$PY" ]; then
    echo "Please install Python 3.12 from https://www.python.org/downloads/ and launch again."
    read -r -p "Press Enter to close."
    exit 1
  fi
  "$PY" -m venv .venv || exit 1
fi
if ! .venv/bin/python -c 'import numpy,pandas,sklearn,joblib' >/dev/null 2>&1; then
  .venv/bin/python -m pip install -r requirements.txt || { echo "Dependency setup failed. Check your connection and retry."; read -r -p "Press Enter to close."; exit 1; }
fi
echo "Opening MarketDesk in your browser. Keep this window open. Ctrl+C stops the dashboard and its background task."
exec .venv/bin/python -m dashboard.server "$@"
