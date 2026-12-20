# Starts Ollama (the local AI) if it is not already running, and pulls the terminal's model if missing.
# serve.bat calls this each time it (re)starts the server. Safe to run any number of times.
$ErrorActionPreference = 'SilentlyContinue'
$url = 'http://127.0.0.1:11434'
$model = 'qwen3:4b-instruct'
$cfg = Join-Path $PSScriptRoot 'data\ai_settings.json'
if (Test-Path $cfg) {
    $s = Get-Content $cfg -Raw | ConvertFrom-Json
    if ($s.url) { $url = $s.url.TrimEnd('/') }
    if ($s.model) { $model = $s.model }
}

function Test-Ollama { try { Invoke-RestMethod -TimeoutSec 3 "$url/api/tags" } catch { $null } }

$tags = Test-Ollama
if (-not $tags) {
    $dir = Join-Path $env:LOCALAPPDATA 'Programs\Ollama'
    $app = Join-Path $dir 'ollama app.exe'
    $cli = Join-Path $dir 'ollama.exe'
    if (-not (Test-Path $cli)) { $cli = (Get-Command ollama -ErrorAction SilentlyContinue).Source }
    if (Test-Path $app) { Start-Process $app }
    elseif ($cli) { Start-Process $cli -ArgumentList 'serve' -WindowStyle Hidden }
    else { 'Ollama is not installed: get it from https://ollama.com/download'; exit 1 }
    for ($i = 0; $i -lt 30 -and -not $tags; $i++) { Start-Sleep 2; $tags = Test-Ollama }
    if (-not $tags) { 'Ollama did not come up within 60 s'; exit 1 }
}
'Ollama running at ' + $url

if ($tags.models.name -notcontains $model) {
    'Pulling ' + $model + ' (one-time download)'
    $body = @{ model = $model; stream = $false } | ConvertTo-Json
    Invoke-RestMethod -Method Post -TimeoutSec 3600 "$url/api/pull" -Body $body -ContentType 'application/json' | Out-Null
}
