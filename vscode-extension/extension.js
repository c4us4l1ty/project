"use strict";
/*
 * Pendrive AI Chat -- VSCode extension.
 *
 * The "brain" (chat.py / chat.ps1 + config.txt with your API key) stays
 * on the pendrive. This extension is just the hands: it spawns the
 * pendrive script in --pipe mode, streams the answer into the active
 * document, and (optionally) does it automatically when you save a
 * file that contains an unanswered "Q:" line. Works on ANY file
 * anywhere on disk: chat.md, notes.txt, or code files using
 * "# Q:" / "// Q:" comment markers, plus a code-completion command.
 */

const vscode = require("vscode");
const { spawn } = require("child_process");
const { StringDecoder } = require("string_decoder");
const fs = require("fs");
const path = require("path");

// Document languageId -> line-comment token (for formatting answers
// inside code files so the file stays syntactically valid).
const COMMENT_TOKENS = {
  python: "#", shellscript: "#", powershell: "#", ruby: "#", perl: "#",
  r: "#", yaml: "#", makefile: "#",
  javascript: "//", typescript: "//", javascriptreact: "//",
  typescriptreact: "//", java: "//", c: "//", cpp: "//", csharp: "//",
  go: "//", rust: "//", php: "//", swift: "//", kotlin: "//", scala: "//",
  dart: "//", groovy: "//",
  sql: "--", lua: "--", haskell: "--", elm: "--",
  html: "<!--", xml: "<!--",
};

