$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$LogDir = Join-Path $RepoRoot ".local"
$StdoutLog = Join-Path $LogDir "uvicorn-service.out.log"
$StderrLog = Join-Path $LogDir "uvicorn-service.err.log"
$TaskLog = Join-Path $LogDir "uvicorn-task.log"
$Port = 8086
$HealthUrl = "http://127.0.0.1:$Port/api/v1/health"

if (-not (Test-Path $PythonExe)) {
    throw "Backend virtual environment not found at $PythonExe"
}

try {
    $health = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 10 -UseBasicParsing
    if ($health.StatusCode -eq 200) { exit 0 }
} catch {
    # Start the backend below when the local health endpoint is unavailable.
}

function Append-Utf8Log([string]$Path, [string]$Message) {
    $enc = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::AppendAllText($Path, "$Message`r`n", $enc)
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
Append-Utf8Log $TaskLog ("[{0}] {1} unhealthy, starting hidden backend" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Port)

Push-Location $BackendDir
try {
    & $PythonExe -c "from app.core.config import get_settings; from app.core.deployment_targets import validate_live_runtime; validate_live_runtime(get_settings())"
    if ($LASTEXITCODE -ne 0) { throw "Cloud database/R2 configuration invalid; no local fallback" }

    Start-Process -FilePath $PythonExe -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port") -WorkingDirectory $BackendDir -WindowStyle Hidden -RedirectStandardOutput $StdoutLog -RedirectStandardError $StderrLog | Out-Null
} finally {
    Pop-Location
}
