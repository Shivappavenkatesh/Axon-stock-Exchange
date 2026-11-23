# Axon

Axon is a core-and-satellite trading system for Angel One, built to the **Axon Strategy Spec** (60% core, 30% swing, 10% intraday, hard 15% maximum drawdown).

All three parts are built: the **core compounder** (index, gold and debt ETFs plus screened stocks), **swing trend** and **intraday**. The same rules run ₹10,000 or ₹10 crore; only what passes the cost and liquidity tests changes. See [docs/AXON_SPEC_STATUS.md](docs/AXON_SPEC_STATUS.md) for which spec items are built, where the code differs from the spec text, and what is left.

> This is software to test a trading design, not financial advice. Keep intraday in PAPER mode until it passes its 60-trade test, and core and swing in PAPER for at least 60 days.

## How it works

Every 5 minutes during market hours, for swing and intraday when they are switched on:

1. Skip weekends and NSE holidays.
2. Check that real prices are fresh. If not, skip the cycle and alert on Telegram. Random prices are never used outside TEST mode.
3. Update positions and the portfolio brakes (−8% halve risk, −12% no new entries, −15% close swing and intraday and lock until reviewed). Drawdown is measured on value per unit, so deposits and payouts don't distort it.
4. Check exits for every open position before any new buy.
5. Stop intraday for the day after a 1% loss.
6. New entries: time window, market filter (India VIX for intraday, Nifty above its 200-day average for swing), risk-engine approval, sizing (risk, liquidity and capital caps), cost test (round-trip cost at most 20% of planned risk), order.

Swing makes its daily decisions (entries, the trail under the 20-day average, the 15-day time stop) once a day at 15:15. Its stop and its half-at-target sale are checked on every cycle.

The core decides once a day at 10:00. It works out a target for each holding (50% equity, 25% gold, 25% debt; screened stocks once they pass the 0.5% cost test, otherwise the Nifty 50 ETF) and invests the money waiting for it. It rebalances yearly, on a 5-point drift or when crash buying starts, and sells a stock only after two failed quarterly screens. The brakes never sell the core.

Every fill goes into one SQLite ledger with its costs and estimated tax, so state survives restarts.

### Modes (per part)

| Mode | Prices | Orders | Use |
|---|---|---|---|
| OFF | none | none | default for core and swing (switch them on with `mode core paper`) |
| TEST | random | simulated | development only; can never go LIVE |
| PAPER | real (Angel One) | simulated, full costs | default for intraday; probation runs here |
| LIVE | real | real | only after the paper test passes, with login plus typed confirmation |

Each mode keeps its own money book, so practice results never mix with real money.

## Layout

```
src/axon/
  engine.py          the trading cycle
  risk.py            the one risk engine: brakes, daily stop, kill switch, entry approval
  ledger.py          the one ledger (SQLite): positions, orders, costs, tax, value per unit, modes
  costs.py           Angel One cost model and the cost test
  sizing.py          position sizing
  universe.py        liquidity tiers from 20-day ADTV
  market_data.py     real vs test data, freshness/gap/jump checks
  market_filter.py   Nifty 200-day trend, India VIX
  strategies/        one strategy interface; core.py, swing_trend.py, intraday_vwap.py
  broker/            paper broker and the Angel One adapter (CNC/MIS, algo tag, static IP, rate limit, logout)
  scheduler.py       daily routine; health.py; report.py; income.py; modes.py
  web/               the one dashboard (login required)
  data/              universe (with sectors), core ETFs, fundamentals, NSE holidays, surveillance list
research/            due-diligence scorecard and fundamentals screener (not in the trading path)
tests/               one test per spec engineering requirement, plus components
docs/archive/        previous docs, kept for reference
```

## Quick start (paper)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill in Angel One keys, dashboard login, Telegram
export PYTHONPATH=src

python -m axon hash-password    # paste the result into AXON_WEB_PASSWORD_HASH
python -m axon deposit paper 1000000
python -m axon mode core paper  # after filling ETF tokens in src/axon/data/core_assets.csv
python -m axon mode swing paper
python -m axon status
python -m axon run              # the trading loop
python -m axon web              # dashboard on http://127.0.0.1:8080
```

Without Angel One keys, use TEST mode: `python -m axon mode intraday test`, `python -m axon deposit test 1000000`.

Other commands: `preflight [--offline]`, `history download|check`, `backtest`, `cycle`, `health`, `report [YYYY-MM-DD]`, `review BOOK YYYY-MM`, `kill-switch on|off`, `mode PART MODE [--confirm "LIVE intraday"]`, `income BOOK YYYY-MM [--record]`, `withdraw BOOK AMOUNT`.

## Dashboard

`python -m axon web` serves a private dashboard at http://127.0.0.1:8080 (login from `python -m axon setup-dashboard`). It works on a phone-sized window and follows the system's dark mode. Paper trades are simulated, so they appear here and not in the Angel One app.

| Tab | Shows |
|---|---|
| Summary cards | Current value, today's P&L, overall P&L (open and realised), return since start against the Nifty 50, charges and estimated tax, drawdown |
| Portfolio | Holdings by part with quantity, average price, LTP, invested, current value and P&L; tap a row for stop, target, days held and why Axon bought it. P&L by part and the core's equity, gold and debt mix against its 50/25/25 target |
| Orders & trades | Closed trades with P&L after charges and the exit reason; the order book with charges |
| Performance | Value per unit against the Nifty 50 (both from 100) and the drawdown with the −8/−12/−15% brake lines |
| Controls | Modes, kill switch, pass tests, alerts |

Tabs can be bookmarked (for example `/#performance`). There are no buy or sell buttons: orders only come from Axon's rules.

