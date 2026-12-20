# Turns off India Terminal autostart at login (reversible: see autostart_on.ps1)
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'India Terminal.vbs'
$backup  = Join-Path $PSScriptRoot 'autostart_backup'
if (Test-Path $startup) {
    New-Item -ItemType Directory -Force $backup | Out-Null
    Move-Item $startup (Join-Path $backup 'India Terminal.vbs') -Force
    'Startup shortcut moved to autostart_backup'
} else { 'Startup shortcut: not present' }
$t = Get-ScheduledTask -TaskName 'India Terminal' -ErrorAction SilentlyContinue
if ($t) { Disable-ScheduledTask -TaskName 'India Terminal' | Out-Null; 'Login task: ' + (Get-ScheduledTask -TaskName 'India Terminal').State }
else { 'Login task: not present' }
'Startup shortcut still there: ' + (Test-Path $startup)
