<#
.SYNOPSIS
  Pendrive AI Chat -- Windows fallback that needs NO Python at all.
  Pure built-in PowerShell (works on stock Windows 10/11).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\chat.ps1 chat.txt
  powershell -ExecutionPolicy Bypass -File .\chat.ps1 -Text "why is the sky blue?" chat.txt

  Reads config.txt beside this script (same format as chat.py:
  provider= / api_key= / model=). Answers the pending "Q:" in the
  target file and appends "A: ..." plus a fresh "Q: " scaffold --
  same file format as chat.py, just without streaming and without
  Python. For streaming answers use chat.py via start.bat.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$File,
    [string]$Text,
    [string]$Config,
    [switch]$Demo,
    [switch]$Pipe,
    [switch]$IfPending
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Config) {
    $candidate = Join-Path $ScriptDir 'config.txt'
    if (Test-Path $candidate) { $Config = $candidate }
}

function Read-Config([string]$Path) {
    $cfg = @{}
    if ($Path -and (Test-Path $Path)) {
        foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
            $t = $line.Trim()
            if (-not $t -or $t.StartsWith('#')) { continue }
            $i = $t.IndexOf('=')
            if ($i -lt 1) { continue }
            $k = $t.Substring(0, $i).Trim().ToLower()
            $v = $t.Substring($i + 1).Trim().Trim('"').Trim("'")
            $cfg[$k] = $v
        }
    }
    if ($env:AI_PROVIDER) { $cfg['provider'] = $env:AI_PROVIDER }
    if ($env:AI_API_KEY)  { $cfg['api_key'] = $env:AI_API_KEY }
    if ($env:AI_MODEL)    { $cfg['model'] = $env:AI_MODEL }
    return $cfg
}

function Get-Turns([string]$Content) {
    $turns = New-Object System.Collections.ArrayList
    $current = $null
    foreach ($line in ($Content -split '\r?\n')) {
        if ($line -match '^\s*(#|//|--|<!--)?\s*(Q|Question|You|User|A|Answer|Assistant)\s*:\s?(.*)$') {
            $marker = $Matches[2].ToLower()
            $pfx = if ($Matches[1]) { $Matches[1] + ' ' } else { '' }
            $role = if ($marker -in @('q','question','you','user')) { 'user' } else { 'assistant' }
            $current = @{ Role = $role; Prefix = $pfx; Lines = New-Object System.Collections.ArrayList }
            [void]$current.Lines.Add($Matches[3])
            [void]$turns.Add($current)
        } elseif ($null -ne $current) {
            [void]$current.Lines.Add($line)
        }
    }
    $clean = New-Object System.Collections.ArrayList
    foreach ($turn in $turns) {
        $body = (($turn.Lines -join "`n").Trim())
        if ($body) { [void]$clean.Add(@{ Role = $turn.Role; Prefix = $turn.Prefix; Text = $body }) }
    }
    return $clean
}

function Append-Text([string]$Path, [string]$Value) {
    $enc = New-Object System.Text.UTF8Encoding($false)  # utf8, no BOM mid-file
    [System.IO.File]::AppendAllText($Path, $Value, $enc)
}

$cfg = Read-Config $Config
if ($Demo) { $cfg['provider'] = 'demo' }
$provider = if ($cfg['provider']) { $cfg['provider'].ToLower() } else { 'openrouter' }
switch ($provider) {
    'chatgpt' { $provider = 'openai' }
    'claude'  { $provider = 'anthropic' }
    'nim'     { $provider = 'nvidia' }
}
$defaults = @{
    openrouter = @{ Base = 'https://openrouter.ai/api/v1';        Model = 'openai/gpt-4o-mini';          Env = 'OPENROUTER_API_KEY' }
    openai     = @{ Base = 'https://api.openai.com/v1';           Model = 'gpt-4o-mini';                 Env = 'OPENAI_API_KEY' }
    anthropic  = @{ Base = 'https://api.anthropic.com/v1/messages'; Model = 'claude-sonnet-4-5';         Env = 'ANTHROPIC_API_KEY' }
    nvidia     = @{ Base = 'https://integrate.api.nvidia.com/v1'; Model = 'meta/llama-3.1-8b-instruct'; Env = 'NVIDIA_API_KEY' }
    ollama     = @{ Base = 'http://localhost:11434/v1';           Model = 'llama3.2';                    Env = $null }
    demo       = @{ Base = '';                                    Model = 'demo';                        Env = $null }
}
if (-not $defaults.ContainsKey($provider)) { throw "Unknown provider '$provider'. Use: openrouter, openai, anthropic, nvidia, ollama, demo." }
$spec = $defaults[$provider]
$baseUrl = if ($cfg['base_url']) { $cfg['base_url'].TrimEnd('/') } else { $spec.Base }
$model = if ($cfg['model']) { $cfg['model'] } else { $spec.Model }
$apiKey = $cfg['api_key']
if (-not $apiKey -and $spec.Env) { $apiKey = [Environment]::GetEnvironmentVariable($spec.Env) }
$systemPrompt = if ($cfg['system_prompt']) { $cfg['system_prompt'] } else { 'You are a helpful assistant chatting inside a plain-text file. Answer concisely and clearly.' }

