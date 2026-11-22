# Start Axon on Windows without Docker: the trading scheduler, restarted if it stops,
# plus (optionally) the dashboard. Run from the repository folder:
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_axon.ps1           # scheduler only
#   powershell -ExecutionPolicy Bypass -File scripts\start_axon.ps1 -Web      # scheduler + dashboard
#
# To start it every weekday morning, add a Windows Task Scheduler task at 08:30 that runs
# the first command above with "Start in" set to this folder. Keep the PC awake during
# market hours (Settings > System > Power: Sleep = Never while plugged in).

param([switch]$Web)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$env:PYTHONPATH = Join-Path $repo "src"
New-Item -ItemType Directory -Force (Join-Path $repo "logs") | Out-Null

python -m axon preflight
if ($LASTEXITCODE -ne 0) {
    Write-Host "Preflight failed: fix the FAIL lines above, then start again." -ForegroundColor Red
    exit 1
}

if ($Web) {
    # the dashboard writes its own log: logs\axon-web.log
    Start-Process -WindowStyle Minimized -FilePath "python" -ArgumentList "-m", "axon", "web" -WorkingDirectory $repo
    Write-Host "Dashboard: http://127.0.0.1:8080"
}

# The scheduler keeps itself alive across errors; this loop restarts it if the process exits.
# Axon writes logs\axon-run.log itself (rotated daily, kept 90 days). Anything Python prints
# to stderr before logging starts (a crash) goes to logs\axon-crash.log.
$crash = Join-Path $repo "logs\axon-crash.log"
while ($true) {
    Write-Host "$(Get-Date -Format s) starting the Axon scheduler (log: logs\axon-run.log)"
    python -m axon run 2>> $crash
    $msg = "$(Get-Date -Format s) scheduler stopped (exit $LASTEXITCODE); restarting in 30 seconds"
    Add-Content -Path $crash -Value $msg
    Write-Host $msg -ForegroundColor Yellow
    Start-Sleep -Seconds 30
}
