# 5% profit targets for swing and intraday: per trade and per day (15 Dec 2026)

**Owner's request:** make 5% and exit. It was first built as a per-trade rule (sections 1–2). The
owner then said they meant **daily** returns. Section 3 covers the daily rule, which is the one
now in use. The per-trade rule is off by default.

## 1–2. Per trade: sell a position once it is up 5% on its entry price

**Built:**
- `take_profit_pct` (5.0) in `SwingRules`, `IntradayRules` and `OrbRules`. One setting in `.env`
  controls all three: `AXON_TAKE_PROFIT_PCT`, where 0 switches the rule off.
- The check lives in `axon.strategies.base.take_profit`. It runs on every cycle, after the stop and
  before any other exit. That puts it ahead of swing's half sale at 2–3R, which is about 9–15%, so
  for swing it replaces that rule.
- The paper book, the lab book and the backtests all use the same strategy code, so all three
  apply the rule.

## Swing: engine backtest, core 70 / swing 20 / intraday 10

| run | 2018 – Jun 2022 a year | worst DD | Jun 2022 – Dec 2026 a year | worst DD |
|---|---|---|---|---|
| no take-profit (rules until today) | 11.93% | 16.0% | 10.70% | 9.8% |
| 5% take-profit, as the backtest fills it | 13.45% | 15.3% | 13.62% | 9.9% |
| 5% take-profit, fills re-priced at the 5% level | about 9.8% | – | about 11.4% | – |

**Why the third row.** The daily backtest checks targets on its 13:30 cycle, which is priced at
the day's high, and sells at that high. The take-profit exits averaged a 6.5–6.7% gain there. A
live order sells as the price crosses 5%. Re-priced at the 5% level, or at the open when a stock
gaps above it, those exits average a 5.1% gain. That overstated the backtest by ₹23.9 lakh in the
first period and ₹14.8 lakh in the second, on ₹1 crore. The backtest's R-based targets have the
same flaw, so a fair fill model for target exits is a fix the backtest still needs. Stops fill at
the day's low, which errs the other way.

The rule also changes how trades end. With it: 358 / 290 take-profit exits (two periods), more
stop-outs (158 / 127 against 100 / 102), and the time-stopped trades turn from small gains into
small losses. The winners that used to run to the trail (₹60–75k each) are cut at about ₹20k.

**Verdict.** At realistic fills the rule is 2 points a year worse in the first period and 0.7
points better in the second. That is not a proven improvement, and it is the same mixed result as
the fixed half-sale target tested earlier today.

## Intraday: VWAP strategy on 5-minute history, 2020–2026, 72 stocks

| exit rule | trades | net R a trade | take-profit exits |
|---|---|---|---|
| live rule (VWAP trail, 2 ATR target), with 5% take-profit | 269,801 | −0.423 | 54 |
| the same rule before the take-profit (27 Nov report) | 267,912 | −0.423 | – |
| stop or 14:45 only | 118,372 | −0.355 | – |
| stop, 5% take-profit or 14:45 | 118,845 | −0.355 | 693 |

Large-cap stocks seldom gain 5% after a 09:30–13:00 entry and before 14:45. The live rule's own
target, 2 × 5-minute ATR, is about 0.5–1%, and it is hit first. The take-profit makes no
difference to intraday, either way.

## 3. Per day: the daily profit lock (in use)

**Rule.** Once a part's P&L for the day reaches `daily_profit_lock_pct` (5%) of that part's
allocation:
- every position in that part is sold;
- the part takes no new entries for the rest of the day.

**Today's P&L, defined:**
- intraday: as for the 1% daily loss stop;
- swing: marked from the last price recorded since the position was opened (the previous
  session), or from the entry price for a stock bought today. Gains made on earlier days do not
  count.

**Settings.** `AXON_DAILY_PROFIT_LOCK_PCT` sets the level (0 = off). The code is
`RiskEngine.check_daily_profit_lock`, applied at step 4 of the engine cycle.

**At today's ₹1.02 crore book,** 5% of the allocation means:
- intraday: about ₹51,000 a day (10% allocation). The best paper intraday day so far made ₹2,275;
- swing: about ₹1.02 lakh a day (20% allocation).

**Bug found and fixed by the backtest.** A stock bought at 15:15 has no price mark that day,
because marks are taken before entries. The first version then used an old mark from an earlier
holding of the same stock, sometimes months old, and counted weeks of gains as one day's. That
made the lock fire 33 times in 2022–26. Marks are now read only from after the position's entry,
and a test covers it.

**Swing backtest after the fix** (core 70 / swing 20 / intraday 10, engine, daily history):

| period | no lock | 5% daily lock | lock days | lock sales re-priced at the day's close |
|---|---|---|---|---|
| 2018 – Jun 2022 | 11.93% a year | 11.74% | 5 | about 11.38% |
| Jun 2022 – Dec 2026 | 10.70% a year | 11.92% | 1 (3 Jun 2024) | about 11.84% |

**Reading.** A 5% day for the whole swing allocation happened 6 times in nearly nine years. The
lock days were broad rallies: Feb and Apr 2021, Oct 2021, and 3 Jun 2024, the exit-poll day before
the election-result fall. The out-of-sample gain comes from that one day. The in-sample period is
slightly worse. This is a rare event, not an edge.

**Fill caveat.** The backtest sells at the price of the cycle that triggers the lock. Here that
was always the 13:30 cycle, which is priced at the day's high. Re-pricing at the close gives the
lower bound shown in the table.

For intraday, no backtest is needed to see it: a ₹51,000 day would need every intraday position
to gain about 5% at once, and the strategy's own targets are 0.5–1%.

## Decision

- **Daily profit lock: on at 5%** for swing and intraday, as the owner directed. It rarely fires
  and costs little when it does. It caps a very good day; it does not create one.
- **Per-trade take-profit: off** (`take_profit_pct` 0). It is kept as a setting
  (`AXON_TAKE_PROFIT_PCT`). At fair fills its backtest was mixed.
- LIVE gates are unchanged. Swing still needs 60 paper trades averaging at least +0.30% net, with
  profit factor above 1.3.
- **"Market up or down":** Axon buys only. When the market falls, swing's market filter stops new
  buys. Short selling is not built:
  - delivery (swing) shorts are not allowed in the NSE cash market;
  - intraday shorts would be a new strategy, and every intraday engine tested so far has failed
    on the long side too.
