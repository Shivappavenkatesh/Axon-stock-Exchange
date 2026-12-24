"""Market-moving decisions and market shocks: do they move the market, do Axon's intraday
engines do worse on those days, and would a market-shock guard help?

Inputs
  data/market_events_history.csv   RBI, Budget, election counting, US Fed, US CPI (2018-2026),
                                   each row with its source (read 23 Dec 2026)
  monthly F&O expiry               computed by rule: last Thursday of the month to Aug 2025, last
                                   Tuesday from Sep 2025, moved back to the previous trading day
                                   on a holiday
  NIFTY 50 daily                   data/history.sqlite3 (to 2026-11-20)
  India VIX daily                  NSE's historical VIX (nseindia.com), cached in data/india_vix.csv
  engine trades                    reports/results_days_trades_2026-12-03.csv: every simulated
                                   intraday trade of the ORB, VWAP and learner engines,
                                   2020-03 to 2025-03, with gross and after-cost results.
                                   VIX was not modelled there, so the VIX rules can be tested here.

Rules fixed before running
  Reaction day: "during" events react that trading day (the next one if it was a holiday);
  "after" events (US Fed, US CPI: after the Indian close) react the next trading day.
  A day-level move counts as bigger if its average absolute Nifty move is >= 1.3x other days.
  A gate is supported only if the engines' average GROSS result per trade on those days is
  below other days with a 95% confidence interval (bootstrap over days) that excludes zero.
  Gross, not net: every engine loses after costs, so skipping any trade "saves" money; the
  question is whether those days are worse, not whether fewer trades cost less.
  Shock guard signals are known by 09:15 on the day (opening gap, VIX at the open, yesterday's
  VIX jump). Many variants are tried: treat a lone pass with caution (multiple testing).

  python -m research.market_events [--refresh-vix]
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

EVENTS = Path("data/market_events_history.csv")
VIX = Path("data/india_vix.csv")
HISTORY = Path("data/history.sqlite3")
TRADES = Path("reports/results_days_trades_2026-12-03.csv")
KINDS = ["rbi", "budget", "election_national", "election_state", "fed", "us_cpi", "expiry"]
LABEL = {"rbi": "RBI policy decision", "budget": "Union Budget", "election_national": "Lok Sabha counting",
         "election_state": "State election counting", "fed": "US Fed decision (next day)",
         "us_cpi": "US CPI release (next day)", "expiry": "Monthly F&O expiry"}


# ------------------------------------------------------------------------------------ data
def nifty(path: Path = HISTORY) -> pd.DataFrame:
    con = sqlite3.connect(str(path))
    d = pd.read_sql_query("SELECT day, open, high, low, close FROM prices WHERE symbol='NIFTY 50' ORDER BY day", con)
    con.close()
    d["prev"] = d["close"].shift(1)
    d["ret"] = (d["close"] / d["prev"] - 1) * 100
    d["gap"] = (d["open"] / d["prev"] - 1) * 100
    d["range"] = (d["high"] - d["low"]) / d["prev"] * 100
    return d.dropna(subset=["prev"]).set_index("day")


def fetch_vix(path: Path = VIX, start: date = date(2017, 12, 1), end: Optional[date] = None,
              client=None, pause: float = 1.0) -> pd.DataFrame:
    """India VIX daily from NSE, 60 days per request (NSE returns about 70 rows at most)."""
    from axon.nse_feeds import NseClient

    client = client or NseClient()
    end = end or date.today()
    rows: List[dict] = []
    a = start
    while a <= end:
        b = min(a + timedelta(days=59), end)
        r = client.get("/api/historicalOR/vixhistory", **{"from": f"{a:%d-%m-%Y}", "to": f"{b:%d-%m-%Y}"})
        for x in (r or {}).get("data", []):
            rows.append({"day": datetime.strptime(x["EOD_TIMESTAMP"], "%d-%b-%Y").date().isoformat(),
                         "open": x["EOD_OPEN_INDEX_VAL"], "high": x["EOD_HIGH_INDEX_VAL"],
                         "low": x["EOD_LOW_INDEX_VAL"], "close": x["EOD_CLOSE_INDEX_VAL"]})
        a = b + timedelta(days=1)
        time.sleep(pause)
    d = pd.DataFrame(rows).drop_duplicates("day").sort_values("day")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(f"# India VIX daily, from NSE historical VIX (nseindia.com), fetched {date.today()}\n")
        d.to_csv(f, index=False)
    return d


def load_vix(path: Path = VIX) -> pd.DataFrame:
    return pd.read_csv(path, comment="#").set_index("day")


def expiry_days(days: Sequence[str]) -> List[str]:
    """Monthly NIFTY F&O expiry: last Thursday (to Aug 2025) / last Tuesday (from Sep 2025),
    moved back to the previous trading day when it is a holiday."""
    have = set(days)
    out = []
    first = date.fromisoformat(days[0])
    last = date.fromisoformat(days[-1])
    y, m = first.year, first.month
    while (y, m) <= (last.year, last.month):
        wd = 3 if (y, m) < (2025, 9) else 1  # Thursday / Tuesday
        d = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
        while d.weekday() != wd:
            d -= timedelta(days=1)
        while d.isoformat() not in have and d > first:
            d -= timedelta(days=1)
        if d.isoformat() in have:
            out.append(d.isoformat())
        y, m = y + (m == 12), m % 12 + 1
    return out


def reaction_days(events: pd.DataFrame, days: Sequence[str]) -> pd.DataFrame:
    """Each event's first trading day that can react to it."""
    arr = np.array(days)
    out = []
    for e in events.itertuples():
        i = int(np.searchsorted(arr, e.date, side="right" if e.timing == "after" else "left"))
        if i < len(arr):
            out.append({"day": arr[i], "kind": e.kind, "name": e.name, "date": e.date})
    return pd.DataFrame(out)


