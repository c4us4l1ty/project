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
   pendrive's absolute paths. If the stick later appears under a different
   drive letter / mount point, the extension **auto-discovers** it by
   scanning drives/mounts for `chat.py` + `config.txt` — your keys always
   travel in `config.txt` on the stick, so no reinstall or manual
   "Set Config" is needed per plug-in.
4. In VSCode: *Ctrl+Shift+P → "Developer: Reload Window"* (once).
5. Open **any** file anywhere, type `Q: your question?` (in code: `# Q: ...`),
   press **Ctrl+S**. The answer streams in. 🎉

**Code completion:** write `# AI: retry fetch() up to 3 times with backoff`
above/within your code, put the cursor there (or select code to rewrite),
run **"Pendrive AI: Complete Code at Cursor / Selection"** (Ctrl+Shift+P,
or right-click menu). Output is code-only and streams in at the cursor.

**In PyCharm** (no plugin needed, no admin): the installer merges a
**File Watcher** into PyCharm's user config — type `# Q: ...`, press
Ctrl+S, and `chat.py` appends the answer (as comments, so your Python
stays valid). It also adds **External Tools** ("Pendrive AI: Ask" /
"…Ask About Selection") to the editor right-click menu. Templates live
in `pycharm/` if you want to set it up by hand; `install.bat
-PycharmProject C:\your\project` additionally drops a per-project
watcher into that project's `.idea/`. Restart PyCharm once after installing.

**In Zed** there's no extension API for this flow, so the installer instead
registers the same thing as entries in Zed's **global** `tasks.json`
(user-level, all projects): "Pendrive AI: Ask …" via `task: spawn`.

### Zero-install mode — the pendrive watcher (nothing installed) ⭐

Don't want the VSCode extension or any editor setup at all? Double-click
**`watch.bat`** (Windows) or run **`sh watch.sh`** (Linux/macOS) on the
pendrive **once per session**. Nothing is installed anywhere — the watcher
runs from the stick, polls your Desktop/Documents/Downloads recursively
(add folders via `watch=` in `config.txt` or as arguments, e.g.
`watch.bat C:\school`), and when a **saved** file contains an unanswered
`Q:` (or `# Q:` in code) it answers it in place. Works in every editor —
even Notepad — because it only looks at files on disk, not inside the apps.
Close the window / Ctrl+C to stop. No Python on the Windows box? `watch.ps1`
does the same job through `chat.ps1`.

Honest limit: no program can auto-start the instant a USB stick is plugged
in — Windows and the Linux/macOS desktops deliberately block USB autorun
for security, so one double-click is the minimum possible. After that one
click everything is automatic: create a folder/file in a watched folder,
type `Q: …`, save, answer appears. (Same PC daily? You may *optionally*
drop a shortcut to `watch.bat` in your Startup folder yourself — visible
and removable; the watcher itself never hides or installs anything.)

*(Brand-new pendrive? [SETUP.md](SETUP.md) walks from formatting the stick
to your first AI answer, step by step.)*

**Quiet/background mode:** `watch-quiet.bat` runs the watcher with **no
window at all** (`pythonw`), logging to `.watch.log` beside `chat.py`
instead of a console; stop it with `stop-watch.bat` (drops a stop file) or
Task Manager. It's a normal background process — visible in Task Manager
like any app's — just nothing on your screen.

**Want zero clicks after a one-time setup? (Windows)** Run
`install-autostart.bat` once per PC (no admin). It creates a plainly-named
Startup shortcut plus a tiny helper that waits for the pendrive — found by
`chat.py` + `config.txt` at the same folder path on *any* drive letter —
and starts the **quiet** watcher; after that, plugging in is all you do.
(Re-running it updates an older minimized-console helper to quiet mode.)
Undo with `install-autostart.bat -Remove` or by deleting the shortcut
(`Win+R` → `shell:startup`). This is the maximum automation Windows
allows: setup is one-time, yours, visible and removable — nothing can
run from a plug-in on a PC that has never been set up.

