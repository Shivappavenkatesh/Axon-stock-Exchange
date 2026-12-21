"""Results days: when did each stock release its quarterly results, and how do the intraday
engines and the learner do on those days?

Source: NSE "Financial Results" downloads (Corporate Filings > Financial Results, equities, one
file a year), saved in data/results_filings/. Each row is one filing (standalone, consolidated,
quarterly, annual, revisions). One release = the earliest dissemination time for a stock's
period end; later rows for the same period (the other statement, corrections) are the same
news. When the dissemination time is blank, the exchange's received time is used.

Reaction day (the first session that can trade on the news):
  before 09:15 on a trading day   that day, from the open        "pre-open"
  09:15-15:29 on a trading day    that day, mid-session          "market hours"
  15:30 or later, or a holiday    the next trading day's open    "after close"

The live gate (axon/events.py) blocks new intraday entries on the results date and the trading
day after; here that is the release's trading date and the next one.

Coverage: NSE moved listed companies to "Integrated Filing (Financials)" in 2025, so this page
holds almost nothing after March 2025. Everything here stops at --end (default 2025-03-31).
Insurers (HDFC Life, SBI Life, ICICI Prudential Life, LIC) file in another format and are absent.

  python -m research.results_days [--end 2025-03-31] [--skip-learner]
"""

from __future__ import annotations

import argparse
import glob
import sqlite3
from datetime import date
from pathlib import Path
from typing import Dict, List, Sequence

import numpy as np
import pandas as pd

from axon.config import load_settings

# NSE company name (as on the results page, compared case-insensitively) -> symbol
NAMES: Dict[str, str] = {
    "ABB India Limited": "ABB-EQ", "Adani Enterprises Limited": "ADANIENT-EQ",
    "Adani Ports and Special Economic Zone Limited": "ADANIPORTS-EQ", "Ambuja Cements Limited": "AMBUJACEM-EQ",
    "Apollo Hospitals Enterprise Limited": "APOLLOHOSP-EQ", "Asian Paints Limited": "ASIANPAINT-EQ",
    "Axis Bank Limited": "AXISBANK-EQ", "Bajaj Auto Limited": "BAJAJ-AUTO-EQ", "Bajaj Finserv Limited": "BAJAJFINSV-EQ",
    "Bajaj Finance Limited": "BAJFINANCE-EQ", "Bank of Baroda": "BANKBARODA-EQ", "Bharat Electronics Limited": "BEL-EQ",
    "Bharti Airtel Limited": "BHARTIARTL-EQ", "Bharat Petroleum Corporation Limited": "BPCL-EQ",
    "Britannia Industries Limited": "BRITANNIA-EQ", "Canara Bank": "CANBK-EQ", "Cipla Limited": "CIPLA-EQ",
    "Coal India Limited": "COALINDIA-EQ", "Divi's Laboratories Limited": "DIVISLAB-EQ", "DLF Limited": "DLF-EQ",
    "Avenue Supermarts Limited": "DMART-EQ", "Dr. Reddy's Laboratories Limited": "DRREDDY-EQ",
    "Eicher Motors Limited": "EICHERMOT-EQ", "Eternal Limited": "ETERNAL-EQ", "Zomato Limited": "ETERNAL-EQ",
    "Grasim Industries Limited": "GRASIM-EQ", "Hindustan Aeronautics Limited": "HAL-EQ",
    "HCL Technologies Limited": "HCLTECH-EQ", "HDFC Bank Limited": "HDFCBANK-EQ", "Hero MotoCorp Limited": "HEROMOTOCO-EQ",
    "Hindalco Industries Limited": "HINDALCO-EQ", "Hindustan Unilever Limited": "HINDUNILVR-EQ",
    "ICICI Bank Limited": "ICICIBANK-EQ", "IDFC First Bank Limited": "IDFCFIRSTB-EQ",
    "InterGlobe Aviation Limited": "INDIGO-EQ", "IndusInd Bank Limited": "INDUSINDBK-EQ", "Infosys Limited": "INFY-EQ",
    "Indian Oil Corporation Limited": "IOC-EQ", "Indian Railway Catering And Tourism Corporation Limited": "IRCTC-EQ",
    "ITC Limited": "ITC-EQ", "Jio Financial Services Limited": "JIOFIN-EQ", "JSW Steel Limited": "JSWSTEEL-EQ",
    "Kotak Mahindra Bank Limited": "KOTAKBANK-EQ", "Larsen & Toubro Limited": "LT-EQ",
    "Mahindra & Mahindra Limited": "M&M-EQ", "Maruti Suzuki India Limited": "MARUTI-EQ", "Nestle India Limited": "NESTLEIND-EQ",
    "NTPC Limited": "NTPC-EQ", "Oil & Natural Gas Corporation Limited": "ONGC-EQ",
    "Power Finance Corporation Limited": "PFC-EQ", "Pidilite Industries Limited": "PIDILITIND-EQ",
    "Power Grid Corporation of India Limited": "POWERGRID-EQ", "REC Limited": "RECLTD-EQ",
    "Reliance Industries Limited": "RELIANCE-EQ", "State Bank of India": "SBIN-EQ", "Shree Cement Limited": "SHREECEM-EQ",
    "Siemens Limited": "SIEMENS-EQ", "Sun Pharmaceutical Industries Limited": "SUNPHARMA-EQ",
    "Suzlon Energy Limited": "SUZLON-EQ", "Tata Consumer Products Limited": "TATACONSUM-EQ",
    "Tata Power Company Limited": "TATAPOWER-EQ", "Tata Steel Limited": "TATASTEEL-EQ",
    "Tata Consultancy Services Limited": "TCS-EQ", "Tech Mahindra Limited": "TECHM-EQ", "Titan Company Limited": "TITAN-EQ",
    "Trent Limited": "TRENT-EQ", "TVS Motor Company Limited": "TVSMOTOR-EQ", "UltraTech Cement Limited": "ULTRACEMCO-EQ",
    "Wipro Limited": "WIPRO-EQ",
}
NOT_ON_PAGE = ("HDFCLIFE-EQ", "ICICILIFE-EQ", "LICI-EQ", "SBILIFE-EQ")  # insurers: another filing format
GROUPS = ("reaction day", "gated, not reaction", "other days")


