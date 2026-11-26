"""Market data sources and the data guard (finding 5 and review fix 1).

- TEST mode uses RandomMarketData: random prices, for development only.
- PAPER and LIVE use BrokerMarketData: real prices from the broker. Paper trading on
  real prices is what makes probation results meaningful.
- There is no fallback from real to random data. If real data fails, the cycle is skipped.
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Optional, Protocol, Sequence

from axon.clock import IST, MARKET_OPEN
from axon.models import Candle, Instrument, Quote


class DataUnavailable(Exception):
    """Raised when real prices cannot be fetched. Never answered with made-up prices."""


class MarketData(Protocol):
    def quote(self, instrument: Instrument, now: datetime) -> Quote: ...

    # optional: `quotes(instruments, now) -> {symbol: Quote}` prices many stocks in one go;
    # sources without it are asked one stock at a time

    def intraday_candles(self, instrument: Instrument, now: datetime) -> List[Candle]: ...

    def daily_candles(self, instrument: Instrument, now: datetime, days: int) -> List[Candle]: ...


def closed_candles(candles: Sequence[Candle], now: datetime, minutes: int = 5) -> List[Candle]:
    """Drop the candle that is still forming."""
    return [c for c in candles if c.start + timedelta(minutes=minutes) <= now]


class RandomMarketData:
    """Deterministic random walk per symbol and day. TEST mode only."""

    is_real = False

    EPOCH = date(2020, 1, 1)

    def __init__(self, seed: int = 7, drift: float = 0.0):
        self.seed = seed
        self.drift = drift
        self._opens: Dict[str, List[float]] = {}

    def _rng(self, key: str) -> random.Random:
        digest = hashlib.sha256(f"{self.seed}:{key}".encode()).hexdigest()
        return random.Random(int(digest[:16], 16))

    def _open_price(self, symbol: str, day: date) -> float:
        """Each day opens where a slow random walk since 2020 has got to, so daily candles
        join up (swing and core see trends, not unrelated days)."""
        n = max(0, (day - self.EPOCH).days)
        path = self._opens.setdefault(symbol, [200 + self._rng(symbol).random() * 2800])
        while len(path) <= n:
            step = self._rng(f"{symbol}:walk:{len(path)}").gauss(0.0003, 0.012)
            path.append(max(1.0, path[-1] * (1 + step)))
        return path[n]

    def _day_path(self, instrument: Instrument, day: date) -> List[Candle]:
        rng = self._rng(f"{instrument.symbol}:{day.isoformat()}")
        price = self._open_price(instrument.symbol, day)
        start = datetime.combine(day, MARKET_OPEN, IST)
        candles = []
        for i in range(75):
            o = price
            c = max(1.0, o * (1 + self.drift + rng.gauss(0, 0.002)))
            h = max(o, c) * (1 + abs(rng.gauss(0, 0.001)))
            low = min(o, c) * (1 - abs(rng.gauss(0, 0.001)))
            candles.append(Candle(start + timedelta(minutes=5 * i), o, h, low, c, 1000 + rng.random() * 50000))
            price = c
        return candles

    def intraday_candles(self, instrument: Instrument, now: datetime) -> List[Candle]:
        return [c for c in self._day_path(instrument, now.date()) if c.start <= now]

    def quote(self, instrument: Instrument, now: datetime) -> Quote:
        candles = self.intraday_candles(instrument, now)
        price = candles[-1].close if candles else self._day_path(instrument, now.date())[0].open
        return Quote(instrument.symbol, price, now)

    def daily_candles(self, instrument: Instrument, now: datetime, days: int) -> List[Candle]:
        out = []
        for back in range(days, 0, -1):
            d = now.date() - timedelta(days=back)
            path = self._day_path(instrument, d)
            vol = sum(c.volume for c in path) * 40  # scale so tier A is reachable in tests
            out.append(Candle(datetime.combine(d, time(9, 15), IST), path[0].open,
                              max(c.high for c in path), min(c.low for c in path), path[-1].close, vol))
        return out


class BrokerMarketData:
    """Real prices through the broker adapter (Angel One). Used by PAPER and LIVE."""

    is_real = True

    def __init__(self, client):
        self.client = client
        self.patient = True  # the engine sets False while scanning candidates (no retries)

    def request_stats(self) -> str:
        stats = getattr(self.client, "history_stats", None)
        return stats() if callable(stats) else ""

    def quotes(self, instruments: Sequence[Instrument], now: datetime) -> Dict[str, Quote]:
        """Many quotes in a few requests (retried when refused: there are only a few)."""
        try:
            return self.client.get_quotes(instruments, patient=True)
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(f"quotes failed: {exc}") from exc

    def quote(self, instrument: Instrument, now: datetime) -> Quote:
        try:
            q = self.client.get_quote(instrument)
        except Exception as exc:  # noqa: BLE001 - any broker failure means no data
            raise DataUnavailable(f"quote failed for {instrument.symbol}: {exc}") from exc
        if q is None or q.price <= 0:
            raise DataUnavailable(f"no price for {instrument.symbol}")
        return q

    def intraday_candles(self, instrument: Instrument, now: datetime) -> List[Candle]:
        try:
            return self.client.get_candles(instrument, "FIVE_MINUTE", now.replace(hour=9, minute=15, second=0,
                                                                                  microsecond=0), now, patient=self.patient)
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(f"candles failed for {instrument.symbol}: {exc}") from exc

    def daily_candles(self, instrument: Instrument, now: datetime, days: int) -> List[Candle]:
        try:
            return self.client.get_candles(instrument, "ONE_DAY", now - timedelta(days=int(days * 1.6) + 5), now,
                                           patient=self.patient)[-days:]
        except Exception as exc:  # noqa: BLE001
            raise DataUnavailable(f"daily candles failed for {instrument.symbol}: {exc}") from exc


class DataGuard:
    """Checks every load for staleness, gaps and jumps before strategies see it."""

    def __init__(self, stale_after_seconds: int = 600, max_jump_pct: float = 10.0, interval_minutes: int = 5):
        self.stale_after = timedelta(seconds=stale_after_seconds)
        self.max_jump_pct = max_jump_pct
        self.interval = timedelta(minutes=interval_minutes)

    def check_candles(self, candles: Sequence[Candle], now: datetime) -> Optional[str]:
        """Return a problem description, or None if the candles are fine."""
        if not candles:
            return "no candles"
        last_end = candles[-1].start + self.interval
        if now - last_end > self.stale_after:
            return f"stale: last candle ended {int((now - last_end).total_seconds() // 60)} min ago"
        for prev, cur in zip(candles[:-1], candles[1:]):
            if cur.start - prev.start > self.interval * 3:
                return f"gap before {cur.start.time()}"
            if prev.close > 0 and abs(cur.close - prev.close) / prev.close * 100 > self.max_jump_pct:
                return f"jump of more than {self.max_jump_pct:.0f}% at {cur.start.time()}"
        return None

    def check_daily(self, candles: Sequence[Candle], now: datetime, needed: int,
                    max_jump_pct: float = 45.0) -> Optional[str]:
        """Daily history check: enough days, recent, no long gaps, no unexplained jumps.
        Angel One's daily prices are already adjusted for splits and bonuses, so a 20-40%
        day is a real move (March 2020, Adani in 2023) and the stock stays tradeable. A move
        over 45% looks like a missed adjustment (a 1:2 split halves the price), so the stock
        is left out until the history is fixed (spec: data-quality ledger)."""
        if len(candles) < needed:
            return f"only {len(candles)} of {needed} daily candles"
        today = now.astimezone(IST).date()
        if (today - candles[-1].start.astimezone(IST).date()).days > 7:
            return f"stale: last daily candle {candles[-1].start.date()}"
        for prev, cur in zip(candles[:-1], candles[1:]):
            if (cur.start - prev.start).days > 10:
                return f"gap before {cur.start.date()}"
            if prev.close > 0 and abs(cur.close - prev.close) / prev.close * 100 > max_jump_pct:
                return f"move of more than {max_jump_pct:.0f}% on {cur.start.date()} (missed split or bonus adjustment?)"
        return None


def snapshot_quotes(source: MarketData, instruments: Sequence[Instrument], now: datetime) -> Dict[str, Quote]:
    return {i.symbol: source.quote(i, now) for i in instruments}
