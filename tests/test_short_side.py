"""The short side of research/short_side.py is the long rules mirrored."""

from __future__ import annotations

from datetime import timedelta

from axon.config import load_settings
from axon.costs import CostModel
from research.short_side import Book, book_trade, negate, regimes_by_day, short_trades
from axon.models import Candle
from tests.conftest import MONDAY, climb


def test_a_steady_fall_gives_profitable_shorts_with_the_stop_above():
    r = load_settings().intraday
    falling = climb(MONDAY, start=1200.0, step=-2.0)
    trades = short_trades("AAA-EQ", MONDAY.date(), falling, "no-trail-no-target", r)
    assert trades, "a steady fall below VWAP is a short entry"
    t = trades[0]
    assert t.stop > t.entry > t.exit > 0
    b = Book()
    book_trade(b, t, "short", 1e10, load_settings(), CostModel(load_settings().costs))
    assert b.gross_pct[0] > 0 and b.net_pct[0] < b.gross_pct[0]


def test_negate_mirrors_high_and_low():
    c = Candle(MONDAY, 100.0, 105.0, 95.0, 102.0, 10)
    n = negate([c])[0]
    assert (n.open, n.high, n.low, n.close) == (-100.0, -95.0, -105.0, -102.0)


def test_market_type_uses_only_the_previous_close_and_todays_open():
    days = [Candle(MONDAY - timedelta(days=300 - i), 100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i, 1) for i in range(250)]
    days.append(Candle(MONDAY, 360.0, 400.0, 1.0, 1.0, 1))  # opens above 349, crashes to 1 at the close
    tags = regimes_by_day(days)[MONDAY.date()]
    assert "bull" in tags and "gap up" in tags, "today's close is not known before today's entries"
