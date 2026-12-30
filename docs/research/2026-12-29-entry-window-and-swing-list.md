# Intraday buys after 13:00, and swing on the Nifty 500 (29 Dec 2026)

Two questions from the owner, 29 Dec: why does intraday stop buying at 13:00, and why does swing
only look at 72 stocks? Neither limit had been tested; both were starting values. Research only:
no setting has changed.

## 1. Intraday: buying after 13:00 adds nothing

**Test:** `research/entry_window.py`, report `reports/entry_window_2026-12-29.md`. VWAP momentum
(the live intraday rule) on the 72 stocks with 5-minute history, March 2020 to 29 Dec 2026, tier A
days, first signal per stock-day, ₹10,000 a trade, Angel One charges plus 0.05% slippage a side.
Only the end of the signal window moves: 13:00 (today), 13:30, 14:00, 14:15. Everything is sold at
14:45 as now.

| signal time | trades | gross a trade | net a trade |
|---|---|---|---|
| 09:30-10:00 | 64,593 | -0.01% | -0.38% |
| 10:00-11:00 | 19,660 | +0.02% | -0.35% |
| 12:00-13:00 | 4,477 | 0.00% | -0.37% |
| 13:00-13:30 | 1,468 | -0.02% | -0.39% |
| 13:30-14:00 | 1,367 | 0.00% | -0.37% |
| 14:00-14:15 | 431 | 0.00% | -0.37% |

- Gross is zero at every hour, so after about 0.37% of costs every slot loses. The afternoon is no
  better and no worse; the strategy has no edge at any time of day (as found on 27-30 Nov).
- Afternoon moves are smaller (average 0.3% against 0.6% at the open) while the cost stays the same.
- Moving the end to 14:15 adds only about 3,300 trades in six years: nearly every stock-day already
  has its first signal in the morning.
- Every window fails the pass rules in every year 2020-2026.

**Decision:** keep `entry_end` at 13:00. SKYWAYS on 29 Dec was one good afternoon among thousands
that were not.

## 2. Swing: the Nifty 500 did better than the 72-stock list

