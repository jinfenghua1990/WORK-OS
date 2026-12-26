param([switch]$ForceInstall)
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$Npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$LockFile = Join-Path $FrontendDir "package-lock.json"
$InstalledLock = Join-Path $FrontendDir "node_modules\.package-lock.json"

function Test-DependenciesFresh {
    if (-not (Test-Path $InstalledLock) -or -not (Test-Path $LockFile)) { return $false }
    return (Get-Item $InstalledLock).LastWriteTimeUtc -ge (Get-Item $LockFile).LastWriteTimeUtc
}

Push-Location $FrontendDir
try {
    if ($ForceInstall -or $env:WORK_OS_FORCE_NPM_CI -eq "1" -or -not (Test-DependenciesFresh)) {
        & $Npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed" }
    }
    else {
        Write-Host "[info] frontend dependencies up to date; skipping npm ci" -ForegroundColor DarkGray
    }
    & $Npm run build
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path "dist/index.html")) { throw "Frontend build failed" }
} finally {
    Pop-Location
}
