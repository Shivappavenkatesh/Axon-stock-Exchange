"""Entry window: does VWAP momentum gain or lose by buying after 13:00? (29 Dec 2026)

Live intraday (VWAP momentum) takes a signal from 09:30 until 13:00 (IntradayRules.entry_end) and
sells everything at 14:45. This test keeps every rule and moves only the end of the signal window:
13:00 (today), 13:30, 14:00 and 14:15. One trade per stock-day, the first signal in the window, as
the intraday scorecard does, so days with a signal before 13:00 are the same trade in every run;
a later window only adds days whose FIRST signal falls after 13:00.

Rules (fixed before running): three closes above VWAP, buy the next bar's open, stop 1.5 ATR,
target 2 ATR, out at the 14:45 bar's open; tier A days; ₹10,000 a trade; Angel One charges plus
0.05% slippage a side (and 0.10%). The scorecard's six pass rules on the last 40% of days.

Reported: each cumulative window (to 13:00 / 13:30 / 14:00 / 14:15) and each added slot on its
own (13:00-13:30, 13:30-14:00, 14:00-14:15), plus the year table.

Data: the 72 stocks with 5-minute history since 2020 (the other intraday-list stocks have only
the live feed's days since 18 Dec 2026). Survivorship: today's 72 stocks.

  python -m research.entry_window [--start 2020-03-01]
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, List

import numpy as np
import pandas as pd

from axon.config import load_settings
from research.intraday_scorecard import (MOM_FROM, NOTIONAL, OOS_FRAC, SLIPS, _exit, _pf, cost_trades,
                                         day_table, prepare, sqlite_loader)

CUTS = (("to 13:00 (today)", 780), ("to 13:30", 810), ("to 14:00", 840), ("to 14:15", 855))
SLOTS = (("13:00-13:30", 780, 810), ("13:30-14:00", 810, 840), ("14:00-14:15", 840, 855))
MIN_DAYS = 500   # stocks with at least ~2 years of bars


def first_signal_trade(day: pd.DataFrame, last: int):
    """VWAP momentum's first signal from 09:30 to before `last` (minute of day): (signal minute, entry, exit, why)."""
    o, h, l, c, m, vw, atr = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute", "vwap", "atr"))
    above = c > vw
    streak = above & np.r_[False, above[:-1]] & np.r_[False, False, above[:-2]]
    sig = np.nonzero(streak & (m >= MOM_FROM) & (m < last) & ~np.isnan(atr))[0]
    if not len(sig) or sig[0] + 1 >= len(o):
        return None
    j = sig[0]
    e = o[j + 1]
    px, why = _exit(o, h, l, c, m, j + 1, 1, e - 1.5 * atr[j], e + 2 * atr[j])
    return int(m[j]), e, px, why


def run(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float,
        start: str = "", end: str = "", progress=None) -> pd.DataFrame:
    """Every stock-day's first signal up to the latest cut, with the signal minute (cuts are taken later)."""
    last = max(c for _, c in CUTS)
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
            t = first_signal_trade(day.reset_index(drop=True), last)
            if t:
                rows.append((sym, d, 1, *t))
        if progress:
            progress(k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["symbol", "day", "side", "signal_min", "entry", "exit", "reason"])


def _stats(a: pd.DataFrame, b: pd.DataFrame, oos_start: str) -> dict:
    ins, oos, oos2 = a[a["day"] < oos_start], a[a["day"] >= oos_start], b[b["day"] >= oos_start]
    r = dict(trades_in=len(ins), trades_out=len(oos), gross_out=oos["gross_pct"].mean(),
             cost_out=oos["cost_pct"].mean(), net_in=ins["net_pct"].mean(), net_out=oos["net_pct"].mean(),
             win_out=(oos["net"] > 0).mean() * 100 if len(oos) else np.nan, pf_out=_pf(oos["net"]),
             net_out_10bp=oos2["net_pct"].mean(), pf_out_10bp=_pf(oos2["net"]), rupees_out=oos["net"].sum(),
             time_exit_out=(oos["reason"] == "time").mean() * 100 if len(oos) else np.nan)
    month = oos.groupby(oos["day"].str[:7])["net"].sum()
    top = (month.max() / oos["net"].sum()) if len(oos) and oos["net"].sum() > 0 else np.nan
    r["rules"] = [bool(r["net_out"] >= 0.30), bool(r["trades_out"] >= 60), bool(r["pf_out"] > 1.3),
                  bool(r["net_in"] > 0 and r["net_out"] >= 0.5 * r["net_in"]),
                  bool(r["net_out_10bp"] >= 0.30 and r["pf_out_10bp"] > 1.3), bool(top == top and top <= 0.40)]
    r["passes"] = all(r["rules"])
    return r


