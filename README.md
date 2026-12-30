# Pendrive AI Chat

**Chat with an AI inside any text or code file — the pendrive holds the script + your API key, but your files can live anywhere.**

Insert pendrive → open VSCode normally → create `C:\notes\chat.md` (or a
Python file) → type your question → **save** → the answer streams into the
file. Works in Markdown, plain text, and code files (as `# Q:` comments).

```
Q: Say hello and tell me one fun fact about Nepal?

A: Hello! Nepal is home to eight of the world's ten tallest mountains,
including Mount Everest...

Q: What's the national dish?
```

## Two modes

### Mode A — Anywhere mode (VSCode extension) ⭐ recommended

A small VSCode extension (in `vscode-extension/`, plain JavaScript — no
build step, no npm) that works in **every file in every folder**, with
on-save answering, ask-about-selection, and code completion. One-time
install per machine; after that, just keep the pendrive plugged in.

```powershell
# Windows: put this folder on the pendrive, then double-click install.bat
# (or install the .vsix manually if you prefer: Extensions panel ->
#  "Install from VSIX..." -> pick pendrive-ai-chat.vsix, then run the
#  command "Pendrive AI: Set Config File..." and pick config.txt)
```

```sh
# Linux/macOS:  sh install.sh
```

**One-time setup**

1. Copy this whole folder to the pendrive.
2. Copy `config.example.txt` → `config.txt`, paste your API key, set `provider=` + `model=`.
3. Run `install.bat` (Windows) or `sh install.sh` (Linux/macOS).
   It copies the extension into VSCode and writes a pointer file with the
   pendrive's absolute paths (drive letters change — re-run it if the stick moves).
4. In VSCode: *Ctrl+Shift+P → "Developer: Reload Window"* (once).
5. Open **any** file anywhere, type `Q: your question?` (in code: `# Q: ...`),
   press **Ctrl+S**. The answer streams in. 🎉

**Code completion:** write `# AI: retry fetch() up to 3 times with backoff`
above/within your code, put the cursor there (or select code to rewrite),
run **"Pendrive AI: Complete Code at Cursor / Selection"** (Ctrl+Shift+P,
or right-click menu). Output is code-only and streams in at the cursor.

**In Zed** there's no extension API for this flow, so the installer instead
registers the same thing as entries in Zed's **global** `tasks.json`
(user-level, all projects): "Pendrive AI: Ask …" via `task: spawn`.

### Mode B — Workspace mode (no install at all) — the original trick

Open the *pendrive folder itself* as the project in VSCode/Zed, edit
`chat.txt`, and run the bundled `.vscode/tasks.json` / `.zed/tasks.json`
tasks ("AI: Ask …"). Zero install — but only works inside that folder.
Still handy on a machine where you can't install anything. Terminal works
too: `sh start.sh chat.txt` / `start.bat chat.txt`.

## Is this actually possible? Caveats, honestly

1. **The pendrive carries the *tools + your API key*, not the model.**
   OpenRouter / ChatGPT / Claude / NVIDIA NIM run in the cloud, so the
   computer still needs internet. (`provider=ollama` is local-but-needs-a-one-time-install.)
2. **"No download" ≈ true.** The brain (`chat.py`) is stdlib-only Python —
   no `pip install`, no npm, and even the `.vsix` is built with Python's
   `zipfile` (`build-vsix.py`, no `vsce`). Python 3 is preinstalled on
   almost all Linux/macOS; Windows usually ships the `py` launcher.
   No Python on Windows? The extension falls back to `chat.ps1`
   (built-in PowerShell, zero install, non-streaming).
3. **Your key sits in plaintext `config.txt` on the pendrive** — by design.
   Use a low-limit/free-tier key, don't lose the stick, never commit
   `config.txt` (git-ignored here). The extension only *points* at it;
   the key never gets copied into VSCode's folder.
4. The extension stays installed after you unplug (it's in your VSCode
   profile) but will politely error until the pendrive is back.

## How it works

```
┌─ pendrive ─────────────────────────────────────────────────────────┐
│  chat.py / chat.ps1   the brain (stdlib-only, --pipe mode)         │
│  config.txt           your key + provider + model (never committed)│
│  vscode-extension/    hands: commands, on-save, streaming edits    │
│  install.bat/.sh      one-time: copy extension + write pointer     │
└──────────────┬─────────────────────────────────────────────────────┘
               │ pointer: pendrive-ai.json in the installed extension
┌──────────────▼─────────────────────────────────────────────────────┐
│  VSCode (any window, any folder on C:\…)                           │
│   type Q: → Ctrl+S → extension spawns chat.py --pipe →            │
│   answer streams into the document as you watch                   │
└──────────────┬─────────────────────────────────────────────────────┘
               │ HTTPS (SSE streaming)
        openrouter / openai / anthropic / nvidia / ollama(local)
```

- **The file is the protocol.** `Q:`/`You:` lines are your turns,
  `A:`/`Assistant:` are the model's; they may be bare (`.md`, `.txt`) or
  comment-prefixed (`# Q:` Python, `// Q:` JS). Previous pairs are re-sent
  as history (cap: `max_turns`, default 20). In code files, answers are
  inserted as comments so the file stays syntactically valid.
- **On-save:** with `pendriveAI.askOnSave` (default on), saving a file
  with an unanswered `Q:` auto-asks. Guarded so auto-save can't loop.
