"""Intraday: skip buys when the stock trades far above its normal volume? (31 Dec 2026)

31 Dec 2026 losers postmortem: on 30-31 Dec, paper intraday buys made when the stock's traded value
ran over 3x its normal pace lost 0.52% net a trade (57 trades, -Rs 3.53 lakh); buys under 1x made
+0.24%. Two days is too few to act on, so this tests it on six years.

Harness as research/cycle_cap.py: 72 stocks, tier A days, the live entry (three closes above VWAP, or a
VWAP bounce) from 09:30 to 13:00, first signal per stock-day, buy the next bar's open, stop the tighter
of 1.5 ATR and 1%, exit on a 5-minute close below VWAP, 14:45 at the latest, Rs 10,000 a trade, Angel
One charges plus 0.05% slippage a side (and 0.10%).

Pace at the signal, as live (axon/movers.py): traded value so far today / (the 20-day median daily
value x the share of the session gone). Day change at the signal: close / yesterday's close - 1.

Rules fixed before running:
  none                 every signal (today's rule)
  skip pace > 3x       no buy when pace is over 3x
  skip pace > 5x       no buy when pace is over 5x (the live "moving today" bar)
  only pace <= 1x      buy only at or below normal pace
  skip down > 2%       no buy when the stock is more than 2% below yesterday's close
Pre-set verdict: a rule is worth proposing if net % a trade beats "none" in BOTH the in-sample and
out-of-sample (last 40%) days at both slippages. It still has to pass the six pass rules to be an
edge; beating "none" only means it loses less.

  python -m research.volume_pace [--start 2020-03-01]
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
from research.intraday_scorecard import MOM_FROM, NOTIONAL, OOS_FRAC, OPEN, SLIPS, cost_trades, day_table, \
    prepare, sqlite_loader

SESSION = 375.0  # 09:15 to 15:30, minutes
RULES = [("none", lambda t: t), ("skip pace > 3x", lambda t: t[t["pace"] <= 3]),
         ("skip pace > 5x", lambda t: t[t["pace"] <= 5]), ("only pace <= 1x", lambda t: t[t["pace"] <= 1]),
         ("skip down > 2%", lambda t: t[t["change"] >= -2])]
PACE_BUCKETS = [(0, 0.5), (0.5, 1), (1, 2), (2, 3), (3, 5), (5, 1e9)]
CHANGE_BUCKETS = [(-1e9, -2), (-2, 0), (0, 2), (2, 4), (4, 1e9)]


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
        tp4 = (df["open"] + df["high"] + df["low"] + df["close"]) / 4
        value = (df["volume"] * tp4).groupby(df["day"]).sum()
        normal = value.shift(1).rolling(20, min_periods=20).median()
        last_close = df.groupby("day")["close"].last().shift(1)
        for d, day in df.groupby("day", sort=True):
            if d not in ok or (start and d < start) or (end and d > end):
                continue
            nv, pc = normal.get(d), last_close.get(d)
            if not nv or nv != nv or not pc or pc != pc:
                continue
            day = day.reset_index(drop=True)
            o, h, l, c, m, vw, atr, v = (day[x].to_numpy() for x in
                                         ("open", "high", "low", "close", "minute", "vwap", "atr", "volume"))
            above = c > vw
            steady = above & np.r_[False, above[:-1]] & np.r_[False, False, above[:-2]]
            prev_below = np.r_[False, c[:-1] <= vw[:-1]]
            bounce = above & prev_below & (c > np.r_[np.inf, c[:-1]]) & (l >= np.r_[np.inf, l[:-1]])
            sig = np.nonzero((steady | bounce) & (m >= MOM_FROM) & (m < LAST) & ~np.isnan(atr))[0]
            if not len(sig) or sig[0] + 1 >= len(o):
                continue
            j = sig[0]
            gone = min(1.0, max(5.0, m[j] - OPEN + 5) / SESSION)
            so_far = float((v[: j + 1] * (o[: j + 1] + h[: j + 1] + l[: j + 1] + c[: j + 1]) / 4).sum())
            pace = so_far / (nv * gone)
            e = o[j + 1]
            stop = max(e - 1.5 * atr[j], e * 0.99)
            px, why = walk(o, h, l, c, m, vw, j + 1, stop, atr[j], e, "E")
            rows.append((sym, d, int(m[j]), pace, (c[j] / pc - 1) * 100, 1, e, px, why, (px / e - 1) * 100))
        if progress:
            progress(k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["symbol", "day", "signal_min", "pace", "change", "side", "entry", "exit",
                                       "reason", "move_pct"])


def report(t: pd.DataFrame, settings, n_syms: int) -> str:
    days = sorted(t["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))]
    lo, hi = (cost_trades(t, settings, s) for s in SLIPS)
    f = lambda x, d=2: "-" if x != x else f"{x:+.{d}f}"
    L = [f"# Intraday: skip buys on heavy volume? ({days[0]} to {days[-1]})", "",
         f"{n_syms} stocks, tier A days, live VWAP entry (steady or bounce), VWAP exit, Rs {NOTIONAL:,.0f} a "
         f"trade. Out of sample from {oos_start}. {len(lo):,} trades.", "",
         "| rule | trades in | trades out | net % in | net % out | net % in (0.10%) | net % out (0.10%) | PF out | "
         "beats none | passes |", "|---|---|---|---|---|---|---|---|---|---|"]
    base = None
    for name, rule in RULES:
        a, b = rule(lo), rule(hi)
        r = _stats(a, b, oos_start)
        r["net_in_10bp"] = b[b["day"] < oos_start]["net_pct"].mean()
        if base is None:
            base, beats = r, "-"
        else:
            beats = "**yes**" if (r["net_in"] > base["net_in"] and r["net_out"] > base["net_out"]
                                  and r["net_in_10bp"] > base["net_in_10bp"]
                                  and r["net_out_10bp"] > base["net_out_10bp"]) else "no"
        L.append(f"| {name} | {r['trades_in']} | {r['trades_out']} | {f(r['net_in'])} | {f(r['net_out'])} | "
                 f"{f(r['net_in_10bp'])} | {f(r['net_out_10bp'])} | {r['pf_out']:.2f} | {beats} | "
                 f"{'yes' if r['passes'] else 'no'} |")
    for title, col, buckets, unit in (("pace at the signal", "pace", PACE_BUCKETS, "x"),
                                      ("day change at the signal", "change", CHANGE_BUCKETS, "%")):
        L += ["", f"## Net % a trade by {title} (0.05% slippage)", "",
              "| bucket | trades | share | gross % | net % in | net % out | win % |", "|---|---|---|---|---|---|---|"]
        for a_, b_ in buckets:
            s = lo[(lo[col] >= a_) & (lo[col] < b_)]
            if not len(s):
                continue
            lab = (f"under {b_:g}{unit}" if a_ <= -1e8 or a_ == 0 and unit == "x" else
                   f"{a_:g}{unit} and over" if b_ >= 1e8 else f"{a_:g} to {b_:g}{unit}")
            si, so = s[s["day"] < oos_start], s[s["day"] >= oos_start]
            L.append(f"| {lab} | {len(s)} | {len(s) / len(lo):.0%} | {f(s['gross_pct'].mean(), 3)} | "
                     f"{f(si['net_pct'].mean())} | {f(so['net_pct'].mean())} | {(s['net'] > 0).mean() * 100:.0f} |")
    L += ["", "## Net % a trade by year, pace over 3x against the rest (0.05% slippage)", "",
          "| year | over 3x trades | over 3x net % | rest trades | rest net % |", "|---|---|---|---|---|"]
    for yr, s in lo.groupby(lo["day"].str[:4]):
        hv, rest = s[s["pace"] > 3], s[s["pace"] <= 3]
        L.append(f"| {yr} | {len(hv)} | {f(hv['net_pct'].mean())} | {len(rest)} | {f(rest['net_pct'].mean())} |")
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
    path = Path(a.out) / f"volume_pace_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    t.to_csv(path.with_suffix(".csv"), index=False)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
