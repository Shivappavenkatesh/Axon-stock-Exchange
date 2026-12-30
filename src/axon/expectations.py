"""What each paper strategy should be doing, from a recent backtest (Research agent).

Section 10 of the base scope: Learning compares live results (from Analytics) with backtest
expectations (from Research), to spot a strategy that has stopped working. Research refreshes
the expectations once a week, after the close on the last trading day of the week:

Intraday   the live VWAP rule (exit on the first close below VWAP) replayed on the stored
           5-minute history of today's intraday list for the last INTRADAY_DAYS calendar days,
           each trade sized as the paper book sizes it and costed with the cost model.
Swing      the real engine's backtest (axon/backtest.py) for the last SWING_DAYS calendar days.

Both give the same figures the pass test uses on the paper book: trades, average net profit per
trade in % of the position, win rate and profit factor. Saved to reports/expectations.json.

Expectations are evidence, not targets: a strategy can match its backtest and still lose money
(the VWAP backtest itself is negative after costs).
"""

from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from axon.clock import IST
from axon.config import Settings
from axon.costs import CostModel
from axon.models import Instrument, Product, Side
from axon.sizing import size_position

INTRADAY_DAYS = 120
SWING_DAYS = 365
ADTV_DAYS = 20
MIN_BARS = 70
CAPITAL = 100_000_000.0  # the paper book: ₹10 crore since 30 Dec 2026 (was ₹1 crore)


def _figures(nets: Sequence[float], days: int) -> dict:
    if not nets:
        return {"trades": 0}
    wins = [x for x in nets if x > 0]
    losses = [-x for x in nets if x < 0]
    return {"trades": len(nets), "trading_days": days,
            "trades_per_day": round(len(nets) / days, 2) if days else None,
            "avg_net_pct": round(statistics.fmean(nets), 4),
            "win_pct": round(100.0 * len(wins) / len(nets), 1),
            "profit_factor": round(sum(wins) / sum(losses), 3) if losses else None}


def intraday(store, settings: Settings, universe: Sequence[Instrument], end: date,
             days: int = INTRADAY_DAYS, progress: Optional[Callable] = None) -> dict:
    """The live VWAP rule on the last `days` calendar days of stored 5-minute bars."""
    from axon.vwap_backtest import _hm, simulate_day

    r = settings.intraday
    costs = CostModel(settings.costs)
    start = end - timedelta(days=days)
    nets: List[float] = []
    seen_days = set()
    stocks = 0
    for k, inst in enumerate(universe):
        hist = store.days(inst.symbol, start - timedelta(days=45), end)
        values: List[float] = []
        used = False
        for d in sorted(hist):
            bars = hist[d]
            if len(bars) < MIN_BARS or bars[0].start.astimezone(IST).time().strftime("%H:%M") != "09:15":
                continue
            if d >= start and len(values) >= ADTV_DAYS:
                adtv = statistics.median(values[-ADTV_DAYS:])
                for t in simulate_day(inst.symbol, d, bars, "vwap-close", _hm(r.entry_start), _hm(r.entry_end),
                                      _hm(r.forced_exit), r.stop_atr, r.target_atr, r.atr_period, r.take_profit_pct):
                    size = size_position(capital=CAPITAL, price=t.entry, stop=t.stop, risk_pct=r.risk_pct,
                                         capital_cap_pct=r.capital_cap_pct, adtv=adtv, adtv_cap_pct=r.adtv_cap_pct)
                    q = size.quantity
                    if q < 1:
                        continue
                    cost = (costs.one_side(Side.BUY, Product.INTRADAY, t.entry, q).total
                            + costs.one_side(Side.SELL, Product.INTRADAY, t.exit, q).total)
                    nets.append((q * (t.exit - t.entry) - cost) / (q * t.entry) * 100.0)
                    used = True
                seen_days.add(d)
            values.append(sum(b.volume * (b.open + b.high + b.low + b.close) / 4 for b in bars))
        stocks += used
        if progress:
            progress(k + 1, len(universe), inst.symbol)
    out = _figures(nets, len(seen_days))
    out.update(rule="VWAP momentum, exit on the first close below VWAP (live rule)",
               period=f"{start.isoformat()} to {end.isoformat()}", stocks_with_trades=stocks,
               universe=len(universe))
    return out


def swing(settings: Settings, end: date, days: int = SWING_DAYS) -> dict:
    """The swing part through the real engine (core off), last `days` calendar days."""
    from axon.backtest import run_backtest
    from axon.history import HistoryStore, default_path
    from axon.models import Part

    start = end - timedelta(days=days)
    res = run_backtest(HistoryStore(default_path()), start=start, end=end, parts=(Part.SWING,), settings=settings)
    t = res.pass_tests.get("swing") or {}
    out = {"trades": t.get("trades", 0), "avg_net_pct": t.get("net_pct"), "profit_factor": t.get("profit_factor"),
           "win_pct": t.get("win_pct"), "cagr_pct": round(res.cagr_pct, 2),
           "max_drawdown_pct": round(res.max_drawdown_pct, 2),
           "rule": "swing trend (the paper engine, core off)", "period": f"{res.start} to {res.end}"}
    return out


def refresh(path: Path, settings: Settings, end: date, intraday_universe: Sequence[Instrument],
            parts: Sequence[str], intraday_store=None) -> dict:
    """Recompute the expectations for the parts trading in paper and save them."""
    out: Dict[str, dict] = {"generated": datetime.now(IST).isoformat(), "end": end.isoformat()}
    if "intraday" in parts:
        try:
            if intraday_store is None:
                from axon.intraday_history import IntradayStore, default_path

                intraday_store = IntradayStore(default_path())
            out["intraday"] = intraday(intraday_store, settings, [i for i in intraday_universe if i.token], end)
        except Exception as exc:  # noqa: BLE001 - one part failing never stops the other
            out["intraday"] = {"error": str(exc)[:200]}
    if "swing" in parts:
        try:
            out["swing"] = swing(settings, end)
        except Exception as exc:  # noqa: BLE001
            out["swing"] = {"error": str(exc)[:200]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return out


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
