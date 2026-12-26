$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$Port = 8086
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    $match = Select-String -Path $EnvFile -Pattern '^\s*APP_PORT\s*=\s*["'']?(\d+)["'']?' | Select-Object -First 1
    if ($match) {
        $candidate = [int]$match.Matches[0].Groups[1].Value
        if ($candidate -ge 1 -and $candidate -le 65535) { $Port = $candidate }
    }
}

if (-not (Test-Path $PythonExe)) {
    throw "Backend venv not found at $PythonExe"
}

# Build before stopping the running service; never start with a stale dist.
& (Join-Path $PSScriptRoot "build-frontend.ps1")

# A leftover backend on $Port keeps serving stale code and looks like "code changed but nothing happened".
$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listeners) {
    foreach ($ownerId in ($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
        $cmd = if ($info) { [string]$info.CommandLine } else { "" }
        if ($cmd -match "uvicorn\s+app\.main:app|run_8086_service\.pyw") {
            Write-Host "[info] stopping previous backend on $Port (PID $ownerId)" -ForegroundColor Yellow
            Stop-Process -Id $ownerId -Force -ErrorAction SilentlyContinue
        }
        else {
            Write-Host "[blocked] $Port is already in use by PID $ownerId" -ForegroundColor Yellow
            if ($cmd) { Write-Host "          $cmd" -ForegroundColor DarkGray }
            throw "Port $Port is held by a non-backend process. Free it before starting."
        }
    }
    # Multiple PIDs can hold the same port; wait until all of them have released it.
    $released = $false
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            $released = $true
            break
        }
    }
    if (-not $released) { throw "Port $Port is still in use after stopping previous backend processes." }
}

Push-Location $BackendDir
try {
    & $PythonExe -c "from app.core.config import get_settings; from app.core.deployment_targets import validate_live_runtime; validate_live_runtime(get_settings())"
    if ($LASTEXITCODE -ne 0) { throw "Cloud database/R2 configuration invalid; no local fallback" }
    # Always go through the single guarded launcher; never bind the port directly.
    & $PythonExe (Join-Path $RepoRoot "scripts\run_8086_service.pyw")
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
