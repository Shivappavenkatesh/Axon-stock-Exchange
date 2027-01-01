# Start Axon for the day, unattended. Windows Task Scheduler runs this every weekday at
# 08:30 and at log-on (install it once with scripts\install_autostart.ps1). It can also be
# run by hand from the repository folder:
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_axon.ps1
#
# What it does:
#   1. Starts the read-only Streamlit monitor (http://127.0.0.1:8501) unless it is running;
#      it needs no broker or internet, so it comes up even when the preflight fails.
#      Then the preflight, retried every 2 minutes for up to 30 minutes (a brief Angel One
#      outage must not cost the day). If it still fails, a Telegram alert says why.
#   2. Starts the dashboard if a dashboard login is set, unless it is already running.
#   3. Runs the trading scheduler for the day. It exits by itself after 15:50, or at once
#      on weekends and NSE holidays, so the PC can sleep at night.
#   4. Restarts the scheduler after a crash (with a Telegram alert), but never after the
#      day is done, and never a second copy (exit code 3 = already running).
# Logs: logs\axon-run.log (Axon), logs\axon-start.log (this script), logs\axon-crash.log.

param([switch]$NoWeb)

$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$env:PYTHONPATH = Join-Path $repo "src"
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force (Join-Path $repo "logs") | Out-Null
$startLog = Join-Path $repo "logs\axon-start.log"
$crash = Join-Path $repo "logs\axon-crash.log"

function Write-Log([string]$msg) {
    $line = "$(Get-Date -Format s) $msg"
    Add-Content -Path $startLog -Value $line
    Write-Host $line
}

function Send-Alert([string]$msg) {
    python -m axon notify $msg 2>&1 | Out-Null
}

function Test-AfterClose {
    $t = Get-Date
    return ($t.Hour -gt 15) -or ($t.Hour -eq 15 -and $t.Minute -ge 50)
}

# One preflight run with a time limit. On 18 Dec 2026 a preflight started while the internet was
# half up never returned (a network call without a timeout inside Angel One's library), and the
# retry loop waited on it until it was stopped by hand. Now a run that takes longer than
# $limitSec is stopped and counts as a failed attempt, so the next attempt follows 2 minutes later.
function Invoke-Preflight([string[]]$extra = @(), [int]$limitSec = 240) {
    $outFile = Join-Path $repo "logs\preflight-out.txt"
    $errFile = Join-Path $repo "logs\preflight-err.txt"
    $p = Start-Process -FilePath "python" -ArgumentList (@("-m", "axon", "preflight") + $extra) `
        -WorkingDirectory $repo -NoNewWindow -PassThru `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile
    $null = $p.Handle  # Windows PowerShell 5.1 reports no exit code unless the handle is opened
    if (-not $p.WaitForExit($limitSec * 1000)) {
        Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        return @{ code = 124; out = "FAIL  Preflight  no answer in $limitSec s; stopped (often the network still starting)" }
    }
    $p.WaitForExit()
    $out = "$(Get-Content $outFile -Raw)`n$(Get-Content $errFile -Raw)"
    return @{ code = $p.ExitCode; out = $out }
}

Write-Log "start_axon: starting (PID $PID)"

# the read-only Streamlit monitor (http://127.0.0.1:8501), if not already running. It reads the
# ledger only (no Angel One, no internet), so it starts before the preflight: on 25 Dec 2026 a
# preflight that failed for want of internet left you with no monitor at all.
$monUp = Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue
if (-not $NoWeb -and -not $monUp) {
    $monLog = Join-Path $repo "logs\axon-monitor.out.log"
    Start-Process -WindowStyle Hidden -FilePath "cmd.exe" -ArgumentList "/c", "python -m axon monitor >> `"$monLog`" 2>&1" -WorkingDirectory $repo
    Write-Log "monitor started: http://127.0.0.1:8501"
}

# 1. preflight with retries
$ok = $false
$fails = ""
for ($attempt = 1; $attempt -le 15; $attempt++) {
    $run = Invoke-Preflight
    if ($run.code -eq 0) { $ok = $true; break }
    $fails = ($run.out -split "`n" | Where-Object { $_ -match "^FAIL" }) -join "; "
    if (-not $fails) { $fails = "exit $($run.code), no FAIL line (see logs\preflight-err.txt)" }
    Write-Log "preflight attempt $attempt failed: $fails"
    if (Test-AfterClose) { break }
    Start-Sleep -Seconds 120
}
if (-not $ok) {
    Write-Log "preflight still failing; Axon will not trade today"
    Send-Alert "Axon did NOT start today: preflight failed ($fails). Check logs\axon-start.log."
    exit 1
}

