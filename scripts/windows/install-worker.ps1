# SpeedCut PC render worker: start it at logon and check every 5 minutes (restarts it if it was killed).
# Run once in a normal PowerShell:  powershell -ExecutionPolicy Bypass -File scripts\windows\install-worker.ps1
# The worker keeps a single instance itself, so the 5-minute check never starts a second copy.
$ErrorActionPreference = "Stop"
$launcher = Join-Path $PSScriptRoot "speedcut-worker.cmd"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" `
    -Argument "--headless cmd.exe /c `"$launcher`"" -WorkingDirectory $root
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName "SpeedCut Render Worker" -Action $action -Trigger $atLogon, $every5 `
    -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName "SpeedCut Render Worker"
Write-Host "Registered. Log: $env:USERPROFILE\SPEEDCUT\worker.log"
