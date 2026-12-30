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
param([string]$PycharmProject = '')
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

# --- PyCharm helpers (XML merge into the JetBrains user config; no admin) -
function Substituted-Template([string]$TemplatePath) {
    $raw = Get-Content -LiteralPath $TemplatePath -Raw -Encoding UTF8
    $raw = $raw.Replace('__PENDRIVE_CHAT_PY__', [System.Security.SecurityElement]::Escape((Join-Path $Root 'chat.py')))
    $raw = $raw.Replace('__PROGRAM__', 'py')
    $raw = $raw.Replace('__ARGS_PREFIX__', '-3 ')
    return $raw
}

function Save-XmlDoc([xml]$Doc, [string]$Path) {
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    if (Test-Path $Path) { Copy-Item -LiteralPath $Path -Destination "$Path.bak" -Force }
    Write-Utf8NoBom $Path ('<?xml version="1.0" encoding="UTF-8"?>' + "`n" + $Doc.OuterXml + "`n")
}

function Merge-XmlItems {
    param(
        [string]$TargetPath, [string]$TemplatePath, [string]$RootName,
        [string]$ComponentName, [string]$ItemTag, [scriptblock]$KeyOf, [string]$Skeleton
    )
    try { $tplDoc = [xml](Substituted-Template $TemplatePath) }
    catch { Write-Host "  WARN could not parse template $TemplatePath -- skipped"; return $false }
    if (Test-Path $TargetPath) {
        try { $doc = [xml](Get-Content -LiteralPath $TargetPath -Raw -Encoding UTF8) }
        catch { Write-Host "  WARN existing file unparseable, left untouched: $TargetPath (see README manual steps)"; return $false }
    } else {
        $doc = [xml]$Skeleton
    }
    if ($doc.DocumentElement.LocalName -ne $RootName) {
        Write-Host "  WARN unexpected root element in $TargetPath -- left untouched"; return $false
    }
    if ($ComponentName) {
        $parent = $doc.SelectSingleNode("/$RootName/component[@name='$ComponentName']")
        if (-not $parent) {
            $parent = $doc.CreateElement('component')
            $parent.SetAttribute('name', $ComponentName)
            [void]$doc.DocumentElement.AppendChild($parent)
        }
    } else {
        $parent = $doc.DocumentElement
    }
    $newItems = @($tplDoc.SelectNodes("//$ItemTag"))
    $newKeys = @($newItems | ForEach-Object { & $KeyOf $_ })
    foreach ($existing in @($parent.ChildNodes)) {
        if ((& $KeyOf $existing) -in $newKeys) { [void]$parent.RemoveChild($existing) }
    }
    foreach ($item in $newItems) { [void]$parent.AppendChild($doc.ImportNode($item, $true)) }
    Save-XmlDoc $doc $TargetPath
    return $true
}

$taskKey = { param($n) $o = $n.SelectSingleNode("option[@name='name']"); if ($o) { $o.GetAttribute('value') } else { '' } }
$toolKey = { param($n) $n.GetAttribute('name') }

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
            $parsed = Get-Content -LiteralPath $tasksPath -Raw -Encoding UTF8 | ConvertFrom-Json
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

# --- PyCharm (user config only: %APPDATA%\JetBrains\PyCharm* -- no admin) -
Write-Host "Checking for PyCharm (user config only, no admin rights needed)..."
$pycharmRoots = @()
$jetbrainsDir = Join-Path $env:APPDATA 'JetBrains'
if (Test-Path $jetbrainsDir) {
    foreach ($d in @(Get-ChildItem $jetbrainsDir -Directory -ErrorAction SilentlyContinue)) {
        if ($d.Name -like 'PyCharm*') { $pycharmRoots += $d.FullName }
    }
}
foreach ($d in @(Get-ChildItem $env:USERPROFILE -Directory -Filter '.PyCharm*' -ErrorAction SilentlyContinue)) {
    $pycharmRoots += (Join-Path $d.FullName 'config')
}
if ($pycharmRoots.Count -eq 0) {
    Write-Host "  PyCharm not detected. Manual setup: see README (pycharm/ templates), or re-run after installing PyCharm."
}
foreach ($cfgRoot in $pycharmRoots) {
    Write-Host "  PyCharm config: $cfgRoot"
    $watcherPath = Join-Path $cfgRoot 'options\watcherTasks.xml'
    if (Merge-XmlItems $watcherPath (Join-Path $Root 'pycharm\watcherTasks-global.xml') 'application' 'ApplicationTaskOptions' 'TaskOptions' $taskKey '<application><component name="ApplicationTaskOptions" /></application>') {
        Write-Host "  global file watcher (on-save) -> $watcherPath"
    }
    $toolsPath = Join-Path $cfgRoot 'tools\External Tools.xml'
    if (Merge-XmlItems $toolsPath (Join-Path $Root 'pycharm\external-tools.xml') 'toolSet' '' 'tool' $toolKey '<toolSet />') {
        Write-Host "  external tools (right-click menu) -> $toolsPath"
    }
}
if ($PycharmProject) {
    $ideaDir = Join-Path $PycharmProject '.idea'
    New-Item -ItemType Directory -Force -Path $ideaDir | Out-Null
    $projWatcher = Join-Path $ideaDir 'watcherTasks.xml'
    if (Merge-XmlItems $projWatcher (Join-Path $Root 'pycharm\watcherTasks-project.xml') 'project' 'ProjectTasksOptions' 'TaskOptions' $taskKey '<project version="4"><component name="ProjectTasksOptions" /></project>') {
        Write-Host "  project file watcher -> $projWatcher"
    }
}
Write-Host "  Tip: if PyCharm is currently open, close it and re-run this installer, or it may overwrite config on exit."

Write-Host ""
Write-Host "Done! Next steps:" -ForegroundColor Green
Write-Host "  1. Make sure config.txt exists HERE with your api_key (copy config.example.txt)."
Write-Host "  2. In VSCode: Ctrl+Shift+P -> 'Developer: Reload Window' (once)."
Write-Host "  3. Open ANY file anywhere (e.g. C:\notes\chat.md), type 'Q: your question?', press Ctrl+S."
Write-Host "     The answer streams in. That's it -- no folder on the pendrive needed anymore."
Write-Host "  PyCharm: same flow works via the file watcher (restart PyCharm once). For one project only: install.bat -PycharmProject C:\path\to\project"
Write-Host "  Tip: if the pendrive's drive letter changes later, just re-run install.bat."
