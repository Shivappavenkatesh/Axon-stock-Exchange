"""Intraday: sell at the 2 ATR target, or hold winners? (31 Dec 2026)

Owner, 31 Dec 2026, on NELCAST (+11% from 10:00 to 11:05, caught as six separate trades, each
sold at a 2 ATR target of 1.7-2.9%): why is the target so small? Swing holds its winners since
30 Dec; this asks the same of intraday.

Same harness as research/stop_pct.py: VWAP momentum (three closes above VWAP), first signal per
stock-day from 09:30 to 13:00, buy the next bar's open; stop the tighter of 1.5 ATR and 1% (today's
rule); tier A days; ₹10,000 a trade; Angel One charges plus 0.05% slippage a side (and 0.10%);
everything still open is sold at 14:45. Only the way out of a winner changes. Rules fixed before
running:
  A  target 2 ATR (today)
  B  no target: the stop, or 14:45
  C  no target, trailing stop 1.5 ATR under the highest high since entry (never lower than the stop)
  D  no target, trailing stop 1 ATR under the highest high, starting once the trade is up 2 ATR
  E  no target, sell at the next bar's open after a 5-minute close below VWAP (live already has this exit)
Pre-set verdict: a variant replaces A only if its net % per trade after costs beats A in BOTH the
in-sample days and the out-of-sample (last 40%) days, at 0.05% and at 0.10% slippage. The
scorecard's six pass rules are reported as well (intraday has failed them so far).
The live rules also re-buy a stock after a target is hit (NELCAST six times); this test takes the
first signal per stock-day only, so it measures the hold, not the re-buys.

  python -m research.intraday_hold_winners [--start 2020-03-01]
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
from research.intraday_scorecard import EXIT, MOM_FROM, NOTIONAL, OOS_FRAC, SLIPS, cost_trades, day_table, \
    prepare, sqlite_loader

LAST = 780   # entries until 13:00, as live
VARIANTS = ("A target 2 ATR (today)", "B no target, stop or 14:45", "C trail 1.5 ATR under the high",
            "D trail 1 ATR once up 2 ATR", "E sell on a close below VWAP")


def walk(o, h, l, c, m, vw, s: int, stop: float, atr: float, entry: float, how: str):
    """Bar by bar from bar s: 14:45 at that bar's open, then the stop (filled at the stop or a lower open),
    then the target; the trail moves after each bar closes, so no bar uses its own later prices."""
    n = len(o)
    target = entry + 2 * atr if how == "A" else None
    high = entry
    armed = False
    pending_vwap = False
    for j in range(s, n):
        if m[j] >= EXIT:
            return o[j], "time"
        if pending_vwap:
            return o[j], "vwap"
        if l[j] <= stop:
            return min(stop, o[j]), "stop"
        if target is not None and h[j] >= target:
            return max(target, o[j]), "target"
        high = max(high, h[j])
        if how == "C":
            stop = max(stop, high - 1.5 * atr)
        elif how == "D":
            armed = armed or high >= entry + 2 * atr
            if armed:
                stop = max(stop, high - 1.0 * atr)
        elif how == "E" and c[j] < vw[j]:
            pending_vwap = True
    return c[-1], "eod"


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
            stop = max(e - 1.5 * atr[j], e * 0.99)
            for name in VARIANTS:
                px, why = walk(o, h, l, c, m, vw, j + 1, stop, atr[j], e, name[0])
                rows.append((name, sym, d, 1, e, px, why, (px / e - 1) * 100))
        if progress:
            progress(k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["variant", "symbol", "day", "side", "entry", "exit", "reason", "move_pct"])


def score(trades: pd.DataFrame, settings) -> pd.DataFrame:
    days = sorted(trades["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))] if days else ""
    lo, hi = (cost_trades(trades, settings, s) for s in SLIPS)
    rows = []
    for name in VARIANTS:
        a, b = lo[lo["variant"] == name], hi[hi["variant"] == name]
        r = _stats(a, b, oos_start)
        ins_hi = b[b["day"] < oos_start]
        oos = a[a["day"] >= oos_start]
        r.update(variant=name, net_in_10bp=ins_hi["net_pct"].mean(),
                 best_out=oos["net_pct"].max(), worst_out=oos["net_pct"].min(),
                 big_out=(oos["move_pct"] >= 3.0).mean() * 100,
                 reasons=oos["reason"].value_counts(normalize=True).mul(100).round(0).to_dict())
        rows.append(r)
    s = pd.DataFrame(rows)
    base = s.iloc[0]
    s["beats_today"] = [i > 0 and r["net_in"] > base["net_in"] and r["net_out"] > base["net_out"]
                        and r["net_in_10bp"] > base["net_in_10bp"] and r["net_out_10bp"] > base["net_out_10bp"]
                        for i, r in s.iterrows()]
    s.attrs.update(oos_start=oos_start, span=(days[0], days[-1]) if days else ("", ""))
    return s


def by_year(trades: pd.DataFrame, settings) -> pd.DataFrame:
    t = cost_trades(trades, settings, SLIPS[0])
    return t.pivot_table(index="variant", columns=t["day"].str[:4], values="net_pct", aggfunc="mean")


def render(s: pd.DataFrame, yr: pd.DataFrame, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = s.attrs["span"]
    L = [f"# Intraday: sell at the target or hold winners ({a} to {b})", "",
         f"{n_syms} stocks, tier A days, VWAP momentum, first signal per stock-day to 13:00, stop the tighter of "
         f"1.5 ATR and 1%, ₹{NOTIONAL:,.0f} a trade, out at 14:45. Out of sample from {s.attrs['oos_start']}.", "",
         "| exit | trades out | gross % out | net % in | net % out | net % in (0.10%) | net % out (0.10%) | win % | PF "
         "| best % | worst % | moves ≥ 3% | ₹ out | beats today | scorecard |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        marks = "".join("✓" if x else "✗" for x in r["rules"])
        L.append(f"| {r['variant']} | {r['trades_out']} | {f(r['gross_out'])} | {f(r['net_in'])} | {f(r['net_out'])} | "
                 f"{f(r['net_in_10bp'])} | {f(r['net_out_10bp'])} | {f(r['win_out'], 1)} | {f(r['pf_out'])} | "
                 f"{f(r['best_out'])} | {f(r['worst_out'])} | {f(r['big_out'], 1)}% | {r['rupees_out']:,.0f} | "
                 f"{'**yes**' if r['beats_today'] else 'no'} | {marks} |")
    L += ["", "How the trades ended (out of sample, % of trades):", ""]
    for r in s.to_dict("records"):
        L.append(f"- {r['variant']}: " + ", ".join(f"{k} {v:.0f}%" for k, v in r["reasons"].items()))
    L += ["", "## Net % per trade by year (0.05% slippage)", "", "| exit | " + " | ".join(yr.columns) + " |",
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
    path = Path(a.out) / f"intraday_hold_winners_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
