"""Two intraday edges from the 30 Nov 2026 Intraday Toolkit, on owned NSE 5-minute bars.

Edge 2, strongest stock in the strongest sector (rules fixed before the first run):
- at T (09:30 or 10:00; the price is that bar's open), every tier A stock's return since the
  previous close; a sector's score is its tier A members' average (2 or more members);
- long: the best sector, if its score > 0, and its best stock, if that is up; short: the
  worst sector and its worst stock, if both are down; one trade a side a day;
- entry at T; stop at the day's low (high for a short) before T, or no stop; out at 14:45;
- rule 7: it must beat the average tier A stock over the same minutes, in the same direction.

Edge 7, last-hour momentum (Gao, Han, Li and Zhou 2018, intraday time-series momentum):
- signal: the return from the previous close to 09:45 (NSE's first half-hour), of the
  market (average tier A stock) or of each stock on its own;
- trade in that direction from 14:45 to 15:15 (what an Angel One intraday order can hold
  before the broker's square-off) or 14:55 to 15:25 close (the paper's last half-hour);
- every day, or strong days only (market |move| >= 0.5%, own stock |move| >= 1%);
- both directions, or long only; a market-signal day is one trade: a basket of every tier
  A stock at the trade size each.

Costs: Angel One intraday charges (axon.costs) with 0.05% slippage a side (again at
0.10% for rule 5), at ₹10,000 and at ₹1 lakh a trade. Pass rules as the scorecard
(research/intraday_scorecard.py), on the last 40% of days.

  python -m research.sector_lasthour_backtest
"""

from __future__ import annotations

import argparse
import itertools
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from axon.config import load_settings
from axon.costs import CostModel
from axon.models import Product, Side
from axon.universe import load_universe
from research.intraday_scorecard import day_table, prepare, sqlite_loader

M0930, M0945, M1000, M1445, M1455, M1515, M1525 = 570, 585, 600, 885, 895, 915, 925
SIZES = (10_000.0, 100_000.0)
SLIPS = (0.05, 0.10)
OOS_FRAC = 0.4


# --------------------------------------------------------------------------- features
def day_features(sym: str, df: pd.DataFrame, tier: dict) -> list:
    """Per stock-day: the prices both edges need, and the stop exits for edge 2."""
    rows, prev_close = [], np.nan
    for d, day in df.groupby("day", sort=True):
        o, h, l, c, m = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute"))
        pos = {int(x): i for i, x in enumerate(m)}
        pc, prev_close = prev_close, c[-1]
        need = (M0930, M0945, M1000, M1445, M1455, M1515, M1525)
        if pc != pc or not all(x in pos for x in need):
            continue
        r = dict(symbol=sym, day=d, tier_a=bool(tier.get(d, False)), pc=pc,
                 o0945=o[pos[M0945]], o1445=o[pos[M1445]], o1455=o[pos[M1455]], o1515=o[pos[M1515]],
                 c1525=c[pos[M1525]])
        x = pos[M1445]
        for T in (M0930, M1000):
            e = pos[T]
            r[f"o{T}"] = o[e]
            lo, hi = l[:e].min(), h[:e].max()
            hit = np.nonzero(l[e:x] <= lo)[0]
            r[f"long_stop{T}"] = min(lo, o[e + hit[0]]) if len(hit) else o[x]
            hit = np.nonzero(h[e:x] >= hi)[0]
            r[f"short_stop{T}"] = max(hi, o[e + hit[0]]) if len(hit) else o[x]
        rows.append(r)
    return rows


def features(load, symbols, tier_min, start="", end="", progress=None) -> pd.DataFrame:
    rows = []
    for k, sym in enumerate(symbols):
        df = prepare(load(sym))
        if df.empty:
            continue
        tier = dict(zip(*day_table(df, tier_min)[["day", "tier_a"]].values.T))
        rows += day_features(sym, df, tier)
        if progress:
            progress(k + 1, len(symbols), sym)
    f = pd.DataFrame(rows)
    if start:
        f = f[f["day"] >= start]
    if end:
        f = f[f["day"] <= end]
    return f[f["tier_a"]].reset_index(drop=True)


