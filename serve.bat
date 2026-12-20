@echo off
rem Runs the India Terminal server and restarts it if it ever stops.
cd /d "%~dp0"
:loop
rem keep the log small: roll it over once it passes 25 MB
for %%F in ("data\server.log") do if %%~zF GTR 26214400 (
  if exist "data\server.old.log" del "data\server.old.log"
  move /y "data\server.log" "data\server.old.log" >nul
)
rem start the local AI (Ollama) alongside the server, in the background so the server is not held up
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0start_ollama.ps1" >> "data\ollama_start.log" 2>&1
".venv\Scripts\python.exe" -m uvicorn backend.app:app --host 127.0.0.1 --port 8787 --no-access-log >> "data\server.log" 2>&1
timeout /t 5 /nobreak >nul
goto loop
