# Run the local Work-OS backend outside the terminal that launched it.
# Manual/alternative launcher; the logon task "WorkOS-8086-Backend" runs
# pythonw.exe scripts\run_8086_service.pyw directly via the single guarded launcher.
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogFile = Join-Path $RepoRoot ".local\backend-service.log"
$StdoutLog = Join-Path $RepoRoot ".local\backend-service.out.log"
$StderrLog = Join-Path $RepoRoot ".local\backend-service.err.log"
$LogDir = Split-Path -Parent $LogFile
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Append-Utf8Log([string]$Path, [string]$Message) {
    $enc = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::AppendAllText($Path, "$Message`r`n", $enc)
}

function Write-ServiceLog([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Append-Utf8Log $LogFile $line
}

Write-ServiceLog "launcher started (pid=$PID)"
$exitCode = 1
try {
    $arguments = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", (Join-Path $PSScriptRoot "dev-start.ps1")
    )
    $process = Start-Process `
        -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -ArgumentList $arguments `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog `
        -PassThru `
        -Wait
    $exitCode = $process.ExitCode
}
catch {
    Write-ServiceLog "launcher error: $($_.Exception.Message)"
    $exitCode = 1
}
Write-ServiceLog "dev-start exited (code=$exitCode)"
exit $exitCode
