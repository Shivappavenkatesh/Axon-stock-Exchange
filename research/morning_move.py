"""Morning move (09:15-10:30): is the big early move tradable after costs? (17 Dec 2026)

Owner's idea: the 09:15-10:30 window shows the day's biggest moves, so buy by that pattern.

Part 1 (description): how much of the day's movement happens before 10:30 - average absolute
5-minute return by time of day, and how often the day's high or low is set before 10:30.

Part 2 (engines, rules fixed before running; long only; 5-minute bars; every fill at a bar
price; stop assumed hit first inside a bar; everything out at the 14:45 bar's open):

  1 Top 3 gainers          each day the 3 tier A stocks with the biggest 09:15-10:30 rise
                           (open to the 10:25 bar's close, rise > 0); buy the 10:30 bar's open;
                           stop at the morning low
  2 Top 3 gainers, no stop the same, held to 14:45 whatever happens
  3 All gainers >= 1.5%    every tier A stock up 1.5% or more by 10:30; buy 10:30, stop morning low
  4 Morning range breakout every tier A stock: buy when price trades above the 09:15-10:30 high
                           between 10:30 and 13:00; stop at the morning low
  5 Breakout + volume      engine 4, only when the morning rose and morning volume is at least
                           1.5x its 14-day average
  6 Top 3, market up       engine 1, only on days the median stock rose by 10:30
  7 Bottom 3 bounce        the 3 biggest morning fallers (fall > 0); buy 10:30, no stop

Tier A days only, as the live list. Angel One intraday charges (axon.costs), 0.05% slippage a
side (and 0.10% for rule 5), at ₹25,000 a trade (Axon's paper intraday size) and ₹1 lakh.
Pass rules as research/intraday_scorecard.py, on the last 40% of days.
Survivorship: today's 72 stocks.

  python -m research.morning_move [--start 2020-03-01]
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, List

import numpy as np
import pandas as pd

from axon.config import Settings, load_settings
from research import intraday_scorecard as isc

OPEN, MORNING_END, LAST_ENTRY = 555, 630, 780    # 09:15, 10:30, 13:00 (minutes after midnight)
WINDOW_FROM = OPEN                               # start of the measured window (--from 09:30 -> 570)
ENGINES = ("1 Top 3 gainers", "2 Top 3 gainers, no stop", "3 All gainers >= 1.5%",
           "4 Morning range breakout", "5 Breakout + volume", "6 Top 3, market up", "7 Bottom 3 bounce")
SIZES = (25_000.0, 100_000.0)


# --------------------------------------------------------------------------- one stock-day
def day_facts(day: pd.DataFrame) -> dict | None:
    """Morning numbers and the candidate trades for one stock-day (no look-ahead: entries use
    only bars before the entry bar)."""
    o, h, l, c, m, v = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute", "volume"))
    morning = (m >= WINDOW_FROM) & (m < MORNING_END)
    after = np.nonzero(m >= MORNING_END)[0]
    if morning.sum() < (MORNING_END - WINDOW_FROM) // 5 - 3 or not len(after):
        return None
    k = after[0]                                    # the 10:30 bar
    first = int(np.nonzero(morning)[0][0])          # the window's first bar (09:15 or 09:30)
    mh, ml = h[morning].max(), l[morning].min()
    f = dict(mm=c[k - 1] / o[first] - 1, mvol=v[morning].sum(), k_open=o[k],
             hi_early=int(np.argmax(h)) < k, lo_early=int(np.argmin(l)) < k)
    # buy at 10:30 with the morning-low stop, and with no stop
    e = o[k]
    if e > ml:
        px, why = isc._exit(o, h, l, c, m, k, 1, ml, None)
        f["t_stop"] = (e, px, why)
    px, why = isc._exit(o, h, l, c, m, k, 1, -np.inf, None)
    f["t_nostop"] = (e, px, why)
    # break above the morning high between 10:30 and 13:00
    for i in range(k, len(o)):
        if m[i] >= LAST_ENTRY:
            break
        if h[i] > mh:
            entry = max(mh, o[i])
            if l[i] <= ml:
                f["t_break"] = (entry, ml, "stop")
            else:
                px, why = isc._exit(o, h, l, c, m, i + 1, 1, ml, None)
                f["t_break"] = (entry, px, why)
            break
    return f


def abs_move_profile(df: pd.DataFrame) -> pd.Series:
    """Mean absolute 5-minute return (%) by bar time; the first bar is measured from its open."""
    r = (df["close"] / df["open"] - 1).abs() * 100
    return r.groupby(df["minute"]).mean()


# --------------------------------------------------------------------------- run
def run(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], tier_min: float,
        start: str = "", end: str = "", progress=None):
    facts: List[dict] = []
    profiles = []
    for n, sym in enumerate(symbols):
        df = isc.prepare(load(sym))
        if df.empty:
            continue
        if start:
            df = df[df["day"] >= start]
        if end:
            df = df[df["day"] <= end]
        fb = isc.day_table(df, tier_min).set_index("day")
        profiles.append(abs_move_profile(df))
        rows = []
        for d, day in df.groupby("day", sort=True):
            f = day_facts(day.reset_index(drop=True))
            if f is None:
                continue
            f.update(symbol=sym, day=d, tier_a=bool(fb["tier_a"].get(d, False)))
            rows.append(f)
        s = pd.DataFrame(rows)
        if not s.empty:
            s["mvol_ratio"] = s["mvol"] / s["mvol"].shift(1).rolling(14, min_periods=10).mean()
            facts.extend(s.to_dict("records"))
        if progress:
            progress(n + 1, sym)
    return pd.DataFrame(facts), pd.concat(profiles, axis=1).mean(axis=1)


def engines(f: pd.DataFrame) -> pd.DataFrame:
    """Every stock-day's facts -> the seven engines' trades."""
    a = f[f["tier_a"]].copy()
    market_up = a.groupby("day")["mm"].median() > 0
    up = a[a["mm"] > 0]
    top3 = up.sort_values("mm", ascending=False).groupby("day").head(3)
    bot3 = a[a["mm"] < 0].sort_values("mm").groupby("day").head(3)
    picks = {
        ENGINES[0]: (top3, "t_stop"),
        ENGINES[1]: (top3, "t_nostop"),
        ENGINES[2]: (a[a["mm"] >= 0.015], "t_stop"),
        ENGINES[3]: (a, "t_break"),
        ENGINES[4]: (a[(a["mm"] > 0) & (a["mvol_ratio"] >= 1.5)], "t_break"),
        ENGINES[5]: (top3[top3["day"].map(market_up).fillna(False).astype(bool)], "t_stop"),
        ENGINES[6]: (bot3, "t_nostop"),
    }
    rows = []
    for eng, (frame, col) in picks.items():
        for sym, d, t in frame[["symbol", "day", col]].itertuples(index=False):
            if isinstance(t, tuple):
                rows.append((eng, sym, d, 1, *t))
    return pd.DataFrame(rows, columns=["engine", "symbol", "day", "side", "entry", "exit", "reason"])


def score(trades: pd.DataFrame, settings: Settings, notional: float) -> pd.DataFrame:
    isc.NOTIONAL = notional
    saved = isc.ENGINES
    isc.ENGINES = ENGINES
    try:
        return isc.score(trades, settings)
    finally:
        isc.ENGINES = saved


def by_year(trades: pd.DataFrame, settings: Settings, notional: float) -> pd.DataFrame:
    isc.NOTIONAL = notional
    t = isc.cost_trades(trades, settings, isc.SLIPS[0])
    return t.pivot_table(index="engine", columns=t["day"].str[:4], values="net_pct", aggfunc="mean").reindex(ENGINES)


def render(f: pd.DataFrame, prof: pd.Series, results: dict, yr: pd.DataFrame, n_syms: int) -> str:
    fm = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a = f[f["tier_a"]]
    morning = prof[(prof.index >= WINDOW_FROM) & (prof.index < MORNING_END)]
    rest = prof[prof.index >= MORNING_END]
    s0 = results[SIZES[0]]
    w = f"{WINDOW_FROM // 60:02d}:{WINDOW_FROM % 60:02d}-10:30"
    L = [f"# Morning move {w}: tested on NSE 5-minute bars ({s0.attrs['span'][0]} to {s0.attrs['span'][1]})", "",
         f"{n_syms} stocks, tier A days ({len(a):,} stock-days). Out of sample: {s0.attrs['oos_start']} on.", "",
         f"## Part 1: is {w} really where the movement is?", "",
         f"- Average absolute 5-minute move, {w} bars: **{morning.mean():.3f}%**; "
         f"10:30-15:25 bars: **{rest.mean():.3f}%** ({morning.mean() / rest.mean():.1f}x).",
         f"- First bar (09:15) alone: {prof.get(OPEN, np.nan):.3f}%.",
         f"- The day's high is set before 10:30 on **{a['hi_early'].mean() * 100:.0f}%** of days, the low on "
         f"**{a['lo_early'].mean() * 100:.0f}%** (75 of 375 minutes = 20% if spread evenly).",
         f"- Does the morning move carry on? Correlation of the {w} move with the 10:30-14:45 move "
         f"(tier A stock-days): **{_carry(a):+.3f}**.", ""]
    L += ["## Part 2: the seven engines (long only, all out at 14:45)", ""]
    for size in SIZES:
        s = results[size]
        L += [f"### ₹{size:,.0f} a trade", "",
              "| engine | trades in / out | gross % (out) | cost % (out) | net % in | net % out | win % out "
              "| PF out | net % out @10bp | ₹ out | rules 1-6 | passes |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in s.to_dict("records"):
            marks = "".join("✓" if x else "✗" for x in r["rules"])
            L.append(f"| {r['engine']} | {r['trades_in']} / {r['trades_out']} | {fm(r['gross_out'])} | {fm(r['cost_out'])} | "
                     f"{fm(r['net_in'])} | {fm(r['net_out'])} | {fm(r['win_out'], 1)} | {fm(r['pf_out'])} | "
                     f"{fm(r['net_out_10bp'])} | {r['rupees_out']:,.0f} | {marks} | {'**yes**' if r['passes'] else 'no'} |")
        L.append("")
    L += ["Rules: 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 out >= half of in · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit (all out of sample).", "",
          f"## Net % per trade by year (₹{SIZES[0]:,.0f}, 0.05% slippage)", "",
          "| engine | " + " | ".join(yr.columns) + " |", "|---|" + "---|" * len(yr.columns)]
    for eng, row in yr.iterrows():
        L.append(f"| {eng} | " + " | ".join(fm(x) for x in row) + " |")
    return "\n".join(L)


def _carry(a: pd.DataFrame) -> float:
    t = a.dropna(subset=["t_nostop"])
    later = t["t_nostop"].map(lambda x: x[1] / x[0] - 1)
    return float(np.corrcoef(t["mm"], later)[0, 1]) if len(t) > 2 else float("nan")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--from", dest="window_from", default="09:15", help="start of the morning window, HH:MM")
    a = ap.parse_args(argv)
    global WINDOW_FROM
    hh, mi = a.window_from.split(":")
    WINDOW_FROM = int(hh) * 60 + int(mi)
    settings = load_settings()
    load = isc.sqlite_loader(a.db)
    syms = load.symbols()
    f, prof = run(load, syms, settings.tiers.tier_a_min, a.start, a.end,
                  lambda k, sym: print(f"\r{k}/{len(syms)} {sym:<16}", end="", flush=True))
    print()
    trades = engines(f)
    results = {size: score(trades, settings, size) for size in SIZES}
    text = render(f, prof, results, by_year(trades, settings, SIZES[0]), len(syms))
    tag = "" if WINDOW_FROM == OPEN else f"_from{a.window_from.replace(':', '')}"
    path = Path(a.out) / f"morning_move{tag}_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
