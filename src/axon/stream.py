"""Live prices from Angel One's feed, built into Axon's own 5-minute bars.

Why: on 26 Nov 2026 Angel One refused most 5-minute price-history requests during market hours
("Access denied because of exceeding access rate"), so the intraday scan saw a fraction of its
stocks. One live-feed connection streams every stock in the universe; there is nothing to refuse.

  BarBuilder            ticks -> 5-minute bars (open, high, low, close, volume); thread-safe
  PriceStream           the connection: subscribes the universe in quote mode, reconnects with
                        backoff, and knows from when its bars are complete (`covered_from`)
  StreamingMarketData   the engine's data source: bars from the feed where they are complete;
                        for the part of the day before the feed connected (a late start or a
                        reconnect), one price-history request per stock, kept for the day.
                        Quotes come from the feed too (29 Dec 2026): price, time and the day's
                        average traded price of each stock's last tick; Angel One's price request
                        is the backup for stocks the feed has not priced today. Daily history is
                        unchanged.
  morning bars          after a late start, a background thread fills in the morning's bars at a
                        pace Angel One accepts (`start_backfill`), so a scan never waits on them:
                        a stock whose bars are still loading raises BarsPending and is checked on
                        a later cycle.

The feed sends snapshots, not every trade, so a bar's high and low can miss a price traded
between two snapshots. `audit()` compares a sample with Angel One's own candles after the
close, so that difference is measured, not assumed.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from axon.clock import IST, MARKET_CLOSE, MARKET_OPEN, now_ist
from axon.logs import redact
from axon.market_data import DataUnavailable, closed_candles
from axon.models import Candle, Instrument, Quote

log = logging.getLogger(__name__)

BAR_MINUTES = 5
STALE_SECONDS = 90          # no data from any stock for this long in market hours = the feed is down
RECONNECT_FIRST = 5.0       # seconds before the first reconnect; doubles up to RECONNECT_MAX
RECONNECT_MAX = 60.0
BACKFILL_PACE = 1.5         # seconds between morning-bar requests (about 40 a minute)
BACKFILL_PAUSE_AFTER = 3    # refusals in a row before the backfill pauses
BACKFILL_PAUSE = 15.0       # length of that pause, in seconds
LATE_START_BARS = 7         # a late start: with this many closed feed bars that carry the exchange's
                            # VWAP, a stock is checked on them while its morning bars load (30 Dec 2026:
                            # Angel One refused most morning-bar requests; the backlog took 5 hours)

QUOTE_MODE = 2              # SmartWebSocketV2 quote mode: price, day volume, day VWAP
NSE_CM = 1                  # SmartWebSocketV2 exchange type for NSE cash
FEED_MAX_TOKENS = 500       # stocks per connection: Angel One allows 1,000 per session and 3 sessions
FEED_SESSION_MAX = 1000     # Angel One's limit per connection
FEED_CONNECTIONS_MAX = 3    # and per account (the market list, 29 Dec 2026, fills all three)
                            # (forum, Dec 2026); users report trouble near the cap, so half of it


class BarsPending(DataUnavailable):
    """A stock's morning bars are still being fetched in the background: not a refusal, not a
    failure. The scan leaves the stock for a later cycle and does not pause or retry."""

    pending = True


def session_open(ts: datetime) -> datetime:
    ts = ts.astimezone(IST)
    return ts.replace(hour=MARKET_OPEN.hour, minute=MARKET_OPEN.minute, second=0, microsecond=0)


def bar_start(ts: datetime, minutes: int = BAR_MINUTES) -> datetime:
    """Start of the 5-minute bar holding `ts` (bars are aligned to the 09:15 open)."""
    ts = ts.astimezone(IST)
    open_ = session_open(ts)
    k = int((ts - open_).total_seconds() // (minutes * 60))
    return open_ + timedelta(minutes=k * minutes)


LAG_BIN_MS = 50            # the arrival-delay histogram: 50 ms bins ...
LAG_MAX_MS = 120_000       # ... up to 2 minutes (later is counted in the last bin)


class LagMeter:
    """How late each price arrives: this PC's receive time minus the exchange's own time on it
    (owner, 30 Dec 2026). A histogram per window (reset when reported) and for the day. Market
    hours only; the PC's clock must be right (the start-up check compares it with internet time)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._day: Optional[date] = None
        self.window = [0] * (LAG_MAX_MS // LAG_BIN_MS + 1)
        self.today = [0] * (LAG_MAX_MS // LAG_BIN_MS + 1)
        self.early = 0          # exchange time after the receive time by over a second: a clock problem

    def add(self, exchange_ts: datetime, received: datetime) -> None:
        ex = exchange_ts.astimezone(IST)
        if not (MARKET_OPEN <= ex.time() < MARKET_CLOSE):
            return
        ms = (received - exchange_ts).total_seconds() * 1000.0
        with self._lock:
            if self._day != ex.date():
                self._day = ex.date()
                self.today = [0] * len(self.today)
                self.window = [0] * len(self.window)
                self.early = 0
            if ms < -1000:
                self.early += 1
                return
            k = min(len(self.today) - 1, max(0, int(ms // LAG_BIN_MS)))
            self.window[k] += 1
            self.today[k] += 1

    @staticmethod
    def summary(hist: List[int]) -> dict:
        n = sum(hist)
        if not n:
            return {"prices": 0}

        def pct(p: float) -> float:
            need, run = p * n, 0
            for k, c in enumerate(hist):
                run += c
                if run >= need:
                    return (k + 1) * LAG_BIN_MS / 1000.0  # the bin's upper edge, seconds
            return LAG_MAX_MS / 1000.0

        over5 = sum(hist[5000 // LAG_BIN_MS:])
        return {"prices": n, "median_s": pct(0.5), "p90_s": pct(0.9), "p99_s": pct(0.99),
                "over_5s_pct": round(over5 / n * 100, 3)}

    def report(self, reset: bool = True) -> dict:
        with self._lock:
            out = self.summary(self.window)
            out["early"] = self.early
            if reset:
                self.window = [0] * len(self.window)
        return out

    def day_report(self) -> dict:
        with self._lock:
            out = self.summary(self.today)
            out["early"] = self.early
        return out


def lag_line(r: dict, what: str = "last 30 min") -> str:
    if not r.get("prices"):
        return f"price delay ({what}): no prices measured"
    return (f"price delay ({what}): {r['prices']} prices; typical {r['median_s']:.2f} s, 9 in 10 within "
            f"{r['p90_s']:.2f} s, 99 in 100 within {r['p99_s']:.2f} s, {r['over_5s_pct']}% over 5 s"
            + (f"; {r['early']} stamped later than this PC's clock (check the clock)" if r.get("early") else ""))


class BarBuilder:
    def __init__(self, minutes: int = BAR_MINUTES):
        self.minutes = minutes
        self._bars: Dict[str, Dict[datetime, list]] = {}   # token -> bar start -> [o, h, l, c, v, vwap, day volume]
        self._last_volume: Dict[str, float] = {}            # token -> the day's volume at its last tick
        self._last_ts: Dict[str, datetime] = {}
        self._day: Optional[date] = None
        self._lock = threading.Lock()
        self.listeners: List[Callable[[str, datetime, float], None]] = []  # every price, e.g. the price watch
        self._last_price: Dict[str, Tuple[float, datetime]] = {}  # token -> latest price and its time
        self.prev_close: Dict[str, float] = {}                    # token -> yesterday's close (from the feed)
        self.avg_price: Dict[str, float] = {}                     # token -> the day's average traded price
        self.lag = LagMeter()                                     # how late prices arrive (30 Dec 2026)

    def last(self, token: str, day: date) -> Optional[Tuple[float, datetime]]:
        """The latest price of `token` today and its time, or None if it has not traded today."""
        with self._lock:
            got = self._last_price.get(str(token)) if self._day == day else None
        return got if got is not None and got[1].date() == day else None

    def last_prices(self) -> Dict[str, Tuple[float, datetime, Optional[float]]]:
        """token -> (latest price, its time, yesterday's close or None): the Market page snapshot."""
        with self._lock:
            return {t: (p, ts, self.prev_close.get(t)) for t, (p, ts) in self._last_price.items()}

    def _new_day(self, day: date) -> None:
        if self._day != day:
            self._day = day
            self._bars.clear()
            self._last_volume.clear()
            self._last_ts.clear()
            self._last_price.clear()
            self.avg_price.clear()

    def on_tick(self, token: str, ts: datetime, price: float, day_volume: Optional[float] = None) -> None:
        if price <= 0:
            return
        ts = ts.astimezone(IST)
        for listen in self.listeners:  # each listener guards itself; it runs on the feed's thread
            listen(str(token), ts, price)
        with self._lock:
            self._new_day(ts.date())
            if ts < self._last_ts.get(token, ts):
                return  # an older snapshot arriving late
            self._last_ts[token] = ts
            self._last_price[token] = (price, ts)
            delta = 0.0
            if day_volume is not None:
                prev = self._last_volume.get(token)
                delta = max(0.0, day_volume - prev) if prev is not None else 0.0
                self._last_volume[token] = day_volume
            if not (MARKET_OPEN <= ts.time() < MARKET_CLOSE):
                return  # pre-open ticks only set the volume baseline
            start = bar_start(ts, self.minutes)
            bars = self._bars.setdefault(token, {})
            b = bars.get(start)
            if b is None:
                b = bars[start] = [price, price, price, price, delta, None, None]
            else:
                b[1] = max(b[1], price)
                b[2] = min(b[2], price)
                b[3] = price
                b[4] += delta
            if day_volume is not None:
                b[6] = day_volume

    def set_avg(self, token: str, ts: datetime, avg: float) -> None:
        """The day's VWAP from the feed (quote mode): kept for the stock and for its current bar,
        so bars from a late start still carry the whole day's VWAP (30 Dec 2026)."""
        ts = ts.astimezone(IST)
        with self._lock:
            if self._day != ts.date():
                return
            self.avg_price[str(token)] = avg
            b = self._bars.get(str(token), {}).get(bar_start(ts, self.minutes))
            if b is not None:
                b[5] = avg

    def day_stats(self, day: date) -> Dict[str, Tuple[float, datetime, Optional[float], Optional[float], Optional[float]]]:
        """token -> (latest price, its time, yesterday's close, the day's volume, the day's VWAP),
        for every stock that has traded today: what each stock is doing today (30 Dec 2026)."""
        with self._lock:
            if self._day != day:
                return {}
            return {t: (p, ts, self.prev_close.get(t), self._last_volume.get(t), self.avg_price.get(t))
                    for t, (p, ts) in self._last_price.items() if ts.date() == day}

    def newest(self, day: date) -> Optional[datetime]:
        """The time of the newest price from any stock today (the Data agent's stale-price alarm)."""
        with self._lock:
            if self._day != day or not self._last_ts:
                return None
            return max(self._last_ts.values())

    def tokens_seen(self, day: date) -> int:
        """How many stocks have sent a price today (pre-open included)."""
        with self._lock:
            return len(self._last_ts) if self._day == day else 0

    def bars(self, token: str, day: date) -> List[Candle]:
        with self._lock:
            if self._day != day:
                return []
            rows = sorted(self._bars.get(token, {}).items())
        return [Candle(s, b[0], b[1], b[2], b[3], b[4], vwap=b[5], day_volume=b[6]) for s, b in rows]


def parse_tick(data: dict) -> Optional[Tuple[str, datetime, float, Optional[float]]]:
    """(token, exchange time, price in rupees, the day's volume) from a SmartWebSocketV2 packet.
    Prices arrive in paise for NSE cash."""
    try:
        token = str(data["token"])
        ts = datetime.fromtimestamp(int(data["exchange_timestamp"]) / 1000.0, IST)
        price = float(data["last_traded_price"]) / 100.0
    except (KeyError, TypeError, ValueError):
        return None
    vol = data.get("volume_trade_for_the_day")
    return token, ts, price, (float(vol) if vol is not None else None)


class PriceStream:
    def __init__(self, connect: Callable[[], object], tokens: Sequence[str], *,
                 clock: Callable[[], datetime] = now_ist, builder: Optional[BarBuilder] = None,
                 reconnect_first: float = RECONNECT_FIRST):
        self.reconnect_first = reconnect_first
        self._connect = connect  # returns a new, unconnected SmartWebSocketV2 (or a test double)
        self.tokens = sorted({str(t) for t in tokens})
        self.clock = clock
        self.builder = builder or BarBuilder()
        self._connected_at: Optional[datetime] = None
        self._last_data: Optional[datetime] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ws = None
        self.reconnects = 0
        self.ticks = 0
        self.last_error = ""

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="axon-live-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._close_ws()
        if self._thread is not None:
            self._thread.join(timeout=10)
        self._connected_at = None

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _close_ws(self) -> None:
        ws = self._ws
        if ws is not None:
            import logging as _logging

            wslog = _logging.getLogger("websocket")
            level = wslog.level
            if self._stop.is_set():
                # on a deliberate stop the library's own close callback raises (a signature bug in
                # SmartWebSocketV2._on_close, 27 Nov 2026); harmless, so kept out of the error log
                wslog.setLevel(_logging.CRITICAL)
            try:
                ws.close_connection()
            except Exception:  # noqa: BLE001 - closing a dead socket
                pass
            finally:
                if self._stop.is_set():
                    _schedule_level_reset(wslog, level)

    def _run(self) -> None:
        delay = self.reconnect_first
        while not self._stop.is_set():
            opened = self.clock()
            try:
                ws = self._connect()
                # SmartWebSocketV2 keeps its subscription list on the class, shared by every connection,
                # and extends it in place: each reconnect doubled the stocks sent (500 -> 2,002 -> ...
                # -> 5,126,144 on 24 Dec 2026) and Angel One refused them all. Each connection gets its own.
                ws.input_request_dict = {}
                # its close callback takes 1 argument; websocket-client 1.9 passes 3 (harmless ERROR lines)
                ws._on_close = lambda *a: None
                self._ws = ws
                ws.on_open = lambda wsapp, ws=ws: self._opened(ws)
                ws.on_data = lambda wsapp, data: self._data(data)
                ws.on_error = lambda *a: self._error(a)
                ws.on_close = lambda *a: None
                ws.connect()  # blocks until the connection closes
            except Exception as exc:  # noqa: BLE001 - any failure: reconnect
                self.last_error = redact(str(exc))[:200]
                log.warning("live feed error: %s", self.last_error)
            self._connected_at = None
            self._ws = None
            if self._stop.is_set():
                break
            if (self.clock() - opened).total_seconds() > 120:
                delay = self.reconnect_first  # it had been working: reconnect quickly
            self.reconnects += 1
            log.warning("live feed disconnected; reconnecting in %.0f s (reconnect %d today)", delay, self.reconnects)
            self._stop.wait(delay)
            delay = min(delay * 2, RECONNECT_MAX)
        log.info("live feed stopped")

    def _opened(self, ws) -> None:
        ws.subscribe("axonfeed01", QUOTE_MODE, [{"exchangeType": NSE_CM, "tokens": list(self.tokens)}])  # a copy
        self._connected_at = self.clock()
        self._last_data = None
        log.info("live feed connected: %d stocks", len(self.tokens))

    def _data(self, data) -> None:
        try:
            tick = parse_tick(data) if isinstance(data, dict) else None
            if tick is None:
                return
            close = data.get("closed_price")  # quote mode: the previous session's close, in paise
            if close:
                self.builder.prev_close[tick[0]] = float(close) / 100.0
            self.builder.on_tick(*tick)
            self.builder.lag.add(tick[1], self.clock())
            avg = data.get("average_traded_price")  # quote mode: the day's VWAP, in paise (set after the
            if avg:                                  # tick: a new day's first tick clears yesterday's)
                self.builder.set_avg(tick[0], tick[1], float(avg) / 100.0)
            self.ticks += 1
            self._last_data = self.clock()
        except Exception as exc:  # noqa: BLE001 - one bad packet must not end the feed
            self.last_error = f"bad packet: {exc}"

    def _error(self, args) -> None:
        self.last_error = redact(" ".join(str(a) for a in args))[:200]

    # ------------------------------------------------------------------ what the engine asks
    def covered_from(self, now: datetime, check: bool = True) -> Optional[datetime]:
        """The first bar start from which this feed's bars are complete today, or None when the
        feed is down, silent or yesterday's (then the engine uses price-history requests).
        `check=False` (the disk saver's thread): a silent feed reads as down but is not reconnected."""
        connected = self._connected_at
        if connected is None or connected.date() != now.date():
            return None
        in_session = MARKET_OPEN <= now.time() < MARKET_CLOSE
        if in_session and now >= session_open(now) + timedelta(seconds=STALE_SECONDS):
            last = self._last_data
            if last is None or (now - last).total_seconds() > STALE_SECONDS:
                if check and (now - connected).total_seconds() > STALE_SECONDS:
                    log.warning("live feed silent for %d s; reconnecting", STALE_SECONDS)
                    self._connected_at = None
                    self._close_ws()  # the run loop reconnects; bars missed meanwhile come from history
                return None
        open_ = session_open(now)
        if connected <= open_:
            return open_
        start = bar_start(connected)
        return start if start == connected else start + timedelta(minutes=BAR_MINUTES)

    def bars(self, token: str, now: datetime) -> List[Candle]:
        return self.builder.bars(str(token), now.astimezone(IST).date())

    def state(self, now: datetime) -> dict:
        """What the monitor shows (the scheduler saves it as the 'feed' heartbeat every cycle)."""
        cov = self.covered_from(now)
        return {"up": cov is not None, "since": f"{self._connected_at:%H:%M}" if self._connected_at else "",
                "complete_from": f"{cov:%H:%M}" if cov else "", "ticks": self.ticks,
                "reconnects": self.reconnects, "error": self.last_error}

    def status(self, now: datetime) -> str:
        cov = self.covered_from(now)
        if cov is None:
            return f"live feed down ({self.last_error or 'not connected'})"
        return f"live feed up since {self._connected_at:%H:%M}, complete bars from {cov:%H:%M}, {self.ticks} ticks"


class FeedGroup:
    """Several PriceStream connections sharing one BarBuilder, for more stocks than one connection
    takes (the 1,000-stock intraday universe). Looks like one PriceStream to its users; a stock's
    bars count as complete from its own connection's `covered_from`."""

    def __init__(self, streams: Sequence[PriceStream], journal=None):
        self.streams = list(streams)
        self.journal = journal  # BarJournal: bars saved to disk every minute (axon/feed_journal.py)
        self._saver = None
        self._by_token = {t: s for s in self.streams for t in s.tokens}
        self.tokens = sorted(self._by_token)
        self.builder = self.streams[0].builder if self.streams else BarBuilder()

    @classmethod
    def of(cls, connect: Callable[[], object], tokens: Sequence[str], per_connection: Optional[int] = None,
           journal=None, extra: Sequence[str] = (), **kw) -> "FeedGroup":
        tokens = sorted({str(t) for t in tokens})
        if per_connection is None:
            # 500 a connection up to 1,500 stocks; above that the three connections share them
            # evenly, at most 1,000 each (the caller keeps the total within 3 x 1,000)
            n = len(tokens) + len(extra)
            per_connection = min(FEED_SESSION_MAX, max(FEED_MAX_TOKENS, -(-n // FEED_CONNECTIONS_MAX)))
        builder = kw.pop("builder", None) or BarBuilder()
        chunks = [tokens[k:k + per_connection] for k in range(0, len(tokens), per_connection)] or [[]]
        # a few extra tokens (the Nifty 50 for the price watch) ride on the last connection, so
        # 1,000 stocks plus the index still take two connections, not three
        chunks[-1] = sorted(set(chunks[-1]) | ({str(t) for t in extra} - set(tokens)))
        return cls([PriceStream(connect, c, builder=builder, **kw) for c in chunks], journal=journal)

    def for_token(self, token: str) -> Optional[PriceStream]:
        return self._by_token.get(str(token))

    def start(self) -> None:
        for s in self.streams:
            s.start()
        if self.journal is not None:
            if self._saver is None:
                from axon.feed_journal import JournalSaver

                self._saver = JournalSaver(self.journal, self)
            self._saver.start()

    def stop(self) -> None:
        if self._saver is not None:
            self._saver.stop()  # saves the last finished bars while the coverage is still known
        for s in self.streams:
            s.stop()

    def running(self) -> bool:
        return all(s.running() for s in self.streams)

    @property
    def ticks(self) -> int:
        return sum(s.ticks for s in self.streams)

    @property
    def reconnects(self) -> int:
        return sum(s.reconnects for s in self.streams)

    @property
    def last_error(self) -> str:
        return "; ".join(s.last_error for s in self.streams if s.last_error)

    def covered_from(self, now: datetime, token: Optional[str] = None, check: bool = True) -> Optional[datetime]:
        """For one stock: its connection's coverage. Overall: the latest of them, None if any is down."""
        if token is not None:
            s = self.for_token(token)
            return s.covered_from(now, check) if s is not None else None
        covs = [s.covered_from(now, check) for s in self.streams]
        return None if any(c is None for c in covs) else max(covs)

    def bars(self, token: str, now: datetime) -> List[Candle]:
        return self.builder.bars(str(token), now.astimezone(IST).date())

    def state(self, now: datetime) -> dict:
        parts = [s.state(now) for s in self.streams]
        cov = self.covered_from(now)
        since = [p["since"] for p in parts if p["since"]]
        return {"up": cov is not None, "since": max(since) if since else "",
                "complete_from": f"{cov:%H:%M}" if cov else "", "ticks": self.ticks,
                "reconnects": self.reconnects, "error": self.last_error,
                "connections": len(parts), "connections_up": sum(1 for p in parts if p["up"]),
                "stocks": len(self.tokens), "stocks_sending": self.builder.tokens_seen(now.astimezone(IST).date())}

    def status(self, now: datetime) -> str:
        up = sum(1 for s in self.streams if s.covered_from(now) is not None)
        sending = self.builder.tokens_seen(now.astimezone(IST).date())
        return (f"live feed: {up} of {len(self.streams)} connections up, {sending} of {len(self.tokens)} stocks "
                f"sending prices, "
                f"{self.ticks} ticks" + (f" ({self.last_error})" if self.last_error and up < len(self.streams) else ""))


def coverage(stream, now: datetime, token: str, check: bool = True) -> Optional[datetime]:
    """When `token`'s feed bars are complete from (FeedGroup: per connection)."""
    if hasattr(stream, "for_token"):
        return stream.covered_from(now, token, check)
    return stream.covered_from(now) if check else stream.covered_from(now, check=False)


def _schedule_level_reset(logger, level, after: float = 5.0) -> None:
    """The close callback runs on the socket's thread just after close_connection returns."""
    import threading

    t = threading.Timer(after, lambda: logger.setLevel(level))
    t.daemon = True
    t.start()


class StreamingMarketData:
    """The PAPER/LIVE data source with the live feed in front of the 5-minute history."""

    is_real = True

    def __init__(self, base, stream: Callable[[], Optional[PriceStream]]):
        self.base = base
        self._stream = stream
        self._history: Dict[Tuple[str, date], Tuple[datetime, List[Candle]]] = {}
        self.served = {"feed": 0, "saved": 0, "history": 0, "feed_quotes": 0, "rest_quotes": 0, "late_start": 0}
        self._circuits: Dict[str, Tuple[Optional[float], Optional[float]]] = {}  # symbol -> (upper, lower)
        # the morning-bar backfill: stocks waiting, in the order the scan asked for them
        self._lock = threading.Lock()
        self._pending: Dict[str, Tuple[Instrument, datetime]] = {}  # token -> (stock, coverage it needs)
        self._fill_thread: Optional[threading.Thread] = None
        self._fill_stop = threading.Event()

    @property
    def patient(self) -> bool:
        return self.base.patient

    @patient.setter
    def patient(self, value: bool) -> None:
        self.base.patient = value

    # ------------------------------------------------------------------ quotes
    def _feed_quote(self, instrument: Instrument, now: datetime) -> Optional[Quote]:
        """The stock's last feed price, when its connection is up and it has traded today.
        Circuit limits are not in the feed's quote mode: the last ones Angel One gave are kept."""
        stream = self._stream()
        if stream is None or coverage(stream, now, instrument.token) is None:
            return None
        builder = getattr(stream, "builder", None)
        got = builder.last(instrument.token, now.astimezone(IST).date()) if builder is not None else None
        if got is None:
            return None
        price, ts = got
        upper, lower = self._circuits.get(instrument.symbol, (None, None))
        return Quote(instrument.symbol, price, ts, upper_circuit=upper, lower_circuit=lower,
                     vwap=builder.avg_price.get(str(instrument.token)))

    def _remember(self, q: Quote) -> Quote:
        if q.upper_circuit or q.lower_circuit:
            self._circuits[q.symbol] = (q.upper_circuit, q.lower_circuit)
        return q

    def quote(self, instrument: Instrument, now: datetime) -> Quote:
        q = self._feed_quote(instrument, now)
        if q is not None:
            self.served["feed_quotes"] += 1
            return q
        self.served["rest_quotes"] += 1
        return self._remember(self.base.quote(instrument, now))

    def quotes(self, instruments: Sequence[Instrument], now: datetime) -> Dict[str, Quote]:
        """Feed prices first; Angel One's price request only for the stocks the feed has not priced.
        If that request fails, the feed's prices still stand (the rest are reported missing)."""
        out: Dict[str, Quote] = {}
        rest: List[Instrument] = []
        for inst in instruments:
            q = self._feed_quote(inst, now)
            if q is None:
                rest.append(inst)
            else:
                out[inst.symbol] = q
        self.served["feed_quotes"] += len(out)
        if rest:
            try:
                got = self.base.quotes(rest, now)
            except DataUnavailable:
                if not out:
                    raise
                log.warning("price request for %d stocks the feed has not priced failed; the feed's %d stand",
                            len(rest), len(out))
                got = {}
            self.served["rest_quotes"] += len(got)
            for sym, q in got.items():
                out[sym] = self._remember(q)
        return out

    def daily_candles(self, instrument: Instrument, now: datetime, days: int) -> List[Candle]:
        return self.base.daily_candles(instrument, now, days)

    def request_stats(self) -> str:
        base = self.base.request_stats() if hasattr(self.base, "request_stats") else ""
        feed = (f"bars from the live feed {self.served['feed']}, saved on disk {self.served['saved']}, "
                f"from history {self.served['history']} today; prices from the feed {self.served['feed_quotes']}, "
                f"from Angel One {self.served['rest_quotes']}")
        if self._pending:
            feed += f"; morning bars loading for {len(self._pending)}"
        if self.served["late_start"]:
            feed += f"; checked on the feed's bars and VWAP while loading {self.served['late_start']}"
        return f"{base}; {feed}" if base else feed

    def intraday_candles(self, instrument: Instrument, now: datetime) -> List[Candle]:
        stream = self._stream()
        cov = coverage(stream, now, instrument.token) if stream is not None else None
        if cov is None:
            self.served["history"] += 1
            return self.base.intraday_candles(instrument, now)
        live = [c for c in stream.bars(instrument.token, now) if c.start >= cov]
        if cov <= session_open(now):
            self.served["feed"] += 1
            return live
        # the feed started after the open (a late start, a restart or a reconnect). First choice: the
        # bars saved to disk before it, if no more than MAX_GAP_BARS of the morning are missing
        # (the data check accepts such a gap). Otherwise one history request, kept for the day
        # (closed candles never change), asked again only once a reconnect moves `cov` on
        journal = getattr(stream, "journal", None)
        if journal is not None:
            from axon.feed_journal import MAX_GAP_BARS

            saved, missing = journal.before(instrument.token, session_open(now), cov)
            if missing <= MAX_GAP_BARS:
                self.served["saved"] += 1
                return saved + live
        key = (instrument.token, now.date())
        with self._lock:
            cached = self._history.get(key)
        if cached is None or cached[0] < cov:
            if self.backfilling():
                # the background thread fetches it; the scan moves on and checks the stock later
                with self._lock:
                    self._pending.setdefault(str(instrument.token), (instrument, cov))
                    waiting = len(self._pending)
                done = closed_candles(live, now)
                if len(done) >= LATE_START_BARS and all(c.vwap for c in done):
                    # meanwhile: the feed's own bars since it connected, each with the exchange's VWAP
                    # for the whole day, which the strategy uses in place of one computed from bars
                    self.served["late_start"] += 1
                    return live
                raise BarsPending(f"{instrument.symbol}: morning bars still loading ({waiting} stocks waiting)")
            cached = self._fetch_morning(instrument, now, cov)
        else:
            self.served["feed"] += 1
        return [c for c in cached[1] if c.start < cov] + live

    def _fetch_morning(self, instrument: Instrument, now: datetime, cov: datetime):
        """One history request for the stock's morning, kept for the day and saved to disk."""
        candles = closed_candles(self.base.intraday_candles(instrument, now), now)
        key = (instrument.token, now.date())
        with self._lock:
            for k in [k for k in self._history if k[1] != now.date()]:
                del self._history[k]
            self._history[key] = (now, candles)
            self.served["history"] += 1
            cached = self._history[key]
        journal = getattr(self._stream(), "journal", None)
        if journal is not None:  # kept on disk too, so a later restart need not ask again
            try:
                upto = min(cov, bar_start(now))  # only finished bars count as complete
                journal.add(instrument.token, [c for c in candles if c.start < upto], session_open(now), upto)
            except OSError as exc:
                log.warning("history bars not saved to disk: %s", exc)
        return cached

    # ------------------------------------------------------------------ morning-bar backfill
    def backfilling(self) -> bool:
        return self._fill_thread is not None and self._fill_thread.is_alive()

    def pending(self) -> int:
        with self._lock:
            return len(self._pending)

    def fill_next(self, now: datetime) -> Optional[str]:
        """Fetch the morning of the first stock waiting. Returns 'ok', 'refused' (it goes to the
        back of the queue) or None when nothing waits."""
        with self._lock:
            if not self._pending:
                return None
            token = next(iter(self._pending))
            inst, cov = self._pending.pop(token)
        try:
            self._fetch_morning(inst, now, cov)
            return "ok"
        except DataUnavailable as exc:
            with self._lock:
                self._pending.setdefault(token, (inst, cov))
            log.debug("morning bars for %s refused: %s", inst.symbol, exc)
            return "refused"

    def start_backfill(self, clock: Callable[[], datetime] = now_ist, pace: float = BACKFILL_PACE) -> None:
        if self.backfilling():
            return
        self._fill_stop.clear()

        def run() -> None:
            refused = 0
            while not self._fill_stop.is_set():
                got = self.fill_next(clock())
                if got is None:
                    self._fill_stop.wait(1.0)
                    continue
                refused = refused + 1 if got == "refused" else 0
                wait = BACKFILL_PAUSE if refused and refused % BACKFILL_PAUSE_AFTER == 0 else pace
                self._fill_stop.wait(wait)

        self._fill_thread = threading.Thread(target=run, name="axon-morning-bars", daemon=True)
        self._fill_thread.start()

    def stop_backfill(self) -> None:
        self._fill_stop.set()
        if self._fill_thread is not None:
            self._fill_thread.join(timeout=10)
        self._fill_thread = None


def angel_feed(client) -> Callable[[], object]:
    """A factory of live-feed connections on the Angel One client's current session."""
    # the library logs every packet and heartbeat at INFO; Axon keeps its warnings and errors only
    logging.getLogger("logzero_default").setLevel(logging.WARNING)

    def connect():
        from axon.broker.angel_one import load_smartapi

        load_smartapi()  # the package import has a network call; time-limited there
        from SmartApi.smartWebSocketV2 import SmartWebSocketV2  # type: ignore

        api = client.api()  # logs in (or renews the day's session) when needed
        return SmartWebSocketV2("Bearer " + api.access_token, client.api_key, client.client_id,
                                api.getfeedToken(), max_retry_attempt=0)  # Axon reconnects itself

    return connect


def audit(stream: PriceStream, base, instruments: Sequence[Instrument], now: datetime, sample: int = 5) -> dict:
    """Compare the feed's bars with Angel One's own candles for a few stocks (after the close).
    Returns the evidence: bars compared, how far closes, highs and lows differ, volume ratio."""
    cov = stream.covered_from(now)
    out = {"stocks": 0, "bars": 0, "missing": 0, "close_diff_pct": 0.0, "high_miss_pct": 0.0,
           "low_miss_pct": 0.0, "volume_ratio": None, "open_volume_ratio": None, "note": ""}
    if cov is None:
        out["note"] = "feed not connected"
        return out
    picked = [i for i in instruments if stream.bars(i.token, now)][:sample]
    close_d, high_d, low_d, vol_feed, vol_hist = [], [], [], 0.0, 0.0
    open_feed, open_hist = 0.0, 0.0  # the 09:15 candle: the opening-range strategy's relative volume
    for inst in picked:
        try:
            hist = closed_candles(base.intraday_candles(inst, now), now)
        except Exception as exc:  # noqa: BLE001
            out["note"] = f"history for {inst.symbol} unavailable: {exc}"[:160]
            continue
        feed = {c.start: c for c in stream.bars(inst.token, now) if c.start >= cov}
        out["stocks"] += 1
        for h in hist:
            if h.start < cov:
                continue
            f = feed.get(h.start)
            if f is None:
                out["missing"] += 1
                continue
            out["bars"] += 1
            close_d.append(abs(f.close - h.close) / h.close * 100)
            high_d.append(max(0.0, h.high - f.high) / h.high * 100)
            low_d.append(max(0.0, f.low - h.low) / h.low * 100)
            vol_feed += f.volume
            vol_hist += h.volume
            if h.start.astimezone(IST).time() == MARKET_OPEN:
                open_feed += f.volume
                open_hist += h.volume
    if out["bars"]:
        out["close_diff_pct"] = round(sum(close_d) / len(close_d), 4)
        out["high_miss_pct"] = round(sum(high_d) / len(high_d), 4)
        out["low_miss_pct"] = round(sum(low_d) / len(low_d), 4)
        out["volume_ratio"] = round(vol_feed / vol_hist, 3) if vol_hist else None
        out["open_volume_ratio"] = round(open_feed / open_hist, 3) if open_hist else None
    return out


def audit_line(result: dict) -> str:
    if not result.get("bars"):
        return f"bar audit: nothing compared ({result.get('note') or 'no bars'})"
    return (f"bar audit: {result['bars']} bars of {result['stocks']} stocks vs Angel One candles; "
            f"close differs {result['close_diff_pct']:.3f}% on average, high missed by {result['high_miss_pct']:.3f}%, "
            f"low by {result['low_miss_pct']:.3f}%, volume ratio {result['volume_ratio']} "
            f"(09:15 candle {result.get('open_volume_ratio')}), "
            f"{result['missing']} bars missing from the feed")


def audit_json(result: dict) -> str:
    return json.dumps(result)
