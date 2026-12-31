# Axon spec status

## Status at 31 Dec 2026

This section is current. The sections below it describe the build as of 25 Nov 2026. Where they differ, this
section and `docs/AXON_AGENT_CHARTER.md` win.

**Running:** a paper test on the local PC, with a book of about ₹10 crore (₹9 crore deposited on 30 Dec).
LIVE is parked until the owner confirms. The lab book takes every signal, with no limits.

**Owner's priority (31 Dec):** intraday first, then swing, then long term. Paper split: core 20 / swing 30 /
intraday 50 (`AXON_CAPITAL_SPLIT`).

**Agents and rules:**
- Nine agents run as threads under the agent charter. Only Risk halts.
- Alarms have levels 1-3. Level 3 stops every part, the core included.
- The release gate runs before trading and after code changes. A failure is level 3.
- Paper equals LIVE (`paper_equals_live`); a parity check runs each morning.
- Proposals and decisions go on the board, and the owner decides on Telegram with a PIN.
- The daily playbook is built but off (owner, 31 Dec). `AXON_PLAYBOOK=true` turns it on.

**Intraday** (`strategies/intraday_vwap.py`):
- Candidates: the top 1,000 NSE+BSE stocks by trading (tier A), plus stocks moving today (₹5 crore or more
  traded so far at 5x their normal pace, not at the upper limit).
- Entry: VWAP momentum, 09:30-13:00.
- Stop: the tighter of 1.5 ATR and 1% of the trade.
- Exit: no target. It sells on a 5-minute close below VWAP, or at 14:45.
- Risk 0.25% of capital, at most 2.5% of capital and 0.25% of daily traded value per stock.
- Limits: the 1% daily loss stop and the 5% profit lock.

**Swing** (`strategies/swing_trend.py`):
- Candidates: every stock, ETF and REIT/InvIT in the nightly daily store.
- Stop: 3 ATR.
- It holds winners: no half sale and no time stop on a winner, and a 5% trail once it is up 10%.
- Risk 1%, capped by the 3% capital limit.

**Core:** NIFTYBEES, GOLDBEES, LIQUIDBEES and stocks that pass the screen (`fundamentals.csv`, refreshed every
quarter).

**Evidence so far** (`docs/research/`):
- No intraday engine has a net edge after costs, 2020-26. VWAP is about -0.37% a trade, and so are ORB,
  reversal, morning move, sector leader, last hour, shorts and the learner.
- Exits don't fix the entry: hold-winners tested 31 Dec, every exit rule about -0.37%.
- Swing's recent backtest is negative (-2.37% a trade, 2026).
- Paper (20 days to 31 Dec): intraday -0.33% a trade over 446 trades, rolling -0.25% a day.

**Open:** see `docs/BACKLOG.md`. Before LIVE: broker-side stops, a second price feed, contract-note matching.

Tracks the Axon Strategy Spec, Core & Satellite, scalable design (claude.ai doc, revision 33, 21 Nov 2026), against the code. All three parts are built: Part 1 core, Part 2 swing and Part 3 intraday. The parts run locally in PAPER or TEST mode; LIVE stays blocked until the go-live checklist is done.

## Parts

| Spec part | Code | Tests |
|---|---|---|
| Part 1: core compounder (60%) | `strategies/core.py` (plan), `engine._run_core` (daily decision) | `tests/test_parts.py::test_core_*` |
| Part 2: swing trend (30%) | `strategies/swing_trend.py` | `tests/test_parts.py::test_swing_*` |
| Part 3: intraday (10%) | `strategies/intraday_vwap.py` | `tests/test_findings.py` |
| Income rule and brakes | `income.py`, `risk.py` | `test_income_rule`, `test_f6_*`, `test_core_never_sold_by_the_brakes` |

### Design principles for scale

