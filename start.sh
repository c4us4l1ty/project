#!/bin/sh
# Linux/macOS launcher: finds a Python 3 and runs chat.py on your file.
# Usage (from the pendrive folder):   sh start.sh chat.txt
# Works even on FAT/exFAT pendrives where the execute bit is lost,
# because we invoke it as `sh start.sh ...` instead of `./start.sh`.
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for py in python3 python; do
    if command -v "$py" >/dev/null 2>&1; then
        exec "$py" "$DIR/chat.py" "$@"
    fi
done
echo "ERROR: Python 3 was not found on PATH." >&2
echo "Install it once (Linux: your package manager; macOS: python.org), or on Windows use chat.ps1 instead." >&2
exit 1
