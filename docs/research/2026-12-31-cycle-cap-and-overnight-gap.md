# Intraday: a cap per cycle, and the overnight gap (31 Dec 2026)

Both tests use the same data and costs as the hold-winners test:
- 72 stocks, tier A days, March 2020 to December 2026.
- ₹10,000 a trade, Angel One charges plus 0.05% slippage a side (0.10% as a check).
- Out of sample: the last 40% of days.

Full tables: `reports/cycle_cap_2026-12-31.md` and `reports/overnight_gap_2026-12-31.md`.

## 1. Cap the buys in one 5-minute cycle? (`research/cycle_cap.py`)

**Why:** on 31 Dec the 09:50 cycle bought 56 stocks and carried about 80% of the day's intraday loss. Then
the owner turned the playbook (3 trades a day) off.

| Rule (VWAP momentum, VWAP exit) | Net % a trade, in | Net % a trade, out | ₹ a day, out |
|---|---|---|---|
| No cap (today) | -0.36 | -0.37 | -2,090 |
| At most 10 a cycle | -0.35 | -0.37 | -1,675 |
| At most 5 a cycle | -0.35 | -0.36 | -1,353 |
| At most 3 a cycle | -0.35 | -0.36 | -1,109 |
| At most 1 a cycle | -0.36 | -0.36 | -594 |
| At most 3 a day | -0.34 | -0.38 | -107 |
| No buys in a cycle with over 10 signals | -0.35 | -0.36 | -1,272 |

**Net % a trade by how many signals the cycle had:**

| Signals in the cycle | Net % a trade |
|---|---|
| 1 | -0.37 |
| 2-5 | -0.35 |
| 6-10 | -0.35 |
| 11-20 | -0.38 |
| 21 or more | -0.37 |

**Finding:** trades from a busy cycle are hardly worse than the rest. A cap only means fewer losing trades,
so the book loses less money a day. It does not create an edge. The 3-trades-a-day limit loses the least
money, only because it trades the least.

## 2. The overnight gap (`research/overnight_gap.py`)

This is the first of the charter's stronger intraday ideas. All five ideas are long only, with rules fixed
before running. The bar is +0.25% a trade after costs, plus the scorecard's six rules.

| Idea | Trades, out | Net % a trade, in | Net % a trade, out | Net % out (0.10%) | PF | Verdict |
|---|---|---|---|---|---|---|
| G1: gap up that holds, VWAP exit | 648 | -0.22 | -0.33 | -0.43 | 0.41 | fails |
| G2: gap up that holds, to 14:45 | 648 | -0.19 | -0.29 | -0.39 | 0.59 | fails |
| G3: gap down that bounces, VWAP exit | 759 | -0.29 | -0.37 | -0.47 | 0.35 | fails |
| G4: gap down 3% or more, buy the open, stop 1%, to 14:45 | 294 | +0.26 | +0.44 | +0.34 | 1.64 | fails (one month) |
| G5: gap down, sell when the gap fills | 1,215 | -0.38 | -0.25 | -0.35 | 0.62 | fails |

**G4 is the first result above the bar, but it is not an edge:**
- 68% of its out-of-sample profit came from April 2025, mostly one day: 7 April 2025, the tariff crash,
  when 66 stocks gapped down and bounced.
- By year: 2021 -0.25, 2022 -0.11, 2023 0.00, 2024 +0.03, 2025 +0.70, 2026 +0.40.
- Outside the crash days it is about break-even.
- Buying exactly at the 09:15 open is also optimistic.

**Finding:** G4 is a crash-day bounce, not a daily edge. Nothing is built. It could be worth a second look
as a rare event rule (a market-wide gap down), tested on many more stocks. Today's 5-minute history has
only 72 stocks; the market tape (every feed stock, saved each evening since 30 Dec) will widen that.

## Multiple testing

That makes 12 rules tested today (7 caps and 5 gap ideas). By luck, about one in 20 rules tested would look
like a pass. G4's single-month profit is the kind of result that warning is about.
