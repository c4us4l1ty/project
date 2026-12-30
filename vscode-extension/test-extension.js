"use strict";
/*
 * Headless test harness for extension.js -- no VSCode required.
 *
 * A tiny fake `vscode` host module (documents, editors, edits, commands,
 * onDidSaveTextDocument) replaces the real editor, while the extension
 * itself runs for real: it spawns the repo's chat.py in --pipe mode
 * (demo provider via a temp config), streams deltas, and applies edits
 * to the fake documents exactly as it would in VSCode.
 *
 * Run:  node test-extension.js     (exit code 0 = all scenarios pass)
 * Requires: python3 on PATH (the extension auto-detects it).
 */

const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const Module = require("module");

// ---------------------------------------------------------------- fake vscode
class Position {
  constructor(line, character) {
    this.line = line;
    this.character = character;
  }
}
class Range {
  constructor(start, end) {
    if (start instanceof Position) {
      this.start = start;
      this.end = end;
    } else {
      this.start = new Position(start, end);
      this.end = new Position(arguments[2], arguments[3]);
    }
  }
}

class FakeDocument {
  constructor(text, { languageId = "plaintext", fileName = "untitled.txt" } = {}) {
    this._text = text;
    this.languageId = languageId;
    this.fileName = fileName;
    this.uri = { scheme: "file", fsPath: fileName, toString: () => "file://" + fileName };
    this.eol = 1; // EndOfLine.LF
  }
  getText(range) {
    if (!range) return this._text;
    return this._text.slice(this.offsetAt(range.start), this.offsetAt(range.end));
  }
  _lines() {
    return this._text.split("\n");
  }
  offsetAt(pos) {
    const lines = this._lines();
    let off = 0;
    for (let i = 0; i < Math.min(pos.line, lines.length - 1); i++) off += lines[i].length + 1;
    if (pos.line < lines.length) off += Math.min(pos.character, lines[pos.line].length);
    return off;
  }
  positionAt(offset) {
    let remaining = Math.max(0, offset);
    const lines = this._lines();
    for (let i = 0; i < lines.length; i++) {
      if (remaining <= lines[i].length) return new Position(i, remaining);
      remaining -= lines[i].length + 1;
    }
    const last = lines.length - 1;
    return new Position(last, lines[last].length);
  }
  lineAt(line) {
    const text = this._lines()[line] || "";
    return { text, lineNumber: line, range: new Range(new Position(line, 0), new Position(line, text.length)) };
  }
}

class FakeEditor {
  constructor(document) {
    this.document = document;
    this.selection = new Range(new Position(0, 0), new Position(0, 0));
  }
  edit(builderFn) {
    const ops = [];
    builderFn({
      insert: (pos, text) => ops.push({ type: "insert", pos, text }),
      replace: (range, text) => ops.push({ type: "replace", range, text }),
      delete: (range) => ops.push({ type: "replace", range, text: "" }),
    });
    const doc = this.document;
    for (const op of ops) {
      if (op.type === "insert") {
        const at = doc.offsetAt(op.pos);
        doc._text = doc._text.slice(0, at) + op.text + doc._text.slice(at);
      } else {
        const s = doc.offsetAt(op.range.start);
        const e = doc.offsetAt(op.range.end);
        doc._text = doc._text.slice(0, s) + op.text + doc._text.slice(e);
      }
    }
    return Promise.resolve(true);
  }
}

const settings = {};
const infos = [];
const errors = [];
const cmds = {};
let saveHandler = null;
let inputBoxCalls = 0;

const fakeVscode = {
  Position,
  Range,
  EndOfLine: { LF: 1, CRLF: 2 },
  StatusBarAlignment: { Right: 2 },
  workspace: {
    getConfiguration: () => ({
      get: (key, def) => (key in settings ? settings[key] : def),
    }),
    onDidSaveTextDocument: (cb) => {
      saveHandler = cb;
      return { dispose() {} };
    },
  },
  window: {
    activeTextEditor: null,
    visibleTextEditors: [],
    createStatusBarItem: () => ({ show() {}, dispose() {} }),
    showInformationMessage: (msg) => infos.push(String(msg)),
    showErrorMessage: (msg) => errors.push(String(msg)),
    showInputBox: async () => {
      inputBoxCalls++;
      return "typed instruction";
    },
    showOpenDialog: async () => [],
  },
  commands: {
    registerCommand: (name, fn) => {
      cmds[name] = fn;
      return { dispose() {} };
    },
  },
};

