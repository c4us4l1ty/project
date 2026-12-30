# Example user workflow — pendrive AI Chat 🇳🇵

> **How to read this:** everything below was actually run in a sandbox just now.
> The sandbox has no internet and no real API keys, so answers came from the
> built-in **demo provider** (marked `[demo mode …]`) — on your computer, with
> your keys, those same steps produce real answers from
> OpenRouter/NVIDIA. The "account 1 hits its cap" scene is a simulation
> (labeled as such) because we can't burn a real account's quota here.

---

## Meet Bob 🧑‍🎓 — one day, the final version

**The one-time setup (done once, weeks ago, 30 seconds).** On his school PC
and his home laptop, Bob double-clicked `install-autostart.bat` — once each.
That was it. A tiny helper now waits in each PC's Startup folder, and the
watcher runs **quietly in the background: no window, no taskbar button, no
popups** (it logs to `.watch.log` on the stick; `stop-watch.bat` stops it).

**9:47 AM, school computer lab.** Bob sits down, logs in, plugs in his
pendrive. *Nothing happens* — no window, no click, no setup. Within seconds
the waiting helper has found the stick (any drive letter) and started the
quiet watcher. Bob feels nothing. His homework file `homework.py` is on the
Desktop — *not* on the pendrive. The pendrive only holds the program and his
secret keys; his files stay on the computer.

Bob needs a prime-number function. In `homework.py` he types one comment
line and presses **Ctrl+S**:

```python
# Q: write a function that checks if a number is prime
```

A few seconds later, comments appear under his question:

```python
# A: def is_prime(n):
#      if n < 2: return False
#      for i in range(2, int(n ** 0.5) + 1):
#          if n % i == 0: return False
#      return True
```

