# Protective puts on the Nifty (16 Dec 2026)

**Owner's question:** is it worth insuring the core's equity against falls with Nifty puts?

## The test

- **Code:** `research/protective_puts.py`; report `reports/protective_puts_2026-12-16.md`.
- **Period and data:** Jan 2018 – Nov 2026, Nifty index levels.
- **The hedged book** holds the Nifty and buys puts on all of it, rolled without gaps. Three
  versions:
  - 1-month puts 5% below the price, bought monthly;
  - 1-month puts 10% below, bought monthly;
  - 3-month puts 10% below, bought quarterly.
- **Pricing:** no India VIX history is stored, so puts are priced with Black-Scholes on the
  Nifty's own 20-day volatility, times 1.0, 1.2 or 1.4. On top of that come the extra cost of
  out-of-the-money puts (+2 points of volatility at 5% below, +4 at 10% below) and 3% friction.
  Option buyers normally pay above realised volatility, so the 1.2–1.4 rows are the realistic
  ones; the 1.0 row is the cheapest case.

## Result

| book | vol × | return a year | cost a year | worst fall |
|---|---|---|---|---|
| Nifty, no insurance | – | 10.73% | – | 38.4% |
| monthly, 5% below | 1.0 / 1.2 / 1.4 | 10.31 / 7.89 / 5.18% | 0.4 / 2.8 / 5.5 pts | 22.6 / 24.4 / 27.5% |
| monthly, 10% below | 1.0 / 1.2 / 1.4 | 11.42 / 10.34 / 8.97% | −0.7 / 0.4 / 1.8 pts | 24.8 / 26.2 / 27.7% |
| quarterly, 10% below | 1.0 / 1.2 / 1.4 | 11.49 / 10.00 / 8.33% | −0.8 / 0.7 / 2.4 pts | 22.8 / 25.9 / 29.2% |

- **Puts do cut the worst fall,** from 38% to about 23–29%. Almost all of that comes from one
  event, the March 2020 crash. In the other eight years the insurance was a steady cost.
- **At realistic prices** (the 1.2–1.4 rows) the insurance costs 0.4–5.5 points of return a year.
  The cheapest version is 10% below the price: 0.4–2.4 points.

## Compared with what the core already does

The core is not 100% Nifty. It holds equity 50%, gold 25% and debt 25%. That mix fell 14.4% in
2020 against the Nifty's 38%, and it earned a return instead of paying a premium. Gold and debt
cut the worst fall further than puts did (14% against 23–29%), and at no running cost.

## Decision

Puts are not added. The core's gold and debt already insure it better, and it buys more equity in
crashes (crash buying at 20% and 30% below the Nifty's peak). Puts would cost return to repeat
what the mix already does.

**Small print on the test:**
- Index levels only: dividends are left out on both sides.
- Prices come from a model, not market quotes.
- Real option prices would usually make puts more expensive, never cheaper.
