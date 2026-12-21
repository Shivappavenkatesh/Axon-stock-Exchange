# Axon Intraday Scope: Tools, Data Coverage and Edge Tests

Nov 30, 2026 · @Shiva

## The scope in one page

This phase answers one question with evidence: does any intraday engine make more than its charges on Indian data? It builds the data pipeline and a test harness, verifies what each tool really covers, and runs a head-to-head of up to five engines. No live money moves until an engine passes.

| | In scope | Out of scope |
|---|---|---|
| Markets | NSE cash equities, tier A stocks (Nifty 200 / F&O-listed), long and intraday short | F&O trading, small caps, BSE-only stocks |
| Data | 1- and 5-minute bars, pre-open, announcements, India VIX, FII/DII | Tick data, order book depth |
| Engines | ORB long, ORB short (Bear days), VWAP momentum, VWAP reversion (high-VIX days), strongest-stock-in-strongest-sector | Option strategies, pairs |
| Tools | Angel One SmartAPI (live), a free history source, Chartink/TradingView for prototyping | Paid terminals |
| Output | A ranked scorecard of engines after full Angel One costs, and a go/no-go for live trading | Swing and core changes |

### Deliverables

1. Verified tool and data coverage table (section 2), with gaps and fixes (section 3).
2. Edge test plan with pass rules (section 4).
3. A working backtest harness with the Angel One cost model (section 5), run on your attached data.
4. Code changes mapped onto the Axon repo (section 6).

Decision at the end: the engine with the best net profit per trade after costs, above 0.3% at ₹10,000 size and on at least 60 out-of-sample trades, goes to paper trading; if none passes, intraday stays off and its 10% stays in the core.

## Tool and data coverage, verified

Free intraday history is shorter than the plan assumed: Fyers' standard plan gives only the last year of minute bars, and Angel One's history API returns small chunks with frequent rate-limit complaints. One year covers the 2025–2026 sideways phase only, so a first edge test is possible but a full bull-and-bear test needs paid or archived data.

| Source | Coverage found | Limits found | Verdict for this scope |
|---|---|---|---|
| Fyers API, standard (free) plan | Intraday candles for the last 1 year (from 2025); daily candles for 5 years (Fyers history docs) | Up to 100 days per request for 1–240 minute bars; data exists from 3 July 2017 on higher plans (Fyers plans); exceeding the per-minute limit 3 times blocks the user for the day | Best free source of the 5-minute bars this test needs; 1 year only |
| Fyers, higher plan | Entire available history, 5+ years of intraday data | Paid | Needed for a full-cycle test (2017 onward) |
| Angel One SmartAPI history | 1-minute bars up to 30 days per request; 5-minute up to 90–100 days per request (SmartAPI forum) | Users report a 500-candle cap per call and rate-limit errors well below documented limits (forum) | Fine for live signals and recent checks; poor for bulk history |
| NSE pre-open data | Indicative equilibrium price and volume from the 9:00–9:15 auction, published live | Live page; history must be collected daily from now on | Start collecting today for edge 1 |
| NSE FII/DII report | Provisional daily institutional buying and selling | Provisional; revised later | Daily context only |
| NSE/BSE announcements | Company news, results, orders | Needs daily scraping or a feed | Start collecting for edge 1 and results-day drift |
| Chartink / TradingView | Live 5-minute scans and charts | Manual or alert-based; not a data source for backtests | Prototyping only |

## Data gaps and how to fill them

The biggest gap is history depth; the second is that pre-open and announcement data are not archived anywhere free, so Axon must start collecting them now to test those edges in a few months.

| Gap | Effect on the test | Fix | Cost |
|---|---|---|---|
| Only 1 year of free intraday bars | Results reflect one sideways market phase; no bull or crash data | Run the first test on 1 year; upgrade Fyers or buy archived NSE minute data before going live at scale | Paid plan or data vendor |
| No archived pre-open data | Edge 1 (pre-open plus news) cannot be backtested today | Save the NSE pre-open snapshot every trading day from now | Free; needs a scheduled job |
| No archived announcements feed | Results-day drift and news filters untestable | Save NSE/BSE announcements daily with timestamps | Free; needs a scheduled job |
| No sector mapping in the data | Strongest-stock-in-strongest-sector engine not yet coded | Add a symbol-to-sector CSV (NSE industry classification) | Free |
| No Nifty daily history in the bars | Bear-day filter for the short engine cannot run | Attach Nifty 50 daily closes for 2+ years (Fyers gives 5 years daily) | Free |
| Rate limits on history APIs | Slow, fragile downloads | Download in 90-day chunks, pause between calls, cache to disk | Free |

## Edges to test, in order, with pass rules

Four engines run on your attached data first; three more wait for the data collection above. An engine passes only if it clears every rule below on data it was not tuned on.

| Order | Engine | Rule summary | Data it needs | Testable now? |
|---|---|---|---|---|
| 1 | ORB long | Highest relative-volume stock (2× or more) with a green 09:15 bar; buy above its high, stop below its low, exit 14:45 | 5-minute bars, 20+ symbols | Yes |
| 2 | VWAP momentum (Axon today) | 3 closes above VWAP, 09:30–13:00; stop 1.5 ATR, target 2 ATR | 5-minute bars | Yes |
| 3 | VWAP reversion | Stretched 1.5 ATR below VWAP on wide-range days; target VWAP, stop 1 ATR | 5-minute bars | Yes |
| 4 | ORB short | Mirror of ORB long; only on Bear days when Nifty data is attached | 5-minute bars, Nifty daily | Yes (all days without Nifty data) |
| 5 | Strongest stock, strongest sector | Leader of the best sector after 09:30 | Sector map | After the sector CSV |
| 6 | Pre-open plus news ORB | ORB limited to stocks with news and a pre-open gap | Archived pre-open and announcements | After about 3 months of collection |
| 7 | Results-day drift | Follow the reaction to results after 09:30 | Results calendar | After collection |

