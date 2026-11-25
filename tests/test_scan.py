"""The intraday scan: one batch of quotes, then 5-minute candles only for stocks near VWAP."""

from __future__ import annotations

from axon.broker.angel_one import AngelOneClient
from axon.models import Instrument, Part
from tests.conftest import MONDAY, SYMBOLS, at


def test_candles_are_fetched_only_for_stocks_near_their_vwap(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    data.vwap_override["BBB-EQ"] = 5000.0  # far below the day's average: cannot be above VWAP
    engine = system.engine
    now = at(10, 20)
    insts = engine.candidates(Part.INTRADAY)
    quotes, candles = engine._load(data, insts, now, required=False, book="paper", intraday=True)
    assert data.batch_calls == 1, "one batch of quotes for all candidates"
    assert "BBB-EQ" not in data.candle_requests and "BBB-EQ" not in candles
    assert set(candles) == {s for s in SYMBOLS if s != "BBB-EQ"}
    assert all(quotes[s].vwap for s in candles)


def test_the_strongest_stocks_get_their_candles_first(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    price = {s: data.quote(i, at(10, 20)).price for s, i in
             ((i.symbol, i) for i in system.engine.candidates(Part.INTRADAY))}
    for s, pct in {"AAA-EQ": 0.1, "BBB-EQ": 2.0, "CCC-EQ": 1.0, "DDD-EQ": 0.5}.items():
        data.vwap_override[s] = price[s] / (1 + pct / 100)
    system.engine._load(data, system.engine.candidates(Part.INTRADAY), at(10, 20), required=False,
                        book="paper", intraday=True)
    assert data.candle_requests == ["BBB-EQ", "CCC-EQ", "DDD-EQ", "AAA-EQ"]


def test_a_failed_batch_falls_back_to_one_stock_at_a_time(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    data.quotes = None  # a source without batch quotes
    quotes, candles = system.engine._load(data, system.engine.candidates(Part.INTRADAY), at(10, 20),
                                          required=False, book="paper", intraday=True)
    assert set(candles) == set(SYMBOLS)


class FakeQuotesApi:
    def __init__(self):
        self.requests = []

    def generateSession(self, *a):
        return {"status": True}

    def getMarketData(self, mode, tokens):
        self.requests.append(tokens)
        rows = [{"symbolToken": t, "ltp": 100.0 + int(t), "avgPrice": 99.0, "upperCircuit": 0,
                 "exchFeedTime": "23-Nov-2026 10:20:05"} for t in tokens["NSE"] if t != "7"]
        return {"status": True, "data": {"fetched": rows, "unfetched": []}}


def test_angel_one_prices_fifty_stocks_per_request():
    api = FakeQuotesApi()
    c = AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t", connect_factory=lambda: api)
    insts = [Instrument(f"S{i}-EQ", str(i), "NSE") for i in range(76)]
    q = c.get_quotes(insts)
    assert [len(r["NSE"]) for r in api.requests] == [50, 26]
    assert len(q) == 75 and "S7-EQ" not in q, "a stock Angel One does not return is left out"
    assert q["S3-EQ"].price == 103.0 and q["S3-EQ"].vwap == 99.0 and q["S3-EQ"].upper_circuit is None
