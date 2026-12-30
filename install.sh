#!/bin/sh
# One-time installer (Linux/macOS): makes Pendrive AI work in VSCode on
# ANY file anywhere on disk, and adds global tasks to Zed if present.
# Usage:  sh install.sh [path-to-pycharm-project]   (from the pendrive folder)
# Re-run whenever the pendrive path/drive changes.
set -e
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
: "${HOME:?HOME is not set -- refusing to install into an unknown profile}"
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
        if not isinstance(loaded, list):
            raise ValueError("tasks.json is not a JSON array")
        tasks = [t for t in loaded
                 if not (isinstance(t, dict) and str(t.get("label", "")).startswith("Pendrive AI"))]
    except Exception:
        # Never overwrite a user file we cannot parse -- that would lose their tasks.
        print("  WARN existing Zed tasks.json could not be parsed -- left untouched (manual setup in README)")
        raise SystemExit(0)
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

# --- PyCharm (user config only: ~/.config/JetBrains/PyCharm* -- no admin) --
if command -v python3 >/dev/null 2>&1; then
    echo "Registering PyCharm file watcher + external tools (user config only)..."
    ROOT="$ROOT" PYCHARM_PROJECT="${1:-}" python3 - <<'PYEOF'
import copy, glob, os, shutil
import xml.etree.ElementTree as ET

ROOT = os.environ["ROOT"]
CHAT_PY = os.path.join(ROOT, "chat.py")
P = lambda *a: os.path.join(ROOT, "pycharm", *a)

def _indent(elem):
    try:
        ET.indent(elem)
    except Exception:
        pass

def subst(path):
    text = open(path, encoding="utf-8").read()
    return (text.replace("__PENDRIVE_CHAT_PY__", CHAT_PY)
                .replace("__PROGRAM__", "python3")
                .replace("__ARGS_PREFIX__", ""))

def task_key(el):
    for opt in el.findall("option"):
        if opt.get("name") == "name":
            return opt.get("value", "")
    return ""

def merge(target, tpl_path, root_tag, component_name, item_tag, keyfn, skeleton):
    try:
        tpl_root = ET.fromstring(subst(tpl_path))
    except Exception as e:
        print(f"  WARN template parse failed {tpl_path}: {e}"); return False
    new_items = tpl_root.findall(f".//{item_tag}")
    if os.path.exists(target):
        try:
            root = ET.parse(target).getroot()
        except Exception:
            print(f"  WARN existing file unparseable, left untouched: {target} (see README)"); return False
        if root.tag != root_tag:
            print(f"  WARN unexpected root in {target} -- left untouched"); return False
    else:
        root = ET.fromstring(skeleton)
    if component_name:
        comp = next((c for c in root.findall("component") if c.get("name") == component_name), None)
        if comp is None:
            comp = ET.SubElement(root, "component", {"name": component_name})
    else:
        comp = root
    new_keys = {keyfn(i) for i in new_items}
    for child in list(comp):
        if child.tag == item_tag and keyfn(child) in new_keys:
            comp.remove(child)
    for item in new_items:
        comp.append(copy.deepcopy(item))
    if os.path.dirname(target):
        os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.exists(target):
        shutil.copyfile(target, target + ".bak")
    _indent(root)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)
    print(f"  -> {target}")
    return True

homes = []
for pat in ("~/.config/JetBrains/PyCharm*", "~/Library/Application Support/JetBrains/PyCharm*"):
    homes += [d for d in glob.glob(os.path.expanduser(pat)) if os.path.isdir(d)]
for d in glob.glob(os.path.expanduser("~/.PyCharm*")):
    cfg = os.path.join(d, "config")
    if os.path.isdir(cfg):
        homes.append(cfg)

for cfg in sorted(set(homes)):
    print(f"  PyCharm config: {cfg}")
    merge(os.path.join(cfg, "options", "watcherTasks.xml"), P("watcherTasks-global.xml"),
          "application", "ApplicationTaskOptions", "TaskOptions", task_key,
          '<application><component name="ApplicationTaskOptions" /></application>')
    merge(os.path.join(cfg, "tools", "External Tools.xml"), P("external-tools.xml"),
          "toolSet", "", "tool", lambda el: el.get("name", ""), "<toolSet />")
if not homes:
    print("  PyCharm not detected. Manual setup: see README (pycharm/ templates).")

proj = os.environ.get("PYCHARM_PROJECT", "")
if proj:
    idea = os.path.join(proj, ".idea")
    os.makedirs(idea, exist_ok=True)
    merge(os.path.join(idea, "watcherTasks.xml"), P("watcherTasks-project.xml"),
          "project", "ProjectTasksOptions", "TaskOptions", task_key,
          '<project version="4"><component name="ProjectTasksOptions" /></project>')
PYEOF
fi

echo ""
echo "Done! Next steps:"
echo "  1. Make sure config.txt exists HERE with your api_key (copy config.example.txt)."
echo "  2. In VSCode: Ctrl+Shift+P -> 'Developer: Reload Window' (once)."
echo "  3. Open ANY file anywhere, type 'Q: your question?', press Ctrl+S."
echo "     The answer streams in -- no pendrive folder needs to be open."
echo "  PyCharm: same on-save flow via file watcher (restart PyCharm once)."
echo "  Tip: if the pendrive moves to another path/drive later, just re-run: sh install.sh"