**Linux equivalent:** `sh watch-quiet.sh` runs the same quiet background
watcher (logs to `.watch.log`; stop with `sh stop-watch.sh`), and
`sh install-autostart.sh` once per user account installs an XDG autostart
helper (`~/.config/autostart/`) that finds the pendrive under
`/media/$USER/…`, `/run/media/$USER/…` or `/mnt` by the same relative
folder path, on any mount label. Undo with `sh install-autostart.sh -Remove`.

### Mode B — Workspace mode (no install at all) — the original trick

Open the *pendrive folder itself* as the project in VSCode/Zed, edit
`chat.txt`, and run the bundled `.vscode/tasks.json` / `.zed/tasks.json`
tasks ("AI: Ask …"). Zero install — but only works inside that folder.
Still handy on a machine where you can't install anything. Terminal works
too: `sh start.sh chat.txt` / `start.bat chat.txt`.

## Windows without admin rights (VSCode + PyCharm)

Everything the installers touch is inside your user profile — no admin,
no PATH editing, no registry, nothing machine-wide:

| Piece | Written to (per-user) | Admin needed? |
|---|---|---|
| VSCode extension | `%USERPROFILE%\.vscode\extensions\pendrive-ai.…` | No |
| Pendrive pointer (`pendrive-ai.json`) | inside that extension folder | No |
| PyCharm watcher + tools | `%APPDATA%\JetBrains\PyCharm<ver>\options\watcherTasks.xml`, `…\tools\External Tools.xml` | No |
| Zed global tasks | `%APPDATA%\Zed\tasks.json` | No |
| `install.ps1` execution | per-invocation `-ExecutionPolicy Bypass` only | No |

If Python itself is missing on the Windows box: install it from
python.org with the default **"Install for me only"** option (per-user,
no admin) — or skip Python entirely and let `chat.ps1` (built-in
PowerShell) drive PyCharm/Zed via the watcher/external tools.
**Close PyCharm before running the installer** if it's open (JetBrains
IDEs rewrite config files on exit and would clobber the new entries);
restart PyCharm once afterwards.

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

## File format rules

- A turn starts at a line beginning `Q:` (or `Question:`/`You:`/`User:`)
  or `A:` (or `Answer:`/`Assistant:`), optionally behind a comment token
  (`# Q:` in Python, `// Q:` in JS). Everything until the next marker
  belongs to that turn — multi-paragraph questions are fine.
- Lines before the first marker are a preamble and are ignored.
- After each answer a fresh `Q: ` scaffold is left ready. In code files
  the answer is appended at the end of the file, as comment lines.
- Lines inside answers/questions that merely *look* like markers
  (`Q: …`) get an invisible zero-width-space guard, so quoted examples
  in an answer can't corrupt the conversation structure.
- Errors (bad key, no internet, interrupted stream) are written into
  the file as `(error: …)` so you see them where you work.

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

## Free-model routing (OpenRouter + NVIDIA fallback chain)

Free models rotate and disappear without warning, so "always free" is
implemented as an ordered **fallback chain**, never a single model ID:

```ini
provider=free
openrouter_key=sk-or-...
nvidia_key=nvapi-...
auto_free=true        # optional, python only
```

For a faster direct-answer candidate route, pin models that support disabling
reasoning instead of using the random `openrouter/free` router:

```ini
route=openrouter:particle-ai/particle-1:free,openrouter:nvidia/nemotron-3.5-lightning:free,nvidia:nvidia/nemotron-3.5-lightning-30b-a3b
openrouter_key=sk-or-key-1
openrouter_keys=sk-or-key-2,sk-or-key-3
nvidia_key=nvapi-...
reasoning=off
```

`reasoning=off` maps to OpenRouter's `reasoning.effort=none` and NVIDIA NIM's
`chat_template_kwargs.enable_thinking=false`. It is opt-in; omit it for the
original behavior. Test the route with your own keys: free availability,
rate limits, and response speed change. See [SETUP.md](SETUP.md) for the
exFAT pendrive and Windows/Linux start commands.

