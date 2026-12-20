@echo off
rem Starts the India Terminal (if it is not already running) and opens it in your browser.
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8787/api/alerts | Out-Null; exit 0 } catch { exit 1 }"
if errorlevel 1 (
  wscript "%~dp0run_hidden.vbs"
  timeout /t 25 /nobreak >nul
)
start "" http://localhost:8787
