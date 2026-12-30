"""The four scan fixes of 29 Dec 2026 (on 18-29 Dec scans stopped with up to 925 of 1,000 stocks
unchecked): prices from the live feed, a bulk price request that survives a failed chunk, morning
bars filled in the background after a late start, and every scan's coverage in the ledger and the
intraday LIVE gate."""

from __future__ import annotations

import dataclasses
import time
from datetime import timedelta

import pytest

from axon import modes
from axon.broker.angel_one import AngelOneClient
from axon.engine import SCAN_COVERAGE_CHECK, SCAN_PAUSE_SECONDS
from axon.market_data import DataUnavailable
from axon.models import Candle, Instrument, Mode, OrderIntent, Part, Quote, Side
from axon.stream import BarBuilder, BarsPending, StreamingMarketData
from tests.conftest import SYMBOLS, at

A = Instrument("AAA-EQ", "101", "NSE")
B = Instrument("BBB-EQ", "102", "NSE")


def _bars(start, n, price=100.0):
    return [Candle(start + timedelta(minutes=5 * k), price + k, price + k + 1, price + k - 1, price + k + 0.5, 10)
            for k in range(n)]


class FeedStub:
    """A feed connection with a real BarBuilder; `cov` is when its bars are complete from."""

    def __init__(self, cov, bars=()):
        self.cov = cov
        self.builder = BarBuilder()
        self._bars = list(bars)

    def covered_from(self, now, check=True):
        return self.cov

    def bars(self, token, now):
        return [c for c in self._bars if c.start <= now]


class Base:
    """Angel One's REST side, counting what it is asked."""

    def __init__(self, candles=(), fail_quotes=False):
        self.candles = list(candles)
        self.patient = True
        self.history = 0
        self.quoted: list = []
        self.fail_quotes = fail_quotes
        self.refuse = 0  # refuse this many history requests first

    def intraday_candles(self, inst, now):
        self.history += 1
        if self.refuse:
            self.refuse -= 1
            raise DataUnavailable("Access denied because of exceeding access rate")
        return [c for c in self.candles if c.start <= now]

    def quotes(self, insts, now):
        if self.fail_quotes:
            raise DataUnavailable("quotes failed: connection reset")
        self.quoted += [i.symbol for i in insts]
        return {i.symbol: Quote(i.symbol, 50.0, now, upper_circuit=60.0, lower_circuit=40.0, vwap=49.0)
                for i in insts}

    def quote(self, inst, now):
        self.quoted.append(inst.symbol)
        return Quote(inst.symbol, 50.0, now, upper_circuit=60.0, lower_circuit=40.0)


# ---------------------------------------------------------------- 1. prices from the feed
def test_prices_come_from_the_feed_and_angel_one_only_for_the_rest():
    feed = FeedStub(at(9, 15))
    feed.builder.on_tick("101", at(10, 19), 123.5, 1000)
    feed.builder.avg_price["101"] = 121.0
    base = Base()
    md = StreamingMarketData(base, lambda: feed)
    got = md.quotes([A, B], at(10, 20))
    assert got["AAA-EQ"].price == 123.5 and got["AAA-EQ"].vwap == 121.0 and got["AAA-EQ"].ts == at(10, 19)
    assert base.quoted == ["BBB-EQ"], "only the stock the feed has not priced is asked"
    assert got["BBB-EQ"].price == 50.0
    assert md.quote(A, at(10, 20)).price == 123.5 and base.quoted == ["BBB-EQ"]
    assert "prices from the feed" in md.request_stats()


def test_a_failed_price_request_keeps_the_feeds_prices():
    feed = FeedStub(at(9, 15))
    feed.builder.on_tick("101", at(10, 19), 123.5, 1000)
    md = StreamingMarketData(Base(fail_quotes=True), lambda: feed)
    got = md.quotes([A, B], at(10, 20))
    assert set(got) == {"AAA-EQ"}, "BBB-EQ is reported missing, AAA-EQ still priced"
    with pytest.raises(DataUnavailable):
        StreamingMarketData(Base(fail_quotes=True), lambda: FeedStub(at(9, 15))).quotes([A, B], at(10, 20))


def test_a_feed_that_is_down_falls_back_to_angel_one():
    feed = FeedStub(None)
    feed.builder.on_tick("101", at(10, 19), 123.5, 1000)
    base = Base()
    got = StreamingMarketData(base, lambda: feed).quotes([A], at(10, 20))
    assert got["AAA-EQ"].price == 50.0 and base.quoted == ["AAA-EQ"]


def test_feed_prices_carry_the_last_known_price_limits():
    feed = FeedStub(at(9, 15))
    base = Base()
    md = StreamingMarketData(base, lambda: feed)
    md.quotes([A], at(9, 30))  # no tick yet: Angel One prices it, and its limits are kept
    feed.builder.on_tick("101", at(10, 19), 55.0, 1000)
    q = md.quotes([A], at(10, 20))["AAA-EQ"]
    assert q.price == 55.0 and (q.upper_circuit, q.lower_circuit) == (60.0, 40.0)