`provider=free` uses a built-in chain: OpenRouter's `openrouter/free`
router first (OpenRouter itself picks a working free model), then
specific `:free` models, then NVIDIA models (separate infra/quota).
Or roll your own with `route=openrouter:openrouter/free, nvidia:meta/llama-3.3-70b-instruct, demo`.
Per-provider keys: `<provider>_key=` in config or the usual env vars;
entries without a usable key are skipped with a warning, unknown
providers and duplicates are handled the same way. A single shared
`api_key=` is only honoured for single-entry routes, so a key is
never sent to the wrong provider.

**Multiple accounts per provider:** `<provider>_key=` is account 1;
add `<provider>_keys=k2,k3` (or the `<PROVIDER>_API_KEYS` env var) for
accounts 2, 3, … Each route entry is tried against account 1, then 2,
then 3. When account 1 hits its cap (HTTP 429), a dead key (401/403) or a
negative balance (402), the next account takes over automatically, and that
account's remaining entries are skipped instead of burning more attempts.
Errors label the account (`OpenRouter account 2 (…)`). Works for every
provider (`nvidia_keys=`, `openai_keys=`, …) and in plain single-provider
mode too (`provider=openrouter` + `openrouter_keys=…`, no `route=` needed).
OpenRouter's current limits documentation says additional accounts/API keys
do **not** increase its global rate limits; these keys are fallback accounts,
not a quota multiplier.

**Fallback policy (worst-case first):**
- Failure *before* any output — model removed (404), rate-limited
  (429), bad key (401/403), timeout, connection dead, **empty
  response** — silently tries the next entry. Downstream provably
  never sees the failed attempt (whitespace-only output is held back).
- **Account/provider circuit breaker:** an account-level failure
  (401/402/403/429) skips that account's remaining entries at once; an
  unreachable provider host (DNS/connection/TLS) skips its remaining
  entries. A 404 (model gone) or a timeout does *not* trip it — those
  are per-entry problems, so other accounts/models still get tried.
- Failure *after* real content streamed (network dies mid-answer) —
  no retry (that would corrupt the partial answer); you get the
  partial text plus a `(error: …)` note.
- Every entry down → one aggregated error listing each attempt.
- Per-attempt timeout is 60s in route mode (`timeout=` in config
  overrides), so a hanging endpoint can't stall the chain for long.

**Worth knowing:** OpenRouter free limits are 20/min and **50/day**
below $10 lifetime credits (1,000/day at $10+, with the higher tier starting
at $9 to absorb rounding/top-up fees) — and *failed attempts count* toward
the daily cap. Additional accounts/API keys do not increase these global
limits. `auto_free=true` discovers today's `:free` chat models from
OpenRouter's public `/models` API (cached 24h in
`.free-models-cache.json` beside `config.txt`; stale cache is served
during outages, static chain if discovery fails entirely). The
PowerShell fallback implements `route=`/`provider=free` with the same
static chain but no auto-discovery. Append `,demo` to any route for
an offline last resort instead of an error.

## Settings (VSCode, Mode A)

- `pendriveAI.askOnSave` — auto-answer on save (default `true`)
- `pendriveAI.configPath` — override config location (e.g. drive letter changed)
- `pendriveAI.pythonPath` — force a Python 3 binary
- `pendriveAI.usePowerShellFallback` — Windows: use `chat.ps1` if Python missing
- `pendriveAI.requestTimeout` — backend inactivity timeout in seconds (default `600`); a hung request is terminated and reported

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
| PyCharm watcher doesn't fire | Restart PyCharm after installing; check Settings → Tools → File Watchers shows "Pendrive AI Ask" enabled, scope = Project Files; save with Ctrl+S (fires on save, not per keystroke). If you re-ran the installer while PyCharm was open, close PyCharm and re-run it. |
| PyCharm external tools missing | Right-click editor → External Tools submenu; or Tools menu. Manual fallback values are in `pycharm/external-tools.xml` ('__' tokens → your pendrive `chat.py`). |
| Don't edit while streaming | The answer is being inserted live; typing in the same spot fights it. Errors get written into the file as `(error: …)`. |

