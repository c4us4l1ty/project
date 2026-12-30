# Pendrive AI Chat (VSCode extension)

Chat with an AI **inside any file, anywhere on disk** — `chat.md`, notes,
Python code, anything. The extension itself is only the hands; the brain
(`chat.py` / `chat.ps1` + `config.txt` with your API key) lives on your
pendrive.

## The flow

1. Type a question in any file:
   - text/markdown: `Q: what is the capital of Nepal?`
   - Python: `# Q: what does this loop do?`
   - JS/TS/Java…: `// Q: explain this function`
2. **Save (Ctrl+S)** — with `pendriveAI.askOnSave` on (default), the answer
   streams into the file below as `A:` (as comments in code files, so the
   file stays valid), and a fresh `Q:` scaffold is left for next time.
3. Or run **Ctrl+Shift+P → "Pendrive AI: Ask"** any time.
4. No typing `Q:` needed: select text → right-click → **"Pendrive AI: Ask
   About Selected Text"**.

## Code completion

Write a comment and complete from there:

```python
# AI: retry this request up to 3 times with backoff
fetch_data()
```

Put the cursor under the comment (or select the code to rewrite) and run
**"Pendrive AI: Complete Code at Cursor / Selection"**. Output is code-only
(no fences, no explanations) and replaces the selection or inserts at the
cursor, streaming live.

## Setup (one time per machine)

Easiest: from the pendrive folder run `install.bat` (Windows) or
`sh install.sh` (Linux/macOS). It installs this extension into VSCode and
writes a tiny pointer file (`pendrive-ai.json`) saying where on the
pendrive `chat.py` and `config.txt` live — because drive letters change,
just re-run the installer when the pendrive moves.

Manual alternative: install `pendrive-ai-chat.vsix` (Extensions panel →
"Install from VSIX…"), then run **"Pendrive AI: Set Config File…"** and
pick `config.txt` on the pendrive.

## Settings

- `pendriveAI.askOnSave` (default `true`) — auto-answer on save when a
  file has an unanswered `Q:`.
- `pendriveAI.configPath` — override the config path (e.g. if the
  pendrive drive letter changed and you don't want to re-run the installer).
- `pendriveAI.pythonPath` — force a specific Python 3.
- `pendriveAI.usePowerShellFallback` (Windows) — if no Python is found,
  use `chat.ps1` instead (built-in PowerShell, non-streaming).

## Requirements

- VSCode ≥ 1.85, and the pendrive inserted (the config + key live there).
- Python 3 on PATH (`py -3` on Windows) **or** Windows PowerShell fallback.
- Internet for cloud providers (OpenRouter / OpenAI / Anthropic / NVIDIA),
  unless your `config.txt` uses `provider=ollama` (local).

After installing: **Developer: Reload Window** once, then open any file
and say hello to your pendrive. 🖊️
