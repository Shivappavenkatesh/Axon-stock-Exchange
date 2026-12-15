"""Results-day drift (Intraday Scope edge 7) and its daily (swing) version, on 2020-26 NSE data.

Release history: research/results_days.py (NSE Financial Results 2020 - Mar 2025 plus Integrated
Filing (Financials) from the March 2025 quarter; 1,883 releases, 72 stocks). Every rule below was
fixed before the first run; nothing is tuned.

Intraday, 5-minute bars, tier A days, fills at bar prices, stop assumed hit before the 14:45 exit:
  Gap follow       release after the close or before the open; |gap| >= 2% from the previous
                   close and the first 15 minutes move the gap's way: enter at 09:30 in the gap's
                   direction, stop at the first 15 minutes' far extreme, out at 14:45
  Gap fade         |gap| >= 2%: enter at 09:30 against the gap, same stop and exit
  Opening drive    every release after the close or before the open: enter at 09:30 in the
                   direction of the 09:30 price against the previous close, same stop and exit
  Market-hours     release 09:15-13:30: enter at the first bar 15 minutes after it, in the
                   direction of the move since the release bar's open; stop at that window's far
                   extreme; out at 14:45
Daily (delivery, long only, cash market cannot hold a short overnight):
  Drift 5 / 20 days    reaction-day return >= +3%: buy at that close, sell 5 / 20 sessions later
  Loser bounce 5 days  reaction-day return <= -5%: buy at that close, sell 5 sessions later

Costs: Angel One schedule (axon.costs), 0.05% slippage a side, again at 0.10%. Intraday at
Rs 10,000 (the scope's size) and Rs 1 lakh; daily at Rs 1 lakh. The scope's six pass rules on the
last 40% of trading days. Seven engines are tested at once: one passing by luck is possible, so a
pass would need a paper record before it counts.

  python -m research.results_drift
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date
from pathlib import Path
from typing import List, Optional

import numpy as np
import pandas as pd

from axon.config import Settings, load_settings
from axon.costs import CostModel
from axon.models import Product, Side
from research.intraday_scorecard import _exit, day_table, prepare, sqlite_loader
from research.results_days import load_all, releases, trading_days_from

GAP, D_UP, D_DOWN = 0.02, 0.03, -0.05
M930, LAST_MH_RELEASE = 570, 810
INTRADAY = ("Gap follow", "Gap fade", "Opening drive", "Market-hours release")
DAILY = ("Drift 5 days", "Drift 20 days", "Loser bounce 5 days")
OOS_FRAC = 0.4


# --------------------------------------------------------------------------- intraday
def intraday_trades(day: pd.DataFrame, prev_close: float, timing: str, released: pd.Timestamp) -> List[tuple]:
    o, h, l, c, m = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute"))
    out = []
    if timing in ("after close", "pre-open"):
        k = np.nonzero(m == M930)[0]
        if not len(k) or prev_close <= 0:
            return out
        k = int(k[0])
        entry, gap = o[k], o[0] / prev_close - 1
        lo, hi = l[:k].min(), h[:k].max()

        def trade(name, side):
            stop = lo if side > 0 else hi
            if (side > 0 and stop >= entry) or (side < 0 and stop <= entry):
                return
            px, why = _exit(o, h, l, c, m, k, side, stop, None)
            out.append((name, side, entry, px, why))

        if abs(gap) >= GAP:
            g = 1 if gap > 0 else -1
            if (entry - o[0]) * g > 0:
                trade("Gap follow", g)
            trade("Gap fade", -g)
        if entry != prev_close:
            trade("Opening drive", 1 if entry > prev_close else -1)
    elif timing == "market hours":
        rm = released.hour * 60 + released.minute
        if rm > LAST_MH_RELEASE:
            return out
        i0 = np.nonzero(m >= rm // 5 * 5)[0]
        ie = np.nonzero(m >= -(-(rm + 15) // 5) * 5)[0]
        if not len(i0) or not len(ie):
            return out
        i0, ie = int(i0[0]), int(ie[0])
        if ie <= i0:
            return out
        entry, ref = o[ie], o[i0]
        if entry == ref:
            return out
        side = 1 if entry > ref else -1
        stop = l[i0:ie].min() if side > 0 else h[i0:ie].max()
        if (side > 0 and stop >= entry) or (side < 0 and stop <= entry):
            return out
        px, why = _exit(o, h, l, c, m, ie, side, stop, None)
        out.append(("Market-hours release", side, entry, px, why))
    return out


# --------------------------------------------------------------------------- daily
def daily_trades(px: pd.DataFrame, nifty: pd.Series, rel_days: List[str], tier_min: float) -> List[tuple]:
    """px: one stock's daily prices (day, close, volume), sorted. Returns (engine, day, entry, exit, bench %)."""
    px = px.reset_index(drop=True)
    pos = {d: i for i, d in enumerate(px["day"])}
    close = px["close"].to_numpy()
    adtv = (px["close"] * px["volume"]).shift(1).rolling(20, min_periods=20).median().to_numpy()
    out = []
    for d in rel_days:
        i = pos.get(d)
        if i is None or i < 1 or not adtv[i] >= tier_min:
            continue
        r = close[i] / close[i - 1] - 1
        for name, hold, ok in (("Drift 5 days", 5, r >= D_UP), ("Drift 20 days", 20, r >= D_UP),
                               ("Loser bounce 5 days", 5, r <= D_DOWN)):
            if ok and i + hold < len(close):
                d1 = px["day"].iat[i + hold]
                b = (nifty.get(d1, np.nan) / nifty.get(d, np.nan) - 1) * 100
                out.append((name, d, close[i], close[i + hold], b))
    return out


