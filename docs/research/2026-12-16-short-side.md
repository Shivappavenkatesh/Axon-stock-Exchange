# Profit from the fall: intraday short selling tested (16 Dec 2026)

**Owner's request:** book profit from the fall as well as the rise.

## What can short at all

In the NSE cash market a short must be bought back the same day. Only intraday can short. A
swing or core position cannot profit from a fall without futures or options, which are out of
scope (`docs/AXON_INTRADAY_SCOPE.md`).

## The test

- **Code:** `research/short_side.py`; report `reports/short_side_2026-12-16.md`.
- **Strategy:** the live intraday strategy (VWAP momentum) mirrored for shorts, with the rules
  fixed before the run:
  - entry below VWAP on a steady fall or a VWAP rejection;
  - stop 1.5 × ATR above the entry, target 2 × ATR below it;
  - exit on a close above VWAP, or with the "stop or 14:45 only" rule.
- **Data:** tier A stocks, 5-minute history Mar 2020 – Dec 2026, about 125,000–286,000 trades
  for each version.
- **Market types,** known before the day's entries:
  - bull or bear: Nifty's previous close against its 200-day average;
  - gap up or gap down: Nifty's open against the previous close.
- **Costs and sizing:** sized as the paper book, with Angel One charges and 0.05% slippage a side.

## Result: no version passes, long or short, in any market type

| side | best version | gross a trade | net a trade | OOS net |
|---|---|---|---|---|
| long | stop or 14:45, bear market | +0.04% | −0.11% | −0.13% |
| short | stop or 14:45, all days | +0.05% | −0.11% | −0.13% |
| short | stop or 14:45, bear market | +0.02% | −0.14% | −0.17% |
| short | live rule (VWAP exit), all days | +0.02% | −0.14% | −0.15% |

- **The short side is the mirror of the long side:** before costs it makes about zero, and after
  costs it loses about 0.1–0.15% a trade.
- **Shorting in a bear market is no better.** The bear-market shorts are slightly worse, so
  knowing the market's direction does not help these 5-minute rules.
- **The long side matches the 27 Nov VWAP backtest** (−0.42R), which checks the harness.
- To pass, a version needs +0.30% a trade out of sample. The best is −0.11%. The gap is the
  ≈0.15% cost of a round trip, plus an edge that doesn't exist.

## Decision

The short side is not built into the engine. The engine, ledger and broker would all need it,
for a strategy that loses on six years of data. Axon already uses falls in the way the data
supports:
- the core's rebalancing sells what has risen and buys what has fallen;
- the core's crash buying moves debt into equity 20% and 30% below the Nifty's peak;
- swing steps aside when the Nifty is below its 200-day average.
