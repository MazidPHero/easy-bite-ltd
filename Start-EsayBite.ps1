param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskReady = $false
try { $taskHealth = Invoke-RestMethod 'http://127.0.0.1:8000/health/' -TimeoutSec 2; $taskReady = $taskHealth.status -eq 'ok' } catch {}
if (-not $taskReady) {
    $taskPython = Join-Path $taskRoot '.venv\Scripts\pythonw.exe'
    $taskServer = Join-Path $taskRoot 'run_server.py'
    Start-Process -FilePath $taskPython -ArgumentList @('"' + $taskServer + '"') -WorkingDirectory $taskRoot -WindowStyle Hidden
    for ($taskAttempt = 0; $taskAttempt -lt 30; $taskAttempt++) {
        Start-Sleep -Milliseconds 500
        try { $taskHealth = Invoke-RestMethod 'http://127.0.0.1:8000/health/' -TimeoutSec 1; if ($taskHealth.status -eq 'ok') { $taskReady = $true; break } } catch {}
    }
}
if (-not $taskReady) { throw 'Easy Bite could not start. See E:\Esay-Bite-Ltd\logs\server.log' }
if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:8000/' }
