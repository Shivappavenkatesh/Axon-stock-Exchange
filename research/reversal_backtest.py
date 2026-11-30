"""Short-term reversal on owned NSE daily history (data/history.sqlite3, 2016-2026).

The question: do liquid NSE stocks that fell hardest over the last few days bounce enough,
over the next few days, to pay delivery costs and beat simply holding an average stock?

Rules (fixed before the first run, 30 Nov 2026):
- universe: every stock in the history file, on days it is tier A or B (20-day median
  traded value from the previous days), as swing's candidate list;
- signal: at a day's close, rank eligible stocks by their L-day return; buy the K worst
  that fell (return < 0) and are not already held;
- entry: that day's close (swing decides at 15:15 on the near-close price) or the next
  day's open; exit at the close H trading days after the signal; no stop, no target;
- market filter: none, or the Nifty 50 closing above its 200-day average;
- ₹1 lakh a trade; Angel One delivery charges (axon.costs) with 0.05% slippage a side,
  and again at 0.10%.

Grid: L in (3, 5), H in (3, 5), filter in (all, uptrend), entry in (close, next open);
16 variants. With 16 tries, one lucky pass is possible: a passing variant must have
neighbours that also look good.

Pass rules on the last 40% of signal days (the scope's six, and a seventh):
  1 avg net >= 0.30% a trade   2 >= 60 trades   3 profit factor > 1.3
  4 out-of-sample >= half of in-sample   5 rules 1 and 3 still hold at 0.10% slippage
  6 no month gives more than 40% of the profit
  7 beats the market: gross return minus the average eligible stock's return over the same
    days, minus costs, is above 0 (stocks rose 2016-2026, so any long rule looks good alone)

Not modelled: survivorship (today's stocks only), dividends, the 15:15-vs-close gap.

  python -m research.reversal_backtest
"""

from __future__ import annotations

import argparse
import itertools
import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from axon.config import load_settings
from axon.costs import CostModel
from axon.models import Product, Side

K = 3
SIZE = 100_000.0
OOS_FRAC = 0.4
SLIPS = (0.05, 0.10)
GRID = list(itertools.product((3, 5), (3, 5), ("all", "uptrend"), ("close", "next open")))


def load_panels(path: str | Path):
    conn = sqlite3.connect(str(path))
    d = pd.read_sql_query("SELECT symbol, day, open, high, low, close, volume FROM prices", conn)
    conn.close()
    nifty = d[d["symbol"] == "NIFTY 50"].set_index("day")["close"].sort_index()
    d = d[d["symbol"] != "NIFTY 50"]
    d["value"] = d["volume"] * (d["open"] + d["high"] + d["low"] + d["close"]) / 4
    piv = lambda col: d.pivot(index="day", columns="symbol", values=col).sort_index()
    return piv("open"), piv("close"), piv("value"), nifty


def eligible_panel(value: pd.DataFrame, floor: float) -> pd.DataFrame:
    adtv = value.shift(1).rolling(20, min_periods=20).median()
    return adtv >= floor


def trades_for(open_, close, elig, uptrend, L, H, filt, entry) -> pd.DataFrame:
    """One row per trade: signal day, symbol, gross return, and the average eligible stock's return."""
    days = close.index
    ret = close / close.shift(L) - 1
    ent = close if entry == "close" else open_.shift(-1)
    ext = close.shift(-H)
    stock_ret = ext / ent - 1
    bench = stock_ret.where(elig).mean(axis=1)
    held_until = {}  # symbol -> index of its exit day
    rows = []
    R, E, S = ret.to_numpy(), elig.to_numpy(), stock_ret.to_numpy()
    cols = close.columns
    up = uptrend.reindex(days, fill_value=False).astype(bool).to_numpy()
    for i in range(len(days) - H - 1):
        if filt == "uptrend" and not up[i]:
            continue
        r = R[i]
        ok = E[i] & (r < 0) & ~np.isnan(S[i])
        idx = [j for j in np.argsort(np.where(ok, r, np.inf)) if ok[j] and held_until.get(j, -1) < i]
        for j in idx[:K]:
            held_until[j] = i + H
            e = ent.iat[i, j]
            rows.append((days[i], cols[j], e, e * (1 + S[i, j]), S[i, j], bench.iat[i]))
    return pd.DataFrame(rows, columns=["day", "symbol", "entry", "exit", "gross", "bench"])


def add_costs(t: pd.DataFrame, settings, slip: float) -> pd.DataFrame:
    cm = CostModel(settings.costs, slippage_pct=slip)
    t = t.copy()
    q = np.maximum(1, np.floor(SIZE / t["entry"])).astype(int)
    cost = [cm.one_side(Side.BUY, Product.DELIVERY, e, n).total + cm.one_side(Side.SELL, Product.DELIVERY, x, n).total
            for e, x, n in zip(t["entry"], t["exit"], q)]
    t["cost"] = np.array(cost) / (q * t["entry"])
    t["net"] = t["gross"] - t["cost"]
    t["rupees"] = t["net"] * q * t["entry"]
    t["excess_net"] = t["gross"] - t["bench"] - t["cost"]
    return t


def _pf(x: pd.Series) -> float:
    loss = -x[x < 0].sum()
    return float(x[x > 0].sum() / loss) if loss > 0 else float("inf")


