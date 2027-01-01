"""Download NSE corporate filings, 2020 onwards, for the market-hours filings test.

One request per weekday (NSE's /api/corporate-announcements, the same call the Events agent
uses), a 2-second pause between requests, resumable: a day already saved is skipped. Rows
are cut to the fields the test needs and saved as one gzip CSV per month in
data/filings_history/YYYY-MM.csv.gz. Release time = exchdisstime, or an_dt when NSE left it
blank (all of 2020).

    PYTHONPATH="src;." python research/filings_history.py [--since 2020-01-01] [--to 2026-12-31]
    PYTHONPATH="src;." python research/filings_history.py --summary
"""

from __future__ import annotations

import argparse
import csv
import gzip
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from axon.nse_feeds import NseClient, fetch_filings

OUT = Path("data/filings_history")
FIELDS = ["day", "symbol", "name", "industry", "type", "released", "subject", "attachment", "seq_id"]
PAUSE = 2.0


def released(row: dict) -> str:
    """Release time as 'YYYY-MM-DD HH:MM:SS', or '' if NSE gave none."""
    for key in ("exchdisstime", "an_dt"):
        txt = str(row.get(key) or "").strip()
        try:
            return datetime.strptime(txt, "%d-%b-%Y %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return ""


def trim(row: dict, day: date) -> dict:
    return {"day": day.isoformat(), "symbol": row.get("symbol") or "", "name": row.get("sm_name") or "",
            "industry": row.get("smIndustry") or "", "type": row.get("desc") or "",
            "released": released(row), "subject": " ".join(str(row.get("attchmntText") or "").split())[:600],
            "attachment": row.get("attchmntFile") or "", "seq_id": row.get("seq_id") or ""}


def saved_days(path: Path) -> set:
    if not path.exists():
        return set()
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        return {r["day"] for r in csv.DictReader(f)} | _empty_days(path)


def _empty_days(path: Path) -> set:
    marks = path.with_suffix(".empty")
    return set(marks.read_text().split()) if marks.exists() else set()


def append(path: Path, rows: list, day: date) -> None:
    if not rows:  # remember holidays so a rerun does not ask again
        with open(path.with_suffix(".empty"), "a") as f:
            f.write(day.isoformat() + "\n")
        return
    new = not path.exists()
    with gzip.open(path, "at", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def download(start: date, end: date) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    client, done_cache, fails = NseClient(), {}, 0
    day = start
    while day <= end:
        if day.weekday() < 5:
            path = OUT / f"{day:%Y-%m}.csv.gz"
            if path not in done_cache:
                done_cache[path] = saved_days(path)
            if day.isoformat() not in done_cache[path]:
                try:
                    rows = [trim(r, day) for r in fetch_filings(client, day)]
                    fails = 0
                except Exception as e:  # NSE drops sessions now and then: new session, retry later
                    fails += 1
                    print(day, "error", repr(e)[:120], flush=True)
                    if fails >= 5:
                        sys.exit("stopping: 5 errors in a row")
                    client = NseClient()
                    time.sleep(30)
                    continue
                append(path, rows, day)
                done_cache[path].add(day.isoformat())
                print(day, len(rows), flush=True)
                time.sleep(PAUSE)
        day += timedelta(days=1)


def summary() -> None:
    by_year, mkt = Counter(), Counter()
    for path in sorted(OUT.glob("*.csv.gz")):
        with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                y = r["day"][:4]
                by_year[y] += 1
                t = r["released"][11:16]
                if r["released"][:10] == r["day"] and "09:15" <= t <= "14:00":
                    mkt[y] += 1
    for y in sorted(by_year):
        print(y, "filings", by_year[y], "released 09:15-14:00", mkt[y])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2020-01-01")
    ap.add_argument("--to", default=date.today().isoformat())
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    if a.summary:
        summary()
    else:
        download(date.fromisoformat(a.since), date.fromisoformat(a.to))
