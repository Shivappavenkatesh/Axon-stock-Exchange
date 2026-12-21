# Results days: when results come out, and how the engines do on those days (3 Dec 2026)

Code: `research/results_days.py` (`python -m research.results_days`). Report:
`reports/results_days_2026-12-03.md`; release table: `data/results_history.csv`; trades:
`reports/results_days_trades_2026-12-03.csv`.

## Data
- NSE Corporate Filings > Financial Results (equities), seven yearly downloads, kept in
  `data/results_filings/`. One release = the earliest dissemination time for a stock's period end
  (later rows for the same quarter are the other statement or corrections).
- 68 of 72 stocks map. The insurers (HDFC Life, SBI Life, ICICI Prudential Life, LIC) file in
  another format and are not on this page.
- **Coverage ends March 2025.** From 2025 NSE moved results to Integrated Filing (Financials);
  the 2025 and 2026 downloads hold almost nothing after March. The study runs 1 Mar 2020 to
  31 Mar 2025. About 4% of releases are missing (Q1 FY23 for 14 stocks, Nestle before mid-2023);
  those days count as ordinary days.

## When results come out (1,313 releases)
77% after the close (the reaction is the next morning), 21% during market hours, 2% before the open.

## Results days move about twice as much
| day | abs gap % | abs open-to-close % | days with > 3% open-to-close |
|---|---|---|---|
| no results | 0.60 | 1.35 | 9.5% |
| released in market hours (same day) | 1.39 | 2.33 | 27.6% |
| released after the close (next day) | 1.51 | 2.16 | 23.7% |

## Engines on results days
Net % a trade after charges and 0.05% slippage, 2020-25:

| engine | reaction day | other days | all trades | with the gate |
|---|---|---|---|---|
| VWAP momentum | -0.34 (954) | -0.37 | -0.37 | -0.37 |
| VWAP reversion | -0.44 (482) | -0.40 | -0.40 | -0.40 |
| ORB long (all) | -0.21 (315) | -0.29 | -0.28 | -0.29 |
| ORB long (top 1) | -0.14 (163) | -0.31 | -0.26 | -0.31 |
| ORB short (Bear days) | -0.73 (36) | -0.25 | -0.27 | -0.25 |
| Learner 60 min (Rs 1 lakh) | -0.32 (41) | -0.29 | -0.30 | -0.29 |
| Learner to 14:45 (Rs 1 lakh) | -0.03 (168) | -0.15 | -0.15 | -0.15 |

- No engine does materially worse on results days, and none does well. The differences
  (0.0-0.2%) are within noise: a trade's spread is 1-2%, so with a few hundred trades the standard
  error is about 0.1-0.2%.
- The gate changes each engine's average by 0.01% or less. It neither costs nor buys return.
- It does cut risk. Trades on reaction days spread wider (VWAP momentum sd 1.11% against 0.72%),
  and the stock is 2.5 times as likely to move more than 3% in the day.
- ORB's slightly better results-day numbers are what in-play stocks look like. They are not a
  tradeable edge: ORB still loses after costs on those days.

## Decision
Keep the event gate as it is (`AXON_EVENT_FILTER` on, results day and the day after blocked for
intraday, 5 days ahead for swing). It costs nothing measurable and removes the widest-spread days.
Results days are no reason to revive any intraday engine. To test 2025-26 the history needs NSE's
Integrated Filing (Financials) downloads for Jan 2025 on.
