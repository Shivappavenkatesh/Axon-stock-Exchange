"""The owner's daily target (15 Dec 2026): once a part's P&L for the day reaches
daily_profit_lock_pct of its allocation, its positions are sold and it stops for the day."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

from axon.models import Mode, Part
from tests.conftest import MONDAY, at
from tests.test_parts import WEDNESDAY, daily_trend, swing_positions

THURSDAY = WEDNESDAY + timedelta(days=1)


def lock_at(system, part: Part, pct: float) -> None:
    s = system.engine.risk.s
    group = "intraday" if part is Part.INTRADAY else "swing"
    system.engine.risk.s = dataclasses.replace(
        s, **{group: dataclasses.replace(getattr(s, group), daily_profit_lock_pct=pct)})


def test_lock_is_on_at_5pct_and_per_trade_take_profit_is_off(system):
    assert system.settings.intraday.daily_profit_lock_pct == 5.0
    assert system.settings.swing.daily_profit_lock_pct == 5.0
    assert system.settings.swing.take_profit_pct == 0 and system.settings.intraday.take_profit_pct == 0


def test_intraday_sells_and_stops_for_the_day_at_its_daily_target(system):
    lock_at(system, Part.INTRADAY, 1.0)  # 1% of the ₹1 lakh intraday allocation = ₹1,000
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    pos = system.ledger.open_positions("paper", Part.INTRADAY)[0]
    system.data.price_override["AAA-EQ"] = pos.entry_price + 600 / pos.quantity  # +₹600: not yet
    system.engine.run_cycle(at(10, 25))
    assert system.ledger.open_positions("paper", Part.INTRADAY)
    assert not system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())

    system.data.price_override["AAA-EQ"] = pos.entry_price + 1_500 / pos.quantity
    system.engine.run_cycle(at(10, 30))
    assert system.ledger.open_positions("paper", Part.INTRADAY) == []
    assert system.engine.risk.profit_locked("paper", Part.INTRADAY, MONDAY.date())
    assert any("daily profit target reached" in m for m in system.sent)
    assert not any("loss limit" in m for m in system.sent), "not reported as the loss stop"

    system.data.set_climb("BBB-EQ")
    system.engine.run_cycle(at(10, 35))
    assert not [o for o in system.ledger.orders() if o["symbol"] == "BBB-EQ" and o["side"] == "BUY"]


def test_swing_counts_only_todays_move_and_sells_everything_at_its_target(system):
    system.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    system.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    system.data.daily["AAA-EQ"] = daily_trend()
    system.data.price_override["AAA-EQ"] = system.data.daily["AAA-EQ"][-1].high + 12
    lock_at(system, Part.SWING, 0.5)  # 0.5% of the ₹2 lakh swing allocation = ₹1,000
    system.engine.run_cycle(at(15, 15))
    p = swing_positions(system)[0]
    up = lambda pct: round(p.entry_price * (1 + pct / 100), 2)  # noqa: E731

    system.data.price_override["AAA-EQ"] = up(3)  # ₹885 today: under the target
    system.engine.run_cycle(at(10, 0, WEDNESDAY))
    assert swing_positions(system)
    system.data.price_override["AAA-EQ"] = up(5)  # ₹1,475 since entry, but only ₹590 today
    system.engine.run_cycle(at(10, 0, THURSDAY))
    assert swing_positions(system), "gains from earlier days are not today's"

    system.data.price_override["AAA-EQ"] = up(7)  # ₹1,180 today
    system.engine.run_cycle(at(10, 5, THURSDAY))
    assert swing_positions(system) == []
    closed = system.ledger.closed_positions("paper", Part.SWING)
    assert closed[0]["exit_reason"].startswith("daily profit target reached")
    assert system.engine.risk.profit_locked("paper", Part.SWING, THURSDAY.date())


def test_an_earlier_holding_of_the_same_stock_does_not_set_todays_reference(system):
    """Found in the backtest: a stock bought at 15:15 has no mark that day, and the lock read a
    months-old mark from an earlier holding as 'yesterday', counting weeks of gains as today's."""
    system.ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    system.ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    system.ledger.update_marks({}, book="paper")
    with system.ledger.tx() as conn:  # an old holding's mark, far below today's price
        conn.execute("INSERT INTO marks(ts, book, symbol, price) VALUES (?,?,?,?)",
                     ("2026-06-01T15:15:00+05:30", "paper", "AAA-EQ", 500.0))
    system.data.daily["AAA-EQ"] = daily_trend()
    system.data.price_override["AAA-EQ"] = system.data.daily["AAA-EQ"][-1].high + 12
    lock_at(system, Part.SWING, 0.5)
    system.engine.run_cycle(at(15, 15))
    p = swing_positions(system)[0]
    system.data.price_override["AAA-EQ"] = round(p.entry_price * 1.01, 2)  # ₹295 today
    system.engine.run_cycle(at(9, 20, WEDNESDAY))
    assert swing_positions(system), "the old ₹500 mark must not make today look like +₹14,000"
    assert system.engine.risk.day_pnl("paper", Part.SWING, at(9, 20, WEDNESDAY)) < 1_000
