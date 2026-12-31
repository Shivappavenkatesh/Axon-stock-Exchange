"""AXON_CAPITAL_SPLIT (17 Dec 2026): the owner's 0/100/100 paper book - no core, intraday by day,
swing at the close, sharing the cash."""

import pytest

from axon.config import _capital_split, load_settings
from axon.models import Mode, Part
from datetime import timedelta

from tests.conftest import CORE_ETFS, MONDAY, at

WEDNESDAY = MONDAY + timedelta(days=2)  # Tuesday 24 Nov is a holiday


def test_split_parses_and_defaults(monkeypatch):
    assert load_settings().capital_split == {Part.CORE: 70.0, Part.SWING: 20.0, Part.INTRADAY: 10.0}
    monkeypatch.setenv("AXON_CAPITAL_SPLIT", "0/100/100")
    assert load_settings().capital_split == {Part.CORE: 0.0, Part.SWING: 100.0, Part.INTRADAY: 100.0}
    assert _capital_split("60, 30, 10")[Part.SWING] == 30.0


@pytest.mark.parametrize("bad", ["70/40/10", "50/20/60", "-1/50/50", "0/100", "a/b/c"])
def test_split_refuses_impossible_shares(bad):
    with pytest.raises(ValueError):
        _capital_split(bad)


def test_room_is_capped_by_free_cash(system):
    system.settings.capital_split.update({Part.CORE: 0.0, Part.SWING: 100.0, Part.INTRADAY: 100.0})
    risk, ledger = system.engine.risk, system.ledger
    nav = ledger.nav("paper")
    assert risk.sleeve_room("paper", Part.INTRADAY, nav) == pytest.approx(nav * 0.99)
    # a swing holding uses 600,000 of the cash: intraday may only use what is left
    ledger.open_position(ts=at(15, 15), book="paper", part=Part.SWING, symbol="AAA-EQ", token="1", exchange="NSE",
                         quantity=600, price=1000.0, costs=0.0, stop=900.0, target=None, meta={})
    cash = ledger.book_state("paper")["cash"]
    assert cash == pytest.approx(400_000, rel=0.01)
    assert risk.sleeve_room("paper", Part.INTRADAY, ledger.nav("paper")) == pytest.approx(cash * 0.99)


def test_core_at_zero_sells_its_holdings_at_the_first_cycle(system):
    system.ledger.set_mode(Part.CORE, Mode.PAPER, at(8, 0), "test")
    for _, sym, _ in CORE_ETFS:
        system.data.price_override[sym] = 100.0
    system.engine.run_cycle(at(10, 0))
    held = system.ledger.open_positions("paper", Part.CORE)
    assert held, "core invested under the default split"
    system.settings.capital_split.update({Part.CORE: 0.0, Part.SWING: 100.0, Part.INTRADAY: 100.0})
    system.engine.run_cycle(at(9, 20, day=WEDNESDAY))
    assert system.ledger.open_positions("paper", Part.CORE) == []
    sells = [o for o in system.ledger.orders() if o["part"] == "core" and o["side"] == "SELL"]
    assert len(sells) == len(held) and all("switched off" in o["reason"] for o in sells)
    n = len(system.ledger.orders())
    system.engine.run_cycle(at(10, 0, day=WEDNESDAY))
    assert not [o for o in system.ledger.orders()[n:] if o["part"] == "core"], "core buys nothing at 0%"


def test_paper_intraday_takes_cost_test_failures_when_switched_off(system, monkeypatch):
    import dataclasses

    # at ₹10L, BBB's 2.5% position fails the cost test (as in test_lab)
    system.data.set_climb("AAA-EQ")
    system.data.set_climb("BBB-EQ", start=1500)
    eng = system.engine
    eng.s = dataclasses.replace(eng.s, intraday=dataclasses.replace(eng.s.intraday, cost_test=False),
                                paper_equals_live=False)  # the waiver only exists when paper may differ
    eng.run_cycle(at(10, 20))
    paper = {p.symbol for p in system.ledger.open_positions("paper", Part.INTRADAY)}
    assert paper == {"AAA-EQ", "BBB-EQ"}
    logged = [e["detail"] for e in system.ledger.events("cost_test")]
    assert any("BBB-EQ" in d and "cost test off" in d for d in logged)


def test_cost_test_switch_defaults_on(monkeypatch):
    assert load_settings().intraday.cost_test is True
    monkeypatch.setenv("AXON_INTRADAY_COST_TEST", "false")
    assert load_settings().intraday.cost_test is False
