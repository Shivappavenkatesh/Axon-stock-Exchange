"""Owner, 24 Dec 2026: the money limits are LIVE values. In paper they alert but never stop trading."""
from __future__ import annotations

import dataclasses

import pytest

from axon.context import build
from axon.market_filter import FilterState
from axon.models import Part
from tests.conftest import MONDAY, SYMBOLS, FakeData, RecordingBroker, at


@pytest.fixture
def paper(tmp_settings):
    s = dataclasses.replace(tmp_settings, paper_money_stops=False,  # the old paper behaviour, before the charter
                            paper_equals_live=False)
    data, sent = FakeData(), []
    ax = build(s, alert_sender=sent.append, real_data=data, live_broker=RecordingBroker())
    ax.engine._filter_override = lambda part, now: FilterState(True, "test: filter open")
    ax.engine._sleep = lambda seconds: None
    ax.engine._free_gb = lambda path: 100.0
    ax.ledger.record_cash_flow("paper", "deposit", 1_000_000, MONDAY.replace(hour=8))
    for sym in SYMBOLS:
        ax.ledger.save_adtv(sym, MONDAY.date(), 1e10)
    ax.data, ax.sent = data, sent
    return ax


def test_default_is_paper_keeps_trading():
    from axon.config import Settings
    assert {f.name: f.default for f in dataclasses.fields(Settings)}["paper_money_stops"] is False


def test_paper_intraday_passes_the_loss_limit_and_keeps_trading(paper):
    paper.data.set_climb("AAA-EQ")
    paper.engine.run_cycle(at(10, 20))
    pos = paper.ledger.open_positions("paper")[0]
    paper.data.price_override["AAA-EQ"] = pos.entry_price - 12_000 / pos.quantity  # a loss over 1% of capital
    paper.engine.run_cycle(at(10, 25))
    assert not paper.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    assert any("LIVE would stop here; paper keeps trading" in m for m in paper.sent)


def test_brakes_do_not_stop_paper_but_still_apply_live(paper):
    risk = paper.engine.risk
    assert not risk.money_stops_apply("paper")
    assert risk.money_stops_apply("live")
    locked = risk._state(16.0, 15.0, True)
    free = risk.unbraked(locked)
    assert free.entries_allowed and not free.close_satellites and free.risk_multiplier == 1.0
    assert free.drawdown_pct == 16.0


def test_a_paper_alarm_stop_lifts_itself_after_the_all_clear_but_live_waits(paper):
    """Backlog 6: 24 Dec 2026 one slow cycle stopped paper swing and intraday from 09:45."""
    from datetime import timedelta

    from axon.scheduler import Scheduler

    day = MONDAY.date()
    clock = {"t": at(9, 45)}
    paper.agents.clock = lambda: clock["t"]
    sched = Scheduler(paper, clock=lambda: clock["t"])
    paper.agents.alarm("supervisor", "Trading did not finish cycle within 600 s", key="slow")
    paper.ledger.halt_part_for_day("live", Part.SWING, day, at(9, 45), "alarm: Trading did not finish cycle")
    assert paper.ledger.is_halted("paper", Part.INTRADAY, day)

    clock["t"] = at(9, 50)  # the alarm is 5 minutes old: no all-clear yet
    sched._auto_clear_paper(paper.agents, clock["t"])
    assert paper.ledger.is_halted("paper", Part.INTRADAY, day)

    clock["t"] = at(9, 45) + timedelta(minutes=11)
    sched._auto_clear_paper(paper.agents, clock["t"])
    assert not paper.ledger.is_halted("paper", Part.INTRADAY, day)
    assert not paper.ledger.is_halted("paper", Part.SWING, day)
    assert paper.ledger.is_halted("live", Part.SWING, day), "LIVE waits for the owner's /clear"
    assert any("Paper trading resumed at 09:56" in m for m in paper.sent)


def test_paper_alarm_auto_clear_can_be_turned_off(paper):
    import dataclasses as dc

    from axon.scheduler import Scheduler
    paper.settings = dc.replace(paper.settings, paper_alarm_auto_clear=False)
    paper.ledger.halt_part_for_day("paper", Part.SWING, MONDAY.date(), at(9, 45), "alarm: test")
    Scheduler(paper, clock=lambda: at(11, 0))._auto_clear_paper(paper.agents, at(11, 0))
    assert paper.ledger.is_halted("paper", Part.SWING, MONDAY.date())


def test_the_all_clear_passes_after_the_day_has_run_15_minutes(paper):
    """29 Dec 2026: the Supervisor's all-day "schedule" job counted as stuck after 15 minutes,
    so neither /clear nor the paper auto-clear could ever pass."""
    from datetime import timedelta

    hub = paper.agents
    now = at(13, 0)
    hub.clock = lambda: now
    hub.threaded = True
    for a in hub.agents.values():
        a.alive = lambda: True
    sup = hub.agents["supervisor"]
    sup.state, sup.task, sup.since = "working", "schedule", now - timedelta(minutes=25)
    sup.beat(force=True)
    try:
        all_clear = hub.agents["risk"].handlers["all_clear"]  # called directly: no agent threads in tests
        assert all_clear({}) == {"ok": True, "problems": []}
        hub.agents["data"].state, hub.agents["data"].since = "working", now - timedelta(minutes=20)
        assert not all_clear({})["ok"], "a real stuck agent still blocks it"
    finally:
        hub.threaded = False
