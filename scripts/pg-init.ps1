param(
    [string]$PgBin = "D:\CoffeeBearLocal\pgsql\bin",
    [int]$Port = 5439,
    [string]$User = "workos",
    [string]$Password = "workos_local_dev"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LocalRoot = Join-Path $RepoRoot ".local"
$PgData = Join-Path $LocalRoot "pgdata"
$LogFile = Join-Path $LocalRoot "pg.log"

if (-not (Test-Path (Join-Path $PgBin "initdb.exe"))) {
    throw "PostgreSQL binaries not found at: $PgBin"
}

New-Item -ItemType Directory -Path $LocalRoot -Force | Out-Null

$initdb = Join-Path $PgBin "initdb.exe"
$pgctl = Join-Path $PgBin "pg_ctl.exe"
$pgisready = Join-Path $PgBin "pg_isready.exe"
$psql = Join-Path $PgBin "psql.exe"

if (-not (Test-Path (Join-Path $PgData "PG_VERSION"))) {
    Write-Host "Initializing fresh PostgreSQL cluster at $PgData ..."
    & $initdb -D $PgData -U $User -E UTF8 --no-locale -A trust
    if ($LASTEXITCODE -ne 0) { throw "initdb failed with exit code $LASTEXITCODE" }

    $autoConf = Join-Path $PgData "postgresql.auto.conf"
    $confLines = @(
        "listen_addresses = '127.0.0.1'",
        "port = $Port",
        "max_connections = 100",
        "timezone = 'Asia/Shanghai'"
    )
    [System.IO.File]::WriteAllLines($autoConf, $confLines, [System.Text.UTF8Encoding]::new($false))
}

& $pgisready -h 127.0.0.1 -p $Port -U $User -d postgres -q
if ($LASTEXITCODE -ne 0) {
    Write-Host "Starting PostgreSQL on 127.0.0.1:$Port ..."
    & $pgctl -D $PgData -l $LogFile -o "-p $Port -h 127.0.0.1" start
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed with exit code $LASTEXITCODE" }
}

for ($i = 0; $i -lt 30; $i++) {
    & $pgisready -h 127.0.0.1 -p $Port -U $User -d postgres -q
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Milliseconds 300
}
& $pgisready -h 127.0.0.1 -p $Port -U $User -d postgres
if ($LASTEXITCODE -ne 0) { throw "PostgreSQL did not become ready on port $Port" }

$env:PGPASSWORD = $Password
& $psql -h 127.0.0.1 -p $Port -U $User -d postgres -v ON_ERROR_STOP=1 -c "ALTER USER $User WITH PASSWORD '$Password';" | Out-Null

foreach ($db in @("workos_v2", "workos_v2_test")) {
    $exists = & $psql -h 127.0.0.1 -p $Port -U $User -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db';"
    if ($exists -ne "1") {
        Write-Host "Creating empty database: $db"
        & $psql -h 127.0.0.1 -p $Port -U $User -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE $db OWNER $User ENCODING 'UTF8';" | Out-Null
    } else {
        Write-Host "Database already exists: $db"
    }
}

Write-Host "Local PostgreSQL ready at 127.0.0.1:$Port (workos_v2, workos_v2_test)"
