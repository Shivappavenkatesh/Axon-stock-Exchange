"""31 Dec 2026, charter items built after the Events agent: stuck limits per agent, two agents down,
missed cycles, Risk's test proposal, the 14:50 backup sells and the 30% sector limit."""

from __future__ import annotations

from datetime import timedelta

from axon.agents import SECTOR_LIMIT_PCT, is_stuck, risk_check_order, stuck_after
from axon.models import Mode, Part
from axon.scheduler import Scheduler
from tests.conftest import MONDAY, at


def _open(ledger, sym, part=Part.INTRADAY, qty=100, price=100.0, sector="Banks"):
    return ledger.open_position(ts=at(9, 30), book="paper", part=part, symbol=sym, token="1", exchange="NSE",
                                quantity=qty, price=price, costs=0.0, stop=None, target=None,
                                meta={"sector": sector})


def _buy(sym, qty, price, sector, ts):
    return {"side": "BUY", "quantity": qty, "price": price, "book": "paper", "part": Part.INTRADAY.value,
            "ts": ts.isoformat(), "symbol": sym, "sector": sector}


class _A:
    def __init__(self, name, since):
        self.name, self.state, self.since = name, "working", since


def test_stuck_limits_follow_the_job():
    now = at(11, 0)
    assert stuck_after("risk") == 120 and stuck_after("trading") == 300 and stuck_after("learning") == 900
    assert is_stuck(_A("risk", now - timedelta(minutes=3)), now)
    assert not is_stuck(_A("trading", now - timedelta(minutes=3)), now)  # a long cycle is not stuck
    assert is_stuck(_A("trading", now - timedelta(minutes=6)), now)
    assert not is_stuck(_A("peer_review", now - timedelta(minutes=10)), now)


def test_sector_limit_cuts_then_blocks(system):
    ledger = system.ledger
    sleeve = ledger.nav("paper") * system.settings.capital_split[Part.INTRADAY] / 100.0
    room = sleeve * SECTOR_LIMIT_PCT / 100.0
    _open(ledger, "BANKA-EQ", qty=int(room * 0.8 / 100), price=100.0)
    d, qty, why = risk_check_order(system.engine, _buy("BANKB-EQ", 10_000, 10.0, "Banks", at(10, 0)))
    assert d == "reduce" and "sector limit" in why and qty * 10.0 <= room * 0.2 + 10
    other = risk_check_order(system.engine, _buy("PHARMA-EQ", 100, 10.0, "Pharma", at(10, 0)))
    assert other[0] == "approve"
    unknown = risk_check_order(system.engine, _buy("NOSEC-EQ", 100, 10.0, "", at(10, 0)))
    assert unknown[0] == "approve", "a stock with no sector is not grouped"
    _open(ledger, "BANKC-EQ", qty=int(room * 0.25 / 100), price=100.0)
    d, qty, why = risk_check_order(system.engine, _buy("BANKD-EQ", 10, 10.0, "Banks", at(10, 0)))
    assert d == "block" and "30%" in why


def _paper(system):
    system.agents.clock = lambda: at(11, 0)
    for part in Part:
        system.ledger.set_mode(part, Mode.PAPER, at(8, 0), "test")


def test_two_missed_cycles_is_a_level_2_alarm(system):
    _paper(system)
    sched = Scheduler(system, clock=lambda: at(11, 0))
    sched._missed(at(11, 0), 1, "Trading still on the last cycle")
    assert not system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    sched._missed(at(11, 5), 1, "Trading still on the last cycle")
    assert system.ledger.is_halted("paper", Part.INTRADAY, MONDAY.date())
    assert not system.ledger.is_halted("paper", Part.CORE, MONDAY.date())
    assert any("2 trading cycles in a row" in m for m in system.sent)


def test_risk_test_proposal_passes_quietly(system):
    sched = Scheduler(system, clock=lambda: at(11, 0))
    sched._risk_test(at(11, 0))
    assert not any("not answering" in m for m in system.sent)
    for part in Part:
        assert not system.ledger.is_halted("paper", part, MONDAY.date())
    assert not system.ledger.open_positions("paper")


def test_risk_wrong_answer_is_level_3(system):
    _paper(system)
    hub = system.agents
    hub.register("risk", check_order=lambda p: ("approve", p["quantity"], "broken"))
    sched = Scheduler(system, clock=lambda: at(11, 0))
    sched._risk_test(at(11, 0))
    assert any("Risk not answering correctly" in m for m in system.sent)
    assert system.ledger.is_halted("paper", Part.CORE, MONDAY.date())
    sched._risk_test(at(11, 5))  # within 15 minutes: not run again
    assert sum("Risk not answering" in m for m in system.sent) == 1


def test_backup_sells_close_what_trading_left(system):
    system.agents.clock = lambda: at(14, 50)
    system.ledger.set_mode(Part.INTRADAY, Mode.PAPER, at(8, 0), "test")
    _open(system.ledger, "LEFT-EQ", qty=10, price=100.0)
    sched = Scheduler(system, clock=lambda: at(14, 50))
    sched._backup_sells(at(14, 50))
    assert not system.ledger.open_positions("paper", Part.INTRADAY)
    assert any("still open at 14:50" in m for m in system.sent)
    sched._backup_sells(at(14, 55))  # once a day
    assert sum("still open at" in m for m in system.sent) == 1


def test_backup_sells_quiet_when_nothing_is_open(system):
    system.ledger.set_mode(Part.INTRADAY, Mode.PAPER, at(8, 0), "test")
    sched = Scheduler(system, clock=lambda: at(14, 50))
    sched._backup_sells(at(14, 50))
    assert not any("still open" in m for m in system.sent)