## Files

| File | What it is |
|---|---|
| `chat.py` | The brain. Stdlib-only Python 3. CLI (Mode B) + `--pipe` protocol (Mode A) + `demo`. |
| `chat.ps1` | Windows no-Python fallback (CLI + `--pipe`). |
| `vscode-extension/` | The VSCode extension (plain JS, zero dependencies) + `test-extension.js` headless harness. |
| `pycharm/` | PyCharm integration templates: global/project/watcher-export File Watcher XML + External Tools XML (installer substitutes pendrive paths and merges). |
| `pendrive-ai-chat.vsix` | Prebuilt extension package (`python3 build-vsix.py` to rebuild). |
| `install.bat` / `install.ps1` / `install.sh` | One-time installers (extension copy + pendrive pointer + Zed global tasks). |
| `build-vsix.py` | Builds the `.vsix` — official `@vscode/vsce` when available, stdlib-zip fallback otherwise. |
| `chat.txt` | Example conversation — start here. |
| `config.example.txt` | Copy → `config.txt`, paste your key. |
| `start.sh` / `start.bat` | Terminal launchers that find Python 3 (also used by Zed global tasks). |
| `.vscode/tasks.json`, `.zed/tasks.json` | Mode B workspace tasks. |
| `test_chat.py` | `python3 -m unittest` — parser, config, payloads, pipe protocol, mocked streaming. |

## Tests

```sh
python3 -m unittest -v
```

The stdlib unittest suite runs without network access: Q/A parsing (incl.
`# Q:`/`// Q:` comment markers), history building, per-provider payloads,
config/env resolution (including BOM/legacy encodings), end-to-end
demo mode, comment-aware appends (answers in `.py` files stay valid Python),
free-route parsing/resolution, OpenRouter free-model discovery + caching,
routed-stream fallback semantics (pre-token retry, empty fall-through,
mid-stream propagation, all-fail aggregation, multi-account key
expansion and the account circuit breaker, zero-install watcher
roots/filtering and its save→answer loop, watcher single-instance
lock + log rotation, CP1252/UTF-16 handling, numeric-config hardening,
stream content coercion, CR/LF handling, HTML comment safety, and VSIX pruning),
the `--pipe` JSON protocol + code-fence stripping, `--if-pending` watcher
mode, and both SSE streaming parsers against a mocked HTTP layer.

The cross-platform checks run from Linux; Windows/VSCode/PyCharm/PowerShell
itself is not available in the dev sandbox, so the Windows fallback still
needs a first-run smoke test:
- **Extension**: `node vscode-extension/test-extension.js` runs the *real*
  `extension.js` against a fake VSCode host (documents/edits/save events)
  while it spawns the real `chat.py --pipe` — 18 scenarios covering ask,
  on-save, selection, completion, HTML, encoding, timeout, and failure recovery.
- **`.vsix`**: built and validated with the official `@vscode/vsce`
  packager (`python3 build-vsix.py`, stdlib-zip fallback).
- **Installers**: `install.sh` run end-to-end in a sandboxed HOME (VSCode
  pointer, Zed merge, PyCharm watcher/tools merge preserving pre-existing
  entries, idempotent re-runs, paths with spaces). `install.ps1` uses the
  same templates/merge semantics, is written for Windows PowerShell 5.1
  (no PS7-only syntax), and passes a structural balance/compat check.
- **PyCharm XML**: template schemas verified against JetBrains docs and
  community config examples; generated files validated as well-formed XML.

Still worth a first-run smoke test on your Windows machine (VSCode reload +
one Ctrl+S; PyCharm restart + one Ctrl+S) — that's the one environment
money can't fake from here.

## Fun upgrades next

- A **portable VSCode** build on the pendrive (`code --extensions-dir …`)
  for truly zero-trace machines.
- Inline ghost-text completion (that's a language-server fight — skip; the
  `# AI:` comment flow above gets you 80% there).
- Multiple config profiles (`config-work.txt`, …) via `--config`.
- Voice dictation into the `Q:` line, then Ctrl+S.
