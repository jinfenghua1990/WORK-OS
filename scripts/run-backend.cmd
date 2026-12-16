@echo off
REM Work-OS 2.0 backend launcher for the WorkOS-8380-Backend scheduled task.
REM 1) exit early when 8380 already healthy (avoids port war / log spam)
REM 2) validate shared cloud targets, then run uvicorn; no local database or migrations
setlocal
for %%I in ("%~dp0..") do set "REPO=%%~fI"
if not exist "%REPO%\.local" mkdir "%REPO%\.local"
set "LOG=%REPO%\.local\uvicorn-task.log"

curl -sf --max-time 2 http://127.0.0.1:8380/api/v1/health >NUL 2>&1
if not errorlevel 1 (
  echo [%date% %time%] 8380 already healthy, watchdog skip >> "%LOG%"
  exit /b 0
)

echo [%date% %time%] 8380 unhealthy, starting backend >> "%LOG%"

if not exist "%REPO%\frontend\dist\index.html" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%REPO%\scripts\build-frontend.ps1" >> "%LOG%" 2>&1
  if errorlevel 1 goto failed
)

cd /d "%REPO%\backend"
".venv\Scripts\python.exe" -c "from app.core.config import get_settings; from app.core.deployment_targets import validate_live_runtime; validate_live_runtime(get_settings())" >> "%LOG%" 2>&1
if errorlevel 1 goto failed

".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8380 >> "%LOG%" 2>&1
exit /b %errorlevel%

:failed
echo [%date% %time%] launcher aborted, see log >> "%LOG%"
exit /b 1