**Test:** `research/swing_wide.py`, report `reports/swing_wide_2026-12-29.md`. The real engine
(`axon.backtest`), core + swing at 70/20/10, the same periods as the allocation backtest
(in-sample 2018-01-01 to 2022-06-14, out-of-sample 2022-06-15 to 29 Dec 2026). Only the swing list
differs: today's 72 stocks, or NSE's Nifty 500 list of 29 Dec 2026 (496 stocks with an Angel One
token, the 72 included, NSE's Industry as the sector for the 3-per-sector limit). Both runs use the
same price store (`data/history_wide.sqlite3`, Angel One daily candles, 10 years).

| period | list | book return a year | worst drawdown | Sharpe | swing trades | swing avg ₹ after costs and tax | swing PF | swing pass test |
|---|---|---|---|---|---|---|---|---|
| in-sample | 72 list | 12.76% | 15.5% | 1.41 | 411 | +1,852 | 1.24 | yes |
| in-sample | Nifty 500 | 14.16% | 17.5% | 1.47 | 437 | +4,058 | 1.35 | yes |
| out-of-sample | 72 list | 10.22% | 9.6% | 1.39 | 389 | -25 | 1.05 | no |
| out-of-sample | Nifty 500 | 11.99% | 9.9% | 1.44 | 406 | +1,627 | 1.17 | yes |

Nifty a year: 9.67% in-sample, 11.07% out-of-sample.

- The wider list was better in both periods: +1.4 and +1.8 points a year on the whole book, about
  twice the swing profit a trade, a slightly higher Sharpe, and 0.3-2 points more drawdown.
- The number of trades barely changes (the swing allocation, not the candidates, sets how many are
  held), so the gain comes from choosing among more stocks.
- Out of sample the 72 list loses its edge (₹-25 a trade, PF 1.05); the Nifty 500 keeps one
  (₹+1,627, PF 1.17), but it is still below the LIVE gate's PF > 1.3.

**Limits:**
- Survivorship bias. Stocks that left the Nifty 500 or were delisted since 2018 are missing. That
  flatters the wider list more than the 72 (more mid and small companies, and today's list is
  partly made of past winners). The engine's liquidity tiers use each day's own traded value, so a
  stock that was small in 2018 could not be traded in 2018, which removes part of the bias, not all.
- Dividends are not added back; stops fill at the day's low and targets at its high.
- One market history (one crash, one long bull market).

**Decision (proposed, not applied):** run the Nifty 500 list as a swing challenger in the paper
lab book first, beside the 72, before changing `universe_file`. Before that, a survivorship check:
NSE's past Nifty 500 lists (index reconstitutions since 2018) to see how much of the gain comes
from stocks that only joined the index later.

### Survivorship check (29 Dec 2026, evening)

`research/swing_survivorship.py`, report `reports/swing_survivorship_2026-12-29.md`. Same engine,
settings, prices and periods as above. The only change is the list: the Nifty 500 as NSE published it
near the start of each period, from web.archive.org copies of NSE's `ind_nifty500list.csv`
(`data/research/nifty500_past/`). Old symbols were mapped to today's by ISIN. 210 more stocks were
downloaded into `data/history_wide.sqlite3`.

Of the 501 stocks in the Oct 2018 Nifty 500, only 264 are in today's list.

| period | list | book return a year | worst drawdown | Sharpe | swing trades | swing avg ₹ | swing PF |
|---|---|---|---|---|---|---|---|
| in-sample | 72 list | 12.76% | 15.5% | 1.41 | 411 | +1,852 | 1.24 |
| in-sample | Nifty 500 of today (survivors) | 14.16% | 17.5% | 1.47 | 437 | +4,058 | 1.35 |
| in-sample | Nifty 500 of Oct 2018 | 9.87% | 15.8% | 1.07 | 445 | -59 | 1.03 |
| out-of-sample | 72 list | 10.22% | 9.6% | 1.39 | 389 | -25 | 1.05 |
| out-of-sample | Nifty 500 of today (survivors) | 11.99% | 9.9% | 1.44 | 406 | +1,627 | 1.17 |
| out-of-sample | Nifty 500 of May 2022 | 10.21% | 10.2% | 1.25 | 401 | +103 | 1.05 |

**Result:** the whole gain of the wide list was survivorship. Using the list as it really was:
- In-sample, the wide list is worse than the 72 list. Its return a year is close to the Nifty's
  (9.87% vs 9.67%).
- Out-of-sample, it ties the 72 list (PF 1.05 each).

**Limits:**
- Stocks no longer traded have no history and stay out: 63 of the 2018 list, 24 of the 2022 list.
  They include the collapses (DHFL, Jet Airways, the Future group, Lakshmi Vilas Bank), so the
  as-it-was list is still somewhat flattered.
- The 72 list was itself picked recently, so it carries survivorship too. Its own edge is probably
  smaller than shown.

**Decision:**
- Do not widen the swing list.
- The forward challenger (`research/swing_challenger.py`) still runs every night. It has no
  survivorship, runs after the learner and trades nothing. It judges at 60 closed trades a list.

### Owner's decision (29 Dec 2026, night): swing considers all stocks

The owner chose to have swing consider every stock on the market list in the paper book, despite
the survivorship result. The backtests show a tie, not a loss, and paper is where it gets tested.

**What changed:**
- **Swing list.** `data/swing_universe.csv` is rebuilt every night by `build-universe`. It holds the
  72 of `universe.csv` plus the market list: 2,390 NSE-traded company shares by median traded
  value.
  - The liquidity tiers still decide what swing may buy: tier A or B, at least ₹5 crore traded a
    day, which is about 1,000 stocks.
  - The core keeps the 72.
  - Intraday keeps its top 1,000.
- **Sectors.** They come from NSE's Nifty Total Market and Nifty Microcap 250 files
  (`data/sectors/`, refreshed monthly). That gives 744 of 2,390 swing stocks and 711 of 1,000
  intraday stocks (the intraday list had none before, which was a gap in the peer review). Smaller
  stocks have no sector. The paper book has no sector limit.
- **Prices.** The nightly daily store (`python -m axon daily-store`, `data/daily_all.sqlite3`)
  fetches every swing stock's daily candles after 16:00. The 08:45 refresh and the 15:15 decision
  read it and make no request for the wide list.
  - If the store missed a night, swing scans only the 72, which are fetched as before.
  - Held stocks are always fetched.
- **Challenger.** `research/swing_challenger.py` now replays three lists, all fixed on 29 Dec 2026:
  the 72, the Nifty 500 and all stocks.
  - Verdict at 60 closed trades a list.
  - If no wider list beats the 72, propose going back to the 72.

### Owner, same night: ETFs, REITs, "mutual funds etc." for swing and intraday

The owner asked that swing and intraday look at "all the stocks, mutual funds, ETF etc" before
picking candidates. Of what trades on NSE (28 Dec 2026 file; the last column counts those trading at
least ₹5 crore a day):

| kind | listed | ≥ ₹5 cr a day | decision |
|---|---|---|---|
| company shares (EQ) | 2,461 | 925 | in (already) |
| ETFs | 372 | 52 | in for swing and intraday, except the money-market and bond ETFs and the core's own four |
| REITs and InvITs (RR, IV) | 16 | 11 | in for swing only (not intraday) |
| SME shares (SM, ST) | 459 | 3 | out: sold in lots of ₹1 lakh or more; the sizing does not handle lots |
| trade-for-trade shares (BE, BZ) | 201 | 6 | out: the exchange's own warning flag; no intraday allowed |
| bonds and government securities | ~150 | 2 | out: not what the swing or intraday rules are for |
| mutual funds | n/a | n/a | not possible (see below) |

- **Mutual funds** are not traded on the exchange during the day. They are bought or sold at one
  price (NAV) fixed after the close, through a fund platform, not as an exchange order, so they cannot
  be a swing or intraday candidate. ETFs are the exchange-traded form of the same index funds, and
  they are in.
- **The core's own ETFs** (NIFTYBEES, JUNIORBEES, GOLDBEES, LIQUIDBEES) stay out of swing and
  intraday, so two parts never hold the same units in one demat account. Other fund houses' Nifty and
  gold ETFs are in.
- **ETF sectors** are "ETF: equity", "ETF: gold", "ETF: silver" and "ETF: international";
  REITs and InvITs are "REIT/InvIT".
- **Costs:** the cost model charges ETFs the share rate of STT, which is higher than the ETF rate,
  so ETF results are, if anything, understated.
- **Intraday** keeps the top 1,000 by traded value, now ranked across shares and ETFs together.
  The 1,000th trades ₹5.4 crore a day, just above the tier B floor (₹5 crore), so nothing that
  intraday could trade is left out.

The lists on 29 Dec 2026:
- market list 2,734 (2,390 shares, 328 ETFs, 16 REITs/InvITs);
- swing list 2,731;
- intraday list 1,000, including 38 ETFs.
