@echo off
REM Work-OS local backend launcher; delegates to the single watchdog/launcher path.
setlocal
for %%I in ("%~dp0..") do set "REPO=%%~fI"
if not exist "%REPO%\.local" mkdir "%REPO%\.local"
powershell -NoProfile -ExecutionPolicy Bypass -File "%REPO%\scripts\watchdog-backend.ps1"
exit /b %errorlevel%