// Mirror of chat.py's MARKER_RE (keep the two in sync).
const MARKER_RE = /^\s*(#|\/\/|--|<!--)?\s*(Q|Question|You|User|A|Answer|Assistant)\s*:\s?(.*)$/i;
const AI_COMMENT_RE = /^\s*(?:#|\/\/|--)\s*AI:\s*(.+)$/i;

const inflight = new Set(); // uri strings currently being answered

// ---------------------------------------------------------------------
// minimal Q:/A: parser (only needs: is there a pending question, and
// what comment prefix did it use?)
// ---------------------------------------------------------------------
function parseTurns(text) {
  const turns = [];
  let current = null;
  for (const line of text.split(/\r?\n/)) {
    const m = MARKER_RE.exec(line);
    if (m) {
      const marker = m[2].toLowerCase();
      const role = ["q", "question", "you", "user"].includes(marker) ? "user" : "assistant";
      current = { role, prefix: m[1] ? m[1] + " " : "", lines: [m[3]] };
      turns.push(current);
    } else if (current) {
      current.lines.push(line);
    }
  }
  return turns
    .map((t) => ({ role: t.role, prefix: t.prefix, text: t.lines.join("\n").trim() }))
    .filter((t) => t.text);
}

function pendingTurn(text) {
  const turns = parseTurns(text);
  const last = turns[turns.length - 1];
  return last && last.role === "user" ? last : null;
}

function prefixForLanguage(languageId) {
  const token = COMMENT_TOKENS[languageId];
  return token ? token + " " : "";
}

function separatorFor(text, eol) {
  if (!text) return "";
  if (text.endsWith(eol + eol)) return "";
  if (text.endsWith(eol)) return eol;
  return eol + eol;
}

function formatAnswer(answer, prefix) {
  if (!prefix) return answer;
  return answer.split("\n").join("\n" + prefix);
}

// ---------------------------------------------------------------------
// backend resolution: pendrive pointer file + bundled fallbacks
// ---------------------------------------------------------------------
function loadPointer() {
  try {
    return JSON.parse(fs.readFileSync(path.join(__dirname, "pendrive-ai.json"), "utf8"));
  } catch {
    return {};
  }
}

// ---------------------------------------------------------------------
// Pendrive auto-discovery: the pointer file stores the drive letter from
// install time, which changes whenever the stick moves to another PC or
// port. When the pointer (or setting) no longer resolves, scan drives /
// mount points for a folder containing chat.py + config.txt (the keys
// always travel with the program on the stick) -- no reinstall and no
// manual "Set Config" needed per plug-in. Result is cached per session
// and re-checked for existence on every use.
// ---------------------------------------------------------------------
let discoveredDir = null;

function discoveryRoots() {
  const custom = process.env.PENDRIVE_AI_DISCOVERY_ROOTS;
  if (custom) return custom.split(path.delimiter).filter(Boolean);
  if (process.platform === "win32") {
    const roots = [];
    for (let c = 67; c <= 90; c++) roots.push(String.fromCharCode(c) + ":\\");
    return roots;
  }
  const user = process.env.USER || process.env.LOGNAME || "";
  return ["/mnt", "/media/" + user, "/run/media/" + user, "/Volumes"].filter(
    (r) => r.length > 1
  );
}

function isPendriveDir(dir) {
  try {
    return (
      fs.existsSync(path.join(dir, "chat.py")) &&
      fs.existsSync(path.join(dir, "config.txt"))
    );
  } catch {
    return false;
  }
}

function discoverPendriveDir() {
  if (discoveredDir && isPendriveDir(discoveredDir)) return discoveredDir;
  discoveredDir = null;
  for (const root of discoveryRoots()) {
    let entries = [];
    try {
      if (!fs.existsSync(root)) continue;
      if (isPendriveDir(root)) return (discoveredDir = root);
      entries = fs.readdirSync(root, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const e of entries) {
      if (!e.isDirectory()) continue;
      const cand = path.join(root, e.name);
      if (isPendriveDir(cand)) return (discoveredDir = cand);
      let subs = [];
      try {
        subs = fs.readdirSync(cand, { withFileTypes: true });
      } catch {
        continue;
      }
      for (const s of subs) {
        if (!s.isDirectory()) continue;
        const cand2 = path.join(cand, s.name);
        if (isPendriveDir(cand2)) return (discoveredDir = cand2);
      }
    }
  }
  return null;
}

function resolveConfigPath() {
  const setting = vscode.workspace.getConfiguration("pendriveAI").get("configPath", "");
  if (setting && fs.existsSync(setting)) return setting;
  const pointed = loadPointer().config || "";
  if (pointed && fs.existsSync(pointed)) return pointed;
  const disc = discoverPendriveDir();
  if (disc) return path.join(disc, "config.txt");
  return setting || pointed || "";
}

function firstExisting(candidates) {
  for (const c of candidates) {
    if (c && fs.existsSync(c)) return c;
  }
  return candidates.find(Boolean) || "";
}

function resolveScript() {
  const p = loadPointer();
  if (p.chatScript && fs.existsSync(p.chatScript)) return p.chatScript;
  const disc = discoverPendriveDir();
  if (disc) return path.join(disc, "chat.py");
  return firstExisting([path.join(__dirname, "chat.py")]);
}

function resolvePs1() {
  const p = loadPointer();
  if (p.powershellScript && fs.existsSync(p.powershellScript)) return p.powershellScript;
  const disc = discoverPendriveDir();
  if (disc) return path.join(disc, "chat.ps1");
  return firstExisting([path.join(__dirname, "chat.ps1")]);
}

function pythonCandidates() {
  const cfg = vscode.workspace.getConfiguration("pendriveAI");
  const list = [];
  const custom = cfg.get("pythonPath", "");
  if (custom) list.push({ cmd: custom, args: [] });
  if (process.platform === "win32") {
    list.push(
      { cmd: "py", args: ["-3"] },
      { cmd: "python", args: [] },
      { cmd: "python3", args: [] }
    );
  } else {
    list.push({ cmd: "python3", args: [] }, { cmd: "python", args: [] });
  }
  return list;
}

function backends() {
  const list = [];
  const script = resolveScript();
  if (script) {
    for (const py of pythonCandidates()) {
      const prefixArgs = py.args;
      list.push({
        cmd: py.cmd,
        argsFor(configPath) {
          const args = [...prefixArgs, script, "--pipe"];
          if (configPath) args.push("--config", configPath);
          return args;
        },
      });
    }
  }
  const cfg = vscode.workspace.getConfiguration("pendriveAI");
  if (process.platform === "win32" && cfg.get("usePowerShellFallback", true)) {
    const ps1 = resolvePs1();
    if (ps1) {
      list.push({
        cmd: "powershell",
        argsFor(configPath) {
          const args = ["-ExecutionPolicy", "Bypass", "-File", ps1, "-Pipe"];
          if (configPath) args.push("-Config", configPath);
          return args;
        },
      });
    }
  }
  return list;
}

// ---------------------------------------------------------------------
// run the pendrive script in --pipe mode, streaming deltas to onDelta
// ---------------------------------------------------------------------
function runRequest(request, onDelta) {
  const configPath = resolveConfigPath();
  const attempts = backends();
  if (!attempts.length) {
    return Promise.reject(
      new Error(
        "Could not find chat.py / chat.ps1 (neither on the pendrive pointer nor bundled). " +
          "Re-run install.bat / install.sh from the pendrive, or run 'Pendrive AI: Set Config File'."
      )
    );
  }
  const tryAttempt = (i, lastErr) => {
    if (i >= attempts.length) {
      return Promise.reject(
        lastErr && lastErr.message
          ? lastErr
          : new Error("No Python 3 found (py / python3 / python) and no working PowerShell fallback.")
      );
    }
    return runOne(attempts[i], configPath, request, onDelta).catch((err) => {
      if (err && err.retryable && !err.emitted) return tryAttempt(i + 1, err);
      throw err;
    });
  };
  return tryAttempt(0, null);
}

function runOne(backend, configPath, request, onDelta) {
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawn(backend.cmd, backend.argsFor(configPath), { windowsHide: true });
    } catch (e) {
      e.retryable = true;
      reject(e);
      return;
    }
    let emitted = false;
    let sawError = null;
    let buffer = "";
    const decoder = new StringDecoder("utf8"); // chunk splits can cut multi-byte chars
    let stderr = "";
    let chain = Promise.resolve();

    const handleLine = (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      let ev;
      try {
        ev = JSON.parse(trimmed);
      } catch {
        return;
      }
      if (ev.type === "delta") {
        emitted = true;
        const t = ev.text || "";
        chain = chain.then(() => onDelta(t));
      } else if (ev.type === "error") {
        sawError = new Error(ev.message || "pendrive script error");
        sawError.emitted = emitted;
      }
    };

    child.on("error", (err) => {
      err.retryable = true;
      err.emitted = emitted;
      reject(err);
    });
    child.stdout.on("data", (chunk) => {
      buffer += decoder.write(chunk);
      let idx;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        handleLine(buffer.slice(0, idx));
        buffer = buffer.slice(idx + 1);
      }
    });
    child.stderr.on("data", (chunk) => {
      if (stderr.length < 8192) {
        stderr += chunk.toString("utf8").slice(0, 8192 - stderr.length);
      }
    });
    child.on("close", async (code) => {
      buffer += decoder.end();
      if (buffer.trim()) handleLine(buffer);
      await chain.catch(() => {});
      if (sawError) {
        reject(sawError);
      } else if (code === 0) {
        resolve();
      } else if (emitted) {
        // Partial answer arrived, then the stream died: surface an error
        // (streamReplaceRange appends it to the partial text) instead of
        // silently treating the truncated answer as complete.
        const err = new Error(
          `stream interrupted (exit code ${code})` + (stderr.trim() ? ": " + stderr.trim().slice(0, 200) : "")
        );
        err.emitted = true;
        reject(err);
      } else if (/can't open file|No such file|not found/i.test(stderr)) {
        const err = new Error(
          "Pendrive script not found at the installed path. Is the pendrive inserted " +
            "(same drive letter as when you ran the installer)? If it moved, re-run " +
            "install.bat / install.sh from the pendrive. Details: " + stderr.trim()
        );
        err.emitted = false;
        reject(err);
      } else {
        const err = new Error(stderr.trim() || `pendrive script exited with code ${code}`);
        err.retryable = true;
        err.emitted = emitted;
        reject(err);
      }
    });
    child.stdin.on("error", () => {});
    child.stdin.write(JSON.stringify(request));
    child.stdin.end();
  });
}

