"""Swing on a wider list: the 72-stock list against the Nifty 500, through the real engine (29 Dec 2026).

Swing scans 72 stocks (src/axon/data/universe.csv, carried over from the old list, never chosen
by a test). This replays core + swing at the default 70/20/10 split (axon.backtest, the code that
trades) on two lists and nothing else changed:

  72 list      today's swing list, its own sectors
  Nifty 500    NSE's Nifty 500 list (29 Dec 2026) plus the 72, NSE's Industry as the sector
               (data/research/universe_wide.csv)

Both runs use the same price store (data/history_wide.sqlite3, Angel One daily candles, adjusted
for splits and bonuses) and the same periods as the allocation backtest: in-sample 2018-01-01 to
2022-06-14 and out-of-sample 2022-06-15 on. The engine's liquidity tiers come from each day's own
20-day traded value, so a stock that was small in 2018 is not tradable in 2018 even if it is big
today. Survivorship remains: stocks that left the Nifty 500 or were delisted are missing, which
flatters the wide list more than the 72 (more small and mid-sized names).

  python -m research.swing_wide [--end YYYY-MM-DD] [--only "72 list"]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from datetime import date
from pathlib import Path

from axon.backtest import apply_overrides, run_backtest
from axon.config import load_settings
from axon.history import HistoryStore
from axon.models import Part

PERIODS = (("in-sample", "2018-01-01", "2022-06-14"), ("out-of-sample", "2022-06-15", ""))
LISTS = {"72 list": Path("src/axon/data/universe.csv"), "Nifty 500": Path("data/research/universe_wide.csv")}
SPLIT = {Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0}
OFF = {"swing.take_profit_pct": "0", "swing.daily_profit_lock_pct": "0"}


def one(store, name: str, start: date, end: date) -> dict:
    s = dataclasses.replace(apply_overrides(load_settings(), OFF), capital_split=SPLIT, universe_file=LISTS[name])
    r = run_backtest(store, start=start, end=end, parts=(Part.CORE, Part.SWING), settings=s)
    swing = r.pass_tests.get("swing", {})
    part = next((p for p in r.by_part if p.get("part") == "swing"), {})
    return dict(run=name, cagr=r.cagr_pct, nifty=r.nifty_cagr_pct, dd=r.max_drawdown_pct, sharpe=r.sharpe,
                swing_trades=swing.get("trades", 0), swing_avg=swing.get("avg_net"),
                swing_net_pct=swing.get("net_pct"), swing_pf=swing.get("profit_factor"),
                swing_passed=swing.get("passed"), swing_part=part, costs=r.costs, tax=r.est_tax,
                locks=len(r.reviews), exits={k: v for k, v in r.exits.items() if k.startswith("swing")})


def render(rows, end: str) -> str:
    f = lambda x, d=2: "-" if x is None else f"{x:+.{d}f}"
    L = [f"# Swing on a wider list: 72 stocks against the Nifty 500 (real engine, daily history, to {end})", "",
         "Core + swing at 70/20/10; intraday's share is parked in the core. Only the swing list differs.", ""]
    for period in ("in-sample", "out-of-sample"):
        L += [f"## {period}", "", "| list | return a year % | Nifty % | worst drawdown % | Sharpe | swing trades "
              "| swing avg ₹ after costs and tax | swing net % a trade | swing PF | pass test |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for r in (x for x in rows if x["period"] == period):
            avg = "-" if r["swing_avg"] is None else f"{r['swing_avg']:+,.0f}"
            L.append(f"| {r['run']} | {r['cagr']:.2f} | {f(r['nifty'])} | {r['dd']:.1f} | {f(r['sharpe'])} | "
                     f"{r['swing_trades']} | {avg} | {f(r['swing_net_pct'], 3)} | {f(r['swing_pf'])} | "
                     f"{'yes' if r['swing_passed'] else 'no'} |")
        L.append("")
    L += ["## Swing exits", ""]
    for r in rows:
        L.append(f"- {r['period']}, {r['run']}: " + "; ".join(
            f"{k.split(': ', 1)[1]} {v['trades']} (avg ₹{v['avg']:+,.0f})" for k, v in r["exits"].items()))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/history_wide.sqlite3")
    ap.add_argument("--end", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    store = HistoryStore(a.db)
    end = a.end or date.today().isoformat()
    names = [n.strip() for n in a.only.split(",") if n.strip()] or list(LISTS)
    rows = []
    for period, p0, p1 in PERIODS:
        for name in names:
            r = one(store, name, date.fromisoformat(p0), date.fromisoformat(p1 or end))
            r["period"] = period
            rows.append(r)
            print(f"{period} {name}: {r['cagr']:.2f}%/yr, DD {r['dd']:.1f}%, swing {r['swing_trades']} trades, "
                  f"avg {r['swing_avg']}", flush=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"swing_wide_{date.today():%Y-%m-%d}.json").write_text(json.dumps(rows, indent=1, default=str),
                                                                encoding="utf-8")
    path = out / f"swing_wide_{date.today():%Y-%m-%d}.md"
    path.write_text(render(rows, end), encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