# --------------------------------------------------------------------------- trades
# a trade row: variant, group (one scored trade; a basket is many rows), day, side, entry, exit, bench
def sector_trades(f: pd.DataFrame, sector: dict) -> pd.DataFrame:
    f = f.assign(sector=f["symbol"].map(sector)).dropna(subset=["sector"])
    out = []
    for T, side, stop in itertools.product((M0930, M1000), (1, -1), ("opening range", "none")):
        hm = f"{T // 60:02d}:{T % 60:02d}"
        name = f"sector {'long' if side > 0 else 'short'} @{hm}, stop {stop}"
        g = f.assign(r=f[f"o{T}"] / f["pc"] - 1, mkt=(f["o1445"] / f[f"o{T}"] - 1) * side)
        for d, day in g.groupby("day"):
            sec = day.groupby("sector")["r"].agg(["mean", "size"])
            sec = sec[sec["size"] >= 2]["mean"]
            if sec.empty:
                continue
            best = sec.idxmax() if side > 0 else sec.idxmin()
            if sec[best] * side <= 0:
                continue
            mem = day[day["sector"] == best]
            pick = mem.loc[mem["r"].idxmax() if side > 0 else mem["r"].idxmin()]
            if pick["r"] * side <= 0:
                continue
            ex = pick[f"{'long' if side > 0 else 'short'}_stop{T}"] if stop != "none" else pick["o1445"]
            out.append((name, f"{name}|{d}", d, side, pick[f"o{T}"], ex, day["mkt"].mean()))
    return pd.DataFrame(out, columns=["variant", "group", "day", "side", "entry", "exit", "bench"])


def lasthour_trades(f: pd.DataFrame) -> pd.DataFrame:
    f = f.assign(own=f["o0945"] / f["pc"] - 1)
    f["mkt"] = f.groupby("day")["own"].transform("mean")
    windows = {"14:45-15:15": ("o1445", "o1515"), "14:55-15:25": ("o1455", "c1525")}
    out = []
    for sig, strong, (wname, (a, b)), sides in itertools.product(
            ("market", "own stock"), (False, True), windows.items(), ("both", "long only")):
        name = f"last-hour {sig}, {'strong days' if strong else 'every day'}, {wname}, {sides}"
        s = f["mkt"] if sig == "market" else f["own"]
        keep = s.abs() >= (0.005 if sig == "market" else 0.01) if strong else s != 0
        side = np.sign(s)
        if sides == "long only":
            keep &= side > 0
        g = f[keep]
        side = side[keep].astype(int)
        group = (name + "|" + g["day"]) if sig == "market" else (name + "|" + g["day"] + "|" + g["symbol"])
        out.append(pd.DataFrame(dict(variant=name, group=group, day=g["day"], side=side,
                                     entry=g[a], exit=g[b], bench=np.nan)))
    return pd.concat(out, ignore_index=True)


# --------------------------------------------------------------------------- scoring
def cost_pct(t: pd.DataFrame, settings, size: float, slip: float) -> np.ndarray:
    cm = CostModel(settings.costs, slippage_pct=slip)
    q = np.maximum(1, np.floor(size / t["entry"].to_numpy())).astype(int)
    buy = np.where(t["side"] > 0, t["entry"], t["exit"])
    sell = np.where(t["side"] > 0, t["exit"], t["entry"])
    c = [cm.one_side(Side.BUY, Product.INTRADAY, b, n).total + cm.one_side(Side.SELL, Product.INTRADAY, s, n).total
         for b, s, n in zip(buy, sell, q)]
    return np.array(c) / (q * t["entry"].to_numpy())


def per_trade(t: pd.DataFrame, settings, size: float, slip: float) -> pd.DataFrame:
    t = t.assign(gross=(t["exit"] / t["entry"] - 1) * t["side"], cost=cost_pct(t, settings, size, slip))
    g = t.groupby("group").agg(variant=("variant", "first"), day=("day", "first"), gross=("gross", "mean"),
                               cost=("cost", "mean"), bench=("bench", "first"))
    g["net"] = g["gross"] - g["cost"]
    return g


def _pf(x):
    loss = -x[x < 0].sum()
    return float(x[x > 0].sum() / loss) if loss > 0 else float("inf")


