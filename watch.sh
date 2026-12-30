#!/bin/sh
# Pendrive AI -- ZERO-INSTALL watcher (Linux/macOS).
# Run once per session:   sh watch.sh [extra folders...]
# Nothing is installed anywhere: a small watcher runs FROM the pendrive
# and answers any saved file containing an unanswered "Q:" inside the
# watched folders (~/Desktop, ~/Documents, ~/Downloads, or watch=...
# in config.txt). Ctrl+C to stop.
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for py in python3 python; do
    if command -v "$py" >/dev/null 2>&1; then
        exec "$py" "$DIR/chat.py" --watch "$@"
    fi
done
echo "ERROR: Python 3 was not found on PATH. Install it once (Linux: your package manager; macOS: python.org)." >&2
exit 1
