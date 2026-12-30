#!/usr/bin/env python3
"""Build pendrive-ai-chat.vsix by hand (stdlib zipfile only -- no vsce/npm).

A .vsix is just a zip: [Content_Types].xml + extension.vsixmanifest +
the extension folder under extension/. We also bundle chat.py and
chat.ps1 inside the extension as fallbacks (the installer normally
points the extension at the copies on the pendrive instead).

Usage:  python3 build-vsix.py     ->  ./pendrive-ai-chat.vsix
Install: code --install-extension pendrive-ai-chat.vsix
         (or run install.bat / install.sh, which handle this + the
          pendrive pointer file for you)
"""

import json
import os
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
EXT_DIR = os.path.join(ROOT, "vscode-extension")
OUT = os.path.join(ROOT, "pendrive-ai-chat.vsix")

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


def main():
    with open(os.path.join(EXT_DIR, "package.json"), encoding="utf-8") as fh:
        version = json.load(fh)["version"]

    if os.path.exists(OUT):
        os.remove(OUT)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("extension.vsixmanifest", MANIFEST_TEMPLATE.format(version=version))
        for dirpath, _dirs, files in os.walk(EXT_DIR):
            # never bundle the installer's pointer file or node_modules
            files = [f for f in files if f != "pendrive-ai.json"]
            for name in files:
                full = os.path.join(dirpath, name)
                arc = os.path.join("extension", os.path.relpath(full, EXT_DIR))
                zf.write(full, arc)
        # bundled fallbacks (installer pointer normally overrides these)
        for name in ("chat.py", "chat.ps1"):
            zf.write(os.path.join(ROOT, name), os.path.join("extension", name))

    size = os.path.getsize(OUT)
    print(f"built {OUT} ({size} bytes, version {version})")
    with zipfile.ZipFile(OUT) as zf:
        for info in zf.infolist():
            print(f"  {info.filename}  ({info.file_size} bytes)")


if __name__ == "__main__":
    main()