# --------------------------------------------------------------------------- releases
def _ts(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.astype("string").str.strip(), format="%d-%b-%Y %H:%M:%S", errors="coerce")


def load_filings(folder: str | Path) -> pd.DataFrame:
    """Every filing row of the mapped stocks: symbol, period_end, released (IST, naive)."""
    frames = [pd.read_csv(f, encoding="utf-8-sig", dtype=str) for f in sorted(glob.glob(str(Path(folder) / "*.csv")))]
    if not frames:
        raise FileNotFoundError(f"no CSV files in {folder}")
    d = pd.concat(frames, ignore_index=True).drop_duplicates()
    lookup = {k.lower(): v for k, v in NAMES.items()}
    d["symbol"] = d["COMPANY NAME"].str.strip().str.lower().map(lookup)
    d = d.dropna(subset=["symbol"])
    released = _ts(d["Exchange Dissemination Time"]).fillna(_ts(d["Exchange Received Time"]))
    return pd.DataFrame({"symbol": d["symbol"], "period_end": pd.to_datetime(d["PERIOD ENDED"], format="%d-%b-%Y",
                                                                                errors="coerce"),
                         "released": released}).dropna().reset_index(drop=True)


def load_integrated(folder: str | Path) -> pd.DataFrame:
    """NSE 'Integrated Filing (Financials)' downloads (results from the March 2025 quarter on):
    they carry the symbol, so no name map is needed. Original submissions only."""
    files = sorted(glob.glob(str(Path(folder) / "*.csv")))
    if not files:
        return pd.DataFrame(columns=["symbol", "period_end", "released"])
    d = pd.concat([pd.read_csv(f, encoding="utf-8-sig", dtype=str) for f in files], ignore_index=True)
    d.columns = [c.strip() for c in d.columns]
    d = d[d["TYPE OF SUBMISSION"].str.strip() == "Original"]
    released = _ts(d["EXCHANGE DISSEMINATION TIME"]).fillna(_ts(d["BROADCAST DATE/TIME"]))
    return pd.DataFrame({"symbol": d["SYMBOL"].str.strip() + "-EQ",
                         "period_end": pd.to_datetime(d["QUARTER END DATE"].str.strip(), format="%d-%b-%Y",
                                                      errors="coerce"),
                         "released": released}).dropna().reset_index(drop=True)


def load_all(filings: str | Path = "data/results_filings", integrated: str | Path = "data/integrated_filings",
             symbols: Sequence[str] = ()) -> pd.DataFrame:
    """Both sources together; the integrated file is limited to `symbols` when given."""
    i = load_integrated(integrated)
    if symbols:
        i = i[i["symbol"].isin(set(symbols))]
    return pd.concat([load_filings(filings), i], ignore_index=True)