## Logs

Every command logs to the console and to a file in `logs\`, rotated at midnight and kept for 90 days:

| File | What |
|---|---|
| `axon-run.log` | The trading scheduler: one line per part per cycle (status, entries, exits, market filter), every order, alerts and errors |
| `axon-web.log` | The dashboard |
| `axon-backtest.log` | History downloads and backtests |
| `axon-cli.log` | Everything else: deposits, mode changes, preflight |
| `axon-crash.log` | Written by `start_axon.ps1` if Python itself crashes, with each restart |

Older days are kept as `axon-run.log.2026-11-23` and so on. `AXON_LOG_LEVEL=DEBUG` adds detail. The ledger separately keeps every order, fill, brake, mode change and alert for good.

## Research: price history and backtests

```
python -m axon history download --years 10   # daily prices from Angel One into data\history.sqlite3 (about 5 minutes)
python -m axon history check                 # gaps, big moves, likely missed adjustments
python -m axon backtest --start 2018-01-01 --parts core,swing
python -m axon backtest --set swing.stop_atr=2.5   # try a rule change on the same history
```

A backtest builds a full Axon system and replays each day through the real engine, strategies, risk engine, brakes, sizing, cost model and paper broker, so it tests the code that trades. Reports (Markdown plus JSON) go to `reportsacktests\`. Each report compares Axon with the Nifty 50, splits the period in halves as an out-of-sample check, breaks results down by part and exit reason, and lists its own limits: survivorship bias (today's universe only), no fundamentals history (core holds ETFs), no interest on LIQUIDBEES, no dividends, and daily bars only (stops filled at the day's low, targets at the high).

## Telegram commands

Set up with `python -m axon setup-telegram`. While the scheduler runs, it checks your bot every 20 seconds, at any hour, and obeys only your saved chat:

| Command | Effect |
|---|---|
| `/kill` | Kill switch ON at once: no new entries in any part, the core skips its decision. Stops and exits on open positions keep running. |
| `/resume` | Asks you to reply `RESUME` within 5 minutes, then turns the kill switch OFF. |
| `/status` | Modes, book values, brakes, kill switch and open positions. |
| `/pnl` | Value, today's and overall P&L, best and worst holdings, Axon against the Nifty 50. |
| `/help` | The command list. |

## Paper run on Windows (no Docker), fully automatic

1. Fill in `.env` once: `python -m axon setup-angel`, `python -m axon setup-telegram`, and optionally `python -m axon setup-dashboard`.
2. Install the daily start once: `powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1`.

That's all. The Windows task "Axon paper trading" runs `scripts\start_axon.ps1` hidden, every weekday at 08:30 (waking the PC if needed), at log-on, and as soon as possible after a missed start. Each day the script:
- runs preflight, retrying for 30 minutes, and sends a Telegram alert if Axon can't start;
- starts the dashboard if a login is set;
- runs the trading scheduler, which keeps the PC awake while it trades and stops by itself at 15:50, or at once on weekends and NSE holidays;
- restarts the scheduler after a crash, with a Telegram alert, and never runs two copies.

The only manual control is the kill switch: `/kill` in Telegram. A missing morning brief by 09:05 on a trading day means Axon didn't start; `logs\axon-start.log` says why. Remove the task with `scripts\install_autostart.ps1 -Remove`.

## Running locally

Axon runs **only on your own machine**, in PAPER or TEST mode: real Angel One prices (PAPER) or random prices (TEST), with simulated orders. There is no cloud deployment.

LIVE stays off. Angel One accepts API orders only from a registered static IP, and Axon refuses LIVE while `AXON_STATIC_IP` is empty, so leave it empty.

Run it with the Quick start commands above, or with Docker:

```bash
docker compose up -d --build   # then open http://localhost:8080
```

- The dashboard listens on 127.0.0.1 only, so it is not reachable from other machines.
- With Docker, the trader container is restarted automatically if its health check fails (no finished cycle in 10 minutes during market hours). Without Docker, restart `python -m axon run` yourself.
- Keep the machine awake during market hours (9:15 AM to 3:30 PM IST), or cycles are missed.
- Before market open each day, update `src/axon/data/surveillance.txt` with NSE's ASM/GSM lists, and add each new year's holiday list to `nse_holidays.csv`.

## Tests

```bash
PYTHONPATH=src python -m pytest -q
```

GitHub Actions runs the same tests on every push and pull request.

## Secrets

Never commit credentials. `.env`, keys, databases and logs are git-ignored and kept out of Docker images.
