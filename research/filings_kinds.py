"""Filing classes for the market-hours filings test (fixed 1 Jan 2027, before any price test).

order       NSE type 'Bagging/Receiving of orders/contracts' or 'Awarding of order(s)/contract(s)'
            (a newer NSE type, found 1 Jan 2027 on BAJEL), or an update/press release whose
            text says an order, contract or letter of award/intent was received or won
results     financial results (result updates, integrated filing - financial, board outcome
            that mentions financial results)
rating      credit rating
acquisition acquisition, amalgamation/merger
Anything else is not tested.
"""

from __future__ import annotations

import csv
import gzip
from pathlib import Path
from typing import Iterator

FOLDER = Path("data/filings_history")
MARKET_FROM, MARKET_TO = "09:15", "14:00"


def kind(ftype: str, subject: str) -> str:
    """The shared classifier (axon/market_review.py, moved there 1 Jan 2027); the test takes the
    four kinds above only, not 'other news'."""
    from axon.market_review import filing_kind

    k = filing_kind(ftype, subject)
    return "" if k == "other news" else k


def market_hours(row: dict) -> bool:
    t = row["released"]
    return t[:10] == row["day"] and MARKET_FROM <= t[11:16] <= MARKET_TO


def rows(folder: Path = FOLDER) -> Iterator[dict]:
    for p in sorted(folder.glob("*.csv.gz")):
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            yield from csv.DictReader(f)
