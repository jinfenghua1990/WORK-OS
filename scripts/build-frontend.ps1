$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$Npm = (Get-Command npm.cmd -ErrorAction Stop).Source

Push-Location $FrontendDir
try {
    & $Npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed" }
    & $Npm run build
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path "dist/index.html")) { throw "Frontend build failed" }
} finally {
    Pop-Location
}
