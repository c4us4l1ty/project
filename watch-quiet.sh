#!/bin/sh
# Pendrive AI -- QUIET background watcher (Linux/macOS).
# Same watcher as watch.sh, but detached: no terminal window needed.
# Logs go to .watch.log beside chat.py. Stop it with stop-watch.sh
# (or by ending the python3 process in your system monitor).
# Optional args: extra folders, e.g.  sh watch-quiet.sh /home/you/school
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for py in python3 python; do
    if command -v "$py" >/dev/null 2>&1; then
        nohup "$py" "$DIR/chat.py" --watch --quiet "$@" >/dev/null 2>&1 &
        PID=$!
        sleep 0.3
        if kill -0 "$PID" 2>/dev/null; then
            echo "Pendrive AI quiet watcher started (pid $PID)."
            echo "Logs: $DIR/.watch.log   Stop: sh \"$DIR/stop-watch.sh\""
        else
            echo "Watcher not started - another instance is probably already running."
            echo "See the last lines of $DIR/.watch.log for details."
        fi
        exit 0
    fi
done
echo "ERROR: Python 3 was not found on PATH. Install it once (your package manager, or python.org on macOS)." >&2
exit 1
