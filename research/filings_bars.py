"""5-minute bars, 2020 onwards, for the stocks in the market-hours filings test.

Kept in its own file (data/intraday_filings.sqlite3), so the learner and the other research,
which read their stock list from data/intraday.sqlite3, are not changed. Uses the same
Angel One download as `python -m axon intraday download`: 60-day windows, resumable, and it
stops by itself at 08:00 on weekdays (run it again after 16:00 to continue).

    PYTHONPATH="src;." python research/filings_bars.py SYMBOLS_FILE [--since 2020-01-01]

SYMBOLS_FILE: one NSE symbol per line ('RELIANCE' or 'RELIANCE-EQ'); '#' lines are skipped.
"""

from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

from axon.clock import now_ist
from axon.intraday_history import IntradayStore, download
from axon.models import Instrument
from axon.universe_builder import angel_tokens

DB = Path("data/intraday_filings.sqlite3")
SCRIP = Path("data/market_files/angel")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols")
    ap.add_argument("--since", default="2020-01-01")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    log = logging.getLogger("filings_bars")
    wanted = []
    for line in Path(a.symbols).read_text(encoding="utf-8").splitlines():
        s = line.strip().upper()
        if s and not s.startswith("#"):
            wanted.append(s if s.endswith(("-EQ", "-RR", "-IV")) else s + "-EQ")
    tokens = angel_tokens(sorted(SCRIP.glob("OpenAPIScripMaster_*.json"))[-1])
    insts = [Instrument(s, tokens[s]) for s in wanted if s in tokens]
    missing = [s for s in wanted if s not in tokens]
    log.info("%d stocks to fetch, %d with no Angel One token: %s", len(insts), len(missing), missing[:20])

    from axon.__main__ import load_env_file  # .env holds the broker login, as for `python -m axon`
    from axon.context import build

    load_env_file()
    axon = build()
    store = IntradayStore(DB)
    try:
        result = download(store, axon.angel(), insts, date.fromisoformat(a.since), now_ist().date(),
                          progress=lambda i, n, sym, msg: log.info("%d/%d %s: %s", i, n, sym, msg))
    finally:
        axon.logout()
    bad = {k: v for k, v in result.items() if not (v.startswith("ok") or v == "up to date")}
    print(f"filings bars: {len(result) - len(bad)} of {len(insts)} stocks complete in {DB}")
    for k, v in list(bad.items())[:30]:
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
