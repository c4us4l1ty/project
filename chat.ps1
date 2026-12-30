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
$textProvided = $PSBoundParameters.ContainsKey('Text')
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Config -and $env:AI_CONFIG) { $Config = $env:AI_CONFIG }
if (-not $Config) {
    $candidate = Join-Path $ScriptDir 'config.txt'
    if (Test-Path -LiteralPath $candidate) { $Config = $candidate }
}
if ($Config -and -not (Test-Path -LiteralPath $Config)) {
    throw "Configuration file not found: $Config"
}

function Read-Config([string]$Path) {
    $cfg = @{}
    if ($Path -and (Test-Path -LiteralPath $Path)) {
        foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
            $t = $line.Trim()
            if (-not $t -or $t.StartsWith('#')) { continue }
            $i = $t.IndexOf('=')
            if ($i -lt 1) { continue }
            $k = $t.Substring(0, $i).Trim().ToLower()
            $v = $t.Substring($i + 1).Trim()
            if ($v.Length -gt 0 -and ($v[0] -eq '"' -or $v[0] -eq "'")) {
                $quote = [string]$v[0]
                $end = $v.IndexOf($quote, 1)
                if ($end -ge 0) { $v = $v.Substring(1, $end - 1) }
            } else {
                $hashIdx = $v.IndexOf(' #')
                if ($hashIdx -ge 0) { $v = $v.Substring(0, $hashIdx).TrimEnd() }
            }
            $cfg[$k] = $v
        }
    }
    if ($env:AI_PROVIDER) { $cfg['provider'] = $env:AI_PROVIDER }
    if ($env:AI_API_KEY)  { $cfg['api_key'] = $env:AI_API_KEY }
    if ($env:AI_MODEL)    { $cfg['model'] = $env:AI_MODEL }
    if ($env:AI_BASE_URL) { $cfg['base_url'] = $env:AI_BASE_URL }
    return $cfg
}

