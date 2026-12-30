<#
.SYNOPSIS
  One-time installer: makes Pendrive AI work in VSCode on ANY file,
  anywhere on disk (not just in this pendrive folder).

  Copies the extension into your VSCode extensions folder and writes a
  tiny pointer (pendrive-ai.json) with this pendrive's absolute paths,
  so the extension always finds chat.py + config.txt on the stick.
  Re-run it whenever the pendrive gets a different drive letter.

  Also registers "Pendrive AI" tasks in Zed's GLOBAL tasks file
  (if Zed is installed), which likewise work on any file.

  Usage:  powershell -ExecutionPolicy Bypass -File .\install.ps1
          (or just double-click install.bat)
#>
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "Pendrive AI installer -- source: $Root" -ForegroundColor Cyan

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    # Set-Content -Encoding UTF8 writes a BOM on PS 5.1, which breaks JSON parsers.
    [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding($false)))
}

function Install-ExtensionInto([string]$ExtensionsDir) {
    $dest = Join-Path $ExtensionsDir 'pendrive-ai.pendrive-ai-chat-1.0.0'
    New-Item -ItemType Directory -Force -Path $ExtensionsDir | Out-Null
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    Copy-Item -Recurse (Join-Path $Root 'vscode-extension') $dest
    Copy-Item (Join-Path $Root 'chat.py') $dest
    Copy-Item (Join-Path $Root 'chat.ps1') $dest
    $pointer = @{
        chatScript       = (Join-Path $Root 'chat.py')
        config           = (Join-Path $Root 'config.txt')
        powershellScript = (Join-Path $Root 'chat.ps1')
    }
    Write-Utf8NoBom (Join-Path $dest 'pendrive-ai.json') ($pointer | ConvertTo-Json)
    Write-Host "  extension -> $dest"
    Write-Host "  pointer   -> $Root (pendrive)"
}

# --- VSCode (stable + Insiders if present) --------------------------------
$vscodeRoots = @('.vscode')
if (Test-Path (Join-Path $env:USERPROFILE '.vscode-insiders')) { $vscodeRoots += '.vscode-insiders' }
foreach ($r in $vscodeRoots) {
    Write-Host "Installing into VSCode extensions ($r)..."
    Install-ExtensionInto (Join-Path $env:USERPROFILE "$r\extensions")
}

# --- Zed global tasks (optional) ------------------------------------------
$zedDir = Join-Path $env:APPDATA 'Zed'
if (Test-Path $zedDir) {
    Write-Host "Registering global tasks in Zed ($zedDir\tasks.json)..."
    $tasksPath = Join-Path $zedDir 'tasks.json'
    $tasks = @()
    if (Test-Path $tasksPath) {
        try {
            $parsed = Get-Content -LiteralPath $tasksPath -Raw | ConvertFrom-Json
            if ($parsed) { $tasks = @($parsed) }
        } catch { $tasks = @() }
    }
    $tasks = @($tasks | Where-Object { $_.label -notlike 'Pendrive AI*' })
    $chatPy = Join-Path $Root 'chat.py'
    $tasks += @{
        label = 'Pendrive AI: Ask (answer last Q in this file)'
        command = "py -3 `"$chatPy`" `"`$ZED_FILE`""
        cwd = '$ZED_WORKTREE_ROOT'; allow_concurrent_runs = $false; reveal = 'always'
    }
    $tasks += @{
        label = 'Pendrive AI: Ask about selected text'
        command = "py -3 `"$chatPy`" --text `"`$ZED_SELECTED_TEXT`" `"`$ZED_FILE`""
        cwd = '$ZED_WORKTREE_ROOT'; allow_concurrent_runs = $false; reveal = 'always'
    }
    Write-Utf8NoBom $tasksPath ($tasks | ConvertTo-Json -Depth 5)
    Write-Host "  Zed tasks written. (If a task does nothing on Windows/Zed, run install.sh's equivalent or use VSCode.)"
} else {
    Write-Host "Zed not found under $env:APPDATA\Zed -- skipping Zed tasks (VSCode done)."
}

Write-Host ""
Write-Host "Done! Next steps:" -ForegroundColor Green
Write-Host "  1. Make sure config.txt exists HERE with your api_key (copy config.example.txt)."
Write-Host "  2. In VSCode: Ctrl+Shift+P -> 'Developer: Reload Window' (once)."
Write-Host "  3. Open ANY file anywhere (e.g. C:\notes\chat.md), type 'Q: your question?', press Ctrl+S."
Write-Host "     The answer streams in. That's it -- no folder on the pendrive needed anymore."
Write-Host "  Tip: if the pendrive's drive letter changes later, just re-run install.bat."
