<#
.SYNOPSIS
  Pendrive AI Chat -- ZERO-INSTALL watcher for Windows (no Python needed).

  Polls the watched folders (Desktop / Documents / Downloads by default,
  or $Roots args, or watch=... in config.txt) for saved files containing
  an unanswered "Q:" and answers them in place via chat.ps1 -IfPending.
  Nothing is installed anywhere; this runs straight from the pendrive.
  Works in every editor (even Notepad) because it only looks at files
  on disk. A changed file is acted on only after it has been stable for
  ~1 second. Close the window / Ctrl+C / stop-watch.bat to stop.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\watch.ps1
  powershell -ExecutionPolicy Bypass -File .\watch.ps1 C:\school
#>
param([Parameter(Position = 0)][string[]]$Roots = @())

$ErrorActionPreference = 'Continue'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ChatPs1 = Join-Path $ScriptDir 'chat.ps1'

$cfgWatch = ''
$cfgPath = Join-Path $ScriptDir 'config.txt'
if (Test-Path -LiteralPath $cfgPath) {
    foreach ($line in (Get-Content -LiteralPath $cfgPath -Encoding UTF8)) {
        $t = $line.Trim()
        if ($t -match '^watch\s*=\s*(.+)$') { $cfgWatch = $Matches[1].Trim() }
    }
}
$rootList = @()
foreach ($r in $Roots) { if ($r -and (Test-Path -LiteralPath $r)) { $rootList += $r } }
if ($cfgWatch) {
    foreach ($r in ($cfgWatch -split ',')) {
        $r = $r.Trim()
        if ($r -and (Test-Path -LiteralPath $r) -and $rootList -notcontains $r) { $rootList += $r }
    }
}
if ($rootList.Count -eq 0) {
    $defaults = @(
        [Environment]::GetFolderPath('Desktop'),
        [Environment]::GetFolderPath('MyDocuments'),
        (Join-Path $env:USERPROFILE 'Downloads')
    )
    foreach ($p in $defaults) { if ($p -and (Test-Path -LiteralPath $p)) { $rootList += $p } }
}
if ($rootList.Count -eq 0) {
    Write-Host "error: no folders to watch. Pass folders or set watch= in config.txt."
    exit 1
}

$exts = @('', '.txt', '.md', '.markdown', '.text', '.log',
          '.py', '.sh', '.bash', '.rb', '.pl', '.pm', '.r', '.yaml', '.yml',
          '.js', '.mjs', '.ts', '.java', '.c', '.h', '.cpp', '.hpp', '.cs',
          '.go', '.rs', '.php', '.swift', '.kt', '.scala', '.sql', '.lua',
          '.hs', '.html', '.xml')
function Get-WatchFiles {
    foreach ($root in $rootList) {
        Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object {
                $exts -contains $_.Extension.ToLower() -and
                $_.Length -le 2000000 -and
                $_.FullName -notmatch '\\(node_modules|\.git|__pycache__|\.venv|venv)\\' -and
                $_.FullName -notmatch '\\.'
            }
    }
}

# Single-instance lock (same .watch.lock protocol as chat.py --watch:
# a second watcher racing the first would append duplicate answers).
$lockPath = Join-Path $ScriptDir '.watch.lock'
$stopPath = Join-Path $ScriptDir '.watch-stop'
$lockOwned = $false
if (Test-Path -LiteralPath $lockPath) {
    $lockAge = ((Get-Date) - (Get-Item -LiteralPath $lockPath).LastWriteTime).TotalSeconds
    if ($lockAge -lt 30) {
        Write-Host "Another Pendrive AI watcher is already running; not starting a second one."
        exit 1
    }
}
try {
    Set-Content -LiteralPath $lockPath -Value $PID -Encoding ASCII
    $lockOwned = $true
} catch {
    Write-Host "watch: cannot write lock file; continuing without single-instance lock."
}
if ($lockOwned -and (Test-Path -LiteralPath $stopPath)) {
    Remove-Item -LiteralPath $stopPath -Force -ErrorAction SilentlyContinue
}

$seen = @{}
foreach ($f in @(Get-WatchFiles)) { $seen[$f.FullName] = "$($f.Length)|$($f.LastWriteTimeUtc.Ticks)" }
Write-Host "Pendrive AI watcher running (zero-install, PowerShell). Watching:"
foreach ($r in $rootList) { Write-Host "  $r" }
Write-Host "Type 'Q: ...' (in code: '# Q: ...') in any file there and save. Ctrl+C to stop."
$settling = @{}
while ($true) {
    if (Test-Path -LiteralPath $stopPath) {
        Remove-Item -LiteralPath $stopPath -Force -ErrorAction SilentlyContinue
        if ($lockOwned) { Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue }
        Write-Host "Watcher stopped (stop file)."
        break
    }
    if ($lockOwned) {
        try { (Get-Item -LiteralPath $lockPath).LastWriteTime = Get-Date } catch {}
    }
    $current = @{}
    foreach ($f in @(Get-WatchFiles)) {
        $current[$f.FullName] = $true
        $sig = "$($f.Length)|$($f.LastWriteTimeUtc.Ticks)"
        if ($seen[$f.FullName] -ne $sig) {
            $first = $settling[$f.FullName]
            if (-not $first -or $first.Sig -ne $sig) {
                $settling[$f.FullName] = @{ Sig = $sig; Time = Get-Date }
            } elseif (((Get-Date) - $first.Time).TotalSeconds -ge 0.8) {
                $settling.Remove($f.FullName)
                $seen[$f.FullName] = $sig
                try {
                    $out = & $ChatPs1 -IfPending $f.FullName
                    if ($out) { Write-Host ($out -join "`n") }
                } catch {
                    Write-Host "watch: skipped $($f.FullName): $($_.Exception.Message)"
                }
            }
        }
    }
    foreach ($p in @($seen.Keys)) {
        if (-not $current.ContainsKey($p)) { $seen.Remove($p); $settling.Remove($p) }
    }
    Start-Sleep -Seconds 1
}
