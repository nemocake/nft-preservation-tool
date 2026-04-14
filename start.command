#!/usr/bin/env bash
# NFT Preservation Tool — macOS / Linux launcher.
# Activates ./venv if present, then starts the Flask backend.
# Port defaults to 5000; set PORT in .env or this shell to change it.
# On macOS, double-click to run (the .command extension opens Terminal.app).

set -e

cd "$(dirname "$0")"

# Activate local venv if it exists.
if [ -f "./venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "./venv/bin/activate"
fi

# Prefer python3 on macOS/Linux; fall back to python.
if command -v python3 >/dev/null 2>&1; then
    python3 run.py
else
    python run.py
fi

status=$?
if [ $status -ne 0 ]; then
    echo ""
    echo "Error starting the application (exit $status)."
    read -r -p "Press Return to exit."
fi
