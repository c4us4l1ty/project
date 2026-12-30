# Pendrive AI Chat

**Chat with an AI inside a plain text file, powered by a script that lives on a pendrive.**

Type a question after `Q:` in a `.txt` file in VSCode or Zed, run one editor task,
and the answer streams into the same file below as `A:`. Type the next question
after the fresh `Q:` — the whole conversation lives in the file.

```
Q: Say hello and tell me one fun fact about Nepal?

A: Hello! Nepal is home to eight of the world's ten tallest mountains,
including Mount Everest...

Q: What's the national dish?
```

## Is this actually possible? Yes — with three honest caveats

1. **The pendrive carries the *tools + your API key*, not the model.**
   OpenRouter / ChatGPT / Claude / NVIDIA NIM run in the cloud, so the
   computer still needs internet to get answers. (Optional exception:
   `provider=ollama` talks to a locally-running Ollama — but that needs
   Ollama installed once, so it's no longer "zero download".)
2. **"No download" ≈ true, thanks to the standard library.**
   The core (`chat.py`) uses *only* Python's built-in libraries — no
   `pip install`, no npm, no editor extension to install. Python 3 is
   preinstalled on virtually all Linux/macOS systems, and Windows usually
   ships the `py` launcher. Worst case on Windows there's `chat.ps1`, a
   pure-PowerShell fallback needing **zero** installs.
3. **Your API key sits in plaintext `config.txt` on the pendrive.**
   That's the whole premise ("insert API in pendrive") — so use a key with
   a low spending limit or a free tier, don't lose the stick, and never
   commit `config.txt` to git (it's in `.gitignore` here).

## Quickstart (5 minutes, any OS + editor)

```sh
# 1. Copy this whole folder onto your pendrive (any filesystem works).

# 2. In that folder, copy the example config and paste your key:
cp config.example.txt config.txt     # Windows: copy config.example.txt config.txt
#    then edit config.txt:  provider=...  api_key=...  model=...

# 3. Open THE PENDRIVE FOLDER in your editor
#    (VSCode: Open Folder…   ·   Zed: open project at the pendrive root)

# 4. Open chat.txt, type your question after "Q:", save.

# 5. Run the task:
#    VSCode: Ctrl+Shift+P → "Tasks: Run Task" → "AI: Ask (answer last Q in this file)"
#    Zed:    Ctrl+Shift+P → "task: spawn" → "AI: Ask (answer last Q in this file)"
```

No editor handy? The terminal does the same thing:

```sh
sh start.sh chat.txt        # Linux / macOS
start.bat chat.txt          # Windows (double-click works too, but pass the file)
```

**No key yet?** Try the offline demo first — it fakes a streaming answer so
you can verify the loop end-to-end with zero setup:

```sh
python3 chat.py --demo chat.txt
```

## How it works

```
┌─ pendrive folder (= workspace you open in the editor) ─────────────┐
│  chat.txt        ← you edit this; answers stream in here           │
│  chat.py         ← stdlib-only Python: parses Q:/A:, calls API     │
│  config.txt      ← your key + provider + model (git-ignored)       │
│  .vscode/ .zed/  ← editor tasks that run chat.py on the open file  │
│  start.sh/.bat   ← terminal launchers that find a Python           │
│  chat.ps1        ← Windows fallback, no Python needed              │
└────────────────────────────────────────────────────────────────────┘
        │ HTTPS (SSE streaming)                ┌─────────────────────┐
        └─────────────────────────────────────►│ openrouter / openai │
                                               │ anthropic / nvidia  │
                                               └─────────────────────┘
```

- **The file is the protocol.** Lines starting `Q:`/`You:` are your turns,
  `A:`/`Assistant:` are the model's. Previous pairs are re-sent as chat
  history (capped by `max_turns`, default 20). `start.sh` is invoked as
  `sh start.sh` (not `./start.sh`) so it also works on FAT/exFAT pendrives
  where the Unix execute bit doesn't exist.
- **VSCode** ships `.vscode/tasks.json` with per-OS commands (`py -3` on
  Windows, `python3` on Linux/macOS) and `${file}` = the open file, plus
  `${selectedText}` for the "ask about selection" task. Workspace settings
  enable auto-save so the task always reads your latest question.
- **Zed** ships `.zed/tasks.json` using `$ZED_FILE` / `$ZED_SELECTED_TEXT`.
  Zed on Windows: use the task labelled **"AI: Ask (Windows)"**.

### Optional: shortcut key in VSCode

Add to your *user* `keybindings.json` (VSCode doesn't allow workspace
keybindings), then `Ctrl+Alt+A` asks the AI:

```json
{ "key": "ctrl+alt+a", "command": "workbench.action.tasks.runTask",
  "args": "AI: Ask (answer last Q in this file)", "when": "editorTextFocus" }
```

## Providers

Set `provider=`, `api_key=` and `model=` in `config.txt`
(see `config.example.txt` for the full cheat-sheet):

| provider    | endpoint                              | default model                  | key from |
|-------------|---------------------------------------|--------------------------------|----------|
| `openrouter`| `openrouter.ai/api/v1`                | `openai/gpt-4o-mini`           | openrouter.ai/keys |
| `openai`    | `api.openai.com/v1`                   | `gpt-4o-mini`                  | platform.openai.com |
| `anthropic` | `api.anthropic.com/v1/messages` (native API) | `claude-sonnet-4-5`     | console.anthropic.com |
| `nvidia`    | `integrate.api.nvidia.com/v1`         | `meta/llama-3.1-8b-instruct`   | build.nvidia.com (free tier) |
| `ollama`    | `localhost:11434/v1` (local, no key)  | `llama3.2`                     | — |
| `demo`      | — (offline fake)                      | —                              | — |

For a free, no-credit-card start: **NVIDIA NIM** or an OpenRouter `:free`
model. Env vars work too: `OPENROUTER_API_KEY` / `OPENAI_API_KEY` /
`ANTHROPIC_API_KEY` / `NVIDIA_API_KEY`, plus `AI_PROVIDER`, `AI_MODEL`.

CLI overrides: `python3 chat.py --provider nvidia --model … --config … chat.txt`,
and `python3 chat.py --text "question?" chat.txt` appends a new Q/A pair
(also what the "ask about selected text" editor tasks use).

## File format rules

- A turn starts at a line beginning `Q:` (or `Question:`/`You:`/`User:`)
  or `A:` (or `Answer:`/`Assistant:`). Everything until the next marker
  belongs to that turn — multi-paragraph questions are fine.
- Lines before the first marker are a preamble and are ignored
  (use `#` comments there, like `chat.txt` does).
- After each answer the script leaves a fresh `Q: ` scaffold. Just type
  after it, save, run the task again.
- Errors (bad key, no internet) are written into the file under `A:` so
  you see them where you work, plus printed in the editor's task panel.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "nothing to answer" | The last `Q:` already has an `A:` — type a new question after the trailing `Q: `. |
| Editor task ran the *old* question | Save first (`Ctrl+S`). VSCode workspace config auto-saves after 1s; in Zed, save manually. |
| `Python 3 was not found` | Linux: install `python3` via your package manager. macOS: install from python.org once. Windows: install Python, or use `chat.ps1` (no Python needed). |
| HTTP 401 | Wrong/expired key in `config.txt`, or key for a different provider than `provider=`. |
| Windows/Zed task does nothing sane | Use the **"AI: Ask (Windows)"** Zed task, or just run `start.bat chat.txt` in a terminal. |
| Answer stopped mid-way | Don't edit the file while it's streaming; network hiccups write `(error: …)` into the file. |

## Files

| File | What it is |
|---|---|
| `chat.py` | The whole app. Stdlib-only Python 3, streaming for every provider. |
| `chat.txt` | Example conversation — start here. |
| `config.example.txt` | Copy → `config.txt`, paste your key. |
| `start.sh` / `start.bat` | Launchers that find Python 3 for you. |
| `chat.ps1` | Windows fallback with zero Python (non-streaming). |
| `.vscode/tasks.json`, `.zed/tasks.json` | "AI: Ask" tasks for each editor. |
| `test_chat.py` | `python3 -m unittest` — parser, config, payloads, mocked streaming. |

## Fun upgrades to try next

- A tiny VSCode extension for a proper `Ctrl+Alt+A` on a *selection*
  (tasks can't highlight the answer live — that's why file-append is used).
- `provider=ollama` for a fully offline pendrive (needs a one-time
  Ollama + model install on the machine, models are big though).
- Multiple `config` profiles (`config-work.txt`, …) switched via `--config`.
- Voice input: dictate the `Q:` with your OS dictation, ask with `Ctrl+Alt+A`.

## Tests

```sh
python3 -m unittest -v
```

19 tests, no network needed: file-format parsing, history building,
per-provider payloads, config/env resolution, end-to-end demo mode, and the
OpenAI-compatible + Anthropic SSE streaming parsers against a mocked HTTP layer.