def test_the_feed_reads_the_days_average_price_in_rupees():
    from axon.stream import PriceStream

    s = PriceStream(lambda: None, ["101"])
    s._data({"token": "101", "exchange_timestamp": int(at(10, 0).timestamp() * 1000), "last_traded_price": 12345,
             "average_traded_price": 12100, "volume_trade_for_the_day": 10})
    assert s.builder.avg_price["101"] == 121.0
    assert s.builder.last("101", at(10, 0).date())[0] == 123.45


# ---------------------------------------------------------------- 2. one failed chunk costs only its stocks
class ChunkApi:
    def __init__(self, fail_first_n_calls_of=None, always_fail=False):
        self.calls = []
        self.fail = dict(fail_first_n_calls_of or {})  # chunk index -> failures left
        self.always_fail = always_fail

    def generateSession(self, *a):
        return {"status": True}

    def getMarketData(self, mode, tokens):
        chunk = int(tokens["NSE"][0]) // 50
        self.calls.append(chunk)
        if self.always_fail or self.fail.get(chunk, 0) > 0:
            self.fail[chunk] = self.fail.get(chunk, 0) - 1
            raise ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")
        rows = [{"symbolToken": t, "ltp": 100.0, "avgPrice": 99.0} for t in tokens["NSE"]]
        return {"status": True, "data": {"fetched": rows}}


def _client(api):
    return AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t", connect_factory=lambda: api)


INSTS = [Instrument(f"S{i}-EQ", str(i), "NSE") for i in range(150)]


def test_a_chunk_that_fails_twice_is_left_out_the_rest_are_priced():
    api = ChunkApi({1: 2})
    q = _client(api).get_quotes(INSTS)
    assert len(q) == 100 and "S60-EQ" not in q and "S10-EQ" in q and "S120-EQ" in q
    assert api.calls == [0, 1, 1, 2]


def test_a_chunk_that_fails_once_is_retried():
    api = ChunkApi({0: 1})
    assert len(_client(api).get_quotes(INSTS)) == 150 and api.calls == [0, 0, 1, 2]


def test_when_every_chunk_fails_the_request_fails():
    with pytest.raises(Exception, match="quotes failed"):
        _client(ChunkApi(always_fail=True)).get_quotes(INSTS)


def test_a_live_order_on_a_feed_price_checks_the_price_limits_first():
    c = _client(ChunkApi())
    c.verify_static_ip = lambda: None
    asked = []

    def limits(inst):
        asked.append(inst.symbol)
        return Quote(inst.symbol, 100.0, at(10, 0), upper_circuit=100.0, lower_circuit=80.0)

    c.get_quote = limits
    intent = OrderIntent(Part.INTRADAY, Mode.LIVE, A, Side.BUY, 1, 100.0)
    r = c.place(intent, Quote("AAA-EQ", 100.0, at(10, 0)))  # a feed price: no limits on it
    assert asked == ["AAA-EQ"] and not r.ok and "upper price limit" in r.message


# ---------------------------------------------------------------- 3. morning bars in the background
def test_after_a_late_start_the_scan_never_waits_for_morning_bars():
    base = Base(_bars(at(9, 15), 40))
    feed = FeedStub(at(10, 5), _bars(at(10, 5), 20, price=200.0))
    md = StreamingMarketData(base, lambda: feed)
    md.backfilling = lambda: True  # the background thread is running
    with pytest.raises(BarsPending):
        md.intraday_candles(A, at(10, 6))
    assert base.history == 0 and md.pending() == 1, "queued, not fetched inside the scan"
    with pytest.raises(BarsPending):
        md.intraday_candles(A, at(10, 11))
    assert md.pending() == 1, "asked again while waiting: queued once"
    assert md.fill_next(at(10, 12)) == "ok" and md.pending() == 0
    got = md.intraday_candles(A, at(10, 16))
    assert base.history == 1 and got[0].start == at(9, 15) and got[0].open == 100.0
    assert [c.open for c in got if c.start >= at(10, 5)][0] == 200.0


def test_a_refused_morning_goes_to_the_back_of_the_queue():
    base = Base(_bars(at(9, 15), 40))
    base.refuse = 1
    md = StreamingMarketData(base, lambda: FeedStub(at(10, 5)))
    md.backfilling = lambda: True
    for inst in (A, B):
        with pytest.raises(BarsPending):
            md.intraday_candles(inst, at(10, 6))
    assert md.fill_next(at(10, 7)) == "refused" and md.pending() == 2
    assert md.fill_next(at(10, 8)) == "ok"  # BBB-EQ, now first
    assert md.fill_next(at(10, 9)) == "ok" and md.pending() == 0
    assert md.fill_next(at(10, 10)) is None