const originalLoad = Module._load;
Module._load = function (request, ...args) {
  if (request === "vscode") return fakeVscode;
  return originalLoad.call(this, request, ...args);
};

// ---------------------------------------------------------------- pointer setup
const repoRoot = path.join(__dirname, "..");
const extDir = __dirname;
const pointerPath = path.join(extDir, "pendrive-ai.json");
const hadPointerBefore = fs.existsSync(pointerPath);
const priorPointer = hadPointerBefore ? fs.readFileSync(pointerPath, "utf8") : null;

const tmpDemo = fs.mkdtempSync(path.join(os.tmpdir(), "pendrive-ai-test-"));
const demoConfig = path.join(tmpDemo, "config.txt");
fs.writeFileSync(demoConfig, "provider=demo\n");
fs.writeFileSync(
  pointerPath,
  JSON.stringify({
    chatScript: path.join(repoRoot, "chat.py"),
    config: demoConfig,
    powershellScript: path.join(repoRoot, "chat.ps1"),
  })
);
function restorePointer() {
  try {
    if (hadPointerBefore) fs.writeFileSync(pointerPath, priorPointer);
    else if (fs.existsSync(pointerPath)) fs.unlinkSync(pointerPath);
  } catch {}
}

// ---------------------------------------------------------------- helpers
function waitFor(cond, label, timeoutMs = 15000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      let ok = false;
      try {
        ok = cond();
      } catch {}
      if (ok) return resolve();
      if (Date.now() - started > timeoutMs) return reject(new Error("timeout waiting for: " + label));
      setTimeout(tick, 25);
    };
    tick();
  });
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function makeEditor(text, opts) {
  const doc = new FakeDocument(text, opts);
  const editor = new FakeEditor(doc);
  fakeVscode.window.activeTextEditor = editor;
  return { doc, editor };
}
function select(doc, editor, startOffset, endOffset) {
  editor.selection = new Range(doc.positionAt(startOffset), doc.positionAt(endOffset));
}

