"""Buy low, hold long: do good large caps bought while they are down beat the same stocks bought
at any other time? (owner's request, 16 Dec 2026: "invest in low ... like Warren Buffett")

Rules fixed before the run:
- universe: every stock in the daily history file (today's tier A/B names; ETFs and indices
  excluded), 2016-11 .. 2026-11;
- signal: the first trading day of each month, from the day each stock has 252 days of history;
  a stock's drawdown = its close / its highest close of the previous 252 days - 1;
- groups: near the high (less than 10% down), 10-20%, 20-30%, 30-40%, 40% or more down;
  plus "fallen leader": 30% or more down, after rising more than 50% in the 3 years to its
  52-week high (a proxy for a good company temporarily out of favour: no point-in-time
  fundamentals exist to test the quality screen itself);
- buy at that day's close, sell at the close 1, 2 or 3 years (252, 504, 756 trading days)
  later; only signals with the full holding period in the data count;
- ₹1 lakh a buy, Angel One delivery charges and 0.05% slippage a side (axon.costs);
- measured against the fair baseline: the average of every eligible stock bought on the same
  day and held as long ("excess"); and against the Nifty 50 over the same days.

Bias to keep in mind: only today's survivors are in the file. A stock that fell and kept
falling until it left the index is missing, and dip-buying is exactly where that bias helps
most, so the "excess" is an upper bound.

  python -m research.buy_low
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

from axon.config import load_settings
from axon.costs import CostModel
from axon.models import Product, Side

HOLDS = {"1 year": 252, "2 years": 504, "3 years": 756}
GROUPS = ("near high (<10% down)", "10-20% down", "20-30% down", "30-40% down", "40%+ down", "fallen leader")
LOOKBACK = 252
LEADER_RUN = 0.50
NOTIONAL = 100_000.0


def group_of(dd: float) -> str:
    if dd > -0.10:
        return GROUPS[0]
    if dd > -0.20:
        return GROUPS[1]
    if dd > -0.30:
        return GROUPS[2]
    if dd > -0.40:
        return GROUPS[3]
    return GROUPS[4]


def signals(closes: List[float], days: List[date], hold: int) -> List[tuple]:
    """(day index, drawdown, leader?) on the first trading day of each month with a full hold."""
    out = []
    for i in range(LOOKBACK, len(closes) - hold):
        if days[i].month == days[i - 1].month:
            continue
        window = closes[i - LOOKBACK:i + 1]
        high = max(window)
        dd = closes[i] / high - 1
        j = i - LOOKBACK + window.index(high)  # the day of the 52-week high
        leader = j >= 3 * LOOKBACK and closes[j] / closes[j - 3 * LOOKBACK] - 1 > LEADER_RUN
        out.append((i, dd, leader))
    return out


def net_return(costs: CostModel, buy: float, sell: float) -> float:
    qty = max(1, int(NOTIONAL // buy))
    c = (costs.one_side(Side.BUY, Product.DELIVERY, buy, qty).total
         + costs.one_side(Side.SELL, Product.DELIVERY, sell, qty).total)
    return (qty * (sell - buy) - c) / (qty * buy) * 100


def run() -> dict:
    from axon.history import HistoryStore, default_path

    settings = load_settings()
    costs = CostModel(settings.costs)
    store = HistoryStore(default_path())
    etfs = {line.split(",")[1] for line in settings.core_assets_file.read_text().splitlines()[1:] if "," in line}
    series = {}
    for row in store.summary():
        sym = row["symbol"]
        if not sym.endswith("-EQ") or sym in etfs:
            continue
        cs = store.candles(sym)
        series[sym] = ([c.close for c in cs], [c.start.date() for c in cs])
    nifty = {c.start.date(): c.close for c in store.candles("NIFTY 50")}
    results = {}
    for label, hold in HOLDS.items():
        picks: Dict[str, List[tuple]] = defaultdict(list)   # group -> (signal day, symbol, net, excess, vs nifty)
        by_day: Dict[date, List[float]] = defaultdict(list)
        raw = []
        for sym, (closes, days) in series.items():
            for i, dd, leader in signals(closes, days, hold):
                r = net_return(costs, closes[i], closes[i + hold])
                n0, n1 = nifty.get(days[i]), nifty.get(days[i + hold])
                vs_n = r - ((n1 / n0 - 1) * 100) if n0 and n1 else None
                by_day[days[i]].append(r)
                raw.append((days[i], sym, r, dd, leader, vs_n))
        base = {d: statistics.fmean(v) for d, v in by_day.items()}
        for d, sym, r, dd, leader, vs_n in raw:
            row = (d, sym, r, r - base[d], vs_n)
            picks[group_of(dd)].append(row)
            if leader and dd <= -0.30:
                picks["fallen leader"].append(row)
        results[label] = {"picks": picks, "base": statistics.fmean(base.values()) if base else None}
    return results


def summarise(rows: List[tuple]) -> dict:
    if not rows:
        return {}
    first = min(r[0] for r in rows)
    last = max(r[0] for r in rows)
    mid = first + (last - first) * 0.6
    early = [r[3] for r in rows if r[0] < mid]
    late = [r[3] for r in rows if r[0] >= mid]
    vs_n = [r[4] for r in rows if r[4] is not None]
    return dict(n=len(rows), stocks=len({r[1] for r in rows}), net=statistics.fmean(r[2] for r in rows),
                median=statistics.median(r[2] for r in rows), excess=statistics.fmean(r[3] for r in rows),
                beat=100 * sum(r[3] > 0 for r in rows) / len(rows), losers=100 * sum(r[2] < 0 for r in rows) / len(rows),
                vs_nifty=statistics.fmean(vs_n) if vs_n else None,
                early=statistics.fmean(early) if early else None, late=statistics.fmean(late) if late else None)


def render(results: dict) -> str:
    f = lambda x, d=1: "-" if x is None else f"{x:+.{d}f}"  # noqa: E731
    L = ["# Buy low, hold long (NSE daily history 2016-2026)", "",
         "Monthly signals; buy at the close, sell 1-3 years later; ₹1 lakh a buy, delivery costs. "
         "Excess = the pick's net return minus the average of every eligible stock bought the same day and "
         "held as long. Early/late = excess for the first 60% / last 40% of signal dates. "
         "Survivors only: the excess is an upper bound, most of all for the deep-drawdown groups.", ""]
    for label, res in results.items():
        L += [f"## Hold {label} (every stock, same days: {f(res['base'])}% net on average)", "",
              "| bought when | buys | stocks | avg net % | median net % | excess vs average stock % | beat it % "
              "| lost money % | vs Nifty % | excess early | excess late |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for g in GROUPS:
            s = summarise(res["picks"].get(g, []))
            if not s:
                continue
            L.append(f"| {g} | {s['n']} | {s['stocks']} | {f(s['net'])} | {f(s['median'])} | {f(s['excess'])} | "
                     f"{s['beat']:.0f} | {s['losers']:.0f} | {f(s['vs_nifty'])} | {f(s['early'])} | {f(s['late'])} |")
        L.append("")
    return "\n".join(L)


def main() -> int:
    text = render(run())
    path = Path("reports") / f"buy_low_{date.today():%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    print(text.encode("ascii", "replace").decode())
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
