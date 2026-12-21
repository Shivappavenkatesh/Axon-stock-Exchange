# Morning move 09:15-10:30 (17 Dec 2026)

**Question (owner):** the 09:15-10:30 window shows the day's biggest moves; can Axon buy by that
pattern for intraday?

**Test:** `research/morning_move.py`, report `reports/morning_move_2026-12-17.md`. 72 stocks,
NSE 5-minute bars Apr 2020 - 16 Dec 2026, tier A days (113,315 stock-days), out of sample from
10 Apr 2024. Rules were fixed before running. Long only, out at 14:45, Angel One charges.

**The observation is true.** 5-minute bars move 1.8x more before 10:30 (0.199% vs 0.110%). The
day's high is set before 10:30 on 55% of days and the low on 49%, against 20% if spread evenly.

**But it does not predict the rest of the day.** The correlation between the 09:15-10:30 move and
the 10:30-14:45 move is +0.006, which is zero. A big morning is when the day's move *finishes*,
so buying at 10:30 usually buys near the high.

| engine | gross % out | net % out (₹25k) | net % out (₹1 L) |
|---|---|---|---|
| Top 3 morning gainers, stop at morning low | -0.03 | -0.36 | -0.21 |
| Top 3 gainers, no stop | -0.02 | -0.35 | -0.20 |
| Every stock up >= 1.5% | +0.02 | -0.31 | -0.16 |
| Break above the 09:15-10:30 high | +0.03 | -0.30 | -0.15 |
| Breakout + morning volume >= 1.5x | +0.05 | -0.29 | -0.14 |
| Top 3 on days the market rose | -0.01 | -0.34 | -0.19 |
| Bottom 3 bounce | -0.05 | -0.38 | -0.24 |

None passes a single quality rule; every engine loses in every year 2020-2026. Gross edge is
about 0 and the cost wall is 0.33% (₹25k) or 0.18% (₹1 L) a round trip.

**Decision:** not built. This joins ORB, VWAP, sector leader, last hour, reversal and short side:
NSE large-cap intraday direction after the open is not predictable from price alone.

## 09:30-10:30 window (owner's follow-up, same day)

`python -m research.morning_move --from 09:30`, report `reports/morning_move_from0930_2026-12-17.md`.
Leaving out the first 15 minutes changes nothing. The window moves 1.5x the rest of the day,
but its link to 10:30-14:45 is -0.016. Net out of sample at ₹25k runs from -0.28% (breakout +
volume) to -0.42% (every stock up 1.5%). None passes; gross is between -0.09% and +0.05%.
