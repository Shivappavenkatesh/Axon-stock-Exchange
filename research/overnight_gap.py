"""Intraday: the overnight gap (31 Dec 2026, charter's stronger idea for intraday).

The charter (owner, 31 Dec 2026) asks Research for an intraday edge of at least +0.25% a trade after
costs, stronger ideas first; the overnight gap is one. Gap = the 09:15 open against the previous
day's last close. Long only (the short side had no edge, 16 Dec 2026).

Same data and costs as research/intraday_hold_winners.py: 72 stocks, tier A days, Rs 10,000 a trade,
Angel One charges plus 0.05% slippage a side (and 0.10%), out at 14:45 at the latest. "First 15
minutes" = the 09:15, 09:20 and 09:25 bars; entry at the 09:30 bar's open. Rules fixed before running:
  G1  gap up >= 1.5% that holds (first 15 minutes close above the 09:15 open): buy 09:30, stop the
      first-15-minute low (no more than 1% away), sell on a 5-minute close below VWAP
  G2  as G1, held to 14:45 (stop only)
  G3  gap down <= -1.5% that bounces (first 15 minutes close above the 09:15 open): buy 09:30, stop the
      first-15-minute low (no more than 1% away), sell on a close below VWAP
  G4  gap down <= -3%: buy the 09:15 open, stop 1%, hold to 14:45 (gaps partly fill)
  G5  gap down <= -1.5%: buy 09:30, sell at the previous close (gap filled), stop 1%, else 14:45
Verdict: an idea earns a paper test only if net % a trade out of sample (last 40% of days) is at
least +0.25% at both slippages and it passes the scorecard's six rules. 5 ideas: expect one false
"pass" in 20 by luck, so a pass is re-run on the other half of the stocks before anything is built.

  python -m research.overnight_gap [--start 2020-03-01]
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
from research.intraday_hold_winners import walk
from research.intraday_scorecard import NOTIONAL, OOS_FRAC, SLIPS, cost_trades, day_table, prepare, sqlite_loader

IDEAS = ("G1 gap up holds, VWAP exit", "G2 gap up holds, to 14:45", "G3 gap down bounces, VWAP exit",
         "G4 gap down 3%+, open to 14:45", "G5 gap down, sell at the gap fill")
OPEN_MIN, ENTRY_MIN = 555, 570
BAR = 0.25  # the charter's edge bar, % a trade after costs


def run(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float, start: str = "",
        progress=None) -> pd.DataFrame:
    rows: List[tuple] = []
    symbols = list(symbols)
    for k, sym in enumerate(symbols):
        df = prepare(load(sym))
        if df.empty:
            continue
        fb = day_table(df, tier_min)
        ok = set(fb.loc[fb["tier_a"], "day"])
        prev_close = None
        for d, day in df.groupby("day", sort=True):
            day = day.reset_index(drop=True)
            pc, prev_close = prev_close, float(day["close"].iloc[-1])
            if pc is None or d not in ok or (start and d < start):
                continue
            o, h, l, c, m, vw, atr = (day[x].to_numpy() for x in ("open", "high", "low", "close", "minute", "vwap", "atr"))
            if m[0] != OPEN_MIN:
                continue
            gap = (o[0] / pc - 1) * 100
            first = np.nonzero(m < ENTRY_MIN)[0]
            ent = np.nonzero(m == ENTRY_MIN)[0]
            if not len(first) or not len(ent):
                continue
            s = int(ent[0])
            holds = c[first[-1]] > o[0]
            low15 = l[first].min()
            e = o[s]

            def add(name, entry, start_bar, stop, how, atr_for=0.0):
                px, why = walk(o, h, l, c, m, vw, start_bar, stop, atr_for, entry, how)
                rows.append((name, sym, d, round(gap, 2), 1, entry, px, why, (px / entry - 1) * 100))

            stop15 = max(low15, e * 0.99)
            if gap >= 1.5 and holds and stop15 < e:
                add(IDEAS[0], e, s, stop15, "E")
                add(IDEAS[1], e, s, stop15, "B")
            if gap <= -1.5 and holds and stop15 < e:
                add(IDEAS[2], e, s, stop15, "E")
            if gap <= -3.0:
                add(IDEAS[3], o[0], 0, o[0] * 0.99, "B")
            if gap <= -1.5 and pc > e:
                add(IDEAS[4], e, s, e * 0.99, "A", atr_for=(pc - e) / 2)  # walk's "A" target = entry + 2 x atr = pc
        if progress:
            progress(k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["idea", "symbol", "day", "gap", "side", "entry", "exit", "reason", "move_pct"])


def report(t: pd.DataFrame, settings, n_syms: int) -> str:
    days = sorted(t["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))]
    lo, hi = (cost_trades(t, settings, s) for s in SLIPS)
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    L = [f"# Intraday: the overnight gap ({days[0]} to {days[-1]})", "",
         f"{n_syms} stocks, tier A days, long only, Rs {NOTIONAL:,.0f} a trade, out at 14:45 at the latest. "
         f"Out of sample from {oos_start}. Bar: +{BAR}% a trade after costs (charter).", "",
         "| idea | trades in | trades out | gross % out | net % in | net % out | net % out (0.10%) | win % | PF | "
         "scorecard | verdict |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name in IDEAS:
        a, b = lo[lo["idea"] == name], hi[hi["idea"] == name]
        if a.empty:
            L.append(f"| {name} | 0 | 0 | - | - | - | - | - | - | - | no trades |")
            continue
        r = _stats(a, b, oos_start)
        ok = r["net_out"] >= BAR and r["net_out_10bp"] >= BAR and r["passes"]
        L.append(f"| {name} | {r['trades_in']} | {r['trades_out']} | {f(r['gross_out'])} | {f(r['net_in'])} | "
                 f"{f(r['net_out'])} | {f(r['net_out_10bp'])} | {f(r['win_out'], 1)} | {f(r['pf_out'])} | "
                 f"{''.join('✓' if x else '✗' for x in r['rules'])} | "
                 f"{'**worth a re-run on other stocks**' if ok else 'fails'} |")
    L += ["", "## Net % a trade by year (0.05% slippage)", ""]
    yr = lo.pivot_table(index="idea", columns=lo["day"].str[:4], values="net_pct", aggfunc="mean")
    L += ["| idea | " + " | ".join(yr.columns) + " |", "|---|" + "---|" * len(yr.columns)]
    for v, row in yr.iterrows():
        L.append(f"| {v} | " + " | ".join(f(x) for x in row) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    conn = sqlite3.connect(a.db)
    syms = [r[0] for r in conn.execute(
        "SELECT symbol FROM bars GROUP BY symbol HAVING COUNT(DISTINCT day) >= ? ORDER BY symbol", (MIN_DAYS,))]
    conn.close()
    t = run(sqlite_loader(a.db), syms, settings.tiers.tier_a_min, a.start,
            progress=lambda k, n, s: print(f"\r{k}/{n} {s:<16}", end="", flush=True))
    print()
    text = report(t, settings, len(syms))
    path = Path(a.out) / f"overnight_gap_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
