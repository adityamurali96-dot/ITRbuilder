#!/bin/bash
# ITR JSON Builder - macOS launcher (double-clickable). Sets up the venv on first
# run, then starts the app and opens it in the browser. Press Ctrl-C to stop.
cd "$(dirname "$0")" || exit 1
PORT=8765
URL="http://127.0.0.1:$PORT"

PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then echo "Python 3 is required. Install it from https://www.python.org"; exit 1; fi

if [ ! -x ".venv/bin/python" ]; then
  echo "Setting up the environment (first run)..."
  "$PY" -m venv .venv
  ./.venv/bin/python -m pip install --upgrade pip
  ./.venv/bin/python -m pip install -r requirements.txt
fi

echo "Starting ITR JSON Builder at $URL ..."
( sleep 3; open "$URL" ) &
exec ./.venv/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port "$PORT"
