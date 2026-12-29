"""Sectors for the wide stock lists, from NSE's own index files (29 Dec 2026).

The swing list (every stock on the market list, owner 29 Dec 2026) and the intraday list come
from the exchanges' daily files, which carry no sector. NSE publishes each index's members with
an "Industry" column; the Nifty Total Market (750 stocks) and the Nifty Microcap 250 together
label about the 1,000 largest companies. Smaller stocks stay without a sector: the peer review
compares sector peers only among stocks that have one, and the paper book has no sector limit.

The files are kept in data/sectors/ and fetched again when older than 30 days (the indices are
rebalanced twice a year). A failed download keeps the files there are.
"""

from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Optional

log = logging.getLogger(__name__)

LISTS = ("ind_niftytotalmarket_list", "ind_niftymicrocap250_list")
URL = "https://niftyindices.com/IndexConstituent/{}.csv"
MAX_AGE_DAYS = 30


def refresh(folder: Path, get: Callable[[str], Optional[bytes]], now: Optional[datetime] = None) -> int:
    """Download the index files that are missing or old. Returns how many were fetched."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    now = now or datetime.now()
    fetched = 0
    for name in LISTS:
        path = folder / f"{name}.csv"
        if path.exists() and now - datetime.fromtimestamp(path.stat().st_mtime) < timedelta(days=MAX_AGE_DAYS):
            continue
        try:
            body = get(URL.format(name))
        except Exception as exc:  # noqa: BLE001 - the old file (or none) is used
            log.warning("sector list %s not fetched: %s", name, exc)
            continue
        if not body or b"Industry" not in body[:300]:
            log.warning("sector list %s: unexpected reply; keeping the file there is", name)
            continue
        path.write_bytes(body)
        fetched += 1
    return fetched


def load(folder: Path) -> Dict[str, str]:
    """Axon symbol (e.g. RELIANCE-EQ) -> NSE industry, from the files there are."""
    out: Dict[str, str] = {}
    for name in LISTS:
        path = Path(folder) / f"{name}.csv"
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for r in csv.DictReader(io.StringIO(text)):
            sym, industry = (r.get("Symbol") or "").strip(), (r.get("Industry") or "").strip()
            if sym and industry:
                out.setdefault(f"{sym}-EQ", industry)
    return out