def score_variant(t: pd.DataFrame, settings, oos_start: str, H: int) -> dict:
    a, b = add_costs(t, settings, SLIPS[0]), add_costs(t, settings, SLIPS[1])
    ins, oos, oos2 = a[a["day"] < oos_start], a[a["day"] >= oos_start], b[b["day"] >= oos_start]
    pct = lambda s: s.mean() * 100 if len(s) else np.nan
    r = dict(trades_in=len(ins), trades_out=len(oos), gross_out=pct(oos["gross"]), bench_out=pct(oos["bench"]),
             cost_out=pct(oos["cost"]), net_in=pct(ins["net"]), net_out=pct(oos["net"]),
             excess_out=pct(oos["excess_net"]), excess_in=pct(ins["excess_net"]),
             win_out=(oos["net"] > 0).mean() * 100 if len(oos) else np.nan, pf_out=_pf(oos["net"]),
             net_out_10bp=pct(oos2["net"]), pf_out_10bp=_pf(oos2["net"]))
    month = oos.groupby(oos["day"].str[:7])["rupees"].sum()
    tot = oos["rupees"].sum()
    top = month.max() / tot if tot > 0 else np.nan
    # a book of K*H slots of ₹1 lakh: rupees a year over that capital
    cap = K * H * SIZE
    yearly = a.groupby(a["day"].str[:4])["rupees"].sum() / cap * 100
    r["yearly"] = yearly
    r["rules"] = [r["net_out"] >= 0.30, r["trades_out"] >= 60, r["pf_out"] > 1.3,
                  bool(r["net_in"] > 0 and r["net_out"] >= 0.5 * r["net_in"]),
                  bool(r["net_out_10bp"] >= 0.30 and r["pf_out_10bp"] > 1.3),
                  bool(top == top and top <= 0.40), r["excess_out"] > 0]
    r["rules"] = [bool(x) for x in r["rules"]]
    r["passes"] = all(r["rules"])
    return r


def run(open_, close, value, nifty, settings) -> pd.DataFrame:
    elig = eligible_panel(value, settings.tiers.tier_b_min)
    uptrend = nifty > nifty.rolling(200, min_periods=200).mean()
    days = list(close.index[elig.any(axis=1).to_numpy()])
    oos_start = days[int(len(days) * (1 - OOS_FRAC))]
    rows = []
    for L, H, filt, entry in GRID:
        t = trades_for(open_, close, elig, uptrend, L, H, filt, entry)
        rows.append(dict(L=L, H=H, filter=filt, entry=entry, **score_variant(t, settings, oos_start, H)))
    s = pd.DataFrame(rows)
    s.attrs.update(oos_start=oos_start, span=(days[0], days[-1]), nifty=nifty)
    return s


def render(s: pd.DataFrame, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = s.attrs["span"]
    L = [f"# Short-term reversal: worst {K} losers a day, NSE daily history ({a} to {b})", "",
         f"{n_syms} stocks, tier A/B days, ₹{SIZE:,.0f} a trade, Angel One delivery charges plus 0.05% slippage "
         f"a side. Out of sample: {s.attrs['oos_start']} on. 'vs market' = gross minus the average eligible "
         "stock over the same days, minus costs. All figures are % per trade unless marked.", "",
         "| L | H | filter | entry | trades in / out | gross out | avg stock out | cost | net in | net out "
         "| vs market in | vs market out | win % | PF | net @10bp | rules 1-7 | passes |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        L.append(f"| {r['L']} | {r['H']} | {r['filter']} | {r['entry']} | {r['trades_in']} / {r['trades_out']} | "
                 f"{f(r['gross_out'])} | {f(r['bench_out'])} | {f(r['cost_out'])} | {f(r['net_in'])} | "
                 f"{f(r['net_out'])} | {f(r['excess_in'])} | {f(r['excess_out'])} | {f(r['win_out'], 1)} | "
                 f"{f(r['pf_out'])} | {f(r['net_out_10bp'])} | {''.join('✓' if x else '✗' for x in r['rules'])} | "
                 f"{'**yes**' if r['passes'] else 'no'} |")
    nifty = s.attrs["nifty"]
    ny = nifty.groupby(nifty.index.str[:4]).last().pct_change() * 100
    years = sorted(set().union(*[set(y.index) for y in s["yearly"]]))
    L += ["", "Rules: 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 out >= half of in · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit · 7 beats the average stock after costs "
          "(all out of sample).", "",
          f"## Return a year on a book of {K} x H slots of ₹{SIZE:,.0f} (net, %), against the Nifty 50", "",
          "| L | H | filter | entry | " + " | ".join(years) + " |", "|---|---|---|---|" + "---|" * len(years)]
    for r in s.to_dict("records"):
        L.append(f"| {r['L']} | {r['H']} | {r['filter']} | {r['entry']} | "
                 + " | ".join(f(r['yearly'].get(y, np.nan), 1) for y in years) + " |")
    L.append("| Nifty 50 | | | | " + " | ".join(f(ny.get(y, np.nan), 1) for y in years) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    open_, close, value, nifty = load_panels(a.history)
    s = run(open_, close, value, nifty, settings)
    path = Path(a.out) / f"reversal_backtest_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(s, close.shape[1]), encoding="utf-8")
    print(f"Saved {path}")  # the report holds ₹, which a cp1252 console cannot print
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
