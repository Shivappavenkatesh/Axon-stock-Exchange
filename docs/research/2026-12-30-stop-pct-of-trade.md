# Stop as a % of the trade: no trade loses more than 1% of the money in it (30 Dec 2026)

**Owner, 30 Dec 2026:** SHUKRAMED lost 1.93% of the money in it. The owner means the 1% limit to
apply to each trade, measured against the trade, not against the book.

**Test:** `research/stop_pct.py` (intraday) and `research/swing_hold_winners.py` (swing).
- Intraday: VWAP momentum on the 72 stocks, 2020-03 to 2026-12, ₹10,000 a trade. Only the stop
  changes.
- Swing: the real engine, with the owner's hold-winners rule. The stop is capped at 1% or 2%.

## Intraday (out of sample, from 2024-04)

| stop | net % a trade | win % | stopped % | trades losing > 1% | worst % |
|---|---|---|---|---|---|
| 1.5 ATR (before) | -0.37 | 35.8 | 53 | 9.3% | -4.38 |
| **tighter of 1.5 ATR and 1% (adopted)** | -0.38 | 35.6 | 54 | 9.5% | -1.37 |
| always 1% | -0.39 | 42.9 | 25 | 28.4% | -1.45 |
| tighter of 1.5 ATR and 0.85% | -0.38 | 35.5 | 54 | 9.8% | -1.24 |

- **The cap costs almost nothing.** On these stocks the ATR stop is already a median 0.48% below the
  buy price, so the cap only changes trades with wide stops.
- **It caps the worst trade near 1%.** About 9% of trades still lose more than 1% after costs (about
  0.37% of the trade at ₹10,000) and slippage through the stop.
- **Intraday still loses money** under every stop tested, as found before.

## Swing (72 list, 70/20/10)

| period | stop | return a year | swing trades | avg ₹ | PF |
|---|---|---|---|---|---|
| in-sample | 3 ATR (now) | 11.55% | 294 | +1,273 | 1.17 |
| in-sample | capped at 1% | 10.26% | **0** | - | - |
| in-sample | capped at 2% | 8.51% | 527 | -1,899 | 0.82 |
| out-of-sample | 3 ATR (now) | 11.10% | 241 | +2,175 | 1.31 |
| out-of-sample | capped at 1% | 9.53% | **0** | - | - |
| out-of-sample | capped at 2% | 7.67% | 446 | -2,576 | 0.73 |

- **At 1%, the cost test refuses every swing trade.** Delivery costs are more than 20% of a 1% risk.
- **At 2%, swing loses money.** Normal daily swings hit the stop: only 24% of trades win, and the
  profit factor is 0.73-0.82.

## Decisions (30 Dec 2026)

- **Intraday:** the stop is the tighter of 1.5 ATR and 1% below the buy price.
  `IntradayRules.stop_max_pct` 1.0, set with `AXON_INTRADAY_STOP_MAX_PCT`.
- **Swing:** not capped (`stop_max_pct` 0). The 3 ATR stop stays, pending the owner's decision.
- **LIVE note:** with a 1% stop, the cost test (costs ≤ 20% of risk) needs costs under 0.2% of the
  trade. That holds for trades of a few lakh, not for small ones. The paper intraday cost test is
  off, so paper is unaffected.
