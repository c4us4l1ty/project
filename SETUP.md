# SETUP — from a formatted pendrive to your first AI answer 🚀

Follow top to bottom, once. Afterwards it's just: *plug in → type `Q:` → save → answer.*

> ⚠️ **Step 1 erases the pendrive.** If there's anything on it you need, copy it off first.

---

## 0. What you need
- A pendrive (any size, 8 GB+ is plenty — even an old slow one works)
- A computer with internet (for Steps 2–3 only: downloading this project, creating free API keys)
- Python 3 on the computers you'll use — most dev machines already have it. **No Python?** The Windows PowerShell fallbacks (`watch.ps1`, `chat.ps1`) still work; see troubleshooting.

## 1. Format the pendrive (only if it's new/unknown)
1. Plug it in. Open File Explorer → right-click the pendrive → **Format…**
2. File system: **exFAT** (works on Windows + Linux + macOS). Quick Format is fine.
3. Start → done. (FAT32 also works but caps files at 4 GB — exFAT is better.)

## 2. Copy the program onto the pendrive
1. Download/unzip this project (or copy the folder your friend gave you).
2. Copy **all files** into **one folder on the pendrive**, e.g. `E:\PendriveAI\`.
   Keep them together — expected contents include:
   `chat.py`, `chat.ps1`, `watch.bat`, `watch-quiet.bat`, `watch.ps1`, `watch.sh`, `watch-quiet.sh`,
   `stop-watch.bat`, `stop-watch.sh`, `start.bat`, `start.sh`, `install.bat`, `install-autostart.bat`, `install-autostart.sh`,
   `config.example.txt`, `chat.txt`, `vscode-extension\`, `pendrive-ai-chat.vsix`.
3. **Remember that folder path** (e.g. `E:\PendriveAI\`) — the autostart helper
   looks for the same relative path on any drive letter, so don't rearrange
   it later (or re-run Step 5 after moving).

### Your exFAT pendrive: Windows and Linux commands

Replace `E:` or the mount path below with the drive/mount your computer actually uses. The folder name `PendriveAI` must stay together; do not split the files across folders.

**Windows** (first-time setup; `E:\PendriveAI` is an example):

```bat
cd /d E:\PendriveAI
copy config.example.txt config.txt
install.bat
start.bat --demo chat.txt
```

Edit `config.txt` with your keys before using real APIs. For VSCode, reload the window once after `install.bat`; for the zero-install watcher, run `watch.bat` (or `watch-quiet.bat`) and stop it with `stop-watch.bat` before safely ejecting the stick.

**Linux** (replace the mount point with the one shown by your file manager):

```sh
cd /media/$USER/PendriveAI    # or /run/media/$USER/PendriveAI, /mnt/...
cp -n config.example.txt config.txt
sh install.sh
sh start.sh --demo chat.txt
```

Edit `config.txt` with your keys before using real APIs. For the zero-install watcher, run `sh watch.sh` (or `sh watch-quiet.sh`); stop it with `sh stop-watch.sh` before unmounting. If the stick is mounted elsewhere, use that path instead of guessing a drive name.

## 3. Get your free keys (three OpenRouter keys + NVIDIA)
Use your three existing OpenRouter keys, or create keys at <https://openrouter.ai> → **Keys** → **Create Key** (`sk-or-…`). The three keys are configured as fallback accounts; **OpenRouter's current limits documentation says additional accounts/API keys do not increase its global rate limits**, so do not expect three times the quota.

For NVIDIA, sign up at <https://build.nvidia.com> → your name/settings → **API Keys** → generate (`nvapi-…`). The hosted endpoint is for prototyping/research; do not put confidential or personal data in prompts.

## 4. Write `config.txt` (your keys live here)
In the pendrive folder, copy `config.example.txt` → rename the copy to **`config.txt`**. For your three OpenRouter keys plus NVIDIA, use this pinned fast route:

```ini
route=openrouter:particle-ai/particle-1:free,openrouter:nvidia/nemotron-3.5-lightning:free,nvidia:nvidia/nemotron-3.5-lightning-30b-a3b
openrouter_key=OPENROUTER_KEY_1
openrouter_keys=OPENROUTER_KEY_2,OPENROUTER_KEY_3
nvidia_key=NVIDIA_KEY
reasoning=off
```

`reasoning=off` asks OpenRouter for no reasoning and NVIDIA NIM for `enable_thinking=false`. Use this pinned route rather than `provider=free` when disabling reasoning: some other free models require reasoning and can reject it. If you prefer the original adaptive chain, use `provider=free` and omit `reasoning=off`.

To test the file format without using any API, temporarily run `start.bat --demo chat.txt` on Windows or `sh start.sh --demo chat.txt` on Linux/macOS, then remove that override.

> 🔐 **Safety:** keys sit in plain text in `config.txt` on the stick. Use free-tier keys only, never share this folder, and if you lose the pendrive, delete those keys from the websites and make new ones.

## 5. Test it offline first (1 minute, catches setup mistakes)
1. In the pendrive folder, open `chat.txt`, type a question after `Q:` and save.
2. Temporarily add/replace a line in `config.txt`: `route=demo` (fake offline answers) — or just run: `start.bat --demo chat.txt`
3. You should see an `A: [demo mode …]` answer appear in `chat.txt`. If yes, layout + Python are fine. Remove the `route=demo` test line after.

## 6. Pick how it triggers (pick ONE — don't mix)
| Mode | Do this once | Afterwards |
|---|---|---|
| **A. VSCode extension** | Double-click `install.bat` (Windows) / `sh install.sh`, then reload VSCode once | Open any file, type `Q: …` (in code `# Q: …`), **Ctrl+S** → answer streams in |
| **B. Quiet watcher** ⭐ | Windows: double-click `watch-quiet.bat` once per session — **or** `install-autostart.bat` once per PC. Linux: `sh watch-quiet.sh` per session — **or** `sh install-autostart.sh` once per user account (plug-and-go) | Create/edit files in Desktop/Documents/Downloads; type `Q: …`, save — answer appears in any editor, even Notepad. Stop with `stop-watch.bat` / `sh stop-watch.sh` |
| **C. PyCharm** | `install.bat` (adds a File Watcher, no admin), restart PyCharm once | `# Q: …` in any project file, Ctrl+S → commented answer |

