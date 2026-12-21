"""Opening-range breakout research on owned NSE 5-minute history (data/intraday.sqlite3).

The question: does the 5-minute ORB on stocks in play (Zarattini, Barbon and Aziz 2024,
US stocks 2016-2023) earn money on Axon's Indian universe after Indian costs?

Selection uses the live strategy's own code (axon.strategies.orb: setup, relative volume,
ranking, direction). Each trade is then filled three ways:

  orders-best   a stop order resting at the exchange (the paper's assumption, and what LIVE
                would do), resolving a 5-minute candle that touched both the entry and the
                stop in the trade's favour;
  orders-worst  the same, resolved against the trade (the stop is assumed hit). The truth
                lies between the two; 5-minute candles cannot say which came first;
  cycles        what Axon's paper loop does today: decide at each 5-minute close, enter and
                exit at that close.

and sized and limited with Axon's real intraday rules (risk %, 5% capital cap, ADTV cap,
the intraday allocation, 3 trades a day, tier A only) and Angel One's costs with the
assumed slippage. Both sides are measured ("both"), and the long side alone ("long"),
which is all Axon can trade today.

Rupee figures are on a fixed capital (no compounding), so years compare. R is the planned
risk (the stop distance times the shares). Not modelled: the VIX filter (no VIX history
stored), the daily loss stop (each trade risks far less than it), market impact beyond
the slippage figure, survivorship bias (today's universe only).
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from axon.clock import IST, parse_hhmm
from axon.config import Settings
from axon.costs import CostModel
from axon.models import Candle, Instrument, Part, Product, Side
from axon.sizing import size_position
from axon.strategies.orb import DaySummary, Setup, direction, in_play, setup_from, summarise
from axon.universe import eligible, tier_for

FILLS = ("orders-best", "orders-worst", "cycles")
SIDES = ("both", "long")
DEFAULT_STOPS = (0.10, 0.25, 0.50, 1.00)  # the paper's 10% of ATR, and wider stops (stated before the run)
IN_SAMPLE_END = date(2023, 12, 31)        # 2020-2023 and 2024 on reported apart: does it hold up?
ADTV_DAYS = 20
MIN_SHARE_OF_PLAN = 0.5                    # as the engine: skip a trade squeezed below half its size


@dataclass(frozen=True)
class Candidate:
    symbol: str
    day: date
    rvol: float
    side: int          # +1 long, -1 short
    or_high: float
    or_low: float
    atr_pct: float
    adtv: float


@dataclass(frozen=True)
class Fill:
    side: int
    entry_min: int
    entry: float
    exit_min: int
    exit: float
    stopped: bool


@dataclass
class Variant:
    stop_atr: float
    fill: str
    sides: str
    trades: int = 0
    wins: int = 0
    gross_r: float = 0.0
    net_r: float = 0.0
    net_rupees: float = 0.0
    cost_rupees: float = 0.0
    pass_cost_test: int = 0
    net_rupees_cost_tested: float = 0.0
    trades_cost_tested: int = 0
    by_year: Dict[int, List[float]] = field(default_factory=lambda: defaultdict(list))
    daily: Dict[date, float] = field(default_factory=lambda: defaultdict(float))
    in_sample: List[float] = field(default_factory=list)
    out_sample: List[float] = field(default_factory=list)


def _minute(c: Candle) -> int:
    t = c.start.astimezone(IST)
    return t.hour * 60 + t.minute


def simulate(bars: Sequence[Candle], cand: Candidate, stop_frac: float, fill: str,
             entry_end: int, forced_exit: int) -> Optional[Fill]:
    """One trade on one day's 5-minute candles (bars[0] is the opening range)."""
    s = cand.side
    level = cand.or_high if s > 0 else cand.or_low

    def beyond(price: float, ref: float) -> bool:  # price past ref in the trade's favour
        return price > ref if s > 0 else price < ref

    if fill == "cycles":
        for i in range(1, len(bars)):
            b = bars[i]
            decide_at = _minute(b) + 5
            if decide_at >= entry_end:
                return None
            if beyond(b.close, level):
                entry = b.close
                stop = entry * (1 - s * stop_frac)
                for b2 in bars[i + 1:]:
                    t2 = _minute(b2) + 5
                    if t2 >= forced_exit:
                        return Fill(s, decide_at, entry, t2, b2.close, False)
                    if not beyond(b2.close, stop):
                        return Fill(s, decide_at, entry, t2, b2.close, True)
                return Fill(s, decide_at, entry, _minute(bars[-1]) + 5, bars[-1].close, False)
        return None

    worst = fill == "orders-worst"
    for i in range(1, len(bars)):
        b = bars[i]
        m = _minute(b)
        if m >= entry_end:
            return None
        far = b.high if s > 0 else b.low
        if not beyond(far, level):
            continue
        entry = max(level, b.open) if s > 0 else min(level, b.open)
        stop = entry * (1 - s * stop_frac)
        near = b.low if s > 0 else b.high
        if not beyond(b.close, stop):
            return Fill(s, m, entry, m, stop, True)    # closed past the stop: certainly stopped
        if not beyond(near, stop) and worst:
            return Fill(s, m, entry, m, stop, True)    # touched: assumed stopped (worst case)
        for b2 in bars[i + 1:]:
            m2 = _minute(b2)
            if m2 >= forced_exit:
                return Fill(s, m, entry, m2, b2.open, False)
            if not beyond(b2.open, stop):
                return Fill(s, m, entry, m2, b2.open, True)   # opened through the stop
            if not beyond(b2.low if s > 0 else b2.high, stop):
                return Fill(s, m, entry, m2, stop, True)
        return Fill(s, m, entry, _minute(bars[-1]) + 5, bars[-1].close, False)
    return None


