"""Survivorship check for the swing list test (29 Dec 2026).

research/swing_wide.py ran swing on today's Nifty 500 back to 2018. Today's list is partly made
of past winners: of the 501 stocks in the Nifty 500 in Oct 2018, only 264 are in it today. This
reruns the same test (same engine, settings, prices and periods) with the list as NSE published
it near the start of each period, from web.archive.org copies of NSE's ind_nifty500list.csv:

  in-sample      2018-01-01 to 2022-06-14   Nifty 500 of Oct 2018 (data/research/universe_pit_2018-10.csv)
  out-of-sample  2022-06-15 to now          Nifty 500 of May 2022 (data/research/universe_pit_2022-05.csv)

Old symbols are mapped to today's by ISIN (renames). Stocks no longer traded (merged, delisted,
bankrupt: 63 of the 2018 list, 24 of the 2022 list) have no Angel One history and stay out;
that is the bias left, named in the report. The Oct 2018 list is 9 months after the in-sample
start, a small look-ahead.

  python -m research.swing_survivorship [--end YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from axon.history import HistoryStore
from research import swing_wide

RUNS = (("in-sample", "2018-01-01", "2022-06-14", "Nifty 500 of Oct 2018", "data/research/universe_pit_2018-10.csv"),
        ("out-of-sample", "2022-06-15", "", "Nifty 500 of May 2022", "data/research/universe_pit_2022-05.csv"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/history_wide.sqlite3")
    ap.add_argument("--end", default="")
    ap.add_argument("--earlier", default="reports/swing_wide_2026-12-29.json")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    store = HistoryStore(a.db)
    end = a.end or date.today().isoformat()
    rows = [r for r in json.loads(Path(a.earlier).read_text(encoding="utf-8"))]
    for r in rows:
        if r["run"] == "Nifty 500":
            r["run"] = "Nifty 500 of today (survivors)"
    for period, p0, p1, name, path in RUNS:
        swing_wide.LISTS[name] = Path(path)
        r = swing_wide.one(store, name, date.fromisoformat(p0), date.fromisoformat(p1 or end))
        r["period"] = period
        rows.append(r)
        print(f"{period} {name}: {r['cagr']:.2f}%/yr, DD {r['dd']:.1f}%, swing {r['swing_trades']} trades, "
              f"avg {r['swing_avg']}, PF {r['swing_pf']}", flush=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"swing_survivorship_{date.today():%Y-%m-%d}.json").write_text(json.dumps(rows, indent=1, default=str),
                                                                        encoding="utf-8")
    text = swing_wide.render(rows, end).replace(
        "# Swing on a wider list: 72 stocks against the Nifty 500",
        "# Survivorship check: swing on the Nifty 500 as it was, against today's list and the 72")
    path = out / f"swing_survivorship_{date.today():%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