# 2. dashboard, when a login is set and it is not already listening
$envFile = Join-Path $repo ".env"
$hasLogin = (Test-Path $envFile) -and (Select-String -Path $envFile -Pattern "^AXON_WEB_PASSWORD_HASH=.+" -Quiet)
$webUp = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue
if (-not $NoWeb -and $hasLogin -and -not $webUp) {
    Start-Process -WindowStyle Hidden -FilePath "python" -ArgumentList "-m", "axon", "web" -WorkingDirectory $repo
    Write-Log "dashboard started: http://127.0.0.1:8080"
}


# 3-4. the trading day, restarted after a crash
$crashes = 0
while ($true) {
    Write-Log "scheduler starting (log: logs\axon-run.log)"
    # cmd keeps stderr as plain text (PowerShell 5 would write it as UTF-16)
    cmd /c "python -m axon run 2>> `"$crash`""
    $code = $LASTEXITCODE
    if ($code -eq 0) { Write-Log "scheduler finished for the day"; break }
    if ($code -eq 3) { Write-Log "scheduler already running in another copy; nothing to do"; break }
    $crashes++
    Write-Log "scheduler stopped unexpectedly (exit $code, crash $crashes)"
    if (Test-AfterClose) { Write-Log "after 15:50: not restarting"; break }
    if ($crashes -eq 1 -or $crashes % 5 -eq 0) {
        Send-Alert "Axon scheduler crashed (exit $code, $crashes time(s) today); restarting in 30 seconds. See logs\axon-crash.log."
    }
    Start-Sleep -Seconds 30
}

# 5. the paper learner (src\axon\learner.py), after a trading day, once the 16:00 download quiet
#    hours end; days it misses (PC off) are caught up on the next run
if ($code -eq 0) {
    $t = Get-Date
    if ($t.Hour -eq 15 -and $t.Minute -ge 50) { Start-Sleep -Seconds ((962 - ($t.Hour * 60 + $t.Minute)) * 60) }
    if ((Get-Date).Hour -ge 16) {
        Write-Log "learner starting (log: logs\axon-learner.log)"
        cmd /c "python -m axon learner daily >> `"$(Join-Path $repo 'logs\axon-learner.log')`" 2>&1"
        Write-Log "learner finished (exit $LASTEXITCODE)"
        # 6. the daily store (src\axon\daily_store.py): every swing stock's daily candles for
        #    tomorrow's 08:45 refresh and 15:15 decision (about 2,400 stocks, about an hour)
        Write-Log "daily store starting (log: logs\axon-daily-store.log)"
        cmd /c "python -m axon daily-store >> `"$(Join-Path $repo 'logs\axon-daily-store.log')`" 2>&1"
        Write-Log "daily store finished (exit $LASTEXITCODE)"
        # 7. the swing challenger (research\swing_challenger.py): the 72 list, the Nifty 500 and all
        #    stocks replayed forward from 30 Dec 2026 on the daily store; research only, trades nothing
        Write-Log "swing challenger starting (log: logs\axon-challenger.log)"
        $env:PYTHONPATH = "$(Join-Path $repo 'src');$repo"
        cmd /c "python -m research.swing_challenger >> `"$(Join-Path $repo 'logs\axon-challenger.log')`" 2>&1"
        Write-Log "swing challenger finished (exit $LASTEXITCODE)"
        # 8. the market review (src\axon\market_review.py): every NSE and BSE share and what went
        #    with each big move; waits for the exchanges' daily files until 22:00. Read-only
        Write-Log "market review starting (log: logs\axon-market-review.log)"
        $env:PYTHONPATH = Join-Path $repo "src"
        cmd /c "python -m axon market-review --wait-until 22:00 >> `"$(Join-Path $repo 'logs\axon-market-review.log')`" 2>&1"
        Write-Log "market review finished (exit $LASTEXITCODE)"
    }
}
Write-Log "start_axon: done"