# --------------------------------------------------------------------------- costs and rules
def cost(t: pd.DataFrame, settings: Settings, slip: float, notional: float) -> pd.DataFrame:
    t = t.copy()
    cm = CostModel(settings.costs, slippage_pct=slip)
    qty = np.maximum(1, np.floor(notional / t["entry"])).astype(int)
    buy = np.where(t["side"] > 0, t["entry"], t["exit"])
    sell = np.where(t["side"] > 0, t["exit"], t["entry"])
    t["gross"] = qty * (sell - buy)
    t["cost"] = [cm.one_side(Side.BUY, Product(p), b, q).total + cm.one_side(Side.SELL, Product(p), s, q).total
                 for b, s, q, p in zip(buy, sell, qty, t["product"])]
    t["net"] = t["gross"] - t["cost"]
    pos = qty * t["entry"]
    t["gross_pct"], t["cost_pct"], t["net_pct"] = (t[k] / pos * 100 for k in ("gross", "cost", "net"))
    return t


def _pf(x: pd.Series) -> float:
    loss = -x[x < 0].sum()
    return float(x[x > 0].sum() / loss) if loss > 0 else float("inf")


def score(t: pd.DataFrame, settings: Settings, oos_start: str, notional: float) -> pd.DataFrame:
    a, b = cost(t, settings, 0.05, notional), cost(t, settings, 0.10, notional)
    rows = []
    for eng, g in a.groupby("engine", sort=False):
        g2 = b[b["engine"] == eng]
        ins, oos, oos2 = g[g["day"] < oos_start], g[g["day"] >= oos_start], g2[g2["day"] >= oos_start]
        month = oos.groupby(oos["day"].str[:7])["net"].sum()
        top = month.max() / oos["net"].sum() if len(oos) and oos["net"].sum() > 0 else np.nan
        r = dict(engine=eng, size=notional, trades_in=len(ins), trades_out=len(oos), gross_all=g["gross_pct"].mean(),
                 gross_out=oos["gross_pct"].mean(), cost_out=oos["cost_pct"].mean(), net_in=ins["net_pct"].mean(),
                 net_out=oos["net_pct"].mean(), win_out=(oos["net"] > 0).mean() * 100 if len(oos) else np.nan,
                 pf_out=_pf(oos["net"]), net_out_10=oos2["net_pct"].mean(), pf_out_10=_pf(oos2["net"]),
                 bench_out=oos["bench"].mean() if "bench" in oos else np.nan)
        r["rules"] = [bool(r["net_out"] >= 0.30), bool(r["trades_out"] >= 60), bool(r["pf_out"] > 1.3),
                      bool(r["net_in"] > 0 and r["net_out"] >= 0.5 * r["net_in"]),
                      bool(r["net_out_10"] >= 0.30 and r["pf_out_10"] > 1.3), bool(top == top and top <= 0.40)]
        r["passes"] = all(r["rules"])
        rows.append(r)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- run