def candidates(store, settings: Settings, universe: Sequence[Instrument], start: date, end: date
               ) -> Tuple[Dict[date, List[Candidate]], List[date]]:
    """Every tier-A stock-day with its setup, relative volume and direction."""
    rules = settings.orb
    out: Dict[date, List[Candidate]] = defaultdict(list)
    all_days = set()
    for inst in universe:
        days = store.days(inst.symbol, start - timedelta(days=60), end)
        summaries: List[DaySummary] = []
        values: List[float] = []
        for d in sorted(days):
            bars = days[d]
            s = summarise(d, bars)
            if s is None:
                continue
            if d >= start:
                all_days.add(d)
                setup: Optional[Setup] = setup_from(summaries, rules)
                if setup is not None and not setup.blocked and len(values) >= ADTV_DAYS:
                    adtv = statistics.median(values[-ADTV_DAYS:])
                    if eligible(Part.INTRADAY, tier_for(adtv, settings.tiers, False)):
                        side = direction(s.or_open, s.or_close)
                        if side:
                            out[d].append(Candidate(inst.symbol, d, s.or_value / setup.avg_or_value, side,
                                                    s.or_high, s.or_low, setup.atr_pct, adtv))
            summaries.append(s)
            values.append(sum(b.volume * (b.open + b.high + b.low + b.close) / 4 for b in bars))
    return out, sorted(all_days)