Bob copies the function into his program, runs it — ✅ it works. The file
was valid Python the whole time, because the answer arrived as comments.
(He's in VSCode today; yesterday in this same spot he used Notepad. The
watcher only looks at files on disk, so the editor truly doesn't matter.)

**Later, English class.** Bob opens `diary.txt` on the Desktop, types
`Q: summarize this paragraph in 2 lines`, saves. The summary appears as
`A:` right below. Easy.

**Afternoon.** Bob has asked a lot today — his first OpenRouter account hit
its free limit of 50 questions/day. Bob notices *nothing*: no error, no
settings change, no window. Behind the scenes account 2 answered, account 3
and NVIDIA wait behind it as backups. His day just continues.

**Evening, at home.** Same pendrive, Bob's own laptop, PyCharm this time —
its one-time setup was done long ago too. Same files, same `# Q:` line,
**Ctrl+S** — same answer in the file, still no window anywhere. Bob
double-clicks `stop-watch.bat` (the watcher stops itself politely — or he
leaves it; it exits at logout anyway), unplugs the pendrive and sleeps. 😴

One pendrive · any computer · any editor · questions inside the files ·
**plug in and forget it's there.**

---

## Step 0 — one-time setup (5 minutes, on your own computer)

Copy the project folder to your pendrive. Inside it, create `config.txt`:

```ini
provider=free
openrouter_key=KEY_FROM_OPENROUTER_ACCOUNT_1
openrouter_keys=KEY_FROM_ACCOUNT_2,KEY_FROM_ACCOUNT_3
nvidia_key=nvapi-...
```

*(In this sandbox demo I used a `route=` version of the same thing with a
`demo` entry at the end, so the offline fake could catch the fall-through.)*

Run `install.bat` once (double-click) — it points VSCode/Zed/PyCharm at the
pendrive copies, user-level only, no admin needed.

---

## Scene 1 — asking a question in VSCode (file on C: drive, NOT on pendrive)

**You do this:**
1. Plug in the pendrive. Open VSCode normally.
2. Create a folder anywhere, e.g. `C:\school\`, and a file `notes.txt` in it.
3. Type your question and press **Ctrl+S**:

```
Q: What is the capital of Nepal? Give one fun fact about it.
```

VSCode automatically sends the saved file to the pendrive's `chat.py`, and the
answer is appended **in the same file**. Real output from the sandbox run
(simulating exactly that file, in a folder outside the pendrive):

```
Answered in .../school-videos/notes.txt via Demo (offline) (demo) (route of 8, first success)
```

`notes.txt` afterwards:

```
Q: What is the capital of Nepal? Give one fun fact about it.

A: [demo mode - no API was called]
You asked: What is the capital of Nepal? Give one fun fact about it.
…(demo explanation)…
Q:
```

Notice the fresh `Q:` at the bottom — ready for your next question. Just type
and save again. 🔁

---

## Scene 2 — asking inside a Python program

**You do this:** open any `.py` file anywhere, write a comment question with
`# Q:`, save. The answer comes back as comments, so **your program never
breaks**:

```python
print("ready to learn")

# Q: write a function that checks if a number is prime
```

After saving:

```python
print("ready to learn")

# Q: write a function that checks if a number is prime

# A: [demo mode - no API was called]
# You asked: write a function that checks if a number is prime
# …(demo explanation)…

# Q:
```

Proof it still runs (checked in the sandbox):

```
$ python3 -m py_compile checker.py && python3 checker.py
YES - valid Python, runs fine
ready to learn
```

Select some code in VSCode and run **Pendrive AI: Complete Code** and you get
just the completed code inserted (no markdown fences, no explanations) — the
extension talks to `chat.py --pipe`, streaming it like:

```
{"type": "delta", "text": "[demo mo"}
{"type": "delta", "text": "de"}
… (demo text here; a real free model would send code)
```

---

## Scene 3 — your 3 OpenRouter accounts take turns automatically ⭐

OpenRouter's free cap is **50 requests/day per account** — and failed attempts
count. With three accounts you get ~150/day before NVIDIA is even touched.

Simulation of account 1 hitting its cap mid-day:

```
ANSWER: Hello from OpenRouter account 2 (openrouter/free) - this is your answer.
ATTEMPTS IN ORDER:
  -> OpenRouter account 1 (openrouter/free)      ← HTTP 429: daily cap reached
  -> OpenRouter account 2 (openrouter/free)      ← answered!
WINNER: OpenRouter account 2 (openrouter/free)
```

You typed nothing extra, changed no settings. Account 1's remaining attempts
were skipped instantly (circuit breaker), account 2 answered, and if all
three OpenRouter accounts *and* NVIDIA are down you get one clear error
listing every attempt — in the editor panel and written into your file.

---

## Scene 4 — same thing in PyCharm (Windows, no admin) and Zed

- **PyCharm:** `install.bat` registers a File Watcher / External Tool
  (user-level config in `%APPDATA%\JetBrains\…`). Type `# Q: …` in any
  project file, press Ctrl+S — answer appears in the file, same as Scene 2.
- **Zed:** global task installed. Open the file, run the task
  (it uses `$ZED_FILE`), answer appended in place.

The file, the question format, and the config are identical everywhere —
only the "save button" differs.

---

## How it works under the hood (the not-too-technical version) 🔧

```
Bob's file ──save──▶ Editor helper ──▶ chat.py (on pendrive)
                                          │  reads file, finds the
                                          │  unanswered Q:, packs the
                                          │  conversation into a message
                                          ▼
                              OpenRouter account 1 ──429 cap──▶ account 2
                                          │                        │
                                          └──── answer streams ◀───┘
                                          ▼
                              words written into Bob's file
```

1. **Bob presses Ctrl+S.** The editor helper (VSCode extension / PyCharm
   watcher / Zed task) notices "file saved" and quietly runs the pendrive's
   `chat.py` on that file. Different editors, same helper idea.
2. **`chat.py` reads the file** and scans for lines starting with `Q:` /
   `A:` (or `# Q:` in code). It takes the *last* question that has no answer
   yet, plus the earlier questions/answers as memory — so follow-up
   questions ("now make it faster") make sense.
3. **It packs everything into one JSON message** — a system instruction
   ("you are a helpful assistant inside a text file"), the conversation, and
   sends it over the internet to the model's address, e.g.
   `POST https://openrouter.ai/api/v1/chat/completions`, with
   `Authorization: Bearer <account-1 key>`.
4. **The answer streams back word by word** (like someone typing live).
   `chat.py` writes each piece into Bob's file as it arrives — as `#`
   comments in code files, plain text in `.txt`.
5. **If that account/model fails before any words arrive** (daily cap 429,
   model removed 404, network down), it silently tries the next account,
   then the next model, then NVIDIA. Bob only ever sees words or one
   honest error listing what was tried.
6. **No internet company in between:** Bob's computer talks *directly* to
   OpenRouter/NVIDIA. The pendrive is just the program + Bob's keys
   (`config.txt`, plaintext — hence: free keys only, and don't lose it).

That's the whole trick: *save → find "Q:" → ask the internet → stream the
answer back into the same file.*

---

## Scene 5 — Bob tries ZERO installation 🚫💿

Different school PC. Bob refuses to install anything — no extension, nothing.

1. He plugs in the pendrive and **double-clicks `watch.bat`** — one click,
   the minimum possible (Windows blocks USB sticks from auto-running
   programs; that's a security rule, even "stealth" installers can't
   legitimately bypass it).
2. A small window opens: *"Pendrive AI watcher running…"* — the watcher
   lives **on the pendrive**, watching his Desktop folders.
3. Bob creates `Desktop\school\homework\notes.txt` **in Notepad** (not even
   VSCode!), types `Q: what is photosynthesis in one line?`, saves.
4. Seconds later the answer is inside the file. The pendrive "caught" the
   file he created — because the watcher polls the folders, sees the saved
   file changed, checks "does it contain an unanswered Q:?", and answers it
   in place. Editor-agnostic: VSCode, PyCharm, Zed, Notepad — doesn't matter.
5. Bob closes the little window. Plugs out. **Zero installation happened.**

**Bob got even lazier.** He ran `install-autostart.bat` **once** on that
PC. Now a tiny helper is already waiting from login; the moment Bob plugs
in the pendrive it finds it (any drive letter) and starts the watcher in
**quiet background mode — no window at all** (it logs to `.watch.log` on
the stick; `stop-watch.bat` stops it). Plug in → type → save → answer.
No double-click, ever, on that PC. Undo = `install-autostart.bat -Remove`
(or delete one shortcut).
Windows still won't let a *brand-new* PC auto-run the stick on first
plug-in — that one-time setup is the minimum any program can do.

That's the trade: the VSCode extension gives extra buttons (code
completion, ask-about-selection); the watcher gives *nothing to install,
ever*, anywhere.

---

## Cheat sheet

| You do | What happens |
|---|---|
| Type `Q: …` in any `.txt`/`.md` file, save | `A: …` appended in same file |
| Type `# Q: …` in `.py` (or `// Q:` in JS/Java…) | Answer as comments — code stays valid |
| Select code → *Complete Code* (VSCode) | Only completed code inserted |
| Account 1 hits daily cap (429) | Account 2 → 3 → NVIDIA, automatically |
| A free model disappears (404) | Next model/account, you see nothing |
| Everything down | One error listing all attempts, in file + panel |
| Offline entirely | PowerShell fallback `chat.ps1` still works (no Python needed) |