// ---------------------------------------------------------------------
// streaming into the editor: progressively replace a range
// ---------------------------------------------------------------------
async function streamReplaceRange(editor, range, formatFn, run) {
  let answer = "";
  let shown = "";
  let lastFlush = 0;
  let end = range.end;
  const start = range.start;

  async function flush(force) {
    const formatted = formatFn(answer);
    if (formatted === shown) return;
    const now = Date.now();
    if (!force && now - lastFlush < 80) return;
    lastFlush = now;
    const ok = await editor.edit(
      (eb) => eb.replace(new vscode.Range(start, end), formatted),
      { undoStopBefore: false, undoStopAfter: false }
    );
    if (ok) {
      shown = formatted;
      end = editor.document.positionAt(editor.document.offsetAt(start) + formatted.length);
    } else {
      throw new Error("editor edit failed (document changed or closed while streaming)");
    }
  }

  const onDelta = async (t) => {
    answer += t;
    await flush(false);
  };

  try {
    await run(onDelta);
    await flush(true);
  } catch (e) {
    answer = answer ? answer + `\n\n(error: ${e.message})` : `(error: ${e.message})`;
    await flush(true).catch(() => {});
    throw e;
  }
  return answer;
}

// ---------------------------------------------------------------------
// commands
// ---------------------------------------------------------------------
async function askInEditor(editor, question) {
  const doc = editor.document;
  const key = doc.uri.toString();
  if (inflight.has(key)) return false;
  const isTextMode = question !== undefined;
  const fullText = doc.getText();
  const pending = pendingTurn(fullText);
  if (!isTextMode && !pending) {
    vscode.window.showInformationMessage(
      "Pendrive AI: no unanswered 'Q:' in this file. Add one like 'Q: your question?' " +
        "(in code files: '# Q: your question?') and save."
    );
    return false;
  }
  const prefix = isTextMode ? prefixForLanguage(doc.languageId) : pending.prefix;
  const eol = doc.eol === vscode.EndOfLine.CRLF ? "\r\n" : "\n";
  let headInsert;
  if (isTextMode) {
    // A selected text containing lines like "A: ..." must not corrupt the
    // file's Q:/A: structure when inserted as a question (zero-width guard,
    // same technique as chat.py's neutralize_marker_lines).
    const safeQ = question
      .split("\n")
      .map((l) => (MARKER_RE.test(l) ? "\u200b" + l : l))
      .join("\n");
    headInsert = separatorFor(fullText, eol) + `${prefix}Q: ${safeQ}${eol}${eol}${prefix}A: `;
  } else {
    headInsert = separatorFor(fullText, eol) + `${prefix}A: `;
  }
  const eofPos = doc.positionAt(fullText.length);

  inflight.add(key);
  try {
    const insertOk = await editor.edit((eb) => eb.insert(eofPos, headInsert), {
      undoStopBefore: false,
      undoStopAfter: false,
    });
    if (!insertOk) throw new Error("could not edit the document (is it read-only?)");
    const regionStart = doc.positionAt(fullText.length + headInsert.length);
    const request = isTextMode
      ? { mode: "text", content: fullText, text: question }
      : { mode: "pending", content: fullText };
    await streamReplaceRange(editor, new vscode.Range(regionStart, regionStart),
      (a) => formatAnswer(a, prefix), (onDelta) => runRequest(request, onDelta));
    // leave the next-question scaffold
    const endPos = doc.positionAt(doc.offsetAt(regionStart) + doc.getText().slice(doc.offsetAt(regionStart)).length);
    await editor.edit((eb) => eb.insert(endPos, `${eol}${eol}${prefix}Q: `), {
      undoStopBefore: false,
      undoStopAfter: false,
    });
    return true;
  } catch (e) {
    vscode.window.showErrorMessage(`Pendrive AI: ${e.message}`);
    return false;
  } finally {
    inflight.delete(key);
  }
}

