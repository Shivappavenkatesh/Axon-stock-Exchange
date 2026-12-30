"""Swing challenger: the stock lists swing could scan, replayed forward from 30 Dec 2026.

The 29 Dec backtests (research/swing_wide.py, research/swing_survivorship.py) found the Nifty 500's
apparent gain over the 72-stock list was survivorship; with lists as they were, it ties or
loses. The owner then chose (29 Dec 2026) to have swing consider every stock on the market
list in the paper book. This is the fair, survivorship-free record of that choice: from
30 Dec 2026, every night, the real engine replays swing on three lists fixed on 29 Dec 2026
(data/challenger/lists/), on the same daily prices, with the paper book's settings (.env
loaded as the CLI does) and only `universe_file` changed:

  72 list      the old swing list (src/axon/data/universe.csv)
  Nifty 500    NSE's Nifty 500 of 29 Dec 2026
  all stocks   the swing list of 29 Dec 2026 (the market list, about 2,390 stocks), as paper trades

It trades nothing and changes nothing. Prices: the nightly daily store (data/daily_all.sqlite3,
`python -m axon daily-store`), which also fetches every stock on these lists. Output:
reports/swing_challenger.md and one row per list per night in data/challenger/daily.csv.

Verdict rule, fixed now (29 Dec 2026), before any result:
  judged when every list has at least 60 closed swing trades (about 8 months at past rates);
  a wider list wins only if its swing net % a trade beats the 72 list's AND it passes the swing
  pass test. If no wider list wins, propose to the owner that swing goes back to the 72.

  python -m research.swing_challenger [--start 2026-10-01] [--db PATH]
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import logging
from datetime import date
from pathlib import Path

from axon.backtest import run_backtest
from axon.config import load_settings
from axon.history import NIFTY, HistoryStore
from axon.models import Part

START = date(2026, 12, 30)
MIN_TRADES = 60
FOLDER = Path("data/challenger")
LISTS = {"72 list": Path("src/axon/data/universe.csv"),
         "Nifty 500": FOLDER / "lists" / "nifty500_2026-12-29.csv",
         "all stocks": FOLDER / "lists" / "all_2026-12-29.csv"}
log = logging.getLogger("axon.challenger")


def replay(store: HistoryStore, start: date, end: date) -> list:
    rows = []
    base = load_settings()
    for name, path in LISTS.items():
        if not path.exists():
            continue
        s = dataclasses.replace(base, universe_file=path)
        r = run_backtest(store, start=start, end=end, parts=(Part.CORE, Part.SWING), settings=s)
        swing = r.pass_tests.get("swing", {})
        part = next((p for p in r.by_part if p.get("part") == "swing"), {})
        rows.append(dict(list=name, start=r.start, end=r.end, days=r.days, closed=swing.get("trades", 0),
                         avg_net=swing.get("avg_net"), net_pct=swing.get("net_pct"), pf=swing.get("profit_factor"),
                         passed=bool(swing.get("passed")), realised=part.get("realised", 0.0),
                         unrealised=part.get("unrealised", 0.0), open=part.get("positions", 0),
                         win_rate=part.get("win_rate"), book_return=r.total_return_pct))
    return rows


def verdict(rows: list) -> str:
    by = {r["list"]: r for r in rows}
    base = by.get("72 list")
    wide = [r for r in rows if r["list"] != "72 list"]
    if not base or not wide:
        return "incomplete run"
    if min(r["closed"] for r in rows) < MIN_TRADES:
        return ("too early: " + ", ".join(f"{r['list']} {r['closed']}" for r in rows)
                + f" closed swing trades; judged at {MIN_TRADES} each")
    winners = [r["list"] for r in wide if (r["net_pct"] or -99) > (base["net_pct"] or -99) and r["passed"]]
    if winners:
        return f"{' and '.join(winners)} beat the 72 list: keep the wide list and report to the owner"
    return "no wider list beats the 72: propose to the owner that swing goes back to the 72 list"


def render(rows: list, note: str, today: date, start: date) -> str:
    f = lambda x, d=2: "-" if x is None else f"{x:+.{d}f}"
    L = [f"# Swing challenger: 72 list, Nifty 500 and all stocks (forward from {start}, updated {today})", "",
         "Research only; it trades nothing. Same engine, same prices, the paper book's settings; only the "
         "swing list differs. All three lists fixed on 29 Dec 2026. The paper book trades the 'all stocks' list.", "",
         f"Prices: {note}", "",
         "| list | trading days | closed swing trades | avg ₹ a trade after costs and tax | net % a trade | PF "
         "| win rate % | realised ₹ | open positions | unrealised ₹ | book return % | pass test |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        avg = "-" if r["avg_net"] is None else f"{r['avg_net']:+,.0f}"
        win = "-" if r["win_rate"] is None else f"{r['win_rate']:.0f}"
        L.append(f"| {r['list']} | {r['days']} | {r['closed']} | {avg} | {f(r['net_pct'], 3)} | {f(r['pf'])} | "
                 f"{win} | {r['realised']:+,.0f} | {r['open']} | {r['unrealised']:+,.0f} | "
                 f"{r['book_return']:+.2f} | {'yes' if r['passed'] else 'no'} |")
    L += ["", f"**Verdict:** {verdict(rows)}.", "",
          f"Rule (fixed 29 Dec 2026): judged when every list has {MIN_TRADES} closed swing trades; a wider list "
          "wins only if its net % a trade beats the 72 list's and it passes the swing pass test."]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START.isoformat())
    ap.add_argument("--db", default="")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from axon.__main__ import load_env_file

    load_env_file()  # the paper book's settings, as the CLI loads them
    today = date.today()
    s = load_settings()
    path = Path(a.db) if a.db else (s.daily_store_path or Path("data/daily_all.sqlite3"))
    if not path.exists():
        log.error("no challenger prices yet (%s)", path)
        return 1
    store = HistoryStore(path)
    end = store.last_day(NIFTY.symbol) or today
    note = f"{path} (Nifty to {end})"
    start = date.fromisoformat(a.start)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if end <= start:
        (out / "swing_challenger.md").write_text(
            f"# Swing challenger\n\nStarts {start}; prices to {end}. {note}\n", encoding="utf-8")
        log.info("challenger: nothing to replay yet (prices to %s, start %s)", end, start)
        return 0
    rows = replay(store, start, end)
    (out / "swing_challenger.md").write_text(render(rows, note, today, start), encoding="utf-8")
    if start == START and not a.db:  # the record keeps only the real forward run
        daily = FOLDER / "daily.csv"
        new = not daily.exists()
        with open(daily, "a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["run_day", *rows[0].keys()])
            if new:
                w.writeheader()
            for r in rows:
                w.writerow({"run_day": today.isoformat(), **r})
    for r in rows:
        log.info("challenger %s: %d closed, avg %s, open %d", r["list"], r["closed"], r["avg_net"], r["open"])
    log.info("verdict: %s", verdict(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