function Invoke-Chat([object[]]$Messages, [string]$SysOverride) {
    $effectiveSystem = if ($SysOverride) { $SysOverride } else { $systemPrompt }
    if ($provider -eq 'demo') {
        $last = $Messages[-1].content
        return "[demo mode - no API was called]`nYou asked: $last`n`nThis is a pretend answer so you can test the whole loop offline. To get real answers, copy config.example.txt to config.txt in this folder, paste your API key there, set provider=, save, and run again."
    }
    if (-not $apiKey) { throw "No API key found for $provider. Put api_key=... in config.txt beside chat.ps1 (copy config.example.txt) or set $($spec.Env)." }
    if ($provider -eq 'anthropic') {
        $msgs = foreach ($m in $Messages) { @{ role = $m.role; content = $m.content } }
        $body = @{ model = $model; max_tokens = 1024; system = $effectiveSystem; messages = @($msgs) } | ConvertTo-Json -Depth 10
        $resp = Invoke-RestMethod -Method Post -Uri $baseUrl -TimeoutSec 300 `
            -Headers @{ 'x-api-key' = $apiKey; 'anthropic-version' = '2023-06-01' } -ContentType 'application/json' -Body $body
        return (($resp.content | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join '')
    }
    $all = @(@{ role = 'system'; content = $effectiveSystem }) + @($Messages)
    $body = @{ model = $model; messages = $all } | ConvertTo-Json -Depth 10
    $resp = Invoke-RestMethod -Method Post -Uri "$baseUrl/chat/completions" -TimeoutSec 300 `
        -Headers @{ Authorization = "Bearer $apiKey" } -ContentType 'application/json' -Body $body
    return $resp.choices[0].message.content
}

# --- pipe mode (VSCode extension): JSON in on stdin, JSONL out ---------
if ($Pipe) {
    try {
        $raw = [Console]::In.ReadToEnd()
        $req = $raw | ConvertFrom-Json
        $mode = if ($req.mode) { [string]$req.mode } else { 'pending' }
        $sysOverride = $null
        $messages = @()
        if ($mode -eq 'complete') {
            $sysOverride = 'You are a code completion engine inside a text editor. Output ONLY the completed code: no explanations, no markdown fences, no commentary. Match the style and indentation of the surrounding code.'
            $instr = if ($req.instruction) { [string]$req.instruction } else { 'Complete the code.' }
            $parts = @()
            if ($req.fileName) { $parts += "File: $($req.fileName)" }
            $parts += "Instruction: $instr"
            if ($req.codeBefore) { $parts += "--- code before the cursor/selection ---`n$($req.codeBefore)" }
            if ($req.selection) { $parts += "--- code to complete or rewrite ---`n$($req.selection)" }
            else { $parts += "--- code to continue from the cursor ---`n(output code that continues immediately from here)" }
            if ($req.codeAfter) { $parts += "--- code after (context only; do not repeat it) ---`n$($req.codeAfter)" }
            $parts += 'Output only the code, nothing else.'
            $messages = @(@{ role = 'user'; content = ($parts -join "`n`n") })
        } elseif ($mode -eq 'text') {
            if (-not $req.text -or -not ([string]$req.text).Trim()) { throw 'text/question is empty' }
            foreach ($t in @(Get-Turns ([string]$req.content))) { $messages += @{ role = $t.Role; content = $t.Text } }
            $messages += @{ role = 'user'; content = ([string]$req.text).Trim() }
        } else {
            $turns2 = @(Get-Turns ([string]$req.content))
            if ($turns2.Count -eq 0 -or $turns2[-1].Role -ne 'user') { throw "No unanswered Q: found in this file. Add a line like 'Q: your question' first." }
            foreach ($t in $turns2) { $messages += @{ role = $t.Role; content = $t.Text } }
        }
        $answer = Invoke-Chat $messages $sysOverride
        if ($mode -eq 'complete' -and $answer) {
            $a = ([string]$answer).Trim()
            if ($a.StartsWith('```')) {
                $nlIdx = $a.IndexOf("`n")
                if ($nlIdx -ge 0) { $a = $a.Substring($nlIdx + 1) }
            }
            if ($a.TrimEnd().EndsWith('```')) { $a = $a.TrimEnd(); $a = $a.Substring(0, $a.Length - 3) }
            $answer = $a.TrimEnd()
        }
        @{ type = 'delta'; text = $answer } | ConvertTo-Json -Compress
        @{ type = 'done' } | ConvertTo-Json -Compress
    } catch {
        @{ type = 'error'; message = $_.Exception.Message } | ConvertTo-Json -Compress
        exit 1
    }
    exit 0
}

# --- main ---------------------------------------------------------------
if ($Text -ne $null -and -not $Text.Trim()) { throw '--Text is empty.' }
if (-not $File -and -not $Text) { throw "Usage: chat.ps1 [-Text QUESTION] chat.txt" }

$content = ''
if ($File -and (Test-Path -LiteralPath $File)) { $content = Get-Content -LiteralPath $File -Raw -Encoding UTF8 }
if ($null -eq $content) { $content = '' }  # Get-Content -Raw returns $null for empty files on PS 5.1
$nl = if ($content.Contains("`r`n")) { "`r`n" } else { "`n" }
$turns = @(Get-Turns $content)

$extCommentPrefix = @{
    '.py'='# '; '.sh'='# '; '.rb'='# '; '.pl'='# '; '.yaml'='# '; '.yml'='# '
    '.js'='// '; '.mjs'='// '; '.ts'='// '; '.java'='// '; '.c'='// '; '.cpp'='// '
    '.cs'='// '; '.go'='// '; '.rs'='// '; '.php'='// '
    '.sql'='-- '; '.lua'='-- '; '.hs'='-- '
    '.html'='<!-- '; '.xml'='<!-- '
}
$cp = ''
if ($Text) {
    for ($i = $turns.Count - 1; $i -ge 0; $i--) { if ($turns[$i].Prefix) { $cp = $turns[$i].Prefix; break } }
    if (-not $cp -and $File) {
        $ext = [System.IO.Path]::GetExtension($File).ToLower()
        if ($extCommentPrefix.ContainsKey($ext)) { $cp = $extCommentPrefix[$ext] }
    }
    $prefix = ''
    if ($content -and -not $content.EndsWith($nl + $nl)) { $prefix = if ($content.EndsWith($nl)) { $nl } else { $nl + $nl } }
    $prefix += "${cp}Q: $($Text.Trim())$nl$nl${cp}A: "
    $messages = @()
    foreach ($t in $turns) { $messages += @{ role = $t.Role; content = $t.Text } }
    $messages += @{ role = 'user'; content = $Text.Trim() }
} else {
    if ($turns.Count -eq 0 -or $turns[-1].Role -ne 'user') {
        if ($IfPending) { exit 0 }  # watcher mode: nothing to do is success
        throw "Nothing to answer: no unanswered 'Q:' found in $File. Type a question after 'Q:' first."
    }
    $cp = if ($turns[-1].Prefix) { $turns[-1].Prefix } else { '' }
    $prefix = ''
    if ($content -and -not $content.EndsWith($nl + $nl)) { $prefix = if ($content.EndsWith($nl)) { $nl } else { $nl + $nl } }
    $prefix += "${cp}A: "
    $messages = @()
    foreach ($t in $turns) { $messages += @{ role = $t.Role; content = $t.Text } }
}

if (-not $File) {
    Write-Output (Invoke-Chat $messages)
    exit 0
}

Append-Text $File $prefix
try {
    $rawAnswer = Invoke-Chat $messages
    $answer = if ($null -eq $rawAnswer) { '' } else { ([string]$rawAnswer).TrimEnd() }
    if (-not $answer) { $answer = '(empty response from the model)' }
    $answer = $answer -replace "`r`n", "`n"
    $formatted = if ($cp) { (($answer -split "`n") -join ($nl + $cp)) } else { $answer -replace "`n", $nl }
    Append-Text $File ($formatted + $nl + $nl + $cp + 'Q: ')
    Write-Output "Answered in $File via $provider ($model)"
} catch {
    Append-Text $File ("$nl$nl${cp}(error: $($_.Exception.Message))$nl$nl${cp}" + 'Q: ')
    throw
}
