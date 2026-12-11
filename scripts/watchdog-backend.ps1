$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$LogDir = Join-Path $RepoRoot ".local"
$StdoutLog = Join-Path $LogDir "uvicorn-service.out.log"
$StderrLog = Join-Path $LogDir "uvicorn-service.err.log"
$TaskLog = Join-Path $LogDir "uvicorn-task.log"
$MigrationOut = Join-Path $LogDir "alembic-watchdog.out.log"
$MigrationErr = Join-Path $LogDir "alembic-watchdog.err.log"

if (-not (Test-Path $PythonExe)) {
    throw "Backend virtual environment not found at $PythonExe"
}

try {
    $health = Invoke-WebRequest -Uri "http://127.0.0.1:8380/api/v1/health" -TimeoutSec 3 -UseBasicParsing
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
Append-Utf8Log $TaskLog ("[{0}] 8380 unhealthy, starting hidden backend" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))

$PowerShellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$pgOut = & $PowerShellExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "pg-start.ps1") 2>&1
foreach ($line in $pgOut) {
    Append-Utf8Log $TaskLog ([string]$line)
}
if ($LASTEXITCODE -ne 0) {
    throw "Failed to start local PostgreSQL"
}

Push-Location $BackendDir
try {
    $migration = Start-Process -FilePath $PythonExe -ArgumentList @("-m", "alembic", "upgrade", "head") -WorkingDirectory $BackendDir -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $MigrationOut -RedirectStandardError $MigrationErr
    if ($migration.ExitCode -ne 0) { throw "Alembic migration failed with exit code $($migration.ExitCode)" }

    Start-Process -FilePath $PythonExe -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8380") -WorkingDirectory $BackendDir -WindowStyle Hidden -RedirectStandardOutput $StdoutLog -RedirectStandardError $StderrLog | Out-Null
} finally {
    Pop-Location
}
