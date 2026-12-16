"""Booking profit from the fall as well as the rise: the live intraday strategy (VWAP momentum)
mirrored for short selling, on owned 5-minute history (owner's request, 16 Dec 2026).

In the NSE cash market a short must be closed the same day, so only intraday can short. The
short side is the long rules mirrored, fixed before the run:
  entry  price below VWAP, and either the last 3 closed candles each closed below their VWAP
         (steady fall) or the previous candle closed at or above VWAP and the latest closed lower
         without making a higher high (rejection); 09:30-13:00, tier A only
  stop   1.5 x ATR above entry; target 2 x ATR below entry
  exits  live rule: buy back on the first close above VWAP; or "stop or 14:45 only"; all
         positions closed at 14:45
Implementation: simulate_day from vwap_backtest on price-negated candles (VWAP and every rule
mirror exactly; ATR is unchanged), then the prices are turned back.

Market type of each day, known before the day's entries (no look-ahead):
  bear     Nifty's previous close below its 200-day average
  bull     Nifty's previous close above it
  gap down Nifty opened below the previous close; gap up: above it

Costs: Angel One intraday charges and 0.05% slippage a side (short: sell first, buy back).
Sized as the ₹1 crore paper book. Judged on the scope's rules on the last 40% of days (OOS):
net >= 0.30% a trade, >= 60 trades, profit factor > 1.3, OOS at least half of in-sample.

  python -m research.short_side [--start 2020-03-01] [--end D]
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from axon.clock import IST
from axon.config import load_settings
from axon.costs import CostModel
from axon.indicators import sma
from axon.models import Candle, Part, Product, Side
from axon.sizing import size_position
from axon.universe import eligible, load_universe, tier_for
from axon.vwap_backtest import ADTV_DAYS, CAPITAL, MIN_BARS, Trade, _hm, simulate_day

RULES = {"vwap-close": "live rule: exit on the first close through VWAP",
         "no-trail-no-target": "stop or 14:45 only"}
REGIMES = ("all days", "bull", "bear", "gap up", "gap down")


def negate(bars: Sequence[Candle]) -> List[Candle]:
    return [Candle(b.start, -b.open, -b.low, -b.high, -b.close, b.volume) for b in bars]


def short_trades(symbol: str, day: date, bars: Sequence[Candle], rule: str, r) -> List[Trade]:
    out = []
    for t in simulate_day(symbol, day, negate(bars), rule, _hm(r.entry_start), _hm(r.entry_end),
                          _hm(r.forced_exit), r.stop_atr, r.target_atr, r.atr_period):
        t.entry, t.exit, t.stop = -t.entry, -t.exit, -t.stop
        t.target = None if t.target is None else -t.target
        out.append(t)
    return out


@dataclass
class Book:
    net_pct: List[float] = field(default_factory=list)
    gross_pct: List[float] = field(default_factory=list)
    net_r: List[float] = field(default_factory=list)
    days: List[date] = field(default_factory=list)


def book_trade(b: Book, t: Trade, side: str, adtv: float, settings, costs: CostModel) -> None:
    r = settings.intraday
    dist = abs(t.stop - t.entry)
    if dist <= 0:
        return
    size = size_position(capital=CAPITAL, price=t.entry, stop=t.entry - dist, risk_pct=r.risk_pct,
                         capital_cap_pct=r.capital_cap_pct, adtv=adtv, adtv_cap_pct=r.adtv_cap_pct)
    qty = size.quantity
    if qty < 1:
        return
    open_side, close_side = (Side.BUY, Side.SELL) if side == "long" else (Side.SELL, Side.BUY)
    cost = (costs.one_side(open_side, Product.INTRADAY, t.entry, qty).total
            + costs.one_side(close_side, Product.INTRADAY, t.exit, qty).total)
    gross = qty * ((t.exit - t.entry) if side == "long" else (t.entry - t.exit))
    value = qty * t.entry
    b.gross_pct.append(gross / value * 100)
    b.net_pct.append((gross - cost) / value * 100)
    b.net_r.append((gross - cost) / (qty * dist))
    b.days.append(t.day)


def regimes_by_day(nifty: Sequence[Candle]) -> Dict[date, set]:
    out: Dict[date, set] = {}
    closes: List[float] = []
    for i, c in enumerate(nifty):
        d = c.start.astimezone(IST).date() if c.start.tzinfo else c.start.date()
        tags = {"all days"}
        if closes:
            avg = sma(closes, 200)
            if avg is not None:
                tags.add("bear" if closes[-1] < avg else "bull")
            tags.add("gap down" if c.open < closes[-1] else "gap up")
        out[d] = tags
        closes.append(c.close)
    return out


def stats(b: Book, cutoff: date) -> dict:
    ins = [x for x, d in zip(b.net_pct, b.days) if d < cutoff]
    oos = [x for x, d in zip(b.net_pct, b.days) if d >= cutoff]
    win = sum(x for x in oos if x > 0)
    loss = -sum(x for x in oos if x < 0)
    avg = lambda xs: statistics.fmean(xs) if xs else None  # noqa: E731
    s = dict(trades=len(b.net_pct), gross=avg(b.gross_pct), net=avg(b.net_pct), net_r=avg(b.net_r),
             ins=avg(ins), oos=avg(oos), oos_n=len(oos), pf=(win / loss if loss else None))
    s["passes"] = bool(s["oos"] is not None and s["oos"] >= 0.30 and s["oos_n"] >= 60
                       and (s["pf"] or 0) > 1.3 and s["ins"] is not None and s["ins"] > 0
                       and s["oos"] >= 0.5 * s["ins"])
    return s


def run(start: date, end: date) -> tuple:
    from axon.history import HistoryStore, default_path as daily_path
    from axon.intraday_history import IntradayStore, default_path

    settings = load_settings()
    costs = CostModel(settings.costs)
    universe = [i for i in load_universe(settings.universe_file) if i.token]
    store = IntradayStore(default_path())
    regimes = regimes_by_day(HistoryStore(daily_path()).candles("NIFTY 50"))
    books: Dict[tuple, Book] = defaultdict(Book)
    all_days = set()
    for k, inst in enumerate(universe):
        days = store.days(inst.symbol, None, end)
        values: List[float] = []
        for d in sorted(days):
            bars = days[d]
            if len(bars) < MIN_BARS or bars[0].start.astimezone(IST).time() != time(9, 15):
                continue
            if d >= start and len(values) >= ADTV_DAYS:
                adtv = statistics.median(values[-ADTV_DAYS:])
                if eligible(Part.INTRADAY, tier_for(adtv, settings.tiers, False)):
                    all_days.add(d)
                    tags = regimes.get(d, {"all days"})
                    r = settings.intraday
                    for rule in RULES:
                        longs = simulate_day(inst.symbol, d, bars, rule, _hm(r.entry_start), _hm(r.entry_end),
                                             _hm(r.forced_exit), r.stop_atr, r.target_atr, r.atr_period)
                        for side, trades in (("long", longs), ("short", short_trades(inst.symbol, d, bars, rule, r))):
                            for t in trades:
                                for tag in tags:
                                    book_trade(books[(side, rule, tag)], t, side, adtv, settings, costs)
            values.append(sum(b.volume * (b.open + b.high + b.low + b.close) / 4 for b in bars))
        print(f"{k + 1}/{len(universe)} {inst.symbol}", flush=True)
    ordered = sorted(all_days)
    cutoff = ordered[int(len(ordered) * 0.6)] if ordered else end
    return books, cutoff


def render(books, cutoff: date, start: date, end: date) -> str:
    f = lambda x, d=3: "-" if x is None else f"{x:+.{d}f}"  # noqa: E731
    L = [f"# Short side: the live intraday strategy mirrored ({start} to {end})", "",
         f"Tier A stocks, 5-minute history, sized as the ₹1 crore paper book, Angel One charges and 0.05% "
         f"slippage a side. OOS = from {cutoff} (last 40% of days). Pass: OOS net >= 0.30% a trade, >= 60 "
         f"trades, profit factor > 1.3, OOS at least half of in-sample.", "",
         "| side | exit rule | market | trades | gross % | net % | net R | in-sample net % | OOS net % "
         "| OOS PF | passes |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for side in ("long", "short"):
        for rule in RULES:
            for tag in REGIMES:
                b = books.get((side, rule, tag))
                if not b or not b.net_pct:
                    continue
                s = stats(b, cutoff)
                L.append(f"| {side} | {rule} | {tag} | {s['trades']} | {f(s['gross'])} | {f(s['net'])} | "
                         f"{f(s['net_r'], 2)} | {f(s['ins'])} | {f(s['oos'])} | {f(s['pf'], 2)} | "
                         f"{'yes' if s['passes'] else 'no'} |")
    L += ["", "Exit rules: " + "; ".join(f"{k} = {v}" for k, v in RULES.items()),
          "Markets: bull/bear = Nifty's previous close above/below its 200-day average; gap up/down = "
          "Nifty's open against the previous close."]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    start = date.fromisoformat(a.start)
    end = date.fromisoformat(a.end) if a.end else date.today()
    books, cutoff = run(start, end)
    text = render(books, cutoff, start, end)
    path = Path(a.out) / f"short_side_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text.encode("ascii", "replace").decode())
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