def load_events(days: Sequence[str], path: Path = EVENTS) -> pd.DataFrame:
    ev = pd.read_csv(path, comment="#")
    r = reaction_days(ev, days)
    exp = pd.DataFrame({"day": expiry_days(days), "kind": "expiry", "name": "Monthly F&O expiry"})
    exp["date"] = exp["day"]
    return pd.concat([r, exp], ignore_index=True)


# -------------------------------------------------------------------------------- statistics
def day_frame(trades: pd.DataFrame) -> pd.DataFrame:
    """Per day: number of trades and summed gross / net %, for a bootstrap over days."""
    return trades.groupby("day").agg(n=("gross_pct", "size"), g=("gross_pct", "sum"), net=("net_pct", "sum"))


def diff_ci(a: pd.DataFrame, b: pd.DataFrame, col: str = "g", reps: int = 2000, seed: int = 7) -> tuple:
    """Mean per-trade result on days a minus days b, with a 95% bootstrap interval (days resampled)."""
    if a.empty or b.empty:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    av, an, bv, bn = a[col].to_numpy(), a["n"].to_numpy(), b[col].to_numpy(), b["n"].to_numpy()
    point = av.sum() / an.sum() - bv.sum() / bn.sum()
    sims = np.empty(reps)
    for k in range(reps):
        i = rng.integers(0, len(av), len(av))
        j = rng.integers(0, len(bv), len(bv))
        sims[k] = av[i].sum() / an[i].sum() - bv[j].sum() / bn[j].sum()
    lo, hi = np.percentile(sims, [2.5, 97.5])
    return float(point), float(lo), float(hi)