| Principle | Where |
|---|---|
| Universe tiers from 20-day ADTV (A ≥ ₹50 cr, B ₹5–50 cr, C ₹50 lakh–5 cr, excluded below or under ASM/GSM) | `universe.py`, `config.LiquidityTiers` |
| Capacity: core 2%, swing 1%, intraday 0.25% of ADTV | `CoreRules.adtv_cap_pct`, `SwingRules.adtv_cap_pct`, `IntradayRules.adtv_cap_pct` |
| Cost-aware sizing: round trip at most 20% of planned risk (swing, intraday); core stocks at most 0.5% of the position | `costs.py`, `engine._enter`, `plan_core` |
| Cost, tax and data-quality ledgers | `ledger.py` (orders, tax_events, data_checks); daily-history check `DataGuard.check_daily` |
| 60/30/10 and 15% limit fixed at every level | `config.load_settings`, `Brakes` (can only be made stricter) |

### Core rules as built

- Asset mix 50/25/25 (equity, gold ETF, liquid ETF) within the core, changed from the spec's 70/15/15 on 22 Nov 2026 (see Research decisions). It rebalances once a year, when any asset drifts 5 points, or when a crash-buying stage is reached.
- Equity: stocks that pass the screen (ROE > 15%, D/E < 0.5, 3-year revenue growth > 10%, FCF > 0) and the cost test, in equal sizes. Each stock is limited to 10% of the core and 2% of its ADTV. Sectors are limited to 25%, mid caps to 30% and small caps to 20%. The rest goes into the Nifty 50 ETF (optionally part in the Next 50 ETF). It holds 15 to 30 stocks at full scale.
- Valuation guard: no new buy when P/E ≥ the 90th percentile of its own 10-year range. That money waits in the liquid ETF.
- A stock is sold only after failing the screen in two quarters in a row. After one failed quarter it is kept but not added to.
- Crash buying: when the Nifty 50 is 20% below its peak, a third of the core's debt moves to equity; at 30% below, another third. The stage resets when the Nifty makes a new peak.
- New money and idle cash: each day at 10:00 the core invests the cash waiting for it. Any order waits until its costs are at most 0.5% of its value. The share of a part that is not running in this book waits in the liquid ETF. For example, intraday's 10% stays there while intraday is on probation, and a deleted part's money moves to the core.
- Tier C stocks are bought over at least 3 days. Small caps use limit orders 0.5% above the quote.
- The brakes never sell the core. The kill switch, the restricted list, the surveillance list and netting across parts still apply.

### Swing rules as built

The spec's rules plus the three research changes (variant E). Tiers A–B; Nifty above its 200-day average; price above the 50- and 200-day averages, the 50-day above the 200-day, and the price within 10% of its 52-week high, with a pullback to the 20-day average; entry on a close above the previous high. Stop is 3 × daily ATR (spec: 2×). Risk is 0.75%. Size is the smallest of the risk rule, 1% of ADTV and 10% of capital. Half is sold at a target of 2R–3R, set by costs, and the rest trails under the 20-day average. The time stop is 15 trading days. At most 10 positions are open, and at most 3 per sector. Orders are delivery (CNC).

## Research decisions (22 Nov 2026)

Backtests of 2018 to Nov 2026 through the real engine ([docs/research/2026-11-22-swing-and-core-mix.md](research/2026-11-22-swing-and-core-mix.md)):

| Change | Spec | Now | Evidence |
|---|---|---|---|
| Core mix | 70/15/15 | 50/25/25 | Worst drawdown 14.4% against 18.8%; return a year 10.48% against 10.35%; the only mix tested that held the 15% limit |
| Swing stop | 2 × ATR | 3 × ATR | Part of variant E |
| Swing trend filter | none | 50-day average above the 200-day | Part of variant E |
| Swing 52-week high | none | price within 10% of it | Part of variant E |

Variant E was chosen on 2018 to Jun 2022 and checked on Jun 2022 to Nov 2026: +₹770 a trade after costs and tax, against −₹2,324 for the spec's rules. It adds little over core-only, so swing runs on paper until its 30-trade pass test, and earns live money only on that record. Each change is a setting; the spec's values can be restored for a backtest with `--set`.

## Engineering requirements (review findings 1–14)

