# Research: swing redesign and core mix (22 Nov 2026)

**Result:** the spec's swing rules lose money in both halves of 2018–2026. A combined variant (wider stop, trend filter, near 52-week high) was the only one with an edge in-sample, and it kept a small edge out-of-sample. But it adds almost nothing over leaving the money in the core. A 50/25/25 core mix met the 15% drawdown limit with no loss of return over this period.

Method: `python -m axon backtest` replays daily Angel One history (split- and bonus-adjusted) through the real engine, with ₹1 crore, simulated reviews after a −15% lock, and a 6% assumed yield on the debt ETF. Swing variants were chosen on 1 Jan 2018 – 14 Jun 2022 only. Only the winner and the baseline were then run on 15 Jun 2022 – 20 Nov 2026. Tax is netted per financial year.

## Swing, in-sample (2018 – Jun 2022)

| Variant | Settings | Return a year | Worst drawdown | Trades | Win rate | Avg per trade after costs and tax |
|---|---|---|---|---|---|---|
| A: spec rules | — | 7.35% | 21.3% | 470 | 43% | −₹1,209 |
| B: wider stop | `swing.stop_atr=3.0` | 8.13% | 19.3% | 494 | 46% | −₹257 |
| C: trend filter | `swing.require_ma_stack=true` | 7.14% | 22.0% | 466 | 43% | −₹1,598 |
| D: near 52-week high | `swing.near_high_pct=10` | 6.93% | 21.7% | 468 | 43% | −₹1,419 |
| **E: B + C + D** | all three | **10.09%** | 20.2% | 487 | 49% | **+₹1,410** |

The Nifty 50 returned 9.67% a year over the same period.

## Out-of-sample (Jun 2022 – Nov 2026)

| Book | Return a year | Worst drawdown | Sharpe | −15% locks | Swing avg per trade |
|---|---|---|---|---|---|
| Core + swing A | 8.47% | 15.9% | 0.69 | 2 | −₹2,324 |
| **Core + swing E** | **10.57%** | **12.9%** | **0.83** | 0 | **+₹770** |
| Core only | 10.49% | 7.4% | 0.85 | 0 | — |
| Nifty 50 | 11.87% | | | | |

Swing E's exits out-of-sample: 119 stop-losses averaging −₹40,774, 289 time stops averaging +₹9,316, 30 trails averaging +₹96,173.

## Core mix (full 2018 – Nov 2026, core only)

| Equity / gold / debt | Return a year | Worst drawdown | −15% locks | Sharpe |
|---|---|---|---|---|
| 70 / 15 / 15 (spec) | 10.35% | 18.8% | 2 | 0.56 |
| 60 / 20 / 20 | 10.41% | 16.6% | 1 | 0.60 |
| 50 / 25 / 25 | 10.48% | 14.4% | 0 | 0.65 |

## Reading

1. **Swing A should not get live money.** It fails its pass test in both halves.
2. **Swing E is a real improvement and survived out-of-sample, but it barely beats doing nothing.** It earned 0.08% a year more than core-only, for almost twice the drawdown. The 30% would do about as well in the core. Swing E earns a place as a paper challenger, not live money.
3. **50/25/25 meets the 15% limit in this period.** Gold's strong run in 2024–2026 helped the result, so the drawdown benefit, which comes from the mix itself, is more reliable than the return.
4. **The Nifty beat every Axon book in 2022–2026.** That was a strong bull market. The core's gold and debt cost return in rallies and paid off in the 2018, 2020 and 2022 falls.

## Limits

- Survivorship bias: only today's 72 stocks, which flatters swing.
- The core holds ETFs only, because there is no history of fundamentals.
- Dividends are not included.
- Stops fill at the day's low and targets at the high.
- One market history: 2018–2026 has one crash (2020) and one long bull market.
- Five swing variants were tried, so E's in-sample edge is partly selection. The out-of-sample run is the honest figure.

Reports and JSON for each run are in `reports/backtests/` when re-run. Commands: `python -m axon backtest --start 2018-01-01 --end 2022-06-14 --set swing.stop_atr=3.0 --set swing.require_ma_stack=true --set swing.near_high_pct=10`.
