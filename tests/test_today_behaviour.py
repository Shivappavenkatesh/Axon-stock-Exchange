"""How stocks behave on the day (owner, 30 Dec 2026): the feed's bars carry the exchange's VWAP and
the day's volume, a late start checks stocks on them, stocks outside the lists that are moving
today go to the lab book only, every feed stock's day is saved, and the peer review lists the
day's top movers with the reason each was not bought."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

from axon.lab import BOOK
from axon.models import Candle, Instrument, Part
from axon.movers import MarketTape, Mover, at_upper_limit, find, pace, session_share
from axon.peer_review import movers_tally, top_movers
from axon.strategies.intraday_vwap import day_vwaps
from axon.stream import LATE_START_BARS, BarBuilder, BarsPending, StreamingMarketData
from tests.conftest import at
from tests.test_scan_fixes import A, Base, FeedStub, _bars

import pytest


# ---------------------------------------------------------------- the feed's bars
def test_feed_bars_carry_the_exchanges_vwap_and_the_days_volume():
    b = BarBuilder()
    b.on_tick("101", at(9, 16), 100.0, 1000)
    b.set_avg("101", at(9, 16), 99.5)
    b.on_tick("101", at(9, 21), 101.0, 1500)
    b.set_avg("101", at(9, 21), 100.2)
    bars = b.bars("101", at(9, 22).date())
    assert [(c.vwap, c.day_volume) for c in bars] == [(99.5, 1000), (100.2, 1500)]
    price, ts, prev, volume, vwap = b.day_stats(at(9, 22).date())["101"]
    assert (price, volume, vwap) == (101.0, 1500, 100.2)


# ---------------------------------------------------------------- 1. a late start
def _feed_bars(start, n, vwap=150.0):
    return [dataclasses.replace(c, vwap=vwap, day_volume=1000.0 * (k + 1))
            for k, c in enumerate(_bars(start, n, price=200.0))]


def test_a_late_start_checks_a_stock_on_the_feeds_bars_while_its_morning_loads():
    base = Base(_bars(at(9, 15), 40))
    feed = FeedStub(at(10, 0), _feed_bars(at(10, 0), 12))
    md = StreamingMarketData(base, lambda: feed)
    md.backfilling = lambda: True
    got = md.intraday_candles(A, at(10, 0) + timedelta(minutes=5 * LATE_START_BARS + 1))
    assert got and got[0].start == at(10, 0) and base.history == 0
    assert md.pending() == 1, "its morning bars still load in the background"
    assert "while loading 1" in md.request_stats()


def test_too_few_feed_bars_still_wait_for_the_morning():
    md = StreamingMarketData(Base(_bars(at(9, 15), 40)), lambda: FeedStub(at(10, 0), _feed_bars(at(10, 0), 12)))
    md.backfilling = lambda: True
    with pytest.raises(BarsPending):
        md.intraday_candles(A, at(10, 16))  # three closed bars


def test_the_strategy_uses_the_exchanges_vwap_only_for_bars_that_start_late():
    late = _feed_bars(at(10, 0), 8, vwap=150.0)
    assert day_vwaps(late) == [150.0] * 8
    full = _feed_bars(at(9, 15), 8, vwap=150.0)
    assert day_vwaps(full)[0] != 150.0, "bars from the open: VWAP computed from the bars, as researched"


# ---------------------------------------------------------------- 3. moving today
NAMES = {"1": ("HOT-EQ", "HOT LTD"), "2": ("COLD-EQ", "COLD LTD"), "3": ("ETF-RR", "A REIT"), "4": ("LISTED-EQ", "")}


def test_pace_is_against_the_normal_for_this_time_of_day():
    noon = at(12, 22)
    assert session_share(noon) == pytest.approx(187 / 375)
    assert pace(10e7, 4e7, noon) == pytest.approx(10e7 / (4e7 * 187 / 375))


def test_moving_today_needs_5_crore_and_5x_normal_and_skips_listed_and_non_shares():
    stats = {"1": (110.0, at(12, 0), 100.0, 1_000_000, 105.0),   # ₹10.5 cr today, normally ₹1 cr
             "2": (101.0, at(12, 0), 100.0, 1_000_000, 100.0),   # ₹10 cr, normally ₹10 cr: its usual pace
             "3": (50.0, at(12, 0), 45.0, 5_000_000, 48.0),      # a REIT
             "4": (110.0, at(12, 0), 100.0, 1_000_000, 105.0)}   # already on the list
    got = find(stats, NAMES, {"HOT-EQ": 1e7, "COLD-EQ": 10e7, "LISTED-EQ": 1e7}, at(12, 0), exclude={"LISTED-EQ"})
    assert [m.instrument.symbol for m in got] == ["HOT-EQ"]
    assert got[0].value == pytest.approx(10.5e7) and got[0].change_pct == pytest.approx(10.0)
    small = {"1": (110.0, at(12, 0), 100.0, 100_000, 105.0)}  # ₹1.05 cr: under ₹5 crore
    assert find(small, NAMES, {"HOT-EQ": 1e5}, at(12, 0)) == []


def test_a_stock_at_its_upper_limit_is_not_bought():
    assert at_upper_limit(119.0, 120.0) and not at_upper_limit(110.0, 120.0) and not at_upper_limit(110.0, None)


def _hot(system):
    hot = Instrument("HOT-EQ", "901", "NSE")
    system.data.set_climb("AAA-EQ")
    system.data.set_climb("HOT-EQ", start=500)
    plain = system.data.quotes
    system.data.quotes = lambda insts, now: {s: dataclasses.replace(q, upper_circuit=q.price * 1.2)
                                             for s, q in plain(insts, now).items()}
    system.engine.movers = lambda now, exclude: [m for m in [Mover(hot, "HOT LTD", 510.0, 450.0, 9e7, 1e7, 9.0)]
                                                 if m.instrument.symbol not in exclude]


def test_a_stock_moving_today_is_traded_by_paper_intraday_and_the_lab(system):
    """Owner, 31 Dec 2026: include the moving-today stocks in paper intraday."""
    _hot(system)
    res = system.engine.run_cycle(at(10, 20))
    paper = {p.symbol: p for p in system.ledger.open_positions("paper", Part.INTRADAY)}
    lab = {p.symbol for p in system.engine.lab.ledger.open_positions(BOOK, Part.INTRADAY)}
    assert "HOT-EQ" in paper and "HOT-EQ" in lab
    buy = [o for o in system.ledger.orders(book="paper") if o["symbol"] == "HOT-EQ"][0]
    assert "outside the list, moving today (9x normal)" in buy["reason"]
    assert any("moving today" in x for p in res.parts for x in p.lab)


def test_moving_today_switched_off_goes_to_the_lab_only(system):
    _hot(system)
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, intraday=dataclasses.replace(eng.s.intraday, movers=False))
    eng.run_cycle(at(10, 20))
    paper = {p.symbol for p in system.ledger.open_positions("paper", Part.INTRADAY)}
    lab = {p.symbol: p for p in eng.lab.ledger.open_positions(BOOK, Part.INTRADAY)}
    assert "HOT-EQ" not in paper and "HOT-EQ" in lab
    assert lab["HOT-EQ"].meta["paper"] == "outside the list, moving today"


def test_a_stock_at_its_upper_limit_is_not_taken_by_the_lab(system):
    hot = Instrument("HOT-EQ", "901", "NSE")
    system.data.set_climb("AAA-EQ")
    system.data.set_climb("HOT-EQ", start=500)
    plain = system.data.quotes
    system.data.quotes = lambda insts, now: {s: dataclasses.replace(q, upper_circuit=q.price)
                                             for s, q in plain(insts, now).items()}
    system.engine.movers = lambda now, exclude: [Mover(hot, "HOT LTD", 510.0, 450.0, 9e7, 1e7, 9.0)]
    system.engine.run_cycle(at(10, 20))
    assert "HOT-EQ" not in {p.symbol for p in system.engine.lab.ledger.open_positions(BOOK, Part.INTRADAY)}


# ---------------------------------------------------------------- 2. the day's tape
def test_the_tape_keeps_every_stocks_bars_and_day(tmp_path):
    tape = MarketTape(tmp_path / "market_tape.sqlite3")
    bars = _feed_bars(at(9, 15), 60)
    n = tape.save(at(9, 15).date(), [("HOT-EQ", bars)], [("HOT-EQ", 100.0, 230.0, 6e5, 150.0, 1e7)])
    assert n == 60
    day = tape.day(at(9, 15).date())
    assert day["HOT-EQ"]["close"] == 230.0 and day["HOT-EQ"]["normal_value"] == 1e7
    assert tape.price_at("HOT-EQ", at(9, 15).date(), 13 * 60) == bars[44].close  # the 12:55 bar


# ---------------------------------------------------------------- 5. top movers in the peer review
def test_top_movers_get_the_first_reason_they_were_not_bought(tmp_path):
    day = {"THIN-EQ": {"prev_close": 100, "close": 120, "day_volume": 1e5, "vwap": 110, "normal_value": 2e6},
           "LIMIT-EQ": {"prev_close": 100, "close": 115, "day_volume": 1e6, "vwap": 110, "normal_value": 9e7},
           "NOSIG-EQ": {"prev_close": 100, "close": 110, "day_volume": 1e6, "vwap": 105, "normal_value": 9e7},
           "LATE-EQ": {"prev_close": 100, "close": 108, "day_volume": 1e6, "vwap": 102, "normal_value": 9e7},
           "BUY-EQ": {"prev_close": 100, "close": 105, "day_volume": 1e6, "vwap": 102, "normal_value": 9e7},
           "FLAT-EQ": {"prev_close": 100, "close": 99, "day_volume": 1e6, "vwap": 99, "normal_value": 9e7}}
    rows = top_movers(day, n=5, bought={"BUY-EQ"}, on_list={"LIMIT-EQ", "NOSIG-EQ", "LATE-EQ", "BUY-EQ"},
                      surveillance=set(), lab_movers={"THIN-EQ"}, tier_b_min=5e7, limits={"LIMIT-EQ": 115.0},
                      decisions={"NOSIG-EQ": {"outcome": "strategy_rule_failed", "reason": "VWAP: price below VWAP"},
                                 "LATE-EQ": {"outcome": "strategy_rule_failed", "reason": "setup: no"}},
                      price_at_1pm=lambda s: 101.0 if s == "LATE-EQ" else None)
    by = {r["symbol"]: r for r in rows}
    assert [r["symbol"] for r in rows] == ["THIN-EQ", "LIMIT-EQ", "NOSIG-EQ", "LATE-EQ", "BUY-EQ"]
    assert by["THIN-EQ"]["reason"].startswith("normally trades too little") and "lab took it" in by["THIN-EQ"]["reason"]
    assert by["LIMIT-EQ"]["reason"] == "at its upper price limit"
    assert by["NOSIG-EQ"]["reason"].endswith("VWAP: price below VWAP")
    assert by["LATE-EQ"]["notes"] == ["most of the rise came after 13:00"]
    assert by["BUY-EQ"]["reason"] == "bought"
    tally = movers_tally(tmp_path, "paper", rows)
    assert tally["days"] == 1 and tally["reasons"]["bought"] == 1


def test_top_movers_show_how_much_rise_was_left_after_the_first_buy_cycle():
    from axon.peer_review import render_movers

    day = {"GAP-EQ": {"prev_close": 100, "close": 120, "day_volume": 1e6, "vwap": 118, "normal_value": 9e7},
           "RUN-EQ": {"prev_close": 100, "close": 115, "day_volume": 1e6, "vwap": 108, "normal_value": 9e7},
           "NOBAR-EQ": {"prev_close": 100, "close": 111, "day_volume": 1e6, "vwap": 105, "normal_value": 9e7}}
    at_0955 = {"GAP-EQ": 120.0, "RUN-EQ": 100.0}
    rows = top_movers(day, n=3, on_list=set(day), price_at_first_buy=lambda s: at_0955.get(s))
    by = {r["symbol"]: r for r in rows}
    assert by["GAP-EQ"]["left_after_first_buy"] == 0.0, "all of it came before a buy was possible"
    assert round(by["RUN-EQ"]["left_after_first_buy"], 6) == 15.0
    assert by["NOBAR-EQ"]["left_after_first_buy"] is None
    text = "\n".join(render_movers({"top_movers": rows}))
    assert "| left after 09:55 |" in text and "| GAP-EQ | +20.00% | +0.00% |" in text and "| NOBAR-EQ | +11.00% | - |" in text


# ---------------------------------------------------------------- how late prices arrive
def test_the_lag_meter_measures_arrival_delay_in_market_hours():
    from axon.stream import LagMeter, lag_line

    m = LagMeter()
    for k in range(90):
        m.add(at(10, 0), at(10, 0) + timedelta(milliseconds=200))
    for k in range(10):
        m.add(at(10, 0), at(10, 0) + timedelta(seconds=6))
    m.add(at(8, 0), at(8, 0) + timedelta(seconds=60))         # pre-open: not counted
    m.add(at(10, 0), at(10, 0) - timedelta(seconds=3))        # stamped after this PC's time
    r = m.report()
    assert r["prices"] == 100 and r["median_s"] == 0.25 and r["p99_s"] > 5 and r["over_5s_pct"] == 10.0
    assert r["early"] == 1 and "check the clock" in lag_line(r)
    assert m.report()["prices"] == 0, "the window resets when reported"
    assert m.day_report()["prices"] == 100, "the day keeps counting"


def test_every_feed_price_is_measured():
    from axon.stream import PriceStream

    s = PriceStream(lambda: None, ["101"], clock=lambda: at(10, 0) + timedelta(milliseconds=300))
    s._data({"token": "101", "exchange_timestamp": int(at(10, 0).timestamp() * 1000), "last_traded_price": 10000,
             "volume_trade_for_the_day": 10})
    assert s.builder.lag.report()["prices"] == 1
