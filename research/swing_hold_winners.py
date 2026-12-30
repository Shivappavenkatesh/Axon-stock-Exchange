"""The owner's swing rule (30 Dec 2026), tested before it is set.

Owner: "the risk per trade should be maximum of 1%, and the profit should be 20%. if a stock
starts at INR 100, if it steadily grows do not sell. if it grows to INR 110 and steadily decline
plz sell it."

Today's swing rules sell half at a 2-3R target, sell everything after 15 trading days, and trail
the rest on a close under the 20-day average; risk 0.75% a trade. The new settings
(SwingRules.hold_winners, trail_start_pct, trail_pct) express the owner's rule; this replays the
real engine (axon.backtest) on the 72-stock list, core + swing at 70/20/10 as in the other swing
tests, in-sample 2018-01-01 to 2022-06-14 and out-of-sample 2022-06-15 on, for:

  now          today's rules, risk 0.75%
  now 1%       today's rules, risk 1%
  owner 20%    risk 1%, hold winners, trail 5% from the high once up 10%, sell all at +20%
  owner        risk 1%, hold winners, trail 5% from the high once up 10%, no sale at +20%
  owner 8%     as owner, trail 8%
  owner avg    as owner, trail on a close under the 20-day average once up 10%

  python -m research.swing_hold_winners [--only NAME,...] [--period in-sample|out-of-sample]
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

PERIODS = {"in-sample": ("2018-01-01", "2022-06-14"), "out-of-sample": ("2022-06-15", "")}
SPLIT = {Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0}
# the rules before 30 Dec 2026, pinned (the owner's rule became the default that day)
BASE = {"swing.take_profit_pct": "0", "swing.daily_profit_lock_pct": "0", "swing.risk_pct": "0.75",
        "swing.hold_winners": "false", "swing.trail_start_pct": "0", "swing.trail_pct": "0"}
OWNER = {"swing.risk_pct": "1.0", "swing.hold_winners": "true", "swing.trail_start_pct": "10", "swing.trail_pct": "5"}
VARIANTS = {
    "now": {},
    "now 1%": {"swing.risk_pct": "1.0"},
    "owner 20%": {**OWNER, "swing.take_profit_pct": "20"},
    "owner": OWNER,
    "owner 8%": {**OWNER, "swing.trail_pct": "8"},
    "owner avg": {**OWNER, "swing.trail_pct": "0"},
    # owner, 30 Dec 2026: no trade may lose more than 1% of the money in it
    "owner stop 1%": {**OWNER, "swing.stop_max_pct": "1"},
    "owner stop 2%": {**OWNER, "swing.stop_max_pct": "2"},
}


def one(store, name: str, start: date, end: date) -> dict:
    s = apply_overrides(load_settings(), {**BASE, **VARIANTS[name]})
    s = dataclasses.replace(s, capital_split=SPLIT, universe_file=Path("src/axon/data/universe.csv"))
    r = run_backtest(store, start=start, end=end, parts=(Part.CORE, Part.SWING), settings=s)
    swing = r.pass_tests.get("swing", {})
    part = next((p for p in r.by_part if p.get("part") == "swing"), {})
    return dict(run=name, cagr=r.cagr_pct, nifty=r.nifty_cagr_pct, dd=r.max_drawdown_pct, sharpe=r.sharpe,
                trades=swing.get("trades", 0), avg=swing.get("avg_net"), net_pct=swing.get("net_pct"),
                pf=swing.get("profit_factor"), passed=swing.get("passed"), win=part.get("win_rate"),
                realised=part.get("realised"), exits={k: v for k, v in r.exits.items() if k.startswith("swing")})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/history_wide.sqlite3")
    ap.add_argument("--only", default="")
    ap.add_argument("--period", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    store = HistoryStore(a.db)
    names = [n.strip() for n in a.only.split(",") if n.strip()] or list(VARIANTS)
    periods = [a.period] if a.period else list(PERIODS)
    rows = []
    for period in periods:
        p0, p1 = PERIODS[period]
        for name in names:
            r = one(store, name, date.fromisoformat(p0), date.fromisoformat(p1) if p1 else date.today())
            r["period"] = period
            rows.append(r)
            print(f"{period} {name}: {r['cagr']:.2f}%/yr DD {r['dd']:.1f}% swing {r['trades']} trades "
                  f"avg {r['avg']} PF {r['pf']}", flush=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = (a.period or "all").replace("-", "")
    (out / f"swing_hold_winners_{date.today():%Y-%m-%d}_{tag}.json").write_text(
        json.dumps(rows, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
