$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskTailscale = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
if (-not (Test-Path -LiteralPath $taskTailscale)) {
    $taskInstaller = Join-Path $taskRoot 'runtime\tailscale-setup.msi'
    $taskSignature = Get-AuthenticodeSignature -LiteralPath $taskInstaller
    if ($taskSignature.Status -ne 'Valid' -or $taskSignature.SignerCertificate.Subject -notlike '*Tailscale Inc.*') { throw 'Tailscale installer signature is not valid.' }
    $taskInstallLog = Join-Path $taskRoot 'logs\tailscale-install.log'
    $taskInstall = Start-Process -FilePath 'msiexec.exe' -ArgumentList @(
        '/i', ('"' + $taskInstaller + '"'),
        '/norestart', '/L*v', ('"' + $taskInstallLog + '"')
    ) -PassThru
    $taskInstall.WaitForExit()
    if ($taskInstall.ExitCode -eq 3010) { throw 'Restart Windows, then run Setup-Remote.bat again to continue.' }
    if ($taskInstall.ExitCode -ne 0) { throw ('Tailscale installer exit code ' + $taskInstall.ExitCode + '. See ' + $taskInstallLog) }
    if (-not (Test-Path -LiteralPath $taskTailscale)) { throw 'Tailscale installation completed, but tailscale.exe was not found.' }
}
$taskPython = Join-Path $taskRoot '.venv\Scripts\pythonw.exe'
Start-Process -FilePath $taskPython -ArgumentList @(('"'+(Join-Path $taskRoot 'configure_remote.py')+'"')) -WorkingDirectory $taskRoot -WindowStyle Hidden