def releases(filings: pd.DataFrame, trading_days: Sequence[str]) -> pd.DataFrame:
    """One row per stock and period end: the first release, its timing, its trading date and reaction day."""
    r = filings.sort_values("released").drop_duplicates(["symbol", "period_end"], keep="first").copy()
    r["lag_days"] = (r["released"] - r["period_end"]).dt.days
    days = np.array(sorted(trading_days))
    cal = set(days)
    d_str = r["released"].dt.strftime("%Y-%m-%d")
    mins = r["released"].dt.hour * 60 + r["released"].dt.minute
    on_day = d_str.isin(cal)
    r["timing"] = np.where(~on_day | (mins >= 930), "after close", np.where(mins < 555, "pre-open", "market hours"))
    # trading date: the release day if it trades, else the next session; reaction: same, or next after the close
    i_on = np.searchsorted(days, d_str.to_numpy(), side="left")       # first trading day >= release date
    i_after = np.searchsorted(days, d_str.to_numpy(), side="right")   # first trading day > release date
    n = len(days)
    pick = lambda idx: np.where(idx < n, days[np.minimum(idx, n - 1)], "")
    r["trade_date"] = pick(i_on)
    r["reaction_day"] = np.where(r["timing"] == "after close", pick(np.where(on_day, i_after, i_on)), pick(i_on))
    r["next_day"] = pick(i_on + 1)
    r = r[r["reaction_day"] != ""]
    return r.sort_values(["symbol", "released"]).reset_index(drop=True)


def tag(trades: pd.DataFrame, rel: pd.DataFrame) -> pd.Series:
    """reaction day / gated, not reaction (the live gate's other day) / other days."""
    react = set(zip(rel["symbol"], rel["reaction_day"]))
    gated = react | set(zip(rel["symbol"], rel["trade_date"])) | set(zip(rel["symbol"], rel["next_day"]))
    keys = list(zip(trades["symbol"], trades["day"]))
    return pd.Series([GROUPS[0] if k in react else GROUPS[1] if k in gated else GROUPS[2] for k in keys],
                     index=trades.index)


def trading_days_from(history_db: str | Path) -> List[str]:
    c = sqlite3.connect(str(history_db))
    try:
        return [r[0] for r in c.execute("SELECT DISTINCT day FROM prices ORDER BY day")]
    finally:
        c.close()


