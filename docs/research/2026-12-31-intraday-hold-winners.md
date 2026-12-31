# Intraday: sell at the target, or hold winners? (31 Dec 2026)

**Question (owner):** should intraday hold a rising stock instead of selling at the 2 ATR target,
and sell only when it starts to fall?

**Test:** `research/intraday_hold_winners.py`.
- 72 stocks, tier A days, March 2020 to December 2026.
- VWAP momentum entry, first signal per stock per day up to 13:00.
- Stop at the tighter of 1.5 ATR and 1%. ₹10,000 a trade. Out at 14:45.
- Out of sample from 5 Apr 2024: 40,740 trades.
- Full table: `reports/intraday_hold_winners_2026-12-31.md`.

| Exit rule | Net % a trade, in sample | Net % a trade, out of sample |
|---|---|---|
| A: target 2 ATR (the old rule) | -0.37 | -0.38 |
| B: no target (stop or 14:45) | -0.36 | -0.37 |
| C: trail 1.5 ATR under the high | -0.37 | -0.37 |
| D: trail 1 ATR once up 2 ATR | -0.37 | -0.38 |
| E: sell on a 5-minute close below VWAP | -0.36 | -0.37 |

**Finding:**
- Gross is about 0 for every exit rule, so costs make all five lose.
- Holding winners (B, C and E) beats the target by 0.01% a trade. That is a hair, not an edge.
- The problem is the entry: it has no edge, and no exit rule fixes that.

**Decision (owner, 31 Dec 2026):** use E, the VWAP exit with no target.
- Paper adopted it at 11:56 on 31 Dec.
- From 1 Jan 2027 it is the rule in every book (paper equals LIVE).
- Under the charter's A-grade rule, intraday takes no paper trade until Research proves a positive edge.
- The lab book keeps taking every signal.
