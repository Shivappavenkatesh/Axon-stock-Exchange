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
    s = dataclasses.replace(tmp_settings, paper_money_stops=False)  # the real default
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