# --------------------------------------------------------------------------- tables
def market_reaction(history_db: str | Path, rel: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    """Absolute gap and open-to-close move, in %, on reaction days against other days, by timing."""
    c = sqlite3.connect(str(history_db))
    syms = sorted(rel["symbol"].unique())
    q = f"SELECT symbol, day, open, close FROM prices WHERE symbol IN ({','.join('?' * len(syms))}) ORDER BY symbol, day"
    p = pd.read_sql_query(q, c, params=syms)
    c.close()
    p["prev"] = p.groupby("symbol")["close"].shift(1)
    p = p[(p["day"] >= start) & (p["day"] <= end)].dropna()
    p["gap"] = (p["open"] / p["prev"] - 1).abs() * 100
    p["oc"] = (p["close"] / p["open"] - 1).abs() * 100
    timing = {(s, d): t for s, d, t in rel[["symbol", "reaction_day", "timing"]].itertuples(index=False)}
    p["group"] = [timing.get(k, "no results") for k in zip(p["symbol"], p["day"])]
    out = p.groupby("group").agg(days=("gap", "size"), abs_gap=("gap", "mean"), abs_open_close=("oc", "mean"),
                                 big_move=("oc", lambda x: (x > 3).mean() * 100))
    return out.reindex(["no results", "pre-open", "market hours", "after close"]).dropna(how="all")


def _pf(x: pd.Series) -> float:
    loss = -x[x < 0].sum()
    return float(x[x > 0].sum() / loss) if loss > 0 else float("inf")


def by_group(t: pd.DataFrame, engine_col: str = "engine") -> pd.DataFrame:
    rows = []
    for eng, g in t.groupby(engine_col, sort=False):
        for grp in GROUPS:
            x = g[g["group"] == grp]
            if len(x):
                rows.append(dict(engine=eng, group=grp, trades=len(x), gross=x["gross_pct"].mean(),
                                 net=x["net_pct"].mean(), win=(x["net_pct"] > 0).mean() * 100,
                                 spread=x["gross_pct"].std(), pf=_pf(x["net_pct"])))
        keep = g[g["group"] == GROUPS[2]]
        rows.append(dict(engine=eng, group="all trades", trades=len(g), gross=g["gross_pct"].mean(),
                         net=g["net_pct"].mean(), win=(g["net_pct"] > 0).mean() * 100, spread=g["gross_pct"].std(),
                         pf=_pf(g["net_pct"])))
        rows.append(dict(engine=eng, group="with the gate", trades=len(keep), gross=keep["gross_pct"].mean(),
                         net=keep["net_pct"].mean(), win=(keep["net_pct"] > 0).mean() * 100,
                         spread=keep["gross_pct"].std(), pf=_pf(keep["net_pct"])))
    return pd.DataFrame(rows)


def render(rel: pd.DataFrame, unmatched: List[str], mr: pd.DataFrame, eng: pd.DataFrame, start: str, end: str,
           n_files: int) -> str:
    f = lambda x, d=2: "-" if x != x else ("inf" if x == float("inf") else f"{x:+.{d}f}")
    L = [f"# Results days: releases and engine performance ({start} to {end})", "",
         f"{n_files} NSE Financial Results files; {len(rel):,} releases for {rel['symbol'].nunique()} stocks. "
         f"Not on that page: {', '.join(unmatched) or 'none'}.", "",
         "## When results come out", "", "| timing | releases | share |", "|---|---|---|"]
    for k, v in rel["timing"].value_counts().items():
        L.append(f"| {k} | {v} | {v / len(rel) * 100:.0f}% |")
    L += ["", "## How the stock moves on its reaction day (daily bars, %)", "",
          "| day | stock-days | abs gap | abs open-to-close | open-to-close > 3% (% of days) |", "|---|---|---|---|---|"]
    for k, r in mr.iterrows():
        L.append(f"| {k} | {r['days']:,.0f} | {r['abs_gap']:.2f} | {r['abs_open_close']:.2f} | {r['big_move']:.1f} |")
    L += ["", "## Engine trades by day type (net after Angel One charges and 0.05% slippage a side)", "",
          "Reaction day: the first session after the release. Gated, not reaction: the other day the live gate "
          "blocks (results date or the day after). With the gate: only trades on other days.", "",
          "| engine | group | trades | gross % | net % | win % | spread (sd of gross %) | PF |", "|---|---|---|---|---|---|---|---|"]
    for r in eng.itertuples():
        L.append(f"| {r.engine} | {r.group} | {r.trades:,} | {f(r.gross)} | {f(r.net)} | {r.win:.1f} | {r.spread:.2f} | {f(r.pf)} |")
    return "\n".join(L)


# --------------------------------------------------------------------------- engines
def scorecard_trades(db, history, settings, start, end, prog) -> pd.DataFrame:
    from research import intraday_scorecard as sc
    load = sc.sqlite_loader(db)
    t = sc.run(load, load.symbols(), sc.nifty_regime(history), settings.tiers.tier_a_min, start, end, prog)
    print()
    return sc.cost_trades(t, settings, 0.05)


def learner_trades(db, history, universe, settings, start, end, prog) -> pd.DataFrame:
    from axon.universe import load_universe
    from research import learner_backtest as lb
    from research.intraday_scorecard import nifty_regime, sqlite_loader
    sectors = {i.symbol: i.sector for i in load_universe(Path(universe)) if i.sector}
    load = sqlite_loader(db)
    rows = lb.build_rows(load, load.symbols(), settings.tiers.tier_a_min, sectors, nifty_regime(history), start, end, prog)
    print()
    out = []
    for name, label in lb.LABELS.items():
        pred = lb.walk_forward(rows, label, progress=prog)
        print()
        t = lb.cost_trades(lb.select(rows, pred, label), settings, 0.05, 100_000.0)
        out.append(t.assign(engine=f"Learner ({name}, Rs 1 lakh)"))
    return pd.concat(out, ignore_index=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--filings", default="data/results_filings")
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--universe", default="src/axon/data/universe.csv")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--end", default="2025-03-31")
    ap.add_argument("--skip-learner", action="store_true")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    settings = load_settings()
    filings = load_filings(a.filings)
    rel = releases(filings, trading_days_from(a.history))
    Path("data").mkdir(exist_ok=True)
    rel.to_csv("data/results_history.csv", index=False)
    from axon.universe import load_universe
    universe = [i.symbol for i in load_universe(Path(a.universe))]
    unmatched = [s for s in universe if s not in set(rel["symbol"])]
    rel_w = rel[(rel["reaction_day"] >= a.start) & (rel["reaction_day"] <= a.end)]
    prog = lambda stage, k, n, s: print(f"\r{stage} {k}/{n} {s:<16}", end="", flush=True)
    t = scorecard_trades(a.db, a.history, settings, a.start, a.end, prog)
    if not a.skip_learner:
        t = pd.concat([t, learner_trades(a.db, a.history, a.universe, settings, "2020-01-01", a.end, prog)],
                      ignore_index=True)
    t = t[(t["day"] >= a.start) & (t["day"] <= a.end)]
    t["group"] = tag(t, rel)
    t.to_csv(Path(a.out) / f"results_days_trades_{date.today():%Y-%m-%d}.csv", index=False)
    text = render(rel_w, unmatched, market_reaction(a.history, rel_w, a.start, a.end), by_group(t), a.start, a.end,
                  len(glob.glob(str(Path(a.filings) / "*.csv"))))
    path = Path(a.out) / f"results_days_{date.today():%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