async function askSelectionInEditor(editor) {
  const question = editor.document.getText(editor.selection).trim();
  if (!question) {
    vscode.window.showInformationMessage(
      "Pendrive AI: select some text first, then run 'Ask About Selected Text'."
    );
    return;
  }
  await askInEditor(editor, question);
}

function findAIInstruction(editor) {
  const doc = editor.document;
  const fromLine = editor.selection.start.line;
  for (let line = fromLine; line >= Math.max(0, fromLine - 6); line--) {
    const m = AI_COMMENT_RE.exec(doc.lineAt(line).text);
    if (m) return m[1].trim();
  }
  return null;
}

async function completeInEditor(editor) {
  const doc = editor.document;
  const key = doc.uri.toString();
  if (inflight.has(key)) return;
  const fullText = doc.getText();
  const sel = editor.selection;
  const startOff = doc.offsetAt(sel.start);
  const endOff = doc.offsetAt(sel.end);
  const selText = fullText.slice(startOff, endOff);

  let instruction = findAIInstruction(editor);
  if (!instruction) {
    if (selText) {
      instruction = "Complete or rewrite the selected code according to its purpose. Output only code.";
    } else {
      const typed = await vscode.window.showInputBox({
        prompt: "Instruction for the AI (or write a '# AI: ...' comment above the location)",
        placeHolder: "e.g. sort the list by the second element",
      });
      if (!typed || !typed.trim()) return;
      instruction = typed.trim();
    }
  }

  const request = {
    mode: "complete",
    instruction,
    fileName: path.basename(doc.fileName || "untitled"),
    codeBefore: fullText.slice(0, startOff),
    selection: selText,
    codeAfter: fullText.slice(endOff),
  };
  inflight.add(key);
  try {
    await streamReplaceRange(editor, new vscode.Range(sel.start, sel.end),
      (a) => a, (onDelta) => runRequest(request, onDelta));
  } catch (e) {
    vscode.window.showErrorMessage(`Pendrive AI: ${e.message}`);
  } finally {
    inflight.delete(key);
  }
}

