$ErrorActionPreference = 'Stop'

$workerRoot = $env:SPEEDCUT_WORKER_ROOT
if (-not $workerRoot) {
    $render = Get-ScheduledTask -TaskName 'SpeedCut Render Worker' -ErrorAction SilentlyContinue
    $workerRoot = ($render.Actions | Select-Object -First 1).WorkingDirectory
}
if (-not $workerRoot) {
    throw 'SpeedCut Render Worker was not found. Set SPEEDCUT_WORKER_ROOT to its installation folder.'
}

$python = Join-Path $workerRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path $workerRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The existing SpeedCut worker Python environment was not found.'
}

$release = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'bundle-version.txt') -Raw).Trim()
if ($release -cnotmatch '^[a-f0-9]{16}$') { throw 'Download and extract the Windows Concat worker bundle again.' }

$installRoot = Join-Path $env:LOCALAPPDATA 'SpeedCut\ConcatWorker'
$installed = Join-Path $installRoot $release
$worker = Join-Path $installed 'run_concat.py'
if (-not (Test-Path -LiteralPath $worker -PathType Leaf)) {
    $staging = Join-Path $installRoot ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    try {
        foreach ($name in @('run_concat.py', 'speedcut')) {
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $staging -Recurse
        }
        try {
            [IO.Directory]::Move($staging, $installed)
        } catch {
            if (-not (Test-Path -LiteralPath $worker -PathType Leaf)) { throw }
        }
    } finally {
        if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
    }
}

$name = 'SpeedCut Concat Worker'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$launcher = Join-Path $installRoot 'run_installed_concat.py'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'run_installed_concat.py') -Destination $launcher
}
$arguments = '-X utf8 "{0}"' -f $launcher
$task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($task.Actions.Arguments -ne $arguments -or $task.Actions.Execute -ne $python -or $task.State -eq 'Disabled') {
    $action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $installRoot
    $login = New-ScheduledTaskTrigger -AtLogOn -User $user
    $retry = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $name -Action $action -Trigger @($login, $retry) `
        -Settings $settings -Principal $principal -Force | Out-Null
}
Set-Content -LiteralPath (Join-Path $installRoot 'active-bundle.txt') -Value $release -Encoding Ascii
if ($task.State -ne 'Running') { Start-ScheduledTask -TaskName $name }
Write-Host 'SpeedCut Concat Worker is registered to start at Windows sign-in.'
