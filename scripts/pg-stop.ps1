param(
    [string]$PgBin = "D:\CoffeeBearLocal\pgsql\bin"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PgData = Join-Path $RepoRoot ".local\pgdata"
$pgctl = Join-Path $PgBin "pg_ctl.exe"

if (Test-Path (Join-Path $PgData "postmaster.pid")) {
    & $pgctl -D $PgData stop -m fast
} else {
    Write-Host "PostgreSQL is not running."
}
