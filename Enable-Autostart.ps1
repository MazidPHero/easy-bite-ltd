$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskScript = Join-Path $taskRoot 'Start-EsayBite.ps1'
$taskUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $taskScript + '" -NoBrowser') -WorkingDirectory $taskRoot
$taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $taskUser
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited
$taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
try {
    Register-ScheduledTask -TaskName 'Esay Bite Ltd - Local Server' -Action $taskAction -Trigger $taskTrigger -Principal $taskPrincipal -Settings $taskSettings -Description 'Start the private Esay Bite accounting server at Windows sign-in.' -Force | Out-Null
    Write-Output 'Autostart registered for the current Windows user.'
} catch {
    $taskStartup = [Environment]::GetFolderPath('Startup')
    $taskShell = New-Object -ComObject WScript.Shell
    $taskShortcut = $taskShell.CreateShortcut((Join-Path $taskStartup 'Esay Bite Ltd.lnk'))
    $taskShortcut.TargetPath = 'powershell.exe'
    $taskShortcut.Arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $taskScript + '" -NoBrowser'
    $taskShortcut.WorkingDirectory = $taskRoot
    $taskShortcut.WindowStyle = 7
    $taskShortcut.Save()
    Write-Output 'Autostart shortcut registered for the current Windows user.'
}
