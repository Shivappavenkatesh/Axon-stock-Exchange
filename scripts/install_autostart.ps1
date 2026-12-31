# Install (or remove) the Windows task that starts Axon automatically. Run once:
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1            # install / update
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Remove    # remove
#
# The task "Axon paper trading" runs scripts\start_axon.ps1, hidden:
#   - every Monday to Friday at 08:30, waking the PC if it is asleep;
#   - when you log on, so a PC switched on late in the morning still trades;
#   - as soon as possible if 08:30 was missed (the PC was off);
#   - never twice at once (Windows ignores a second start; Axon also refuses a second copy).
# It runs as you, only while you are logged on (no password is stored). It does not change
# your power or sleep settings: Axon keeps the PC awake only while it trades.

param([switch]$Remove)

$name = "Axon paper trading"
$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $repo "scripts\start_axon.ps1"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the task '$name'."
    exit 0
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`"" `
    -WorkingDirectory $repo
$weekday = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At "08:30"
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
# 18 hours: the day runs from the start (07:30 at logon on 31 Dec) through the learner, the nightly daily
# store (about 2.5 hours) and the swing challenger, to about 19:00. The old 10-hour limit ended the
# script at 17:30 on 31 Dec mid-download; the store finished on its own but the challenger never ran.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 18)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger @($weekday, $logon) -Settings $settings `
    -Principal $principal -Description "Starts Axon (paper trading) for the day: preflight, scheduler, stop at 15:50. Repo: $repo" `
    -Force | Out-Null

$task = Get-ScheduledTask -TaskName $name
$info = Get-ScheduledTaskInfo -TaskName $name
Write-Host "Installed '$name' (state: $($task.State)). Next run: $($info.NextRunTime)"
