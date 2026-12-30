"""The owner's swing rule (30 Dec 2026): hold a stock while it keeps rising; once it is up 10%,
sell it when it falls back from its high; no half sale at the R target, no time stop on winners."""

from __future__ import annotations

import dataclasses
from datetime import datetime, time, timedelta

from axon.clock import IST, TradingCalendar
from axon.config import SwingRules
from axon.models import Candle, Part, Position, Quote
from axon.strategies.base import MarketView
from axon.strategies.swing_trend import SwingTrendStrategy

ENTRY = datetime(2026, 11, 2, 15, 15, tzinfo=IST)
NOW = datetime(2026, 12, 1, 15, 15, tzinfo=IST)  # 21 trading days after entry
OWNER = SwingRules(hold_winners=True, trail_start_pct=10.0, trail_pct=5.0, risk_pct=1.0)


def test_the_owners_rule_is_the_default():
    assert SwingRules() == OWNER


def _strategy(rules: SwingRules) -> SwingTrendStrategy:
    return SwingTrendStrategy(rules, TradingCalendar({}))


def _daily(closes):
    """Daily candles: 60 flat days at 100 before the entry, then `closes` from the entry day."""
    out, d = [], ENTRY.date() - timedelta(days=90)
    while d < ENTRY.date():
        if d.weekday() < 5:
            out.append(Candle(datetime.combine(d, time(9, 15), IST), 100, 101, 99, 100, 1e6))
        d += timedelta(days=1)
    d = ENTRY.date()
    for c in closes:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append(Candle(datetime.combine(d, time(9, 15), IST), c, c + 1, c - 1, c, 1e6))
        d += timedelta(days=1)
    return out


def _exits(rules, closes, price, target=115.0):
    pos = Position(1, "paper", Part.SWING, "AAA-EQ", "1", "NSE", 100, 100.0, ENTRY, 90.0, target)
    view = MarketView(NOW, {"AAA-EQ": Quote("AAA-EQ", price, NOW)}, {}, {"AAA-EQ": _daily(closes)}, decision=True)
    return [e.reason for e in _strategy(rules).exits([pos], view)]


def test_a_steadily_rising_stock_is_not_sold():
    rising = [100 + i for i in range(20)]  # 100 -> 119, past the old 115 target and the 15-day time stop
    assert _exits(OWNER, rising, 120.0) == []
    old = _exits(SwingRules(hold_winners=False, trail_start_pct=0.0), rising, 120.0)
    assert old and old[0].startswith("target hit"), "the old rules sold half at the target"


def test_up_to_110_then_a_steady_fall_sells_everything():
    path = [100, 103, 106, 110, 109, 108, 107]
    assert _exits(OWNER, path, 106.0) == [], "4% below the high: still held"
    got = _exits(OWNER, path, 104.0)
    assert len(got) == 1 and got[0].startswith("trail: 5.5% below the high 110.00")


def test_before_it_is_up_10_percent_the_usual_stop_and_time_stop_apply():
    flat = [100, 101, 102, 101, 100, 99, 100, 101, 100, 99, 100, 99, 98, 99, 98, 99, 98, 97, 98, 97]
    got = _exits(OWNER, flat, 97.5)
    assert got and got[0].startswith("time stop"), "a stock going nowhere is still sold after 15 days"
    assert _exits(OWNER, flat, 89.0)[0].startswith("stop-loss hit")


def test_the_20_day_average_version_of_the_trail():
    rules = dataclasses.replace(OWNER, trail_pct=0.0)
    path = [100, 104, 108, 111, 112, 112, 111, 110, 109, 108, 107, 106, 105, 104, 103, 102, 101, 100, 99, 98]
    got = _exits(rules, path, 97.0)
    assert got and got[0].startswith("trail: close under the 20-day average")


def test_a_20_percent_take_profit_sells_all_when_set():
    rules = dataclasses.replace(OWNER, take_profit_pct=20.0)
    assert _exits(rules, [100 + i for i in range(20)], 120.5)[0].startswith("take profit: up 20.5%")