For mode B with folders elsewhere (e.g. `C:\school\`), add one line to `config.txt`:
```ini
watch=C:\school
```

## 7. Your first real question 🎉
1. Plug pendrive into the PC. (Mode A: nothing to do. Mode B autostart: nothing to do. Mode B manual: double-click `watch-quiet.bat` once — Linux: `sh watch-quiet.sh`.)
2. Open/create a file, e.g. Desktop → `homework.py`, and type:
   ```python
   # Q: write a function that checks if a number is prime
   ```
3. Save (**Ctrl+S**). Wait a few seconds — the answer appears as `# A:` comments.
4. Copy the function into your program, run it. ✅ Follow-ups work too: type under the fresh `# Q:` line (`# Q: now make it faster`) and save again — it remembers the conversation.

## 8. Every day after that
Just plug in and work. New PC? Run `install-autostart.bat` (Windows) / `sh install-autostart.sh` (Linux) once (30 s), or start the quiet watcher manually that session. Ejecting? `stop-watch.bat` / `sh stop-watch.sh` first (optional), then safe-eject.

---

## Troubleshooting
| Symptom | Fix |
|---|---|
| Nothing happens on save | Is the watcher running? (Mode B: check `.watch.log` on the stick is recent, or run visible `watch.bat` once to see errors.) Is the file inside a **watched folder**? (Desktop/Documents/Downloads, or add `watch=`.) Did you *save*? (Watcher reacts to saves on disk.) |
| Answer says `[demo mode …]` | Your config fell through to the demo/offline entry — keys missing/invalid are skipped with a warning. Run `watch.bat` (visible) once to read the warnings, check `config.txt` keys. |
| Two answers appended | Two watchers running at once — the lock should refuse the second; stop extras with `stop-watch.bat` and start one. |
| Answer vanished after I saved again | Your editor's buffer overwrote the file. Just save again — the watcher will re-answer (the `Q:` is still there). |
| Works on one PC, not another | Per-PC one-time setup missing there (Step 6), or pendrive folder moved/renamed → re-run `install-autostart.bat` / `install.bat` from its new home. |
| VSCode extension not triggering | The extension auto-discovers the stick after drive-letter changes; if it still fails, re-run `install.bat` / `sh install.sh` and reload the VSCode window once. Keys always live in `config.txt` on the pendrive — never re-enter them per PC. |
| "No API key" / account errors in file | That account is out (cap/key) — the chain already moved on; if *all* failed, the file shows each attempt. Check keys in `config.txt`. |
| No Python on this Windows box | Use `watch.ps1` (visible) or `chat.ps1` instead of the `.bat` Python launchers — zero install either way. |
| I moved/renamed the folder on the stick | Re-run `install-autostart.bat` / `sh install-autostart.sh` (and `install.bat` for VSCode) from the new location so paths match. |