### Pass rules (all must hold)

- [ ] Average net profit per trade of at least 0.30% at ₹10,000 size, after the full Angel One cost schedule and 5 basis points of slippage each side
- [ ] At least 60 out-of-sample trades (the last 40% of days, never used to choose settings)
- [ ] Profit factor above 1.3 out of sample
- [ ] Out-of-sample result no worse than half the in-sample result (a bigger drop means the settings were overfitted)
- [ ] Result holds with slippage doubled to 10 basis points
- [ ] No single month provides more than 40% of total profit

An engine that passes moves to 60 paper trades on Angel One's live feed; only then does it trade live.

## The backtest harness

The harness is built and behaves correctly on simulated data: on pure random prices every engine loses about the cost of trading, and when a profitable pattern is planted for ORB long, only ORB long finds it. That proves the machinery, not any real edge; the real test runs on your CSV files.

### What it does

- Loads 5-minute bars for any number of NSE symbols, computes VWAP, ATR and first-bar relative volume.
- Runs four engines (ORB long, ORB short, VWAP momentum, VWAP reversion) with slippage on every fill and a conservative rule that a stop is assumed hit before a target in the same bar.
- Charges every trade with Angel One's published intraday schedule. Cost checks match the hand calculations: ₹13.12 for 100 shares bought at ₹30 and sold at ₹32; ₹27.65 for a ₹10,000 round trip; ₹82.68 for a ₹1 lakh round trip.
- Splits days into in-sample (first 60%) and out-of-sample (last 40%), and flags the first two pass rules automatically; the other four are checked when the results are reviewed.

### Check on simulated data (30 stocks, 150 days, ₹10,000 per trade, 5 bp slippage; out-of-sample rows)

| Engine | Random prices: trades | Random prices: avg net per trade | Planted ORB edge: trades | Planted ORB edge: avg net per trade |
|---|---|---|---|---|
| ORB long | 41 | −0.32% | 41 | +2.78% |
| ORB short | 35 | −0.33% | 35 | −0.33% |
| VWAP momentum | 180 | −0.36% | 180 | −0.35% |
| VWAP reversion | 56 | −0.36% | 56 | −0.36% |

Two lessons already: costs plus slippage take about 0.35% per trade at ₹10,000, so an engine needs more than that just to break even; and even the planted edge did not "pass" because 41 out-of-sample trades is below the 60-trade minimum. One trade a day over one year of data gives roughly 100 out-of-sample trades at most, which is why more history matters.

## Code changes to the Axon repo

The harness slots into Axon as the intraday research module; live trading reuses the same engine code so what is tested is what trades (engineering requirement 4).

| New or changed module | Purpose | Builds on |
|---|---|---|
| data/history_fyers.py (new) | Download 5-minute bars in 90-day chunks with pauses; cache to the database | Fyers API, rate-limit handling |
| data/collectors.py (new) | Daily jobs: NSE pre-open snapshot, announcements, FII/DII, India VIX, saved with timestamps | Scheduler (after market close and at 9:14 AM) |
| research/intraday_backtest.py (new) | The harness from this scope: features, engines, Angel One cost model, in/out-of-sample scoring | Replaces ad-hoc backtests for intraday |
| strategy/engines/ (new folder) | One file per engine (ORB long, ORB short, VWAP momentum, VWAP reversion), shared by backtest and live | Strategy interface from the spec's rebuild |
| risk/costs.py (changed) | Single cost model used by backtest, paper and the live cost ledger | Existing risk engine |
| features/trade.py (changed) | Call engines through the shared interface instead of inline rules | Review finding 4 |
| tests/test_intraday_*.py (new) | Cost-model checks, a no-edge random test and a planted-edge test, as in this harness | Engineering tests |

The exact file paths depend on the rebuild decision in the spec (rebuild or refactor); the module boundaries stay the same either way.

## What to attach

Attach 5-minute bars for 20–50 liquid NSE stocks covering at least the last 12 months, plus Nifty 50 daily closes for 2 years; one CSV per stock or one combined file both work.

```
timestamp,symbol,open,high,low,close,volume
2026-01-05 09:15:00,RELIANCE,1250.00,1256.40,1248.10,1255.20,184500
2026-01-05 09:20:00,RELIANCE,1255.20,1258.00,1253.60,1257.10,96300
```

- timestamp: IST, the start time of each 5-minute bar, 09:15 to 15:25.
- symbol: the NSE symbol. If each file holds one stock, the column can be left out and the file name is used.
- Stocks: Nifty 50 or F&O-listed names, so results reflect stocks Axon would actually trade.
- Nifty file: the same columns with symbol NIFTY; daily bars are enough.
- Where to get it: Fyers API history (free, last 12 months), or your broker's chart export. Exports must not be adjusted differently from one file to the next.

Once attached, I run all four engines, check every pass rule, rerun with doubled slippage, and add the results to this doc.

## Sources

- Fyers API v3: Historical data
- Fyers API v3: Plans and limits
- Angel One SmartAPI forum: Max days in historical data
- Angel One SmartAPI forum: Rate-limit errors on getCandleData
- NSE: Equity market pre-open session
- Angel One published intraday charges, and the earlier Axon Strategy Spec and Intraday Toolkit docs in this project

Backtest results, simulated or real, are not a guarantee of live results. This is research, not investment advice.
