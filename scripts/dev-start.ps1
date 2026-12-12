$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Backend venv not found at $PythonExe"
}

# Build before stopping the running service; never start with a stale dist.
& (Join-Path $PSScriptRoot "build-frontend.ps1")

# A leftover backend on 8380 keeps serving stale code and looks like "code changed but nothing happened".
$listeners = Get-NetTCPConnection -LocalPort 8380 -State Listen -ErrorAction SilentlyContinue
if ($listeners) {
    foreach ($ownerId in ($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
        $cmd = if ($info) { [string]$info.CommandLine } else { "" }
        if ($cmd -match "uvicorn\s+app\.main:app") {
            Write-Host "[info] stopping previous backend on 8380 (PID $ownerId)" -ForegroundColor Yellow
            Stop-Process -Id $ownerId -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 1
        }
        else {
            Write-Host "[blocked] 8380 is already in use by PID $ownerId" -ForegroundColor Yellow
            if ($cmd) { Write-Host "          $cmd" -ForegroundColor DarkGray }
            throw "Port 8380 is held by a non-backend process. Free it before starting."
        }
    }
}

& (Join-Path $PSScriptRoot "pg-start.ps1")
if ($LASTEXITCODE -ne 0) { throw "Failed to start local PostgreSQL" }

Push-Location $BackendDir
try {
    & $PythonExe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic upgrade failed" }
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port 8380
} finally {
    Pop-Location
}
