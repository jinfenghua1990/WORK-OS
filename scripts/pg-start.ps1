param(
    [string]$PgBin = "D:\CoffeeBearLocal\pgsql\bin",
    [int]$Port = 5439,
    [string]$User = "workos"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PgData = Join-Path $RepoRoot ".local\pgdata"
$LogFile = Join-Path $RepoRoot ".local\pg.log"

if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
    & (Join-Path $PSScriptRoot "pg-init.ps1") -PgBin $PgBin -Port $Port
    exit $LASTEXITCODE
}

$pgctl = Join-Path $PgBin "pg_ctl.exe"
$pgisready = Join-Path $PgBin "pg_isready.exe"

& $pgisready -h 127.0.0.1 -p $Port -U $User -d postgres -q
if ($LASTEXITCODE -eq 0) {
    Write-Host "PostgreSQL already running on 127.0.0.1:$Port"
    exit 0
}

$pidFile = Join-Path $PgData "postmaster.pid"
if (Test-Path $pidFile) {
    $oldPid = (Get-Content $pidFile -First 1).Trim()
    if ($oldPid -and -not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
        Remove-Item $pidFile -Force
    }
}

& $pgctl -D $PgData -l $LogFile -o "-p $Port -h 127.0.0.1" start
if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed" }
& $pgisready -h 127.0.0.1 -p $Port -U $User -d postgres