def run(db: str, history: str, settings: Settings, progress=None) -> pd.DataFrame:
    load = sqlite_loader(db)
    syms = load.symbols()
    rel = releases(load_all(symbols=syms), trading_days_from(history))
    hconn = sqlite3.connect(history)
    nifty = pd.read_sql_query("SELECT day, close FROM prices WHERE symbol='NIFTY 50'", hconn).set_index("day")["close"]
    rows = []
    for k, sym in enumerate(syms):
        r = rel[rel["symbol"] == sym]
        if r.empty:
            continue
        bars = prepare(load(sym))
        daily = pd.read_sql_query("SELECT day, close, volume FROM prices WHERE symbol=? ORDER BY day", hconn,
                                  params=(sym,))
        prev = daily.set_index("day")["close"].shift(1)
        if not bars.empty:
            tier = day_table(bars, settings.tiers.tier_a_min).set_index("day")["tier_a"]
            by_day = {d: g.reset_index(drop=True) for d, g in bars.groupby("day")}
            for x in r.itertuples():
                d = x.reaction_day
                if d not in by_day or not tier.get(d, False) or not prev.get(d, 0) > 0:
                    continue
                for eng, side, e, px, why in intraday_trades(by_day[d], float(prev[d]), x.timing, x.released):
                    rows.append((eng, sym, d, side, e, px, why, "INTRADAY", np.nan))
        for eng, d, e, px, b in daily_trades(daily, nifty, list(r["reaction_day"]), settings.tiers.tier_a_min):
            rows.append((eng, sym, d, 1, e, px, "time", "DELIVERY", b))
        if progress:
            progress(k + 1, len(syms), sym)
    hconn.close()
    return pd.DataFrame(rows, columns=["engine", "symbol", "day", "side", "entry", "exit", "reason", "product", "bench"])


def render(s: pd.DataFrame, oos_start: str, span, yearly: pd.DataFrame) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    L = [f"# Results-day drift: scope edge 7 and its daily version ({span[0]} to {span[1]})", "",
         f"Rules fixed before the run (see research/results_drift.py). Out of sample: {oos_start} on.", "",
         "| engine | size | trades first / last | gross % all | gross % last | cost % | net % first | net % last "
         "| win % | PF | net % @10bp | Nifty % same days | rules 1-6 | passes |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.itertuples():
        marks = "".join("✓" if x else "✗" for x in r.rules)
        L.append(f"| {r.engine} | Rs {r.size:,.0f} | {r.trades_in} / {r.trades_out} | {f(r.gross_all)} | {f(r.gross_out)} "
                 f"| {f(r.cost_out)} | {f(r.net_in)} | {f(r.net_out)} | {f(r.win_out, 1)} | {f(r.pf_out)} "
                 f"| {f(r.net_out_10)} | {f(r.bench_out)} | {marks} | {'**yes**' if r.passes else 'no'} |")
    L += ["", "Rules (last 40%): 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 last >= half of first · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit.", "",
          "## Gross % a trade by year (before costs)", "",
          "| engine | " + " | ".join(yearly.columns) + " |", "|---|" + "---|" * len(yearly.columns)]
    for eng, row in yearly.iterrows():
        L.append(f"| {eng} | " + " | ".join(f(x) for x in row) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    t = run(a.db, a.history, settings, lambda k, n, s: print(f"\r{k}/{n} {s:<16}", end="", flush=True))
    print()
    t = t[t["day"] >= "2020-03-01"]
    days = sorted(set(trading_days_from(a.history)) & set(t["day"])) or sorted(t["day"].unique())
    alldays = [d for d in trading_days_from(a.history) if days[0] <= d <= t["day"].max()]
    oos_start = alldays[int(len(alldays) * (1 - OOS_FRAC))]
    parts = [score(t[t["engine"].isin(INTRADAY)], settings, oos_start, n) for n in (10_000.0, 100_000.0)]
    parts.append(score(t[t["engine"].isin(DAILY)], settings, oos_start, 100_000.0))
    s = pd.concat(parts, ignore_index=True)
    c = cost(t, settings, 0.05, 100_000.0)
    yearly = c.pivot_table(index="engine", columns=c["day"].str[:4], values="gross_pct", aggfunc="mean")
    yearly = yearly.reindex([e for e in INTRADAY + DAILY if e in yearly.index])
    out = Path(a.out)
    t.to_csv(out / f"results_drift_trades_{date.today():%Y-%m-%d}.csv", index=False)
    path = out / f"results_drift_{date.today():%Y-%m-%d}.md"
    path.write_text(render(s, oos_start, (t["day"].min(), t["day"].max()), yearly), encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