def score(t: pd.DataFrame, settings, oos_start: str) -> pd.DataFrame:
    tables = {(s, p): per_trade(t, settings, s, p) for s in SIZES for p in SLIPS}
    rows = []
    for v in t["variant"].unique():
        r = dict(variant=v)
        for size in SIZES:
            a = tables[(size, SLIPS[0])]
            a = a[a["variant"] == v]
            b = tables[(size, SLIPS[1])]
            b = b[b["variant"] == v]
            ins, oos, oos2 = a[a["day"] < oos_start], a[a["day"] >= oos_start], b[b["day"] >= oos_start]
            k = "10k" if size < 50_000 else "1L"
            net_in, net_out = ins["net"].mean() * 100, oos["net"].mean() * 100
            pf, net10, pf10 = _pf(oos["net"]), oos2["net"].mean() * 100, _pf(oos2["net"])
            month = oos.groupby(oos["day"].str[:7])["net"].sum()
            top = month.max() / oos["net"].sum() if oos["net"].sum() > 0 else np.nan
            excess = (oos["gross"] - oos["bench"] - oos["cost"]).mean() * 100
            rules = [net_out >= 0.30, len(oos) >= 60, pf > 1.3, net_in > 0 and net_out >= 0.5 * net_in,
                     net10 >= 0.30 and pf10 > 1.3, top == top and top <= 0.40]
            if oos["bench"].notna().any():
                rules.append(excess > 0)
            r.update({f"trades_in": len(ins), "trades_out": len(oos), "gross_in": ins["gross"].mean() * 100,
                      "gross_out": oos["gross"].mean() * 100, f"cost_{k}": oos["cost"].mean() * 100,
                      f"net_in_{k}": net_in, f"net_out_{k}": net_out, f"pf_{k}": pf,
                      f"excess_{k}": excess, f"rules_{k}": [bool(x) for x in rules],
                      f"passes_{k}": all(bool(x) for x in rules)})
            r["win_out"] = (oos["gross"] > 0).mean() * 100
        rows.append(r)
    return pd.DataFrame(rows)


def render(s: pd.DataFrame, oos_start: str, span, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    mk = lambda rs: "".join("✓" if x else "✗" for x in rs)
    L = [f"# Sector leader and last-hour momentum, NSE 5-minute bars ({span[0]} to {span[1]})", "",
         f"{n_syms} stocks, tier A days, Angel One intraday charges plus 0.05% slippage a side. Out of sample: "
         f"{oos_start} on. % per trade; a market-signal day is one basket trade. 'vs avg stock' = gross minus "
         "the average tier A stock over the same minutes and direction, minus costs (edge 2 only).", "",
         "| variant | trades in / out | gross in | gross out | win % out | cost ₹10k | net out ₹10k | cost ₹1L "
         "| net in ₹1L | net out ₹1L | PF ₹1L | vs avg stock ₹1L | rules ₹10k | rules ₹1L | passes |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        ok = "**₹1L**" if r["passes_1L"] else ""
        ok = "**both**" if r["passes_10k"] and r["passes_1L"] else (ok or "no")
        L.append(f"| {r['variant']} | {r['trades_in']} / {r['trades_out']} | {f(r['gross_in'])} | {f(r['gross_out'])} | "
                 f"{f(r['win_out'], 1)} | {f(r['cost_10k'])} | {f(r['net_out_10k'])} | {f(r['cost_1L'])} | "
                 f"{f(r['net_in_1L'])} | {f(r['net_out_1L'])} | {f(r['pf_1L'])} | {f(r['excess_1L'])} | "
                 f"{mk(r['rules_10k'])} | {mk(r['rules_1L'])} | {ok} |")
    L += ["", "Rules: 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 out >= half of in · 5 rules 1 and 3 at "
          "10 bp · 6 no month > 40% of profit · 7 (edge 2) beats the average stock after costs. All out of sample."]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--universe", default="src/axon/data/universe.csv")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    sector = {i.symbol: i.sector for i in load_universe(Path(a.universe)) if i.sector}
    load = sqlite_loader(a.db)
    syms = load.symbols()
    prog = lambda k, n, sym: print(f"\rfeatures {k}/{n} {sym:<16}", end="", flush=True)
    f = features(load, syms, settings.tiers.tier_a_min, a.start, a.end, prog)
    print()
    days = sorted(f["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))]
    t = pd.concat([sector_trades(f, sector), lasthour_trades(f)], ignore_index=True)
    s = score(t, settings, oos_start)
    path = Path(a.out) / f"sector_lasthour_backtest_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(s, oos_start, (days[0], days[-1]), len(syms)), encoding="utf-8")
    print(f"Saved {path}")  # the report holds ₹, which a cp1252 console cannot print
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
