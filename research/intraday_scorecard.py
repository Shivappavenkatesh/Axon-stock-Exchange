"""Intraday scorecard: the four engines of the 30 Nov 2026 intraday scope, on owned NSE data.

Engines (the scope's rules, 5-minute bars, every fill at a bar price, stop assumed hit before
a target inside one bar, everything out at the 14:45 bar's open):

  ORB long (top 1)      the day's highest relative-volume stock (first-bar volume >= 2x its
                        14-day average) with a green 09:15 bar; buy when price trades above
                        that bar's high before 13:00; stop at its low; no target
  ORB long (all)        the same rule on every qualifying stock, not only the top one
  ORB short (Bear days) the mirror, on days whose previous Nifty close was a Bear day
                        (below its 200-day average and 10% under its peak)
  VWAP momentum         three closes above VWAP, signal 09:30-13:00, buy the next open;
                        stop 1.5 ATR, target 2 ATR
  VWAP reversion        a close 1.5 ATR below VWAP, 09:45-13:30, on wide-range days (the
                        market's median first-bar range above its 20-day median); buy the
                        next open; stop 1 ATR lower, target the signal bar's VWAP

Every signal is taken (no alphabetical cap). Tier A days only (20-day median traded value
>= the tier A floor), as the live candidate list. ₹10,000 a trade; Angel One charges from
axon.costs with 0.05% slippage a side, and again at 0.10%.

The scope's pass rules, all on the last 40% of days (never used to choose settings):
  1 avg net >= 0.30% a trade   2 >= 60 trades   3 profit factor > 1.3
  4 out-of-sample >= half of in-sample   5 rules 1 and 3 still hold at 0.10% slippage
  6 no month gives more than 40% of the profit

Not modelled: India VIX (no history stored; the scope's "high-VIX days" filter for reversion
is replaced by the harness's wide-range-day filter); survivorship (today's 72 stocks).
Memory: one stock is loaded at a time (the machine has little free RAM and disk).

  python -m research.intraday_scorecard [--start 2020-03-01] [--end YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

from axon.config import Settings, load_settings
from axon.costs import CostModel
from axon.models import Product, Side

OPEN, EXIT, ORB_LAST, MOM_FROM, MOM_TO, REV_FROM, REV_TO = 555, 885, 780, 570, 780, 585, 810
MIN_BARS = 70
NOTIONAL = 10_000.0
OOS_FRAC = 0.4
SLIPS = (0.05, 0.10)
ENGINES = ("ORB long (top 1)", "ORB long (all)", "ORB short (Bear days)", "VWAP momentum", "VWAP reversion")


# --------------------------------------------------------------------------- data
def sqlite_loader(path: str | Path) -> Callable[[str], pd.DataFrame]:
    conn = sqlite3.connect(str(path))

    def load(symbol: str) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT day, minute, open, high, low, close, volume FROM bars WHERE symbol=? ORDER BY day, minute",
            conn, params=(symbol,))
    load.symbols = lambda: [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM bars ORDER BY symbol")]
    return load


def nifty_regime(history_db: str | Path) -> Dict[str, str]:
    """day -> the PREVIOUS day's Nifty label (Bull / Sideways / Bear / Unknown)."""
    conn = sqlite3.connect(str(history_db))
    d = pd.read_sql_query("SELECT day, close FROM prices WHERE symbol='NIFTY 50' ORDER BY day", conn)
    conn.close()
    return regime_labels(d.set_index("day")["close"])


def regime_labels(close: pd.Series) -> Dict[str, str]:
    ma = close.rolling(200, min_periods=120).mean()
    lab = pd.Series("Sideways", index=close.index)
    lab[close > ma * 1.03] = "Bull"
    lab[(close < ma) & (close < close.cummax() * 0.90)] = "Bear"
    lab[ma.isna()] = "Unknown"
    return lab.shift(1).fillna("Unknown").to_dict()


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Clean one stock's bars and add VWAP and the 14-bar ATR (rolling across days)."""
    df = df[(df["minute"] >= OPEN) & (df["minute"] <= 925)].copy()
    g = df.groupby("day", sort=False)
    ok = (g["minute"].transform("min") == OPEN) & (g["minute"].transform("size") >= MIN_BARS)
    df = df[ok].reset_index(drop=True)
    if df.empty:
        return df
    tp = (df["high"] + df["low"] + df["close"]) / 3
    pv = (tp * df["volume"]).groupby(df["day"]).cumsum()
    v = df["volume"].groupby(df["day"]).cumsum()
    df["vwap"] = (pv / v.replace(0, np.nan)).fillna(df["close"])
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    df["atr"] = tr.rolling(14, min_periods=5).mean()
    return df


