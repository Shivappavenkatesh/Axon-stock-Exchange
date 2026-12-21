"""Owned daily price history for research and backtests (spec: data-quality ledger).

Stored in its own SQLite file (data/history.sqlite3 by default, AXON_HISTORY_DB), separate
from the trading ledger. Downloaded from Angel One, whose daily candles are already
adjusted for splits and bonuses (checked 22 Nov 2026 on Bajaj Finance's 2025 split and
bonus). Angel One returns at most about 2,000 calendar days per request, so downloads run
in 1,900-day windows, and the per-minute limit measured on 22 Nov 2026 applies.

Known limits, stated in every backtest report:
- survivorship bias: only today's universe is stored; stocks that were delisted or fell
  out of favour are missing, which flatters backtests;
- dividends are not added back to prices;
- LIQUIDBEES pays its return as units, so its price (and the debt ETF's backtest return)
  stays flat.

  python -m axon history download [--years 10]
  python -m axon history check
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from axon.clock import IST
from axon.models import Candle, Instrument

log = logging.getLogger(__name__)

WINDOW_DAYS = 1900
NIFTY = Instrument("NIFTY 50", "99926000", "NSE", "Index")

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    symbol TEXT NOT NULL, day TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
    close REAL NOT NULL, volume REAL NOT NULL, PRIMARY KEY (symbol, day)
);
CREATE TABLE IF NOT EXISTS downloads (
    symbol TEXT PRIMARY KEY, token TEXT NOT NULL, first_day TEXT, last_day TEXT, rows INTEGER, ts TEXT NOT NULL,
    source TEXT NOT NULL
);
"""


def default_path() -> Path:
    return Path(os.getenv("AXON_HISTORY_DB", "data/history.sqlite3"))


class HistoryStore:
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
        rows = [(symbol, c.start.astimezone(IST).date().isoformat(), c.open, c.high, c.low, c.close, c.volume)
                for c in candles]
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?)", rows)
        return len(rows)

    def mark(self, inst: Instrument, source: str = "angelone") -> None:
        with self._lock, self._conn:
            r = self._conn.execute("SELECT MIN(day) a, MAX(day) b, COUNT(*) n FROM prices WHERE symbol=?",
                                   (inst.symbol,)).fetchone()
            self._conn.execute("INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?,?,?)",
                               (inst.symbol, inst.token, r["a"], r["b"], r["n"], datetime.now(IST).isoformat(), source))

    def last_day(self, symbol: str) -> Optional[date]:
        r = self._conn.execute("SELECT MAX(day) d FROM prices WHERE symbol=?", (symbol,)).fetchone()
        return date.fromisoformat(r["d"]) if r and r["d"] else None

    def candles(self, symbol: str, start: Optional[date] = None, end: Optional[date] = None) -> List[Candle]:
        sql, args = "SELECT * FROM prices WHERE symbol=?", [symbol]
        if start:
            sql += " AND day>=?"
            args.append(start.isoformat())
        if end:
            sql += " AND day<=?"
            args.append(end.isoformat())
        return [Candle(datetime.combine(date.fromisoformat(r["day"]), time(9, 15), IST), r["open"], r["high"],
                       r["low"], r["close"], r["volume"])
                for r in self._conn.execute(sql + " ORDER BY day", args)]

    def symbols(self) -> List[str]:
        return [r["symbol"] for r in self._conn.execute("SELECT DISTINCT symbol FROM prices ORDER BY symbol")]

    def summary(self) -> List[dict]:
        return [dict(r) for r in self._conn.execute(
            "SELECT symbol, MIN(day) first_day, MAX(day) last_day, COUNT(*) rows FROM prices GROUP BY symbol "
            "ORDER BY symbol")]


# ---------------------------------------------------------------------- download
def download(store: HistoryStore, client, instruments: Sequence[Instrument], start: date, end: date,
             progress=None) -> Dict[str, str]:
    """Fetch daily candles from `start` (or the day after what is stored) to `end`,
    in 1,900-day windows. Returns symbol -> 'ok n' or the error."""
    out: Dict[str, str] = {}
    for i, inst in enumerate(instruments):
        last = store.last_day(inst.symbol)
        begin = max(start, last + timedelta(days=1)) if last else start
        if begin > end:
            out[inst.symbol] = "up to date"
            continue
        got = 0
        try:
            cursor = begin
            while cursor <= end:
                stop = min(end, cursor + timedelta(days=WINDOW_DAYS))
                candles = client.get_candles(inst, "ONE_DAY", datetime.combine(cursor, time(9, 15), IST),
                                             datetime.combine(stop, time(15, 30), IST))
                got += store.save(inst.symbol, candles)
                cursor = stop + timedelta(days=1)
            store.mark(inst)
            out[inst.symbol] = f"ok {got}"
        except Exception as exc:  # noqa: BLE001 - keep going; report the failures
            out[inst.symbol] = f"failed: {str(exc)[:120]}"
            log.warning("history download failed for %s: %s", inst.symbol, exc)
        if progress:
            progress(i + 1, len(instruments), inst.symbol, out[inst.symbol])
    return out


