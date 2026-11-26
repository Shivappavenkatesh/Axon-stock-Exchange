"""The intraday scan: one batch of quotes, then 5-minute candles only for stocks near VWAP."""

from __future__ import annotations

from axon.broker.angel_one import AngelOneClient
from axon.engine import SCAN_GIVE_UP_AFTER, SCAN_PAUSE_SECONDS
from axon.market_data import DataUnavailable
from axon.models import Instrument, Mode, Part
from tests.conftest import SYMBOLS, at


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


# ---------------------------------------------------------------- 26 Nov 2026: refusals in runs
def _held(system, symbol="AAA-EQ", entry=at(10, 0), price=1000.0, stop=900.0, target=1100.0):
    return system.ledger.open_position(ts=entry, book="paper", part=Part.INTRADAY, symbol=symbol, token="1",
                                       exchange="NSE", quantity=100, price=price, costs=0.0, stop=stop,
                                       target=target)


def _intraday(result):
    return next(p for p in result.parts if p.part == "intraday")


def test_refused_candles_for_a_held_position_do_not_skip_its_exits(system):
    """14 cycles were skipped on 26 Nov because a held stock's history was refused; the stop
    must still be checked on the quote."""
    _held(system)
    system.data.refuse_candles.add("AAA-EQ")
    system.data.price_override["AAA-EQ"] = 890.0  # below the stop
    intr = _intraday(system.engine.run_cycle(at(14, 0)))
    assert intr.status == "ok"
    assert len(intr.exits) == 1 and "stop-loss" in intr.exits[0]
    checks = system.ledger.data_checks(at(14, 0).date())
    assert any(c["symbol"] == "AAA-EQ" and "exits checked on the quote" in c["detail"] for c in checks)


def test_the_forced_exit_runs_on_time_without_candles(system):
    _held(system)
    system.data.refuse_candles.add("*")
    system.data.price_override["AAA-EQ"] = 1010.0
    intr = _intraday(system.engine.run_cycle(at(14, 45)))
    assert intr.status == "ok" and len(intr.exits) == 1 and "forced exit" in intr.exits[0]


def test_without_candles_the_trail_uses_the_quotes_vwap(system):
    _held(system, entry=at(10, 0))
    system.data.refuse_candles.add("AAA-EQ")
    system.data.price_override["AAA-EQ"] = 1010.0
    system.data.vwap_override["AAA-EQ"] = 1020.0  # price under the exchange's VWAP
    intr = _intraday(system.engine.run_cycle(at(13, 30)))
    assert len(intr.exits) == 1 and "below VWAP on the quote" in intr.exits[0]


def test_the_quote_trail_waits_a_full_candle_after_entry(system):
    _held(system, entry=at(13, 28))
    system.data.refuse_candles.add("AAA-EQ")
    system.data.price_override["AAA-EQ"] = 1010.0
    system.data.vwap_override["AAA-EQ"] = 1020.0
    assert _intraday(system.engine.run_cycle(at(13, 30))).exits == []


def test_held_candles_are_not_retried(system):
    _held(system)
    seen = []
    system.data.patient = True

    def candles(inst, now):
        seen.append(system.data.patient)
        raise DataUnavailable("Access denied because of exceeding access rate")

    system.data.intraday_candles = candles
    system.data.price_override["AAA-EQ"] = 1000.0
    system.engine.run_cycle(at(14, 0))
    assert seen and seen[0] is False, "a held stock's history is asked once, without the 35-second retries"
    assert system.data.patient is True


def test_the_scan_pauses_on_refusals_then_gives_up(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    data.refuse_candles.add("*")
    pauses = []
    system.engine._sleep = pauses.append
    insts = system.engine.candidates(Part.INTRADAY) * 3  # enough candidates to reach the give-up point
    system.engine._load(data, insts, at(10, 20), required=False, book="paper", intraday=True)
    assert pauses == [SCAN_PAUSE_SECONDS, SCAN_PAUSE_SECONDS]
    assert len(data.candle_requests) == SCAN_GIVE_UP_AFTER
    stop = [c for c in system.ledger.data_checks(at(10, 20).date()) if c["check_name"] == "scan"]
    assert stop and f"{SCAN_GIVE_UP_AFTER} refusals in a row" in stop[-1]["detail"]


def test_a_refusal_records_the_brokers_reason(system):
    data = system.data
    for s in SYMBOLS:
        data.set_climb(s)
    data.refuse_candles.add("BBB-EQ")
    system.engine._sleep = lambda s: None
    system.engine._load(data, system.engine.candidates(Part.INTRADAY), at(10, 20), required=False,
                        book="paper", intraday=True)
    bbb = [c for c in system.ledger.data_checks(at(10, 20).date()) if c["symbol"] == "BBB-EQ"]
    assert bbb and "exceeding access rate" in bbb[0]["detail"]


def test_angel_one_counts_its_history_requests():
    class Api(FakeQuotesApi):
        def getCandleData(self, params):
            return {"status": True, "data": []}

    c = AngelOneClient(api_key="k", client_id="c", pin="p", totp_secret="t", connect_factory=lambda: Api())
    c.candle_rate = type("NoWait", (), {"wait": lambda self: None})()
    for _ in range(3):
        c.get_candles(Instrument("A-EQ", "1", "NSE"), "FIVE_MINUTE", at(9, 15), at(10, 0))
    assert c.history_stats() == "history requests: 3 in the last minute, 3 in the last hour, 3 today"


def test_a_squeezed_buy_is_skipped_not_bought_as_a_token(system):
    """26 Nov: the swing money was nearly all in use and Axon bought 1 HEROMOTOCO share."""
    from axon.models import Signal

    engine = system.engine
    inst = engine.candidates(Part.INTRADAY)[0]
    engine.risk.sleeve_room = lambda book, part, capital: 1500.0  # room for one share at 1000
    sig = Signal(Part.INTRADAY, inst, 1000.0, 990.0, 1020.0, 1.0, "test")
    brakes = engine.risk.evaluate_brakes("paper", at(10, 20))
    out = engine._enter(sig, Mode.PAPER, at(10, 20), brakes, {})
    assert out.startswith("skip") and "nearly all in use" in out
    assert system.ledger.open_positions("paper") == []


def test_secrets_are_masked_in_logs():
    """Made-up values in the shapes the Telegram and SmartAPI libraries print."""
    from axon.logs import redact

    line = ("POST /bot1234567890:FAKEtokenFAKEtokenFAKEtoken_xyz/sendMessage Headers: "
            "{'X-PrivateKey': 'fakeKEY1', 'Authorization': 'Bearer eyJfakeheader0.eyJfakebody.sig', "
            "'X-MACAddress': '00:11:22:33:44:55'}")
    out = redact(line)
    for secret in ("FAKEtoken", "fakeKEY1", "eyJfake", "00:11:22"):
        assert secret not in out
    assert "'X-PrivateKey': '<hidden>'" in out