async function setConfig() {
  const picked = await vscode.window.showOpenDialog({
    canSelectFiles: true,
    canSelectFolders: false,
    title: "Choose config.txt (on your pendrive)",
    openLabel: "Use this config.txt",
    filters: { Config: ["txt"] },
  });
  if (!picked || !picked.length) return;
  const pointer = loadPointer();
  pointer.config = picked[0].fsPath;
  if (!pointer.chatScript && fs.existsSync(path.join(__dirname, "chat.py"))) {
    pointer.chatScript = path.join(__dirname, "chat.py");
  }
  if (!pointer.powershellScript && fs.existsSync(path.join(__dirname, "chat.ps1"))) {
    pointer.powershellScript = path.join(__dirname, "chat.ps1");
  }
  try {
    fs.writeFileSync(path.join(__dirname, "pendrive-ai.json"), JSON.stringify(pointer, null, 2));
    vscode.window.showInformationMessage(`Pendrive AI: config set to ${pointer.config}`);
  } catch (e) {
    vscode.window.showErrorMessage(`Pendrive AI: could not save pointer (${e.message})`);
  }
}

// ---------------------------------------------------------------------
function activate(context) {
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  status.text = "$(sparkle) AI Ask";
  status.command = "pendriveAI.ask";
  status.tooltip =
    "Pendrive AI: answer the pending Q: in this file. Or just save a file containing an unanswered Q: and it asks automatically.";
  context.subscriptions.push(status);
  status.show();

  const withEditor = (fn) => async () => {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
      vscode.window.showInformationMessage("Pendrive AI: open a text file first.");
      return;
    }
    await fn(editor);
  };

  context.subscriptions.push(
    vscode.commands.registerCommand("pendriveAI.ask", withEditor((ed) => askInEditor(ed))),
    vscode.commands.registerCommand("pendriveAI.askSelection", withEditor(askSelectionInEditor)),
    vscode.commands.registerCommand("pendriveAI.complete", withEditor(completeInEditor)),
    vscode.commands.registerCommand("pendriveAI.setConfig", setConfig)
  );

  // Type question -> Ctrl+S -> answer streams in. Guarded by:
  //  - setting pendriveAI.askOnSave
  //  - the saved file actually having a pending Q:
  //  - no stream already running for that document
  // (autosave-afterDelay is safe too: once answered there is no pending Q:)
  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(async (doc) => {
      const cfg = vscode.workspace.getConfiguration("pendriveAI");
      if (!cfg.get("askOnSave", true)) return;
      if (doc.uri.scheme !== "file") return;
      if (inflight.has(doc.uri.toString())) return;
      // Ask in whichever visible editor shows this document (it may not be
      // the active one, e.g. after auto-save on focus change).
      const visible = vscode.window.visibleTextEditors || [];
      const editor =
        visible.find((e) => e.document === doc) ||
        (vscode.window.activeTextEditor && vscode.window.activeTextEditor.document === doc
          ? vscode.window.activeTextEditor
          : null);
      if (!editor) return;
      if (!pendingTurn(doc.getText())) return;
      await askInEditor(editor);
    })
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
