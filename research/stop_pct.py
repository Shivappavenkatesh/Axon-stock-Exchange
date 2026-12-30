"""Stop as a % of the trade: no trade may lose more than 1% of the money in it (30 Dec 2026)

Owner, 30 Dec 2026, after SHUKRAMED lost 1.93% of the money in it: the 1% limit is meant per
trade, against the trade, not against the book.

Intraday (VWAP momentum, the rules of research/entry_window.py: three closes above VWAP, buy the
next bar's open, target 2 ATR, out at 14:45; tier A days; ₹10,000 a trade; Angel One charges plus
0.05% slippage a side, and 0.10%). Only the stop changes:
  - 1.5 ATR (today)
  - the tighter of 1.5 ATR and 1% below the buy price (no trade risks more than 1%)
  - always 1% below the buy price
  - the tighter of 1.5 ATR and 0.85% (1% after about 0.15% of costs)
The scorecard's six pass rules on the last 40% of days.

  python -m research.stop_pct [--start 2020-03-01]
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, List

import numpy as np
import pandas as pd

from axon.config import load_settings
from research.entry_window import MIN_DAYS, _stats
from research.intraday_scorecard import (MOM_FROM, NOTIONAL, OOS_FRAC, SLIPS, _exit, cost_trades, day_table,
                                         prepare, sqlite_loader)

LAST = 780   # entries until 13:00, as live
VARIANTS = (("1.5 ATR (today)", None, False), ("tighter of 1.5 ATR and 1%", 1.0, False),
            ("always 1%", 1.0, True), ("tighter of 1.5 ATR and 0.85%", 0.85, False))


def stop_price(entry: float, atr: float, pct, fixed: bool) -> float:
    atr_stop = entry - 1.5 * atr
    if pct is None:
        return atr_stop
    pct_stop = entry * (1 - pct / 100.0)
    return pct_stop if fixed else max(atr_stop, pct_stop)


def run(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float,
        start: str = "", end: str = "", progress=None) -> pd.DataFrame:
    rows: List[tuple] = []
    symbols = list(symbols)
    for k, sym in enumerate(symbols):
        df = prepare(load(sym))
        if df.empty:
            continue
        fb = day_table(df, tier_min)
        ok = set(fb.loc[fb["tier_a"], "day"])
        for d, day in df.groupby("day", sort=True):
            if d not in ok or (start and d < start) or (end and d > end):
                continue
            day = day.reset_index(drop=True)
            o, h, l, c, m, vw, atr = (day[x].to_numpy() for x in ("open", "high", "low", "close", "minute", "vwap", "atr"))
            above = c > vw
            streak = above & np.r_[False, above[:-1]] & np.r_[False, False, above[:-2]]
            sig = np.nonzero(streak & (m >= MOM_FROM) & (m < LAST) & ~np.isnan(atr))[0]
            if not len(sig) or sig[0] + 1 >= len(o):
                continue
            j = sig[0]
            e = o[j + 1]
            for name, pct, fixed in VARIANTS:
                px, why = _exit(o, h, l, c, m, j + 1, 1, stop_price(e, atr[j], pct, fixed), e + 2 * atr[j])
                rows.append((name, sym, d, 1, e, px, why, 1.5 * atr[j] / e * 100))
        if progress:
            progress(k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["variant", "symbol", "day", "side", "entry", "exit", "reason", "atr_stop_pct"])


def score(trades: pd.DataFrame, settings) -> pd.DataFrame:
    days = sorted(trades["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))] if days else ""
    lo, hi = (cost_trades(trades, settings, s) for s in SLIPS)
    rows = []
    for name, _, _ in VARIANTS:
        a, b = lo[lo["variant"] == name], hi[hi["variant"] == name]
        r = _stats(a, b, oos_start)
        oos = a[a["day"] >= oos_start]
        r.update(variant=name, stop_out=(oos["reason"] == "stop").mean() * 100,
                 worst_out=oos["net_pct"].min(), over1_out=(oos["net_pct"] < -1.0).mean() * 100)
        rows.append(r)
    s = pd.DataFrame(rows)
    s.attrs.update(oos_start=oos_start, span=(days[0], days[-1]) if days else ("", ""),
                   atr_median=trades.loc[trades["variant"] == VARIANTS[0][0], "atr_stop_pct"].median())
    return s


def by_year(trades: pd.DataFrame, settings) -> pd.DataFrame:
    t = cost_trades(trades, settings, SLIPS[0])
    return t.pivot_table(index="variant", columns=t["day"].str[:4], values="net_pct", aggfunc="mean")


def render(s: pd.DataFrame, yr: pd.DataFrame, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = s.attrs["span"]
    L = [f"# Intraday stop as % of the trade ({a} to {b})", "",
         f"{n_syms} stocks, tier A days, VWAP momentum, first signal per stock-day to 13:00, ₹{NOTIONAL:,.0f} a "
         f"trade, 0.05% slippage a side. Out of sample from {s.attrs['oos_start']}. Today's 1.5 ATR stop is a "
         f"median {s.attrs['atr_median']:.2f}% below the buy price.", "",
         "| stop | trades out | gross % | cost % | net % in | net % out | win % | PF | stopped % | lost > 1% | worst % "
         "| ₹ out | rules | passes |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        marks = "".join("✓" if x else "✗" for x in r["rules"])
        L.append(f"| {r['variant']} | {r['trades_out']} | {f(r['gross_out'])} | {f(r['cost_out'])} | {f(r['net_in'])} | "
                 f"{f(r['net_out'])} | {f(r['win_out'], 1)} | {f(r['pf_out'])} | {f(r['stop_out'], 0)} | "
                 f"{f(r['over1_out'], 1)} | {f(r['worst_out'])} | {r['rupees_out']:,.0f} | {marks} | "
                 f"{'**yes**' if r['passes'] else 'no'} |")
    L += ["", "## Net % per trade by year", "", "| stop | " + " | ".join(yr.columns) + " |",
          "|---|" + "---|" * len(yr.columns)]
    for v, row in yr.iterrows():
        L.append(f"| {v} | " + " | ".join(f(x) for x in row) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    conn = sqlite3.connect(a.db)
    syms = [r[0] for r in conn.execute(
        "SELECT symbol FROM bars GROUP BY symbol HAVING COUNT(DISTINCT day) >= ? ORDER BY symbol", (MIN_DAYS,))]
    conn.close()
    prog = lambda k, n, sym: print(f"\rtrades {k}/{n} {sym:<16}", end="", flush=True)
    trades = run(sqlite_loader(a.db), syms, settings.tiers.tier_a_min, a.start, a.end, prog)
    print()
    s = score(trades, settings)
    text = render(s, by_year(trades, settings), len(syms))
    path = Path(a.out) / f"stop_pct_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
