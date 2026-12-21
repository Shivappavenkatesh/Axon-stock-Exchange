"""The lab book: every signal taken, no limits, labelled with what the paper book did."""

from __future__ import annotations

import dataclasses

from axon.context import build
from axon.lab import BOOK, LAB_CAPITAL, paper_tag, render, report
from axon.market_filter import FilterState
from axon.models import Part
from tests.conftest import MONDAY, SYMBOLS, at


def lab_positions(system, part=Part.INTRADAY):
    return system.engine.lab.ledger.open_positions(BOOK, part)


def test_lab_keeps_its_own_file_and_money(system, tmp_settings):
    lab = system.engine.lab
    assert lab is not None and lab.ledger.path == tmp_settings.db_path.with_name("lab.sqlite3")
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    assert lab.ledger.nav(BOOK) > 0.99 * LAB_CAPITAL
    assert system.ledger.open_positions(BOOK) == []  # nothing of the lab in the paper ledger
    assert all("lab" not in m for m in system.sent)  # the lab never alerts


def test_lab_takes_what_the_cost_test_refused_and_labels_it(system):
    # at ₹10L, BBB's 2.5% position fails the paper book's cost test (see test_f10)
    system.data.set_climb("AAA-EQ")
    system.data.set_climb("BBB-EQ", start=1500)
    system.engine.run_cycle(at(10, 20))
    paper = {p.symbol for p in system.ledger.open_positions("paper", Part.INTRADAY)}
    lab = {p.symbol: p for p in lab_positions(system)}
    assert paper == {"AAA-EQ"} and set(lab) == {"AAA-EQ", "BBB-EQ"}
    assert lab["AAA-EQ"].meta["paper"] == "taken"
    assert lab["BBB-EQ"].meta["paper"] == "cost test failed"
    assert lab["BBB-EQ"].meta["passes_cost_test"] is False
    # sized like the paper book would size it, not on the lab's ₹100 crore
    assert lab["AAA-EQ"].quantity == system.ledger.open_positions("paper", Part.INTRADAY)[0].quantity


def test_lab_trades_through_the_paper_books_limits(tmp_settings):
    from tests.conftest import FakeData, RecordingBroker

    s = dataclasses.replace(tmp_settings, intraday=dataclasses.replace(tmp_settings.intraday, max_trades_per_day=1))
    data = FakeData()
    ax = build(s, alert_sender=lambda m: None, real_data=data, live_broker=RecordingBroker())
    ax.engine._filter_override = lambda part, now: FilterState(True, "test: filter open")
    ax.engine._sleep = lambda seconds: None
    ax.ledger.record_cash_flow("paper", "deposit", 10_000_000, MONDAY.replace(hour=8))
    for sym in SYMBOLS:
        ax.ledger.save_adtv(sym, MONDAY.date(), 1e10)
        data.set_climb(sym, start=1000 + 100 * SYMBOLS.index(sym))
    ax.engine.run_cycle(at(10, 20))
    assert len(ax.ledger.open_positions("paper", Part.INTRADAY)) == 1
    lab = ax.engine.lab.ledger.open_positions(BOOK, Part.INTRADAY)
    assert len(lab) == len(SYMBOLS)
    assert sum(p.meta["paper"].startswith("intraday limit of 1 trades") for p in lab) == len(SYMBOLS) - 1


def test_lab_trades_when_the_market_filter_stops_paper(system):
    system.engine._filter_override = lambda part, now: FilterState(False, "India VIX 24.0 above 20.0")
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    assert system.ledger.open_positions("paper", Part.INTRADAY) == []
    (p,) = lab_positions(system)
    assert p.meta["paper"] == "market filter: India VIX 24.0 above 20.0"


def test_lab_exits_by_the_strategy_and_reports(system):
    system.data.set_climb("AAA-EQ")
    system.data.set_climb("BBB-EQ", start=1500)
    system.engine.run_cycle(at(10, 20))
    system.engine.run_cycle(at(14, 45))  # forced exit
    assert lab_positions(system) == []
    rep = report(system.engine.lab.ledger)
    assert rep["closed"] == 2
    rows = {r["paper"]: r for r in rep["rows"] if r["part"] == "intraday"}
    assert rows["all"]["trades"] == 2 and rows["taken"]["trades"] == 1 and rows["cost test failed"]["trades"] == 1
    assert rows["taken"]["avg_r"] is not None
    assert "ALL SIGNALS" in render(rep)


def test_lab_respects_the_kill_switch(system):
    system.ledger.set_kill_switch(True, at(10, 0), "owner")
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    assert lab_positions(system) == []


def test_a_broken_lab_never_stops_the_paper_book(system):
    def boom(*a, **k):
        raise RuntimeError("lab down")

    system.engine.lab.enter = boom
    system.engine.lab.exits = boom
    system.data.set_climb("AAA-EQ")
    system.engine.run_cycle(at(10, 20))
    assert len(system.ledger.open_positions("paper", Part.INTRADAY)) == 1


def test_lab_can_be_switched_off(tmp_settings):
    ax = build(dataclasses.replace(tmp_settings, lab=False), alert_sender=lambda m: None)
    assert ax.engine.lab is None


def test_paper_tag_keeps_the_rule_not_the_numbers():
    assert paper_tag("BUY 24 AAA-EQ @ 1027.51 (intraday, paper)") == "taken"
    assert paper_tag("skip BBB-EQ: cost test failed (80 vs risk 288)") == "cost test failed"
    assert paper_tag("skip X-EQ: intraday money nearly all in use (room for 3 of 9 shares)") == \
        "intraday money nearly all in use"
    assert paper_tag("skip X-EQ: market filter: India VIX 24.0 above 20.0") == "market filter: India VIX 24.0 above 20.0"

