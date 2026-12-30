#!/usr/bin/env python3
"""Build pendrive-ai-chat.vsix with vsce or a safe stdlib fallback."""

import fnmatch
import json
import os
import shutil
import subprocess
import sys
import zipfile
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(ROOT, "vscode-extension")
OUT = os.path.join(ROOT, "pendrive-ai-chat.vsix")
STAGED = ("chat.py", "chat.ps1", "LICENSE")
EXCLUDED_FROM_ZIP = {
    "test-extension.js", "pendrive-ai.json", ".vscodeignore", ".gitignore",
    "config.txt", ".env", ".DS_Store", ".free-models-cache.json",
    ".watch.log", ".watch.log.old", ".watch.lock", ".watch-stop",
}
_STAGED_NAMES = set()

CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json" />
  <Default Extension="js" ContentType="application/javascript" />
  <Default Extension="md" ContentType="text/markdown" />
  <Default Extension="txt" ContentType="text/plain" />
  <Default Extension="py" ContentType="text/x-python" />
  <Default Extension="ps1" ContentType="application/octet-stream" />
  <Default Extension="vsixmanifest" ContentType="text/xml" />
</Types>
"""

MANIFEST_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2012">
  <Metadata>
    <Identity Language="en-US" Id="pendrive-ai-chat" Version="{version}" Publisher="pendrive-ai" />
    <DisplayName>Pendrive AI Chat</DisplayName>
    <Description xml:space="preserve">Chat with AI inside any text or code file, powered by a script and API key on your pendrive. Type a question after Q: (or '# Q:' in code), save the file, and the answer streams in. Includes ask-about-selection and code completion via '# AI:' comments. Works on files anywhere on disk.</Description>
    <Categories>AI,Chat</Categories>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" d:Source="File" Path="extension/README.md" Address="README.md" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema/2011" />
  </Assets>
</PackageManifest>
"""


def stage_scripts():
    """Stage bundled brains without ever overwriting a user's file."""
    _STAGED_NAMES.clear()
    for name in STAGED:
        source = os.path.join(ROOT, name)
        destination = os.path.join(EXT_DIR, name)
        if not os.path.isfile(source):
            raise FileNotFoundError(f"cannot stage missing file: {source}")
        if os.path.lexists(destination):
            raise RuntimeError(
                f"refusing to overwrite pre-existing staged file: {destination}. "
                "Remove it or restore it before building."
            )
        shutil.copy2(source, destination)
        _STAGED_NAMES.add(name)


def unstage_scripts():
    for name in list(_STAGED_NAMES):
        staged = os.path.join(EXT_DIR, name)
        try:
            os.remove(staged)
        except FileNotFoundError:
            pass
    _STAGED_NAMES.clear()


def _ignore_patterns():
    patterns = []
    ignore_file = os.path.join(EXT_DIR, ".vscodeignore")
    try:
        with open(ignore_file, encoding="utf-8-sig") as fh:
            patterns = [line.strip() for line in fh if line.strip() and not line.startswith("#")]
    except OSError:
        pass
    return patterns


def _excluded(rel, patterns):
    rel = rel.replace(os.sep, "/").lstrip("/")
    parts = rel.split("/")
    name = parts[-1]
    if any(part in {"node_modules", ".git", ".vscode", "__pycache__"} for part in parts):
        return True
    if name in EXCLUDED_FROM_ZIP or name.endswith((".bak", ".pyc", ".pyo", ".tmp", ".vsix")):
        return True
    if name in {".env", "config.txt", "pendrive-ai.json"}:
        return True
    if name.startswith(".env.") or name.startswith(".watch."):
        return True
    for pattern in patterns:
        if pattern.startswith("!"):
            continue
        pattern = pattern.lstrip("/")
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
        if pattern.endswith("/**") and (rel == pattern[:-3] or rel.startswith(pattern[:-3] + "/")):
            return True
    return False


def build_with_vsce():
    """Try the official packager; return True on success."""
    vsce = shutil.which("vsce")
    if vsce:
        cmd = [vsce, "package", "--no-dependencies", "--out", OUT]
    elif shutil.which("npx"):
        cmd = ["npx", "-y", "@vscode/vsce", "package", "--no-dependencies", "--out", OUT]
    else:
        return False
    print("building with vsce:", " ".join(cmd))
    try:
        result = subprocess.run(cmd, cwd=EXT_DIR, capture_output=True, text=True, timeout=600)
    except Exception as e:
        print(f"vsce could not run ({e}); falling back to zipfile build")
        return False
    sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode != 0 or not os.path.exists(OUT):
        print("vsce failed; falling back to zipfile build")
        return False
    return True


def build_with_zipfile(version):
    if os.path.exists(OUT):
        os.remove(OUT)
    patterns = _ignore_patterns()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("extension.vsixmanifest", MANIFEST_TEMPLATE.format(version=escape(version)))
        for dirpath, dirs, files in os.walk(EXT_DIR, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in {"node_modules", ".git", ".vscode", "__pycache__"})
            for name in sorted(files):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, EXT_DIR)
                if os.path.islink(full) or _excluded(rel, patterns):
                    continue
                arc = "extension/" + rel.replace(os.sep, "/")
                zf.write(full, arc)
    return True


def verify():
    """Fail closed on an incomplete, unsafe, or corrupt archive."""
    def require(condition, message):
        if not condition:
            raise RuntimeError(f"VSIX verification failed: {message}")

    with zipfile.ZipFile(OUT) as zf:
        names = zf.namelist()
        required = {
            "extension/package.json", "extension/extension.js",
            "extension/chat.py", "extension/chat.ps1",
        }
        require(required.issubset(names), f"missing files: {sorted(required - set(names))}")
        require(len(names) == len(set(names)), "duplicate archive paths")
        require(
            not any(
                "\\" in name or name.startswith("/")
                or ".." in name.split("/") for name in names
            ),
            "unsafe archive path",
        )
        require(
            not any("node_modules" in name or "test-extension" in name for name in names),
            "development files bundled",
        )
        require(zf.testzip() is None, "CRC verification failed")
    print(f"verified {OUT} ({os.path.getsize(OUT)} bytes)")


def main():
    with open(os.path.join(EXT_DIR, "package.json"), encoding="utf-8") as fh:
        version = json.load(fh)["version"]
    if not isinstance(version, str) or not version.strip():
        raise ValueError("vscode-extension/package.json must contain a non-empty string version")
    try:
        stage_scripts()
        if not build_with_vsce():
            print("building with stdlib zipfile (fallback)")
            build_with_zipfile(version)
    finally:
        unstage_scripts()
    verify()


if __name__ == "__main__":
    main()
