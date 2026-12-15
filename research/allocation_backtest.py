"""Capital split and swing profit target, replayed through the real engine (axon.backtest).

Intraday is not simulated in the daily backtest; a part that does not run in a book has its
share parked in the core (engine.py), exactly as a paper-only intraday part would in the live
book. So the split tested here is really "how much swing, the rest in the core".

Periods: in-sample 2018-01-01 .. 2022-06-14 (where swing variant E was chosen on 22 Nov 2026),
out-of-sample 2022-06-15 .. --end. Runs (core / swing / intraday):

  now          60 / 30 / 10
  proposal     40 / 20 / 40
  70/20/10     70 / 20 / 10
  core only    swing off
  proposal + swing target 5% / 10%   (sell half at +5% / +10% instead of the 2-3R target)
  70/20/10 + take profit 5%          (sell all at +5%, the owner's rule of 15 Dec 2026)

  70/20/10 + daily lock 5%           (sell every swing position once the day's swing P&L reaches 5%
                                      of the swing allocation; owner's daily target, 15 Dec 2026)

Every run pins the rules it does not test to 0, as they stood when the first runs were made.

  python -m research.allocation_backtest [--end YYYY-MM-DD] [--only NAME,NAME]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from datetime import date
from pathlib import Path

from axon.backtest import apply_overrides, run_backtest
from axon.config import load_settings
from axon.history import HistoryStore, default_path
from axon.models import Part

PERIODS = (("in-sample", "2018-01-01", "2022-06-14"), ("out-of-sample", "2022-06-15", ""))
OFF = {"swing.take_profit_pct": "0", "swing.daily_profit_lock_pct": "0"}
RUNS = {
    "now 60/30/10": ({Part.CORE: 60.0, Part.SWING: 30.0, Part.INTRADAY: 10.0}, OFF, (Part.CORE, Part.SWING)),
    "proposal 40/20/40": ({Part.CORE: 40.0, Part.SWING: 20.0, Part.INTRADAY: 40.0}, OFF, (Part.CORE, Part.SWING)),
    "70/20/10": ({Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0}, OFF, (Part.CORE, Part.SWING)),
    "core only": ({Part.CORE: 60.0, Part.SWING: 30.0, Part.INTRADAY: 10.0}, OFF, (Part.CORE,)),
    "proposal + target 5%": ({Part.CORE: 40.0, Part.SWING: 20.0, Part.INTRADAY: 40.0},
                             {**OFF, "swing.target_pct": "5"}, (Part.CORE, Part.SWING)),
    "proposal + target 10%": ({Part.CORE: 40.0, Part.SWING: 20.0, Part.INTRADAY: 40.0},
                              {**OFF, "swing.target_pct": "10"}, (Part.CORE, Part.SWING)),
    "70/20/10 + take profit 5%": ({Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0},
                                  {"swing.take_profit_pct": "5", "swing.daily_profit_lock_pct": "0"},
                                  (Part.CORE, Part.SWING)),
    "70/20/10 + daily lock 5%": ({Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0},
                                 {"swing.take_profit_pct": "0", "swing.daily_profit_lock_pct": "5"},
                                 (Part.CORE, Part.SWING)),
}


def one(store, name: str, start: date, end: date) -> dict:
    split, overrides, parts = RUNS[name]
    s = dataclasses.replace(apply_overrides(load_settings(), overrides), capital_split=split)
    r = run_backtest(store, start=start, end=end, parts=parts, settings=s)
    swing = r.pass_tests.get("swing", {})
    return dict(run=name, cagr=r.cagr_pct, nifty=r.nifty_cagr_pct, dd=r.max_drawdown_pct, sharpe=r.sharpe,
                swing_trades=swing.get("trades", 0), swing_avg=swing.get("avg_net"), costs=r.costs, tax=r.est_tax,
                locks=len(r.reviews), exits=r.exits)


def render(rows, end: str) -> str:
    f = lambda x, d=2: "-" if x is None else f"{x:+.{d}f}"
    L = [f"# Capital split and swing target (real engine, daily history, to {end})", "",
         "Intraday is not simulated; its share is parked in the core, as for a paper-only part in the live book.", ""]
    for period in ("in-sample", "out-of-sample"):
        L += [f"## {period}", "", "| run | return a year % | Nifty % | worst drawdown % | Sharpe | swing trades "
              "| swing avg ₹ after costs and tax | -15% locks |", "|---|---|---|---|---|---|---|---|"]
        for r in (x for x in rows if x["period"] == period):
            L.append(f"| {r['run']} | {r['cagr']:.2f} | {f(r['nifty'])} | {r['dd']:.1f} | {f(r['sharpe'])} | "
                     f"{r['swing_trades']} | {'-' if r['swing_avg'] is None else f'{r['swing_avg']:+,.0f}'} | {r['locks']} |")
        L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--end", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    store = HistoryStore(default_path())
    end = a.end or date.today().isoformat()
    names = [n.strip() for n in a.only.split(",") if n.strip()] or list(RUNS)
    rows = []
    for period, p0, p1 in PERIODS:
        for name in names:
            r = one(store, name, date.fromisoformat(p0), date.fromisoformat(p1 or end))
            r["period"] = period
            rows.append(r)
            print(f"{period} {name}: {r['cagr']:.2f}%/yr, DD {r['dd']:.1f}%, swing {r['swing_trades']} trades",
                  flush=True)
    out = Path(a.out)
    (out / f"allocation_backtest_{date.today():%Y-%m-%d}.json").write_text(json.dumps(rows, indent=1, default=str),
                                                                         encoding="utf-8")
    path = out / f"allocation_backtest_{date.today():%Y-%m-%d}.md"
    path.write_text(render(rows, end), encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
