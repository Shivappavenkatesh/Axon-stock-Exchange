"""Intraday: cap the buys in one 5-minute cycle? (31 Dec 2026)

31 Dec 2026, paper: the 09:50 cycle bought 56 stocks (~Rs 5 crore) and carried about 80% of the
day's intraday loss; later signals found the money used up. With the playbook off (owner, 31 Dec)
nothing limits one cycle. This asks whether the trades of a busy cycle do worse, and whether a cap
per cycle (strongest signals first) or per day helps.

Same harness as research/intraday_hold_winners.py: 72 stocks, tier A days, VWAP momentum (three
closes above VWAP) from 09:30 to 13:00, first signal per stock-day, buy the next bar's open, stop the
tighter of 1.5 ATR and 1%, exit on a 5-minute close below VWAP (the live rule), 14:45 at the latest,
Rs 10,000 a trade, Angel One charges plus 0.05% slippage a side (and 0.10%). The signal's strength is
its distance above VWAP (%). Rules fixed before running:
  none           every signal (today)
  cycle <= 10/5/3/1   at most N buys a cycle, strongest first
  day <= 3       at most 3 buys a day, first come (strongest within a cycle)
  skip bursts    no buys in a cycle with more than 10 signals
Pre-set verdict: a cap is worth adding if net % per trade beats "none" in BOTH the in-sample and the
out-of-sample (last 40%) days at both slippages. Also reported: net % by how many signals the cycle had.

  python -m research.cycle_cap [--start 2020-03-01]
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
from research.intraday_hold_winners import LAST, walk
from research.intraday_scorecard import MOM_FROM, NOTIONAL, OOS_FRAC, SLIPS, cost_trades, day_table, prepare, \
    sqlite_loader

CAPS = [("none", None, None), ("cycle <= 10", 10, None), ("cycle <= 5", 5, None), ("cycle <= 3", 3, None),
        ("cycle <= 1", 1, None), ("day <= 3", None, 3), ("skip bursts > 10", "burst", None)]
BUCKETS = [(1, 1), (2, 5), (6, 10), (11, 20), (21, 10_000)]


def signals(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float, start: str = "",
            end: str = "", progress=None) -> pd.DataFrame:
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
            px, why = walk(o, h, l, c, m, vw, j + 1, stop, atr[j], e, "E")
            rows.append((sym, d, int(m[j]), (c[j] / vw[j] - 1) * 100, 1, e, px, why, (px / e - 1) * 100))
        if progress:
            progress(k + 1, len(symbols), sym)
    t = pd.DataFrame(rows, columns=["symbol", "day", "signal_min", "strength", "side", "entry", "exit", "reason",
                                    "move_pct"])
    t["cycle_n"] = t.groupby(["day", "signal_min"])["symbol"].transform("size")
    t["rank"] = t.groupby(["day", "signal_min"])["strength"].rank(ascending=False, method="first")
    return t


def apply_cap(t: pd.DataFrame, per_cycle, per_day) -> pd.DataFrame:
    if per_cycle == "burst":
        return t[t["cycle_n"] <= 10]
    if per_cycle:
        t = t[t["rank"] <= per_cycle]
    if per_day:
        t = t.sort_values(["day", "signal_min", "rank"])
        t = t[t.groupby("day").cumcount() < per_day]
    return t


def report(t: pd.DataFrame, settings, n_syms: int) -> str:
    days = sorted(t["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))]
    lo, hi = (cost_trades(t, settings, s) for s in SLIPS)
    f = lambda x, d=2: "-" if x != x else f"{x:+.{d}f}"
    L = [f"# Intraday: cap the buys in one cycle? ({days[0]} to {days[-1]})", "",
         f"{n_syms} stocks, tier A days, VWAP momentum, VWAP exit, Rs {NOTIONAL:,.0f} a trade. "
         f"Out of sample from {oos_start}.", "",
         "| rule | trades out | net % in | net % out | net % in (0.10%) | net % out (0.10%) | Rs out a day | beats none |",
         "|---|---|---|---|---|---|---|---|"]
    base = None
    oos_days = len([d for d in days if d >= oos_start])
    for name, pc, pd_ in CAPS:
        a, b = apply_cap(lo, pc, pd_), apply_cap(hi, pc, pd_)
        r = _stats(a, b, oos_start)
        r["net_in_10bp"] = b[b["day"] < oos_start]["net_pct"].mean()
        if base is None:
            base, beats = r, "-"
        else:
            beats = "**yes**" if (r["net_in"] > base["net_in"] and r["net_out"] > base["net_out"]
                                  and r["net_in_10bp"] > base["net_in_10bp"]
                                  and r["net_out_10bp"] > base["net_out_10bp"]) else "no"
        L.append(f"| {name} | {r['trades_out']} | {f(r['net_in'])} | {f(r['net_out'])} | {f(r['net_in_10bp'])} | "
                 f"{f(r['net_out_10bp'])} | {r['rupees_out'] / max(oos_days, 1):,.0f} | {beats} |")
    L += ["", "## Net % a trade by how many signals the cycle had (all days, 0.05% slippage)", "",
          "| signals in the cycle | trades | share of trades | net % | win % |", "|---|---|---|---|---|"]
    for a_, b_ in BUCKETS:
        s = lo[(lo["cycle_n"] >= a_) & (lo["cycle_n"] <= b_)]
        if len(s):
            L.append(f"| {a_}-{b_ if b_ < 10_000 else 'more'} | {len(s)} | {len(s) / len(lo):.0%} | "
                     f"{f(s['net_pct'].mean())} | {(s['net'] > 0).mean() * 100:.0f} |")
    L += ["", "## Net % a trade by signal time (all days, 0.05% slippage)", "", "| hour | trades | net % |",
          "|---|---|---|"]
    for hr, s in lo.groupby(lo["signal_min"] // 60):
        L.append(f"| {hr:02d}:00 | {len(s)} | {f(s['net_pct'].mean())} |")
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
    t = signals(sqlite_loader(a.db), syms, settings.tiers.tier_a_min, a.start,
                progress=lambda k, n, s: print(f"\r{k}/{n} {s:<16}", end="", flush=True))
    print()
    text = report(t, settings, len(syms))
    path = Path(a.out) / f"cycle_cap_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