def run_grid(store, settings: Settings, universe: Sequence[Instrument], *, start: Optional[date] = None,
             end: Optional[date] = None, stops: Optional[Sequence[float]] = None, top: Optional[int] = None,
             capital: float = 10_000_000.0) -> str:
    import dataclasses

    if top:
        settings = dataclasses.replace(settings, orb=dataclasses.replace(settings.orb, top=top))
    rules, intr = settings.orb, settings.intraday
    stops = tuple(stops or DEFAULT_STOPS)
    start = start or date(2020, 3, 1)
    end = end or date.today()
    entry_end = _hm(parse_hhmm(rules.entry_end))
    forced = _hm(parse_hhmm(rules.forced_exit))
    by_day, days = candidates(store, settings, universe, start, end)
    picks: Dict[str, Dict[date, Candidate]] = defaultdict(dict)
    for d, cands in by_day.items():
        chosen = in_play({c.symbol: c.rvol for c in cands}, rules)
        for c in cands:
            if c.symbol in chosen:
                picks[c.symbol][d] = c
    rank = {(d, sym): i for d, cands in by_day.items()
            for i, sym in enumerate(in_play({c.symbol: c.rvol for c in cands}, rules))}

    # fills, per stock-day and per (stop, fill)
    fills: Dict[Tuple[float, str], Dict[date, List[Tuple[Candidate, Fill]]]] = defaultdict(lambda: defaultdict(list))
    for sym, chosen_days in picks.items():
        bars_by_day = store.days(sym, min(chosen_days), max(chosen_days))
        for d, cand in chosen_days.items():
            bars = bars_by_day.get(d) or []
            for k in stops:
                for f in FILLS:
                    got = simulate(bars, cand, k * cand.atr_pct, f, entry_end, forced)
                    if got is not None:
                        fills[(k, f)][d].append((cand, got))

    costs = CostModel(settings.costs)
    sleeve = capital * settings.capital_split[Part.INTRADAY] / 100.0
    variants: List[Variant] = []
    for k in stops:
        for f in FILLS:
            for sides in SIDES:
                v = Variant(k, f, sides)
                for d in days:
                    v.daily[d] += 0.0
                for d, items in fills[(k, f)].items():
                    items = [x for x in items if sides == "both" or x[1].side > 0]
                    items.sort(key=lambda x: (x[1].entry_min, rank[(d, x[0].symbol)]))
                    open_trades: List[Tuple[int, float]] = []
                    taken = 0
                    for cand, fl in items:
                        if 0 < intr.max_trades_per_day <= taken:
                            break
                        stop_price = fl.entry * (1 - fl.side * k * cand.atr_pct)
                        distance = abs(fl.entry - stop_price)
                        size = size_position(capital=capital, price=fl.entry, stop=fl.entry - distance,
                                             risk_pct=intr.risk_pct, capital_cap_pct=intr.capital_cap_pct,
                                             adtv=cand.adtv, adtv_cap_pct=intr.adtv_cap_pct)
                        exposure = sum(val for ex, val in open_trades if ex > fl.entry_min)
                        qty = min(size.quantity, math.floor(max(0.0, sleeve - exposure) / fl.entry))
                        if qty < 1 or qty < size.quantity * MIN_SHARE_OF_PLAN:
                            continue
                        taken += 1
                        open_trades.append((fl.exit_min, qty * fl.entry))
                        first, second = (Side.BUY, Side.SELL) if fl.side > 0 else (Side.SELL, Side.BUY)
                        cost = (costs.one_side(first, Product.INTRADAY, fl.entry, qty).total
                                + costs.one_side(second, Product.INTRADAY, fl.exit, qty).total)
                        gross = qty * (fl.exit - fl.entry) * fl.side
                        risk = qty * distance
                        net = gross - cost
                        passes = cost <= settings.costs.max_cost_to_risk * risk
                        v.trades += 1
                        v.wins += net > 0
                        v.gross_r += gross / risk
                        v.net_r += net / risk
                        v.net_rupees += net
                        v.cost_rupees += cost
                        v.pass_cost_test += passes
                        if passes:
                            v.trades_cost_tested += 1
                            v.net_rupees_cost_tested += net
                        v.by_year[d.year].append(net / risk)
                        v.daily[d] += net
                        (v.in_sample if d <= IN_SAMPLE_END else v.out_sample).append(net / risk)
                variants.append(v)
    return render(variants, days, capital, settings, picks, start, end)


def _hm(t) -> int:
    return t.hour * 60 + t.minute


