"""Liquid stocks that surge and close at the day's high: do they keep rising? (30 Dec 2026)

A lead from the all-stock daily store (Nov 2025 - Dec 2026, 152 cases): a stock that normally
trades >= ₹5 crore a day, trades 5x its normal value, rises >= 5% and closes at its high rose a
further +2.4% in 5 days (59% up). This tests the same rule on ten years of daily bars.

Rules, fixed before running:
  - the day's traded value (close x volume) >= ₹5 crore and >= 5x the median of the 20 days before
  - that median >= ₹5 crore (a stock that normally trades enough to be bought and sold)
  - the day's return >= +5%
  - close within 1% of the day's high (the swing decision at 15:15 sees a price near the close)
  - buy at that close; sell at the close 5 or 20 trading days later
  - delivery costs (axon.costs, ₹1 lakh a trade, 0.05% slippage a side)
  - measured against every stock-day of the same list (the "baseline", gross: both pay the same costs)

In-sample 2017-01-01 to 2022-06-14, out-of-sample 2022-06-15 on, as the other swing tests.
It passes only if, in both periods, the net % a trade is above zero and the gross is above the baseline,
with at least 60 out-of-sample trades.

Data: data/history_wide.sqlite3, 706 names: today's Nifty 500 plus 210 names from the
Nifty 500 lists of 2018-2022 (so stocks that later dropped out are included).

  python -m research.surge_close_high [--db data/history_wide.sqlite3]
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from axon.config import load_settings
from axon.costs import CostModel
from axon.models import Product, Side

SPLIT = "2022-06-15"
NOTIONAL = 100_000.0
HOLDS = (5, 20)


def load(db: str) -> pd.DataFrame:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    df = pd.read_sql("SELECT symbol, day, open, high, low, close, volume FROM prices "
                     "WHERE symbol LIKE '%-EQ' ORDER BY symbol, day", c)
    c.close()
    return df[(df["close"] > 0) & (df["volume"] >= 0)].reset_index(drop=True)


def features(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("symbol", sort=False)
    df["val"] = df["close"] * df["volume"]
    df["med"] = g["val"].transform(lambda s: s.shift(1).rolling(20, min_periods=20).median())
    df["ret"] = df["close"] / g["close"].shift(1) - 1
    for k in HOLDS:
        df[f"fwd{k}"] = g["close"].shift(-k) / df["close"] - 1
    return df.dropna(subset=["med", "ret"])


def signal(df: pd.DataFrame) -> pd.Series:
    return ((df["val"] >= 5e7) & (df["med"] >= 5e7) & (df["val"] >= 5 * df["med"])
            & (df["ret"] >= 0.05) & (df["close"] >= df["high"] * 0.99))


def cost_pct(settings, price: float) -> float:
    cm = CostModel(settings.costs, slippage_pct=0.05)
    q = max(1, int(NOTIONAL // price))
    return (cm.one_side(Side.BUY, Product.DELIVERY, price, q).total
            + cm.one_side(Side.SELL, Product.DELIVERY, price, q).total) / (q * price) * 100


def score(df: pd.DataFrame, settings) -> pd.DataFrame:
    sig = signal(df)
    rows = []
    for k in HOLDS:
        base = df.dropna(subset=[f"fwd{k}"])
        s = base[sig.reindex(base.index, fill_value=False)].copy()
        s["cost"] = [cost_pct(settings, p) for p in s["close"]]
        for name, lo, hi in (("in-sample", "", SPLIT), ("out-of-sample", SPLIT, "9999")):
            b = base[(base["day"] >= lo) & (base["day"] < hi)]
            t = s[(s["day"] >= lo) & (s["day"] < hi)]
            gross = t[f"fwd{k}"] * 100
            net = gross - t["cost"]
            wins, losses = net[net > 0].sum(), -net[net < 0].sum()
            rows.append(dict(hold=k, period=name, trades=len(t), stocks=t["symbol"].nunique(),
                             gross=gross.mean(), cost=t["cost"].mean(), net=net.mean(), median=net.median(),
                             win=(net > 0).mean() * 100, pf=wins / losses if losses > 0 else np.nan,
                             baseline=b[f"fwd{k}"].mean() * 100,
                             years=t.groupby(t["day"].str[:4])[f"fwd{k}"].mean().mul(100).round(2).to_dict()))
    return pd.DataFrame(rows)


def verdict(s: pd.DataFrame, k: int) -> bool:
    r = s[s["hold"] == k].set_index("period")
    return bool((r["net"] > 0).all() and (r["gross"] > r["baseline"]).all()
                and r.loc["out-of-sample", "trades"] >= 60)


def render(s: pd.DataFrame, span) -> str:
    f = lambda x, d=2: "-" if x != x else f"{x:+.{d}f}"
    L = [f"# Liquid stocks that surge and close at the high ({span[0]} to {span[1]})", "",
         "Buy at the close of a day with >= 5x normal traded value (normally >= ₹5 cr/day), up >= 5%, "
         "closing within 1% of the high; sell 5 or 20 trading days later; delivery costs at ₹1 lakh.", "",
         "| hold | period | trades | stocks | gross % | cost % | net % | median net % | win % | PF | "
         "baseline gross % (every stock-day) | edge over baseline % |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        L.append(f"| {r['hold']} days | {r['period']} | {r['trades']} | {r['stocks']} | {f(r['gross'])} | "
                 f"{f(r['cost'])} | {f(r['net'])} | {f(r['median'])} | {r['win']:.0f} | {f(r['pf'])} | "
                 f"{f(r['baseline'])} | {f(r['gross'] - r['baseline'])} |")
    L += ["", "## Gross % a trade by year", ""]
    for r in s.to_dict("records"):
        L.append(f"- {r['hold']} days, {r['period']}: " + ", ".join(f"{y} {v:+.2f} " for y, v in r["years"].items()))
    L += ["", "## Verdict", ""]
    for k in HOLDS:
        L.append(f"- {k}-day hold: {'**passes**' if verdict(s, k) else 'fails'} (net > 0 and gross above the baseline "
                 "in both periods, >= 60 out-of-sample trades)")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/history_wide.sqlite3")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    df = features(load(a.db))
    s = score(df, load_settings())
    text = render(s, (df["day"].min(), df["day"].max()))
    path = Path(a.out) / f"surge_close_high_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
