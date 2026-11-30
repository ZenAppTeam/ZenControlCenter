#!/bin/bash
# Launcher used by the .desktop entry (and, later, a Steam "Add Non-Steam
# Game" shortcut — same script works for both). Prefers a built PyInstaller
# binary if one exists (dist/zen-control-center); falls back to running
# from source via the venv, which is the only thing that's existed so far
# in this project's actual testing.
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DIR"

if [ -x "$DIR/dist/zen-control-center" ]; then
    exec "$DIR/dist/zen-control-center"
fi

if [ ! -d "$DIR/venv" ]; then
    echo "No venv found at $DIR/venv and no built binary at dist/zen-control-center." >&2
    echo "Run: python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt" >&2
    exit 1
fi

source "$DIR/venv/bin/activate"
exec python3 "$DIR/app.py"
