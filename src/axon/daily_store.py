"""The nightly daily store: every swing stock's daily candles, fetched after the close (29 Dec 2026).

Swing scans every stock on the market list (owner, 29 Dec 2026). Its rules need about a year of
daily candles per stock, and Angel One answers one price-history request every couple of
seconds: 2,400 stocks would take over an hour, which does not fit between 08:45 and the open.
So the candles are fetched each night after 16:00 (`python -m axon daily-store`, run by
scripts/start_axon.ps1 after the learner) into data/daily_all.sqlite3. The 08:45 refresh and
the 15:15 decision read the store (axon/engine.py `_stored_daily`), with no request.

- Fetched fresh every night, not appended: Angel One's candles are split- and bonus-adjusted
  when fetched, so a stored copy would break at every split.
- From 1 Oct 2025 (or 450 days back, whichever is earlier): the swing filters need about a year;
  the swing challenger (research/swing_challenger.py) replays from 30 Dec 2026 on this store.
- The new file replaces the old only when the Nifty and at least 95% of the stocks came through.
  If the old file is open elsewhere (Windows refuses the rename), the new prices are copied into it.
- When the store is missing or stale (the PC was off at night), swing scans only its base list
  (the 72 of universe_file), as before, and the 72 are fetched in the morning as before.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, List, Sequence

from axon.history import NIFTY, HistoryStore, download
from axon.models import Instrument

log = logging.getLogger(__name__)

EARLIEST = date(2025, 10, 1)
LOOKBACK_DAYS = 450
MAX_FAILED = 0.05
EXTRA_LISTS = Path("data/challenger/lists")  # fixed lists the swing challenger replays


def instruments_for(lists: Iterable[Sequence[Instrument]]) -> List[Instrument]:
    seen, out = set(), []
    for group in lists:
        for inst in group:
            if inst.symbol not in seen and inst.token:
                seen.add(inst.symbol)
                out.append(inst)
    if NIFTY.symbol not in seen:
        out.append(NIFTY)
    return out


def extra_lists(folder: Path = EXTRA_LISTS) -> List[List[Instrument]]:
    from axon.universe import load_universe

    return [load_universe(p) for p in sorted(Path(folder).glob("*.csv"))] if Path(folder).exists() else []


def refresh(path: Path, client, instruments: Sequence[Instrument], today: date, progress=None) -> dict:
    """Fetch every instrument into a new file next to `path`; swap it in when good enough."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".new.sqlite3")
    if tmp.exists():
        tmp.unlink()
    store = HistoryStore(tmp)
    try:
        result = download(store, client, instruments, min(EARLIEST, today - timedelta(days=LOOKBACK_DAYS)), today,
                          progress=progress)
    finally:
        store.close()
    failed = sorted(k for k, v in result.items() if v.startswith("failed"))
    out = {"instruments": len(instruments), "failed": len(failed), "failed_names": failed[:20], "replaced": False}
    if NIFTY.symbol in failed or len(failed) > MAX_FAILED * len(instruments):
        out["note"] = "kept the previous store: too many downloads failed"
        return out
    how = swap_in(tmp, path)
    out["replaced"] = how != ""
    if how == "copied":
        out["note"] = "the old file was open elsewhere: the new prices were copied into it"
    elif not how:
        out["note"] = f"new store left at {tmp.name}: the old file could not be replaced or written"
    return out


def swap_in(tmp: Path, path: Path, tries: int = 5, wait: float = 2.0, sleep=time.sleep) -> str:
    """Put the new store in place of the old: 'renamed', 'copied' or '' (failed).

    30 Dec 2026: Windows refused the rename ("Access is denied") because another program had the
    old file open, and the new prices sat unused in the .new file. A rename is tried a few times;
    if the file stays locked, the new rows are copied into the old file in one transaction (SQLite
    allows that while others hold it open), so readers see the old or the new prices, never a mix."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return "renamed"
        except OSError as exc:
            last = exc
            if i < tries - 1:
                sleep(wait)
    log.warning("daily store: rename refused (%s); copying the new prices into the old file", last)
    try:
        conn = sqlite3.connect(str(path), timeout=60)
        try:
            conn.execute("ATTACH DATABASE ? AS new", (str(tmp),))
            with conn:
                conn.execute("DELETE FROM prices")
                conn.execute("INSERT INTO prices SELECT * FROM new.prices")
                conn.execute("DELETE FROM downloads")
                conn.execute("INSERT INTO downloads SELECT * FROM new.downloads")
            conn.execute("DETACH DATABASE new")
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("daily store: copy into the old file failed: %s", exc)
        return ""
    try:
        tmp.unlink()
    except OSError:
        pass   # left behind; the next run deletes it before starting
    return "copied"