// ---------------------------------------------------------------- scenarios
async function main() {
  const ext = require(path.join(extDir, "extension.js"));
  ext.activate({ subscriptions: [] });
  assert.ok(cmds["pendriveAI.ask"], "ask command registered");
  assert.ok(cmds["pendriveAI.askSelection"], "askSelection registered");
  assert.ok(cmds["pendriveAI.complete"], "complete registered");
  assert.ok(saveHandler, "onDidSave handler registered");
  console.log("PASS  activation registers commands + save handler");

  // 1) Ask answers a pending Q: in markdown, streaming into the doc
  {
    const { doc } = makeEditor("Q: capital of Nepal?\n", { languageId: "markdown", fileName: "a/chat.md" });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("A: [demo mode"), "md answer streamed");
    const text = doc.getText();
    assert.ok(text.includes("You asked: capital of Nepal?"), "answer echoes question");
    assert.ok(text.trimEnd().endsWith("Q:"), "fresh Q: scaffold left");
    console.log("PASS  1 ask (markdown pending Q:)");
  }

  // 2) Ask with nothing pending -> info message, document untouched
  {
    const before = "Q: done?\n\nA: yes.\n";
    const { doc } = makeEditor(before, { languageId: "markdown", fileName: "b/chat.md" });
    infos.length = 0;
    await cmds["pendriveAI.ask"]();
    await sleep(300);
    assert.strictEqual(doc.getText(), before);
    assert.ok(infos.some((m) => m.includes("no unanswered")), "info shown: " + infos.join(" | "));
    console.log("PASS  2 ask with no pending Q: is a no-op with info");
  }

  // 3) On-save auto-ask in a Python file: answer inserted as comments
  {
    settings.askOnSave = true;
    const { doc } = makeEditor("# Q: say hi\n", { languageId: "python", fileName: "c/app.py" });
    await saveHandler(doc);
    await waitFor(() => doc.getText().includes("# A: [demo mode"), "py answer streamed on save");
    const lines = doc.getText().split("\n");
    assert.ok(lines[0] === "# Q: say hi");
    for (const line of lines.slice(1)) {
      assert.ok(line === "" || line.startsWith("#"), `non-comment line leaked into .py: ${JSON.stringify(line)}`);
    }
    assert.ok(lines.some((l) => l.startsWith("# You asked: say hi")), "continuation lines prefixed");
    console.log("PASS  3 on-save ask in .py inserts comment-formatted answer");
  }

  // 4) Ask about selection appends Q/A at end of file
  {
    const text = "Notes\n\nabout cats and dogs\n";
    const { doc, editor } = makeEditor(text, { languageId: "markdown", fileName: "d/notes.md" });
    const s = text.indexOf("about cats");
    select(doc, editor, s, s + "about cats and dogs".length);
    await cmds["pendriveAI.askSelection"]();
    await waitFor(() => doc.getText().includes("A: [demo mode"), "selection answer streamed");
    assert.ok(doc.getText().includes("Q: about cats and dogs"), "selection became the question");
    console.log("PASS  4 ask about selected text");
  }

  // 5) Complete at cursor using a '# AI:' comment instruction
  {
    const { doc, editor } = makeEditor("# AI: write a hello function\nprint('x')\n", {
      languageId: "python",
      fileName: "e/app.py",
    });
    editor.selection = new Range(new Position(1, 0), new Position(1, 0));
    inputBoxCalls = 0;
    await cmds["pendriveAI.complete"]();
    await waitFor(() => doc.getText().includes("[demo mode"), "completion streamed");
    assert.ok(doc.getText().startsWith("# AI: write a hello function\n[demo mode"), "inserted at cursor");
    assert.strictEqual(inputBoxCalls, 0, "comment instruction used, no input box");
    console.log("PASS  5 complete at cursor from '# AI:' comment");
  }

  // 6) Complete replaces a selection (no comment -> default instruction)
  {
    const { doc, editor } = makeEditor("x = 1\n", { languageId: "python", fileName: "f/app.py" });
    select(doc, editor, 0, 5);
    await cmds["pendriveAI.complete"]();
    await waitFor(() => doc.getText().includes("[demo mode"), "selection completion streamed");
    assert.ok(doc.getText().startsWith("[demo mode"), "selection replaced by completion");
    console.log("PASS  6 complete replaces selection");
  }

  // 7) askOnSave=false suppresses the save hook
  {
    settings.askOnSave = false;
    const before = "# Q: hello?\n";
    const { doc } = makeEditor(before, { languageId: "python", fileName: "g/app.py" });
    await saveHandler(doc);
    await sleep(400);
    assert.strictEqual(doc.getText(), before);
    settings.askOnSave = true;
    console.log("PASS  7 askOnSave=false disables save hook");
  }

  // 8) On-save works for a document visible in a split but NOT active
  {
    settings.askOnSave = true;
    const other = makeEditor("# Q: untouched\n", { languageId: "python", fileName: "h/other.py" });
    const targetDoc = new FakeDocument("# Q: visible doc\n", { languageId: "python", fileName: "h/target.py" });
    const targetEditor = new FakeEditor(targetDoc);
    fakeVscode.window.visibleTextEditors = [other.editor, targetEditor];
    await saveHandler(targetDoc);
    await waitFor(() => targetDoc.getText().includes("# A: [demo mode"), "visible-doc answer on save");
    assert.strictEqual(other.doc.getText(), "# Q: untouched\n", "active doc untouched");
    fakeVscode.window.visibleTextEditors = [];
    console.log("PASS  8 on-save asks in visible-but-not-active editor");
  }

  // 9) Selected text with marker-like lines is neutralized when inserted as a question
  {
    const text = "pre\nA: fake answer\npost\n";
    const { doc, editor } = makeEditor(text, { languageId: "markdown", fileName: "i/notes.md" });
    const s = text.indexOf("A: fake");
    select(doc, editor, s, s + "A: fake answer".length);
    await cmds["pendriveAI.askSelection"]();
    await waitFor(() => doc.getText().includes("A: [demo mode"), "selection answer streamed");
    assert.ok(doc.getText().includes("Q: \u200bA: fake answer"), "question inserted with zero-width guard");
    console.log("PASS  9 marker-like selection lines neutralized");
  }

  // 10) Backend dies mid-stream -> partial answer kept, error appended + shown
  {
    const fakeScript = path.join(tmpDemo, "fake_chat.py");
    fs.writeFileSync(
      fakeScript,
      [
        "import sys, json",
        "sys.stdin.read()",
        "print(json.dumps({'type':'delta','text':'partial '}))",
        "print(json.dumps({'type':'delta','text':'answer'}))",
        "sys.stdout.flush()",
        "sys.exit(3)",
        "",
      ].join("\n")
    );
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeScript;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    errors.length = 0;
    const { doc } = makeEditor("Q: hello?\n", { languageId: "markdown", fileName: "j/chat.md" });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("(error: stream interrupted"), "error appended after partial");
    assert.ok(doc.getText().includes("partial answer"), "partial answer kept: " + JSON.stringify(doc.getText()));
    assert.ok(doc.getText().trimEnd().endsWith("Q:"), "failed ask restores next-question scaffold");
    assert.ok(errors.some((m) => m.includes("stream interrupted")), "error surfaced: " + errors.join(" | "));
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  10 mid-stream backend death keeps partial + appends error");
  }

  // 11) Multi-byte UTF-8 split across stdout chunks stays intact
  {
    const fakeSplit = path.join(tmpDemo, "fake_split.py");
    fs.writeFileSync(
      fakeSplit,
      [
        "import sys, json, time",
        "sys.stdin.read()",
        "line = json.dumps({'type': 'delta', 'text': 'नमस्ते 🌏 ok'}, ensure_ascii=False) + '\\n'",
        "data = line.encode('utf-8')",
        "cut = next(i for i, b in enumerate(data) if b >= 128) + 1",
        "sys.stdout.buffer.write(data[:cut]); sys.stdout.buffer.flush()",
        "time.sleep(0.05)",
        "sys.stdout.buffer.write(data[cut:])",
        "sys.stdout.write(json.dumps({'type': 'done'}) + '\\n'); sys.stdout.flush()",
        "",
      ].join("\n")
    );
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeSplit;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    const { doc } = makeEditor("Q: namaste?\n", { languageId: "markdown", fileName: "k/chat.md" });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("नमस्ते 🌏 ok"), "split multibyte text preserved");
    assert.ok(!doc.getText().includes("\uFFFD"), "no replacement chars: " + JSON.stringify(doc.getText()));
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  11 multi-byte UTF-8 split across chunks preserved");
  }

  // 12) Stale pointer (pendrive moved / new drive letter): auto-discovery
  //     finds chat.py + config.txt by scanning, no Set Config needed
  {
    const fakeStick = path.join(tmpDemo, "stick", "PendriveAI");
    fs.mkdirSync(fakeStick, { recursive: true });
    fs.copyFileSync(path.join(repoRoot, "chat.py"), path.join(fakeStick, "chat.py"));
    fs.writeFileSync(path.join(fakeStick, "config.txt"), "provider=demo\n");
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    const savedConfig = ptr.config;
    ptr.chatScript = path.join(tmpDemo, "no-such-drive", "chat.py");
    ptr.config = path.join(tmpDemo, "no-such-drive", "config.txt");
    ptr.powershellScript = path.join(tmpDemo, "no-such-drive", "chat.ps1");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    process.env.PENDRIVE_AI_DISCOVERY_ROOTS = path.join(tmpDemo, "stick");
    const { doc } = makeEditor("Q: discovery?\n", { languageId: "markdown", fileName: "l/chat.md" });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("A: [demo mode"), "auto-discovered pendrive answered");
    delete process.env.PENDRIVE_AI_DISCOVERY_ROOTS;
    ptr.chatScript = path.join(repoRoot, "chat.py");
    ptr.config = savedConfig;
    ptr.powershellScript = path.join(repoRoot, "chat.ps1");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  12 stale pointer auto-discovers pendrive (chat.py + keys)");
  }

  // 13) HTML comments stay closed and markup is not sent as chat history
  {
    const { doc } = makeEditor("<!-- Q: html question? -->\n<p>keep this markup</p>\n", {
      languageId: "html", fileName: "m/page.html",
    });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("<!-- A: [demo mode"), "HTML answer streamed");
    const text = doc.getText();
    assert.strictEqual((text.match(/<!--/g) || []).length, (text.match(/-->/g) || []).length,
      "every HTML comment is closed");
    assert.ok(text.includes("You asked: html question?"), "HTML question is parsed without its delimiter");
    assert.ok(!text.includes("You asked: html question?\n<p>"), "markup outside comments is not history");
    console.log("PASS  13 HTML comments remain valid and markup stays out of history");
  }

  // 14) Bare Q: in a code file is rejected without editing the source.
  {
    const before = "Q: hello?\n";
    const { doc } = makeEditor(before, { languageId: "python", fileName: "n/app.py" });
    await cmds["pendriveAI.ask"]();
    assert.strictEqual(doc.getText(), before, "rejected request leaves source untouched");
    assert.ok(errors.some((m) => m.includes("bare Q:")), "actionable code-marker error shown");
    console.log("PASS  14 bare code marker rejected without edits");
  }

  // 15) A hung backend is terminated and reported instead of hanging forever.
  {
    const fakeHang = path.join(tmpDemo, "fake_hang.py");
    fs.writeFileSync(fakeHang, "import time\ntime.sleep(30)\n");
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeHang;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    settings.requestTimeout = 1; // one-second inactivity timeout
    const { doc } = makeEditor("Q: timeout?\n", { languageId: "markdown", fileName: "o/chat.md" });
    await cmds["pendriveAI.ask"]();
    assert.ok(doc.getText().includes("(error:"), "timeout error appended");
    assert.ok(doc.getText().trimEnd().endsWith("Q:"), "timeout restores scaffold");
    assert.ok(errors.some((m) => m.includes("no output")), "inactivity error shown: " + errors.join(" | "));
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    delete settings.requestTimeout;
    console.log("PASS  15 hung backend times out and restores scaffold");
  }

  // 16) Completion source is not chat protocol: Q:/A: lines stay untouched.
  {
    const fakeCompletion = path.join(tmpDemo, "fake_completion.py");
    fs.writeFileSync(
      fakeCompletion,
      [
        "import sys, json",
        "sys.stdin.read()",
        "print(json.dumps({'type': 'delta', 'text': 'Q: code\\nA: code\\n'}))",
        "print(json.dumps({'type': 'done'}))",
        "",
      ].join("\n")
    );
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeCompletion;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    const { doc, editor } = makeEditor("x = 1\n", { languageId: "python", fileName: "p/app.py" });
    select(doc, editor, 0, 5);
    await cmds["pendriveAI.complete"]();
    await waitFor(() => doc.getText().includes("Q: code"), "completion source streamed");
    assert.ok(doc.getText().includes("Q: code\nA: code"), "marker-like source lines preserved");
    assert.ok(!doc.getText().includes("\u200b"), "completion has no chat zero-width guards");
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  16 completion preserves marker-like source lines");
  }

  // 17) A failed completion restores the original source selection.
  {
    const fakeFailure = path.join(tmpDemo, "fake_completion_failure.py");
    fs.writeFileSync(fakeFailure, "import sys\nsys.stdin.read()\nsys.exit(3)\n");
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeFailure;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    const before = "x = 1\n";
    const { doc, editor } = makeEditor(before, { languageId: "python", fileName: "q/app.py" });
    select(doc, editor, 0, 5);
    await cmds["pendriveAI.complete"]();
    assert.strictEqual(doc.getText(), before, "failed completion restores source");
    assert.ok(!doc.getText().includes("(error:"), "source is not overwritten by an error");
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  17 failed completion restores source selection");
  }

  // 18) CR-only JSONL from a backend is parsed as separate events.
  {
    const fakeCr = path.join(tmpDemo, "fake_cr_jsonl.py");
    fs.writeFileSync(
      fakeCr,
      [
        "import sys, json",
        "sys.stdin.read()",
        "sys.stdout.write(json.dumps({'type': 'delta', 'text': 'CR answer'}) + '\\r')",
        "sys.stdout.write(json.dumps({'type': 'done'}) + '\\r')",
        "sys.stdout.flush()",
        "",
      ].join("\n")
    );
    const ptr = JSON.parse(fs.readFileSync(pointerPath, "utf8"));
    ptr.chatScript = fakeCr;
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    const { doc } = makeEditor("Q: cr?\n", { languageId: "markdown", fileName: "r/chat.md" });
    await cmds["pendriveAI.ask"]();
    await waitFor(() => doc.getText().includes("A: CR answer"), "CR-only JSONL streamed");
    ptr.chatScript = path.join(repoRoot, "chat.py");
    fs.writeFileSync(pointerPath, JSON.stringify(ptr));
    console.log("PASS  18 CR-only JSONL backend events parsed");
  }

  // Scenarios 10, 14, 15, and 17 intentionally surface errors; no others are allowed.
  assert.strictEqual(errors.length, 4, "unexpected error messages: " + errors.join(" | "));
  assert.ok(errors.some((m) => m.includes("stream interrupted")));
  assert.ok(errors.some((m) => m.includes("bare Q:")));
  assert.ok(errors.some((m) => m.includes("no output")));
  assert.ok(errors.some((m) => m.includes("exited with code 3")));
  console.log("\nALL EXTENSION SCENARIOS PASS");
}

main()
  .then(() => {
    restorePointer();
    process.exit(0);
  })
  .catch((e) => {
    restorePointer();
    console.error("\nFAIL:", e && e.stack ? e.stack : e);
    process.exit(1);
  });
