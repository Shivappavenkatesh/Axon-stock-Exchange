"""30 Nov 2026: Tech Mahindra's 1:1 bonus halved its price overnight; Axon read it as a crash
through the stop and sold, booking a false loss of ₹5.15 lakh. Also that day: the disk filled
up and a failed ledger write crashed the scheduler from inside its own error handler."""

from __future__ import annotations

from datetime import timedelta

import pytest

from axon.alerts import Alerter
from axon.corporate_actions import adjust_candles, big_move, detect
from axon.models import Candle, Mode, Part
from tests.conftest import MONDAY, at


def test_detects_the_techm_bonus():
    adj = detect(1815.40, 904.50)
    assert adj is not None and adj.qty_num == 2 and adj.qty_den == 1
    assert detect(1000, 201).qty_num == 5          # bonus 4:1 or split 1:5
    assert detect(1000, 668).label == "bonus 1:2"


@pytest.mark.parametrize("prev,price", [(1000, 980), (1000, 800), (1000, 700), (1000, 560), (1000, 1500)])
def test_ordinary_or_unmatched_moves_are_not_adjusted(prev, price):
    assert detect(prev, price) is None


def test_big_unmatched_move_is_flagged():
    assert big_move(1000, 700) and not big_move(1000, 900)


def _hold_techm(system):
    ledger = system.ledger
    ledger.set_mode(Part.INTRADAY, Mode.OFF, at(8, 0), "test")
    ledger.set_mode(Part.SWING, Mode.PAPER, at(8, 0), "test")
    ledger.record_cash_flow("paper", "deposit", 9_000_000, at(8, 0))
    pid = ledger.open_position(ts=at(9, 30) - timedelta(days=4), book="paper", part=Part.SWING, symbol="AAA-EQ",
                               token="1", exchange="NSE", quantity=538, price=1857.93, costs=1209.31,
                               stop=1730.85, target=2109.30, meta={"original_quantity": 538})
    ledger.update_marks({"AAA-EQ": 1815.40}, book="paper")
    return pid


def test_bonus_adjusts_the_position_instead_of_selling(system):
    pid = _hold_techm(system)
    nav_before = system.ledger.nav("paper")
    system.data.price_override["AAA-EQ"] = 904.50
    system.engine.run_cycle(at(9, 20))
    pos = {p.id: p for p in system.ledger.open_positions("paper")}[pid]
    assert pos.quantity == 1076
    assert pos.entry_price == pytest.approx(928.965) and pos.stop == pytest.approx(865.425)
    assert pos.target == pytest.approx(1054.65)
    assert pos.meta["original_quantity"] == 1076
    assert not [o for o in system.ledger.orders() if o["side"] == "SELL"]
    # the book lost what the stock really moved (1815.40 -> 2 x 904.50), not half its value
    assert system.ledger.nav("paper") == pytest.approx(nav_before - 538 * (1815.40 - 2 * 904.50), abs=1)
    assert any("bonus 1:1" in m and "not sold" in m for m in system.sent)
    # the next cycle sees an ordinary price: nothing more happens
    system.data.price_override["AAA-EQ"] = 905.0
    system.engine.run_cycle(at(9, 25))
    assert {p.id: p for p in system.ledger.open_positions("paper")}[pid].quantity == 1076


def test_a_real_crash_still_hits_the_stop(system):
    pid = _hold_techm(system)
    system.data.price_override["AAA-EQ"] = 1300.0  # -28%: no bonus ratio
    system.engine.run_cycle(at(9, 20))
    assert pid not in {p.id for p in system.ledger.open_positions("paper")}
    assert any("matches no bonus or split" in m for m in system.sent)


def test_old_daily_candles_are_put_on_the_new_scale():
    day = MONDAY.replace(hour=9, minute=15)
    candles = [Candle(day - timedelta(days=3), 1800, 1820, 1790, 1810, 100), Candle(day, 905, 910, 900, 904, 300)]
    out = adjust_candles(candles, [{"ts": day.isoformat(), "price_factor": 0.5}])
    assert out[0].close == 905 and out[0].volume == 200 and out[1] == candles[1]


def test_disk_full_does_not_mask_the_error(system):
    ledger = system.ledger
    ledger._conn.execute("BEGIN IMMEDIATE")
    ledger._conn.execute("ROLLBACK")  # the state SQLite leaves after a failed COMMIT
    with pytest.raises(RuntimeError, match="disk is full"):
        with ledger.tx():
            ledger._conn.execute("ROLLBACK")  # SQLite rolled back already
            raise RuntimeError("database or disk is full")


def test_an_alert_goes_out_when_the_ledger_cannot_store_it():
    class FullLedger:
        def record_alert(self, *a):
            raise OSError("database or disk is full")

    sent = []
    a = Alerter(FullLedger(), sender=sent.append)
    assert a.send("Scheduler error", MONDAY, key="tick:1")
    assert not a.send("Scheduler error", MONDAY, key="tick:1")  # no repeat every tick
    assert sent == ["Scheduler error"]


def test_low_disk_is_reported(system):
    system.engine._free_gb = lambda path: 0.26
    system.engine.run_cycle(at(10, 20))
    assert any("Disk space critically low: 0.26 GB" in m for m in system.sent)