def _stats(v: Variant, capital: float) -> dict:
    daily = [v.daily[d] for d in sorted(v.daily)]
    years = max(len(daily) / 248.0, 1e-9)
    sd = statistics.pstdev(daily) if len(daily) > 1 else 0.0
    sharpe = statistics.mean(daily) / sd * math.sqrt(248) if sd > 0 else 0.0
    peak, dd, eq = 0.0, 0.0, 0.0
    for x in daily:
        eq += x
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    n = max(v.trades, 1)
    return {"stop_atr": v.stop_atr, "fill": v.fill, "sides": v.sides, "trades": v.trades,
            "win_pct": round(100 * v.wins / n, 1), "avg_gross_r": round(v.gross_r / n, 3),
            "avg_net_r": round(v.net_r / n, 3), "net_rupees": round(v.net_rupees),
            "cost_rupees": round(v.cost_rupees), "annual_pct": round(v.net_rupees / years / capital * 100, 2),
            "sharpe": round(sharpe, 2), "max_dd_pct": round(dd / capital * 100, 2),
            "cost_test_pass_pct": round(100 * v.pass_cost_test / n, 1),
            "cost_tested_trades": v.trades_cost_tested, "cost_tested_net_rupees": round(v.net_rupees_cost_tested),
            "in_sample_net_r": round(statistics.mean(v.in_sample), 3) if v.in_sample else None,
            "out_sample_net_r": round(statistics.mean(v.out_sample), 3) if v.out_sample else None,
            "by_year_net_r": {y: round(statistics.mean(xs), 3) for y, xs in sorted(v.by_year.items())}}


def render(variants: List[Variant], days: List[date], capital: float, settings: Settings,
           picks, start: date, end: date) -> str:
    rows = [_stats(v, capital) for v in variants]
    stock_days = sum(len(x) for x in picks.values())
    r = settings.orb
    lines = [f"# Opening-range breakout on stocks in play: NSE backtest {days[0] if days else start} to "
             f"{days[-1] if days else end}",
             "",
             f"{len(days)} trading days, {len({s for s in picks})} stocks ever in play, {stock_days} stock-days "
             f"picked (top {r.top} by relative volume >= {r.min_rvol}, tier A). Capital Rs {capital:,.0f} fixed; "
             f"intraday rules: risk {settings.intraday.risk_pct}%, position cap {settings.intraday.capital_cap_pct}%, "
             f"allocation {settings.capital_split[Part.INTRADAY]:.0f}%, {settings.intraday.max_trades_per_day} trades "
             f"a day; slippage {settings.costs.slippage_pct}% a side plus Angel One charges. In sample to "
             f"{IN_SAMPLE_END}, out of sample after.",
             "",
             "| stop (x ATR) | fill | sides | trades | win % | gross R | net R | net Rs | annual % | Sharpe | "
             "max DD % | cost test pass % | net R 2020-23 | net R 2024- |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in rows:
        lines.append(f"| {x['stop_atr']:.2f} | {x['fill']} | {x['sides']} | {x['trades']} | {x['win_pct']} | "
                     f"{x['avg_gross_r']:+.3f} | {x['avg_net_r']:+.3f} | {x['net_rupees']:+,} | "
                     f"{x['annual_pct']:+.2f} | {x['sharpe']:+.2f} | {x['max_dd_pct']:.2f} | "
                     f"{x['cost_test_pass_pct']} | {_fmt(x['in_sample_net_r'])} | {_fmt(x['out_sample_net_r'])} |")
    lines += ["", "Net R by year (net of costs):", "",
              "| stop | fill | sides | " + " | ".join(str(y) for y in sorted({y for x in rows
                                                                               for y in x['by_year_net_r']})) + " |"]
    years = sorted({y for x in rows for y in x["by_year_net_r"]})
    lines.append("|---|---|---|" + "---|" * len(years))
    for x in rows:
        lines.append(f"| {x['stop_atr']:.2f} | {x['fill']} | {x['sides']} | "
                     + " | ".join(_fmt(x["by_year_net_r"].get(y)) for y in years) + " |")
    lines += ["", "Not modelled: the VIX filter, the daily loss stop, market impact beyond the slippage figure, "
                  "survivorship bias (today's universe only). orders-best and orders-worst bound the result when a "
                  "5-minute candle touched both the entry and the stop.", "",
              "<!-- data", json.dumps(rows), "-->"]
    return "\n".join(lines)


def _fmt(x) -> str:
    return "-" if x is None else f"{x:+.3f}"


def save_report(report: str, folder: Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"orb_backtest_{datetime.now(IST):%Y-%m-%d_%H%M}.md"
    path.write_text(report, encoding="utf-8")
    return path
