#!/bin/sh
# One-time installer (Linux/macOS): makes Pendrive AI work in VSCode on
# ANY file anywhere on disk, and adds global tasks to Zed if present.
# Usage:  sh install.sh     (from the pendrive folder)
# Re-run whenever the pendrive path/drive changes.
set -e
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
echo "Pendrive AI installer -- source: $ROOT"

install_into() {
    extdir="$1"
    dest="$extdir/pendrive-ai.pendrive-ai-chat-1.0.0"
    mkdir -p "$extdir"
    rm -rf "$dest"
    cp -R "$ROOT/vscode-extension" "$dest"
    cp "$ROOT/chat.py" "$ROOT/chat.ps1" "$dest"
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import json,sys; json.dump({"chatScript":sys.argv[1]+"/chat.py","config":sys.argv[1]+"/config.txt","powershellScript":sys.argv[1]+"/chat.ps1"}, open(sys.argv[2],"w"))' "$ROOT" "$dest/pendrive-ai.json"
    else
        printf '{"chatScript":"%s/chat.py","config":"%s/config.txt","powershellScript":"%s/chat.ps1"}' "$ROOT" "$ROOT" > "$dest/pendrive-ai.json"
    fi
    echo "  extension -> $dest"
}

echo "Installing into VSCode extensions..."
install_into "$HOME/.vscode/extensions"
if [ -d "$HOME/.vscode-insiders" ]; then
    install_into "$HOME/.vscode-insiders/extensions"
fi

# --- Zed global tasks (optional) ------------------------------------------
ZED_DIR=""
if [ -d "$HOME/.config/zed" ]; then ZED_DIR="$HOME/.config/zed";
elif [ -d "$HOME/Library/Application Support/Zed" ]; then ZED_DIR="$HOME/Library/Application Support/Zed"; fi

if [ -n "$ZED_DIR" ] && command -v python3 >/dev/null 2>&1; then
    echo "Registering global tasks in Zed ($ZED_DIR/tasks.json)..."
    ZED_DIR="$ZED_DIR" ROOT="$ROOT" python3 - <<'PYEOF'
import json, os
zed_dir, root = os.environ["ZED_DIR"], os.environ["ROOT"]
path = os.path.join(zed_dir, "tasks.json")
tasks = []
if os.path.exists(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            loaded = json.load(fh)
        tasks = [t for t in loaded if not str(t.get("label", "")).startswith("Pendrive AI")]
    except Exception:
        tasks = []
start = os.path.join(root, "start.sh")
tasks.append({"label": "Pendrive AI: Ask (answer last Q in this file)",
              "command": f'sh "{start}" "$ZED_FILE"',
              "cwd": "$ZED_WORKTREE_ROOT", "allow_concurrent_runs": False, "reveal": "always"})
tasks.append({"label": "Pendrive AI: Ask about selected text",
              "command": f'sh "{start}" --text "$ZED_SELECTED_TEXT" "$ZED_FILE"',
              "cwd": "$ZED_WORKTREE_ROOT", "allow_concurrent_runs": False, "reveal": "always"})
with open(path, "w", encoding="utf-8") as fh:
    json.dump(tasks, fh, indent=2)
print("  Zed tasks written.")
PYEOF
else
    echo "Zed global tasks: skipped (Zed not found or no python3). VSCode install is done either way."
fi

echo ""
echo "Done! Next steps:"
echo "  1. Make sure config.txt exists HERE with your api_key (copy config.example.txt)."
echo "  2. In VSCode: Ctrl+Shift+P -> 'Developer: Reload Window' (once)."
echo "  3. Open ANY file anywhere, type 'Q: your question?', press Ctrl+S."
echo "     The answer streams in -- no pendrive folder needs to be open."
echo "  Tip: if the pendrive moves to another path/drive later, just re-run: sh install.sh"
