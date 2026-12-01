"""Known-event calendar: new swing/intraday entries step aside around announced events."""

import dataclasses
from datetime import date

import pytest

from axon.clock import TradingCalendar
from axon.events import EventCalendar
from axon.models import Instrument, Part, Signal
from axon.risk import RiskEngine
from tests.conftest import MONDAY, at

CAL = TradingCalendar({date(2026, 11, 24): "Guru Nanak Jayanti"})


def cal_from(tmp_path, rows: str) -> EventCalendar:
    p = tmp_path / "events.csv"
    p.write_text("# comment\ndate,kind,symbol,name\n" + rows)
    return EventCalendar.from_file(p)


def test_swing_waits_the_day_before_a_market_event_across_a_holiday(tmp_path):
    ev = cal_from(tmp_path, "2026-11-25,market,,RBI policy decision\n")
    # Monday 23 Nov: the next trading day is Wednesday 25 Nov (24th is a holiday)
    assert "RBI" in ev.block_reason(Part.SWING, "AAA-EQ", date(2026, 11, 23), CAL, 5)
    assert ev.block_reason(Part.SWING, "AAA-EQ", date(2026, 11, 25), CAL, 5) is None, "after the event: free"
    assert ev.block_reason(Part.INTRADAY, "AAA-EQ", date(2026, 11, 23), CAL, 5) is None
    assert "RBI" in ev.block_reason(Part.INTRADAY, "AAA-EQ", date(2026, 11, 25), CAL, 5)
    assert ev.block_reason(Part.CORE, "AAA-EQ", date(2026, 11, 25), CAL, 5) is None, "the core is never blocked"


def test_results_block_swing_ahead_and_intraday_on_and_after(tmp_path):
    ev = cal_from(tmp_path, "2026-11-30,results,AAA-EQ,Q2 results\n")
    # five trading days after Mon 23 Nov: 25, 26, 27, 30 Nov, 1 Dec
    assert "results" in ev.block_reason(Part.SWING, "AAA-EQ", date(2026, 11, 23), CAL, 5)
    assert ev.block_reason(Part.SWING, "AAA-EQ", date(2026, 11, 23), CAL, 3) is None, "outside 3 days"
    assert ev.block_reason(Part.SWING, "AAA-EQ", date(2026, 11, 23), CAL, 0) is None, "0 turns it off"
    assert ev.block_reason(Part.SWING, "BBB-EQ", date(2026, 11, 23), CAL, 5) is None, "other stocks free"
    assert ev.block_reason(Part.INTRADAY, "AAA-EQ", date(2026, 11, 27), CAL, 5) is None
    assert "today" in ev.block_reason(Part.INTRADAY, "AAA-EQ", date(2026, 11, 30), CAL, 5)
    assert "yesterday" in ev.block_reason(Part.INTRADAY, "AAA-EQ", date(2026, 12, 1), CAL, 5)


def test_bad_rows_are_refused(tmp_path):
    with pytest.raises(ValueError, match="needs a symbol"):
        cal_from(tmp_path, "2026-11-30,results,,Q2\n")
    with pytest.raises(ValueError, match="kind"):
        cal_from(tmp_path, "2026-11-30,rumour,AAA-EQ,tweet\n")
    assert EventCalendar.from_file(tmp_path / "missing.csv").events == []


def test_the_brief_names_events_and_results_of_held_stocks(tmp_path):
    ev = cal_from(tmp_path, "2026-11-25,market,,RBI policy decision\n2026-11-27,results,AAA-EQ,Q2\n"
                            "2026-11-27,results,ZZZ-EQ,Q2\n")
    lines = ev.upcoming(date(2026, 11, 23), CAL, held={"AAA-EQ"})
    assert any("RBI" in x for x in lines) and any("AAA-EQ" in x for x in lines)
    assert not any("ZZZ-EQ" in x for x in lines), "only held stocks"


def test_risk_engine_refuses_and_the_setting_turns_it_off(system, tmp_path):
    ev = cal_from(tmp_path, "2026-11-25,market,,Union Budget\n")
    sig = Signal(Part.SWING, Instrument("AAA-EQ", "1"), 100, 95, None, 1, "test")
    risk = RiskEngine(system.settings, system.ledger, events=ev, calendar=CAL)
    a = risk.approve_entry(sig, "paper", at(15, 15, MONDAY), risk.current_brakes("paper"), 1_000_000)
    assert not a.ok and "Union Budget" in a.reason
    off = RiskEngine(dataclasses.replace(system.settings, event_filter=False), system.ledger, events=ev, calendar=CAL)
    assert off.approve_entry(sig, "paper", at(15, 15, MONDAY), off.current_brakes("paper"), 1_000_000).ok


def test_the_shipped_calendar_loads():
    from axon.config import DATA_DIR

    ev = EventCalendar.from_file(DATA_DIR / "events.csv")
    assert any(e.name.startswith("RBI") for e in ev.events)