def test_the_background_thread_fills_the_queue_and_stops():
    base = Base(_bars(at(9, 15), 40))
    md = StreamingMarketData(base, lambda: FeedStub(at(10, 5)))
    md.start_backfill(clock=lambda: at(10, 6), pace=0.01)
    try:
        with pytest.raises(BarsPending):
            md.intraday_candles(A, at(10, 6))
        deadline = time.monotonic() + 5
        while md.pending() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert md.pending() == 0 and base.history == 1
    finally:
        md.stop_backfill()
    assert not md.backfilling()


def test_without_the_background_thread_the_morning_is_fetched_inline():
    base = Base(_bars(at(9, 15), 40))
    md = StreamingMarketData(base, lambda: FeedStub(at(10, 5)))
    assert md.intraday_candles(A, at(10, 6)) and base.history == 1


def test_the_scan_moves_past_loading_stocks_without_pausing(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    real = data.intraday_candles

    def loading(inst, now):
        if inst.symbol in ("AAA-EQ", "BBB-EQ", "CCC-EQ"):
            raise BarsPending(f"{inst.symbol}: morning bars still loading")
        return real(inst, now)

    data.intraday_candles = loading
    pauses = []
    system.engine._sleep = pauses.append
    insts = system.engine.candidates(Part.INTRADAY)
    _, candles = system.engine._load(data, insts, at(10, 20), required=False, book="paper", intraday=True)
    assert pauses == [], "loading bars are not refusals"
    assert set(candles) == {"DDD-EQ"}
    status = system.engine._last_scan["status"]
    assert status["AAA-EQ"] == "missing_or_stale_data|morning bars still loading"
    row = [c for c in system.ledger.data_checks(at(10, 20).date(), failed_only=False)
           if c["check_name"] == SCAN_COVERAGE_CHECK][-1]
    assert row["detail"] == f"checked 1 of {len(insts)} (not reached: 3 morning bars loading)" and not row["ok"]


# ---------------------------------------------------------------- 4. coverage and the LIVE gate
def test_every_scan_records_how_many_stocks_it_reached(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    insts = system.engine.candidates(Part.INTRADAY)
    system.engine._load(data, insts, at(10, 20), required=False, book="paper", intraday=True)
    row = [c for c in system.ledger.data_checks(at(10, 20).date(), failed_only=False)
           if c["check_name"] == SCAN_COVERAGE_CHECK][-1]
    assert row["ok"] and row["detail"] == f"checked {len(insts)} of {len(insts)}"
    assert system.engine._last_coverage == (len(insts), len(insts))


def test_a_scan_stopped_by_its_budget_is_incomplete(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    clock = iter([0.0] + [1000.0] * 50)
    system.engine._monotonic = lambda: next(clock)
    insts = system.engine.candidates(Part.INTRADAY)
    system.engine._load(data, insts, at(10, 20), required=False, book="paper", intraday=True)
    row = [c for c in system.ledger.data_checks(at(10, 20).date(), failed_only=False)
           if c["check_name"] == SCAN_COVERAGE_CHECK][-1]
    assert not row["ok"] and row["detail"].startswith(f"checked 0 of {len(insts)} (not reached: {len(insts)} budget")


def _scans(ledger, day, ok, n):
    for k in range(n):
        ledger.record_data_check(day.replace(hour=10, minute=k), "paper", "*", SCAN_COVERAGE_CHECK, ok, "x")


def test_the_live_gate_needs_five_days_of_complete_scans(system, monkeypatch):
    from axon.evaluation import PassTest

    monkeypatch.setattr(modes, "pass_test", lambda *a, **k: PassTest(Part.INTRADAY, "paper", 60, 60, 1.0, 1.0,
                                                                      True, "ok", 0.5, 2.0))
    settings = dataclasses.replace(system.settings, static_ip="1.2.3.4")
    go = lambda: modes.change_mode(ledger=system.ledger, alerter=system.alerter, settings=settings,
                                   part=Part.INTRADAY, new_mode=Mode.LIVE, actor="shiva", now=at(9, 0),
                                   confirm="LIVE intraday")
    for k in range(4):
        _scans(system.ledger, at(10, 0) + timedelta(days=k), True, 10)
    with pytest.raises(modes.ModeChangeRefused, match="40 of 40 scans complete on the last 4 trading days"):
        go()
    _scans(system.ledger, at(10, 0) + timedelta(days=4), False, 10)
    cover = modes.scan_coverage(system.ledger)
    assert cover["days"] == 5 and cover["complete"] == 40 and not cover["passed"]
    _scans(system.ledger, at(10, 0) + timedelta(days=5), True, 60)  # the oldest day drops out
    cover = modes.scan_coverage(system.ledger)
    assert cover["passed"] and cover["share"] == pytest.approx(90 / 100)