function Get-Turns([string]$Content) {
    $turns = New-Object System.Collections.ArrayList
    $current = $null
    foreach ($line in ($Content -split '\r\n|\r|\n')) {
        if ($line -match '^\s*(#|//|--|<!--)?\s*(Q|Question|You|User|A|Answer|Assistant)\s*:\s?(.*)$') {
            $marker = $Matches[2].ToLower()
            $pfx = if ($Matches[1]) { $Matches[1] + ' ' } else { '' }
            $body = $Matches[3]
            $html = ($pfx.Trim() -eq '<!--')
            $htmlClosed = $false
            if ($html) {
                $closeIdx = $body.IndexOf('-->')
                if ($closeIdx -ge 0) {
                    $body = $body.Substring(0, $closeIdx).TrimEnd()
                    $htmlClosed = $true
                }
            }
            $role = if ($marker -in @('q','question','you','user')) { 'user' } else { 'assistant' }
            $current = @{
                Role = $role; Prefix = $pfx; Lines = New-Object System.Collections.ArrayList
                Html = $html; HtmlClosed = $htmlClosed
            }
            [void]$current.Lines.Add($body)
            [void]$turns.Add($current)
        } elseif ($null -ne $current) {
            if ($current.Html) {
                $trim = $line.Trim()
                if ($trim.StartsWith('<!--')) {
                    $body = $trim.Substring(4)
                    $closeIdx = $body.IndexOf('-->')
                    $closed = $closeIdx -ge 0
                    if ($closed) { $body = $body.Substring(0, $closeIdx) }
                    if ($body.StartsWith(' ')) { $body = $body.Substring(1) }
                    [void]$current.Lines.Add($body)
                    $current.HtmlClosed = $closed
                } elseif (-not $current.HtmlClosed) {
                    [void]$current.Lines.Add($line)  # old unclosed HTML form
                }
            } else {
                $continuation = $line
                $token = $current.Prefix.Trim()
                $stripped = $line.TrimStart()
                if ($token -and $stripped.StartsWith($token)) {
                    $continuation = $stripped.Substring($token.Length)
                    if ($continuation.StartsWith(' ')) { $continuation = $continuation.Substring(1) }
                }
                [void]$current.Lines.Add($continuation)
            }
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

function Test-PlaceholderKey([string]$Value) {
    $v = $Value.Trim().ToLower()
    if (-not $v) { return $false }
    $markers = @('paste', 'your_api_key', 'your api key', 'your_key_here',
                 'api_key_here', 'key_here', 'change_me', 'changeme',
                 'placeholder', '<your', 'tbd', 'xxxxxxxx')
    foreach ($marker in $markers) { if ($v.Contains($marker)) { return $true } }
    return $false
}

function Get-CommentSuffix([string]$Prefix) {
    if ($Prefix.Trim() -eq '<!--') { return ' -->' }
    return ''
}

function Protect-CommentText([string]$Value) {
    # Replace maximal runs; replacing pairs individually can leave `--` in
    # inputs such as `---` and therefore invalidate an HTML comment.
    return $Value -replace '-{2,}', '- -'
}

function Complete-Marker([string]$Prefix, [string]$Marker, [string]$Value = '') {
    $suffix = Get-CommentSuffix $Prefix
    if ($suffix) { $Value = Protect-CommentText $Value }
    return ($Prefix + $Marker + ': ' + $Value + $suffix)
}

function Opening-Answer-Marker([string]$Prefix) {
    return ($Prefix + 'A: ')
}

function Neutralize-MarkerLines([string]$Text) {
    $lines = $Text.Replace("`r`n", "`n").Replace("`r", "`n") -split "`n"
    $zwsp = [string][char]0x200B
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^\s*(#|//|--|<!--)?\s*(Q|Question|You|User|A|Answer|Assistant)\s*:') {
            $lines[$i] = $zwsp + $lines[$i]
        }
    }
    return [string]::Join("`n", $lines)
}

function Format-CommentBlock([string]$Text, [string]$Prefix, [string]$Nl) {
    $normalized = $Text.Replace("`r`n", "`n").Replace("`r", "`n")
    $lines = $normalized -split "`n"
    $suffix = Get-CommentSuffix $Prefix
    $formatted = @()
    foreach ($line in $lines) {
        if ($suffix) { $line = Protect-CommentText $line }
        $formatted += ($Prefix + $line + $suffix)
    }
    return [string]::Join($Nl, $formatted)
}

function Question-Marker([string]$Prefix, [string]$Text, [string]$Nl) {
    $normalized = Neutralize-MarkerLines $Text
    $normalized = $normalized.Replace("`r`n", "`n").Replace("`r", "`n")
    $lines = $normalized -split "`n"
    $first = Complete-Marker $Prefix 'Q' $lines[0]
    if ($lines.Count -eq 1) { return $first }
    $suffix = Get-CommentSuffix $Prefix
    $rest = @()
    for ($i = 1; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if ($suffix) { $line = Protect-CommentText $line }
        $rest += ($Prefix + $line + $suffix)
    }
    return ($first + $Nl + [string]::Join($Nl, $rest))
}

function Format-Answer([string]$Answer, [string]$Prefix, [string]$Nl) {
    $normalized = Neutralize-MarkerLines $Answer
    $normalized = $normalized.Replace("`r`n", "`n").Replace("`r", "`n")
    $lines = $normalized -split "`n"
    $suffix = Get-CommentSuffix $Prefix
    $formatted = @()
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $line = $lines[$i]
        if ($i -gt 0 -and $Prefix) { $line = $Prefix + $line }
        if ($suffix) { $line = Protect-CommentText $line }
        if ($suffix) { $line = $line + $suffix }
        $formatted += $line
    }
    return [string]::Join($Nl, $formatted)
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
$knownProviders = @($defaults.Keys) + @('free')
if (-not $cfg['route'] -and $provider -notin $knownProviders) { throw "Unknown provider '$provider'. Use: openrouter, openai, anthropic, nvidia, ollama, demo, free (or set route=...)." }
$spec = if ($defaults.ContainsKey($provider)) { $defaults[$provider] } else { $defaults['openrouter'] }
$baseUrl = if ($cfg['base_url']) { $cfg['base_url'].TrimEnd('/') } else { $spec.Base }
$model = if ($cfg['model']) { $cfg['model'] } else { $spec.Model }
if (-not ([string]$model).Trim()) { throw "Model for $provider is empty." }
if ($baseUrl -and $baseUrl -notmatch '^https?://') { throw "base_url must start with http:// or https://: $baseUrl" }
$apiKey = $cfg['api_key']
if (-not $apiKey -and $spec.Env) { $apiKey = [Environment]::GetEnvironmentVariable($spec.Env) }
$systemPrompt = if ($cfg['system_prompt']) { $cfg['system_prompt'] } else { 'You are a helpful assistant chatting inside a plain-text file. Answer concisely and clearly.' }

# Built-in free fallback chain (keep in sync with chat.py FREE_ROUTE).
# OpenRouter's openrouter/free router picks a working free model server-side;
# PS fallback does not do auto_free discovery (python-only), route= works fully.
$FreeRoute = @(
    @{ P = 'openrouter'; M = 'openrouter/free' },
    @{ P = 'openrouter'; M = 'z-ai/glm-5.3:free' },
    @{ P = 'openrouter'; M = 'nvidia/nemotron-3.5-lightning:free' },
    @{ P = 'openrouter'; M = 'google/gemma-4-31b-it:free' },
    @{ P = 'openrouter'; M = 'prime-intellect/intellect-4:free' },
    @{ P = 'nvidia'; M = 'nvidia/nemotron-3.5-lightning-30b-a3b' },
    @{ P = 'nvidia'; M = 'meta/llama-3.3-70b-instruct' },
    @{ P = 'nvidia'; M = 'deepseek-ai/deepseek-v4.1-flash' },
    @{ P = 'nvidia'; M = 'openai/gpt-oss-120b' }
)
$script:RouteSpecs = $null
$script:RouteNotes = @()

# All API keys for a provider, in account order (mirrors chat.py
# provider_keys): <provider>_key= (account 1), <provider>_keys=a,b,c
# (accounts 2..n), then env <ENV> and <ENV>S. Duplicates removed.
function Get-ProviderKeys([string]$P, $D) {
    $ks = @()
    if ($cfg["${P}_key"]) { $ks += ([string]$cfg["${P}_key"]).Trim() }
    if ($cfg["${P}_keys"]) {
        foreach ($part in ([string]$cfg["${P}_keys"] -split ',')) {
            $t = $part.Trim()
            if ($t -and $ks -notcontains $t) { $ks += $t }
        }
    }
    if ($D -and $D.Env) {
        $sing = [Environment]::GetEnvironmentVariable($D.Env)
        if ($sing -and $ks -notcontains $sing.Trim()) { $ks += $sing.Trim() }
        $plural = [Environment]::GetEnvironmentVariable($D.Env + 'S')
        if ($plural) {
            foreach ($part in ($plural -split ',')) {
                $t = $part.Trim()
                if ($t -and $ks -notcontains $t) { $ks += $t }
            }
        }
    }
    return $ks
}

function Resolve-RouteSpecs {
    if ($null -ne $script:RouteSpecs) { return $script:RouteSpecs }
    $timeoutCfg = 300
    if ($cfg['timeout']) { $t = 0; if ([int]::TryParse([string]$cfg['timeout'], [ref]$t) -and $t -ge 1) { $timeoutCfg = $t } }
    $entries = @()
    if ($cfg['route']) {
        foreach ($raw in ([string]$cfg['route'] -split ',')) {
            $r = $raw.Trim(); if (-not $r) { continue }
            $idx = $r.IndexOf(':')
            if ($idx -gt 0) { $entries += @{ P = $r.Substring(0, $idx).Trim().ToLower(); M = $r.Substring($idx + 1).Trim() } }
            else { $entries += @{ P = $r.ToLower(); M = $null } }
        }
    } elseif ($provider -eq 'free') {
        $entries = $FreeRoute
    }
    if ($entries.Count -eq 0) {
        # Legacy single-provider mode: several keys for the provider
        # expand to one spec per account, tried in order (like python).
        $lkeys = @(Get-ProviderKeys $provider $spec)
        if ($lkeys.Count -eq 0 -and $apiKey) { $lkeys = @($apiKey) }
        if ($lkeys.Count -eq 0) { $lkeys = @('') }
        $lto = if ($lkeys.Count -gt 1 -and -not $cfg['timeout']) { 60 } else { $timeoutCfg }
        $lspecs = @()
        for ($i = 0; $i -lt $lkeys.Count; $i++) {
            $acct = if ($lkeys.Count -gt 1) { $i + 1 } else { 0 }
            $lspecs += @{ Provider = $provider; Model = $model; Base = $baseUrl; ApiKey = $lkeys[$i]; Timeout = $lto; EnvName = $spec.Env; Account = $acct }
        }
        $script:RouteSpecs = $lspecs
        return $script:RouteSpecs
    }
    $expanded = @()
    foreach ($e in $entries) {
        if ($e.P -eq 'free' -and -not $e.M) { $expanded += $FreeRoute } else { $expanded += $e }
    }
    $seen = @{}; $uniq = @()
    foreach ($e in $expanded) {
        $k = $e.P + '|' + $e.M
        if (-not $seen.ContainsKey($k)) { $seen[$k] = $true; $uniq += $e }
    }
    $resolved = @()
    foreach ($e in $uniq) {
        $p = $e.P
        switch ($p) { 'chatgpt' { $p = 'openai' } 'claude' { $p = 'anthropic' } 'nim' { $p = 'nvidia' } }
        if (-not $defaults.ContainsKey($p)) { $script:RouteNotes += "route: unknown provider '$($e.P)' skipped"; continue }
        $d = $defaults[$p]
        $keys = @(Get-ProviderKeys $p $d)
        if ($keys.Count -eq 0 -and $uniq.Count -eq 1 -and $cfg['api_key']) { $keys = @([string]$cfg['api_key']) }
        $mdl = if ($e.M) { $e.M } elseif ($cfg['model']) { [string]$cfg['model'] } else { $d.Model }
        if ($p -notin @('demo', 'ollama') -and $keys.Count -eq 0) {
            $script:RouteNotes += "route: ${p}:$mdl skipped (no API key; set ${p}_key=/ ${p}_keys=... in config.txt or $($d.Env))"
            continue
        }
        if ($keys.Count -eq 0) { $keys = @('') }
        $to = if (($uniq.Count -gt 1 -or $keys.Count -gt 1) -and -not $cfg['timeout']) { 60 } else { $timeoutCfg }
        $routeBase = if ($cfg['base_url']) { $baseUrl } else { $d.Base }
        for ($i = 0; $i -lt $keys.Count; $i++) {
            $acct = if ($keys.Count -gt 1) { $i + 1 } else { 0 }
            $resolved += @{ Provider = $p; Model = $mdl; Base = $routeBase; ApiKey = $keys[$i]; Timeout = $to; EnvName = $d.Env; Account = $acct }
        }
    }
    if ($resolved.Count -eq 0) {
        throw ("route: no usable provider/model entries.`n" + (($script:RouteNotes | ForEach-Object { "  - $_" }) -join "`n"))
    }
    $script:RouteSpecs = $resolved
    return $script:RouteSpecs
}

function Invoke-Endpoint([hashtable]$Spec, [object[]]$Messages, [string]$SysOverride) {
    $effectiveSystem = if ($SysOverride) { $SysOverride } else { $systemPrompt }
    $provider = $Spec.Provider; $model = $Spec.Model; $baseUrl = $Spec.Base; $apiKey = $Spec.ApiKey
    if ($provider -eq 'demo') {
        $last = $Messages[-1].content
        return "[demo mode - no API was called]`nYou asked: $last`n`nThis is a pretend answer so you can test the whole loop offline. To get real answers, copy config.example.txt to config.txt in this folder, paste your API key there, set provider=, save, and run again."
    }
    if ($provider -in @('demo', 'ollama')) { $apiKey = '' }
    if ($apiKey -and (Test-PlaceholderKey $apiKey)) { throw "$provider API key is still a placeholder; replace it with a real key." }
    if (-not $apiKey -and $provider -notin @('demo', 'ollama')) { throw "No API key found for $provider ($model). Set $($Spec.EnvName) or ${provider}_key=/ ${provider}_keys=... in config.txt (see config.example.txt)." }
    $temperature = 0.7
    $parsedTemp = 0.0
    $validTemp = $false
    if ($cfg['temperature']) {
        $validTemp = [double]::TryParse([string]$cfg['temperature'], [ref]$parsedTemp)
        if ($validTemp) { $validTemp = -not [double]::IsNaN($parsedTemp) -and -not [double]::IsInfinity($parsedTemp) }
    }
    if ($validTemp) {
        $maxTemp = if ($provider -eq 'anthropic') { 1.0 } else { 2.0 }
        $temperature = [Math]::Max(0.0, [Math]::Min($parsedTemp, $maxTemp))
    }
    $maxTokens = 1024
    $parsedTokens = 0
    if ($cfg['max_tokens'] -and [int]::TryParse([string]$cfg['max_tokens'], [ref]$parsedTokens) -and $parsedTokens -gt 0) {
        $maxTokens = $parsedTokens
    }
    if ($provider -eq 'anthropic') {
        $msgs = foreach ($m in $Messages) { @{ role = $m.role; content = $m.content } }
        $body = @{ model = $model; max_tokens = $maxTokens; system = $effectiveSystem; messages = @($msgs); temperature = $temperature; stream = $false } | ConvertTo-Json -Depth 10
        $resp = Invoke-RestMethod -Method Post -Uri $baseUrl -TimeoutSec $Spec.Timeout `
            -Headers @{ 'x-api-key' = $apiKey; 'anthropic-version' = '2023-06-01' } -ContentType 'application/json' -Body $body
        return (($resp.content | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join '')
    }
    $all = @(@{ role = 'system'; content = $effectiveSystem }) + @($Messages)
    $payload = @{ model = $model; messages = $all; temperature = $temperature; stream = $false }
    if ($cfg['max_tokens']) { $payload['max_tokens'] = $maxTokens }
    # Optional direct-answer mode, kept in sync with chat.py.  NVIDIA NIM
    # uses its chat template; OpenRouter uses its normalized reasoning field.
    $reasoning = ([string]$cfg['reasoning']).Trim().ToLower()
    if ($reasoning -in @('off', 'none', 'false', '0')) { $reasoning = 'none' }
    elseif ($reasoning -in @('on', 'true', 'yes', '1')) { $reasoning = 'on' }
    if ($reasoning -and $reasoning -notin @('none', 'on', 'low', 'minimal', 'medium', 'high', 'xhigh', 'max')) {
        throw 'reasoning must be off/none, on, or an effort: low, minimal, medium, high, xhigh, max'
    }
    if ($reasoning) {
        if ($provider -eq 'nvidia') {
            if ($reasoning -notin @('none', 'on')) { throw 'NVIDIA NIM supports reasoning=off/none or on; use an OpenRouter model for effort levels' }
            $payload['chat_template_kwargs'] = @{ enable_thinking = ($reasoning -eq 'on') }
        } elseif ($provider -eq 'openrouter') {
            if ($reasoning -eq 'on') { $payload['reasoning'] = @{ enabled = $true } }
            else { $payload['reasoning'] = @{ effort = $reasoning } }
        } else {
            throw 'reasoning= is only supported for OpenRouter and NVIDIA NIM'
        }
    }
    $body = $payload | ConvertTo-Json -Depth 10
    $headers = @{}
    if ($apiKey) { $headers['Authorization'] = "Bearer $apiKey" }
    $resp = Invoke-RestMethod -Method Post -Uri "$baseUrl/chat/completions" -TimeoutSec $Spec.Timeout `
        -Headers $headers -ContentType 'application/json' -Body $body
    return $resp.choices[0].message.content
}

# Routed entry point (same name/signature as before): tries each spec in
# the route in order; empty/failed responses fall through to the next.
# Single-spec configs behave exactly as before. Non-streaming, so a
# failed attempt never leaves partial output behind. Account-wide
# failures (401/402/403/429) skip that account's remaining entries;
# unreachable hosts skip the provider (mirrors chat.py).
function Invoke-Chat([object[]]$Messages, [string]$SysOverride) {
    $Messages = @($Messages)
    $maxTurns = 20
    if ($cfg.ContainsKey('max_turns')) {
        $parsedTurns = 0
        if ([int]::TryParse([string]$cfg['max_turns'], [ref]$parsedTurns) -and $parsedTurns -ge 0) {
            $maxTurns = $parsedTurns
        }
    }
    if ($maxTurns -gt 0 -and $Messages.Count -gt $maxTurns) {
        $start = $Messages.Count - $maxTurns
        $Messages = @($Messages[$start..($Messages.Count - 1)])
    }
    # Merge consecutive same-role turns + cap total history size
    # (mirrors chat.py build_messages: some APIs require alternating
    # roles, and a weeks-old chat file must not outgrow every context).
    $merged = @()
    foreach ($m in $Messages) {
        if ($merged.Count -gt 0 -and $merged[-1].role -eq $m.role) {
            $merged[-1].content = $merged[-1].content + "`n`n" + $m.content
        } else { $merged += $m }
    }
    while ($merged.Count -gt 1) {
        $total = 0
        foreach ($m in $merged) { $total += ([string]$m.content).Length }
        if ($total -le 120000) { break }
        $merged = @($merged[1..($merged.Count - 1)])
    }
    while ($merged.Count -gt 0 -and $merged[0].role -eq 'assistant') {
        if ($merged.Count -eq 1) { $merged = @() }
        else { $merged = @($merged[1..($merged.Count - 1)]) }
    }
    for ($i = 0; $i -lt $merged.Count; $i++) {
        $text = [string]$merged[$i].content
        if ($text.Length -gt 120000) {
            $marker = "`n`n[... truncated to fit the context limit ...]"
            $keep = 120000 - $marker.Length
            $head = [int]($keep / 2)
            $tail = $keep - $head
            $merged[$i].content = $text.Substring(0, $head) + $marker + $text.Substring($text.Length - $tail)
        }
    }
    $Messages = $merged
    $specs = @(Resolve-RouteSpecs)
    if (-not $Pipe) {
        foreach ($n in $script:RouteNotes) { Write-Warning $n }
        $script:RouteNotes = @()
    }
    if ($specs.Count -eq 1) { return Invoke-Endpoint $specs[0] $Messages $SysOverride }
    $failures = @($script:RouteNotes | ForEach-Object { "skipped: $_" })
    $deadAccounts = @{}
    $deadProviders = @{}
    foreach ($s in $specs) {
        $who = $s.Provider
        if ($s.Account) { $who = "$($s.Provider) account $($s.Account)" }
        $acctId = "$($s.Provider)|$($s.ApiKey)"
        if ($deadProviders.ContainsKey($s.Provider)) {
            $failures += "${who} ($($s.Model)): skipped (provider unreachable: $($deadProviders[$s.Provider]))"
            continue
        }
        if ($deadAccounts.ContainsKey($acctId)) {
            $failures += "${who} ($($s.Model)): skipped (same account already failed: $($deadAccounts[$acctId]))"
            continue
        }
        try {
            $ans = Invoke-Endpoint $s $Messages $SysOverride
            if ($ans -and ([string]$ans).Trim()) { return $ans }
            $failures += "${who} ($($s.Model)): empty response"
        } catch {
            $emsg = $_.Exception.Message
            if ($emsg -match '\b(401|402|403|429)\b') { $deadAccounts[$acctId] = $emsg }
            elseif ($emsg -match 'could not be resolved|Unable to connect') { $deadProviders[$s.Provider] = $emsg }
            $failures += "${who} ($($s.Model)): $emsg"
        }
    }
    throw "All route entries failed:`n" + (($failures | ForEach-Object { "  - $_" }) -join "`n")
}

# --- pipe mode (VSCode extension): JSON in on stdin, JSONL out ---------
function Get-RequestString([object]$Request, [string]$Name) {
    $property = $Request.PSObject.Properties[$Name]
    if ($null -eq $property -or $null -eq $property.Value) { return '' }
    if ($property.Value -isnot [string]) { throw "Pipe field '$Name' must be a string." }
    return [string]$property.Value
}

function Remove-CodeFences([string]$Answer) {
    $normalized = $Answer.Replace("`r`n", "`n").Replace("`r", "`n")
    $a = $normalized.Trim()
    if (-not $a.StartsWith('```')) { return $normalized }
    $languages = @('python','py','javascript','js','typescript','ts','bash','sh','shell',
                   'json','html','xml','cpp','c','java','go','rust','ruby','sql','text',
                   'plaintext','markdown','md','yaml','yml','php','csharp','cs','swift','kotlin','lua','r')
    $nlIdx = $a.IndexOf("`n")
    if ($nlIdx -ge 0) {
        $first = $a.Substring(0, $nlIdx).Trim()
        $rest = $a.Substring($nlIdx + 1)
        if ($first.Length -gt 6 -and $first.EndsWith('```')) {
            $a = $first.Substring(3, $first.Length - 6).Trim()
            if ($rest) { $a += "`n" + $rest }
        } elseif ($rest.Trim()) {
            $a = $rest
        } else {
            $body = $first.Substring(3).Trim()
            $parts = @($body -split '\s+', 2)
            if ($parts.Count -eq 2 -and $languages -contains $parts[0].ToLower()) { $a = $parts[1] }
            elseif ($parts.Count -eq 1 -and $languages -contains $parts[0].ToLower()) { $a = '' }
            else { $a = $body }
            if ($rest) { $a += "`n" + $rest }
        }
    } else {
        $body = $a.Substring(3)
        if ($body.EndsWith('```') -and $body.Length -ge 3) { $body = $body.Substring(0, $body.Length - 3) }
        $body = $body.Trim()
        $parts = @($body -split '\s+', 2)
        if ($parts.Count -eq 2 -and $languages -contains $parts[0].ToLower()) { $body = $parts[1] }
        elseif ($parts.Count -eq 1 -and $languages -contains $parts[0].ToLower()) { $body = '' }
        $a = $body
    }
    if ($a.TrimEnd().EndsWith('```')) {
        $a = $a.TrimEnd()
        $a = $a.Substring(0, $a.Length - 3)
    }
    return $a.TrimEnd()
}

# --- pipe mode (VSCode extension): JSON in on stdin, JSONL out ---------
if ($Pipe) {
    try {
        $raw = [Console]::In.ReadToEnd()
        $req = $raw | ConvertFrom-Json
        if ($null -eq $req -or $req -is [System.Array] -or $req -is [string] -or $req -is [ValueType]) {
            throw 'Pipe request must be a JSON object.'
        }
        $mode = Get-RequestString $req 'mode'
        if (-not $mode) { $mode = 'pending' }
        if ($mode -notin @('pending', 'text', 'complete')) { throw "Unknown pipe mode '$mode'." }
        $content = Get-RequestString $req 'content'
        $sysOverride = $null
        $messages = @()
        if ($mode -eq 'complete') {
            $sysOverride = 'You are a code completion engine inside a text editor. Output ONLY the completed code: no explanations, no markdown fences, no commentary. Match the style and indentation of the surrounding code.'
            $instr = Get-RequestString $req 'instruction'
            if (-not $instr.Trim()) { $instr = 'Complete the code.' }
            if ($instr.Length -gt 4000) { $instr = $instr.Substring(0, 4000) }
            $parts = @()
            $fileName = Get-RequestString $req 'fileName'
            if ($fileName.Length -gt 500) { $fileName = $fileName.Substring(0, 500) }
            if ($fileName) { $parts += "File: $fileName" }
            $parts += "Instruction: $instr"
            $codeBefore = Get-RequestString $req 'codeBefore'
            if ($codeBefore.Length -gt 8000) { $codeBefore = $codeBefore.Substring($codeBefore.Length - 8000) }
            $selText = Get-RequestString $req 'selection'
            if ($selText.Length -gt 12000) { $selText = $selText.Substring(0, 6000) + "`n# ... [selection truncated] ...`n" + $selText.Substring($selText.Length - 6000) }
            $codeAfter = Get-RequestString $req 'codeAfter'
            if ($codeAfter.Length -gt 4000) { $codeAfter = $codeAfter.Substring(0, 4000) }
            if ($codeBefore) { $parts += "--- code before the cursor/selection ---`n$codeBefore" }
            if ($selText) { $parts += "--- code to complete or rewrite ---`n$selText" }
            else { $parts += "--- code to continue from the cursor ---`n(output code that continues immediately from here)" }
            if ($codeAfter) { $parts += "--- code after (context only; do not repeat it) ---`n$codeAfter" }
            $parts += 'Output only the code, nothing else.'
            $messages = @(@{ role = 'user'; content = ($parts -join "`n`n") })
        } elseif ($mode -eq 'text') {
            $question = Get-RequestString $req 'text'
            if (-not $question.Trim()) { throw 'text/question is empty' }
            foreach ($t in @(Get-Turns $content)) { $messages += @{ role = $t.Role; content = $t.Text } }
            $messages += @{ role = 'user'; content = $question.Trim() }
        } else {
            $turns2 = @(Get-Turns $content)
            if ($turns2.Count -eq 0 -or $turns2[-1].Role -ne 'user') { throw "No unanswered Q: found in this file. Add a line like 'Q: your question' first." }
            foreach ($t in $turns2) { $messages += @{ role = $t.Role; content = $t.Text } }
        }
        $answer = [string](Invoke-Chat $messages $sysOverride)
        if ($mode -eq 'complete') {
            # Completion is source code, not chat protocol; marker-like
            # lines must remain byte-for-byte code (apart from fences/EOLs).
            $answer = Remove-CodeFences $answer
        } else {
            $answer = Neutralize-MarkerLines $answer
        }
        if (-not $answer.Trim()) { throw 'empty response from the model' }
        @{ type = 'delta'; text = $answer } | ConvertTo-Json -Compress
        @{ type = 'done' } | ConvertTo-Json -Compress
    } catch {
        @{ type = 'error'; message = $_.Exception.Message } | ConvertTo-Json -Compress
        exit 1
    }
    exit 0
}

# --- main ---------------------------------------------------------------
if ($textProvided -and -not $Text.Trim()) { throw '--Text is empty.' }
if (-not $File -and -not $textProvided) { throw "Usage: chat.ps1 [-Text QUESTION] chat.txt" }

$content = ''
if ($File) {
    if (-not (Test-Path -LiteralPath $File)) {
        if (-not $textProvided) { throw "file not found: $File" }
    } else {
        try { $content = Get-Content -LiteralPath $File -Raw -Encoding UTF8 }
        catch { throw "cannot read ${File}: $($_.Exception.Message)" }
    }
}
if ($null -eq $content) { $content = '' }
$nl = if ($content.Contains("`r`n")) { "`r`n" } else { "`n" }
$turns = @(Get-Turns $content)

$extCommentPrefix = @{
    '.py'='# '; '.pyw'='# '; '.pyi'='# '; '.sh'='# '; '.bash'='# '; '.zsh'='# '; '.ksh'='# '
    '.ps1'='# '; '.psm1'='# '; '.psd1'='# '; '.rb'='# '; '.pl'='# '; '.pm'='# '; '.r'='# '
    '.yaml'='# '; '.yml'='# '; '.js'='// '; '.mjs'='// '; '.cjs'='// '; '.ts'='// '; '.tsx'='// '; '.jsx'='// '
    '.java'='// '; '.c'='// '; '.cc'='// '; '.cpp'='// '; '.cxx'='// '; '.h'='// '; '.hh'='// '; '.hpp'='// '; '.hxx'='// '
    '.cs'='// '; '.go'='// '; '.rs'='// '; '.php'='// '; '.swift'='// '; '.kt'='// '; '.scala'='// '
    '.sql'='-- '; '.lua'='-- '; '.hs'='-- '; '.html'='<!-- '; '.htm'='<!-- '; '.xml'='<!-- '
}
function Get-DefaultCommentPrefix([string]$Path) {
    $ext = [System.IO.Path]::GetExtension($Path).ToLower()
    if ($extCommentPrefix.ContainsKey($ext)) { return $extCommentPrefix[$ext] }
    if (-not $ext) {
        $basename = [System.IO.Path]::GetFileName($Path).ToLower()
        if ($basename -in @('dockerfile', 'containerfile', 'makefile', 'gnumakefile')) { return '# ' }
    }
    return ''
}

$cp = ''
$messages = @()
if ($textProvided) {
    for ($i = $turns.Count - 1; $i -ge 0; $i--) {
        if ($turns[$i].Prefix) { $cp = $turns[$i].Prefix; break }
    }
    if (-not $cp -and $File) { $cp = Get-DefaultCommentPrefix $File }
    $safeText = Neutralize-MarkerLines $Text.Trim()
    $prefix = ''
    if ($content -and -not $content.EndsWith($nl + $nl)) {
        $prefix = if ($content.EndsWith($nl)) { $nl } else { $nl + $nl }
    }
    $prefix += (Question-Marker $cp $safeText $nl) + $nl + $nl + (Opening-Answer-Marker $cp)
    foreach ($t in $turns) { $messages += @{ role = $t.Role; content = $t.Text } }
    $messages += @{ role = 'user'; content = $safeText }
} else {
    if ($turns.Count -eq 0 -or $turns[-1].Role -ne 'user') {
        if ($IfPending) { exit 0 }
        throw "Nothing to answer: no unanswered 'Q:' found in $File. Type a question after 'Q:' first."
    }
    $cp = if ($turns[-1].Prefix) { $turns[-1].Prefix } else { '' }
    if (-not $cp -and $File) {
        $codePrefix = Get-DefaultCommentPrefix $File
        if ($codePrefix) {
            $hint = $codePrefix.Trim()
            throw "Use '$hint Q: ...' for the question in this code file; a bare Q: is only valid in text/Markdown files."
        }
    }
    $prefix = ''
    if ($content -and -not $content.EndsWith($nl + $nl)) {
        $prefix = if ($content.EndsWith($nl)) { $nl } else { $nl + $nl }
    }
    $prefix += Opening-Answer-Marker $cp
    foreach ($t in $turns) { $messages += @{ role = $t.Role; content = $t.Text } }
}

if (-not $File) {
    try { Write-Output (Invoke-Chat $messages); exit 0 }
    catch { Write-Error $_.Exception.Message; exit 1 }
}

$headAppended = $false
$answerAppended = $false
try {
    Append-Text $File $prefix
    $headAppended = $true
    $rawAnswer = Invoke-Chat $messages
    $answer = if ($null -eq $rawAnswer) { '' } else { ([string]$rawAnswer).TrimEnd() }
    if (-not $answer.Trim()) { $answer = '(empty response from the model)' }
    $formatted = Format-Answer $answer $cp $nl
    Append-Text $File $formatted
    $answerAppended = $true
    Append-Text $File ($nl + $nl + (Complete-Marker $cp 'Q'))
    Write-Output "Answered in $File via $provider ($model)"
} catch {
    # Invoke-Chat is non-streaming, so an error before the answer append
    # leaves only the opening A: head.  Close an HTML head before adding the
    # formatted multiline error and a fresh Q: scaffold.
    $suffix = Get-CommentSuffix $cp
    if ($headAppended -and -not $answerAppended -and $suffix) {
        try { Append-Text $File $suffix } catch {}
    }
    $safeError = Neutralize-MarkerLines $_.Exception.Message
    $errorBlock = Format-CommentBlock ("(error: $safeError)") $cp $nl
    try { Append-Text $File ($nl + $nl + $errorBlock + $nl + $nl + (Complete-Marker $cp 'Q')) } catch {}
    throw
}