- **Terminal-only Mode B** appends answers itself via `chat.py chat.txt`
  (see header of `chat.txt`).

## Providers

Set `provider=`, `api_key=`, `model=` in `config.txt`
(full cheat-sheet in `config.example.txt`):

| provider    | endpoint                              | default model                  | key from |
|-------------|---------------------------------------|--------------------------------|----------|
| `openrouter`| `openrouter.ai/api/v1`                | `openai/gpt-4o-mini`           | openrouter.ai/keys |
| `openai`    | `api.openai.com/v1`                   | `gpt-4o-mini`                  | platform.openai.com |
| `anthropic` | `api.anthropic.com/v1/messages` (native API) | `claude-sonnet-4-5`     | console.anthropic.com |
| `nvidia`    | `integrate.api.nvidia.com/v1`         | `meta/llama-3.1-8b-instruct`   | build.nvidia.com (free tier) |
| `ollama`    | `localhost:11434/v1` (local, no key)  | `llama3.2`                     | — |
| `demo`      | — (offline fake)                      | —                              | — |

Free/no-credit-card start: **NVIDIA NIM** or an OpenRouter `:free` model.
Env vars also work: `OPENROUTER_API_KEY` / `OPENAI_API_KEY` /
`ANTHROPIC_API_KEY` / `NVIDIA_API_KEY`, plus `AI_PROVIDER`, `AI_MODEL`.

## Settings (VSCode, Mode A)

- `pendriveAI.askOnSave` — auto-answer on save (default `true`)
- `pendriveAI.configPath` — override config location (e.g. drive letter changed)
- `pendriveAI.pythonPath` — force a Python 3 binary
- `pendriveAI.usePowerShellFallback` — Windows: use `chat.ps1` if Python missing

Commands: `Pendrive AI: Ask`, `Pendrive AI: Ask About Selected Text`,
`Pendrive AI: Complete Code at Cursor / Selection`,
`Pendrive AI: Set Config File…`. There's also a `$(sparkle) AI Ask`
status-bar button. Optional VSCode keybinding for Ask:
`{"key":"ctrl+alt+a","command":"pendriveAI.ask","when":"editorTextFocus"}`

## Troubleshooting

| Symptom | Fix |
|---|---|
| Extension commands don't appear | Developer: Reload Window after installing; check `~/.vscode/extensions/pendrive-ai.pendrive-ai-chat-1.0.0` exists. |
| "Pendrive script not found" | Pendrive moved/drive letter changed → re-run `install.bat`/`install.sh`, or set `pendriveAI.configPath`. |
| "nothing to answer" | Last `Q:` already has an `A:` — type after the trailing `Q: `. |
| Saved but no answer (Mode A) | Check `pendriveAI.askOnSave` is on; the Q: must be unanswered; in Zed/global tasks there's no on-save — use the task or a keybinding. |
| `Python 3 was not found` | Linux: install `python3`. macOS: python.org once. Windows: install Python, or let the PowerShell fallback kick in (check `usePowerShellFallback`). |
| HTTP 401 | Wrong/expired key, or key doesn't match `provider=`. |
| Windows/Zed global task does nothing sane | Zed-on-Windows shell quoting varies — prefer Mode A in VSCode, or Mode B `start.bat`. |
| Don't edit while streaming | The answer is being inserted live; typing in the same spot fights it. Errors get written into the file as `(error: …)`. |

## Files

| File | What it is |
|---|---|
| `chat.py` | The brain. Stdlib-only Python 3. CLI (Mode B) + `--pipe` protocol (Mode A) + `demo`. |
| `chat.ps1` | Windows no-Python fallback (CLI + `--pipe`). |
| `vscode-extension/` | The VSCode extension (plain JS, zero dependencies). |
| `pendrive-ai-chat.vsix` | Prebuilt extension package (`python3 build-vsix.py` to rebuild). |
| `install.bat` / `install.ps1` / `install.sh` | One-time installers (extension copy + pendrive pointer + Zed global tasks). |
| `build-vsix.py` | Builds the `.vsix` with stdlib zipfile — no vsce needed. |
| `chat.txt` | Example conversation — start here. |
| `config.example.txt` | Copy → `config.txt`, paste your key. |
| `start.sh` / `start.bat` | Terminal launchers that find Python 3 (also used by Zed global tasks). |
| `.vscode/tasks.json`, `.zed/tasks.json` | Mode B workspace tasks. |
| `test_chat.py` | `python3 -m unittest` — parser, config, payloads, pipe protocol, mocked streaming. |

## Tests

```sh
python3 -m unittest -v
```

29 tests, no network: Q/A parsing ( incl. `# Q:`/`// Q:` comment markers),
history building, per-provider payloads, config/env resolution, end-to-end
demo mode, the `--pipe` JSON protocol + code-fence stripping, and both SSE
streaming parsers against a mocked HTTP layer. The extension and installers
are exercised via `node --check` and a sandboxed-HOME install run
(extension JS can't fully run outside VSCode — first real test is your machine).

## Fun upgrades next

- A **portable VSCode** build on the pendrive (`code --extensions-dir …`)
  for truly zero-trace machines.
- Inline ghost-text completion (that's a language-server fight — skip; the
  `# AI:` comment flow above gets you 80% there).
- Multiple config profiles (`config-work.txt`, …) via `--config`.
- Voice dictation into the `Q:` line, then Ctrl+S.