# ---------------------------------------------------------------------- quality
@dataclass(frozen=True)
class QualityIssue:
    symbol: str
    day: str
    kind: str
    detail: str


def check_quality(store: HistoryStore, trading_days: Sequence[date], big_move_pct: float = 20.0,
                  jump_pct: float = 45.0) -> List[QualityIssue]:
    """Gaps (weekdays the Nifty traded but the stock has no bar, after its first day),
    'jump' for close-to-close moves over 45% (likely a missed split or bonus adjustment),
    'big move' for 20-45% (usually real: worth a look), and bad bars (high < low,
    non-positive prices). Weekend special sessions (Muhurat, Budget day) are not gaps."""
    issues: List[QualityIssue] = []
    days_set = [d for d in trading_days if d.weekday() < 5]
    for sym in store.symbols():
        bars = store.candles(sym)
        if not bars:
            continue
        have = {b.start.date() for b in bars}
        first = bars[0].start.date()
        expected = [d for d in days_set if d >= first and d <= bars[-1].start.date()]
        missing = [d for d in expected if d not in have]
        if missing:
            issues.append(QualityIssue(sym, missing[0].isoformat(), "gap",
                                       f"{len(missing)} trading day(s) missing (first {missing[0]})"))
        for prev, cur in zip(bars, bars[1:]):
            move = abs(cur.close / prev.close - 1) * 100 if prev.close > 0 else 0.0
            if move > big_move_pct:
                issues.append(QualityIssue(sym, cur.start.date().isoformat(), "jump" if move > jump_pct else "big move",
                                           f"{prev.close:.2f} -> {cur.close:.2f}"))
        bad = [b for b in bars if b.high < b.low or min(b.open, b.high, b.low, b.close) <= 0]
        if bad:
            issues.append(QualityIssue(sym, bad[0].start.date().isoformat(), "bad bar", f"{len(bad)} bar(s)"))
    return issues


# ---------------------------------------------------------------------- replay source
class HistoricalMarketData:
    """Replays stored daily bars through the live engine (a backtest runs the code that
    trades). A day's price depends on the time of the cycle:

      before 10:00  open    (core decides here; gaps through a stop exit at the open)
      10:00-12:59   low     (stops are checked against the day's low: exits at the low,
                             a little worse than a real stop order)
      13:00-14:59   high    (targets are checked against the high: half sold at the high,
                             a little better than a real limit at the target)
      15:00 on      close   (swing decides on the close)
    """

    is_real = True  # run every real-data check and filter, not the TEST shortcuts

    def __init__(self, store: HistoryStore, symbols: Iterable[str], accrue_pct: Optional[Dict[str, float]] = None):
        """accrue_pct: symbol -> yearly % added to its prices (LIQUIDBEES pays its interest
        as units, so its price is flat; a backtest adds an assumed yield instead)."""
        self.bars: Dict[str, List[Candle]] = {}
        self.days: Dict[str, List[date]] = {}
        accrue_pct = accrue_pct or {}
        for sym in set(symbols):
            bars = store.candles(sym)
            if bars and accrue_pct.get(sym):
                first = bars[0].start.date()
                rate = accrue_pct[sym] / 100.0

                def grow(c: Candle) -> Candle:
                    f = (1 + rate) ** ((c.start.date() - first).days / 365.25)
                    return Candle(c.start, c.open * f, c.high * f, c.low * f, c.close * f, c.volume)

                bars = [grow(c) for c in bars]
            if bars:
                self.bars[sym] = bars
                self.days[sym] = [b.start.date() for b in bars]

    def _bar(self, symbol: str, day: date) -> Optional[Candle]:
        days = self.days.get(symbol)
        if not days:
            return None
        i = bisect_left(days, day)
        return self.bars[symbol][i] if i < len(days) and days[i] == day else None

    @staticmethod
    def phase_price(bar: Candle, now: datetime) -> float:
        t = now.astimezone(IST).time()
        if t < time(10, 0):
            return bar.open
        if t < time(13, 0):
            return bar.low
        if t < time(15, 0):
            return bar.high
        return bar.close

    def quote(self, instrument: Instrument, now: datetime):
        from axon.market_data import DataUnavailable
        from axon.models import Quote

        bar = self._bar(instrument.symbol, now.astimezone(IST).date())
        if bar is None:
            raise DataUnavailable(f"no bar for {instrument.symbol} on {now.date()}")
        return Quote(instrument.symbol, self.phase_price(bar, now), now)

    def intraday_candles(self, instrument: Instrument, now: datetime) -> List[Candle]:
        from axon.market_data import DataUnavailable

        raise DataUnavailable("intraday is not backtested on daily bars")

    def daily_candles(self, instrument: Instrument, now: datetime, days: int) -> List[Candle]:
        from axon.market_data import DataUnavailable

        sym_days = self.days.get(instrument.symbol)
        if not sym_days:
            raise DataUnavailable(f"no history for {instrument.symbol}")
        i = bisect_left(sym_days, now.astimezone(IST).date())  # bars before today only
        return self.bars[instrument.symbol][max(0, i - days):i]

    def trading_days(self, symbol: str = NIFTY.symbol) -> List[date]:
        return list(self.days.get(symbol, []))
