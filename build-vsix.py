#!/usr/bin/env python3
"""Build pendrive-ai-chat.vsix.

Preferred path: `@vscode/vsce package` (the official VSCode packager)
when it is available -- either `vsce` on PATH or via npx. That is the
authoritative build: it validates package.json/manifest for real.

Fallback path (no npx/node needed): hand-packed zip via stdlib
zipfile -- a .vsix is just [Content_Types].xml + extension.vsixmanifest
+ the extension folder under extension/.

Either way, chat.py and chat.ps1 from the repo root are staged into
vscode-extension/ first (bundled fallbacks inside the package; the
installer normally points the extension at the pendrive copies).
The staged copies are git-ignored and removed again after building.

Usage:  python3 build-vsix.py     ->  ./pendrive-ai-chat.vsix
Install: code --install-extension pendrive-ai-chat.vsix
         (or run install.bat / install.sh, which handle this + the
          pendrive pointer file for you)
"""

import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(ROOT, "vscode-extension")
OUT = os.path.join(ROOT, "pendrive-ai-chat.vsix")
STAGED = ("chat.py", "chat.ps1", "LICENSE")
EXCLUDED_FROM_ZIP = {"test-extension.js", "pendrive-ai.json"}

CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json" />
  <Default Extension="js" ContentType="application/javascript" />
  <Default Extension="md" ContentType="text/markdown" />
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
    for name in STAGED:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(EXT_DIR, name))


def unstage_scripts():
    for name in STAGED:
        staged = os.path.join(EXT_DIR, name)
        if os.path.exists(staged):
            os.remove(staged)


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
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("extension.vsixmanifest", MANIFEST_TEMPLATE.format(version=version))
        for dirpath, _dirs, files in os.walk(EXT_DIR):
            _dirs[:] = [d for d in _dirs if d not in ("node_modules", ".git")]
            for name in files:
                if name in EXCLUDED_FROM_ZIP or name == ".vscodeignore":
                    continue
                full = os.path.join(dirpath, name)
                arc = os.path.join("extension", os.path.relpath(full, EXT_DIR))
                zf.write(full, arc)
    return True


def verify():
    with zipfile.ZipFile(OUT) as zf:
        names = zf.namelist()
        assert "extension/package.json" in names, names
        assert "extension/extension.js" in names, names
        assert "extension/chat.py" in names, "chat.py not bundled!"
        assert zf.testzip() is None
    print(f"verified {OUT} ({os.path.getsize(OUT)} bytes)")


def main():
    with open(os.path.join(EXT_DIR, "package.json"), encoding="utf-8") as fh:
        version = json.load(fh)["version"]
    stage_scripts()
    try:
        if not build_with_vsce():
            print("building with stdlib zipfile (fallback)")
            build_with_zipfile(version)
    finally:
        unstage_scripts()
    verify()


if __name__ == "__main__":
    main()
