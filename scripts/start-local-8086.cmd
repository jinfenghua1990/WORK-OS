@echo off
setlocal
REM Delegates to the single Work-OS launcher; never binds 8086 directly.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0watchdog-backend.ps1"
exit /b %errorlevel%
