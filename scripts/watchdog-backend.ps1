$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$LogDir = Join-Path $RepoRoot ".local"
$TaskLog = Join-Path $LogDir "uvicorn-task.log"
$Port = 8086
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    $match = Select-String -Path $EnvFile -Pattern '^\s*APP_PORT\s*=\s*["'']?(\d+)["'']?' | Select-Object -First 1
    if ($match) {
        $candidate = [int]$match.Matches[0].Groups[1].Value
        if ($candidate -ge 1 -and $candidate -le 65535) { $Port = $candidate }
    }
}
$HealthUrl = "http://127.0.0.1:$Port/api/v1/health"

if (-not (Test-Path $PythonExe)) {
    throw "Backend virtual environment not found at $PythonExe"
}

function Test-Health {
    try {
        $health = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 30 -UseBasicParsing
        return $health.StatusCode -eq 200
    } catch {
        return $false
    }
}

# Two consecutive failed probes avoid a slow remote DB query triggering a restart.
if ((Test-Health) -or (Test-Health)) { exit 0 }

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

    $Launcher = Join-Path $RepoRoot "scripts\run_8086_service.pyw"
    $PythonW = Join-Path $BackendDir ".venv\Scripts\pythonw.exe"
    if (-not (Test-Path $PythonW)) { $PythonW = $PythonExe }
    Start-Process -FilePath $PythonW -ArgumentList @("`"$Launcher`"") -WorkingDirectory $RepoRoot -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 10; $i++) {
        Start-Sleep -Seconds 2
        if (Test-Health) { break }
    }
} finally {
    Pop-Location
}
