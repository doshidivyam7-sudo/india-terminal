# Turns India Terminal autostart at login back on
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'India Terminal.vbs'
$saved   = Join-Path $PSScriptRoot 'autostart_backup\India Terminal.vbs'
if (Test-Path $saved) { Move-Item $saved $startup -Force; 'Startup shortcut restored' }
$ollama = Join-Path $PSScriptRoot 'autostart_backup\Ollama.lnk'
if (Test-Path $ollama) { Move-Item $ollama (Join-Path ([Environment]::GetFolderPath('Startup')) 'Ollama.lnk') -Force; 'Ollama shortcut restored' }
if (Get-ScheduledTask -TaskName 'India Terminal' -ErrorAction SilentlyContinue) {
    Enable-ScheduledTask -TaskName 'India Terminal' | Out-Null
    'Login task: ' + (Get-ScheduledTask -TaskName 'India Terminal').State
}
