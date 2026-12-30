#!/bin/sh
# Stop the QUIET Pendrive AI watcher: drops a stop file the watcher
# checks every second; it deletes the file and exits by itself.
# (Foreground watch.sh windows: just Ctrl+C.)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
: > "$DIR/.watch-stop"
echo "Stop signal sent - the background watcher will exit within a second or two."
i=0
while [ -f "$DIR/.watch-stop" ] && [ "$i" -lt 30 ]; do
    sleep 0.1
    i=$((i + 1))
done
if [ -f "$DIR/.watch-stop" ]; then
    echo "Note: stop file still there - the quiet watcher may not be running."
    echo "It will be cleaned up automatically next time the watcher starts."
else
    echo "Watcher stopped."
fi
