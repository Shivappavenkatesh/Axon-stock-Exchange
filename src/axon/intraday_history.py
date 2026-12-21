"""Owned 5-minute price history for intraday research (the opening-range breakout test).

Stored in its own SQLite file (data/intraday.sqlite3 by default, AXON_INTRADAY_DB), apart
from the daily history and the trading ledger. Downloaded from Angel One, which returns at
most about 5,000 five-minute candles per request (measured 26 Nov 2026: about 66 trading
days), so downloads run in 60-calendar-day windows. Its 5-minute history starts in 2018.

The download never competes with trading: on weekdays it stops before 08:00 IST and does not
start between 08:00 and 16:00. It resumes from the last stored day of each stock.

Known limits (stated in the backtest report):
- survivorship bias: only today's universe is stored;
- the 5-minute candles may not be adjusted for splits and bonuses, so research uses traded
  value (rupees, unchanged by a split) for relative volume, ATR as a % of price, and skips a
  stock for 14 days after an overnight gap of more than 25%.

  python -m axon intraday download [--since 2020-01-01]
  python -m axon intraday check
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time as _time
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from axon.clock import IST, now_ist
from axon.models import Candle, Instrument

log = logging.getLogger(__name__)

WINDOW_DAYS = 60
PAUSE_SECONDS = 0.4  # on top of the client's own rate limit: research must stay gentle
QUIET_FROM, QUIET_TO = time(8, 0), time(16, 0)  # weekdays: trading owns the API

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL, day TEXT NOT NULL, minute INTEGER NOT NULL,
    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL,
    PRIMARY KEY (symbol, day, minute)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS downloads (
    symbol TEXT PRIMARY KEY, token TEXT NOT NULL, first_day TEXT, last_day TEXT, done_to TEXT, ts TEXT NOT NULL
);
"""


def default_path() -> Path:
    return Path(os.getenv("AXON_INTRADAY_DB", "data/intraday.sqlite3"))


def quiet_hours(now: datetime) -> bool:
    """True when research downloads must not run (weekday trading hours, with margin)."""
    return now.weekday() < 5 and QUIET_FROM <= now.time() < QUIET_TO


class IntradayStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def save(self, symbol: str, candles: Iterable[Candle]) -> int:
        rows = []
        for c in candles:
            t = c.start.astimezone(IST)
            rows.append((symbol, t.date().isoformat(), t.hour * 60 + t.minute, c.open, c.high, c.low, c.close,
                         c.volume))
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?,?)", rows)
        return len(rows)

    def mark(self, inst: Instrument, done_to: date) -> None:
        with self._lock, self._conn:
            r = self._conn.execute("SELECT MIN(day) a, MAX(day) b FROM bars WHERE symbol=?", (inst.symbol,)).fetchone()
            self._conn.execute("INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?,?)",
                               (inst.symbol, inst.token, r["a"], r["b"], done_to.isoformat(),
                                datetime.now(IST).isoformat()))

    def done_to(self, symbol: str) -> Optional[date]:
        r = self._conn.execute("SELECT done_to FROM downloads WHERE symbol=?", (symbol,)).fetchone()
        return date.fromisoformat(r["done_to"]) if r and r["done_to"] else None

    def symbols(self) -> List[str]:
        return [r["symbol"] for r in self._conn.execute("SELECT symbol FROM downloads ORDER BY symbol")]

    def days(self, symbol: str, start: Optional[date] = None, end: Optional[date] = None
             ) -> Dict[date, List[Candle]]:
        """day -> that day's 5-minute candles in time order."""
        sql, args = "SELECT * FROM bars WHERE symbol=?", [symbol]
        if start:
            sql += " AND day>=?"
            args.append(start.isoformat())
        if end:
            sql += " AND day<=?"
            args.append(end.isoformat())
        out: Dict[date, List[Candle]] = defaultdict(list)
        for r in self._conn.execute(sql + " ORDER BY day, minute", args):
            d = date.fromisoformat(r["day"])
            ts = datetime.combine(d, time(r["minute"] // 60, r["minute"] % 60), IST)
            out[d].append(Candle(ts, r["open"], r["high"], r["low"], r["close"], r["volume"]))
        return dict(out)

    def summary(self) -> List[dict]:
        return [dict(r) for r in self._conn.execute("SELECT * FROM downloads ORDER BY symbol")]


def download(store: IntradayStore, client, instruments: Sequence[Instrument], start: date, end: date,
             clock: Callable[[], datetime] = now_ist, sleep: Callable[[float], None] = _time.sleep,
             progress=None, respect_quiet: bool = True) -> Dict[str, str]:
    """Fetch 5-minute candles from `start` (or after what is stored) to `end`, in 60-day
    windows. Research downloads stop cleanly when trading hours come near (run again to
    resume); the trading day's own small top-up before the open passes respect_quiet=False."""
    out: Dict[str, str] = {}
    for i, inst in enumerate(instruments):
        if respect_quiet and quiet_hours(clock()):
            out[inst.symbol] = "stopped: trading hours"
            log.warning("intraday download paused for trading hours; run it again after 16:00")
            break
        done = store.done_to(inst.symbol)
        begin = max(start, done + timedelta(days=1)) if done else start
        if begin > end:
            out[inst.symbol] = "up to date"
            continue
        got = 0
        try:
            cursor = begin
            while cursor <= end:
                if respect_quiet and quiet_hours(clock()):
                    raise TimeoutError("trading hours")
                stop = min(end, cursor + timedelta(days=WINDOW_DAYS - 1))
                candles = client.get_candles(inst, "FIVE_MINUTE", datetime.combine(cursor, time(9, 15), IST),
                                             datetime.combine(stop, time(15, 30), IST))
                got += store.save(inst.symbol, candles)
                store.mark(inst, stop)  # resumable window by window
                cursor = stop + timedelta(days=1)
                sleep(PAUSE_SECONDS)
            out[inst.symbol] = f"ok {got}"
        except TimeoutError:
            out[inst.symbol] = f"stopped: trading hours ({got} stored)"
            break
        except Exception as exc:  # noqa: BLE001 - keep going; report the failures
            out[inst.symbol] = f"failed: {str(exc)[:120]}"
            log.warning("intraday download failed for %s: %s", inst.symbol, exc)
        if progress:
            progress(i + 1, len(instruments), inst.symbol, out[inst.symbol])
    return out
