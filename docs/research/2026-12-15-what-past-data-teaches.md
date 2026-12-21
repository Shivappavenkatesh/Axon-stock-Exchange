# What past data teaches, and the capital split (15 Dec 2026)

Everything Axon has tested since 22 Nov 2026 on its own NSE data (daily 2016-26, 5-minute bars
for 72 stocks 2020-26, results dates 2020-26), in one place, with the decisions taken from it.

## 1. The scoreboard

Out-of-sample net is the last 40% of days, after Angel One charges and 0.05% slippage a side.

| Idea | Data | Gross a trade | Net a trade | Verdict |
|---|---|---|---|---|
| VWAP momentum (live intraday engine) | 268k trades, 2020-26 | ~0 (+0.006 to +0.019R) | −0.36 to −0.43R | no edge; paper lab −0.41R matches |
| ORB long / short (24 variants) | 2020-26 | +0.1 to +0.6R before costs | ≈0 or negative | fails; long-only negative everywhere |
| Scope scorecard: ORB, VWAP momentum, VWAP reversion, ORB short | 2020-26 | −0.01 to +0.12% | −0.25 to −0.38% (₹10k) | none passes |
| Sector leader, last-hour momentum (24 variants) | 2020-26 | −0.04 to +0.11% | −0.08 to −0.23% (₹1 L) | none passes |
| 3-5 day loser reversal (16 variants) | daily 2016-26 | +0.00 to +0.07% vs market | −0.32 to −0.39% | none passes |
| High win-rate rules / best win-rate stocks | 2020-26 | — | 84% win rule −0.30% | win rate is not edge |
| Learner (walk-forward ML, 26 features) | 921k stock-times | +0.08 / −0.08% | −0.10 / −0.26% (₹1 L) | fails; rank IC ~0 since Dec 2024 |
| Results days as a filter | 2020-25 | engines no worse on results days | gate changes net ≤ 0.01% | keep the gate (cuts risk) |
| **Results-day drift, intraday (4 engines)** | 1,883 releases 2020-26 | −0.0 to +0.31% | ₹10k: −0.06 to −0.37%; ₹1 L: −0.18 to +0.13% | none passes |
| **Results-day drift, daily: +3% day, hold 5** | 2020-26 | +0.83% (last 40%) | +0.44% | equals the Nifty over the same days (+0.43%): no excess |
| **Results-day drift, daily: +3% day, hold 20** | 2020-26 | +1.29% (last 40%) | +0.90% vs Nifty +0.18% | fails: faded from +3.9% to +0.9%, one month carries it |
| Swing variant E (live swing rules) | daily 2018-26 | — | in-sample +₹1,410, OOS +₹770 a trade | weak; adds risk, not return |
| Core only (50/25/25 ETFs) | daily 2018-26 | — | 10.5-10.6% a year OOS | the credible part |

Reports: `reports/` (vwap_backtest, orb_backtest, intraday_scorecard, sector_lasthour_backtest,
reversal_backtest, learner_backtest, results_days, results_drift, allocation_backtest).

## 2. The lessons

1. **Costs decide everything.** An intraday round trip costs about 0.37% at ₹10,000 and 0.18% at
   ₹1 lakh; a delivery round trip about 0.39-0.40% (STT 0.1% a side). Every price pattern tested on
   these 72 liquid stocks makes 0 to 0.1% gross. None clears the cost.
2. **Price-only intraday patterns are spent.** Nine engines, 70+ variants, an ML model: gross ≈ 0.
   The faint patterns that existed in 2020-23 (ORB, learner IC +0.02) disappeared from 2024.
3. **News carries the only real moves.** Results days move a stock about twice as much (gap
   1.5% vs 0.6%; 24-28% of days move >3% vs 9.5%). But the move is priced by 09:30: following or
   fading it intraday earns no more than costs. The slow drift after a strong result was real in
   2020-23 (+3.9% over 20 days) and has mostly gone (+0.6% gross in 2025-26).
4. **Simulators are calibrated.** The paper lab book's −0.41R matches the backtest's −0.36 to
   −0.43R, so backtest verdicts can be trusted for these engine types.
5. **Win rate is a dial, not an edge;** a short lucky streak is not evidence. Judge by net per
   trade, out of sample, against a random-picks control.
6. **Swing adds risk, not return.** Out of sample (Jun 2022 - Dec 2026): core only 10.6% a year,
   drawdown 6.9%, Sharpe 2.1; with swing at 30%: 9.3%, drawdown 10.4%.

## 3. Paper record so far (25 Nov - 14 Dec 2026)

Book ₹1,01,77,748 (+1.8%), drawdown 0.7%. Swing: 1 closed trade, open +₹1.73 lakh. Intraday:
20 of 60 trades, average −₹1,634. Lab book: 1,392 signals, −0.46R; the cost test blocked 1,125
(they lost −0.47R) and the allocation blocked none. Learner: 36 trades, net −0.28% (random picks
−0.37%). Too early to judge anything; all consistent with the backtests.

## 4. Capital split: tested and decided

Real engine, daily history; intraday is not simulated, and a part that is not running has its
share **held in the debt (liquid) ETF**, as it would be in the live book while intraday is paper-only.

| Split (core / swing / intraday) | Return a year, in-sample 2018-22 | Out-of-sample 2022-26 | OOS worst drawdown | OOS Sharpe |
|---|---|---|---|---|
| 60 / 30 / 10 (until today) | 12.0% | 9.3% | 10.4% | 1.16 |
| 40 / 20 / 40 (proposed) | 9.8% | 9.2% | 6.5% | 1.71 |
| **70 / 20 / 10 (adopted)** | **11.9%** | **10.7%** | 9.8% | 1.39 |
| core only | 11.1% | 10.6% | 6.9% | 2.13 |
| 40 / 20 / 40, swing sells half at +5% | 9.5% | 10.4% | 5.8% | 1.93 |
| 40 / 20 / 40, swing sells half at +10% | 9.5% | 10.0% | 6.0% | 1.81 |

Decisions:
- **70 / 20 / 10 from 15 Dec 2026** (`config.py`). Swing is cut to 20% as proposed; the 10% goes to
  the core, the only part with evidence. 40/20/40 was not adopted: intraday cannot use the money (its
  allocation never limited a single paper trade), so 40% would sit in a liquid fund in the live book
  and cost about 1.5-2 points a year.
- **"Long-term" means the core's ETF holdings.** Swing positions stay swing positions: after the
  half-sale at target, the rest trails the 20-day average and is sold; nothing is re-labelled
  long-term. Cash a part does not use is held in the debt ETF.
- **No fixed 5-10% swing target.** It was better out of sample but worse in sample, so the evidence
  is not consistent. The setting exists (`swing.target_pct`, default off) for future tests.
- **LIVE gates (`evaluation.py`, `modes.py`).** Intraday: 60 paper trades, average net ≥ +0.30% a
  trade after costs and tax, profit factor > 1.3, not carried by its best 3 days. Swing: the same,
  with 60 paper trades (was: allowed after the paper run unless 30 trades had failed).
- **Intraday stays in PAPER as research.** A failed 60-trade paper test no longer switches it OFF
  (that would also stop the lab book recording it); it alerts once and LIVE stays blocked.

## 5. What is left to test

- Pre-open plus news ORB (scope edge 6): needs a daily pre-open and announcements collector; no
  free archive exists.
- Larger, news-driven universe (mid caps on results days) where gaps are bigger; costs as a share
  of the move would be lower.
- The 15:15/15:20 bar gap since Aug 2026 in the 5-minute data still needs explaining.
