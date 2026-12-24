"""The live feed: ticks become 5-minute bars, the engine gets bars without price-history
requests, and history fills only the part of the day the feed did not see."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from axon.market_data import DataUnavailable
from axon.models import Candle, Instrument, Mode
from axon.stream import (STALE_SECONDS, BarBuilder, PriceStream, StreamingMarketData, audit, bar_start,
                         parse_tick)
from tests.conftest import MONDAY, at

INST = Instrument("AAA-EQ", "101", "NSE")


def test_bars_align_to_the_open_and_carry_ohlc_and_volume():
    b = BarBuilder()
    b.on_tick("101", at(9, 10), 99.0, 1_000)          # pre-open: only the volume baseline
    b.on_tick("101", at(9, 15) + timedelta(seconds=5), 100.0, 1_100)
    b.on_tick("101", at(9, 17), 103.0, 1_400)
    b.on_tick("101", at(9, 19, ) + timedelta(seconds=59), 98.0, 1_500)
    b.on_tick("101", at(9, 20), 101.0, 1_550)
    b.on_tick("101", at(9, 18), 50.0, 1_450)           # a late, older snapshot is ignored
    bars = b.bars("101", MONDAY.date())
    assert [c.start for c in bars] == [at(9, 15), at(9, 20)]
    first = bars[0]
    assert (first.open, first.high, first.low, first.close, first.volume) == (100.0, 103.0, 98.0, 98.0, 500)
    assert bars[1].volume == 50
    assert b.bars("101", (MONDAY + timedelta(days=1)).date()) == []


def test_bar_start():
    assert bar_start(at(9, 15)) == at(9, 15)
    assert bar_start(at(10, 2) + timedelta(seconds=30)) == at(10, 0)
    assert bar_start(at(15, 29)) == at(15, 25)


def test_a_feed_packet_is_read_in_rupees():
    ms = int(at(10, 0).timestamp() * 1000)
    tok, ts, price, vol = parse_tick({"token": "2885", "exchange_timestamp": ms, "last_traded_price": 139620,
                                      "volume_trade_for_the_day": 20028816})
    assert (tok, ts, price, vol) == ("2885", at(10, 0), 1396.20, 20028816.0)
    assert parse_tick({"token": "1"}) is None


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class FakeWs:
    """Stands in for SmartWebSocketV2: connect() opens, then blocks until closed."""

    def __init__(self):
        self.subscribed = []
        self.closed = threading.Event()

    def subscribe(self, cid, mode, tokens):
        self.subscribed.append((mode, tokens))

    def connect(self):
        self.on_open(None)
        self.closed.wait(5)

    def close_connection(self):
        self.closed.set()


def _stream(clock):
    sockets = []

    def connect():
        sockets.append(FakeWs())
        return sockets[-1]

    s = PriceStream(connect, ["101", "102"], clock=clock, reconnect_first=0.01)
    return s, sockets


def _wait(pred):
    for _ in range(200):
        if pred():
            return
        threading.Event().wait(0.01)
    raise AssertionError("timed out")


def test_the_stream_subscribes_the_universe_and_knows_its_coverage():
    clock = Clock(at(9, 5))
    s, sockets = _stream(clock)
    s.start()
    try:
        _wait(lambda: s._connected_at is not None)
        assert sockets[0].subscribed == [(2, [{"exchangeType": 1, "tokens": ["101", "102"]}])]
        assert s.covered_from(at(9, 10)) == at(9, 15), "connected before the open: every bar is complete"
        clock.t = at(9, 30)
        s._data({"token": "101", "exchange_timestamp": int(at(9, 30).timestamp() * 1000),
                 "last_traded_price": 10000, "volume_trade_for_the_day": 5})
        assert s.covered_from(at(9, 30) + timedelta(seconds=30)) == at(9, 15)
    finally:
        s.stop()
    assert not s.running()


def test_a_late_connection_covers_from_the_next_bar():
    s = PriceStream(lambda: None, ["101"], clock=Clock(at(10, 2)))
    s._connected_at = at(10, 2)
    s._last_data = at(10, 3)
    assert s.covered_from(at(10, 3)) == at(10, 5)
    s._connected_at, s._last_data = at(10, 5), at(10, 6)
    assert s.covered_from(at(10, 6)) == at(10, 5)
    assert s.covered_from(at(10, 6) + timedelta(seconds=STALE_SECONDS + 1)) is None, "silent: down"


def test_a_silent_feed_counts_as_down_and_is_reconnected():
    clock = Clock(at(9, 5))
    s, sockets = _stream(clock)
    s.start()
    try:
        _wait(lambda: s._connected_at is not None)
        s._last_data = at(10, 0)
        later = at(10, 0) + timedelta(seconds=STALE_SECONDS + 5)
        clock.t = later
        assert s.covered_from(later) is None
        _wait(lambda: len(sockets) == 2)  # the run loop reconnected (after its backoff)
    finally:
        s.stop()


class Base:
    """The REST data source behind the feed, counting history requests."""

    def __init__(self, candles):
        self.candles = candles
        self.requests = 0
        self.patient = True

    def intraday_candles(self, inst, now):
        self.requests += 1
        return [c for c in self.candles if c.start <= now]

    def quote(self, inst, now):
        raise AssertionError("not used")


def _bars(start, n, price=100.0):
    return [Candle(start + timedelta(minutes=5 * k), price + k, price + k + 1, price + k - 1, price + k + 0.5, 10)
            for k in range(n)]


class StaticStream:
    def __init__(self, cov, bars):
        self.cov, self._bars = cov, bars

    def covered_from(self, now):
        return self.cov

    def bars(self, token, now):
        return [c for c in self._bars if c.start <= now]


def test_with_full_coverage_no_history_is_requested():
    base = Base(_bars(at(9, 15), 20))
    feed = _bars(at(9, 15), 20, price=200.0)
    md = StreamingMarketData(base, lambda: StaticStream(at(9, 15), feed))
    got = md.intraday_candles(INST, at(10, 0))
    assert base.requests == 0 and got and got[0].open == 200.0


def test_a_late_start_asks_history_once_for_the_morning():
    base = Base(_bars(at(9, 15), 40))
    feed = _bars(at(10, 5), 20, price=200.0)
    md = StreamingMarketData(base, lambda: StaticStream(at(10, 5), feed))
    first = md.intraday_candles(INST, at(10, 6))
    assert base.requests == 1
    assert [c.start for c in first][:2] == [at(9, 15), at(9, 20)] and first[0].open == 100.0
    assert [c.open for c in first if c.start >= at(10, 5)][0] == 200.0, "the feed's bars from its coverage on"
    assert all(b.start < a.start for b, a in zip(first, first[1:])), "in time order, no duplicates"
    md.intraday_candles(INST, at(10, 11))
    md.intraday_candles(INST, at(10, 16))
    assert base.requests == 1, "the morning's closed candles are kept for the day"


def test_without_a_feed_the_history_requests_carry_on():
    base = Base(_bars(at(9, 15), 10))
    md = StreamingMarketData(base, lambda: None)
    md.intraday_candles(INST, at(10, 0))
    assert base.requests == 1
    md.patient = False
    assert base.patient is False


def test_a_refused_morning_history_is_a_normal_refusal():
    class Refusing(Base):
        def intraday_candles(self, inst, now):
            raise DataUnavailable("Access denied because of exceeding access rate")

    md = StreamingMarketData(Refusing([]), lambda: StaticStream(at(10, 5), _bars(at(10, 5), 3)))
    with pytest.raises(DataUnavailable):
        md.intraday_candles(INST, at(10, 6))


def test_the_audit_measures_feed_bars_against_angel_ones_candles():
    hist = _bars(at(9, 15), 6)
    feed = [Candle(c.start, c.open, c.high - 0.5, c.low, c.close, c.volume) for c in hist[:5]]  # one bar missing
    stream = StaticStream(at(9, 15), feed)
    r = audit(stream, Base(hist), [INST], at(15, 35))
    assert r["stocks"] == 1 and r["bars"] == 5 and r["missing"] == 1
    assert r["close_diff_pct"] == 0 and r["high_miss_pct"] > 0 and r["volume_ratio"] == 1.0


def test_the_scheduler_starts_the_feed_once_and_stops_it_after_the_close(system):
    from axon.scheduler import Scheduler

    calls = []
    system.stream_enabled = True
    system.start_stream = lambda: calls.append("start") or True
    system.stop_stream = lambda: calls.append("stop")
    sched = Scheduler(system, telegram=type("T", (), {"poll": lambda self, now: None})())
    for t in (at(9, 0), at(9, 5), at(9, 6), at(9, 20)):
        sched.tick(t)
    assert calls == ["start"]
    sched.tick(at(15, 36))
    assert calls == ["start", "stop"]


def test_tests_never_open_a_live_feed(system):
    assert system.stream_enabled is False and system.start_stream() is False
    assert system.engine.data_for_mode(Mode.PAPER) is system.data


def test_a_cycle_trades_on_feed_bars_without_history_requests(system):
    """End to end: the engine's intraday scan and entry run on the feed's bars."""
    from tests.conftest import climb

    data = system.data
    data.set_climb("AAA-EQ")
    feed = StaticStream(at(9, 15), climb(MONDAY))
    md = StreamingMarketData(data, lambda: feed)
    system.engine.data_for_mode = lambda mode: md
    res = system.engine.run_cycle(at(10, 20))
    intr = next(p for p in res.parts if p.part == "intraday")
    assert any("AAA-EQ" in e for e in intr.entries)
    assert data.candle_requests == [], "no price-history request was made"
    assert md.served["feed"] >= 1 and md.served["history"] == 0


# ---------------------------------------------------------------- the monitor
def _tile(system, now):
    from axon.web.views import feed_tile

    return feed_tile(system.ledger, system.settings, system.calendar, now)


def test_the_monitor_shows_the_feed_state(system):
    import json

    from axon.web import ui

    assert _tile(system, at(8, 50))[1] == "starts 09:05"
    assert _tile(system, at(9, 30))[1:] == ("not started today", ui.BRAKE)
    state = {"up": True, "since": "09:05", "complete_from": "09:15", "ticks": 900, "reconnects": 1, "error": ""}
    system.ledger.beat("feed", at(9, 30), json.dumps(state))
    label, text, colour = _tile(system, at(9, 31))
    assert (label, colour) == ("Live price feed", ui.PROFIT)
    assert text == "up since 09:05 · bars from 09:15 · 1 reconnects"
    assert _tile(system, at(9, 50))[1:] == ("no update since 09:30", ui.BRAKE), "the scheduler stopped saving it"
    system.ledger.beat("feed", at(9, 35), json.dumps({**state, "up": False}))
    assert _tile(system, at(9, 36))[1] == "down · using history requests"
    system.ledger.beat("feed", at(15, 36), '{"up": false, "off": true}')
    assert _tile(system, at(15, 40))[1] == "off after the close"


def test_the_monitor_shows_the_latest_bar_check(system):
    import json

    from axon.web import ui
    from axon.web.views import bar_check_tile

    assert bar_check_tile(system.ledger)[1] == "first check today 15:35"
    r = {"stocks": 5, "bars": 370, "missing": 2, "close_diff_pct": 0.004, "high_miss_pct": 0.03,
         "low_miss_pct": 0.05, "volume_ratio": 0.98, "note": ""}
    system.ledger.log_event(at(15, 35), "bar_audit", json.dumps(r))
    label, text, colour = bar_check_tile(system.ledger)
    assert text == "23 Nov: 370 bars · close ±0.00% · high/low −0.05%" and colour == ui.PROFIT
    system.ledger.log_event(at(15, 36), "bar_audit", json.dumps({**r, "high_miss_pct": 0.4}))
    assert bar_check_tile(system.ledger)[2] == ui.BRAKE


def test_each_cycle_saves_the_feed_state_for_the_monitor(system):
    import json

    from axon.scheduler import Scheduler

    class Feed:
        def state(self, now):
            return {"up": True, "since": "09:05", "complete_from": "09:15", "ticks": 5, "reconnects": 0, "error": ""}

        def status(self, now):
            return "up"

    system._stream = Feed()
    system.market_data = lambda: StreamingMarketData(system.data, lambda: None)
    sched = Scheduler(system, telegram=type("T", (), {"poll": lambda self, now: None})())
    sched.tick(at(9, 20))
    beat = system.ledger.beat_detail("feed")
    assert beat["ts"] == at(9, 20) and json.loads(beat["detail"])["up"] is True


class LibraryLikeWs(FakeWs):
    """Behaves like SmartWebSocketV2 1.5.5: the subscription list sits on the class, is shared by
    every connection, and is extended in place with the caller's own list."""
    input_request_dict: dict = {}

    def subscribe(self, cid, mode, token_list):
        for t in token_list:
            known = self.input_request_dict.setdefault(mode, {})
            if t["exchangeType"] in known:
                known[t["exchangeType"]].extend(t["tokens"])
            else:
                known[t["exchangeType"]] = t["tokens"]
        self.subscribed.append(sum(len(t["tokens"]) for t in token_list))


def test_reconnects_never_grow_the_stocks_subscribed():
    """24 Dec 2026: each reconnect doubled the list sent (500 -> 2,002 -> ... -> 5,126,144)."""
    LibraryLikeWs.input_request_dict = {}
    sockets = []

    def connect():
        sockets.append(LibraryLikeWs())
        return sockets[-1]

    s = PriceStream(connect, ["101", "102", "103"], clock=Clock(at(9, 5)), reconnect_first=0.01)
    s.start()
    try:
        for n in range(1, 4):
            _wait(lambda: len(sockets) >= n and sockets[-1].subscribed)
            sockets[-1].close_connection()  # the server drops it; the stream reconnects
        _wait(lambda: len(sockets) >= 4 and sockets[-1].subscribed)
    finally:
        s.stop()
    assert [w.subscribed[0] for w in sockets[:4]] == [3, 3, 3, 3]
    assert s.tokens == ["101", "102", "103"]
    assert LibraryLikeWs.input_request_dict == {}, "each connection used its own list"