def score(trades: pd.DataFrame, settings) -> pd.DataFrame:
    """Rows for each cumulative window and each added slot. The out-of-sample split is by calendar day."""
    days = sorted(trades["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))] if days else ""
    lo, hi = (cost_trades(trades, settings, s) for s in SLIPS)
    rows = []
    for name, cut in CUTS:
        rows.append(dict(window=name, **_stats(lo[lo["signal_min"] < cut], hi[hi["signal_min"] < cut], oos_start)))
    for name, a, b in SLOTS:
        sel = lambda t: t[(t["signal_min"] >= a) & (t["signal_min"] < b)]
        rows.append(dict(window=f"only {name}", **_stats(sel(lo), sel(hi), oos_start)))
    s = pd.DataFrame(rows)
    s.attrs["oos_start"] = oos_start
    s.attrs["span"] = (days[0], days[-1]) if days else ("", "")
    return s


def by_year(trades: pd.DataFrame, settings) -> pd.DataFrame:
    t = cost_trades(trades, settings, SLIPS[0])
    t["slot"] = np.where(t["signal_min"] < 780, "before 13:00", "13:00-14:15")
    return t.pivot_table(index="slot", columns=t["day"].str[:4], values="net_pct", aggfunc="mean")


def render(s: pd.DataFrame, yr: pd.DataFrame, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = s.attrs["span"]
    L = [f"# Entry window: VWAP momentum buys after 13:00 ({a} to {b})", "",
         f"{n_syms} stocks, tier A days, first signal per stock-day, ₹{NOTIONAL:,.0f} a trade, Angel One "
         f"charges plus 0.05% slippage a side. Out of sample: {s.attrs['oos_start']} on (last 40% of days). "
         "Everything is sold at 14:45; 'time exit %' is the share of trades sold there rather than at the "
         "stop or target.", "",
         "| window | trades in / out | gross % (out) | cost % (out) | net % in | net % out | win % out | PF out "
         "| net % out @10bp | time exit % | ₹ out | rules 1-6 | passes |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        marks = "".join("✓" if x else "✗" for x in r["rules"])
        L.append(f"| {r['window']} | {r['trades_in']} / {r['trades_out']} | {f(r['gross_out'])} | {f(r['cost_out'])} | "
                 f"{f(r['net_in'])} | {f(r['net_out'])} | {f(r['win_out'], 1)} | {f(r['pf_out'])} | "
                 f"{f(r['net_out_10bp'])} | {f(r['time_exit_out'], 0)} | {r['rupees_out']:,.0f} | {marks} | "
                 f"{'**yes**' if r['passes'] else 'no'} |")
    L += ["", "Rules: 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 out >= half of in · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit (all out of sample).", "",
          "## Net % per trade by year (0.05% slippage)", "",
          "| signal | " + " | ".join(yr.columns) + " |", "|---|" + "---|" * len(yr.columns)]
    for slot, row in yr.iterrows():
        L.append(f"| {slot} | " + " | ".join(f(x) for x in row) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    load = sqlite_loader(a.db)
    import sqlite3
    conn = sqlite3.connect(a.db)
    syms = [r[0] for r in conn.execute(
        "SELECT symbol FROM bars GROUP BY symbol HAVING COUNT(DISTINCT day) >= ? ORDER BY symbol", (MIN_DAYS,))]
    conn.close()
    prog = lambda k, n, sym: print(f"\rtrades {k}/{n} {sym:<16}", end="", flush=True)
    trades = run(load, syms, settings.tiers.tier_a_min, a.start, a.end, prog)
    print()
    s = score(trades, settings)
    text = render(s, by_year(trades, settings), len(syms))
    path = Path(a.out) / f"entry_window_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    trades.to_csv(Path(a.out) / f"entry_window_trades_{date.today():%Y-%m-%d}.csv", index=False)
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