| # | Requirement | Code | Test (tests/test_findings.py) |
|---|---|---|---|
| 1 | Exits checked every cycle before buys; forced exit 2:45 PM | `engine.py` step 4, each strategy's `exits` | `test_f1_*`, `test_swing_stop_is_checked_on_every_cycle` |
| 2 | Every fill is a position; one position per stock across parts; limits | `ledger.py`, `risk.approve_entry`, `risk.approve_core_buy` | `test_f2_*`, `test_swing_limits_*` |
| 3 | Login on every route; localhost only; typed confirmation for live | `web/app.py`, `docker-compose.yml` | `test_f3_*` |
| 4 | One strategy interface, risk engine, broker adapter | `context.build` | `test_f4_*` |
| 5 | No fresh real prices: skip and alert; random prices only in TEST | `engine._probe_exchange`, `engine._load`, `market_data.py` | `test_f5_*` |
| 6 | P&L in the ledger; brakes −8/−12/−15 from peak; survive restart | `ledger.snapshot_nav`, `risk.evaluate_brakes` | `test_f6_*` |
| 7 | Real market filter inputs | `market_filter.py`: Nifty 200-day for swing, Nifty peak for crash buying, India VIX for intraday | `test_f7_*`, `test_swing_bear_market_blocks_new_buys` |
| 8 | Sizing from each part's rules | `sizing.py`, `engine.rules_for`, `plan_core` | `test_f8_*`, `test_core_*` |
| 9 | No past-results bonus in ranking | intraday ranks on today's prices, swing on strength against the 200-day average, core on ROE | `test_f9_*` |
| 10 | Daily report from the ledger | `report.py` | `test_f10_*` |
| 11 | Mode per part in the ledger, logged and announced | `modes.py` | `test_f11_*` |
| 12 | NSE holiday calendar plus exchange-status check | `clock.py`, `engine._probe_exchange` | `test_f12_*` |
| 13 | One copy of each module | one strategy module per part | `test_f13_*` |
| 14 | Health check fails if no cycle in 10 minutes | `health.py` | `test_f14_*` |

## Where the code differs from the spec text (review fixes)

1. **Paper means real prices.** Finding 5 says "random prices exist only in paper mode". Here random prices exist only in a separate TEST mode, which can never go live. PAPER uses real Angel One prices with simulated orders.
2. **Drawdown on value per unit.** Deposits and payouts don't count as profit or loss. The peak is never reset; only the intraday 1% daily stop resets each day.
3. **Swing decides at 15:15 on the near-close price.** The spec's swing rules are written on daily closes. An order placed after the 15:30 close would only fill the next morning, so entries, the trail and the time stop are decided once a day at 15:15 (`AXON_SWING_DECISION_TIME`). Stops and the half-at-target sale are checked on every cycle.
4. **Pullback, defined.** "A pullback to the 20-day average" means a daily low at or within 1% above the 20-day average in the last 5 sessions.
5. **Target in R between 2R and 3R.** It rises in a straight line from 2R (costs ≤ 0.1R) to 3R (costs ≥ 0.2R). The open question "the backtest should decide" still stands.
6. **Core targets use equal sizes.** The size is the equity share ÷ the number of qualifying stocks, kept between 15 and 30. Below 15 stocks, the rest stays in the Nifty 50 ETF. Stocks are ranked by ROE.
7. **Core first buys at about ₹12.5 lakh.** With the 0.5% cost rule and Angel One's charges (₹20 DP charge per sale, ₹5 minimum brokerage), a stock position must be about ₹35,000 or more. That first happens with a book of about ₹12.5 lakh. Below that the core holds ETFs, as the spec says. At ₹10,000 the gold ETF order (₹900) waits until money builds up.
8. **Crash stage resets on a new Nifty peak.** The spec doesn't say when debt moves back. Here the stage resets at a new peak, and the next drift or yearly rebalance restores the target mix.
9. **Live gates.** Intraday needs its 60-trade paper test. Core and swing need a paper run of 60 days (`AXON_PAPER_RUN_DAYS`, rollout step "paper run 2–3 months"). Swing's 30-trade pass test then runs on its live record: if it fails, swing stops entering and steps back to PAPER when flat. If intraday fails its deletion test on paper, it is set to OFF when flat, and its 10% moves to the core.
10. **Partial sales count as one trade.** The half sold at target and the trailed rest form one closed position. Its profit is recorded in the month the position closes (income rule and pass tests).
11. **India VIX level** starts at 20 (`AXON_INTRADAY_MAX_VIX`). It's not in the spec; add it to the open questions.
12. **Intraday sleeve cap**: open intraday positions are capped at the 10% allocation.
13. **Payouts** are calculated at month end and recorded only when you confirm (`python -m axon income live YYYY-MM --record`).
14. **Payday**: Axon cannot move money from your bank. On payday (`AXON_PAYDAY`) it reminds you to transfer and record savings, and the core invests them the next morning.

