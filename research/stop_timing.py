"""Stop timing: what checking stops only every 5 minutes costs, against checking them on every price.

Asked 23 Dec 2026: "anything can happen in 5 min". The live feed already streams every price;
only the decision runs every 5 minutes. This measures what the wait costs, two ways.

Part A - six years of the intraday engines (research.intraday_scorecard rules, NSE 5-minute bars,
2020-03 on, tier A days, every signal). The same trades, same entries, exited two ways:
  instant   the stop or target fills at its level the moment a bar touches it (at the bar's open
            if the price jumped past it): what a check on every price does
  5-minute  stop and target are checked on each bar's close, as the paper cycle does (it reads
            the price at the bar boundary), and fill at that close
Both exit everything at the 14:45 bar's open. Per-trade difference (5-minute minus instant, gross
% of entry), with a 95% bootstrap interval resampling days. Rules fixed before running.

Part B - Axon's own paper and lab books: every stop and target exit, the fill against the level.

  PYTHONPATH=src python -m research.stop_timing [--start 2020-03-01]
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from axon.config import load_settings
from research import intraday_scorecard as sc

ENGINES = sc.ENGINES
_instant_exit = sc._exit


def cycle_exit(o, h, l, c, m, s: int, side: int, stop: float, target: Optional[float]):
    """Stop and target checked on each bar's close (the 5-minute cycle), from bar s on."""
    for j in range(s, len(o)):
        if m[j] >= sc.EXIT:
            return o[j], "time"
        hit_stop = c[j] <= stop if side > 0 else c[j] >= stop
        if hit_stop:
            return c[j], "stop"
        if target is not None and (c[j] >= target if side > 0 else c[j] <= target):
            return c[j], "target"
    return (c[-1], "eod") if len(c) else (np.nan, "eod")


def _both(o, h, l, c, m, s, side, stop, target):
    a, b = _instant_exit(o, h, l, c, m, s, side, stop, target), cycle_exit(o, h, l, c, m, s, side, stop, target)
    return (a[0], b[0]), (a[1], b[1])


def six_years(db: str, history: str, start: str, settings) -> pd.DataFrame:
    sc._exit = _both  # every engine exit now returns (instant, 5-minute)
    try:
        load = sc.sqlite_loader(db)
        prog = lambda stage, k, n, sym: print(f"\r{stage} {k}/{n} {sym:<16}", end="", flush=True)
        t = sc.run(load, load.symbols(), sc.nifty_regime(history), settings.tiers.tier_a_min, start, "", prog)
        print()
    finally:
        sc._exit = _instant_exit
    # ORB entries that stop inside the entry bar return a plain price: both models agree there
    pair = t["exit"].map(lambda v: v if isinstance(v, tuple) else (v, v))
    why = t["reason"].map(lambda v: v if isinstance(v, tuple) else (v, v))
    t["exit_instant"], t["exit_cycle"] = pair.str[0].astype(float), pair.str[1].astype(float)
    t["why_instant"], t["why_cycle"] = why.str[0], why.str[1]
    g = lambda px: t["side"] * (px - t["entry"]) / t["entry"] * 100
    t["g_instant"], t["g_cycle"] = g(t["exit_instant"]), g(t["exit_cycle"])
    t["diff"] = t["g_cycle"] - t["g_instant"]
    return t.drop(columns=["exit", "reason"])


def paired_ci(t: pd.DataFrame, reps: int = 2000, seed: int = 7) -> tuple:
    d = t.groupby("day")["diff"].agg(["sum", "size"])
    s, n = d["sum"].to_numpy(), d["size"].to_numpy()
    if not len(s):
        return (np.nan,) * 3
    rng = np.random.default_rng(seed)
    sims = np.empty(reps)
    for k in range(reps):
        i = rng.integers(0, len(s), len(s))
        sims[k] = s[i].sum() / n[i].sum()
    return float(s.sum() / n.sum()), *map(float, np.percentile(sims, [2.5, 97.5]))


