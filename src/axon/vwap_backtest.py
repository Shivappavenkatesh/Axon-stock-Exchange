"""Backtest of the live intraday strategy (VWAP momentum) on owned 5-minute history.

Written 27 Nov 2026 after the first paper days: 4 of 6 intraday trades were closed by the
"closed below VWAP" trail, some by a paisa, for -0.4 to -0.9R each. Six trades prove
nothing, so this replays the strategy on 2020-2026 for the whole universe, with the
exit rule as the variable.

It replays what the engine does, cycle by cycle:
- a cycle runs as each 5-minute candle closes; the price is the next candle's open (the
  quote a few seconds after the close); entries and exits fill at that price plus the
  cost model's slippage and Angel One's charges;
- the entry rules are IntradayVwapStrategy.evaluate's (steady climb above VWAP, or a VWAP
  bounce; at least 7 closed candles; stop 1.5 x ATR, target 2 x ATR);
- exits: the stop, the take-profit (sell all once up take_profit_pct, when set)
  and the target are checked on the cycle's price (no resting orders),
  then the trail on the last closed candle, from the second candle after the entry (as the
  engine: only candles that start after the entry count), and everything is sold at 14:45;
- every signal is taken, one position per stock at a time (the lab book's rules); each
  trade is sized as the paper book sizes it (₹1 crore, 0.25% risk, 2.5% cap, ADTV cap), so
  the flat brokerage weighs as it does in paper;
- tier A only (20-day median traded value), as the live candidate list.

Not modelled: the India VIX filter (no VIX history stored); the daily loss stop.
Survivorship: today's universe only.

  python -m axon vwap-backtest [--start 2020-03-01] [--end D]
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from axon.clock import IST, now_ist
from axon.config import Settings
from axon.costs import CostModel
from axon.models import Candle, Instrument, Part, Product, Side
from axon.sizing import size_position
from axon.universe import eligible, tier_for

IN_SAMPLE_END = date(2023, 12, 31)
ADTV_DAYS = 20
MIN_BARS = 70           # a normal session has 75 five-minute candles
CAPITAL = 10_000_000.0  # the paper book

# exit rules compared (stated before the run): the live rule first
EXITS = {
    "vwap-close": "exit on the first close below VWAP (live rule)",
    "vwap-0.5atr": "exit on a close more than 0.5 ATR below VWAP",
    "vwap-2closes": "exit on two closes in a row below VWAP",
    "no-trail": "no VWAP exit: stop, target or 14:45",
    "no-trail-no-target": "stop or 14:45 only (no take-profit)",
    "take-profit-only": "stop, the take-profit or 14:45: no VWAP exit, no ATR target",
}
ENTRY_STARTS = ("09:30", "10:00")


@dataclass
class Trade:
    symbol: str
    day: date
    entry_min: int
    entry: float
    stop: float
    target: Optional[float]
    exit: float = 0.0
    exit_min: int = 0
    reason: str = ""


@dataclass
class Result:
    exit_rule: str
    entry_start: str
    trades: int = 0
    wins: int = 0
    gross_r: float = 0.0
    net_r: float = 0.0
    net_rupees: float = 0.0
    cost_rupees: float = 0.0
    passes: int = 0
    net_r_passing: float = 0.0
    reasons: Counter = field(default_factory=Counter)
    reason_r: Dict[str, float] = field(default_factory=lambda: defaultdict(float))
    by_year: Dict[int, List[float]] = field(default_factory=lambda: defaultdict(list))
    in_sample: List[float] = field(default_factory=list)
    out_sample: List[float] = field(default_factory=list)


def _min(t: time) -> int:
    return t.hour * 60 + t.minute


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def simulate_day(symbol: str, day: date, bars: Sequence[Candle], exit_rule: str, entry_start: int,
                 entry_end: int, forced: int, stop_atr: float, target_atr: float, atr_period: int,
                 take_profit_pct: float = 0.0) -> List[Trade]:
    if exit_rule == "no-trail-no-target":
        take_profit_pct = 0.0  # stop or 14:45 only: the baseline the take-profit is measured against
    n_all = len(bars)
    vw, pv, vol = [], 0.0, 0.0
    for c in bars:
        pv += (c.high + c.low + c.close) / 3.0 * c.volume
        vol += c.volume
        vw.append(pv / vol if vol > 0 else c.close)
    tr = [0.0] + [max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close))
                  for prev, cur in zip(bars[:-1], bars[1:])]
    pre = [0.0]
    for x in tr:
        pre.append(pre[-1] + x)

    def atr_closed(n: int) -> Optional[float]:  # ATR of the first n candles (as indicators.atr)
        if n < 2:
            return None
        lo = max(1, n - atr_period)
        return (pre[n] - pre[lo]) / (n - lo)

    minutes = [_min(b.start.astimezone(IST).time()) for b in bars]
    out: List[Trade] = []
    pos: Optional[Trade] = None
    pos_i = 0
    pos_atr = 0.0
    for i in range(1, n_all):  # cycle as candle i-1 closes; i candles closed; price = candle i's open
        t, price, n = minutes[i], bars[i].open, i
        if pos is not None:
            reason = ""
            if t >= forced:
                reason = "forced exit 14:45"
            elif price <= pos.stop:
                reason = "stop"
            elif take_profit_pct > 0 and price >= pos.entry * (1 + take_profit_pct / 100.0):
                reason = "take profit"
            elif pos.target is not None and price >= pos.target:
                reason = "target"
            elif exit_rule.startswith("vwap") and n - 1 > pos_i:  # a candle that started after the entry closed
                last = n - 1
                if exit_rule == "vwap-close" and bars[last].close < vw[last]:
                    reason = "below VWAP"
                elif exit_rule == "vwap-0.5atr" and bars[last].close < vw[last] - 0.5 * pos_atr:
                    reason = "below VWAP"
                elif (exit_rule == "vwap-2closes" and last - 1 > pos_i and bars[last].close < vw[last]
                      and bars[last - 1].close < vw[last - 1]):
                    reason = "below VWAP"
            if reason:
                pos.exit, pos.exit_min, pos.reason = price, t, reason
                out.append(pos)
                pos = None
        if pos is None and entry_start <= t < entry_end and n >= max(4, atr_period // 2):
            if price <= vw[n - 1]:
                continue
            steady = all(bars[j].close > vw[j] for j in range(n - 3, n))
            prev, cur = bars[n - 2], bars[n - 1]
            bounce = prev.close <= vw[n - 2] and cur.close > prev.close and cur.low >= prev.low
            if not (steady or bounce):
                continue
            a = atr_closed(n)
            if not a or a <= 0:
                continue
            target = None if exit_rule in ("no-trail-no-target", "take-profit-only") else price + target_atr * a
            pos, pos_i, pos_atr = Trade(symbol, day, t, price, price - stop_atr * a, target), i, a
    if pos is not None:  # a short session: sell at the last close
        pos.exit, pos.exit_min, pos.reason = bars[-1].close, minutes[-1], "session end"
        out.append(pos)
    return out


def run(store, settings: Settings, universe: Sequence[Instrument], start: date, end: date,
        progress=None) -> List[Result]:
    r = settings.intraday
    entry_end, forced = _hm(r.entry_end), _hm(r.forced_exit)
    costs = CostModel(settings.costs)
    results = {(e, s): Result(e, s) for e in EXITS for s in ENTRY_STARTS}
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
                    for (e, s), res in results.items():
                        for tr_ in simulate_day(inst.symbol, d, bars, e, _hm(s), entry_end, forced, r.stop_atr,
                                                r.target_atr, r.atr_period,
                                                r.take_profit_pct):
                            _book(res, tr_, adtv, settings, costs)
            values.append(sum(b.volume * (b.open + b.high + b.low + b.close) / 4 for b in bars))
        if progress:
            progress(k + 1, len(universe), inst.symbol)
    return list(results.values())


def _book(res: Result, t: Trade, adtv: float, settings: Settings, costs: CostModel) -> None:
    r = settings.intraday
    size = size_position(capital=CAPITAL, price=t.entry, stop=t.stop, risk_pct=r.risk_pct,
                         capital_cap_pct=r.capital_cap_pct, adtv=adtv, adtv_cap_pct=r.adtv_cap_pct)
    qty = size.quantity
    if qty < 1:
        return
    risk = qty * (t.entry - t.stop)
    cost = (costs.one_side(Side.BUY, Product.INTRADAY, t.entry, qty).total
            + costs.one_side(Side.SELL, Product.INTRADAY, t.exit, qty).total)
    gross = qty * (t.exit - t.entry)
    net = gross - cost
    res.trades += 1
    res.wins += net > 0
    res.gross_r += gross / risk
    res.net_r += net / risk
    res.net_rupees += net
    res.cost_rupees += cost
    if cost <= settings.costs.max_cost_to_risk * risk:
        res.passes += 1
        res.net_r_passing += net / risk
    res.reasons[t.reason] += 1
    res.reason_r[t.reason] += net / risk
    res.by_year[t.day.year].append(net / risk)
    (res.in_sample if t.day <= IN_SAMPLE_END else res.out_sample).append(net / risk)


def _avg(xs: Sequence[float]) -> Optional[float]:
    return sum(xs) / len(xs) if xs else None


def _f(x: Optional[float], d: int = 3) -> str:
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:+.{d}f}"


def render(results: List[Result], start: date, end: date, n_stocks: int) -> str:
    years = sorted({y for res in results for y in res.by_year})
    lines = [f"# VWAP intraday strategy: backtest on 5-minute history ({start} to {end})", "",
             f"{n_stocks} stocks, tier A days only; every signal taken, one position per stock at a time; "
             "sized as the ₹1 crore paper book (0.25% risk, 2.5% cap); Angel One charges and 0.05% slippage "
             "a side. R = the trade's planned risk. The India VIX filter and the daily loss stop are not "
             "modelled.", "",
             "| exit rule | entries from | trades | win % | gross R | net R | net R 2020-23 | net R 2024+ "
             "| pass cost test | net R (passing) | net ₹ |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for res in results:
        n = res.trades or 1
        lines.append(
            f"| {res.exit_rule} | {res.entry_start} | {res.trades} | {100 * res.wins / n:.1f} | "
            f"{_f(res.gross_r / n)} | {_f(res.net_r / n)} | {_f(_avg(res.in_sample))} | {_f(_avg(res.out_sample))} | "
            f"{100 * res.passes / n:.0f}% | {_f(res.net_r_passing / res.passes if res.passes else None)} | "
            f"{res.net_rupees:,.0f} |")
    lines += ["", "## Net R per trade by year", "",
              "| exit rule | entries from | " + " | ".join(str(y) for y in years) + " |",
              "|---|---|" + "---|" * len(years)]
    for res in results:
        lines.append(f"| {res.exit_rule} | {res.entry_start} | "
                     + " | ".join(_f(_avg(res.by_year.get(y, [])), 2) for y in years) + " |")
    lines += ["", "## How trades ended (count, average net R)", ""]
    for res in results:
        parts = ", ".join(f"{k} {v} ({_f(res.reason_r[k] / v, 2)})" for k, v in res.reasons.most_common())
        lines.append(f"- {res.exit_rule}, from {res.entry_start}: {parts}")
    lines += ["", "Exit rules: " + "; ".join(f"{k} = {v}" for k, v in EXITS.items()), "",
              "<!-- " + json.dumps([{"exit": r.exit_rule, "start": r.entry_start, "trades": r.trades,
                                     "net_r": r.net_r / (r.trades or 1),
                                     "in": _avg(r.in_sample), "out": _avg(r.out_sample)} for r in results]) + " -->"]
    return "\n".join(lines)


def save_report(text: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"vwap_backtest_{now_ist():%Y-%m-%d_%H%M}.md"
    path.write_text(text, encoding="utf-8")
    return path