def market_table(nf: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
    any_event = set(ev["day"])
    base = nf[~nf.index.isin(any_event)]
    b_abs = base["ret"].abs().mean()
    rows = []
    for k in KINDS:
        dd = nf[nf.index.isin(set(ev.loc[ev.kind == k, "day"]))]
        if dd.empty:
            continue
        rows.append({"event": LABEL[k], "days": len(dd), "avg |move| %": dd["ret"].abs().mean(),
                     "x other days": dd["ret"].abs().mean() / b_abs, "avg |gap| %": dd["gap"].abs().mean(),
                     "avg range %": dd["range"].mean(), "days |move|>1.5%": (dd["ret"].abs() > 1.5).mean() * 100})
    rows.append({"event": "Other days", "days": len(base), "avg |move| %": b_abs, "x other days": 1.0,
                 "avg |gap| %": base["gap"].abs().mean(), "avg range %": base["range"].mean(),
                 "days |move|>1.5%": (base["ret"].abs() > 1.5).mean() * 100})
    return pd.DataFrame(rows)


def engine_table(trades: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
    any_event = set(ev["day"])
    rows = []
    for k in KINDS:
        days = set(ev.loc[ev.kind == k, "day"])
        on = trades[trades.day.isin(days)]
        off = trades[~trades.day.isin(any_event)]
        d, lo, hi = diff_ci(day_frame(on), day_frame(off))
        rows.append({"event": LABEL[k], "days": on.day.nunique(), "trades": len(on),
                     "gross % on": on.gross_pct.mean(), "gross % other": off.gross_pct.mean(),
                     "diff": d, "95% CI": f"{lo:+.3f} to {hi:+.3f}" if lo == lo else "",
                     "net % on": on.net_pct.mean(), "worse?": "YES" if hi == hi and hi < 0 else "no"})
    return pd.DataFrame(rows)


def shock_flags(nf: pd.DataFrame, vix: pd.DataFrame) -> pd.DataFrame:
    """Signals known by 09:15 on each day."""
    v = vix[["open", "close"]].rename(columns={"open": "vix_open", "close": "vix_close"})
    d = nf.join(v, how="left")
    d["vix_prev"] = d["vix_close"].shift(1)
    d["vix_prev2"] = d["vix_close"].shift(2)
    d["vix_jump_y"] = (d["vix_prev"] / d["vix_prev2"] - 1) * 100   # yesterday's VIX change
    # NSE's daily VIX "open" is the previous close (99.7% of days), so the VIX known at 09:15 is
    # yesterday's close; Axon's live rule reads the live VIX instead, which this data cannot show.
    return d


GUARDS = {
    "gap >= 1.0%": lambda d: d["gap"].abs() >= 1.0,
    "gap >= 1.5%": lambda d: d["gap"].abs() >= 1.5,
    "gap >= 2.0%": lambda d: d["gap"].abs() >= 2.0,
    "VIX > 20 (close to Axon's rule now)": lambda d: d["vix_prev"] > 20,
    "VIX > 25": lambda d: d["vix_prev"] > 25,
    "VIX up >= 15% yesterday": lambda d: d["vix_jump_y"] >= 15,
    "VIX up >= 25% yesterday": lambda d: d["vix_jump_y"] >= 25,
    "gap >= 1.5% or VIX up >= 15%": lambda d: (d["gap"].abs() >= 1.5) | (d["vix_jump_y"] >= 15),
}


def hold(flag: pd.Series, extra: int) -> pd.Series:
    """Block the flagged day and the next `extra` trading days ("until calm")."""
    out = flag.copy()
    for k in range(1, extra + 1):
        out = out | flag.shift(k, fill_value=False)
    return out


def guard_table(trades: pd.DataFrame, d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    span = d[(d.index >= trades.day.min()) & (d.index <= trades.day.max())]
    for name, f in GUARDS.items():
        flag = f(span).fillna(False)
        for extra in (0, 2):
            blocked = set(span.index[hold(flag, extra)])
            on = trades[trades.day.isin(blocked)]
            off = trades[~trades.day.isin(blocked)]
            dd, lo, hi = diff_ci(day_frame(on), day_frame(off))
            rows.append({"guard": name + ("" if not extra else f" + next {extra} days"),
                         "days blocked": len(blocked), "% trades blocked": len(on) / len(trades) * 100,
                         "gross % blocked": on.gross_pct.mean(), "gross % kept": off.gross_pct.mean(),
                         "diff": dd, "95% CI": f"{lo:+.3f} to {hi:+.3f}" if lo == lo else "",
                         "helps?": "YES" if hi == hi and hi < 0 else "no"})
    return pd.DataFrame(rows)


KNOWN_SHOCKS = [("2020-03-09", "COVID: oil price war"), ("2020-03-12", "COVID: WHO pandemic"),
                ("2020-03-23", "COVID: lockdown"), ("2020-03-24", "COVID: day after"),
                ("2022-02-24", "Russia invades Ukraine"), ("2024-06-04", "Lok Sabha results"),
                ("2025-04-07", "US tariff sell-off"), ("2019-09-20", "Corporate tax cut (announced 10:00)"),
                ("2021-02-01", "Budget 2021"), ("2023-01-27", "Adani short report fallout")]


def shock_check(d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for day, what in KNOWN_SHOCKS:
        if day not in d.index:
            continue
        r = d.loc[day]
        fired = [n for n, f in GUARDS.items() if bool(f(d.loc[[day]]).fillna(False).iloc[0])]
        rows.append({"day": day, "what": what, "Nifty move %": r["ret"], "gap %": r["gap"],
                     "VIX (yesterday's close)": r["vix_prev"], "guards that fire by 09:15": ", ".join(fired) or "none"})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------------ report
def _md(df: pd.DataFrame) -> str:
    def cell(v):
        if isinstance(v, float):
            return "" if v != v else f"{v:.3f}"
        return str(v)
    head = "| " + " | ".join(df.columns) + " |\n|" + "---|" * len(df.columns)
    return head + "".join("\n| " + " | ".join(cell(v) for v in r) + " |" for r in df.itertuples(index=False))


def render(mt, et, gt, sc, ev, span_nifty, span_trades) -> str:
    n_ev = ev.groupby("kind").size()
    return "\n\n".join([
        f"# Market-moving decisions and shocks ({date.today()})",
        "Sources: data/market_events_history.csv (each row names its source), India VIX from NSE, "
        f"Nifty 50 daily {span_nifty}, engine trades {span_trades} (ORB, VWAP, learner; 104,889 trades). "
        "Rules were fixed before running (see research/market_events.py).",
        "Events on file: " + ", ".join(f"{LABEL[k]} {int(n_ev.get(k, 0))}" for k in KINDS) + ".",
        "## 1. Does the market move more on these days? (Nifty 50, close to close)", _md(mt),
        "## 2. Do Axon's intraday engines do worse on these days? (per trade, gross before costs)",
        "`diff` = gross % on event days minus other days; `worse? YES` only if the whole 95% interval is "
        "below zero.", _md(et),
        "## 3. Market-shock guard (signals known by 09:15)",
        "`helps? YES` only if trades on blocked days are worse with the whole 95% interval below zero.",
        _md(gt),
        "## 4. Would a guard have fired on known shock days?", _md(sc),
    ]) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh-vix", action="store_true")
    a = ap.parse_args(argv)
    if a.refresh_vix or not VIX.exists():
        print("fetching India VIX from NSE ...")
        fetch_vix()
    nf = nifty()
    vix = load_vix()
    days = list(nf.index)
    ev = load_events(days)
    trades = pd.read_csv(TRADES)
    mt = market_table(nf[nf.index >= "2018-01-01"], ev)
    et = engine_table(trades, ev)
    d = shock_flags(nf, vix)
    gt = guard_table(trades, d)
    sc = shock_check(d)
    out = Path("reports") / f"market_events_{date.today()}.md"
    out.write_text(render(mt, et, gt, sc, ev, f"2018-01 to {days[-1]}", f"{trades.day.min()} to {trades.day.max()}"),
                   encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
