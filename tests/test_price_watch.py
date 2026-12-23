"""The price watch (axon/price_watch.py): stops and targets checked on every live price, the
Trading agent's quick exit, and the Nifty sharp-move message (information only)."""

from __future__ import annotations

from datetime import timedelta

from axon.models import Instrument, Mode, Part, Quote
from axon.price_watch import Level, PriceWatch
from axon.stream import BarBuilder
from tests.conftest import at

INST = Instrument("AAA-EQ", "1", "NSE")


def _watch(alerts=None):
    fired = []
    w = PriceWatch(lambda syms, ts: fired.append((syms, ts)),
                   (lambda text, ts, key: alerts.append(text)) if alerts is not None else None)
    return w, fired


def test_a_crossed_stop_or_target_fires_once_then_waits():
    w, fired = _watch()
    w.set_levels([("1", Level("AAA-EQ", 95.0, 110.0))])
    w.on_tick("1", at(10, 0), 100.0)
    w.on_tick("2", at(10, 0), 1.0)  # a stock not held
    assert fired == []
    w.on_tick("1", at(10, 1), 94.9)
    w.on_tick("1", at(10, 1).replace(second=30), 94.0)  # inside a minute: not again
    assert [f[0] for f in fired] == [["AAA-EQ"]]
    w.on_tick("1", at(10, 2).replace(second=5), 93.0)
    assert len(fired) == 2
    w.set_levels([("1", Level("AAA-EQ", 90.0, 110.0))])  # new levels: checked against at once
    w.on_tick("1", at(10, 2).replace(second=6), 93.0)
    assert len(fired) == 2
    w.on_tick("1", at(10, 3), 111.0)
    assert len(fired) == 3
    assert w.latest("AAA-EQ", at(10, 3)) == 111.0
    assert w.latest("AAA-EQ", at(10, 5)) is None  # stale: the cycle takes over


def test_no_check_outside_market_hours():
    w, fired = _watch()
    w.set_levels([("1", Level("AAA-EQ", 95.0, None))])
    w.on_tick("1", at(9, 10), 90.0)
    w.on_tick("1", at(15, 35), 90.0)
    assert fired == []


def test_a_sharp_nifty_move_sends_one_message_and_trades_nothing():
    alerts = []
    w, fired = _watch(alerts)
    t = at(11, 0)
    w.on_tick("99926000", t, 24000.0)
    w.on_tick("99926000", t + timedelta(minutes=2), 23900.0)  # -0.4%: nothing
    assert alerts == []
    w.on_tick("99926000", t + timedelta(minutes=4), 23700.0)  # -1.25% from the 5-minute high
    w.on_tick("99926000", t + timedelta(minutes=5), 23650.0)  # same fall: no second message
    assert len(alerts) == 1 and "fell 1.2%" in alerts[0] and "Information only" in alerts[0]
    assert fired == []
    # a slow drift (over far more than 5 minutes) is not a sharp move
    w2, _ = _watch(alerts2 := [])
    for k in range(30):
        w2.on_tick("99926000", t + timedelta(minutes=k), 24000.0 * (1 - 0.001 * k))
    assert alerts2 == []


def test_the_feed_hands_every_price_to_its_listeners():
    b = BarBuilder()
    seen = []
    b.listeners.append(lambda token, ts, price: seen.append((token, price)))
    b.on_tick("7", at(10, 0), 101.5, 1000)
    b.on_tick("7", at(10, 0), 0.0)  # no price: ignored
    assert seen == [("7", 101.5)]
    assert b.bars("7", at(10, 0).date())  # the bar is still built


def _held(system, stop=95.0, target=110.0, part=Part.INTRADAY):
    system.ledger.set_mode(part, Mode.PAPER, at(9, 0), "test")
    now = at(10, 30)
    system.engine._place_buy(part, Mode.PAPER, INST, 10, 100.0, Quote(INST.symbol, 100.0, now), now,
                             stop=stop, target=target, reason="test buy")
    w, fired = _watch()
    system.engine.price_watch = w
    system.engine.refresh_watch()
    return w, fired


def test_the_watch_learns_the_levels_of_held_positions(system):
    w, _ = _held(system)
    assert w.watched() == 1
    levels = dict(system.engine.watch_levels())
    assert levels["1"] == Level("AAA-EQ", 95.0, None)  # stops only: targets wait for the cycle


def test_quick_exit_sells_at_the_live_price_through_risk_and_compliance(system):
    w, fired = _held(system)
    t = at(10, 41)
    w.on_tick("1", t, 94.5)
    assert fired and fired[0][0] == ["AAA-EQ"]
    out = system.engine.quick_exits(t, ["AAA-EQ"])
    assert len(out) == 1 and out[0].startswith("SELL 10 AAA-EQ") and "[price watch]" in out[0]
    assert system.ledger.open_positions("paper") == []
    order = system.ledger.orders(book="paper")[-1]
    assert order["reason"].startswith("stop-loss hit (94.50 <= 95.00)")
    kinds = [m["kind"] for m in system.ledger.messages(ref=order["proposal_id"])]
    assert "risk.verdict" in kinds and "compliance.verdict" in kinds
    assert w.watched() == 0  # sold: no longer watched


def test_quick_exit_does_nothing_on_a_stale_or_uncrossed_price(system):
    w, _ = _held(system)
    w.on_tick("1", at(10, 41), 99.0)  # not crossed: price recorded, no exit due
    assert system.engine.quick_exits(at(10, 41), ["AAA-EQ"]) == []
    assert system.engine.quick_exits(at(10, 50), ["AAA-EQ"]) == []  # price 9 min old
    assert len(system.ledger.open_positions("paper")) == 1


def test_a_swing_stop_is_watched_and_its_target_left_to_the_cycle(system):
    w, fired = _held(system, stop=90.0, target=105.0, part=Part.SWING)
    w.on_tick("1", at(11, 0), 106.0)  # past the target: no instant check
    assert fired == []
    w.on_tick("1", at(11, 1), 89.5)
    assert fired
    out = system.engine.quick_exits(at(11, 1), ["AAA-EQ"])
    assert out and out[0].startswith("SELL 10 AAA-EQ")
    assert system.ledger.open_positions("paper") == []


def test_the_trading_agent_runs_quick_exits_when_told(system):
    from axon.scheduler import Scheduler

    Scheduler(system, clock=lambda: at(10, 41))
    w, _ = _held(system)
    w.trigger = lambda syms, ts: system.agents.tell("data", "trading", "quick_exits", {"symbols": syms})
    w.on_tick("1", at(10, 41), 94.0)  # inline hub: runs at once
    assert system.ledger.open_positions("paper") == []


def test_the_nifty_rides_on_the_last_connection():
    from axon.stream import FeedGroup

    g = FeedGroup.of(lambda: None, [str(k) for k in range(1000)], extra=["99926000"])
    assert [len(s.tokens) for s in g.streams] == [500, 501]
    assert "99926000" in g.streams[-1].tokens
