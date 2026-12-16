"""Protective puts on the core's equity: does insuring the Nifty against falls pay for itself?
(owner's question, 16 Dec 2026)

The equity being insured is the Nifty 50 (the core's equity is the Nifty ETF). Rules fixed
before the run, Nov 2017 .. Nov 2026 (daily history; the first year warms up volatility):
- the hedged book holds the Nifty and buys Nifty puts on the full amount, rolled:
    monthly-5   1-month puts 5% below the price, bought on the first trading day of each month
    monthly-10  1-month puts 10% below
    quarterly-10  3-month puts 10% below, bought every third month
  At expiry the put pays max(strike - Nifty, 0); the premium is paid from the book.
- price: Black-Scholes with r = 6.5%, dividend yield 1.3%, volatility = the Nifty's realised
  20-day volatility times a multiplier (1.0 = as cheap as options ever get; 1.2 and 1.4 are
  closer to India VIX, which usually sits above realised), plus the skew out-of-the-money
  puts carry (+2 points 5% out, +4 points 10% out), with a 10% floor;
- friction: 3% of the premium (bid-ask, brokerage, STT on exercise).
No India VIX history is stored, hence the multipliers: if puts do not pay at 1.0, real prices
are worse. The unhedged Nifty is the comparison. Index levels only (no dividends, both sides).

  python -m research.protective_puts
"""

from __future__ import annotations

import math
import statistics
from datetime import date
from pathlib import Path
from typing import List, Sequence

R, Q = 0.065, 0.013
FRICTION = 0.03
VARIANTS = {"monthly-5": (21, 0.05, 1), "monthly-10": (21, 0.10, 1), "quarterly-10": (63, 0.10, 3)}
SKEW = {0.05: 0.02, 0.10: 0.04}
MULTS = (1.0, 1.2, 1.4)


def norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def put_price(s: float, k: float, t: float, vol: float) -> float:
    d1 = (math.log(s / k) + (R - Q + vol * vol / 2) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    return k * math.exp(-R * t) * norm_cdf(-d2) - s * math.exp(-Q * t) * norm_cdf(-d1)


def realised_vol(closes: Sequence[float], i: int, n: int = 20) -> float:
    rets = [math.log(closes[j] / closes[j - 1]) for j in range(i - n + 1, i + 1)]
    return statistics.pstdev(rets) * math.sqrt(252)


def simulate(days: List[date], closes: List[float], variant: str, mult: float, start: int) -> List[float]:
    """Daily value of ₹1 in the hedged book from `start`. Each put runs from one purchase day to
    the next (the first trading day of the month, every `every` months), so there are no gaps."""
    tenor, otm, every = VARIANTS[variant]
    units, cash = 1.0 / closes[start], 0.0
    put = None  # (strike, quantity)
    values = []
    month_count = -1
    for i in range(start, len(closes)):
        if i == start or days[i].month != days[i - 1].month:
            month_count += 1
            if month_count % every == 0:
                s = closes[i]
                if put is not None:  # the old put expires: its value is paid out
                    cash += put[1] * max(put[0] - s, 0.0)
                units, cash = (units * s + cash) / s, 0.0  # payout reinvested in the Nifty
                k = s * (1 - otm)
                vol = max(0.10, realised_vol(closes, i) * mult + SKEW[otm])
                prem = put_price(s, k, tenor / 252, vol) * (1 + FRICTION) * units
                qty = units
                units -= prem / s  # the premium is paid by selling a little Nifty
                put = (k, qty)
        values.append(units * closes[i] + cash + (put[1] * max(put[0] - closes[i], 0.0) if put else 0.0))
    return values


def metrics(days: List[date], values: List[float]) -> dict:
    years = (days[-1] - days[0]).days / 365.25
    cagr = (values[-1] / values[0]) ** (1 / years) - 1
    peak, mdd = values[0], 0.0
    for v in values:
        peak = max(peak, v)
        mdd = max(mdd, 1 - v / peak)
    by_year = {}
    for d, v in zip(days, values):
        by_year.setdefault(d.year, [v, v])[1] = v
    yearly = {y: (b / a - 1) * 100 for y, (a, b) in by_year.items()}
    return dict(cagr=cagr * 100, mdd=mdd * 100, worst=min(yearly.values()), yearly=yearly)


def run() -> str:
    from axon.history import HistoryStore, default_path

    cs = HistoryStore(default_path()).candles("NIFTY 50")
    days = [c.start.date() for c in cs]
    closes = [c.close for c in cs]
    start = next(i for i, d in enumerate(days) if i >= 260 and d.month != days[i - 1].month)
    d = days[start:]
    base = metrics(d, [c / closes[start] for c in closes[start:]])
    rows = [("Nifty, no insurance", "-", base)]
    for v in VARIANTS:
        for m in MULTS:
            rows.append((v, f"{m:.1f}", metrics(d, simulate(days, closes, v, m, start))))
    years = sorted(base["yearly"])
    L = [f"# Protective puts on the Nifty ({d[0]} to {d[-1]})", "",
         "Index levels, Black-Scholes on realised volatility x multiplier plus skew, 3% friction. "
         "Cost a year = the Nifty's return a year minus the hedged book's.", "",
         "| book | vol multiplier | return a year % | cost a year (points) | worst drawdown % | worst calendar year % |",
         "|---|---|---|---|---|---|"]
    for name, m, x in rows:
        L.append(f"| {name} | {m} | {x['cagr']:.2f} | {base['cagr'] - x['cagr']:+.2f} | {x['mdd']:.1f} | {x['worst']:.1f} |")
    L += ["", "## By calendar year (%)", "", "| book | mult | " + " | ".join(map(str, years)) + " |",
          "|---|---|" + "---|" * len(years)]
    for name, m, x in rows:
        L.append(f"| {name} | {m} | " + " | ".join(f"{x['yearly'][y]:+.1f}" for y in years) + " |")
    return "\n".join(L)


def main() -> int:
    text = run()
    path = Path("reports") / f"protective_puts_{date.today():%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    print(text.encode("ascii", "replace").decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
