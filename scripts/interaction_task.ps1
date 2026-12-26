param(
    [ValidateSet('install', 'login', 'status', 'start', 'stop', 'warn')]
    [string]$Action = 'status',
    [string]$Notice
)
$ErrorActionPreference = 'Stop'
if ($Action -eq 'warn') {
    $null = [Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
    $null = [Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime]
    $null = [Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]
    $app = (Get-StartApps -Name 'Windows PowerShell' | Where-Object Name -eq 'Windows PowerShell').AppID
    $xml = [Windows.Data.Xml.Dom.XmlDocument]::new()
    $body = [Security.SecurityElement]::Escape($Notice)
    $xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>InterviewActivityMonitor</text><text>$body</text></binding></visual><audio silent='true'/></toast>")
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $toast.Tag = 'InterviewCheck'
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
    return
}
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root 'work\interactions'
$pythonDir = Join-Path $env:LOCALAPPDATA 'InterviewActivity\venv\Scripts'
$python = Join-Path $pythonDir 'python.exe'
$pythonw = Join-Path $pythonDir 'pythonw.exe'
$monitor = Join-Path $PSScriptRoot 'interaction_monitor.py'
$name = 'InterviewActivityMonitor'
$stop = Join-Path $dir 'stop'
$login = Join-Path $dir 'login.request'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
if (!(Test-Path -LiteralPath $pythonw)) { throw 'Install the local virtual environment first' }

function Start-InterviewActivity {
    $entry = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($entry) {
        if ($entry.State -ne 'Running') { Start-ScheduledTask -TaskName $name }
    } else {
        Start-Process -FilePath $pythonw -ArgumentList @('-X', 'utf8', ('"' + $monitor + '"'), 'run') -WindowStyle Hidden -WorkingDirectory $root
    }
}

if ($Action -eq 'install') {
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $run = New-ScheduledTaskAction -Execute $pythonw -Argument ('-X utf8 "' + $monitor + '" run') -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $watch = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $options = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
    $old = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($old -and ($old.Actions.Execute -ne $pythonw -or $old.Actions.Arguments -notlike "*$monitor*")) {
        throw 'A different scheduled task already uses this name'
    }
    Register-ScheduledTask -TaskName $name -Action $run -Trigger @($trigger,$watch) -Settings $options -Principal $principal -Description 'Local interview channel interaction notifications' -Force | Out-Null
    $Action = 'start'
}
if ($Action -eq 'stop') {
    New-Item -ItemType File -Force -Path $stop | Out-Null
}
if ($Action -eq 'login') {
    New-Item -ItemType File -Force -Path $login | Out-Null
    try {
        for ($i=0; $i -lt 90; $i++) {
            & $python -X utf8 $monitor login
            if ($LASTEXITCODE -ne 2) { break }
            Start-Sleep -Seconds 2
        }
        if ($LASTEXITCODE -ne 0) {throw 'Login helper failed'}
    } finally {
        Remove-Item -LiteralPath $login -ErrorAction SilentlyContinue
        if (!(Test-Path -LiteralPath $stop)) { Start-InterviewActivity }
    }
}
if ($Action -eq 'start') {
    if (Test-Path -LiteralPath $stop) {Remove-Item -LiteralPath $stop}
    Start-InterviewActivity
}
Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue | Select-Object TaskName, State
& $python -X utf8 $monitor status