def table_a(t: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for eng in ENGINES:
        e = t[t["engine"] == eng]
        if e.empty:
            continue
        point, lo, hi = paired_ci(e)
        stop_i = e["why_instant"] == "stop"
        whip = stop_i & (e["why_cycle"] != "stop")  # touched the stop, but no bar closed through it
        st = e[stop_i & (e["why_cycle"] == "stop")]
        rows.append({"engine": eng, "trades": len(e),
                     "gross % instant": e["g_instant"].mean(), "gross % 5-min": e["g_cycle"].mean(),
                     "5-min minus instant": point, "95% low": lo, "95% high": hi,
                     "stops (instant)": int(stop_i.sum()),
                     "touched, recovered": int(whip.sum()),
                     "extra loss on a stop %": (st["g_cycle"] - st["g_instant"]).mean(),
                     "worst stop overshoot %": (st["g_cycle"] - st["g_instant"]).min()})
    return pd.DataFrame(rows)


def by_year(t: pd.DataFrame) -> pd.DataFrame:
    return t.pivot_table(index="engine", columns=t["day"].str[:4], values="diff", aggfunc="mean").reset_index()


def own_books(paths) -> pd.DataFrame:
    rows = []
    for book, path in paths:
        if not Path(path).exists():
            continue
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        q = ("SELECT part, symbol, quantity, entry_price, stop, target, exit_price, exit_reason FROM positions "
             "WHERE status='closed' AND (exit_reason LIKE 'stop-loss hit%' OR exit_reason LIKE 'target hit%')")
        for r in con.execute(q):
            part, sym, qty, entry, stop, target, px, why = r
            kind = "stop" if why.startswith("stop") else "target"
            level = stop if kind == "stop" else target
            if not level or not entry or px is None:
                continue
            rows.append({"book": book, "part": part, "kind": kind, "beyond %": (px - level) / entry * 100,
                         "rupees": (px - level) * qty})
        con.close()
    d = pd.DataFrame(rows)
    if d.empty:
        return d
    return (d.groupby(["book", "part", "kind"])
             .agg(exits=("rupees", "size"), **{"avg past level %": ("beyond %", "mean"),
                                               "worst %": ("beyond %", "min"), "best %": ("beyond %", "max"),
                                               "₹ total": ("rupees", "sum")})
             .reset_index())


def _md(df: pd.DataFrame) -> str:
    cell = lambda v: ("" if v != v else f"{v:+.3f}") if isinstance(v, float) else str(v)
    head = "| " + " | ".join(map(str, df.columns)) + " |\n|" + "---|" * len(df.columns)
    return head + "".join("\n| " + " | ".join(cell(v) for v in r) + " |" for r in df.itertuples(index=False))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/intraday.sqlite3")
    ap.add_argument("--history", default="data/history.sqlite3")
    ap.add_argument("--start", default="2020-03-01")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    s = load_settings()
    t = six_years(a.db, a.history, a.start, s)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    t.to_csv(Path(a.out) / f"stop_timing_trades_{date.today()}.csv", index=False)
    ob = own_books([("paper", str(s.db_path)), ("lab", "data/lab.sqlite3")])
    text = "\n\n".join([
        f"# Stop timing: every price vs every 5 minutes ({date.today()})",
        f"Part A: {len(t):,} intraday engine trades, {t['day'].min()} to {t['day'].max()}, NSE 5-minute bars. "
        "Gross % of entry, before costs (costs are the same both ways). Negative = the 5-minute check "
        "loses money against an instant check. `touched, recovered` = trades an instant stop would close "
        "but the 5-minute check keeps, because no bar closed through the stop.",
        _md(table_a(t)),
        "Per year, 5-minute minus instant (gross % a trade):", _md(by_year(t)),
        "## Part B: Axon's own books, fill against the stop or target level (% of entry; negative = worse)",
        _md(ob) if not ob.empty else "No stop or target exits on file.",
    ])
    path = Path(a.out) / f"stop_timing_{date.today()}.md"
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
