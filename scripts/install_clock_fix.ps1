# Fix the PC clock at every boot, before Axon's 08:30 start.
#
# Why: the CMOS battery is failing. After a power cut the PC boots with an old time
# (21 Dec 2026: 56 hours behind; 4 Dec: 7.5 hours). Axon's preflight refuses to trade with a
# wrong clock (the Angel One login code depends on it), and Windows only corrects the time
# when its time service gets round to it (21 Dec: 9 minutes after boot).
#
# What it installs (run ONCE, from PowerShell opened with "Run as administrator"):
#   1. The Windows Time service set to start automatically.
#   2. A task "Axon clock sync" that runs at every boot as SYSTEM: it starts the time service
#      and asks for a sync every 30 seconds for up to 10 minutes, until one succeeds (the
#      network is often not up in the first minute).
# It only touches the clock: it starts no trading and needs no Axon settings.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_clock_fix.ps1
#
# The real fix is a new CR2032 battery on the motherboard; this keeps the clock right until then.

$ErrorActionPreference = "Stop"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host "Run this from PowerShell opened with 'Run as administrator'."
    exit 1
}

Set-Service -Name w32time -StartupType Automatic
Start-Service -Name w32time -ErrorAction SilentlyContinue
w32tm /config /manualpeerlist:"time.windows.com,0x9 pool.ntp.org,0x9" /syncfromflags:manual /update | Out-Null

$sync = 'Start-Service w32time -ErrorAction SilentlyContinue; ' +
        'for ($i = 0; $i -lt 20; $i++) { w32tm /resync /force | Out-Null; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep -Seconds 30 }'
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -Command `"$sync`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName "Axon clock sync" -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description "Sync the PC clock at boot (failing CMOS battery); installed by scripts\install_clock_fix.ps1" -Force | Out-Null

w32tm /resync /force
Write-Host "Installed: the time service starts automatically and 'Axon clock sync' runs at every boot."