def day_table(df: pd.DataFrame, tier_min: float) -> pd.DataFrame:
    """One row per day: the 09:15 bar, relative volume, traded value, tier A flag (prior 20 days)."""
    fb = df[df["minute"] == OPEN][["day", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
    fb["rvol"] = fb["volume"] / fb["volume"].shift(1).rolling(14, min_periods=10).mean()
    val = (df["volume"] * (df["open"] + df["high"] + df["low"] + df["close"]) / 4).groupby(df["day"]).sum()
    adtv = val.shift(1).rolling(20, min_periods=20).median()
    fb["tier_a"] = fb["day"].map(adtv).fillna(0).to_numpy() >= tier_min
    fb["range"] = (fb["high"] - fb["low"]) / fb["open"]
    return fb


# --------------------------------------------------------------------------- trade simulation
def _exit(o, h, l, c, m, s: int, side: int, stop: float, target: Optional[float]):
    """First of: 14:45 (exit at that bar's open), stop, target, from bar s on. Ties go in that order."""
    n = len(o)
    if s >= n:
        return c[-1], "eod"
    t_ = np.nonzero(m[s:] >= EXIT)[0]
    st = np.nonzero((l[s:] <= stop) if side > 0 else (h[s:] >= stop))[0]
    tg = np.nonzero((h[s:] >= target) if side > 0 else (l[s:] <= target))[0] if target is not None else []
    big = n
    ti, si, gi = (t_[0] if len(t_) else big), (st[0] if len(st) else big), (tg[0] if len(tg) else big)
    k = min(ti, si, gi)
    if k == big:
        return c[-1], "eod"
    j = s + k
    if k == ti:
        return o[j], "time"
    if k == si:
        return (min(stop, o[j]) if side > 0 else max(stop, o[j])), "stop"
    return (max(target, o[j]) if side > 0 else min(target, o[j])), "target"


def orb_trade(day: pd.DataFrame, side: int) -> Optional[tuple]:
    o, h, l, c, m = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute"))
    level, stop = (h[0], l[0]) if side > 0 else (l[0], h[0])
    for i in range(1, len(o)):
        if m[i] >= ORB_LAST:
            return None
        if (h[i] >= level) if side > 0 else (l[i] <= level):
            entry = max(level, o[i]) if side > 0 else min(level, o[i])
            if (l[i] <= stop) if side > 0 else (h[i] >= stop):
                return entry, stop, "stop"
            px, why = _exit(o, h, l, c, m, i + 1, side, stop, None)
            return entry, px, why
    return None


def vwap_trades(day: pd.DataFrame, choppy: bool) -> List[tuple]:
    out = []
    o, h, l, c, m, vw, atr = (day[k].to_numpy() for k in ("open", "high", "low", "close", "minute", "vwap", "atr"))
    above = c > vw
    streak = above & np.r_[False, above[:-1]] & np.r_[False, False, above[:-2]]
    mom = np.nonzero(streak & (m >= MOM_FROM) & (m < MOM_TO) & ~np.isnan(atr))[0]
    if len(mom) and mom[0] + 1 < len(o):
        j = mom[0]
        e = o[j + 1]
        px, why = _exit(o, h, l, c, m, j + 1, 1, e - 1.5 * atr[j], e + 2 * atr[j])
        out.append(("VWAP momentum", e, px, why))
    if choppy:
        rev = np.nonzero((c < vw - 1.5 * atr) & (m >= REV_FROM) & (m < REV_TO))[0]
        if len(rev) and rev[0] + 1 < len(o):
            j = rev[0]
            e = o[j + 1]
            px, why = _exit(o, h, l, c, m, j + 1, 1, e - atr[j], vw[j])
            out.append(("VWAP reversion", e, px, why))
    return out


# --------------------------------------------------------------------------- run
def run(load: Callable[[str], pd.DataFrame], symbols: Iterable[str], regime: Optional[Dict[str, str]],
        tier_min: float, start: str = "", end: str = "", progress=None) -> pd.DataFrame:
    symbols = list(symbols)
    # pass 1: day tables (small) for the cross-section
    tables = []
    for k, sym in enumerate(symbols):
        fb = day_table(prepare(load(sym)), tier_min)
        fb["symbol"] = sym
        tables.append(fb)
        if progress:
            progress("days", k + 1, len(symbols), sym)
    fb = pd.concat(tables, ignore_index=True)
    if start:
        fb = fb[fb["day"] >= start]
    if end:
        fb = fb[fb["day"] <= end]
    wide = fb.groupby("day")["range"].median()
    choppy = set(wide[wide > wide.rolling(20, min_periods=10).median()].index)
    live = fb[fb["tier_a"]]
    inplay = live[live["rvol"] >= 2.0]
    longs = inplay[inplay["close"] > inplay["open"]]
    shorts = inplay[inplay["close"] < inplay["open"]]
    if regime is not None:
        shorts = shorts[shorts["day"].map(lambda d: regime.get(d, "Unknown")) == "Bear"]
    top1 = set(map(tuple, longs.sort_values("rvol", ascending=False).drop_duplicates("day")[["symbol", "day"]].values))
    want: Dict[str, Dict[str, list]] = {}
    for eng, frame in (("ORB long (all)", longs), ("ORB short (Bear days)", shorts)):
        for sym, d in frame[["symbol", "day"]].itertuples(index=False):
            want.setdefault(sym, {}).setdefault(d, []).append(eng)
    tier_days = {s: set(g["day"]) for s, g in live.groupby("symbol")}

    # pass 2: one stock at a time
    rows = []
    for k, sym in enumerate(symbols):
        df = prepare(load(sym))
        days_ok = tier_days.get(sym, set())
        for d, day in df.groupby("day", sort=True):
            if d not in days_ok:
                continue
            day = day.reset_index(drop=True)
            for eng in want.get(sym, {}).get(d, []):
                side = 1 if "long" in eng else -1
                t = orb_trade(day, side)
                if t:
                    rows.append((eng, sym, d, side, *t))
                    if side > 0 and (sym, d) in top1:
                        rows.append(("ORB long (top 1)", sym, d, side, *t))
            for eng, e, px, why in vwap_trades(day, d in choppy):
                rows.append((eng, sym, d, 1, e, px, why))
        if progress:
            progress("trades", k + 1, len(symbols), sym)
    return pd.DataFrame(rows, columns=["engine", "symbol", "day", "side", "entry", "exit", "reason"])


def cost_trades(t: pd.DataFrame, settings: Settings, slip_pct: float) -> pd.DataFrame:
    t = t.copy()
    cm = CostModel(settings.costs, slippage_pct=slip_pct)
    qty = np.maximum(1, np.floor(NOTIONAL / t["entry"])).astype(int)
    buy = np.where(t["side"] > 0, t["entry"], t["exit"])
    sell = np.where(t["side"] > 0, t["exit"], t["entry"])
    t["qty"] = qty
    t["gross"] = qty * (sell - buy)
    t["cost"] = [cm.one_side(Side.BUY, Product.INTRADAY, b, q).total + cm.one_side(Side.SELL, Product.INTRADAY, s, q).total
                 for b, s, q in zip(buy, sell, qty)]
    t["net"] = t["gross"] - t["cost"]
    pos = qty * t["entry"]
    t["gross_pct"], t["cost_pct"], t["net_pct"] = (t[k] / pos * 100 for k in ("gross", "cost", "net"))
    return t


def _pf(net: pd.Series) -> float:
    loss = -net[net < 0].sum()
    return float(net[net > 0].sum() / loss) if loss > 0 else float("inf")


def score(trades: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    days = sorted(trades["day"].unique())
    oos_start = days[int(len(days) * (1 - OOS_FRAC))] if days else ""
    lo, hi = (cost_trades(trades, settings, s) for s in SLIPS)
    rows = []
    for eng in ENGINES:
        a, b = lo[lo["engine"] == eng], hi[hi["engine"] == eng]
        ins, oos, oos2 = a[a["day"] < oos_start], a[a["day"] >= oos_start], b[b["day"] >= oos_start]
        r = dict(engine=eng, trades_in=len(ins), trades_out=len(oos),
                 gross_out=oos["gross_pct"].mean(), cost_out=oos["cost_pct"].mean(),
                 net_in=ins["net_pct"].mean(), net_out=oos["net_pct"].mean(),
                 win_out=(oos["net"] > 0).mean() * 100 if len(oos) else np.nan,
                 pf_out=_pf(oos["net"]), net_out_10bp=oos2["net_pct"].mean(), pf_out_10bp=_pf(oos2["net"]),
                 rupees_out=oos["net"].sum())
        month = oos.groupby(oos["day"].str[:7])["net"].sum()
        top_share = (month.max() / oos["net"].sum()) if len(oos) and oos["net"].sum() > 0 else np.nan
        r["rules"] = [
            bool(r["net_out"] >= 0.30),
            bool(r["trades_out"] >= 60),
            bool(r["pf_out"] > 1.3),
            bool(r["net_in"] > 0 and r["net_out"] >= 0.5 * r["net_in"]),
            bool(r["net_out_10bp"] >= 0.30 and r["pf_out_10bp"] > 1.3),
            bool(top_share == top_share and top_share <= 0.40),
        ]
        r["passes"] = all(r["rules"])
        rows.append(r)
    s = pd.DataFrame(rows)
    s.attrs["oos_start"] = oos_start
    s.attrs["span"] = (days[0], days[-1]) if days else ("", "")
    return s


def by_year(trades: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    t = cost_trades(trades, settings, SLIPS[0])
    return t.pivot_table(index="engine", columns=t["day"].str[:4], values="net_pct", aggfunc="mean").reindex(ENGINES)


def render(s: pd.DataFrame, yr: pd.DataFrame, n_syms: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    a, b = s.attrs["span"]
    L = [f"# Intraday scorecard: the scope's engines on NSE 5-minute bars ({a} to {b})", "",
         f"{n_syms} stocks, tier A days only, every signal taken, ₹{NOTIONAL:,.0f} a trade, Angel One charges "
         f"(axon.costs) plus 0.05% slippage a side. Out of sample: {s.attrs['oos_start']} on (the last 40% of days).",
         "", "| engine | trades in / out | gross % (out) | cost % (out) | net % in | net % out | win % out "
         "| PF out | net % out @10bp | ₹ out | rules 1-6 | passes |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s.to_dict("records"):
        marks = "".join("✓" if x else "✗" for x in r["rules"])
        L.append(f"| {r['engine']} | {r['trades_in']} / {r['trades_out']} | {f(r['gross_out'])} | {f(r['cost_out'])} | "
                 f"{f(r['net_in'])} | {f(r['net_out'])} | {f(r['win_out'], 1)} | {f(r['pf_out'])} | "
                 f"{f(r['net_out_10bp'])} | {r['rupees_out']:,.0f} | {marks} | {'**yes**' if r['passes'] else 'no'} |")
    L += ["", "Rules: 1 net >= +0.30% · 2 >= 60 trades · 3 PF > 1.3 · 4 out >= half of in · "
          "5 rules 1 and 3 at 10 bp · 6 no month > 40% of profit (all out of sample).", "",
          "## Net % per trade by year (0.05% slippage)", "",
          "| engine | " + " | ".join(yr.columns) + " |", "|---|" + "---|" * len(yr.columns)]
    for eng, row in yr.iterrows():
        L.append(f"| {eng} | " + " | ".join(f(x) for x in row) + " |")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    load = sqlite_loader(a.db)
    syms = load.symbols()
    prog = lambda stage, k, n, sym: print(f"\r{stage} {k}/{n} {sym:<16}", end="", flush=True)
    trades = run(load, syms, nifty_regime(a.history), settings.tiers.tier_a_min, a.start, a.end, prog)
    print()
    s = score(trades, settings)
    text = render(s, by_year(trades, settings), len(syms))
    path = Path(a.out) / f"intraday_scorecard_{date.today():%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path}")  # the report holds ₹, which a cp1252 console cannot print
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
