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
import re
from pathlib import Path
from typing import Iterator

FOLDER = Path("data/filings_history")
GENERIC = {"updates", "general updates", "press release", "general update"}
ORDER_TEXT = re.compile(
    r"(bag(s|ged|ging)?|secur(e|es|ed|ing)|recei(ve|ves|ved|pt of|ving)|won|wins?|award(ed)?|bags?)\b"
    r".{0,80}\b(orders?|contracts?|letter of (award|intent)|loa|loi|work orders?|purchase orders?)\b"
    r"|\b(orders?|contracts?) (worth|valued|value|of (rs|inr|usd|₹)|aggregating)"
    r"|letter of (award|intent)", re.I)
MARKET_FROM, MARKET_TO = "09:15", "14:00"


def kind(ftype: str, subject: str) -> str:
    t = ftype.strip().lower()
    if "bagging" in t or t.startswith("awarding of order"):
        return "order"
    if t in GENERIC and ORDER_TEXT.search(subject):
        return "order"
    if t in ("financial result updates", "integrated filing- financial", "integrated filing - financial"):
        return "results"
    if t == "outcome of board meeting" and "financial result" in subject.lower():
        return "results"
    if t == "credit rating":
        return "rating"
    if t.startswith("acquisition") or "amalgamation" in t or t.startswith("scheme of arrangement"):
        return "acquisition"
    return ""


def market_hours(row: dict) -> bool:
    t = row["released"]
    return t[:10] == row["day"] and MARKET_FROM <= t[11:16] <= MARKET_TO


def rows(folder: Path = FOLDER) -> Iterator[dict]:
    for p in sorted(folder.glob("*.csv.gz")):
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            yield from csv.DictReader(f)