## What to expect

- **Intraday will rarely trade.** At a 5% capital cap, a trade passes the cost test only when the 5-minute ATR is at least about 0.5–0.8% of the price. Most tier A stocks move less than that.
- **Swing at small capital:** at ₹10,000 the DP charge and minimum brokerage fail the cost test for almost every trade, so swing stays flat until capital grows.
- **The core needs its inputs:** ETF tokens in `data/core_assets.csv`, and quarterly figures in `data/fundamentals.csv`. Without fresh fundamentals (less than 135 days old) it holds only ETFs.

## Before the paper run

Run `python -m axon preflight`: it checks everything below and the Angel One connection.

- Done (22 Nov 2026): the core ETF tokens were checked against Angel One's scrip master (NIFTYBEES 10576, JUNIORBEES 10939, GOLDBEES 14428, LIQUIDBEES 11006). The universe tokens were checked, and two renamed stocks were fixed (ZOMATO is now ETERNAL; ICICIPRULI is now ICICILIFE). Market data is throttled under Angel One's limits.
- To do: the Angel One credentials and the dashboard login in `.env`.
- To do in December: add the NSE 2027 holiday list when NSE publishes it. Until then, an unlisted holiday is caught by the stale Nifty price check.
- Optional: fill `src/axon/data/fundamentals.csv` so the core can hold stocks (at ₹1 crore about 15 stocks pass the cost test); `AXON_MONTHLY_INCOME` and `AXON_PAYDAY`.
- Known limit: LIQUIDBEES pays its return as extra units rather than a rising price, so paper results won't show the debt ETF's interest (about 6–7% a year on the debt share). Switch the debt row to a growth-option liquid ETF if you want it measured.

## Not built yet

| Spec item | Notes |
|---|---|
| Backtests (core and swing on 10 years of daily data, intraday on 5-minute data) | rollout step 3; needs the adjusted price history |
| Owned price history adjusted for splits, bonuses, dividends and delisted stocks | Daily candles are checked; a jump over 20% leaves the stock out until the history is adjusted |
| Automatic download of NSE ASM/GSM lists, the full NSE/BSE universe and fundamentals | Hand-maintained files for now |
| Capacity overflow to a new part | Unused swing room stays in cash; the core does not take it |
| Delete rule against a Nifty 50 ETF over a full cycle | Needs live history; reviewed by hand at the yearly review |
| Hedge overlay, tax-aware engine | Future extensions, after a year of live core and swing results |

## Deployment notes

- Local only: Axon runs on your own machine in PAPER/TEST. LIVE stays blocked while `AXON_STATIC_IP` is empty. A registered backup IP (`AXON_BACKUP_STATIC_IP`) is also accepted.
- Intraday scan (25 Nov 2026): Angel One refuses about 1 in 4 five-minute candle requests at random, even under its limits (measured: 10 of 40, never 3 in a row). Each cycle now prices every candidate in one batch quote (50 stocks per request). The quote includes the day's average traded price, so candles are fetched only for stocks at or within 0.5% below their VWAP, strongest first. A refused stock is tried once more at the end of the queue, and the scan stops after 150 seconds or 6 refusals in a row. On real data this fetched candles for 59 of 62 shortlisted stocks in 133 s; before, about 10 per cycle.
- Swing's daily history (260 days per stock) is loaded at the 08:45 liquidity refresh and cached for the day, so the 15:15 decision does not wait on the broker.
