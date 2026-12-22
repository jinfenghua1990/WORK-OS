$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$Port = 8086

if (-not (Test-Path $PythonExe)) {
    throw "Backend venv not found at $PythonExe"
}

# Build before stopping the running service; never start with a stale dist.
& (Join-Path $PSScriptRoot "build-frontend.ps1")

# A leftover backend on 8086 keeps serving stale code and looks like "code changed but nothing happened".
$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listeners) {
    foreach ($ownerId in ($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
        $cmd = if ($info) { [string]$info.CommandLine } else { "" }
        if ($cmd -match "uvicorn\s+app\.main:app") {
            Write-Host "[info] stopping previous backend on $Port (PID $ownerId)" -ForegroundColor Yellow
            Stop-Process -Id $ownerId -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 1
        }
        else {
            Write-Host "[blocked] $Port is already in use by PID $ownerId" -ForegroundColor Yellow
            if ($cmd) { Write-Host "          $cmd" -ForegroundColor DarkGray }
            throw "Port $Port is held by a non-backend process. Free it before starting."
        }
    }
}

Push-Location $BackendDir
try {
    & $PythonExe -c "from app.core.config import get_settings; from app.core.deployment_targets import validate_live_runtime; validate_live_runtime(get_settings())"
    if ($LASTEXITCODE -ne 0) { throw "Cloud database/R2 configuration invalid; no local fallback" }
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port $Port
} finally {
    Pop-Location
}
