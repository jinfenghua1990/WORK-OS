@echo off
setlocal
cd /d "%~dp0..\backend" || exit /b 1
powershell.exe -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8086 -State Listen -ErrorAction SilentlyContinue) {exit 1} else {exit 0}"
if errorlevel 1 (
  echo Port 8086 is already in use. No service was changed.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8086
if errorlevel 1 pause
