param([switch]$ServerOnly)
$ErrorActionPreference = 'Stop'
$taskPidFile = Join-Path $PSScriptRoot 'data\server.pid'
if (Test-Path -LiteralPath $taskPidFile) {
    $taskServerPid = [int](Get-Content -LiteralPath $taskPidFile)
    $taskProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $taskServerPid"
    $taskExpected = Join-Path $PSScriptRoot 'run_server.py'
    if ($taskProcess -and $taskProcess.CommandLine.Contains($taskExpected)) { Stop-Process -Id $taskServerPid -ErrorAction SilentlyContinue }
}
if (-not $ServerOnly) { & (Join-Path $PSScriptRoot 'runtime\pgsql\bin\pg_ctl.exe') -D (Join-Path $PSScriptRoot 'data\postgres') -m fast -w stop }
