$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Backend venv not found at $PythonExe"
}

& (Join-Path $PSScriptRoot "pg-start.ps1")
if ($LASTEXITCODE -ne 0) { throw "Failed to start local PostgreSQL" }

Push-Location $BackendDir
try {
    & $PythonExe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic upgrade failed" }
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port 8380 --reload
} finally {
    Pop-Location
}
